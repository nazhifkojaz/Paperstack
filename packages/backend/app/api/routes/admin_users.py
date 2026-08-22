"""Admin user management.

Manual entitlement is the chosen billing model, so this module *is* the billing
system. Two guards matter more than the rest:

* an admin cannot demote themselves — see ``update_user``;
* nothing here ever serialises credential material. The response schema is a
  closed allowlist of five fields, and ``UserApiKey`` is never joined.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_admin
from app.core.config import settings
from app.db.models import User
from app.middleware.rate_limit import limiter
from app.schemas.admin import (
    AdminUserListResponse,
    AdminUserResponse,
    AdminUserUpdate,
)
from app.services.audit_service import record_admin_action, user_snapshot
from app.services.quota_service import quota_service

router = APIRouter()


async def _get_or_404(db: AsyncSession, user_id: uuid.UUID) -> User:
    row = (
        await db.execute(select(User).where(User.id == user_id))
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="User not found")
    return row


@router.get("/users", response_model=AdminUserListResponse)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def list_users(
    request: Request,
    q: str | None = Query(default=None, max_length=255),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Paginated user list, optionally filtered by email or display name."""
    filters = []
    if q:
        # Escape LIKE wildcards so a search for "a_b" doesn't match everything.
        pattern = f"%{q.replace('!', '!!').replace('%', '!%').replace('_', '!_')}%"
        filters.append(
            or_(
                User.email.ilike(pattern, escape="!"),
                User.display_name.ilike(pattern, escape="!"),
            )
        )

    total = (
        await db.execute(select(func.count()).select_from(User).where(*filters))
    ).scalar_one()

    rows = (
        (
            await db.execute(
                select(User)
                .where(*filters)
                .order_by(User.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )

    return AdminUserListResponse(
        users=[AdminUserResponse.model_validate(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.patch("/users/{user_id}", response_model=AdminUserResponse)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def update_user(
    request: Request,
    user_id: uuid.UUID,
    data: AdminUserUpdate,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Change a user's role and/or tier."""
    updates = data.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=422, detail="No fields to update")

    target = await _get_or_404(db, user_id)

    # Self-demotion is refused outright. One careless click would otherwise
    # leave the instance with zero admins, and the only recovery is editing
    # ADMIN_EMAILS on the host and logging in again — which is exactly the
    # thing you cannot do quickly during an incident.
    if "role" in updates and target.id == admin.id and updates["role"] != admin.role:
        raise HTTPException(
            status_code=400,
            detail=(
                "You cannot change your own role. Ask another admin, or use "
                "ADMIN_EMAILS to restore access."
            ),
        )

    before = user_snapshot(target)
    for field, value in updates.items():
        setattr(target, field, value)

    record_admin_action(
        db,
        actor=admin,
        action="user.update",
        target_type="user",
        target_id=str(target.id),
        before=before,
        after=user_snapshot(target),
    )
    await db.commit()
    await db.refresh(target)
    return AdminUserResponse.model_validate(target)


@router.post("/users/{user_id}/reset-quota", response_model=AdminUserResponse)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def reset_user_quota(
    request: Request,
    user_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Restore one user's counters to their tier allowance right now.

    Tier and quota changes otherwise take effect at the next UTC reset; this is
    the manual override for "give it to them today".
    """
    target = await _get_or_404(db, user_id)
    await quota_service.reset_user_quota(target.id, db, tier=target.tier)

    record_admin_action(
        db,
        actor=admin,
        action="user.reset_quota",
        target_type="user",
        target_id=str(target.id),
        after={"tier": target.tier},
    )
    await db.commit()
    return AdminUserResponse.model_validate(target)
