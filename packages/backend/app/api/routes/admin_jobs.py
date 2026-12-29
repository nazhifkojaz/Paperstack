"""What the worker is doing, and the jobs that it gave up on."""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_admin
from app.core.config import settings
from app.db.models import User
from app.middleware.rate_limit import limiter
from app.modules.jobs import (
    DeleteAccount,
    DeleteFile,
    failed_jobs,
    failed_kind,
    forget_failed,
    queue_state,
    retry_failed,
)
from app.schemas.admin import FailedJobRead, JobsStatus
from app.services.audit_service import record_admin_action

router = APIRouter()

# Someone wants this gone, and was told that it goes.
_HAS_TO_HAPPEN = {DeleteAccount.kind, DeleteFile.kind}


async def _kind_of(db: AsyncSession, job_id: int) -> str:
    kind = await failed_kind(db, job_id)
    if kind is None:
        raise HTTPException(
            status_code=404, detail="This job isn't in the list any more."
        )
    return kind


async def _status(db: AsyncSession) -> JobsStatus:
    state = await queue_state(db)
    jobs = await failed_jobs(db)
    owners = await db.execute(
        select(User.id, User.username).where(User.id.in_({job.user_id for job in jobs}))
    )
    names = {user_id: username for user_id, username in owners}
    return JobsStatus(
        waiting=state.waiting,
        waiting_since=state.waiting_since,
        running=state.running,
        failed=state.failed,
        failed_jobs=[
            FailedJobRead(
                id=job.id,
                kind=job.kind,
                username=names.get(job.user_id),
                failed_at=job.failed_at,
                error=job.error,
                traceback=job.traceback,
                can_be_removed=job.kind not in _HAS_TO_HAPPEN,
            )
            for job in jobs
        ],
    )


@router.get("/jobs", response_model=JobsStatus)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def get_jobs_status(
    request: Request,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
) -> JobsStatus:
    """How many jobs wait and run, and the ones that failed for good."""
    return await _status(db)


@router.post("/jobs/{job_id}/retry", response_model=JobsStatus)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def retry_failed_job(
    request: Request,
    job_id: int,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
) -> JobsStatus:
    """Run a job again that failed. It starts anew, with all its attempts."""
    kind = await _kind_of(db, job_id)
    await retry_failed(db, job_id)
    record_admin_action(
        db, actor=admin, action="job.retry", target_type="job", target_id=kind
    )
    await db.commit()
    return await _status(db)


@router.delete("/jobs/{job_id}", response_model=JobsStatus)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def forget_failed_job(
    request: Request,
    job_id: int,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
) -> JobsStatus:
    """Take a failed job off the list. Its work stays undone."""
    kind = await _kind_of(db, job_id)
    if kind in _HAS_TO_HAPPEN:
        raise HTTPException(
            status_code=409, detail="This has to be done. Try it again instead."
        )
    await forget_failed(db, job_id)
    record_admin_action(
        db, actor=admin, action="job.forget", target_type="job", target_id=kind
    )
    await db.commit()
    return await _status(db)
