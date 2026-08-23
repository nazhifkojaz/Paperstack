"""Read access to the admin audit trail."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_admin
from app.core.config import settings
from app.db.models import AdminAuditLog, User
from app.middleware.rate_limit import limiter
from app.schemas.admin import AdminAuditEntry, AdminAuditListResponse

router = APIRouter()


@router.get("/audit", response_model=AdminAuditListResponse)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def list_audit_entries(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    action: str | None = Query(default=None, max_length=64),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Admin mutations, newest first."""
    filters = []
    if action:
        filters.append(AdminAuditLog.action == action)

    total = (
        await db.execute(
            select(func.count()).select_from(AdminAuditLog).where(*filters)
        )
    ).scalar_one()

    rows = (
        (
            await db.execute(
                select(AdminAuditLog)
                .where(*filters)
                .order_by(AdminAuditLog.created_at.desc(), AdminAuditLog.id.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )

    return AdminAuditListResponse(
        entries=[AdminAuditEntry.model_validate(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )
