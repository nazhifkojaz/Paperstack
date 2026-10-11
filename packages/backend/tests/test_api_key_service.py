"""Unit tests for API key resolution and quota management service."""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from app.services.api_key_service import ApiKeyService
from app.services.exceptions import ApiKeyNotFoundError


class TestResolveApiKeyOpenRouter:
    """Tests for _resolve_api_key provider behavior."""

    @pytest.fixture
    def svc(self):
        return ApiKeyService()

    @pytest.fixture
    def mock_user(self):
        user = MagicMock()
        user.id = "test-user-id"
        return user

    @pytest.fixture
    def mock_db(self):
        db = AsyncMock()
        # Default: no user keys stored
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = []
        db.execute = AsyncMock(return_value=mock_result)
        return db

    @pytest.mark.asyncio
    async def test_app_mode_uses_in_house_key_even_when_user_key_exists(
        self, svc, mock_user, mock_db
    ):
        """App-key mode uses the OpenCode key, not the user's OpenRouter key."""
        from app.core.security import encrypt_token

        mock_key_row = MagicMock()
        mock_key_row.provider = "openrouter"
        mock_key_row.encrypted_key = encrypt_token("user-own-key")
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_key_row
        mock_db.execute = AsyncMock(return_value=mock_result)

        with patch("app.services.api_key_service.settings") as mock_settings:
            mock_settings.OPENCODE_API_KEY = "opencode-key"

            result = await svc.resolve_for_chat(mock_user, mock_db)

        assert result.provider == "opencode"
        assert result.api_key == "opencode-key"
        assert result.is_in_house is True

    @pytest.mark.asyncio
    async def test_byok_mode_uses_user_openrouter_key(self, svc, mock_user, mock_db):
        """BYOK mode uses the user's OpenRouter key for all models."""
        from app.core.security import encrypt_token

        mock_key_row = MagicMock()
        mock_key_row.provider = "openrouter"
        mock_key_row.encrypted_key = encrypt_token("user-own-key")
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_key_row
        mock_db.execute = AsyncMock(return_value=mock_result)

        result = await svc.resolve_for_chat(
            mock_user,
            mock_db,
            preferred_model="nvidia/nemotron-3.5-lightning:free",
            openrouter_key_mode="byok",
        )

        assert result.provider == "openrouter"
        assert result.api_key == "user-own-key"
        assert result.is_in_house is False
        assert result.model == "nvidia/nemotron-3.5-lightning:free"

    @pytest.mark.asyncio
    async def test_free_preferred_model_uses_in_house_key(
        self, svc, mock_user, mock_db
    ):
        """Free/OpenCode model preferences do not require BYOK."""
        with patch("app.services.api_key_service.settings") as mock_settings:
            mock_settings.OPENCODE_API_KEY = "opencode-key"

            result = await svc.resolve_for_chat(
                mock_user,
                mock_db,
                preferred_model="paper-fast",
            )

        assert result.provider == "opencode"
        assert result.api_key == "opencode-key"
        assert result.is_in_house is True
        assert result.model == "paper-fast"

    @pytest.mark.asyncio
    async def test_legacy_free_model_pref_coerced_to_default(
        self, svc, mock_user, mock_db
    ):
        """Retired OpenRouter :free preferences self-heal to the default model."""
        with patch("app.services.api_key_service.settings") as mock_settings:
            mock_settings.OPENCODE_API_KEY = "opencode-key"

            result = await svc.resolve_for_chat(
                mock_user,
                mock_db,
                preferred_model="nvidia/nemotron-3.5-lightning:free",
            )

        assert result.provider == "opencode"
        assert result.is_in_house is True
        assert result.model is None

    @pytest.mark.asyncio
    async def test_byok_preferred_model_uses_user_openrouter_key(
        self, svc, mock_user, mock_db
    ):
        """BYOK-only model preferences use the user's OpenRouter key."""
        from app.core.security import encrypt_token

        mock_key_row = MagicMock()
        mock_key_row.provider = "openrouter"
        mock_key_row.encrypted_key = encrypt_token("user-openrouter-key")
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_key_row
        mock_db.execute = AsyncMock(return_value=mock_result)

        result = await svc.resolve_for_chat(
            mock_user,
            mock_db,
            preferred_model="anthropic/claude-fable-5",
            openrouter_key_mode="byok",
        )

        assert result.provider == "openrouter"
        assert result.api_key == "user-openrouter-key"
        assert result.is_in_house is False
        assert result.model == "anthropic/claude-fable-5"

    @pytest.mark.asyncio
    async def test_byok_preferred_model_without_user_key_raises(
        self, svc, mock_user, mock_db
    ):
        """BYOK-only model preferences are not allowed in app-key mode."""
        with pytest.raises(ApiKeyNotFoundError):
            await svc.resolve_for_chat(
                mock_user,
                mock_db,
                preferred_model="anthropic/claude-fable-5",
            )

    @pytest.mark.asyncio
    async def test_byok_mode_without_user_key_raises(self, svc, mock_user, mock_db):
        """BYOK mode requires a stored OpenRouter key."""
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        mock_db.execute = AsyncMock(return_value=mock_result)

        with pytest.raises(ApiKeyNotFoundError):
            await svc.resolve_for_chat(
                mock_user,
                mock_db,
                openrouter_key_mode="byok",
            )

    @pytest.mark.asyncio
    async def test_no_opencode_key_raises_not_found(self, svc, mock_user, mock_db):
        """When OPENCODE_API_KEY is not set, should raise ApiKeyNotFoundError."""
        with patch("app.services.api_key_service.settings") as mock_settings:
            mock_settings.OPENCODE_API_KEY = None

            with pytest.raises(ApiKeyNotFoundError):
                await svc.resolve_for_chat(mock_user, mock_db)

    @pytest.mark.asyncio
    async def test_embedding_key_not_returned_in_app_mode(
        self, svc, mock_user, mock_db
    ):
        """Stored keys are not used for embeddings unless BYOK mode is active."""
        mode_result = MagicMock()
        mode_result.scalar_one_or_none.return_value = "app"
        mock_db.execute = AsyncMock(return_value=mode_result)

        result = await svc.get_user_openrouter_key_for_embeddings(mock_user, mock_db)

        assert result is None
        mock_db.execute.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_embedding_key_returned_in_byok_mode(self, svc, mock_user, mock_db):
        """BYOK mode allows embeddings to use the user's stored OpenRouter key."""
        from app.core.security import encrypt_token

        mode_result = MagicMock()
        mode_result.scalar_one_or_none.return_value = "byok"
        mock_key_row = MagicMock()
        mock_key_row.encrypted_key = encrypt_token("user-embedding-key")
        key_result = MagicMock()
        key_result.scalar_one_or_none.return_value = mock_key_row
        mock_db.execute = AsyncMock(side_effect=[mode_result, key_result])

        result = await svc.get_user_openrouter_key_for_embeddings(mock_user, mock_db)

        assert result == "user-embedding-key"
        assert mock_db.execute.await_count == 2


class TestAppPoolAndTierAtRequestTime:
    """Saved preferences are re-checked when a request runs, not only when saved.

    Before the Claude rollout the tier was only checked on PATCH, so a model
    made paid-only later kept being served to free users who had picked it.
    """

    @pytest.fixture
    def svc(self):
        return ApiKeyService()

    @staticmethod
    def _user(tier):
        user = MagicMock()
        user.id = "test-user-id"
        user.tier = tier
        return user

    @staticmethod
    async def _resolve(svc, user, preferred_model):
        with patch("app.services.api_key_service.settings") as mock_settings:
            mock_settings.OPENCODE_API_KEY = "opencode-key"
            return await svc.resolve_for_chat(
                user, AsyncMock(), preferred_model=preferred_model
            )

    @pytest.mark.asyncio
    async def test_a_claude_served_alias_is_not_coerced(self, svc, claude_catalog):
        result = await self._resolve(svc, self._user("free"), "paper-fast")

        # 'opencode' names the in-house key path; LLMService routes to Claude.
        assert result.provider == "opencode"
        assert result.model == "paper-fast"

    @pytest.mark.asyncio
    async def test_free_user_with_a_now_paid_only_model_gets_the_default(
        self, svc, claude_catalog
    ):
        result = await self._resolve(svc, self._user("free"), "paper-smart")

        assert result.model is None

    @pytest.mark.asyncio
    async def test_paid_user_keeps_the_paid_only_model(self, svc, claude_catalog):
        result = await self._resolve(svc, self._user("paid"), "paper-smart")

        assert result.model == "paper-smart"
