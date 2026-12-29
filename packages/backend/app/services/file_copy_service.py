"""Copies papers from their owners' GitHub repos and Google Drives to our storage.

An admin starts it; each paper is a job of its own. Can go once every paper has
been copied (Step 11 of the rework).
"""

import logging
from uuid import UUID

import httpx
from fastapi import HTTPException
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.engine import SessionLocal
from app.db.models import Pdf, User
from app.modules.jobs import CopyFile, count_active, enqueue_bulk
from app.schemas.admin import CopyProblem, CopyReason, FileCopyStatus
from app.services import pdf_files

logger = logging.getLogger(__name__)


async def start(db: AsyncSession, user_id: UUID | None = None) -> int:
    """Queue every paper that isn't copied yet, or only one user's. Doesn't commit."""
    papers = select(Pdf.id, Pdf.user_id).where(pdf_files.ONLY_ELSEWHERE)
    if user_id is not None:
        papers = papers.where(Pdf.user_id == user_id)
    rows = (await db.execute(papers.order_by(Pdf.user_id, Pdf.uploaded_at))).all()
    await enqueue_bulk(db, [CopyFile(user_id=row[1], pdf_id=row[0]) for row in rows])
    return len(rows)


async def status(db: AsyncSession) -> FileCopyStatus:
    here = Pdf.storage_key.is_not(None)
    counts = await db.execute(
        select(
            func.count().filter(here),
            func.count().filter(pdf_files.ONLY_ELSEWHERE),
        ).where(or_(here, pdf_files.ONLY_ELSEWHERE))
    )
    stored, remaining = counts.one()
    problems = await db.execute(
        select(Pdf.copy_error, func.count(), func.count(Pdf.user_id.distinct()))
        .where(pdf_files.ONLY_ELSEWHERE, Pdf.copy_error.is_not(None))
        .group_by(Pdf.copy_error)
        .order_by(Pdf.copy_error)
    )
    return FileCopyStatus(
        configured=settings.files_hosted,
        stored=stored,
        remaining=remaining,
        active=await count_active(db, CopyFile),
        problems=[
            CopyProblem(reason=reason, papers=papers, users=users)
            for reason, papers, users in problems
        ],
    )


async def run_copy_job(pdf_id: UUID, user_id: UUID) -> None:
    async with SessionLocal() as db:
        pdf = await db.get(Pdf, pdf_id)
        user = await db.get(User, user_id)
        if pdf is None or user is None or pdf.storage_key:
            return
        try:
            await pdf_files.copy_here(pdf, user, db)
        except Exception as exc:
            reason = _reason(exc)
            logger.warning("Copying pdf %s failed (%s): %r", pdf_id, reason, exc)
            await db.rollback()
            await db.execute(
                update(Pdf).where(Pdf.id == pdf_id).values(copy_error=reason)
            )
            await db.commit()
            if reason == "other":
                raise  # may be a passing problem, so the worker tries again


def _reason(exc: Exception) -> CopyReason:
    if isinstance(exc, pdf_files.FileChangedError):
        return "changed"
    code = None
    if isinstance(exc, HTTPException):
        code = exc.status_code
    elif isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
    # 400 is an account that isn't connected, or a login Google no longer accepts.
    if code in (400, 401, 403):
        return "login"
    if code in (404, 410):
        return "missing"
    if code == 413:  # larger than any file that could have been added
        return "changed"
    return "other"
