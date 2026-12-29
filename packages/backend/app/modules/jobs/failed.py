"""Jobs that failed for good, and what went wrong with them.

The worker tries a job a few times. After that it stays in the queue as "failed"
until an admin tries it again or removes it.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from pgqueuer.errors import DuplicateJobError
from pgqueuer.types import JobId
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.jobs.queue import queries_in

KEEP_ERRORS_DAYS = 30

_OWNER = "(convert_from(payload, 'UTF8')::jsonb ->> 'user_id')::uuid"


@dataclass(frozen=True)
class QueueState:
    waiting: int
    waiting_since: datetime | None
    running: int
    failed: int


@dataclass(frozen=True)
class FailedJob:
    id: int
    kind: str
    user_id: UUID | None
    failed_at: datetime
    error: str | None
    traceback: str | None


async def queue_state(db: AsyncSession) -> QueueState:
    """How many jobs there are. Those that are for later don't count as waiting."""
    row = (
        await db.execute(
            text(
                "SELECT count(*) FILTER (WHERE is_waiting) AS waiting,"
                " min(execute_after) FILTER (WHERE is_waiting) AS waiting_since,"
                " count(*) FILTER (WHERE status = 'picked') AS running,"
                " count(*) FILTER (WHERE status = 'failed') AS failed"
                " FROM (SELECT status, execute_after,"
                "  status = 'queued' AND execute_after <= now() AS is_waiting"
                "  FROM pgqueuer) AS jobs"
            )
        )
    ).one()
    return QueueState(row.waiting, row.waiting_since, row.running, row.failed)


async def failed_jobs(db: AsyncSession, limit: int = 100) -> Sequence[FailedJob]:
    """The jobs that failed for good, the latest first."""
    rows = await db.execute(
        text(
            f"SELECT job.id, job.entrypoint, {_OWNER} AS user_id, job.updated,"
            " error ->> 'exception_type' AS type,"
            " error ->> 'exception_message' AS message,"
            " error ->> 'traceback' AS traceback"
            " FROM pgqueuer AS job LEFT JOIN LATERAL ("
            "  SELECT traceback AS error FROM pgqueuer_log"
            "  WHERE job_id = job.id AND traceback IS NOT NULL"
            "  ORDER BY created DESC, id DESC LIMIT 1"
            " ) AS log ON true"
            " WHERE job.status = 'failed'"
            " ORDER BY job.updated DESC, job.id DESC LIMIT :limit"
        ),
        {"limit": limit},
    )
    return [
        FailedJob(
            id=row.id,
            kind=row.entrypoint,
            user_id=row.user_id,
            failed_at=row.updated,
            error=f"{row.type}: {row.message}" if row.type else None,
            traceback=row.traceback,
        )
        for row in rows
    ]


async def failed_kind(db: AsyncSession, job_id: int) -> str | None:
    """What kind of job this is. None if it isn't one that failed.

    Nobody else can try it again or remove it until the caller's transaction ends.
    """
    return await db.scalar(
        text(
            "SELECT entrypoint FROM pgqueuer"
            " WHERE id = :id AND status = 'failed' FOR UPDATE"
        ),
        {"id": job_id},
    )


async def retry_failed(db: AsyncSession, job_id: int) -> None:
    """Queue a failed job again, in the caller's transaction.

    If the same job was queued again in the meantime, that one does the work, and
    this one is only removed.
    """
    try:
        async with db.begin_nested():
            await (await queries_in(db)).requeue_jobs([JobId(job_id)])
    except DuplicateJobError:
        await forget_failed(db, job_id)


async def forget_failed(db: AsyncSession, job_id: int) -> None:
    await db.execute(
        text("DELETE FROM pgqueuer WHERE id = :id AND status = 'failed'"),
        {"id": job_id},
    )


async def forget_errors_of(db: AsyncSession, user_id: UUID) -> None:
    """Remove someone's failed jobs, and what was written down about them."""
    await db.execute(
        text(
            "WITH gone AS (DELETE FROM pgqueuer"
            f" WHERE status = 'failed' AND {_OWNER} = :user_id RETURNING id)"
            " DELETE FROM pgqueuer_log WHERE job_id IN (SELECT id FROM gone)"
        ),
        {"user_id": user_id},
    )


async def forget_old_errors(db: AsyncSession) -> None:
    """Empty PgQueuer's log of finished jobs, which it never does by itself.

    What it still has to count, and errors of jobs that are in the list, stay.
    """
    await db.execute(
        text(
            "DELETE FROM pgqueuer_log AS log"
            " WHERE aggregated AND created < now() - make_interval(days => :days)"
            " AND NOT EXISTS (SELECT 1 FROM pgqueuer"
            "  WHERE pgqueuer.id = log.job_id AND status = 'failed')"
        ),
        {"days": KEEP_ERRORS_DAYS},
    )
