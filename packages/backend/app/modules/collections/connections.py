"""How the papers of a collection are connected, and what several of them cite.

One job works out both, because both start from what the papers cite. It costs no
credits. The current site shows the same results as its graph and under "Discover".
"""

from typing import Any, Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Citation, CollectionInsight, Pdf, PdfCollection, PdfSummary
from app.modules.jobs import BuildGraph, is_active
from app.modules.library import KnownPaper, add_known_paper
from app.services.insight_service import reserve_insight
from app.services.suggestion_service import KIND as SUGGESTIONS

_GRAPH = "graph"


class Line(BaseModel):
    """From a paper to one that it cites, or between two that are alike."""

    source: UUID
    target: UUID
    kind: Literal["cites", "similar"]


class Suggestion(BaseModel):
    id: str  # its number at OpenAlex
    title: str
    authors: list[str]  # the first few family names
    year: int | None
    doi: str | None
    cited_by: int  # how many papers of the collection cite it
    paper_id: UUID | None  # if it is in the library
    is_here: bool  # in this collection


class Connections(BaseModel):
    state: Literal["none", "working", "ready", "failed"]
    is_outdated: bool  # the papers have changed since
    lines: list[Line]
    papers_over_limit: int  # the oldest ones, which get no lines
    without_references: list[UUID]  # we couldn't find out what these cite
    suggestions: list[Suggestion]


class _Edge(BaseModel):
    source: UUID
    target: UUID
    type: str


class _Node(BaseModel):
    id: UUID
    has_refs: bool = False


class _Graph(BaseModel):
    nodes: list[_Node] = []
    edges: list[_Edge] = []
    total_members: int = 0


class _Work(BaseModel):
    openalex_id: str
    title: str | None = None
    authors: list[str] = []
    year: int | None = None
    doi: str | None = None
    cited_by_count: int = 0


class _Works(BaseModel):
    suggestions: list[_Work] = []


async def read_connections(
    db: AsyncSession, user_id: UUID, collection_id: UUID
) -> Connections:
    rows = await _rows(db, collection_id)
    graph, works = rows.get(_GRAPH), rows.get(SUGGESTIONS)
    job = BuildGraph(user_id=user_id, collection_id=collection_id)
    members = set(
        await db.scalars(
            select(PdfCollection.pdf_id).where(
                PdfCollection.collection_id == collection_id
            )
        )
    )
    drawn = _parse(_Graph, graph)
    return Connections(
        state="working"
        if await is_active(db, job)
        else "none"
        if graph is None
        else "failed"
        if any(row.status != "complete" for row in rows.values())
        else "ready",
        is_outdated=len(members) > 1
        and any(row is None or row.is_stale for row in (graph, works)),
        lines=_lines(drawn.edges, members),
        papers_over_limit=max(0, drawn.total_members - len(drawn.nodes)),
        without_references=[
            node.id for node in drawn.nodes if node.id in members and not node.has_refs
        ],
        suggestions=await _suggestions(
            db, user_id, _parse(_Works, works).suggestions, members
        ),
    )


async def start_connections(
    db: AsyncSession, user_id: UUID, collection_id: UUID
) -> None:
    count = await db.scalar(
        select(func.count()).where(PdfCollection.collection_id == collection_id)
    )
    if (count or 0) > 1:
        job = BuildGraph(user_id=user_id, collection_id=collection_id)
        await reserve_insight(db, collection_id, user_id, _GRAPH, job)
        await db.commit()


async def add_suggestion(
    db: AsyncSession, user_id: UUID, collection_id: UUID, work_id: str
) -> tuple[UUID, bool]:
    """Add a suggested paper to the library and to this collection."""
    row = (await _rows(db, collection_id)).get(SUGGESTIONS)
    work = next(
        (w for w in _parse(_Works, row).suggestions if w.openalex_id == work_id), None
    )
    if work is None:
        raise HTTPException(
            status_code=404,
            detail="The suggestions have changed. Reload the page to see them.",
        )
    page = f"https://doi.org/{work.doi}" if work.doi else _page(work_id)
    known = KnownPaper(
        title=work.title or "Untitled",
        authors=work.authors,
        year=work.year,
        doi=work.doi,
        page=page,
    )
    return await add_known_paper(db, user_id, known, collection_id)


def _page(work_id: str) -> str:
    return f"https://openalex.org/{work_id}"


async def _rows(db: AsyncSession, collection_id: UUID) -> dict[str, CollectionInsight]:
    rows = await db.scalars(
        select(CollectionInsight).where(
            CollectionInsight.collection_id == collection_id,
            CollectionInsight.kind.in_([_GRAPH, SUGGESTIONS]),
        )
    )
    return {row.kind: row for row in rows}


def _parse[Stored: BaseModel](
    model: type[Stored], row: CollectionInsight | None
) -> Stored:
    payload: dict[str, Any] = (row.payload if row else None) or {}
    try:
        return model.model_validate(payload)
    except ValidationError:
        return model()


def _lines(edges: list[_Edge], members: set[UUID]) -> list[Line]:
    """Papers count as alike when their summaries are, or when they cite the same."""
    lines: list[Line] = []
    alike: set[frozenset[UUID]] = set()
    for edge in edges:
        if edge.source not in members or edge.target not in members:
            continue
        if edge.type == "cites":
            lines.append(Line(source=edge.source, target=edge.target, kind="cites"))
            continue
        pair = frozenset((edge.source, edge.target))
        if pair not in alike:
            alike.add(pair)
            lines.append(Line(source=edge.source, target=edge.target, kind="similar"))
    return lines


async def _suggestions(
    db: AsyncSession, user_id: UUID, works: list[_Work], members: set[UUID]
) -> list[Suggestion]:
    if not works:
        return []
    doi = func.lower(func.coalesce(Citation.doi, Pdf.doi))
    title = func.lower(Pdf.title)
    owned = await db.execute(
        select(Pdf.id, doi, PdfSummary.openalex_id, Pdf.source_url, title)
        .outerjoin(Citation, Citation.pdf_id == Pdf.id)
        .outerjoin(PdfSummary, PdfSummary.pdf_id == Pdf.id)
        .where(
            Pdf.user_id == user_id,
            or_(
                doi.in_([work.doi.lower() for work in works if work.doi]),
                PdfSummary.openalex_id.in_([work.openalex_id for work in works]),
                Pdf.source_url.in_([_page(work.openalex_id) for work in works]),
                title.in_([work.title.lower() for work in works if work.title]),
            ),
        )
    )
    known: dict[str, UUID] = {}
    for paper_id, *names in owned:
        for name in names:
            # One that is in this collection says more than another copy of it.
            if name and (name not in known or paper_id in members):
                known[name] = paper_id

    suggestions: list[Suggestion] = []
    for work in works:
        names = [
            (work.doi or "").lower(),
            work.openalex_id,
            _page(work.openalex_id),
            (work.title or "").lower(),
        ]
        paper_id = next((known[name] for name in names if name in known), None)
        suggestions.append(
            Suggestion(
                id=work.openalex_id,
                title=work.title or "Untitled",
                authors=[name.split()[-1] for name in work.authors if name.strip()],
                year=work.year,
                doi=work.doi,
                cited_by=work.cited_by_count,
                paper_id=paper_id,
                is_here=paper_id in members,
            )
        )
    return suggestions
