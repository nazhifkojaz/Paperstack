"""API key resolution service.

This service centralizes the logic for:
1. Resolving which LLM API key to use (user's key vs in-house key)

Services raise custom exceptions, never HTTPException. Route handlers
are responsible for translating to appropriate HTTP status codes.
"""

import logging
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import decrypt_token
from app.db.models import User, UserApiKey, UserLLMPreferences
from app.services.exceptions import ApiKeyNotFoundError
from app.services.config_service import config_service


logger = logging.getLogger(__name__)


Provider = Literal["openrouter", "opencode"]
OpenRouterKeyMode = Literal["app", "byok"]


@dataclass
class ApiKeyResolution:
    """Result of API key resolution.

    Attributes:
        provider: The LLM provider ('opencode' for app-key mode,
            'openrouter' for BYOK)
        api_key: The decrypted API key
        is_in_house: True if using in-house key (quota applies), False if user's own key
        model: Specific model ID selected for the request
    """

    provider: str
    api_key: str
    is_in_house: bool
    model: str | None = None


class ApiKeyService:
    """Service for resolving API keys."""

    async def resolve_for_chat(
        self,
        user: User,
        db: AsyncSession,
        preferred_model: str | None = None,
        openrouter_key_mode: OpenRouterKeyMode = "app",
    ) -> ApiKeyResolution:
        """Resolve API key for chat operations.

        Args:
            user: The authenticated user
            db: Database session
            preferred_model: Model selected by the user, if any
            openrouter_key_mode: Whether to use the app key or user's BYOK key

        Returns:
            ApiKeyResolution with provider, key, and optional model

        Raises:
            ApiKeyNotFoundError: If no provider is available
        """
        return await self._resolve_api_key(
            user=user,
            db=db,
            preferred_model=preferred_model,
            openrouter_key_mode=openrouter_key_mode,
            feature_name="chat",
        )

    async def resolve_for_explain(
        self,
        user: User,
        db: AsyncSession,
        preferred_model: str | None = None,
        openrouter_key_mode: OpenRouterKeyMode = "app",
    ) -> ApiKeyResolution:
        """Resolve API key for explain operations.

        Args:
            user: The authenticated user
            db: Database session
            preferred_model: Model selected by the user, if any
            openrouter_key_mode: Whether to use the app key or user's BYOK key

        Returns:
            ApiKeyResolution with provider, key, and optional model

        Raises:
            ApiKeyNotFoundError: If no provider is available
        """
        return await self._resolve_api_key(
            user=user,
            db=db,
            preferred_model=preferred_model,
            openrouter_key_mode=openrouter_key_mode,
            feature_name="explain",
        )

    async def resolve_for_auto_highlight(
        self,
        user: User,
        db: AsyncSession,
        preferred_model: str | None = None,
        openrouter_key_mode: OpenRouterKeyMode = "app",
    ) -> ApiKeyResolution:
        """Resolve API key for auto-highlight operations.

        Args:
            user: The authenticated user
            db: Database session
            preferred_model: Model selected by the user, if any
            openrouter_key_mode: Whether to use the app key or user's BYOK key

        Returns:
            ApiKeyResolution with provider, key, and optional model

        Raises:
            ApiKeyNotFoundError: If no provider is available
        """
        return await self._resolve_api_key(
            user=user,
            db=db,
            preferred_model=preferred_model,
            openrouter_key_mode=openrouter_key_mode,
            feature_name="auto highlight",
        )

    async def get_user_openrouter_key(
        self,
        user: User,
        db: AsyncSession,
    ) -> str | None:
        return await self.get_user_openrouter_key_by_id(user.id, db)

    async def get_user_openrouter_key_by_id(
        self,
        user_id: UUID,
        db: AsyncSession,
    ) -> str | None:
        result = await db.execute(
            select(UserApiKey).where(
                UserApiKey.user_id == user_id,
                UserApiKey.provider == "openrouter",
            )
        )
        key_row = result.scalar_one_or_none()
        if key_row is None:
            return None
        return decrypt_token(key_row.encrypted_key)

    async def get_user_openrouter_key_for_embeddings(
        self,
        user: User,
        db: AsyncSession,
    ) -> str | None:
        return await self.get_user_openrouter_key_for_embeddings_by_id(user.id, db)

    async def get_user_openrouter_key_for_embeddings_by_id(
        self,
        user_id: UUID,
        db: AsyncSession,
    ) -> str | None:
        mode_result = await db.execute(
            select(UserLLMPreferences.openrouter_key_mode).where(
                UserLLMPreferences.user_id == user_id
            )
        )
        if mode_result.scalar_one_or_none() != "byok":
            return None
        return await self.get_user_openrouter_key_by_id(user_id, db)

    async def _resolve_api_key(
        self,
        user: User,
        db: AsyncSession,
        preferred_model: str | None = None,
        openrouter_key_mode: OpenRouterKeyMode = "app",
        feature_name: str = "general",
    ) -> ApiKeyResolution:
        """Internal method to resolve API key with given parameters.

        BYOK mode uses the user's own OpenRouter key; app mode uses the
        in-house OpenCode Go key.

        Args:
            user: The authenticated user
            db: Database session
            preferred_model: Model selected by the user, if any
            openrouter_key_mode: Whether to use the app key or user's BYOK key

        Returns:
            ApiKeyResolution with provider, key, and optional model

        Raises:
            ApiKeyNotFoundError: If no provider is available
        """
        if openrouter_key_mode == "byok":
            user_key = await self.get_user_openrouter_key(user, db)
            if not user_key:
                logger.info(
                    "User %s selected BYOK mode for %s without an OpenRouter key",
                    user.id,
                    feature_name,
                )
                raise ApiKeyNotFoundError("openrouter")
            logger.info(
                "Using user-provided OpenRouter key for user %s",
                user.id,
            )
            return ApiKeyResolution(
                provider="openrouter",
                api_key=user_key,
                is_in_house=False,
                model=preferred_model,
            )

        if preferred_model in config_service.byok_model_ids():
            logger.info(
                "User %s selected BYOK-only OpenRouter model %s in app-key mode",
                user.id,
                preferred_model,
            )
            raise ApiKeyNotFoundError("openrouter")

        # App-key mode serves OpenCode Go models only. Preferences that
        # predate the OpenCode migration (retired OpenRouter :free ids)
        # self-heal to the default model — no data migration needed.
        if (
            preferred_model
            and preferred_model not in config_service.opencode_model_ids()
        ):
            logger.info(
                "Coercing legacy model preference %s to default for user %s (%s)",
                preferred_model,
                user.id,
                feature_name,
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


# Singleton instance for use in routes
api_key_service = ApiKeyService()
