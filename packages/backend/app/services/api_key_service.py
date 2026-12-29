"""API key resolution service.

Decides, for one request, whose key pays and which model it asks for. Each
model preference names its **source**:

* ``paperstack``: our keys (OpenCode Go, or Claude for a Claude-served
  alias), charged to the user's daily credits. The model is a catalog id,
  coerced to the default when the user's tier can't select it.
* ``openrouter``, ``opencode-go``, ``opencode-zen``: the user's own key,
  with the model they picked from that provider's list. Never charged.

Services raise custom exceptions, never HTTPException. Route handlers
are responsible for translating to appropriate HTTP status codes.
"""

import logging
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import decrypt_token
from app.db.models import User, UserApiKey, UserLLMPreferences
from app.services.config_service import config_service
from app.services.exceptions import (
    ApiKeyNotFoundError,
    KeyNotConnectedError,
    ModelUnavailableForUser,
)
from app.services.model_formats import model_formats


logger = logging.getLogger(__name__)


ModelSource = Literal["paperstack", "openrouter", "opencode-go", "opencode-zen"]

LLMFeature = Literal[
    "chat",
    "explain_paraphrase",
    "auto_highlight_quick",
    "auto_highlight_thorough",
    "summary",
]

# Which pick a feature uses: chat-like work reads the conversation pick,
# background analysis the analysis pick. Each is a (source, model) pair.
_PICK_FOR_FEATURE: dict[LLMFeature, str] = {
    "chat": "conversation",
    "explain_paraphrase": "conversation",
    "auto_highlight_quick": "analysis",
    "auto_highlight_thorough": "analysis",
    "summary": "analysis",
}

_RESOLVER_FOR_FEATURE: dict[LLMFeature, str] = {
    "chat": "resolve_for_chat",
    "explain_paraphrase": "resolve_for_explain",
    "auto_highlight_quick": "resolve_for_auto_highlight",
    "auto_highlight_thorough": "resolve_for_auto_highlight",
    "summary": "resolve_for_auto_highlight",
}

# Which stored key pays for each of the user's own sources. One OpenCode key
# serves both of its plans.
KEY_FOR_SOURCE: dict[str, str] = {
    "openrouter": "openrouter",
    "opencode-go": "opencode",
    "opencode-zen": "opencode",
}


@dataclass
class ApiKeyResolution:
    """Result of API key resolution.

    Attributes:
        provider: How LLMService routes the call. 'opencode' is our key (the
            Paperstack models): an alias whose catalog row says 'anthropic'
            is routed to Claude inside LLMService, which records the provider
            that actually answered. 'openrouter', 'opencode-go' and
            'opencode-zen' are the user's own key, called as is.
        api_key: The decrypted API key
        is_in_house: True if using our key (credits apply), False if the user's
        model: The model to ask for. None means the Paperstack default.
    """

    provider: str
    api_key: str
    is_in_house: bool
    model: str | None = None


class ApiKeyService:
    """Service for resolving API keys."""

    async def resolve_for_feature(
        self, user: User, db: AsyncSession, feature: LLMFeature
    ) -> ApiKeyResolution:
        """Resolve the key and model from the user's saved pick for a feature."""
        prefs = await db.scalar(
            select(UserLLMPreferences).where(UserLLMPreferences.user_id == user.id)
        )
        pick = _PICK_FOR_FEATURE[feature]
        resolve = getattr(self, _RESOLVER_FOR_FEATURE[feature])
        return await resolve(
            user,
            db,
            preferred_model=getattr(prefs, f"{pick}_model") if prefs else None,
            source=getattr(prefs, f"{pick}_source") if prefs else "paperstack",
        )

    async def resolve_for_chat(
        self,
        user: User,
        db: AsyncSession,
        preferred_model: str | None = None,
        source: ModelSource = "paperstack",
    ) -> ApiKeyResolution:
        """Resolve the key and model for chat (the conversation pick)."""
        return await self._resolve_api_key(
            user, db, preferred_model, source, feature_name="chat"
        )

    async def resolve_for_explain(
        self,
        user: User,
        db: AsyncSession,
        preferred_model: str | None = None,
        source: ModelSource = "paperstack",
    ) -> ApiKeyResolution:
        """Resolve the key and model for explain (the conversation pick)."""
        return await self._resolve_api_key(
            user, db, preferred_model, source, feature_name="explain"
        )

    async def resolve_for_auto_highlight(
        self,
        user: User,
        db: AsyncSession,
        preferred_model: str | None = None,
        source: ModelSource = "paperstack",
    ) -> ApiKeyResolution:
        """Resolve the key and model for highlights and summaries (the analysis pick)."""
        return await self._resolve_api_key(
            user, db, preferred_model, source, feature_name="auto highlight"
        )

    async def get_user_key(
        self, user_id, provider: str, db: AsyncSession
    ) -> UserApiKey | None:
        """The stored key row for one provider ('openrouter' or 'opencode')."""
        return (
            await db.execute(
                select(UserApiKey).where(
                    UserApiKey.user_id == user_id,
                    UserApiKey.provider == provider,
                )
            )
        ).scalar_one_or_none()

    async def _resolve_api_key(
        self,
        user: User,
        db: AsyncSession,
        preferred_model: str | None,
        source: str,
        feature_name: str = "general",
    ) -> ApiKeyResolution:
        """Resolve the key and model for one pick.

        Raises:
            KeyNotConnectedError: the pick is on a key the user has removed
            ModelUnavailableForUser: the picked model is known not to work here
            ApiKeyNotFoundError: the server has no key of its own configured
        """
        if source in KEY_FOR_SOURCE:
            if preferred_model:
                return await self._resolve_own_key(
                    user, db, source, preferred_model, feature_name
                )
            # The schema forbids a key source without a model; a row that got
            # here anyway is served the Paperstack default rather than failing.
            logger.warning(
                "User %s has a %s pick with no model for %s; serving the default",
                user.id,
                source,
                feature_name,
            )
            preferred_model = None

        # Paperstack: the app-key pool (OpenCode and Claude rows). Two kinds of
        # saved preference self-heal to the default here, with no data
        # migration: ids no longer in the pool, and ids the user's *current*
        # tier can't select. The tier is otherwise checked only when a
        # preference is written, so a model made paid-only later — PaperSmart
        # on Claude — would keep being served to free users who picked it
        # earlier.
        if preferred_model and (
            preferred_model not in config_service.app_model_ids()
            or preferred_model
            not in config_service.selectable_model_ids_for_tier(user.tier)
        ):
            logger.info(
                "Coercing model preference %s to default for user %s (%s, tier=%s)",
                preferred_model,
                user.id,
                feature_name,
                user.tier,
            )
            preferred_model = None

        if not settings.OPENCODE_API_KEY:
            raise ApiKeyNotFoundError("server has no OpenCode API key configured")

        logger.info(
            "Using in-house OpenCode key for user %s (%s, model=%s)",
            user.id,
            feature_name,
            preferred_model or "default",
        )
        return ApiKeyResolution(
            provider="opencode",
            api_key=settings.OPENCODE_API_KEY,
            is_in_house=True,
            model=preferred_model,
        )

    async def _resolve_own_key(
        self,
        user: User,
        db: AsyncSession,
        source: str,
        model: str,
        feature_name: str,
    ) -> ApiKeyResolution:
        row = await self.get_user_key(user.id, KEY_FOR_SOURCE[source], db)
        if row is None:
            raise KeyNotConnectedError(source)
        if model_formats.is_unsupported(source, model):
            raise ModelUnavailableForUser(source, model)
        # The plans stored on the key aren't checked here: they were true when
        # the key was last checked, and the provider answers for today. A plan
        # that lapsed comes back as the provider's own error.
        logger.info(
            "Using user %s's own %s key for %s (model=%s)",
            user.id,
            source,
            feature_name,
            model,
        )
        return ApiKeyResolution(
            provider=source,
            api_key=decrypt_token(row.encrypted_key),
            is_in_house=False,
            model=model,
        )


# Singleton instance for use in routes
api_key_service = ApiKeyService()
