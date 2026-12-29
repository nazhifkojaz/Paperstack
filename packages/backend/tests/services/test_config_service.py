"""Tests for the runtime configuration cache.

The most important test in this file is
``test_admin_added_model_is_immediately_accepted_by_the_validator``: it is the
direct regression test for the import-time binding landmine. Before Phase B the
model-id sets were module-level frozensets that consumers copied by binding, so
a catalog edit would land in the database, show up in the admin console, and be
silently rejected by a validator still holding the boot-time set.
"""

from decimal import Decimal

import pytest
from sqlalchemy import delete, update

from app.constants.models import FALLBACK_DEFAULT_OPENCODE_MODEL
from app.db.models import LLMModelConfig, TierQuota
from app.services.config_service import ConfigService


@pytest.fixture
def config_service():
    service = ConfigService()
    try:
        yield service
    finally:
        # Overrides are applied to the process-wide settings object, which no
        # transaction rollback can undo.
        service.restore_settings()


async def _add_model(db, **overrides):
    row = LLMModelConfig(
        model_id=overrides.get("model_id", "vendor/new-model"),
        provider=overrides.get("provider", "opencode"),
        label=overrides.get("label", "New Model"),
        description=overrides.get("description", "A model added by an admin"),
        enabled=overrides.get("enabled", True),
        min_tier=overrides.get("min_tier", "free"),
        sort_order=overrides.get("sort_order", 0),
        is_provider_default=overrides.get("is_provider_default", False),
        supports_tools=overrides.get("supports_tools", False),
        upstream_model=overrides.get("upstream_model"),
        fallback_model=overrides.get("fallback_model"),
        credit_multiplier=overrides.get("credit_multiplier", 1.0),
    )
    db.add(row)
    await db.commit()
    return row


@pytest.mark.asyncio
class TestFallbackBehaviour:
    async def test_unloaded_cache_serves_the_builtin_catalog(self, config_service):
        # No refresh has run: a fresh clone with an unseeded database must still
        # offer models rather than an empty list.
        assert len(config_service.models()) > 0
        assert FALLBACK_DEFAULT_OPENCODE_MODEL in config_service.opencode_model_ids()

    async def test_empty_table_falls_back_rather_than_serving_nothing(
        self, config_service, db_session
    ):
        await db_session.execute(delete(LLMModelConfig))
        await db_session.commit()

        await config_service.refresh(db_session)

        assert len(config_service.models()) > 0

    async def test_database_error_keeps_the_previous_cache(
        self, config_service, db_session, monkeypatch
    ):
        await _add_model(db_session, model_id="cached/model")
        await config_service.refresh(db_session)
        before = config_service.all_model_ids()

        from sqlalchemy.exc import OperationalError

        async def boom(*args, **kwargs):
            raise OperationalError("SELECT 1", {}, Exception("connection lost"))

        monkeypatch.setattr(db_session, "execute", boom)
        await config_service.refresh(db_session)

        # A blip must not empty the catalog mid-flight.
        assert config_service.all_model_ids() == before


@pytest.mark.asyncio
class TestCatalogReads:
    async def test_refresh_picks_up_database_rows(self, config_service, db_session):
        await _add_model(db_session, model_id="vendor/fresh", provider="opencode")

        await config_service.refresh(db_session)

        assert "vendor/fresh" in config_service.opencode_model_ids()

    async def test_disabled_models_are_hidden(self, config_service, db_session):
        await _add_model(db_session, model_id="vendor/off", enabled=False)
        await config_service.refresh(db_session)

        assert "vendor/off" not in config_service.all_model_ids()
        assert "vendor/off" in {
            str(m["id"]) for m in config_service.models(include_disabled=True)
        }

    async def test_admin_added_model_is_immediately_accepted_by_the_validator(
        self, config_service, db_session, monkeypatch
    ):
        """The landmine-1 regression test.

        A model added to the catalog must be selectable the moment the cache is
        refreshed. When the id sets were import-time frozensets this failed:
        the row existed, the console showed it, and PATCH returned 422.
        """
        from app.api.routes import settings as settings_routes

        monkeypatch.setattr(settings_routes, "config_service", config_service)

        await _add_model(db_session, model_id="vendor/brand-new")
        await config_service.refresh(db_session)

        # Would raise HTTPException(422) if the validator held a stale set.
        settings_routes._validate_choice(
            "conversation",
            settings_routes.ModelChoice(source="paperstack", model="vendor/brand-new"),
            "free",
            {},
        )

    async def test_removed_model_is_rejected_after_refresh(
        self, config_service, db_session, monkeypatch
    ):
        from fastapi import HTTPException
        from app.api.routes import settings as settings_routes

        monkeypatch.setattr(settings_routes, "config_service", config_service)

        row = await _add_model(db_session, model_id="vendor/temporary")
        await config_service.refresh(db_session)

        await db_session.execute(
            delete(LLMModelConfig).where(LLMModelConfig.id == row.id)
        )
        await db_session.commit()
        await config_service.refresh(db_session)

        with pytest.raises(HTTPException) as exc:
            settings_routes._validate_choice(
                "conversation",
                settings_routes.ModelChoice(
                    source="paperstack", model="vendor/temporary"
                ),
                "free",
                {},
            )
        assert exc.value.status_code == 422


@pytest.mark.asyncio
class TestProviderDefaults:
    async def test_flagged_default_wins(self, config_service, db_session):
        await db_session.execute(
            update(LLMModelConfig).values(is_provider_default=False)
        )
        await _add_model(
            db_session,
            model_id="vendor/chosen",
            provider="opencode",
            is_provider_default=True,
        )
        await config_service.refresh(db_session)

        assert config_service.default_model_for("opencode") == "vendor/chosen"

    async def test_only_our_keys_have_a_default(self, config_service):
        # A pick on a user's own key always names its model. Asking for a
        # default there would quietly bill their key for a model they never
        # chose, so it is refused outright.
        for source in ("opencode-go", "opencode-zen"):
            with pytest.raises(ValueError):
                config_service.default_model_for(source)

    async def test_default_never_names_a_disabled_model(
        self, config_service, db_session
    ):
        await db_session.execute(delete(LLMModelConfig))
        await _add_model(
            db_session, model_id=FALLBACK_DEFAULT_OPENCODE_MODEL, enabled=False
        )
        await _add_model(db_session, model_id="vendor/still-on", enabled=True)
        await config_service.refresh(db_session)

        assert config_service.default_model_for("opencode") == "vendor/still-on"


@pytest.mark.asyncio
class TestAppKeyPool:
    """OpenCode and Claude rows are one pool: re-pointing a row between them
    must not move the default or orphan anyone's preference."""

    async def test_default_moved_to_claude_is_still_the_app_key_default(
        self, config_service, db_session
    ):
        await db_session.execute(delete(LLMModelConfig))
        # Inserting provider='anthropic' at all exercises the ORM CHECK the
        # test schema is built from (create_all), not just the migration's.
        await _add_model(
            db_session,
            model_id="paper-fast",
            provider="anthropic",
            upstream_model="claude-haiku-5-5",
            fallback_model="deepseek-v4-flash",
            is_provider_default=True,
        )
        await _add_model(db_session, model_id="paper-balanced", provider="opencode")
        await config_service.refresh(db_session)

        assert config_service.default_model_for("opencode") == "paper-fast"
        assert config_service.app_model_ids() == {"paper-fast", "paper-balanced"}
        assert config_service.opencode_model_ids() == {"paper-balanced"}
        assert config_service.provider_for("paper-fast") == "anthropic"
        assert config_service.fallback_model_for("paper-fast") == "deepseek-v4-flash"
        assert config_service.fallback_model_for("paper-balanced") is None

    async def test_unknown_ids_have_no_provider_or_fallback(self, config_service):
        assert config_service.provider_for("ox-alpha-free") is None
        assert config_service.fallback_model_for(None) is None

    async def test_the_builtin_catalog_is_only_our_models(self, config_service):
        # There is no BYOK catalog any more: users pick those from the provider.
        assert {m["provider"] for m in config_service.models()} == {"opencode"}
        assert config_service.app_model_ids() == config_service.all_model_ids()


@pytest.mark.asyncio
class TestToolSupport:
    async def test_fallback_catalog_carries_the_smoke_verdicts(self, config_service):
        # Every Paper* model was verified through its upstream.
        assert config_service.model_supports_tools("paper-fast") is True

    async def test_database_row_overrides_the_fallback(
        self, config_service, db_session
    ):
        await _add_model(db_session, model_id="vendor/toolful", supports_tools=True)
        await config_service.refresh(db_session)

        assert config_service.model_supports_tools("vendor/toolful") is True

        await db_session.execute(
            update(LLMModelConfig)
            .where(LLMModelConfig.model_id == "vendor/toolful")
            .values(supports_tools=False)
        )
        await db_session.commit()
        await config_service.refresh(db_session)

        assert config_service.model_supports_tools("vendor/toolful") is False

    async def test_unknown_or_missing_model_id_is_never_tool_capable(
        self, config_service, db_session
    ):
        await config_service.refresh(db_session)

        assert config_service.model_supports_tools("vendor/never-heard-of") is False
        assert config_service.model_supports_tools(None) is False


@pytest.mark.asyncio
class TestUpstreamToolSupport:
    """A user's OpenCode model inherits the smoke verdict of the Paperstack
    model served by the same upstream id, and nothing else vouches for it."""

    async def test_an_upstream_we_verified_vouches(self, config_service, db_session):
        await db_session.execute(delete(LLMModelConfig))
        await _add_model(
            db_session,
            model_id="paper-x",
            upstream_model="glm-5.3",
            supports_tools=True,
        )
        await _add_model(db_session, model_id="kimi-k2.6", supports_tools=True)
        await config_service.refresh(db_session)

        assert config_service.upstream_supports_tools("glm-5.3") is True
        # A row with no alias is served by its own id.
        assert config_service.upstream_supports_tools("kimi-k2.6") is True
        # The alias itself isn't an upstream id anyone can pick.
        assert config_service.upstream_supports_tools("paper-x") is False

    async def test_nothing_else_vouches(self, config_service, db_session):
        await db_session.execute(delete(LLMModelConfig))
        await _add_model(
            db_session,
            model_id="paper-y",
            upstream_model="glm-5.2",
            supports_tools=False,
        )
        await _add_model(
            db_session,
            model_id="paper-z",
            upstream_model="glm-5.1",
            supports_tools=True,
            enabled=False,
        )
        await config_service.refresh(db_session)

        assert config_service.upstream_supports_tools("glm-5.2") is False
        assert config_service.upstream_supports_tools("glm-5.1") is False
        assert config_service.upstream_supports_tools("never-heard-of") is False
        assert config_service.upstream_supports_tools(None) is False


@pytest.mark.asyncio
class TestUpstreamAliases:
    """The branded ids users pick vs. the ids the provider is actually sent."""

    async def test_fallback_catalog_maps_the_branded_ids(self, config_service):
        assert config_service.upstream_model_for("paper-fast") == "deepseek-v4.1-flash"
        assert config_service.upstream_model_for("paper-balanced") == "deepseek-v4-pro"
        assert config_service.upstream_model_for("paper-smart") == "glm-5.3"

    async def test_unaliased_and_unknown_ids_pass_straight_through(
        self, config_service
    ):
        # BYOK models are already spelled the provider's way, and the OpenCode
        # fallback target has no catalog row at all — both must survive intact.
        assert (
            config_service.upstream_model_for("anthropic/claude-fable-5")
            == "anthropic/claude-fable-5"
        )
        assert config_service.upstream_model_for("ox-alpha-free") == "ox-alpha-free"

    async def test_admin_can_repoint_an_alias_without_touching_preferences(
        self, config_service, db_session
    ):
        """The whole reason the alias exists."""
        await db_session.execute(delete(LLMModelConfig))
        await _add_model(db_session, model_id="paper-smart", upstream_model="glm-5.3")
        await config_service.refresh(db_session)
        assert config_service.upstream_model_for("paper-smart") == "glm-5.3"

        await db_session.execute(
            update(LLMModelConfig)
            .where(LLMModelConfig.model_id == "paper-smart")
            .values(upstream_model="vendor/successor")
        )
        await db_session.commit()
        await config_service.refresh(db_session)

        # The id users have stored in their preferences is unchanged; only what
        # goes on the wire moved.
        assert "paper-smart" in config_service.opencode_model_ids()
        assert config_service.upstream_model_for("paper-smart") == "vendor/successor"

    async def test_null_upstream_means_the_id_is_its_own_upstream(
        self, config_service, db_session
    ):
        await db_session.execute(delete(LLMModelConfig))
        await _add_model(db_session, model_id="vendor/plain", upstream_model=None)
        await config_service.refresh(db_session)

        assert config_service.upstream_model_for("vendor/plain") == "vendor/plain"

    async def test_a_disabled_model_still_translates(self, config_service, db_session):
        """A call already in flight must not suddenly address the alias itself."""
        await db_session.execute(delete(LLMModelConfig))
        await _add_model(
            db_session,
            model_id="paper-smart",
            upstream_model="glm-5.3",
            enabled=False,
        )
        await config_service.refresh(db_session)

        assert config_service.upstream_model_for("paper-smart") == "glm-5.3"


@pytest.mark.asyncio
class TestCreditMultipliers:
    async def test_fallback_catalog_carries_the_seed_prices(self, config_service):
        assert config_service.credit_multiplier_for("paper-fast") == 1.0
        assert config_service.credit_multiplier_for("paper-balanced") == 2.0
        assert config_service.credit_multiplier_for("paper-smart") == 3.0

    async def test_unknown_ids_are_priced_at_the_neutral_weight(self, config_service):
        # The fallback-retry target and anything not in the catalog: charging
        # them at 1.0 is neither a discount nor a penalty.
        assert config_service.credit_multiplier_for("ox-alpha-free") == 1.0
        assert config_service.credit_multiplier_for("vendor/never-heard-of") == 1.0
        assert config_service.credit_multiplier_for(None) == 1.0

    async def test_admin_edit_reprices_immediately(self, config_service, db_session):
        await db_session.execute(delete(LLMModelConfig))
        await _add_model(
            db_session, model_id="paper-smart", credit_multiplier=Decimal("3.00")
        )
        await config_service.refresh(db_session)
        assert config_service.credit_multiplier_for("paper-smart") == 3.0

        await db_session.execute(
            update(LLMModelConfig)
            .where(LLMModelConfig.model_id == "paper-smart")
            .values(credit_multiplier=Decimal("4.50"))
        )
        await db_session.commit()
        await config_service.refresh(db_session)

        assert config_service.credit_multiplier_for("paper-smart") == 4.5

    async def test_a_stored_price_is_a_float_not_a_decimal(
        self, config_service, db_session
    ):
        """The charge path does integer millicredit math on this; Decimal would
        poison it with a type error the moment it meets a float."""
        await _add_model(
            db_session, model_id="vendor/priced", credit_multiplier=Decimal("2.50")
        )
        await config_service.refresh(db_session)

        assert isinstance(config_service.credit_multiplier_for("vendor/priced"), float)


@pytest.mark.asyncio
class TestTierGating:
    async def test_paid_only_model_is_hidden_from_free(
        self, config_service, db_session
    ):
        await _add_model(db_session, model_id="vendor/premium", min_tier="paid")
        await config_service.refresh(db_session)

        assert "vendor/premium" not in config_service.selectable_model_ids_for_tier(
            "free"
        )
        assert "vendor/premium" in config_service.selectable_model_ids_for_tier("paid")


@pytest.mark.asyncio
class TestTierQuotas:
    async def test_database_row_overrides_the_env_default(
        self, config_service, db_session, monkeypatch
    ):
        # The test database is built with create_all, so it carries no
        # migration seed — the row has to be inserted here.
        monkeypatch.setattr("app.core.config.settings.QUOTA_CREDITS_DAILY", 200)
        db_session.add(TierQuota(tier="free", feature="daily_credits", daily_limit=7))
        await db_session.commit()
        await config_service.refresh(db_session)

        assert config_service.tier_quota("free", "daily_credits") == 7

    async def test_quota_service_honours_the_database_override(
        self, config_service, db_session, test_user, monkeypatch
    ):
        # End-to-end: an admin-set budget must reach the gate, not just the
        # cache. This is the join between B2 and A5.
        from app.services.quota_service import QuotaService

        monkeypatch.setattr("app.core.config.settings.QUOTA_CREDITS_DAILY", 200)
        monkeypatch.setattr(
            "app.services.config_service.config_service", config_service
        )
        db_session.add(TierQuota(tier="free", feature="daily_credits", daily_limit=7))
        await db_session.commit()
        await config_service.refresh(db_session)

        result = await QuotaService().check_credits(
            test_user.id, db_session, tier="free"
        )

        # 7 credits, seeded in millicredits — not the 200 the env would give.
        assert result.remaining == 7_000

    async def test_restore_settings_undoes_an_applied_override(
        self, config_service, db_session
    ):
        """Overrides live on the process-wide settings object.

        A database rollback cannot undo an in-memory assignment, so anything
        that discards a ConfigService has to hand the value back — otherwise
        the last override applied bleeds into everything that runs afterwards.
        """
        from app.core.config import settings
        from app.db.models import AppSetting

        boot_value = settings.RECOMMENDATIONS_MAX_BACKFILL
        db_session.add(AppSetting(key="RECOMMENDATIONS_MAX_BACKFILL", value=17))
        await db_session.commit()
        await config_service.refresh(db_session)
        assert settings.RECOMMENDATIONS_MAX_BACKFILL == 17

        config_service.restore_settings()

        assert settings.RECOMMENDATIONS_MAX_BACKFILL == boot_value

    async def test_clearing_an_override_restores_the_env_value(
        self, config_service, db_session
    ):
        from app.core.config import settings
        from app.db.models import AppSetting

        boot_value = settings.EXPLAIN_TOP_K
        row = AppSetting(key="EXPLAIN_TOP_K", value=9)
        db_session.add(row)
        await db_session.commit()
        await config_service.refresh(db_session)
        assert settings.EXPLAIN_TOP_K == 9

        await db_session.delete(row)
        await db_session.commit()
        await config_service.refresh(db_session)

        assert settings.EXPLAIN_TOP_K == boot_value

    async def test_invalid_stored_override_is_ignored(self, config_service, db_session):
        # A value that fails its own spec must not be applied. Skipping it
        # keeps the env default rather than poisoning a live tuning knob.
        from app.core.config import settings
        from app.db.models import AppSetting

        boot_value = settings.RECOMMENDATIONS_MAX_BACKFILL
        db_session.add(AppSetting(key="RECOMMENDATIONS_MAX_BACKFILL", value=999_999))
        await db_session.commit()
        await config_service.refresh(db_session)

        assert settings.RECOMMENDATIONS_MAX_BACKFILL == boot_value

    async def test_missing_row_returns_none_so_the_env_default_applies(
        self, config_service, db_session
    ):
        await db_session.execute(delete(TierQuota))
        await db_session.commit()
        await config_service.refresh(db_session)

        assert config_service.tier_quota("free", "chat") is None
