"""Which key and model a background job uses, looked up when the job starts.

A job only carries ids, so a key never sits in the queue, and a job that waited
uses the user's settings and credits as they are now.
"""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from app.db.engine import SessionLocal
from app.db.models import User
from app.services.api_key_service import LLMFeature, api_key_service
from app.services.exceptions import (
    ApiKeyNotFoundError,
    ModelUnavailableForUser,
    QuotaExhaustedError,
)
from app.services.quota_service import quota_service


class JobAccessDenied(Exception):
    """The job can't run. The message is written for the user."""


@dataclass(frozen=True, slots=True)
class JobAccess:
    provider: str
    api_key: str
    model: str | None
    key_mode: Literal["app", "byok"]
    user_tier: str


async def resolve_job_access(user_id: UUID, feature: LLMFeature) -> JobAccess:
    """Resolve the user's pick and, on our key, check they have credits left."""
    async with SessionLocal() as db:
        user = await db.get(User, user_id)
        if user is None:
            raise JobAccessDenied("User not found.")
        try:
            resolution = await api_key_service.resolve_for_feature(user, db, feature)
            if resolution.is_in_house:
                await quota_service.check_credits(user.id, db, tier=user.tier)
        except QuotaExhaustedError as exc:
            raise JobAccessDenied(
                "You've used today's credits. They refill at midnight UTC."
            ) from exc
        except (ApiKeyNotFoundError, ModelUnavailableForUser) as exc:
            raise JobAccessDenied(str(exc)) from exc
        await db.commit()
        return JobAccess(
            provider=resolution.provider,
            api_key=resolution.api_key,
            model=resolution.model,
            key_mode="app" if resolution.is_in_house else "byok",
            user_tier=user.tier,
        )
