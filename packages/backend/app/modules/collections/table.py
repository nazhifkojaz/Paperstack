"""The papers of a collection side by side: one row each, from their summaries."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import PdfCollection, PdfSummary
from app.modules.jobs import SummarizePdf, active_keys

Column = Literal["problem", "method", "dataset", "result"]


class Row(BaseModel):
    paper_id: UUID
    state: Literal["empty", "writing", "ready", "failed"]
    error: str | None  # why it couldn't be filled in
    problem: str | None = None
    method: str | None = None
    dataset: str | None = None
    result: str | None = None
    edited: list[Column] = []  # typed by the user, and kept when it is filled in again


class Table(BaseModel):
    rows: list[Row]


async def read_table(db: AsyncSession, user_id: UUID, collection_id: UUID) -> Table:
    found = await db.execute(
        select(PdfCollection.pdf_id, PdfSummary)
        .outerjoin(
            PdfSummary,
            (PdfSummary.pdf_id == PdfCollection.pdf_id)
            & (PdfSummary.user_id == user_id),
        )
        .where(PdfCollection.collection_id == collection_id)
    )
    summaries = {pdf_id: summary for pdf_id, summary in found}
    jobs = {id_: SummarizePdf(user_id=user_id, pdf_id=id_).key for id_ in summaries}
    active = await active_keys(db, list(jobs.values()))
    return Table(
        rows=[
            _row(id_, summary, is_writing=jobs[id_] in active)
            for id_, summary in summaries.items()
        ]
    )


def _row(paper_id: UUID, summary: PdfSummary | None, *, is_writing: bool) -> Row:
    if summary is None:
        return Row(paper_id=paper_id, state="empty", error=None)
    # A row that says "generating" without a job behind it was given up.
    ended = {"complete": "ready", "failed": "failed"}.get(summary.status, "empty")
    state = "writing" if is_writing else ended
    edited = set(summary.edited_fields or [])
    return Row.model_validate(
        {
            "paper_id": paper_id,
            "state": state,
            "error": summary.error_message if state == "failed" else None,
            "problem": summary.problem,
            "method": summary.method,
            "dataset": summary.dataset,
            "result": summary.result,
            "edited": [
                column
                for column in ("problem", "method", "dataset", "result")
                if column in edited
            ],
        }
    )
