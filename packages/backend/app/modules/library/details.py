"""Who wrote a paper, when, and under which title and DOI."""

import logging
import re
from collections.abc import Mapping
from typing import Any
from uuid import UUID

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.engine import SessionLocal
from app.db.models import Citation, Pdf, User
from app.modules.files import FileStorageError
from app.modules.library.names import (
    cite_key,
    mentions,
    placeholder_title,
    plain_text,
    with_key,
)
from app.modules.library.papers import author_names
from app.services import citation_extractor, pdf_files
from app.services.citation_extractor import (
    CitationNotFoundError,
    PdfHints,
    build_bibtex,
)
from app.services.exceptions import TextExtractionError
from app.services.extractors.isolated import read_hints_in_own_process

logger = logging.getLogger(__name__)


class PaperDetails(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    authors: str | None = Field(default=None, max_length=20_000)
    year: int | None = Field(default=None, ge=1000, le=2100)
    doi: str | None = Field(default=None, max_length=255)


async def find_details(pdf_id: UUID, user_id: UUID) -> None:
    """Fill in what we can find out about a paper that was just added.

    Runs in the worker, before indexing, because the title is part of what gets
    indexed. If it fails, the paper keeps the name of its file.
    """
    async with SessionLocal() as db:
        pdf = await db.get(Pdf, pdf_id)
        user = await db.get(User, user_id)
        # The length is only known once this has run, or for older papers.
        if not pdf or not user or not pdf.has_file or pdf.page_count is not None:
            return
        doi = pdf.doi
        try:
            path = await pdf_files.download(pdf, user, db)
        except (FileStorageError, HTTPException, httpx.HTTPError):
            return  # indexing hits the same problem, and reports it
    try:
        hints = await read_hints_in_own_process(path)
    except TextExtractionError as exc:
        logger.warning("No details for pdf %s: %s", pdf_id, exc)
        return
    finally:
        path.unlink(missing_ok=True)

    found = await _find_published(hints, doi)
    async with SessionLocal() as db:
        pdf = await db.get(Pdf, pdf_id, with_for_update=True)
        if pdf is None:
            return
        pdf.page_count = hints.page_count
        if found["title"] and pdf.title == placeholder_title(pdf.filename):
            pdf.title = found["title"][:500]
        pdf.doi = pdf.doi or found["doi"]
        if found["authors"]:
            await save_citation(db, pdf, found, replace=False)
        await db.commit()


async def _find_published(hints: PdfHints, known_doi: str | None) -> dict[str, Any]:
    """What publishers know about this paper, or else what the PDF itself says."""
    known = hints.model_copy(update={"doi": known_doi or hints.doi})
    found: dict[str, Any] = await citation_extractor.look_up(known)
    title = plain_text(found["title"] or "")
    # The first DOI in a paper can be one that it cites.
    trusted = known_doi or mentions(hints.first_page, title)
    if found["source"] != "auto" and title and trusted:
        return {**found, "title": title}
    return {
        "title": plain_text(hints.title or "") or None,
        "authors": hints.authors,
        "year": hints.year,
        "doi": known_doi,
        "bibtex": build_bibtex(hints.title, hints.authors, hints.year, known_doi),
        "csl_json": None,
        "source": "auto",
    }


async def read_details(db: AsyncSession, pdf: Pdf) -> PaperDetails:
    citation = await db.scalar(select(Citation).where(Citation.pdf_id == pdf.id))
    if citation is None:
        return PaperDetails(title=pdf.title, doi=pdf.doi)
    return PaperDetails(
        title=pdf.title,
        authors=citation.authors,
        year=citation.year,
        doi=citation.doi or pdf.doi,
    )


async def save_details(db: AsyncSession, pdf: Pdf, details: PaperDetails) -> None:
    """Save what the user typed. The caller commits."""
    if details == await read_details(db, pdf):
        return  # keep the publisher's own BibTeX, which has more in it
    pdf.title = details.title
    pdf.doi = details.doi
    bibtex = build_bibtex(details.title, details.authors, details.year, details.doi)
    values = {**details.model_dump(), "bibtex": bibtex, "source": "manual"}
    await save_citation(db, pdf, values, replace=True)


async def look_up(db: AsyncSession, pdf: Pdf, identifier: str) -> None:
    """Replace a paper's details by what is registered under a DOI or ISBN."""
    isbn = re.sub(r"^isbn[\s:]*|[\s-]", "", identifier, flags=re.IGNORECASE)
    is_book = re.fullmatch(r"\d{9}[\dX]|\d{13}", isbn, re.IGNORECASE) is not None
    kind = "ISBN" if is_book else "DOI"
    try:
        if is_book:
            citation_extractor.validate_isbn(isbn)
        else:
            citation_extractor.validate_doi(identifier)
    except ValueError as exc:
        problem = "That ISBN has a typo in it." if is_book else "That isn't a DOI."
        raise HTTPException(status_code=422, detail=problem) from exc

    nothing = HTTPException(404, f"Nothing is registered under this {kind}.")
    silent = HTTPException(
        502, f"The {kind} service didn't answer. Try again in a minute."
    )
    found: dict[str, Any]
    try:
        if is_book:
            found = await citation_extractor.lookup_isbn_openlibrary(isbn)
        else:
            found = await citation_extractor.lookup_doi_crossref(identifier)
    except CitationNotFoundError as exc:
        raise nothing from exc
    except httpx.HTTPStatusError as exc:
        raise (nothing if exc.response.status_code == 404 else silent) from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise silent from exc
    pdf.title = plain_text(found["title"] or "")[:500] or pdf.title
    pdf.doi = found["doi"]
    await save_citation(db, pdf, {**found, "title": pdf.title}, replace=True)


async def export_bibtex(db: AsyncSession, user_id: UUID, ids: list[UUID]) -> str:
    """One entry per paper, under the key that its card shows. Papers without
    details get one with only a title."""
    rows = await db.execute(
        select(
            Pdf.title,
            Pdf.doi,
            Citation.bibtex,
            Citation.authors,
            Citation.year,
            Citation.csl_json["author"],
            Citation.source,
        )
        .outerjoin(Citation, Citation.pdf_id == Pdf.id)
        .where(Pdf.user_id == user_id, Pdf.id.in_(ids))
        .order_by(Citation.authors, Citation.year, Pdf.title, Pdf.id)
    )
    entries: list[str] = []
    used: set[str] = set()
    for title, doi, bibtex, authors, year, published, source in rows:
        entry = (bibtex or build_bibtex(title, None, None, doi)).strip()
        key = cite_key(author_names(authors, published, source), year)
        entries.append(with_key(entry, key, used))
    return "\n\n".join(entries) + "\n"


async def save_citation(
    db: AsyncSession, pdf: Pdf, found: Mapping[str, Any], *, replace: bool
) -> None:
    values = {
        "bibtex": found["bibtex"],
        "csl_json": found.get("csl_json"),
        "doi": found["doi"],
        "title": (found["title"] or pdf.title)[:1000],
        "authors": found["authors"],
        "year": found["year"],
        "source": found["source"],
    }
    query = insert(Citation).values(pdf_id=pdf.id, user_id=pdf.user_id, **values)
    if replace:
        query = query.on_conflict_do_update(
            index_elements=[Citation.pdf_id, Citation.user_id], set_=values
        )
    else:
        query = query.on_conflict_do_nothing()
    await db.execute(query)
