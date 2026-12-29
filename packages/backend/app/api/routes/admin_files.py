"""Admin control over copying older papers into Paperstack's own storage."""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_admin
from app.core.config import settings
from app.db.models import User
from app.middleware.rate_limit import limiter
from app.modules.jobs import CopyFile, drop_waiting
from app.schemas.admin import FileCopyStart, FileCopyStatus
from app.services import file_copy_service
from app.services.audit_service import record_admin_action

router = APIRouter()


@router.get("/files", response_model=FileCopyStatus)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def get_file_copy_status(
    request: Request,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
) -> FileCopyStatus:
    """How many papers are in our storage, and how many still aren't. Counts only."""
    return await file_copy_service.status(db)


@router.post("/files/copy", response_model=FileCopyStatus)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def start_file_copy(
    request: Request,
    data: FileCopyStart,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
) -> FileCopyStatus:
    """Copy the papers that aren't in our storage yet. The originals stay."""
    if not settings.files_hosted:
        raise HTTPException(status_code=409, detail="File storage isn't set up yet.")
    papers = await file_copy_service.start(
        db, admin.id if data.scope == "mine" else None
    )
    record_admin_action(
        db,
        actor=admin,
        action="files.copy_start",
        target_type="files",
        after={"scope": data.scope, "papers": papers},
    )
    await db.commit()
    return await file_copy_service.status(db)


@router.post("/files/stop", response_model=FileCopyStatus)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def stop_file_copy(
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
) -> FileCopyStatus:
    """Stop after the papers being copied right now. Starting again goes on."""
    await drop_waiting(db, CopyFile)
    record_admin_action(db, actor=admin, action="files.copy_stop", target_type="files")
    await db.commit()
    return await file_copy_service.status(db)
