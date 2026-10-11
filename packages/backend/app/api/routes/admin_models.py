"""Admin CRUD over the LLM model catalog.

Every mutation here does three things, in one transaction:

1. changes the row,
2. writes an audit entry,
3. refreshes the config cache.

Skipping (3) is the classic failure: the edit lands in the database and shows
up in the console while the running app keeps serving the previous catalog.
"""

from __future__ import annotations

import uuid
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import delete, select, update
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, get_llm_http_client, require_admin
from app.core.config import settings
from app.db.models import LLMModelConfig, User, UserLLMPreferences
from app.middleware.rate_limit import limiter
from app.schemas.admin import (
    AdminModelCreate,
    AdminModelListResponse,
    AdminModelReorder,
    AdminModelResponse,
    AdminModelUpdate,
    UpstreamModelEntry,
    UpstreamModelListResponse,
)
from app.services.audit_service import model_snapshot, record_admin_action
from app.services.config_service import (
    APP_KEY_PROVIDERS,
    config_service,
    pool_providers,
)
from app.services.upstream_models_service import list_upstream_models

router = APIRouter()


def _check_fallback_target(fallback_model: str | None) -> None:
    """Refuse a fallback that names a Claude-served catalog id.

    The fallback is sent to OpenCode as a raw upstream id. A catalog id that
    resolves to a Claude model would go to OpenCode as that Claude id and fail,
    leaving the alias with no fallback at exactly the moment it needs one.
    """
    if fallback_model and config_service.provider_for(fallback_model) == "anthropic":
        raise HTTPException(
            status_code=422,
            detail=(
                f"fallback_model '{fallback_model}' is served by Claude; name an "
                "OpenCode model so the fallback still works when Claude cannot"
            ),
        )


async def _get_or_404(db: AsyncSession, model_uuid: uuid.UUID) -> LLMModelConfig:
    row = (
        await db.execute(select(LLMModelConfig).where(LLMModelConfig.id == model_uuid))
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Model not found")
    return row


async def _clear_other_defaults(
    db: AsyncSession, provider: str, keep_id: uuid.UUID | None
) -> None:
    """Enforce at most one default per key pool, inside the caller's transaction.

    OpenCode and Claude rows share one default — the app-key default — so a
    Claude row flagged default clears an OpenCode one and vice versa.
    """
    stmt = (
        update(LLMModelConfig)
        .where(
            LLMModelConfig.provider.in_(pool_providers(provider)),
            LLMModelConfig.is_provider_default.is_(True),
        )
        .values(is_provider_default=False)
    )
    if keep_id is not None:
        stmt = stmt.where(LLMModelConfig.id != keep_id)
    await db.execute(stmt)


async def _assert_not_last_default(
    db: AsyncSession, row: LLMModelConfig, *, action: str
) -> None:
    """Refuse to strand a provider with no usable default.

    Without this, disabling or deleting the flagged default silently falls the
    provider back to the built-in — which for OpenRouter is a `:free` slug and
    for OpenCode may be a model the admin just turned off. Making the admin
    name a replacement keeps that decision explicit.
    """
    if not row.is_provider_default:
        return
    remaining = (
        await db.execute(
            select(LLMModelConfig.id).where(
                LLMModelConfig.provider.in_(pool_providers(row.provider)),
                LLMModelConfig.id != row.id,
                LLMModelConfig.enabled.is_(True),
            )
        )
    ).first()
    pool = "app-key" if row.provider in APP_KEY_PROVIDERS else f"'{row.provider}'"
    if remaining is None:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Cannot {action} the only enabled {pool} model. "
                "Add or enable a replacement first."
            ),
        )
    raise HTTPException(
        status_code=400,
        detail=(
            f"Cannot {action} '{row.model_id}' while it is the {pool} default. "
            "Flag another model as the provider default first."
        ),
    )


@router.get("/models", response_model=AdminModelListResponse)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def list_models(
    request: Request,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Full catalog, including disabled rows (the console needs to show them)."""
    rows = (
        (
            await db.execute(
                select(LLMModelConfig).order_by(
                    LLMModelConfig.provider,
                    LLMModelConfig.sort_order,
                    LLMModelConfig.model_id,
                )
            )
        )
        .scalars()
        .all()
    )
    return AdminModelListResponse(
        models=[AdminModelResponse.model_validate(r) for r in rows]
    )


@router.get("/upstream-models/{provider}", response_model=UpstreamModelListResponse)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def list_upstream(
    request: Request,
    provider: Literal["opencode", "anthropic", "openrouter"],
    # Before the client, so a non-admin is refused before anything else runs.
    _: User = Depends(require_admin),
    http_client: httpx.AsyncClient = Depends(get_llm_http_client),
):
    """The models a provider says it serves, for the console's pickers.

    A provider that can't be reached yields an empty list and an ``error``,
    never a failed request: the console still lets the operator type an id.
    """
    listing = await list_upstream_models(provider, http_client)
    return UpstreamModelListResponse(
        provider=provider,
        models=[
            UpstreamModelEntry(id=m.id, name=m.name, deprecated=m.deprecated)
            for m in listing.models
        ],
        error=listing.error,
        global_fallback=settings.OPENCODE_FALLBACK_MODEL
        if provider == "opencode"
        else None,
    )


@router.post(
    "/models", response_model=AdminModelResponse, status_code=status.HTTP_201_CREATED
)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def create_model(
    request: Request,
    data: AdminModelCreate,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    _check_fallback_target(data.fallback_model)
    row = LLMModelConfig(**data.model_dump())
    db.add(row)

    if data.is_provider_default:
        await db.flush()
        await _clear_other_defaults(db, data.provider, row.id)

    record_admin_action(
        db,
        actor=admin,
        action="model.create",
        target_type="llm_model",
        target_id=data.model_id,
        after=data.model_dump(),
    )

    try:
        await db.commit()
    except DataError:
        # Not an IntegrityError subclass — an unhandled one escapes as a 500
        # with the session already failed.
        await db.rollback()
        raise HTTPException(
            status_code=422,
            detail=f"Model '{data.model_id}' has a value the column cannot store",
        )
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=409, detail=f"Model '{data.model_id}' already exists"
        )

    await db.refresh(row)
    await config_service.refresh(db)
    return AdminModelResponse.model_validate(row)


@router.patch("/models/reorder", response_model=AdminModelListResponse)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def reorder_models(
    request: Request,
    data: AdminModelReorder,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Set sort_order from the given sequence.

    Declared before /models/{model_uuid} so the literal path wins the route
    match — otherwise "reorder" is parsed as a UUID and 422s.
    """
    rows = (
        (
            await db.execute(
                select(LLMModelConfig).where(LLMModelConfig.id.in_(data.ordered_ids))
            )
        )
        .scalars()
        .all()
    )
    found = {r.id for r in rows}
    missing = [str(i) for i in data.ordered_ids if i not in found]
    if missing:
        raise HTTPException(
            status_code=404, detail=f"Unknown model ids: {', '.join(missing)}"
        )

    by_id = {r.id: r for r in rows}
    for position, model_uuid in enumerate(data.ordered_ids):
        by_id[model_uuid].sort_order = position

    record_admin_action(
        db,
        actor=admin,
        action="model.reorder",
        target_type="llm_model",
        after={"ordered_ids": [str(i) for i in data.ordered_ids]},
    )
    await db.commit()
    await config_service.refresh(db)

    return await list_models(request, db=db, _=admin)


@router.patch("/models/{model_uuid}", response_model=AdminModelResponse)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def update_model(
    request: Request,
    model_uuid: uuid.UUID,
    data: AdminModelUpdate,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    row = await _get_or_404(db, model_uuid)
    before = model_snapshot(row)
    updates = data.model_dump(exclude_unset=True)

    # A provider change is only offered inside the app-key pool (the schema
    # limits the target; this limits the source): moving a row between
    # OpenCode and Claude is a re-point, moving it to or from OpenRouter would
    # change who pays for it.
    if "provider" in updates and row.provider not in APP_KEY_PROVIDERS:
        raise HTTPException(
            status_code=422,
            detail=(
                f"'{row.model_id}' is on provider '{row.provider}'; only app-key "
                "models can move between OpenCode and Claude"
            ),
        )
    provider = updates.get("provider", row.provider)

    # The create-side validator cannot see these, because the provider may come
    # from the row. Only app-key routing consults upstream_model and
    # fallback_model, so on OpenRouter they would be stored, audited, and shown
    # as configured while the branded id went to the provider raw.
    for field in ("upstream_model", "fallback_model"):
        if updates.get(field) is not None and provider not in APP_KEY_PROVIDERS:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"{field} only applies to app-key models; "
                    f"'{row.model_id}' is on provider '{provider}'"
                ),
            )
    _check_fallback_target(updates.get("fallback_model"))

    if updates.get("enabled") is False:
        await _assert_not_last_default(db, row, action="disable")

    for field, value in updates.items():
        setattr(row, field, value)

    if updates.get("is_provider_default"):
        await _clear_other_defaults(db, row.provider, row.id)

    record_admin_action(
        db,
        actor=admin,
        action="model.update",
        target_type="llm_model",
        target_id=row.model_id,
        before=before,
        after=model_snapshot(row),
    )
    try:
        await db.commit()
    except (DataError, IntegrityError):
        # Without this the session is left failed, config_service.refresh never
        # runs, and the 500 says nothing about which value was rejected.
        await db.rollback()
        raise HTTPException(
            status_code=422,
            detail=f"Update to '{row.model_id}' was rejected by the database",
        )
    await db.refresh(row)
    await config_service.refresh(db)
    return AdminModelResponse.model_validate(row)


@router.delete("/models/{model_uuid}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def delete_model(
    request: Request,
    model_uuid: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Hard-delete a catalog row.

    ``user_llm_preferences`` stores model ids as plain strings with no foreign
    key, so a delete would otherwise orphan every preference pointing at it.
    Those references are nulled in the same transaction, which resolves the
    affected users to their provider default on the next request.

    Prefer disabling over deleting; this exists for genuinely retired models.
    """
    row = await _get_or_404(db, model_uuid)
    await _assert_not_last_default(db, row, action="delete")
    before = model_snapshot(row)

    orphaned = 0
    for column in (
        UserLLMPreferences.conversation_model,
        UserLLMPreferences.analysis_model,
    ):
        result = await db.execute(
            update(UserLLMPreferences)
            .where(column == row.model_id)
            .values({column.key: None})
        )
        orphaned += result.rowcount or 0

    await db.execute(delete(LLMModelConfig).where(LLMModelConfig.id == model_uuid))
    record_admin_action(
        db,
        actor=admin,
        action="model.delete",
        target_type="llm_model",
        target_id=row.model_id,
        before=before,
        after={"cleared_user_preferences": orphaned},
    )
    await db.commit()
    await config_service.refresh(db)
