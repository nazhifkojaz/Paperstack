"""Admin control over per-tier daily quotas."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_admin
from app.core.config import settings
from app.db.models import TierQuota, User
from app.middleware.rate_limit import limiter
from app.schemas.admin import (
    TierQuotaEntry,
    TierQuotaListResponse,
    TierQuotaUpdate,
)
from app.services.audit_service import record_admin_action
from app.services.config_service import config_service
from app.services.quota_service import quota_service

router = APIRouter()

_TIERS = ("free", "paid")
_FEATURES = (
    "chat",
    "explain_paraphrase",
    "auto_highlight_quick",
    "auto_highlight_thorough",
    "summary",
)


@router.get("/tiers", response_model=TierQuotaListResponse)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def list_tier_quotas(
    request: Request,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Every (tier, feature) pair, filling gaps from the env defaults.

    The console needs a complete grid to render. Returning only stored rows
    would show blanks for pairs that are working fine on their env default.
    """
    rows = (await db.execute(select(TierQuota))).scalars().all()
    stored = {(r.tier, r.feature): r.daily_limit for r in rows}

    return TierQuotaListResponse(
        quotas=[
            TierQuotaEntry(
                tier=tier,
                feature=feature,
                daily_limit=stored.get(
                    (tier, feature),
                    quota_service.default_for(feature, tier),
                ),
            )
            for tier in _TIERS
            for feature in _FEATURES
        ]
    )


@router.patch("/tiers", response_model=TierQuotaListResponse)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def update_tier_quotas(
    request: Request,
    data: TierQuotaUpdate,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Upsert quota rows.

    ``daily_limit = -1`` means unlimited; the decrement path short-circuits on
    it rather than persisting a negative counter (see
    ``QuotaService._storage_default_for`` for why that distinction matters).

    Changes apply at each user's **next daily reset**, not retroactively — a
    user who already spent 40 of 50 today is not topped up by raising the cap.
    Use the per-user reset action for an immediate change.
    """
    # The feature name lands in a quota lookup key, so an unrecognised one
    # would sit in the table forever doing nothing and quietly mislead whoever
    # reads it later.
    unknown = sorted({e.feature for e in data.quotas} - set(_FEATURES))
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Unknown quota feature(s): {', '.join(unknown)}. "
                f"Must be one of: {', '.join(_FEATURES)}"
            ),
        )

    # Scoped to the pairs actually being written. Snapshotting the whole table
    # would make the audit diff claim every untouched quota was removed, since
    # `after` only ever holds the submitted subset.
    targets = {f"{e.tier}/{e.feature}" for e in data.quotas}
    before = {
        key: r.daily_limit
        for r in (await db.execute(select(TierQuota))).scalars().all()
        if (key := f"{r.tier}/{r.feature}") in targets
    }

    for entry in data.quotas:
        await db.execute(
            insert(TierQuota)
            .values(
                tier=entry.tier,
                feature=entry.feature,
                daily_limit=entry.daily_limit,
            )
            .on_conflict_do_update(
                constraint="uq_tier_quotas_tier_feature",
                set_={"daily_limit": entry.daily_limit},
            )
        )

    record_admin_action(
        db,
        actor=admin,
        action="tier_quota.update",
        target_type="tier_quota",
        before=before,
        after={f"{e.tier}/{e.feature}": e.daily_limit for e in data.quotas},
    )
    await db.commit()
    await config_service.refresh(db)

    return await list_tier_quotas(request, db=db, _=admin)
