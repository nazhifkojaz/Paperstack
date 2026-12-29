from typing import AsyncGenerator
import logging
import uuid
import httpx
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core import security
from app.core.http_client import HTTPClientState
from app.db.engine import SessionLocal
from app.db.models import User
from app.services.api_key_service import LLMFeature

logger = logging.getLogger(__name__)

reusable_oauth2 = OAuth2PasswordBearer(
    tokenUrl="/v1/auth/github/login"  # Used for OpenAPI docs; actual auth is OAuth flow
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with SessionLocal() as session:
        yield session


async def get_current_user(
    db: AsyncSession = Depends(get_db), token: str = Depends(reusable_oauth2)
) -> User:
    user_id = security.verify_access_token(token)
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
        )

    stmt = select(User).where(User.id == uuid.UUID(user_id))
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    return user


async def require_admin(user: User = Depends(get_current_user)) -> User:
    """Single choke point for the /admin surface.

    Returns 403 rather than 404 for an authenticated non-admin: the routes are
    a known, documented surface, so masking their existence buys nothing and
    makes legitimate debugging harder.
    """
    if user.role != "admin":
        logger.warning("Admin access denied for user %s (role=%s)", user.id, user.role)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required",
        )
    return user


async def require_profile_completed(user: User = Depends(get_current_user)) -> User:
    """Single choke point for the onboarding gate.

    The /welcome redirect in the client is routing, not a boundary: a valid
    token works perfectly well without ever loading the SPA. This dependency is
    what makes the claim on ``UserResponse.profile_completed`` true — every
    surface other than signup itself refuses until setup has happened.

    Deliberately not applied to /auth or /profile, which are how an unfinished
    account reads itself and claims a handle, nor to /admin, which is already
    behind require_admin and is the surface you need in order to unstick an
    account.

    403 rather than 401: the credentials are fine, the account is not finished.
    A 401 would send the client into a token refresh that cannot help.
    """
    if not user.profile_completed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Finish setting up your profile first",
        )
    return user


async def get_llm_http_client(
    request: Request,
) -> AsyncGenerator[httpx.AsyncClient, None]:
    """Dependency that provides shared LLM HTTP client.

    Yields the app-level LLM client configured for connection pooling.
    Used by chat and auto-highlight services.
    """
    client = HTTPClientState.get_llm_client(request.app)
    yield client


async def get_embedding_http_client(
    request: Request,
) -> AsyncGenerator[httpx.AsyncClient, None]:
    """Dependency that provides shared embedding HTTP client.

    Yields the app-level embedding client configured for connection pooling.
    Used by vector search and indexing services.
    """
    client = HTTPClientState.get_embedding_client(request.app)
    yield client


async def resolve_api_key_with_quota(
    user: User,
    db: AsyncSession,
    feature: LLMFeature,
    *,
    commit: bool = True,
):
    """Resolve an API key for a feature and gate on remaining credits.

    ``feature`` selects the user's pick (source and model), not a quota counter,
    because there is only one pool.

    The gate is pre-flight and only asks whether the balance is above zero:
    what the call actually costs is unknown until it returns, and is settled by
    ``usage_service.charge_and_record`` where the token counts land. BYOK
    resolutions skip the gate entirely.

    With ``commit=False``, the reset a stale gate may have performed remains
    pending so the caller can commit it atomically with its own reservation.
    """
    from app.services.api_key_service import api_key_service
    from app.services.exceptions import (
        ApiKeyNotFoundError,
        ModelUnavailableForUser,
        QuotaExhaustedError,
    )
    from app.services.quota_service import quota_service

    try:
        resolution = await api_key_service.resolve_for_feature(user, db, feature)
    except (QuotaExhaustedError, ApiKeyNotFoundError) as e:
        raise HTTPException(status_code=402, detail=str(e))
    except ModelUnavailableForUser as e:
        raise HTTPException(status_code=409, detail=str(e))

    if not resolution.is_in_house:
        return resolution, quota_service.unlimited()

    try:
        quota_result = await quota_service.check_credits(user.id, db, tier=user.tier)
    except QuotaExhaustedError as exc:
        raise HTTPException(status_code=402, detail=str(exc))

    if commit:
        await db.commit()
    return resolution, quota_result
