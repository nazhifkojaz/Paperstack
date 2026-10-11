"""A user's own API keys: OpenRouter, and one OpenCode key for Go and/or Zen.

Keys are checked with their provider before they're stored (see
key_check_service), and never leave the server: responses carry a masked
preview and what the check found.
"""

from datetime import datetime, timezone
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, get_llm_http_client
from app.core.config import settings
from app.core.security import decrypt_token, encrypt_token
from app.db.models import User, UserApiKey, UserLLMPreferences
from app.middleware.rate_limit import limiter
from app.schemas.api_key import ApiKeyCreate, ApiKeyListResponse, ApiKeyResponse
from app.services.key_check_service import (
    KeyCheckUnavailable,
    KeyRejected,
    KeyStatus,
    check_key,
)

router = APIRouter()

KeyProvider = Literal["openrouter", "opencode"]

# The preference sources each key pays for. Removing the key sends any pick on
# them back to the Paperstack default.
SOURCES_FOR_KEY: dict[str, tuple[str, ...]] = {
    "openrouter": ("openrouter",),
    "opencode": ("opencode-go", "opencode-zen"),
}


def mask_key(key: str) -> str:
    """Mask API key for display: show last 4 chars only."""
    if len(key) <= 4:
        return "••••"
    return "••••" + key[-4:]


def _response(
    row: UserApiKey, key: str, status: KeyStatus | None = None
) -> ApiKeyResponse:
    return ApiKeyResponse(
        provider=row.provider,
        key_preview=mask_key(key),
        created_at=row.created_at,
        verified_at=row.verified_at,
        plans=row.plans,
        is_free_tier=status.is_free_tier if status else None,
        limit_remaining=status.limit_remaining if status else None,
    )


async def _check(provider: str, key: str, client: httpx.AsyncClient) -> KeyStatus:
    try:
        return await check_key(provider, key, client)
    except KeyRejected as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except KeyCheckUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@router.get("/api-keys", response_model=ApiKeyListResponse)
async def list_api_keys(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows = (
        (
            await db.execute(
                select(UserApiKey)
                .where(UserApiKey.user_id == current_user.id)
                .order_by(UserApiKey.provider)
            )
        )
        .scalars()
        .all()
    )
    return ApiKeyListResponse(
        keys=[_response(row, decrypt_token(row.encrypted_key)) for row in rows]
    )


@router.post("/api-keys", response_model=ApiKeyResponse)
@limiter.limit(settings.RATE_LIMIT_API_KEYS)
async def create_api_key(
    request: Request,
    data: ApiKeyCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    http_client: httpx.AsyncClient = Depends(get_llm_http_client),
):
    """Check the key with its provider, then store it encrypted (upsert)."""
    status = await _check(data.provider, data.api_key, http_client)
    values = {
        "encrypted_key": encrypt_token(data.api_key),
        "plans": status.plans or None,
        "verified_at": datetime.now(timezone.utc),
    }
    stmt = (
        insert(UserApiKey)
        .values(user_id=current_user.id, provider=data.provider, **values)
        .on_conflict_do_update(constraint="uq_user_api_keys_user_provider", set_=values)
        .returning(UserApiKey)
    )
    row = (await db.execute(stmt)).scalars().first()
    await db.commit()
    return _response(row, data.api_key, status)


@router.post("/api-keys/{provider}/check", response_model=ApiKeyResponse)
@limiter.limit(settings.RATE_LIMIT_API_KEYS)
async def recheck_api_key(
    request: Request,
    provider: KeyProvider,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    http_client: httpx.AsyncClient = Depends(get_llm_http_client),
):
    """Check a stored key again, e.g. after adding Zen credit to the account.

    A key the provider now rejects is kept: removing it is the user's call,
    and the message says why it failed.
    """
    row = (
        await db.execute(
            select(UserApiKey).where(
                UserApiKey.user_id == current_user.id, UserApiKey.provider == provider
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="API key not found")
    key = decrypt_token(row.encrypted_key)
    status = await _check(provider, key, http_client)
    row.plans = status.plans or None
    row.verified_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(row)
    return _response(row, key, status)


@router.delete("/api-keys/{provider}", status_code=204)
async def delete_api_key(
    provider: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Remove a stored key, and move any pick it paid for back to Paperstack."""
    if provider not in SOURCES_FOR_KEY:
        raise HTTPException(status_code=404, detail="API key not found")

    result = await db.execute(
        delete(UserApiKey).where(
            UserApiKey.user_id == current_user.id,
            UserApiKey.provider == provider,
        )
    )
    if result.rowcount == 0:
        await db.rollback()
        raise HTTPException(status_code=404, detail="API key not found")

    sources = SOURCES_FOR_KEY[provider]
    for field in ("conversation", "analysis"):
        source_col = getattr(UserLLMPreferences, f"{field}_source")
        await db.execute(
            update(UserLLMPreferences)
            .where(
                UserLLMPreferences.user_id == current_user.id,
                source_col.in_(sources),
            )
            .values({f"{field}_source": "paperstack", f"{field}_model": None})
        )

    await db.commit()
