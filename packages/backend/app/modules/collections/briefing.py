"""What the papers of a collection say together, written by a model.

Two jobs write it, one the text and its themes, the other what is contradicted or
missing. They are the current site's "synthesis" and "gaps", stored where it reads
them too.
"""

import re
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import CollectionInsight, Pdf, User
from app.modules.jobs import BuildInsight, active_keys
from app.services.insight_service import (
    MIN_SUMMARIZED_PAPERS,
    load_summarized_papers,
    reserve_insight,
)
from app.services.llm_access import resolve_access
from app.utils.markdown import without_emphasis

_KINDS: tuple[Literal["synthesis"], Literal["gaps"]] = ("synthesis", "gaps")
_LOST = "Writing stopped halfway. Try again."

# [1], [2, 5] and [1][3] stand for papers.
_NUMBERS = re.compile(r"\[(\d{1,3}(?:\s*,\s*\d{1,3})*)\]")


class Piece(BaseModel):
    """Some words, or a paper that is named between them."""

    text: str = ""
    paper_id: UUID | None = None


class Point(BaseModel):
    title: str
    text: list[Piece]
    papers: list[UUID]


class Briefing(BaseModel):
    state: Literal["none", "writing", "ready", "failed"]
    error: str | None
    is_outdated: bool  # the papers or their summaries have changed since
    written_at: datetime | None
    papers_used: int
    papers_over_limit: int  # summarised, but more than fit
    text: list[list[Piece]]  # paragraphs
    themes: list[Point]
    disagreements: list[Point]
    gaps: list[Point]
    lineages: list[Point]


class _StoredPaper(BaseModel):
    pdf_id: UUID
    title: str


class _StoredPoint(BaseModel):
    name: str = ""  # of a theme
    title: str = ""  # of everything else
    description: str = ""
    papers: list[_StoredPaper] = []


class _Stored(BaseModel):
    synthesis: str = ""
    themes: list[_StoredPoint] = []
    contradictions: list[_StoredPoint] = []
    gaps: list[_StoredPoint] = []
    lineages: list[_StoredPoint] = []
    papers: list[_StoredPaper] = []  # missing in what was written before the new app
    paper_count: int = 0
    skipped_over_cap: int = 0


async def read_briefing(
    db: AsyncSession, user_id: UUID, collection_id: UUID
) -> Briefing:
    found = await db.scalars(
        select(CollectionInsight).where(
            CollectionInsight.collection_id == collection_id,
            CollectionInsight.kind.in_(_KINDS),
        )
    )
    rows = {row.kind: row for row in found}
    jobs = [_job(user_id, collection_id, kind).key for kind in _KINDS]
    is_writing = bool(await active_keys(db, jobs))
    failed = [row for row in rows.values() if row.status != "complete"]

    synthesis, gaps = (_stored(rows.get(kind)) for kind in _KINDS)
    ids = {
        paper.pdf_id
        for part in (synthesis, gaps)
        for paper in [
            *part.papers,
            *(
                paper
                for point in [
                    *part.themes,
                    *part.contradictions,
                    *part.gaps,
                    *part.lineages,
                ]
                for paper in point.papers
            ),
        ]
    }
    exist = set(
        await db.scalars(select(Pdf.id).where(Pdf.user_id == user_id, Pdf.id.in_(ids)))
    )
    first = _Text(synthesis.papers, exist)
    second = _Text(gaps.papers, exist)
    return Briefing(
        state="writing"
        if is_writing
        else "none"
        if not rows
        else "failed"
        if failed
        else "ready",
        error=None if is_writing or not failed else failed[0].error_message or _LOST,
        is_outdated=len(rows) == 1 or any(row.is_stale for row in rows.values()),
        written_at=max(
            (row.generated_at for row in rows.values() if row.generated_at),
            default=None,
        ),
        papers_used=len(synthesis.papers) or synthesis.paper_count or gaps.paper_count,
        papers_over_limit=synthesis.skipped_over_cap,
        text=[
            first.pieces(paragraph)
            for paragraph in synthesis.synthesis.split("\n")
            if paragraph.strip()
        ],
        themes=first.points(synthesis.themes),
        disagreements=second.points(gaps.contradictions),
        gaps=second.points(gaps.gaps),
        lineages=second.points(gaps.lineages),
    )


async def start_briefing(db: AsyncSession, user: User, collection_id: UUID) -> None:
    """Have both parts written, or written again."""
    papers = await load_summarized_papers(db, collection_id, user.id)
    if len(papers) < MIN_SUMMARIZED_PAPERS:
        raise HTTPException(
            status_code=409,
            detail=f"This needs the summaries of at least {MIN_SUMMARIZED_PAPERS}"
            " papers. Fill them in under Compare first.",
        )
    # Refused here if the jobs would be. Each of them checks again for itself.
    await resolve_access(db, user, "summary")
    for kind in _KINDS:
        await reserve_insight(
            db, collection_id, user.id, kind, _job(user.id, collection_id, kind)
        )
    await db.commit()


def _job(
    user_id: UUID, collection_id: UUID, kind: Literal["synthesis", "gaps"]
) -> BuildInsight:
    return BuildInsight(user_id=user_id, collection_id=collection_id, insight=kind)


def _stored(row: CollectionInsight | None) -> _Stored:
    payload: dict[str, Any] = (row.payload if row else None) or {}
    try:
        return _Stored.model_validate(payload)
    except ValidationError:
        return _Stored()


class _Text:
    """Puts papers where a text has their numbers."""

    def __init__(self, papers: Sequence[_StoredPaper], exist: set[UUID]) -> None:
        self._papers = papers
        self._exist = exist

    def points(self, stored: Sequence[_StoredPoint]) -> list[Point]:
        return [
            Point(
                title=point.name or point.title,
                text=self.pieces(point.description),
                papers=[p.pdf_id for p in point.papers if p.pdf_id in self._exist],
            )
            for point in stored
        ]

    def pieces(self, text: str) -> list[Piece]:
        text = without_emphasis(text)
        if not self._papers:
            return [Piece(text=text)]
        pieces: list[Piece] = []
        end = 0
        for match in _NUMBERS.finditer(text):
            named = [self._piece(int(number)) for number in match[1].split(",")]
            if None in named:
                continue  # not a paper's number, so it means something else
            pieces.append(Piece(text=text[end : match.start()]))
            pieces.extend(piece for piece in named if piece)
            end = match.end()
        pieces.append(Piece(text=text[end:]))
        return [piece for piece in pieces if piece.text or piece.paper_id]

    def _piece(self, number: int) -> Piece | None:
        if not 1 <= number <= len(self._papers):
            return None
        paper = self._papers[number - 1]
        if paper.pdf_id in self._exist:
            return Piece(paper_id=paper.pdf_id)
        return Piece(text=paper.title)  # deleted since
