"""Tests for the settings routes."""

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.db.models import User, UserOAuthAccount


class TestGetConnectedAccounts:
    """Tests for GET /settings/connected-accounts"""

    async def test_returns_linked_providers(
        self, client: AsyncClient, auth_headers: dict, test_user: User
    ) -> None:
        """Returns providers the user has linked via OAuth."""
        # test_user fixture already has a github OAuth account
        resp = await client.get("/v1/settings/connected-accounts", headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert "accounts" in data
        provider_ids = [a["provider"] for a in data["accounts"]]
        assert "github" in provider_ids

    async def test_returns_empty_when_no_accounts(
        self, client: AsyncClient, db_session: AsyncSession, test_user: User
    ) -> None:
        """Returns empty list when user has no OAuth accounts."""
        # Remove the OAuth account created by the fixture
        from sqlalchemy import delete as sa_delete

        await db_session.execute(
            sa_delete(UserOAuthAccount).where(UserOAuthAccount.user_id == test_user.id)
        )
        await db_session.commit()

        # Generate fresh auth headers (test_user still exists in DB)
        from app.core.security import create_access_token

        token = create_access_token(test_user.id)
        headers = {"Authorization": f"Bearer {token}"}

        resp = await client.get("/v1/settings/connected-accounts", headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["accounts"] == []

    async def test_returns_multiple_providers(
        self,
        client: AsyncClient,
        auth_headers: dict,
        db_session: AsyncSession,
        test_user: User,
    ) -> None:
        """Returns all linked providers when user has multiple OAuth accounts."""
        # test_user already has github; add google
        oauth = UserOAuthAccount(
            user_id=test_user.id,
            provider="google",
            provider_user_id="google-sub-unique-456",
            encrypted_access_token=security.encrypt_token("google_token"),
        )
        db_session.add(oauth)
        await db_session.commit()

        resp = await client.get("/v1/settings/connected-accounts", headers=auth_headers)
        assert resp.status_code == 200
        provider_ids = [a["provider"] for a in resp.json()["accounts"]]
        assert "github" in provider_ids
        assert "google" in provider_ids

    async def test_includes_display_name(
        self,
        client: AsyncClient,
        auth_headers: dict,
        db_session: AsyncSession,
        test_user: User,
    ) -> None:
        """Each account includes a human-readable display_name."""
        # Add google to the existing github from fixture
        oauth = UserOAuthAccount(
            user_id=test_user.id,
            provider="google",
            provider_user_id="google-sub-unique-789",
            encrypted_access_token=security.encrypt_token("google_token"),
        )
        db_session.add(oauth)
        await db_session.commit()

        resp = await client.get("/v1/settings/connected-accounts", headers=auth_headers)
        accounts = resp.json()["accounts"]
        github = next(a for a in accounts if a["provider"] == "github")
        google = next(a for a in accounts if a["provider"] == "google")
        assert github["display_name"] == "GitHub"
        assert google["display_name"] == "Google Drive"

    async def test_requires_auth(self, client: AsyncClient) -> None:
        """Returns 401 without authentication."""
        resp = await client.get("/v1/settings/connected-accounts")
        assert resp.status_code == 401


class TestUpdateStorageProvider:
    """Tests for PATCH /settings/storage-provider"""

    async def test_switch_to_linked_provider(
        self,
        client: AsyncClient,
        auth_headers: dict,
        db_session: AsyncSession,
        test_user: User,
    ) -> None:
        """Switches storage provider when user has a matching OAuth account."""
        # test_user already has github OAuth account from fixture
        resp = await client.patch(
            "/v1/settings/storage-provider",
            json={"storage_provider": "github"},
            headers=auth_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["storage_provider"] == "github"

        # Verify DB was updated
        await db_session.refresh(test_user)
        assert test_user.storage_provider == "github"

    async def test_rejects_unlinked_provider(
        self,
        client: AsyncClient,
        auth_headers: dict,
        db_session: AsyncSession,
        test_user: User,
    ) -> None:
        """Returns 400 when switching to a provider with no OAuth account."""
        # test_user only has github linked, try to switch to google

        resp = await client.patch(
            "/v1/settings/storage-provider",
            json={"storage_provider": "google"},
            headers=auth_headers,
        )
        assert resp.status_code == 400
        assert "No google account connected" in resp.json()["detail"]

    async def test_rejects_invalid_provider(
        self, client: AsyncClient, auth_headers: dict
    ) -> None:
        """Returns 400 for unsupported provider values."""
        resp = await client.patch(
            "/v1/settings/storage-provider",
            json={"storage_provider": "dropbox"},
            headers=auth_headers,
        )
        assert resp.status_code == 400
        assert "Invalid storage provider" in resp.json()["detail"]

    async def test_requires_auth(self, client: AsyncClient) -> None:
        """Returns 401 without authentication."""
        resp = await client.patch(
            "/v1/settings/storage-provider",
            json={"storage_provider": "github"},
        )
        assert resp.status_code == 401

    async def test_switch_between_linked_providers(
        self,
        client: AsyncClient,
        auth_headers: dict,
        db_session: AsyncSession,
        test_user: User,
    ) -> None:
        """Switches from github to google when both are linked."""
        # test_user already has github from fixture; add google
        oauth = UserOAuthAccount(
            user_id=test_user.id,
            provider="google",
            provider_user_id="google-sub-unique-999",
            encrypted_access_token=security.encrypt_token("google_token"),
        )
        db_session.add(oauth)
        await db_session.commit()

        # Default is github, switch to google
        assert test_user.storage_provider == "github"
        resp = await client.patch(
            "/v1/settings/storage-provider",
            json={"storage_provider": "google"},
            headers=auth_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["storage_provider"] == "google"

        # Verify DB was updated
        await db_session.refresh(test_user)
        assert test_user.storage_provider == "google"


class TestLLMSettings:
    """Tests for OpenRouter model settings."""

    async def test_llm_models_include_byok_metadata(
        self, client: AsyncClient, auth_headers: dict
    ) -> None:
        resp = await client.get("/v1/settings/llm-models", headers=auth_headers)

        assert resp.status_code == 200
        models = {m["id"]: m for m in resp.json()["models"]}
        assert models["anthropic/claude-fable-5"]["requires_byok"] is True
        assert models["paper-fast"]["requires_byok"] is False
        assert models["paper-smart"]["requires_byok"] is False

    async def test_llm_models_carry_their_credit_price(
        self, client: AsyncClient, auth_headers: dict
    ) -> None:
        """The picker needs the one fact that differentiates the Paper* models."""
        resp = await client.get("/v1/settings/llm-models", headers=auth_headers)

        models = {m["id"]: m for m in resp.json()["models"]}
        assert models["paper-fast"]["credit_multiplier"] == 1.0
        assert models["paper-balanced"]["credit_multiplier"] == 2.0
        assert models["paper-smart"]["credit_multiplier"] == 3.0

    async def test_llm_models_never_leak_the_upstream_id(
        self, client: AsyncClient, auth_headers: dict
    ) -> None:
        """Which provider model serves PaperSmart is an operational detail.

        Exposing it here would make it a thing users notice changing, which is
        exactly what the alias exists to prevent.
        """
        resp = await client.get("/v1/settings/llm-models", headers=auth_headers)

        for model in resp.json()["models"]:
            assert "upstream_model" not in model

    async def test_llm_models_requires_authentication(
        self, client: AsyncClient
    ) -> None:
        # The list is now tier-filtered, so it needs to know who is asking.
        # This endpoint was anonymous before Phase B.
        resp = await client.get("/v1/settings/llm-models")

        assert resp.status_code == 401

    async def test_paid_only_model_is_hidden_from_a_free_user(
        self, client: AsyncClient, auth_headers: dict, db_session, monkeypatch
    ) -> None:
        from app.db.models import LLMModelConfig
        from app.services.config_service import ConfigService
        from app.api.routes import settings as settings_routes

        service = ConfigService()
        monkeypatch.setattr(settings_routes, "config_service", service)

        db_session.add(
            LLMModelConfig(
                model_id="vendor/premium",
                provider="opencode",
                label="Premium",
                description="Paid tier only",
                min_tier="paid",
            )
        )
        await db_session.commit()
        await service.refresh(db_session)

        resp = await client.get("/v1/settings/llm-models", headers=auth_headers)
        ids = {m["id"] for m in resp.json()["models"]}
        assert "vendor/premium" not in ids

        # Hiding it from the list is not enforcement — the PATCH path has to
        # reject it too, or a user can just send the id directly.
        patch = await client.patch(
            "/v1/settings/llm-preferences",
            json={"conversation_model": "vendor/premium"},
            headers=auth_headers,
        )
        assert patch.status_code == 422

    async def test_saved_model_that_became_paid_only_reads_back_as_default(
        self,
        client: AsyncClient,
        auth_headers: dict,
        db_session,
        test_user,
        monkeypatch,
    ) -> None:
        """A preference saved before its model went paid-only shows as unset.

        The request path already serves the default for it; the picker should
        say so instead of showing a blank selection.
        """
        from app.db.models import LLMModelConfig, UserLLMPreferences
        from app.services.config_service import ConfigService
        from app.api.routes import settings as settings_routes

        service = ConfigService()
        monkeypatch.setattr(settings_routes, "config_service", service)
        db_session.add(
            LLMModelConfig(
                model_id="vendor/premium",
                provider="anthropic",
                upstream_model="claude-sonnet-5-5",
                label="Premium",
                description="Paid tier only",
                min_tier="paid",
            )
        )
        db_session.add(
            UserLLMPreferences(
                user_id=test_user.id,
                conversation_model="vendor/premium",
                analysis_model="vendor/premium",
            )
        )
        await db_session.commit()
        await service.refresh(db_session)

        resp = await client.get("/v1/settings/llm-preferences", headers=auth_headers)

        assert resp.status_code == 200
        assert resp.json()["conversation_model"] is None
        assert resp.json()["analysis_model"] is None

    async def test_rejects_byok_model_without_openrouter_key(
        self, client: AsyncClient, auth_headers: dict
    ) -> None:
        resp = await client.patch(
            "/v1/settings/llm-preferences",
            json={
                "openrouter_key_mode": "byok",
                "conversation_model": "anthropic/claude-fable-5",
            },
            headers=auth_headers,
        )

        assert resp.status_code == 400
        assert "OpenRouter API key required for BYOK mode" in resp.json()["detail"]

    async def test_rejects_byok_model_in_app_key_mode(
        self, client: AsyncClient, auth_headers: dict
    ) -> None:
        await client.post(
            "/v1/settings/api-keys",
            json={"provider": "openrouter", "api_key": "test-key"},
            headers=auth_headers,
        )

        resp = await client.patch(
            "/v1/settings/llm-preferences",
            json={"conversation_model": "anthropic/claude-fable-5"},
            headers=auth_headers,
        )

        assert resp.status_code == 400
        assert "BYOK-only models require BYOK mode" in resp.json()["detail"]

    async def test_accepts_byok_model_with_openrouter_key(
        self, client: AsyncClient, auth_headers: dict
    ) -> None:
        await client.post(
            "/v1/settings/api-keys",
            json={"provider": "openrouter", "api_key": "test-key"},
            headers=auth_headers,
        )

        resp = await client.patch(
            "/v1/settings/llm-preferences",
            json={
                "openrouter_key_mode": "byok",
                "conversation_model": "anthropic/claude-fable-5",
            },
            headers=auth_headers,
        )

        assert resp.status_code == 200
        assert resp.json()["conversation_model"] == "anthropic/claude-fable-5"
        assert resp.json()["openrouter_key_mode"] == "byok"

    async def test_accepts_non_byok_models_without_openrouter_key(
        self, client: AsyncClient, auth_headers: dict
    ) -> None:
        resp = await client.patch(
            "/v1/settings/llm-preferences",
            json={
                "conversation_model": "paper-fast",
                "analysis_model": "paper-smart",
            },
            headers=auth_headers,
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["conversation_model"] == "paper-fast"
        assert data["analysis_model"] == "paper-smart"
        assert data["openrouter_key_mode"] == "app"

    async def test_can_switch_to_app_mode_when_byok_models_are_cleared(
        self, client: AsyncClient, auth_headers: dict
    ) -> None:
        await client.post(
            "/v1/settings/api-keys",
            json={"provider": "openrouter", "api_key": "test-key"},
            headers=auth_headers,
        )
        await client.patch(
            "/v1/settings/llm-preferences",
            json={
                "openrouter_key_mode": "byok",
                "conversation_model": "anthropic/claude-fable-5",
            },
            headers=auth_headers,
        )

        resp = await client.patch(
            "/v1/settings/llm-preferences",
            json={
                "openrouter_key_mode": "app",
                "conversation_model": None,
            },
            headers=auth_headers,
        )

        assert resp.status_code == 200
        assert resp.json()["openrouter_key_mode"] == "app"
        assert resp.json()["conversation_model"] is None
