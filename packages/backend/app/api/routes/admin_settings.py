"""Admin control over allowlisted runtime settings.

The highest-risk surface in the admin console, because ``Settings`` also holds
``JWT_SECRET``, ``ENCRYPTION_KEY``, ``DATABASE_URL``, and every OAuth secret.

The defence is ``app.constants.admin_settings.EDITABLE_SETTINGS``: an explicit
allowlist, never a denylist and never reflection over ``Settings.model_fields``.
Both endpoints iterate that allowlist rather than the settings object, so a
secret is not merely uneditable here — it is unreadable.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_admin
from app.constants.admin_settings import EDITABLE_SETTINGS
from app.core.config import settings
from app.db.models import AppSetting, User
from app.middleware.rate_limit import limiter
from app.schemas.admin import (
    AdminSettingEntry,
    AdminSettingsListResponse,
    AdminSettingsUpdate,
)
from app.services.audit_service import record_admin_action
from app.services.config_service import config_service

router = APIRouter()


async def _stored_overrides(db: AsyncSession) -> dict[str, object]:
    rows = (await db.execute(select(AppSetting))).scalars().all()
    return {r.key: r.value for r in rows if r.key in EDITABLE_SETTINGS}


@router.get("/settings", response_model=AdminSettingsListResponse)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def list_settings(
    request: Request,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Allowlisted settings with their effective value, default, and bounds."""
    overrides = await _stored_overrides(db)
    original = config_service.original_setting_values()

    entries = []
    for key, spec in EDITABLE_SETTINGS.items():
        # `settings.X` already carries any applied override, so the env default
        # has to come from the pre-override snapshot the cache kept.
        default = original.get(key, getattr(settings, key))
        entries.append(
            AdminSettingEntry(
                key=key,
                label=spec.label,
                description=spec.description,
                type=spec.type,
                value=getattr(settings, key),
                default=default,
                is_overridden=key in overrides,
                minimum=spec.minimum,
                maximum=spec.maximum,
                choices=list(spec.choices) if spec.choices else None,
            )
        )
    return AdminSettingsListResponse(settings=entries)


@router.patch("/settings", response_model=AdminSettingsListResponse)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def update_settings(
    request: Request,
    data: AdminSettingsUpdate,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Set or clear runtime overrides.

    A value of ``null`` clears the override and restores the environment value.
    Unknown keys are rejected rather than ignored: silently dropping a key the
    admin believed they had set is worse than an error.
    """
    unknown = sorted(set(data.values) - set(EDITABLE_SETTINGS))
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"Not editable: {', '.join(unknown)}",
        )

    coerced: dict[str, object] = {}
    for key, raw in data.values.items():
        if raw is None:
            continue
        try:
            coerced[key] = EDITABLE_SETTINGS[key].coerce(raw)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    # Same scoping rule as tier quotas: `after` only holds the submitted keys,
    # so `before` must too, or the diff invents removals for untouched ones.
    stored = await _stored_overrides(db)
    before = {k: v for k, v in stored.items() if k in data.values}
    cleared = [k for k, v in data.values.items() if v is None]

    if cleared:
        await db.execute(delete(AppSetting).where(AppSetting.key.in_(cleared)))

    for key, value in coerced.items():
        await db.execute(
            insert(AppSetting)
            .values(key=key, value=value, updated_by=admin.id)
            .on_conflict_do_update(
                index_elements=[AppSetting.key],
                set_={"value": value, "updated_by": admin.id},
            )
        )

    record_admin_action(
        db,
        actor=admin,
        action="setting.update",
        target_type="app_setting",
        before=before,
        after={**coerced, **{k: None for k in cleared}},
    )
    await db.commit()
    await config_service.refresh(db)

    return await list_settings(request, db=db, _=admin)
