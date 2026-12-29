"""Tests for the /v1/admin surface.

Weighted toward the guards rather than the happy paths: the console's whole
value is that it changes production behaviour without a deploy, which is also
exactly what makes a missing guard expensive.
"""

from datetime import datetime, timezone
from typing import AsyncGenerator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.db.models import AdminAuditLog, AppSetting, LLMModelConfig, User
from app.main import app
from app.services.config_service import ConfigService


@pytest_asyncio.fixture
async def platform_admin(db_session) -> User:
    """A user with role='admin'.

    Distinct from conftest's ``admin_client``, which despite the name is just a
    plain authenticated client whose user happens to be called "Admin User".
    """
    from app.core import security

    now = datetime.now(timezone.utc)
    user = User(
        github_id=424242,
        github_login="platform-admin",
        display_name="Platform Admin",
        email="platform-admin@example.com",
        role="admin",
        access_token=security.encrypt_token("gh_admin"),
        created_at=now,
        updated_at=now,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest_asyncio.fixture
async def admin_api(db_session, platform_admin) -> AsyncGenerator[AsyncClient, None]:
    from app.api import deps

    async def override_get_db():
        yield db_session

    async def override_current_user():
        return platform_admin

    app.dependency_overrides[deps.get_db] = override_get_db
    app.dependency_overrides[deps.get_current_user] = override_current_user
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as ac:
            yield ac
    finally:
        app.dependency_overrides = {}


@pytest_asyncio.fixture
async def isolated_config(monkeypatch):
    """Per-test ConfigService so cache state cannot leak between tests.

    Teardown restores the ``settings`` object. Applying an override writes to
    the process-wide singleton, which the db_session savepoint rollback cannot
    undo — without this, a test that sets RECOMMENDATIONS_MAX_BACKFILL leaves it set for
    every test that runs afterwards.
    """
    service = ConfigService()
    for module in (
        "app.api.routes.admin_models",
        "app.api.routes.admin_tiers",
        "app.api.routes.admin_settings",
        "app.api.routes.settings",
    ):
        monkeypatch.setattr(f"{module}.config_service", service)
    try:
        yield service
    finally:
        service.restore_settings()


@pytest.mark.asyncio
class TestAuthorization:
    async def test_non_admin_gets_403_on_every_admin_route(self, client, auth_headers):
        for method, path in [
            ("get", "/v1/admin/models"),
            ("post", "/v1/admin/models"),
            ("get", "/v1/admin/upstream-models/opencode"),
            ("get", "/v1/admin/tiers"),
            ("patch", "/v1/admin/tiers"),
            ("get", "/v1/admin/users"),
            ("get", "/v1/admin/settings"),
            ("patch", "/v1/admin/settings"),
            ("get", "/v1/admin/audit"),
            ("get", "/v1/admin/dashboard/overview"),
            ("get", "/v1/admin/dashboard/usage"),
            ("get", "/v1/admin/dashboard/models"),
            ("get", "/v1/admin/dashboard/users/top"),
        ]:
            kwargs = {"headers": auth_headers}
            if method != "get":
                kwargs["json"] = {}
            resp = await getattr(client, method)(path, **kwargs)
            assert resp.status_code == 403, f"{method.upper()} {path} was not 403"

    async def test_anonymous_gets_401(self, client):
        resp = await client.get("/v1/admin/models")
        assert resp.status_code == 401


@pytest.mark.asyncio
class TestModelCatalog:
    async def test_create_then_list(self, admin_api, isolated_config):
        resp = await admin_api.post(
            "/v1/admin/models",
            json={
                "model_id": "vendor/new",
                "provider": "opencode",
                "label": "New",
                "description": "added by admin",
            },
        )
        assert resp.status_code == 201

        listed = await admin_api.get("/v1/admin/models")
        assert "vendor/new" in {m["model_id"] for m in listed.json()["models"]}

    async def test_created_model_is_immediately_usable(
        self, admin_api, isolated_config
    ):
        """The whole point of the console: no redeploy needed.

        Creating a model must refresh the cache, or the row exists and the app
        keeps rejecting it.
        """
        await admin_api.post(
            "/v1/admin/models",
            json={
                "model_id": "vendor/live",
                "provider": "opencode",
                "label": "Live",
            },
        )
        assert "vendor/live" in isolated_config.all_model_ids()

    async def test_duplicate_model_id_returns_409(self, admin_api, isolated_config):
        body = {
            "model_id": "vendor/dupe",
            "provider": "opencode",
            "label": "Dupe",
        }
        assert (await admin_api.post("/v1/admin/models", json=body)).status_code == 201
        assert (await admin_api.post("/v1/admin/models", json=body)).status_code == 409

    async def test_invalid_provider_is_rejected(self, admin_api, isolated_config):
        resp = await admin_api.post(
            "/v1/admin/models",
            json={"model_id": "x", "provider": "anthropic-direct", "label": "X"},
        )
        assert resp.status_code == 422

    async def test_supports_tools_toggle_round_trip(
        self, admin_api, isolated_config, db_session
    ):
        """The agent-harness capability flag is editable and cache-visible."""
        created = await admin_api.post(
            "/v1/admin/models",
            json={
                "model_id": "vendor/toolful",
                "provider": "opencode",
                "label": "Toolful",
                "supports_tools": True,
            },
        )
        assert created.status_code == 201
        assert created.json()["supports_tools"] is True
        assert isolated_config.model_supports_tools("vendor/toolful") is True

        model_uuid = created.json()["id"]
        patched = await admin_api.patch(
            f"/v1/admin/models/{model_uuid}",
            json={"supports_tools": False},
        )
        assert patched.status_code == 200
        assert patched.json()["supports_tools"] is False
        # The PATCH refreshed the cache (isolated_config is the admin module's
        # config service), so the running app sees the downgrade immediately.
        assert isolated_config.model_supports_tools("vendor/toolful") is False

    async def test_upstream_alias_round_trip(self, admin_api, isolated_config):
        """Re-pointing a branded model must not need a deploy.

        This is the whole benefit of the alias: the id users have stored in
        their preferences stays put while what goes on the wire moves.
        """
        created = await admin_api.post(
            "/v1/admin/models",
            json={
                "model_id": "paper-test",
                "provider": "opencode",
                "label": "PaperTest",
                "upstream_model": "vendor/original",
            },
        )
        assert created.status_code == 201
        assert created.json()["upstream_model"] == "vendor/original"
        assert isolated_config.upstream_model_for("paper-test") == "vendor/original"

        model_uuid = created.json()["id"]
        patched = await admin_api.patch(
            f"/v1/admin/models/{model_uuid}",
            json={"upstream_model": "vendor/successor"},
        )
        assert patched.status_code == 200
        assert patched.json()["model_id"] == "paper-test"
        assert isolated_config.upstream_model_for("paper-test") == "vendor/successor"

        # Explicit null clears the alias: the id goes upstream as-is again.
        cleared = await admin_api.patch(
            f"/v1/admin/models/{model_uuid}", json={"upstream_model": None}
        )
        assert cleared.status_code == 200
        assert cleared.json()["upstream_model"] is None
        assert isolated_config.upstream_model_for("paper-test") == "paper-test"

    async def test_credit_multiplier_round_trip(self, admin_api, isolated_config):
        created = await admin_api.post(
            "/v1/admin/models",
            json={
                "model_id": "paper-priced",
                "provider": "opencode",
                "label": "Priced",
                "credit_multiplier": 3.0,
            },
        )
        assert created.status_code == 201
        assert created.json()["credit_multiplier"] == 3.0
        assert isolated_config.credit_multiplier_for("paper-priced") == 3.0

        patched = await admin_api.patch(
            f"/v1/admin/models/{created.json()['id']}",
            json={"credit_multiplier": 1.5},
        )
        assert patched.status_code == 200
        assert isolated_config.credit_multiplier_for("paper-priced") == 1.5

    async def test_credit_multiplier_must_be_positive(self, admin_api, isolated_config):
        """A zero or negative price would make a model free or refund credits."""
        for bad in (0, -1):
            resp = await admin_api.post(
                "/v1/admin/models",
                json={
                    "model_id": f"paper-bad-{bad}",
                    "provider": "opencode",
                    "label": "Bad",
                    "credit_multiplier": bad,
                },
            )
            assert resp.status_code == 422, bad

    async def test_credit_multiplier_must_fit_the_column(
        self, admin_api, isolated_config
    ):
        """Numeric(6, 2) plus a `> 0` check is 0.01 to 9999.99, not "any > 0".

        0.001 rounds to 0.00 and trips the check, which the route could only
        report as "model already exists"; 10000 overflows into a DataError,
        which is not an IntegrityError and escaped as a 500.
        """
        for bad in (0.001, 10000, 99999.99):
            resp = await admin_api.post(
                "/v1/admin/models",
                json={
                    "model_id": f"paper-oob-{bad}",
                    "provider": "opencode",
                    "label": "Out of bounds",
                    "credit_multiplier": bad,
                },
            )
            assert resp.status_code == 422, bad

    async def test_patch_rejects_null_for_a_not_null_column(
        self, admin_api, isolated_config
    ):
        """Only upstream_model treats null as "clear me".

        An explicit null on any other field got as far as the commit: after
        the audit entry, before config_service.refresh — so the 500 also lost
        whatever else the same request was changing.
        """
        created = await admin_api.post(
            "/v1/admin/models",
            json={
                "model_id": "paper-nullable",
                "provider": "opencode",
                "label": "Nullable",
                "upstream_model": "vendor/first",
            },
        )
        model_uuid = created.json()["id"]

        resp = await admin_api.patch(
            f"/v1/admin/models/{model_uuid}",
            json={"upstream_model": "vendor/second", "credit_multiplier": None},
        )

        assert resp.status_code == 422
        # The rejected request changed nothing, alias included.
        assert isolated_config.upstream_model_for("paper-nullable") == "vendor/first"

    async def test_the_catalog_refuses_other_providers(
        self, admin_api, isolated_config
    ):
        """The catalog is the models on our keys.

        Users on their own key pick straight from OpenCode's list, so there is
        nothing for an admin to add there.
        """
        resp = await admin_api.post(
            "/v1/admin/models",
            json={
                "model_id": "vendor/byok",
                "provider": "opencode-zen",
                "label": "BYOK",
            },
        )
        assert resp.status_code == 422

    async def test_new_model_defaults_to_no_alias_at_neutral_price(
        self, admin_api, isolated_config
    ):
        created = await admin_api.post(
            "/v1/admin/models",
            json={
                "model_id": "vendor/plain",
                "provider": "opencode",
                "label": "Plain",
            },
        )
        assert created.json()["upstream_model"] is None
        assert created.json()["credit_multiplier"] == 1.0

    async def test_only_one_provider_default_survives(
        self, admin_api, isolated_config, db_session
    ):
        first = await admin_api.post(
            "/v1/admin/models",
            json={
                "model_id": "vendor/a",
                "provider": "opencode",
                "label": "A",
                "is_provider_default": True,
            },
        )
        await admin_api.post(
            "/v1/admin/models",
            json={
                "model_id": "vendor/b",
                "provider": "opencode",
                "label": "B",
                "is_provider_default": True,
            },
        )

        rows = (
            (
                await db_session.execute(
                    select(LLMModelConfig).where(
                        LLMModelConfig.provider == "opencode",
                        LLMModelConfig.is_provider_default.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1
        assert rows[0].model_id == "vendor/b"
        assert first.status_code == 201

    async def test_cannot_disable_the_provider_default(
        self, admin_api, isolated_config
    ):
        created = await admin_api.post(
            "/v1/admin/models",
            json={
                "model_id": "vendor/default",
                "provider": "opencode",
                "label": "Default",
                "is_provider_default": True,
            },
        )
        await admin_api.post(
            "/v1/admin/models",
            json={"model_id": "vendor/other", "provider": "opencode", "label": "Other"},
        )

        resp = await admin_api.patch(
            f"/v1/admin/models/{created.json()['id']}", json={"enabled": False}
        )
        assert resp.status_code == 400
        assert "provider default" in resp.json()["detail"]

    async def test_delete_clears_orphaned_user_preferences(
        self, admin_api, isolated_config, db_session, test_user
    ):
        """No FK protects these references, so the route must clear them."""
        from app.db.models import UserLLMPreferences

        created = await admin_api.post(
            "/v1/admin/models",
            json={
                "model_id": "vendor/doomed",
                "provider": "opencode",
                "label": "Doomed",
            },
        )
        db_session.add(
            UserLLMPreferences(
                user_id=test_user.id,
                conversation_model="vendor/doomed",
                analysis_model="vendor/doomed",
            )
        )
        await db_session.commit()

        resp = await admin_api.delete(f"/v1/admin/models/{created.json()['id']}")
        assert resp.status_code == 204

        prefs = (
            await db_session.execute(
                select(UserLLMPreferences).where(
                    UserLLMPreferences.user_id == test_user.id
                )
            )
        ).scalar_one()
        await db_session.refresh(prefs)
        assert prefs.conversation_model is None
        assert prefs.analysis_model is None

    async def test_reorder_sets_sort_order(self, admin_api, isolated_config):
        ids = []
        for name in ("a", "b", "c"):
            resp = await admin_api.post(
                "/v1/admin/models",
                json={
                    "model_id": f"vendor/{name}",
                    "provider": "opencode",
                    "label": name.upper(),
                },
            )
            ids.append(resp.json()["id"])

        reversed_ids = list(reversed(ids))
        resp = await admin_api.patch(
            "/v1/admin/models/reorder", json={"ordered_ids": reversed_ids}
        )
        assert resp.status_code == 200

        by_id = {m["id"]: m["sort_order"] for m in resp.json()["models"]}
        assert [by_id[i] for i in reversed_ids] == [0, 1, 2]


@pytest.mark.asyncio
class TestTierQuotas:
    async def test_list_fills_gaps_with_defaults(self, admin_api, isolated_config):
        resp = await admin_api.get("/v1/admin/tiers")
        assert resp.status_code == 200
        quotas = resp.json()["quotas"]
        # One budget per tier now, not five per-feature counters.
        assert {(q["tier"], q["feature"]) for q in quotas} == {
            ("free", "daily_credits"),
            ("paid", "daily_credits"),
            ("free", "storage_mb"),
            ("paid", "storage_mb"),
        }
        # Unseeded pairs fall back to the env default rather than showing blank.
        assert all(q["daily_limit"] > 0 for q in quotas)

    async def test_update_takes_effect_in_the_cache(self, admin_api, isolated_config):
        resp = await admin_api.patch(
            "/v1/admin/tiers",
            json={
                "quotas": [
                    {"tier": "free", "feature": "daily_credits", "daily_limit": 7}
                ]
            },
        )
        assert resp.status_code == 200
        assert isolated_config.tier_quota("free", "daily_credits") == 7

    async def test_unknown_feature_is_rejected(self, admin_api, isolated_config):
        resp = await admin_api.patch(
            "/v1/admin/tiers",
            json={
                "quotas": [{"tier": "free", "feature": "telepathy", "daily_limit": 5}]
            },
        )
        assert resp.status_code == 422

    async def test_negative_limits_below_unlimited_are_rejected(
        self, admin_api, isolated_config
    ):
        resp = await admin_api.patch(
            "/v1/admin/tiers",
            json={
                "quotas": [
                    {"tier": "free", "feature": "daily_credits", "daily_limit": -5}
                ]
            },
        )
        assert resp.status_code == 422


@pytest.mark.asyncio
class TestUserManagement:
    async def test_list_and_search(self, admin_api, test_user):
        resp = await admin_api.get("/v1/admin/users", params={"q": "Test User"})
        assert resp.status_code == 200
        assert str(test_user.id) in {u["id"] for u in resp.json()["users"]}

    async def test_response_never_exposes_credentials(self, admin_api, test_user):
        resp = await admin_api.get("/v1/admin/users")
        allowed = {"id", "email", "display_name", "role", "tier", "created_at"}
        for user in resp.json()["users"]:
            assert set(user) == allowed

    async def test_promote_to_paid(self, admin_api, test_user, db_session):
        resp = await admin_api.patch(
            f"/v1/admin/users/{test_user.id}", json={"tier": "paid"}
        )
        assert resp.status_code == 200
        assert resp.json()["tier"] == "paid"

    async def test_admin_cannot_demote_themselves(self, admin_api, platform_admin):
        # One click would otherwise leave the instance with zero admins and no
        # in-app recovery.
        resp = await admin_api.patch(
            f"/v1/admin/users/{platform_admin.id}", json={"role": "user"}
        )
        assert resp.status_code == 400
        assert "your own role" in resp.json()["detail"]

    async def test_admin_can_still_change_their_own_tier(
        self, admin_api, platform_admin
    ):
        # Only the role is protected — an admin dropping to the free tier to
        # reproduce a free-user bug is the whole reason role and tier are
        # separate columns.
        resp = await admin_api.patch(
            f"/v1/admin/users/{platform_admin.id}", json={"tier": "free"}
        )
        assert resp.status_code == 200

    async def test_reset_quota_restores_the_budget(
        self, admin_api, test_user, db_session
    ):
        from app.db.models import UserUsageQuota

        resp = await admin_api.post(f"/v1/admin/users/{test_user.id}/reset-quota")
        assert resp.status_code == 200

        row = (
            await db_session.execute(
                select(UserUsageQuota).where(UserUsageQuota.user_id == test_user.id)
            )
        ).scalar_one()
        await db_session.refresh(row)
        assert row.credit_balance_millis > 0

    async def test_unknown_user_returns_404(self, admin_api):
        resp = await admin_api.patch(
            "/v1/admin/users/00000000-0000-0000-0000-000000000000",
            json={"tier": "paid"},
        )
        assert resp.status_code == 404


@pytest.mark.asyncio
class TestRuntimeSettings:
    async def test_secrets_are_not_listed(self, admin_api, isolated_config):
        resp = await admin_api.get("/v1/admin/settings")
        keys = {s["key"] for s in resp.json()["settings"]}

        for secret in (
            "JWT_SECRET",
            "ENCRYPTION_KEY",
            "DATABASE_URL",
            "GITHUB_CLIENT_SECRET",
            "GOOGLE_CLIENT_SECRET",
            "OPENCODE_API_KEY",
        ):
            assert secret not in keys

    async def test_non_allowlisted_key_is_rejected(self, admin_api, isolated_config):
        resp = await admin_api.patch(
            "/v1/admin/settings", json={"values": {"JWT_SECRET": "pwned"}}
        )
        assert resp.status_code == 422
        assert "Not editable" in resp.json()["detail"]

    async def test_override_applies_to_the_live_settings_object(
        self, admin_api, isolated_config, monkeypatch
    ):
        from app.core.config import settings as app_settings

        monkeypatch.setattr(app_settings, "RECOMMENDATIONS_MAX_BACKFILL", 50)

        resp = await admin_api.patch(
            "/v1/admin/settings", json={"values": {"RECOMMENDATIONS_MAX_BACKFILL": 25}}
        )
        assert resp.status_code == 200
        assert app_settings.RECOMMENDATIONS_MAX_BACKFILL == 25

    async def test_clearing_an_override_restores_the_default(
        self, admin_api, isolated_config, monkeypatch, db_session
    ):
        from app.core.config import settings as app_settings

        monkeypatch.setattr(app_settings, "RECOMMENDATIONS_MAX_BACKFILL", 50)
        await admin_api.patch(
            "/v1/admin/settings", json={"values": {"RECOMMENDATIONS_MAX_BACKFILL": 25}}
        )
        assert app_settings.RECOMMENDATIONS_MAX_BACKFILL == 25

        await admin_api.patch(
            "/v1/admin/settings",
            json={"values": {"RECOMMENDATIONS_MAX_BACKFILL": None}},
        )

        assert app_settings.RECOMMENDATIONS_MAX_BACKFILL == 50
        stored = (await db_session.execute(select(AppSetting))).scalars().all()
        assert "RECOMMENDATIONS_MAX_BACKFILL" not in {s.key for s in stored}

    async def test_out_of_range_value_is_rejected(self, admin_api, isolated_config):
        resp = await admin_api.patch(
            "/v1/admin/settings",
            json={"values": {"RECOMMENDATIONS_MAX_BACKFILL": 100_000}},
        )
        assert resp.status_code == 422

    async def test_bool_is_not_accepted_as_a_number(self, admin_api, isolated_config):
        # bool is a subclass of int in Python, so True would otherwise pass as 1.
        resp = await admin_api.patch(
            "/v1/admin/settings",
            json={"values": {"RECOMMENDATIONS_MAX_BACKFILL": True}},
        )
        assert resp.status_code == 422

    async def test_invalid_choice_is_rejected(self, admin_api, isolated_config):
        resp = await admin_api.patch(
            "/v1/admin/settings",
            json={"values": {"ANTHROPIC_EFFORT": "maximum"}},
        )
        assert resp.status_code == 422


@pytest.mark.asyncio
class TestAuditLog:
    async def test_mutations_are_recorded(
        self, admin_api, isolated_config, db_session, platform_admin
    ):
        await admin_api.post(
            "/v1/admin/models",
            json={
                "model_id": "vendor/audited",
                "provider": "opencode",
                "label": "Audited",
            },
        )

        entries = (
            (
                await db_session.execute(
                    select(AdminAuditLog).where(AdminAuditLog.action == "model.create")
                )
            )
            .scalars()
            .all()
        )
        assert len(entries) == 1
        assert entries[0].actor_user_id == platform_admin.id
        assert entries[0].actor_email == platform_admin.email
        assert entries[0].after["model_id"] == "vendor/audited"

    async def test_audit_endpoint_returns_newest_first(
        self, admin_api, isolated_config
    ):
        for name in ("one", "two"):
            await admin_api.post(
                "/v1/admin/models",
                json={
                    "model_id": f"vendor/{name}",
                    "provider": "opencode",
                    "label": name,
                },
            )

        resp = await admin_api.get("/v1/admin/audit", params={"action": "model.create"})
        assert resp.status_code == 200
        assert resp.json()["total"] == 2

    async def test_diff_is_scoped_to_what_changed(
        self, admin_api, isolated_config, db_session
    ):
        """`before` and `after` must cover the same keys.

        Snapshotting the whole table into `before` while `after` holds only the
        submitted subset makes the audit diff claim every untouched row was
        removed — actively misleading in the one artifact whose job is to be an
        accurate record.
        """
        for limit in (11, 12):
            await admin_api.patch(
                "/v1/admin/tiers",
                json={
                    "quotas": [
                        {
                            "tier": "free",
                            "feature": "daily_credits",
                            "daily_limit": limit,
                        }
                    ]
                },
            )

        entries = (
            (
                await db_session.execute(
                    select(AdminAuditLog)
                    .where(AdminAuditLog.action == "tier_quota.update")
                    .order_by(AdminAuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )
        latest = entries[-1]
        assert set(latest.after) == {"free/daily_credits"}
        assert set(latest.before) <= {"free/daily_credits"}
        assert latest.before["free/daily_credits"] == 11
        assert latest.after["free/daily_credits"] == 12

    async def test_settings_diff_is_scoped_to_what_changed(
        self, admin_api, isolated_config, db_session
    ):
        await admin_api.patch(
            "/v1/admin/settings", json={"values": {"RECOMMENDATIONS_MAX_BACKFILL": 30}}
        )
        await admin_api.patch(
            "/v1/admin/settings", json={"values": {"EXPLAIN_TOP_K": 6}}
        )

        entries = (
            (
                await db_session.execute(
                    select(AdminAuditLog)
                    .where(AdminAuditLog.action == "setting.update")
                    .order_by(AdminAuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )
        # The second edit must not mention the first key at all.
        assert "RECOMMENDATIONS_MAX_BACKFILL" not in entries[-1].before
        assert "RECOMMENDATIONS_MAX_BACKFILL" not in entries[-1].after

    async def test_secret_shaped_keys_are_scrubbed(self, db_session, platform_admin):
        from app.services.audit_service import record_admin_action

        record_admin_action(
            db_session,
            actor=platform_admin,
            action="test.scrub",
            target_type="test",
            after={"api_key": "sk-live-123", "pool_size": 10},
        )
        await db_session.commit()

        entry = (
            await db_session.execute(
                select(AdminAuditLog).where(AdminAuditLog.action == "test.scrub")
            )
        ).scalar_one()
        assert entry.after["api_key"] == "***redacted***"
        assert entry.after["pool_size"] == 10


@pytest.mark.asyncio
class TestClaudeRepoint:
    """The console edits the Claude rollout needs: provider, tier, fallback.

    OpenCode and Claude rows are one app-key pool, so a row moves between them
    the way an alias already moves between two OpenCode models.
    """

    @staticmethod
    async def _create(admin_api, **body):
        payload = {"label": "Model", **body}
        resp = await admin_api.post("/v1/admin/models", json=payload)
        assert resp.status_code == 201, resp.text
        return resp.json()

    async def test_opencode_row_moves_to_claude_and_back(
        self, admin_api, isolated_config
    ):
        row = await self._create(
            admin_api,
            model_id="paper-x",
            provider="opencode",
            upstream_model="glm-5.3",
        )

        moved = await admin_api.patch(
            f"/v1/admin/models/{row['id']}",
            json={
                "provider": "anthropic",
                "upstream_model": "claude-sonnet-5-5",
                "fallback_model": "glm-5.3",
                "min_tier": "paid",
            },
        )

        assert moved.status_code == 200, moved.text
        body = moved.json()
        assert (body["provider"], body["upstream_model"], body["fallback_model"]) == (
            "anthropic",
            "claude-sonnet-5-5",
            "glm-5.3",
        )
        assert body["min_tier"] == "paid"
        # Live without a redeploy: the cache saw the edit.
        assert isolated_config.provider_for("paper-x") == "anthropic"
        assert isolated_config.fallback_model_for("paper-x") == "glm-5.3"

        back = await admin_api.patch(
            f"/v1/admin/models/{row['id']}",
            json={"provider": "opencode", "fallback_model": None},
        )
        assert back.status_code == 200
        assert back.json()["provider"] == "opencode"
        assert back.json()["fallback_model"] is None

    async def test_app_key_rows_cannot_move_to_another_provider(
        self, admin_api, isolated_config
    ):
        row = await self._create(admin_api, model_id="vendor/app", provider="opencode")

        resp = await admin_api.patch(
            f"/v1/admin/models/{row['id']}", json={"provider": "opencode-zen"}
        )

        assert resp.status_code == 422

    async def test_fallback_cannot_name_a_claude_served_model(
        self, admin_api, isolated_config
    ):
        await self._create(
            admin_api,
            model_id="paper-claude",
            provider="anthropic",
            upstream_model="claude-haiku-5-5",
        )

        resp = await admin_api.post(
            "/v1/admin/models",
            json={
                "model_id": "paper-y",
                "provider": "anthropic",
                "label": "Y",
                "fallback_model": "paper-claude",
            },
        )

        assert resp.status_code == 422
        assert "served by Claude" in resp.json()["detail"]

    async def test_the_default_moves_to_claude_and_stays_the_default(
        self, admin_api, isolated_config, db_session
    ):
        from sqlalchemy import update

        from app.db.models import LLMModelConfig

        await db_session.execute(
            update(LLMModelConfig).values(is_provider_default=False)
        )
        fast = await self._create(
            admin_api,
            model_id="paper-fast-x",
            provider="opencode",
            is_provider_default=True,
        )
        await self._create(admin_api, model_id="paper-balanced-x", provider="opencode")

        moved = await admin_api.patch(
            f"/v1/admin/models/{fast['id']}",
            json={"provider": "anthropic", "upstream_model": "claude-haiku-5-5"},
        )
        assert moved.status_code == 200
        assert moved.json()["is_provider_default"] is True
        assert isolated_config.default_model_for("opencode") == "paper-fast-x"

        # One default per pool, not per provider: flagging an OpenCode row
        # clears the Claude one.
        await self._create(
            admin_api,
            model_id="paper-new-default",
            provider="opencode",
            is_provider_default=True,
        )
        listed = {
            m["model_id"]: m["is_provider_default"]
            for m in (await admin_api.get("/v1/admin/models")).json()["models"]
        }
        assert listed["paper-fast-x"] is False
        assert listed["paper-new-default"] is True


@pytest.mark.asyncio
class TestUpstreamModels:
    """The provider listings behind the console's model pickers."""

    @pytest.fixture
    def listing(self, monkeypatch):
        from app.api import deps
        from app.services.upstream_models_service import UpstreamListing, UpstreamModel

        seen = []

        async def fake_list(provider, client):
            seen.append(provider)
            if provider == "anthropic":
                return UpstreamListing([], "ANTHROPIC_API_KEY isn't set on the server.")
            return UpstreamListing(
                [UpstreamModel("glm-5.3"), UpstreamModel("old", "Old", deprecated=True)]
            )

        async def no_client():
            yield None

        monkeypatch.setattr(
            "app.api.routes.admin_models.list_upstream_models", fake_list
        )
        app.dependency_overrides[deps.get_llm_http_client] = no_client
        return seen

    async def test_opencode_listing_names_the_global_fallback(
        self, admin_api, listing, monkeypatch
    ):
        from app.core.config import settings

        monkeypatch.setattr(settings, "OPENCODE_FALLBACK_MODEL", "deepseek-v4-flash")
        resp = await admin_api.get("/v1/admin/upstream-models/opencode")

        assert resp.status_code == 200
        assert resp.json() == {
            "provider": "opencode",
            "models": [
                {
                    "id": "glm-5.3",
                    "name": None,
                    "deprecated": False,
                    "format": None,
                    "unsupported": False,
                },
                {
                    "id": "old",
                    "name": "Old",
                    "deprecated": True,
                    "format": None,
                    "unsupported": False,
                },
            ],
            "error": None,
            "global_fallback": "deepseek-v4-flash",
        }

    async def test_a_provider_error_is_a_200_with_the_reason(self, admin_api, listing):
        resp = await admin_api.get("/v1/admin/upstream-models/anthropic")

        assert resp.status_code == 200
        body = resp.json()
        assert body["models"] == []
        assert body["error"] == "ANTHROPIC_API_KEY isn't set on the server."
        # The global fallback is an OpenCode model; it means nothing here.
        assert body["global_fallback"] is None

    async def test_unknown_provider_is_rejected(self, admin_api, listing):
        resp = await admin_api.get("/v1/admin/upstream-models/bedrock")

        assert resp.status_code == 422
        assert listing == []


@pytest.mark.asyncio
class TestModelFormats:
    """The wire format each OpenCode model was found speaking, as the admin sees it."""

    @pytest.fixture(autouse=True)
    def _clean(self):
        from app.services.model_formats import model_formats

        model_formats.reset()
        yield
        model_formats.reset()

    async def test_the_listing_shows_each_models_format(self, admin_api, monkeypatch):
        from app.api import deps
        from app.services.model_formats import model_formats
        from app.services.upstream_models_service import UpstreamListing, UpstreamModel

        async def fake_list(provider, client):
            return UpstreamListing(
                [
                    UpstreamModel("glm-5.3"),
                    UpstreamModel("claude-haiku-5-5"),
                    UpstreamModel("grok-4.7"),
                    UpstreamModel("omen-beta"),
                ]
            )

        async def no_client():
            yield None

        monkeypatch.setattr(
            "app.api.routes.admin_models.list_upstream_models", fake_list
        )
        app.dependency_overrides[deps.get_llm_http_client] = no_client
        # Learned on our own key: the Go plan's list, which users' Go keys share.
        model_formats.record("opencode", "claude-haiku-5-5", "messages")
        model_formats.record("opencode", "grok-4.7", "responses")
        model_formats.record("opencode", "omen-beta", "none")

        resp = await admin_api.get("/v1/admin/upstream-models/opencode")

        seen = {m["id"]: (m["format"], m["unsupported"]) for m in resp.json()["models"]}
        assert seen == {
            "glm-5.3": (None, False),
            "claude-haiku-5-5": ("messages", False),
            "grok-4.7": ("responses", False),
            "omen-beta": ("none", True),
        }

    async def test_detect_again_forgets_it_and_is_audited(self, admin_api, db_session):
        from app.db.models import UpstreamModelFormat
        from app.services.model_formats import model_formats

        db_session.add(
            UpstreamModelFormat(
                source="opencode-go", model_id="omen-beta", format="none"
            )
        )
        await db_session.commit()
        await model_formats.refresh(db_session)
        assert model_formats.is_unsupported("opencode-go", "omen-beta")

        resp = await admin_api.delete("/v1/admin/model-formats/opencode-go/omen-beta")

        assert resp.status_code == 204
        assert model_formats.format_for("opencode-go", "omen-beta") == "chat"
        rows = (await db_session.execute(select(UpstreamModelFormat))).all()
        assert rows == []
        audit = (
            (
                await db_session.execute(
                    select(AdminAuditLog).where(
                        AdminAuditLog.action == "model_format.forget"
                    )
                )
            )
            .scalars()
            .one()
        )
        assert audit.target_id == "opencode-go/omen-beta"

    async def test_forgetting_a_model_with_no_learned_format_is_404(self, admin_api):
        resp = await admin_api.delete("/v1/admin/model-formats/opencode-zen/glm-5.3")
        assert resp.status_code == 404

    async def test_non_admins_cannot_forget(self, client, auth_headers):
        resp = await client.delete(
            "/v1/admin/model-formats/opencode-go/glm-5.3", headers=auth_headers
        )
        assert resp.status_code == 403
