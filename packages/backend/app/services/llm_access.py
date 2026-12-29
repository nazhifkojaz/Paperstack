"""Whether someone may make a request that a model answers, and with which key."""

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.services.api_key_service import (
    ApiKeyResolution,
    LLMFeature,
    api_key_service,
)
from app.services.exceptions import (
    ApiKeyNotFoundError,
    ModelUnavailableForUser,
    QuotaExhaustedError,
)
from app.services.quota_service import quota_service


async def resolve_access(
    db: AsyncSession, user: User, feature: LLMFeature
) -> ApiKeyResolution:
    """The user's pick, refused without a key or credits. The caller commits."""
    try:
        access = await api_key_service.resolve_for_feature(user, db, feature)
        if access.is_in_house:
            await quota_service.check_credits(user.id, db, tier=user.tier)
    except (QuotaExhaustedError, ApiKeyNotFoundError) as exc:
        raise HTTPException(status_code=402, detail=str(exc)) from exc
    except ModelUnavailableForUser as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return access
