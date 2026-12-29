"""The jobs that exist, and how to queue them. PgQueuer stores and hands them out."""

from collections.abc import Sequence
from datetime import timedelta
from enum import IntEnum
from typing import ClassVar, Literal
from uuid import UUID

from pgqueuer.db import AsyncpgDriver
from pgqueuer.queries import Queries
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


class Priority(IntEnum):
    """Higher runs first among jobs of the same kind."""

    BULK = 0
    NORMAL = 5
    WAITING = 10  # someone is looking at a spinner until it is done


class JobPayload(BaseModel):
    """Base for every job. ``kind`` is stored with queued jobs: don't rename one."""

    kind: ClassVar[str]
    user_id: UUID

    @property
    def key(self) -> str:
        """Only one job per key can be waiting or running."""
        raise NotImplementedError


class IndexPdf(JobPayload):
    kind: ClassVar[str] = "index_pdf"
    pdf_id: UUID

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.pdf_id}"


class SummarizePdf(JobPayload):
    kind: ClassVar[str] = "summarize_pdf"
    pdf_id: UUID

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.pdf_id}"


class BuildInsight(JobPayload):
    kind: ClassVar[str] = "build_insight"
    collection_id: UUID
    insight: Literal["synthesis", "gaps"]

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.collection_id}:{self.insight}"


class BuildGraph(JobPayload):
    kind: ClassVar[str] = "build_graph"
    collection_id: UUID

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.collection_id}"


class AutoHighlight(JobPayload):
    kind: ClassVar[str] = "auto_highlight"
    cache_id: UUID

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.cache_id}"


class DeleteFile(JobPayload):
    kind: ClassVar[str] = "delete_file"
    storage_key: str

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.storage_key}"


class CopyFile(JobPayload):
    kind: ClassVar[str] = "copy_file"
    pdf_id: UUID

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.pdf_id}"


class DeleteAccount(JobPayload):
    kind: ClassVar[str] = "delete_account"

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.user_id}"


async def enqueue(
    db: AsyncSession,
    job: JobPayload,
    priority: Priority = Priority.NORMAL,
    *,
    delay: timedelta | None = None,
) -> bool:
    """Queue a job in the caller's transaction: it exists only if that commits.

    With ``delay``, it starts that long after now.

    If the same job is already waiting, no second one is added; it moves up to
    ``priority`` if that is higher. Returns False if the same job is running
    right now: then nothing was queued, and the running one may have started too
    early to see the caller's changes.
    """
    await (await queries_in(db)).enqueue(
        job.kind,
        job.model_dump_json().encode(),
        priority=priority,
        execute_after=delay,
        dedupe_key=job.key,
        on_conflict="update_priority",
    )
    # Exact, not a race: our insert or update holds the row's lock until commit.
    return await _status(db, job) == "queued"


async def enqueue_bulk(db: AsyncSession, jobs: Sequence[JobPayload]) -> None:
    """Queue many different jobs of low priority, in the caller's transaction.

    Jobs that are already waiting or running are left as they are.
    """
    if jobs:
        await (await queries_in(db)).enqueue(
            [job.kind for job in jobs],
            [job.model_dump_json().encode() for job in jobs],
            priority=[int(Priority.BULK)] * len(jobs),
            dedupe_key=[job.key for job in jobs],
            on_conflict="skip",
        )


async def count_active(db: AsyncSession, job_type: type[JobPayload]) -> int:
    """How many jobs of a kind are waiting or running."""
    return (
        await db.scalar(
            text(
                "SELECT count(*) FROM pgqueuer"
                " WHERE entrypoint = :kind AND status IN ('queued', 'picked')"
            ),
            {"kind": job_type.kind},
        )
        or 0
    )


async def drop_waiting(db: AsyncSession, job_type: type[JobPayload]) -> None:
    """Remove the jobs of a kind that haven't started. Running ones finish."""
    await db.execute(
        text("DELETE FROM pgqueuer WHERE entrypoint = :kind AND status = 'queued'"),
        {"kind": job_type.kind},
    )


async def cancel(db: AsyncSession, job: JobPayload) -> None:
    """Remove a job that hasn't started, in the caller's transaction."""
    await db.execute(
        text("DELETE FROM pgqueuer WHERE dedupe_key = :key AND status = 'queued'"),
        {"key": job.key},
    )


async def active_keys(db: AsyncSession, keys: Sequence[str]) -> set[str]:
    """Which of these jobs, given by their ``key``, are waiting or running."""
    rows = await db.scalars(
        text(
            "SELECT dedupe_key FROM pgqueuer"
            " WHERE dedupe_key = ANY(:keys) AND status IN ('queued', 'picked')"
        ),
        {"keys": list(keys)},
    )
    return set(rows)


async def is_active(db: AsyncSession, job: JobPayload) -> bool:
    """Whether this job is waiting or running."""
    return await _status(db, job) is not None


async def queries_in(db: AsyncSession) -> Queries:
    """PgQueuer's own functions, in the caller's transaction."""
    # SQLAlchemy opens the transaction with its first statement. Without one, an
    # insert through this connection would run, and commit, on its own.
    await db.execute(text("SELECT 1"))
    raw = await (await db.connection()).get_raw_connection()
    assert raw.driver_connection is not None
    return Queries(AsyncpgDriver(raw.driver_connection))


async def _status(db: AsyncSession, job: JobPayload) -> str | None:
    return await db.scalar(
        text(
            "SELECT status::text FROM pgqueuer"
            " WHERE dedupe_key = :key AND status IN ('queued', 'picked')"
        ),
        {"key": job.key},
    )
