"""The papers of a library, with everything their cards show."""

from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, TypeAdapter, ValidationError
from sqlalchemy import ColumnElement, Select, String, and_, cast, exists, func, or_
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants.colors import ColorName, color_name
from app.db.models import (
    Annotation,
    AnnotationSet,
    Citation,
    Collection,
    Pdf,
    PdfCollection,
    PdfIndexStatus,
    PdfSummary,
)
from app.modules.jobs import IndexPdf, active_keys
from app.modules.library.names import cite_key, family_names, plain_text

Show = Literal["all", "reading", "unread", "highlighted", "attention", "unfiled"]
Sort = Literal["added", "read", "year", "title"]

_ABOUT_LENGTH = 600
_NAMES_SHOWN = 3


class Highlights(BaseModel):
    color: ColorName
    count: int


class Paper(BaseModel):
    id: UUID
    key: str | None
    title: str
    authors: list[str]  # the first few family names
    author_count: int
    year: int | None
    doi: str | None
    about: str | None  # our summary, or the paper's own abstract
    summary: Literal["none", "writing", "ready", "failed"]
    # Being prepared for search and chat, ready for it, or not.
    state: Literal["working", "ready", "failed", "none"]
    problem: Literal["no_text", "locked", "other"] | None
    source_url: str | None
    has_file: bool
    pages: int | None  # None until we have read the file
    last_page: int | None
    highlights: list[Highlights]
    collections: list[UUID]
    added_at: datetime


class PaperPage(BaseModel):
    total: int
    papers: list[Paper]


class AddedPaper(BaseModel):
    paper: Paper
    is_new: bool  # False if it was in the library already


class CollectionInfo(BaseModel):
    id: UUID
    name: str
    parent_id: UUID | None
    papers: int


class Library(BaseModel):
    papers: int
    reading: int
    unfiled: int
    collections: list[CollectionInfo]


# In a paper but not at its end. A linked paper's length may be unknown.
_READING = and_(
    Pdf.last_page.is_not(None),
    or_(Pdf.page_count.is_(None), Pdf.last_page < Pdf.page_count),
)
_UNFILED = ~exists().where(PdfCollection.pdf_id == Pdf.id)

_SHOWN: dict[Show, ColumnElement[bool] | None] = {
    "all": None,
    "reading": _READING,
    "unread": Pdf.last_page.is_(None),
    "highlighted": exists().where(
        AnnotationSet.pdf_id == Pdf.id,
        Annotation.set_id == AnnotationSet.id,
    ),
    "attention": PdfIndexStatus.status == "failed",
    "unfiled": _UNFILED,
}

# The order people expect first, and the same turned around.
_ORDER: dict[Sort, tuple[ColumnElement[Any], ColumnElement[Any]]] = {
    "added": (Pdf.uploaded_at.desc(), Pdf.uploaded_at.asc()),
    "read": (
        Pdf.last_read_at.desc().nulls_last(),
        Pdf.last_read_at.asc().nulls_last(),
    ),
    "year": (Citation.year.desc().nulls_last(), Citation.year.asc().nulls_last()),
    "title": (func.lower(Pdf.title).asc(), func.lower(Pdf.title).desc()),
}


async def read_library(db: AsyncSession, user_id: UUID) -> Library:
    counts = await db.execute(
        select(
            func.count(), func.count().filter(_READING), func.count().filter(_UNFILED)
        )
        .select_from(Pdf)
        .where(Pdf.user_id == user_id)
    )
    papers, reading, unfiled = counts.one()
    collections = await db.execute(
        select(
            Collection.id,
            Collection.name,
            Collection.parent_id,
            func.count(PdfCollection.pdf_id),
        )
        .outerjoin(PdfCollection, PdfCollection.collection_id == Collection.id)
        .where(Collection.user_id == user_id)
        .group_by(Collection.id)
        .order_by(Collection.position, Collection.created_at)
    )
    return Library(
        papers=papers,
        reading=reading,
        unfiled=unfiled,
        collections=[
            CollectionInfo(id=id_, name=name, parent_id=parent_id, papers=count)
            for id_, name, parent_id, count in collections
        ],
    )


async def list_papers(
    db: AsyncSession,
    user_id: UUID,
    *,
    show: Show = "all",
    collection_id: UUID | None = None,
    words: str = "",
    sort: Sort = "added",
    reverse: bool = False,
    offset: int = 0,
    limit: int = 24,
) -> PaperPage:
    query = _papers(user_id)
    condition = _SHOWN[show]
    if condition is not None:
        query = query.where(condition)
    if collection_id is not None:
        query = query.where(
            exists().where(
                PdfCollection.pdf_id == Pdf.id,
                PdfCollection.collection_id == collection_id,
            )
        )
    for word in words.split()[:10]:
        # Every word has to be somewhere, so "lewis 2020" finds that paper.
        query = query.where(
            or_(
                Pdf.title.icontains(word, autoescape=True),
                Citation.authors.icontains(word, autoescape=True),
                cast(Citation.year, String) == word,
                func.coalesce(Citation.doi, Pdf.doi).icontains(word, autoescape=True),
            )
        )
    total = await db.scalar(
        select(func.count()).select_from(query.with_only_columns(Pdf.id).subquery())
    )
    page = query.order_by(_ORDER[sort][reverse], Pdf.id).offset(offset).limit(limit)
    return PaperPage(total=total or 0, papers=await _read(db, user_id, page))


async def read_papers(
    db: AsyncSession, user_id: UUID, paper_ids: Sequence[UUID]
) -> list[Paper]:
    return await _read(db, user_id, _papers(user_id).where(Pdf.id.in_(paper_ids)))


async def read_collection(
    db: AsyncSession, user_id: UUID, collection_id: UUID
) -> list[Paper]:
    """All papers of a collection, the oldest first and those without a year last."""
    query = (
        _papers(user_id)
        .join(PdfCollection, PdfCollection.pdf_id == Pdf.id)
        .where(PdfCollection.collection_id == collection_id)
        .order_by(Citation.year.asc().nulls_last(), func.lower(Pdf.title), Pdf.id)
    )
    return await _read(db, user_id, query)


def _papers(user_id: UUID) -> Select[Any]:
    return (
        select(
            Pdf,
            Citation.authors,
            Citation.year,
            Citation.doi,
            Citation.source,
            # Not the whole entry: some list hundreds of references.
            Citation.csl_json["author"],
            Citation.csl_json["abstract"].astext,
            PdfSummary.status,
            PdfSummary.tldr,
            PdfIndexStatus.status,
            PdfIndexStatus.error_message,
        )
        .outerjoin(Citation, Citation.pdf_id == Pdf.id)
        .outerjoin(PdfSummary, PdfSummary.pdf_id == Pdf.id)
        .outerjoin(PdfIndexStatus, PdfIndexStatus.pdf_id == Pdf.id)
        .where(Pdf.user_id == user_id)
    )


async def _read(db: AsyncSession, user_id: UUID, query: Select[Any]) -> list[Paper]:
    rows = [tuple(row) for row in await db.execute(query)]
    ids: list[UUID] = [row[0].id for row in rows]
    if not ids:
        return []

    highlights: dict[UUID, Counter[ColorName]] = defaultdict(Counter)
    color = func.coalesce(Annotation.color, AnnotationSet.color)
    for pdf_id, stored, count in await db.execute(
        select(AnnotationSet.pdf_id, color, func.count())
        .join(Annotation, Annotation.set_id == AnnotationSet.id)
        .where(AnnotationSet.pdf_id.in_(ids))
        .group_by(AnnotationSet.pdf_id, color)
        .order_by(color)
    ):
        highlights[pdf_id][color_name(stored)] += count

    collections: dict[UUID, list[UUID]] = defaultdict(list)
    for pdf_id, collection_id in await db.execute(
        select(PdfCollection.pdf_id, PdfCollection.collection_id)
        .where(PdfCollection.pdf_id.in_(ids))
        .order_by(PdfCollection.added_at)
    ):
        collections[pdf_id].append(collection_id)

    jobs = {id_: IndexPdf(user_id=user_id, pdf_id=id_).key for id_ in ids}
    active = await active_keys(db, list(jobs.values()))
    return [
        _paper(row, highlights[id_], collections[id_], working=jobs[id_] in active)
        for id_, row in zip(ids, rows, strict=True)
    ]


def _paper(
    row: tuple[Any, ...],
    highlights: Counter[ColorName],
    collections: list[UUID],
    *,
    working: bool,
) -> Paper:
    pdf: Pdf = row[0]
    authors: str | None = row[1]
    year: int | None = row[2]
    abstract: str | None = row[6]
    summary: str | None = row[7]
    tldr: str | None = row[8]
    index: str | None = row[9]
    problem: str = row[10] or ""

    names = author_names(authors, row[5], source=row[4])
    about = tldr or (plain_text(abstract) if abstract else None)
    failed = index == "failed" and not working
    return Paper(
        id=pdf.id,
        key=cite_key(names, year),
        title=pdf.title,
        authors=names[:_NAMES_SHOWN],
        author_count=len(names),
        year=year,
        doi=row[3] or pdf.doi,
        about=about[:_ABOUT_LENGTH] if about else None,
        summary=_SUMMARY.get(summary or "", "none"),
        state="working"
        if working
        else "ready"
        if index == "indexed"
        else "failed"
        if failed
        else "none",
        problem=None
        if not failed
        else "no_text"
        if "no extractable text" in problem or "quality too low" in problem
        else "locked"
        if "locked with a password" in problem
        else "other",
        source_url=pdf.source_url,
        has_file=pdf.has_file,
        pages=pdf.page_count,
        last_page=pdf.last_page,
        highlights=[
            Highlights(color=color, count=count)
            for color, count in highlights.most_common()
        ],
        collections=collections,
        added_at=pdf.uploaded_at,
    )


_SUMMARY: dict[str, Literal["writing", "ready", "failed"]] = {
    "generating": "writing",
    "complete": "ready",
    "failed": "failed",
}


class _Person(BaseModel):
    family: str | None = None
    literal: str | None = None  # groups and organisations


_PEOPLE: TypeAdapter[list[_Person] | None] = TypeAdapter(list[_Person] | None)


def author_names(authors: str | None, published: Any, source: str | None) -> list[str]:
    """The family names of a paper's authors, from what its citation says."""
    # The publisher's list says which part is the family name. After an edit by
    # hand it no longer applies.
    names = [] if source == "manual" else _published_names(published)
    return names or family_names(authors)


def _published_names(authors: Any) -> list[str]:
    """Family names from a citation in CSL format."""
    try:
        people = _PEOPLE.validate_python(authors) or []
    except ValidationError:
        return []
    return [name for person in people if (name := person.family or person.literal)]
