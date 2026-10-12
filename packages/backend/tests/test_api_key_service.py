"""Unit tests for API key resolution and quota management service."""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from app.services.api_key_service import ApiKeyService
from app.services.exceptions import (
    ApiKeyNotFoundError,
    KeyNotConnectedError,
    ModelUnavailableForUser,
)


def _db_with_key(key: str | None, plans=None):
    """A session double whose one lookup finds the user's key row (or none)."""
    from app.core.security import encrypt_token

    row = None
    if key is not None:
        row = MagicMock()
        row.encrypted_key = encrypt_token(key)
        row.plans = plans
    result = MagicMock()
    result.scalar_one_or_none.return_value = row
    db = AsyncMock()
    db.execute = AsyncMock(return_value=result)
    return db


class TestResolveBySource:
    """Each pick names who pays; the resolver follows it."""

    @pytest.fixture
    def svc(self):
        return ApiKeyService()

    @pytest.fixture
    def mock_user(self):
        user = MagicMock()
        user.id = "test-user-id"
        user.tier = "free"
        return user

    @pytest.mark.asyncio
    async def test_paperstack_uses_our_key_even_when_the_user_has_one(
        self, svc, mock_user
    ):
        db = _db_with_key("user-own-key")
        with patch("app.services.api_key_service.settings") as mock_settings:
            mock_settings.OPENCODE_API_KEY = "opencode-key"
            result = await svc.resolve_for_chat(
                mock_user, db, preferred_model="paper-fast", source="paperstack"
            )

        assert result.provider == "opencode"
        assert result.api_key == "opencode-key"
        assert result.is_in_house is True
        assert result.model == "paper-fast"
        db.execute.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_retired_id_self_heals_to_the_default(self, svc, mock_user):
        with patch("app.services.api_key_service.settings") as mock_settings:
            mock_settings.OPENCODE_API_KEY = "opencode-key"
            result = await svc.resolve_for_chat(
                mock_user,
                AsyncMock(),
                preferred_model="nvidia/nemotron-3.5-lightning:free",
            )

        assert result.provider == "opencode"
        assert result.model is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "source, stored_as",
        [
            ("openrouter", "openrouter"),
            ("opencode-go", "opencode"),
            ("opencode-zen", "opencode"),
        ],
    )
    async def test_an_own_key_source_uses_the_users_key_and_model(
        self, svc, mock_user, source, stored_as
    ):
        db = _db_with_key("user-own-key", plans=["go", "zen"])
        lookup = AsyncMock(wraps=svc.get_user_key)
        svc.get_user_key = lookup

        result = await svc.resolve_for_explain(
            mock_user, db, preferred_model="vendor/anything", source=source
        )

        assert result.provider == source
        assert result.api_key == "user-own-key"
        assert result.is_in_house is False
        # Any id: the user picked it from the provider's own list.
        assert result.model == "vendor/anything"
        # One OpenCode key pays for both of its plans.
        assert lookup.await_args.args[1] == stored_as

    @pytest.mark.asyncio
    async def test_an_own_key_source_without_the_key_says_connect_it(
        self, svc, mock_user
    ):
        with pytest.raises(KeyNotConnectedError) as exc:
            await svc.resolve_for_chat(
                mock_user,
                _db_with_key(None),
                preferred_model="openai/gpt-5.5",
                source="openrouter",
            )

        # Still an ApiKeyNotFoundError, so the route's 402 mapping holds.
        assert isinstance(exc.value, ApiKeyNotFoundError)
        assert "no OpenRouter key is connected" in str(exc.value)

    @pytest.mark.asyncio
    async def test_a_model_known_not_to_work_is_refused_before_calling(
        self, svc, mock_user
    ):
        from app.services.model_formats import model_formats

        model_formats.reset()
        model_formats.record("opencode-zen", "gpt-6-luna", "none")
        try:
            with pytest.raises(ModelUnavailableForUser):
                await svc.resolve_for_chat(
                    mock_user,
                    _db_with_key("user-own-key", plans=["zen"]),
                    preferred_model="gpt-6-luna",
                    source="opencode-zen",
                )
        finally:
            model_formats.reset()

    @pytest.mark.asyncio
    async def test_a_model_on_another_format_is_not_refused(self, svc, mock_user):
        # gpt-6-luna is served over Responses: the dispatcher speaks it.
        from app.services.model_formats import model_formats

        model_formats.reset()
        model_formats.record("opencode-zen", "gpt-6-luna", "responses")
        try:
            resolution = await svc.resolve_for_chat(
                mock_user,
                _db_with_key("user-own-key", plans=["zen"]),
                preferred_model="gpt-6-luna",
                source="opencode-zen",
            )
        finally:
            model_formats.reset()
        assert resolution.model == "gpt-6-luna"

    @pytest.mark.asyncio
    async def test_an_own_key_source_with_no_model_serves_the_default(
        self, svc, mock_user
    ):
        # The schema forbids it; a row that got here anyway still gets an answer.
        with patch("app.services.api_key_service.settings") as mock_settings:
            mock_settings.OPENCODE_API_KEY = "opencode-key"
            result = await svc.resolve_for_chat(
                mock_user, AsyncMock(), preferred_model=None, source="openrouter"
            )

        assert result.provider == "opencode"
        assert result.model is None

    @pytest.mark.asyncio
    async def test_no_opencode_key_on_the_server_raises_not_found(self, svc, mock_user):
        with patch("app.services.api_key_service.settings") as mock_settings:
            mock_settings.OPENCODE_API_KEY = None

            with pytest.raises(ApiKeyNotFoundError):
                await svc.resolve_for_chat(mock_user, AsyncMock())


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
