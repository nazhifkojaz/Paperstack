"""Tests for the settings routes."""

import pytest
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


@pytest.fixture(autouse=True)
def _llm_http_client(monkeypatch):
    """The routes take the shared client from app.state, which the lifespan
    fills and these tests don't run; the provider lists are faked anyway."""
    from app.main import app

    monkeypatch.setattr(app.state, "llm_http_client", None, raising=False)


async def _connect(db_session, user, provider: str, plans=None) -> None:
    """Store a key as if it had passed its provider check."""
    from app.db.models import UserApiKey

    db_session.add(
        UserApiKey(
            user_id=user.id,
            provider=provider,
            encrypted_key=security.encrypt_token(f"{provider}-key-1234"),
            plans=plans,
        )
    )
    await db_session.commit()


class TestModelSources:
    """GET /settings/model-sources: what the pickers offer, grouped by who pays."""

    @staticmethod
    def _listing(monkeypatch):
        from app.services.upstream_models_service import UpstreamListing, UpstreamModel

        lists = {
            "openrouter": [
                UpstreamModel("openai/gpt-5.5", "OpenAI: GPT-5.5", tools=True),
                UpstreamModel("qwen/qwen3.6-plus", "Qwen: Qwen3.6 Plus", tools=False),
            ],
            "opencode": [
                UpstreamModel("glm-5.3"),
                UpstreamModel("claude-haiku-5-5"),
                UpstreamModel("omen-beta"),
            ],
            "opencode-zen": [UpstreamModel("deepseek-v4-pro")],
        }

        async def fake_list(provider, client):
            return UpstreamListing(lists[provider])

        monkeypatch.setattr("app.api.routes.settings.list_upstream_models", fake_list)

    @staticmethod
    def _by_source(resp) -> dict:
        return {g["source"]: g for g in resp.json()["sources"]}

    async def test_paperstack_first_then_sources_invite_until_connected(
        self, client: AsyncClient, auth_headers: dict, monkeypatch
    ) -> None:
        self._listing(monkeypatch)
        resp = await client.get("/v1/settings/model-sources", headers=auth_headers)

        assert resp.status_code == 200
        order = [g["source"] for g in resp.json()["sources"]]
        assert order == ["paperstack", "openrouter", "opencode-go", "opencode-zen"]
        groups = self._by_source(resp)
        paperstack = {m["id"]: m for m in groups["paperstack"]["models"]}
        assert paperstack["paper-balanced"]["credit_multiplier"] == 2.0
        assert paperstack["paper-fast"]["label"] == "PaperFast"
        # Not connected: no models, but the size of the list to invite with.
        assert groups["openrouter"]["connected"] is False
        assert groups["openrouter"]["models"] == []
        assert groups["openrouter"]["model_count"] == 2

    async def test_never_leaks_the_upstream_behind_a_paperstack_model(
        self, client: AsyncClient, auth_headers: dict, monkeypatch
    ) -> None:
        """Which provider model serves PaperSmart is an operational detail.

        Exposing it here would make it a thing users notice changing, which is
        exactly what the alias exists to prevent.
        """
        self._listing(monkeypatch)
        resp = await client.get("/v1/settings/model-sources", headers=auth_headers)

        for model in self._by_source(resp)["paperstack"]["models"]:
            assert "upstream_model" not in model
            assert model["id"].startswith("paper-")

    async def test_a_connected_key_opens_its_sources(
        self,
        client: AsyncClient,
        auth_headers: dict,
        db_session,
        test_user,
        monkeypatch,
    ) -> None:
        from app.services.model_formats import model_formats

        self._listing(monkeypatch)
        await _connect(db_session, test_user, "openrouter")
        await _connect(db_session, test_user, "opencode", plans=["go"])
        model_formats.reset()
        # Served over Messages: pickable. Refused in every format: locked.
        model_formats.record("opencode-go", "claude-haiku-5-5", "messages")
        model_formats.record("opencode-go", "omen-beta", "none")
        try:
            resp = await client.get("/v1/settings/model-sources", headers=auth_headers)
        finally:
            model_formats.reset()

        groups = self._by_source(resp)
        openrouter = {m["id"]: m for m in groups["openrouter"]["models"]}
        assert groups["openrouter"]["connected"] is True
        assert openrouter["openai/gpt-5.5"]["label"] == "OpenAI: GPT-5.5"
        assert openrouter["openai/gpt-5.5"]["tools"] is True
        go = {m["id"]: m for m in groups["opencode-go"]["models"]}
        assert go["claude-haiku-5-5"]["unsupported"] is False
        assert go["omen-beta"]["unsupported"] is True
        assert go["glm-5.3"]["unsupported"] is False
        # The format is ours to know; users see only whether they can pick it.
        assert "format" not in go["claude-haiku-5-5"]
        # The key reaches Go only.
        assert groups["opencode-zen"]["connected"] is False

    async def test_requires_authentication(self, client: AsyncClient) -> None:
        resp = await client.get("/v1/settings/model-sources")

        assert resp.status_code == 401


class TestLLMPreferences:
    """GET/PATCH /settings/llm-preferences: one pick per task, with its source."""

    async def test_defaults_to_paperfast(
        self, client: AsyncClient, auth_headers: dict
    ) -> None:
        """No pick on file reads back as the default model, never as unset."""
        resp = await client.get("/v1/settings/llm-preferences", headers=auth_headers)

        assert resp.status_code == 200
        default = {"source": "paperstack", "model": "paper-fast", "label": "PaperFast"}
        assert resp.json() == {"conversation": default, "analysis": default}

    async def test_paperstack_models_need_no_key(
        self, client: AsyncClient, auth_headers: dict
    ) -> None:
        resp = await client.patch(
            "/v1/settings/llm-preferences",
            json={
                "conversation": {"source": "paperstack", "model": "paper-fast"},
                "analysis": {"source": "paperstack", "model": "paper-smart"},
            },
            headers=auth_headers,
        )

        assert resp.status_code == 200
        assert resp.json()["conversation"] == {
            "source": "paperstack",
            "model": "paper-fast",
            "label": "PaperFast",
        }
        assert resp.json()["analysis"]["model"] == "paper-smart"

    async def test_only_the_sent_pick_changes(
        self, client: AsyncClient, auth_headers: dict
    ) -> None:
        await client.patch(
            "/v1/settings/llm-preferences",
            json={"conversation": {"source": "paperstack", "model": "paper-fast"}},
            headers=auth_headers,
        )
        resp = await client.patch(
            "/v1/settings/llm-preferences",
            json={"analysis": {"source": "paperstack", "model": "paper-smart"}},
            headers=auth_headers,
        )

        assert resp.json()["conversation"]["model"] == "paper-fast"
        assert resp.json()["analysis"]["model"] == "paper-smart"

    async def test_null_goes_back_to_the_default(
        self, client: AsyncClient, auth_headers: dict
    ) -> None:
        await client.patch(
            "/v1/settings/llm-preferences",
            json={"conversation": {"source": "paperstack", "model": "paper-smart"}},
            headers=auth_headers,
        )
        resp = await client.patch(
            "/v1/settings/llm-preferences",
            json={"conversation": None},
            headers=auth_headers,
        )

        assert resp.json()["conversation"] == {
            "source": "paperstack",
            "model": "paper-fast",
            "label": "PaperFast",
        }

    async def test_an_unset_pick_follows_the_default_in_admin(
        self,
        client: AsyncClient,
        auth_headers: dict,
        db_session,
        monkeypatch,
    ) -> None:
        """Nothing is written for an unset pick, so a new default reaches it."""
        from app.db.models import LLMModelConfig
        from app.services.config_service import ConfigService
        from app.api.routes import settings as settings_routes

        service = ConfigService()
        monkeypatch.setattr(settings_routes, "config_service", service)
        for model_id, is_default in (("paper-fast", False), ("paper-balanced", True)):
            db_session.add(
                LLMModelConfig(
                    model_id=model_id,
                    provider="opencode",
                    label=model_id,
                    description="",
                    is_provider_default=is_default,
                )
            )
        await db_session.commit()
        await service.refresh(db_session)

        resp = await client.get("/v1/settings/llm-preferences", headers=auth_headers)

        assert resp.json()["conversation"]["model"] == "paper-balanced"
        assert resp.json()["analysis"]["model"] == "paper-balanced"

    async def test_any_model_on_a_connected_key(
        self,
        client: AsyncClient,
        auth_headers: dict,
        db_session,
        test_user,
    ) -> None:
        await _connect(db_session, test_user, "openrouter")
        await _connect(db_session, test_user, "opencode", plans=["go", "zen"])

        resp = await client.patch(
            "/v1/settings/llm-preferences",
            json={
                # Not in any list we know of: provider lists lag new releases.
                "conversation": {"source": "openrouter", "model": "vendor/brand-new"},
                "analysis": {"source": "opencode-zen", "model": "deepseek-v4-pro"},
            },
            headers=auth_headers,
        )

        assert resp.status_code == 200
        assert resp.json()["conversation"] == {
            "source": "openrouter",
            "model": "vendor/brand-new",
            "label": "vendor/brand-new",
        }
        assert resp.json()["analysis"]["source"] == "opencode-zen"

    async def test_a_key_source_needs_its_key(
        self, client: AsyncClient, auth_headers: dict
    ) -> None:
        resp = await client.patch(
            "/v1/settings/llm-preferences",
            json={"conversation": {"source": "openrouter", "model": "openai/gpt-5.5"}},
            headers=auth_headers,
        )

        assert resp.status_code == 400
        assert "Connect your OpenRouter key" in resp.json()["detail"]

    async def test_an_opencode_source_needs_its_plan(
        self,
        client: AsyncClient,
        auth_headers: dict,
        db_session,
        test_user,
    ) -> None:
        await _connect(db_session, test_user, "opencode", plans=["go"])

        resp = await client.patch(
            "/v1/settings/llm-preferences",
            json={"analysis": {"source": "opencode-zen", "model": "deepseek-v4-pro"}},
            headers=auth_headers,
        )

        assert resp.status_code == 400
        assert "doesn't reach OpenCode Zen" in resp.json()["detail"]

    async def test_a_key_source_names_its_model(
        self,
        client: AsyncClient,
        auth_headers: dict,
        db_session,
        test_user,
    ) -> None:
        await _connect(db_session, test_user, "openrouter")

        resp = await client.patch(
            "/v1/settings/llm-preferences",
            json={"conversation": {"source": "openrouter", "model": None}},
            headers=auth_headers,
        )

        assert resp.status_code == 422
        assert "Pick a OpenRouter model" in resp.json()["detail"]

    async def test_a_model_known_not_to_work_is_refused(
        self,
        client: AsyncClient,
        auth_headers: dict,
        db_session,
        test_user,
    ) -> None:
        from app.services.model_formats import model_formats

        await _connect(db_session, test_user, "opencode", plans=["go"])
        model_formats.reset()
        model_formats.record("opencode-go", "gpt-6-luna", "none")
        try:
            resp = await client.patch(
                "/v1/settings/llm-preferences",
                json={"conversation": {"source": "opencode-go", "model": "gpt-6-luna"}},
                headers=auth_headers,
            )
        finally:
            model_formats.reset()

        assert resp.status_code == 422
        assert "can't be used here yet" in resp.json()["detail"]

    async def test_paid_only_model_is_refused_for_a_free_user(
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

        # The picker shows it, marked paid-only; the API is what enforces it.
        resp = await client.patch(
            "/v1/settings/llm-preferences",
            json={"conversation": {"source": "paperstack", "model": "vendor/premium"}},
            headers=auth_headers,
        )
        assert resp.status_code == 422

    async def test_saved_model_that_became_paid_only_reads_back_as_default(
        self,
        client: AsyncClient,
        auth_headers: dict,
        db_session,
        test_user,
        monkeypatch,
    ) -> None:
        """A preference saved before its model went paid-only shows the default.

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
                model_id="paper-fast",
                provider="opencode",
                label="PaperFast",
                description="Free",
                is_provider_default=True,
            )
        )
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
        assert resp.json()["conversation"] == {
            "source": "paperstack",
            "model": "paper-fast",
            "label": "PaperFast",
        }
        assert resp.json()["analysis"]["model"] == "paper-fast"
