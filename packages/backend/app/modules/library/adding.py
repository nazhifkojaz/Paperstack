"""Adding papers: from a file, or from a link, a DOI or an arXiv number."""

import asyncio
import hashlib
import re
from html.parser import HTMLParser
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit
from uuid import UUID, uuid4

import httpx
from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.external_fetch import open_external
from app.core.url_safety import UrlSafetyError
from app.db.models import (
    AnnotationSet,
    Citation,
    Collection,
    Pdf,
    PdfCollection,
    User,
)
from app.modules.jobs import IndexPdf, enqueue
from app.modules.library.details import save_citation
from app.modules.library.names import placeholder_title
from app.services import citation_extractor, pdf_files
from app.services.citation_extractor import (
    CitationNotFoundError,
    build_bibtex,
    find_doi,
)
from app.services.insight_service import mark_collections_stale_for_pdf
from app.services.openalex_client import find_open_pdfs
from app.services.storage_room import StorageFullError

_PAGE_BYTES = 1024**2
_TIMEOUT_SECONDS = 90

# With "arxiv" before it, or on its own: other sites have numbers like it too.
_ARXIV = re.compile(
    r"(?:arxiv\.org/(?:abs|pdf|html)/|arxiv[:.]\s*|^)"
    r"(\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?/\d{7})(?:v\d+)?(?=$|[^\w/])",
    re.IGNORECASE,
)
_OPENALEX = re.compile(r"https?://openalex\.org/(W\d+)$")


def too_large() -> HTTPException:
    limit = settings.MAX_PDF_BYTES // 1024**2
    return HTTPException(status_code=413, detail=f"PDFs can be up to {limit} MB.")


def looks_like_pdf(data: bytes | bytearray) -> bool:
    # Readers accept a few stray bytes before the header, and such files exist.
    return b"%PDF-" in data[:1024]


class FoundPdf(BaseModel):
    data: bytes
    url: str
    name: str
    doi: str | None


async def find_pdf(address: str) -> FoundPdf:
    """Download the paper that a link, a DOI or an arXiv number stands for."""
    address = address.strip()
    doi = find_doi(address)
    if arxiv := _ARXIV.search(address):
        doi = f"10.48550/arXiv.{arxiv[1]}"
        urls = [f"https://arxiv.org/pdf/{arxiv[1]}"]
    elif work := _OPENALEX.match(address):
        urls = await find_open_pdfs(work[1])
    elif re.match(r"https?://(?!(dx\.)?doi\.org/)", address, re.IGNORECASE):
        urls = [address]
    elif doi:
        urls = []
    else:
        raise HTTPException(
            status_code=422, detail="That isn't a link, a DOI or an arXiv number."
        )

    try:
        async with (
            asyncio.timeout(_TIMEOUT_SECONDS),
            httpx.AsyncClient(
                timeout=20,
                headers={"User-Agent": "Paperstack", "Accept": "application/pdf, */*"},
            ) as client,
        ):
            for url in urls:
                if found := await _download(client, url, doi):
                    return found
            if doi and not arxiv:
                # The publisher's copy may cost money while the authors' own is free.
                for url in [*await find_open_pdfs(doi), f"https://doi.org/{doi}"]:
                    if found := await _download(client, url, doi):
                        return found
    except TimeoutError:
        pass
    raise HTTPException(
        status_code=422,
        detail="No free PDF found there. Download it in your browser, then add the"
        " file here.",
    )


async def _download(
    client: httpx.AsyncClient, url: str, doi: str | None, *, is_page: bool = False
) -> FoundPdf | None:
    """The PDF at this address, or the one that the page there points to."""
    body = bytearray()
    try:
        async with open_external(client, url) as response:
            if response.status_code != 200:
                return None
            async for piece in response.aiter_raw():
                body += piece
                if len(body) > settings.MAX_PDF_BYTES:
                    raise too_large()
                if len(body) > _PAGE_BYTES and not looks_like_pdf(body):
                    return None
            final = str(response.url)
    except (httpx.HTTPError, httpx.InvalidURL, UrlSafetyError):
        return None

    if looks_like_pdf(body):
        name = unquote(PurePosixPath(urlsplit(final).path).name) or "paper"
        return FoundPdf(data=bytes(body), url=url, name=name, doi=doi)
    if is_page:
        return None
    page = _PaperPage()
    await asyncio.to_thread(page.feed, body.decode(errors="replace"))
    if not page.pdf_url:
        return None
    return await _download(
        client, urljoin(final, page.pdf_url), doi or find_doi(page.doi), is_page=True
    )


class _PaperPage(HTMLParser):
    """Finds the tags that publishers put on a paper's page for Google Scholar."""

    pdf_url = ""
    doi = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "meta":
            values = dict(attrs)
            name = (values.get("name") or "").lower()
            if name == "citation_pdf_url" and not self.pdf_url:
                self.pdf_url = values.get("content") or ""
            elif name == "citation_doi" and not self.doi:
                self.doi = values.get("content") or ""


async def save_paper(
    db: AsyncSession,
    user: User,
    data: bytes,
    name: str,
    *,
    collection_id: UUID | None = None,
    doi: str | None = None,
    source_url: str | None = None,
) -> tuple[UUID, bool]:
    """Store a paper and queue its indexing, all in one commit.

    Returns its id, and False if the same file was in the library already.
    """
    if collection_id is not None:
        collection = await db.get(Collection, collection_id)
        if collection is None or collection.user_id != user.id:
            raise HTTPException(status_code=404, detail="Collection not found")

    digest = (await asyncio.to_thread(hashlib.sha256, data)).hexdigest()
    paper_id = await db.scalar(
        select(Pdf.id).where(Pdf.user_id == user.id, Pdf.sha256 == digest).limit(1)
    )
    if paper_id is not None:
        await _add_to_collection(db, paper_id, collection_id, user.id)
        await db.commit()
        return paper_id, False

    # Slashes would make folders of it.
    name = re.sub(r"[\x00-\x1f/\\]+", " ", name).strip()[-200:]
    filename = f"pdfs/{uuid4()}_{name}"
    pdf = Pdf(
        id=uuid4(),
        user_id=user.id,
        title=placeholder_title(filename),
        filename=filename,
        file_size=len(data),
        doi=doi,
        source_url=source_url[:2048] if source_url else None,
    )
    await pdf_files.store(pdf, data, user, db)
    try:
        db.add(pdf)
        await db.flush()
        db.add(_first_highlights(pdf))
        await _add_to_collection(db, pdf.id, collection_id, user.id)
        await enqueue(db, IndexPdf(user_id=user.id, pdf_id=pdf.id))
        await db.commit()
    except Exception:
        await pdf_files.discard(pdf)
        raise
    return pdf.id, True


class KnownPaper(BaseModel):
    """What we know of a paper before we have it."""

    title: str
    authors: list[str] = []
    year: int | None = None
    doi: str | None = None
    page: str  # where to read about it


async def add_known_paper(
    db: AsyncSession, user_id: UUID, known: KnownPaper, collection_id: UUID
) -> tuple[UUID, bool]:
    """Add a paper with its file if there is a free copy that fits in the user's
    storage, or else as a link.

    Returns its id, and False if it was in the library already.
    """
    title = known.title[:500]
    if paper_id := await _find_known(db, user_id, known):
        await _add_to_collection(db, paper_id, collection_id, user_id)
        await db.commit()
        return paper_id, False

    await db.commit()  # hold no connection while downloading
    try:
        found = await find_pdf(known.doi or known.page)
    except HTTPException:
        found = None  # there is none, or it is too large
    if found:
        try:
            return await save_paper(
                db,
                await db.get_one(User, user_id),
                found.data,
                f"{title[:190]}.pdf",
                collection_id=collection_id,
                doi=known.doi,
                source_url=found.url,
            )
        except StorageFullError:
            await db.rollback()

    details = await _registered(known)
    pdf = Pdf(
        id=uuid4(),
        user_id=user_id,
        title=title,
        filename=f"linked/{uuid4()}",
        doi=known.doi,
        source_url=known.page,
    )
    db.add(pdf)
    await db.flush()
    db.add(_first_highlights(pdf))
    await save_citation(db, pdf, details, replace=False)
    await _add_to_collection(db, pdf.id, collection_id, user_id)
    await db.commit()
    return pdf.id, True


async def _find_known(
    db: AsyncSession, user_id: UUID, known: KnownPaper
) -> UUID | None:
    """The same title counts too: a preprint and its article have their own DOIs."""
    is_it = func.lower(Pdf.title) == known.title.lower()
    if known.doi:
        doi = func.lower(func.coalesce(Citation.doi, Pdf.doi))
        is_it = or_(is_it, doi == known.doi.lower())
    return await db.scalar(
        select(Pdf.id)
        .outerjoin(Citation, Citation.pdf_id == Pdf.id)
        .where(Pdf.user_id == user_id, is_it)
        .limit(1)
    )


async def _registered(known: KnownPaper) -> dict[str, Any]:
    """The publisher's own details if there are any, or else what we know."""
    if known.doi:
        try:
            return await citation_extractor.lookup_doi_crossref(known.doi)
        except (CitationNotFoundError, httpx.HTTPError, ValueError):
            pass
    authors = ", ".join(known.authors)
    return {
        "title": known.title,
        "authors": authors or None,
        "year": known.year,
        "doi": known.doi,
        "bibtex": build_bibtex(known.title, authors or None, known.year, known.doi),
        "source": "auto",
    }


def _first_highlights(pdf: Pdf) -> AnnotationSet:
    return AnnotationSet(
        pdf_id=pdf.id,
        user_id=pdf.user_id,
        name="My highlights",
        color="#FFFF00",
        source="manual",
    )


async def fetch_file(db: AsyncSession, user_id: UUID, paper_id: UUID) -> None:
    """Get a copy of a paper that so far is only a link."""
    pdf = await db.get_one(Pdf, paper_id)
    if pdf.has_file:
        return
    address = pdf.source_url or pdf.doi or ""
    await db.commit()  # hold no connection while downloading
    found = await find_pdf(address)
    await save_file(db, user_id, paper_id, found.data)


async def save_file(
    db: AsyncSession, user_id: UUID, paper_id: UUID, data: bytes
) -> None:
    """Store the file of a paper that so far is only a link."""
    pdf = await db.get(Pdf, paper_id, with_for_update=True, populate_existing=True)
    if pdf is None:
        raise HTTPException(status_code=404, detail="Paper not found")
    if pdf.has_file:  # another tab was faster
        return
    user = await db.get_one(User, user_id)
    await pdf_files.store(pdf, data, user, db)
    try:
        pdf.file_size = len(data)
        await enqueue(db, IndexPdf(user_id=user_id, pdf_id=paper_id))
        await db.commit()
    except Exception:
        await pdf_files.discard(pdf)
        raise


async def _add_to_collection(
    db: AsyncSession, paper_id: UUID, collection_id: UUID | None, user_id: UUID
) -> None:
    if collection_id is None:
        return
    await db.execute(
        insert(PdfCollection)
        .values(pdf_id=paper_id, collection_id=collection_id)
        .on_conflict_do_nothing()
    )
    await mark_collections_stale_for_pdf(db, paper_id, user_id)
