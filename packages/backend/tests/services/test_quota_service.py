"""Tests for the daily per-user credit budget."""

from dataclasses import dataclass
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import select
from sqlalchemy import text as sa_text

from app.core.security import encrypt_token
from app.db.models import UserApiKey, UserUsageQuota
from app.services.exceptions import QuotaExhaustedError
from app.services.quota_service import QuotaService


@dataclass
class FakeUsage:
    """Stand-in for LLMService.TokenUsage — all fields nullable, as there."""

    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None


def _utc_today() -> date:
    """The service resets on the UTC date, which is not the local one.

    A machine east of Greenwich is already on tomorrow's local date for part of
    every day; asserting against ``date.today()`` would fail there and nowhere
    else.
    """
    return datetime.now(timezone.utc).date()


@pytest.fixture
def quota_service():
    return QuotaService()


@pytest.fixture(autouse=True)
def credit_settings(monkeypatch):
    """Pin the env fallbacks so a seeded tier_quotas row can't skew a case."""
    monkeypatch.setattr("app.core.config.settings.QUOTA_CREDITS_DAILY", 200)
    monkeypatch.setattr("app.core.config.settings.QUOTA_PAID_CREDITS_DAILY", 2000)
    monkeypatch.setattr("app.core.config.settings.DEFAULT_UNREPORTED_CALL_TOKENS", 1000)


async def _balance(db, user_id) -> int:
    row = await db.execute(
        select(UserUsageQuota).where(UserUsageQuota.user_id == user_id)
    )
    return row.scalar_one().credit_balance_millis


@pytest.mark.asyncio
class TestCheckCredits:
    async def test_seeds_the_row_and_passes_without_deducting(
        self, db_session, test_user, quota_service
    ):
        result = await quota_service.check_credits(test_user.id, db_session)

        # The gate is pre-flight: it asks whether there is room, and charges
        # nothing. The cost is not known until the call comes back.
        assert result.remaining == 200_000
        assert result.unlimited is False
        assert await _balance(db_session, test_user.id) == 200_000

    async def test_paid_tier_seeds_the_paid_budget(
        self, db_session, test_user, quota_service
    ):
        result = await quota_service.check_credits(
            test_user.id, db_session, tier="paid"
        )

        # Seeded from the paid budget, not the column server_default (the
        # free-tier seed), which knows nothing about tiers.
        assert result.remaining == 2_000_000

    async def test_free_tier_is_the_default_when_tier_is_omitted(
        self, db_session, test_user, quota_service
    ):
        # Under-granting a paid user is a support ticket; over-granting a free
        # one is an unbounded cost leak, so an omitted tier must mean free.
        result = await quota_service.check_credits(test_user.id, db_session)
        assert result.remaining == 200_000

    async def test_exhausted_balance_raises_and_stays_at_zero(
        self, db_session, test_user, quota_service
    ):
        db_session.add(
            UserUsageQuota(
                user_id=test_user.id,
                credit_balance_millis=0,
                reset_at=_utc_today(),
            )
        )
        await db_session.commit()

        with pytest.raises(QuotaExhaustedError):
            await quota_service.check_credits(test_user.id, db_session)

        assert await _balance(db_session, test_user.id) == 0

    async def test_stale_row_resets_before_the_gate(
        self, db_session, test_user, quota_service
    ):
        db_session.add(
            UserUsageQuota(
                user_id=test_user.id,
                credit_balance_millis=0,
                reset_at=date(2020, 1, 1),
            )
        )
        await db_session.commit()

        result = await quota_service.check_credits(test_user.id, db_session)

        assert result.was_reset is True
        assert result.remaining == 200_000
        assert result.reset_at == _utc_today()
        assert await _balance(db_session, test_user.id) == 200_000

    async def test_stale_paid_row_resets_to_the_paid_budget(
        self, db_session, test_user, quota_service
    ):
        db_session.add(
            UserUsageQuota(
                user_id=test_user.id,
                credit_balance_millis=0,
                reset_at=date(2020, 1, 1),
            )
        )
        await db_session.commit()

        result = await quota_service.check_credits(
            test_user.id, db_session, tier="paid"
        )

        assert result.was_reset is True
        assert result.remaining == 2_000_000

    async def test_fresh_row_is_not_reported_as_reset(
        self, db_session, test_user, quota_service
    ):
        db_session.add(
            UserUsageQuota(
                user_id=test_user.id,
                credit_balance_millis=1_234,
                reset_at=_utc_today(),
            )
        )
        await db_session.commit()

        result = await quota_service.check_credits(test_user.id, db_session)

        # Today's balance is read as-is, not topped back up to the budget.
        assert result.was_reset is False
        assert result.remaining == 1_234

    async def test_unlimited_tier_never_touches_the_row(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr("app.core.config.settings.QUOTA_PAID_CREDITS_DAILY", -1)

        result = await quota_service.check_credits(
            test_user.id, db_session, tier="paid"
        )

        assert result.unlimited is True
        row = await db_session.execute(
            select(UserUsageQuota).where(UserUsageQuota.user_id == test_user.id)
        )
        assert row.scalar_one_or_none() is None

    async def test_unlimited_is_never_persisted_to_the_row(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        """A stored -1 would lock the user out after a downgrade.

        The gate guards on ``balance > 0``. If an unlimited tier wrote -1 into
        the row and the user was later moved back to free, that guard fails and
        every request 402s despite a full daily budget.
        """
        monkeypatch.setattr("app.core.config.settings.QUOTA_PAID_CREDITS_DAILY", -1)

        # Materialise the row while the user is unlimited...
        await quota_service.get_all_quotas(test_user.id, db_session, tier="paid")
        assert await _balance(db_session, test_user.id) > 0

        # ...then downgrade. The user must still be able to spend.
        result = await quota_service.check_credits(
            test_user.id, db_session, tier="free"
        )
        assert result.unlimited is False
        assert result.remaining > 0


@pytest.mark.asyncio
class TestDeductCredits:
    async def test_charges_input_plus_output_at_the_multiplier(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr(
            "app.services.config_service.config_service.credit_multiplier_for",
            lambda model_id: 3.0,
        )
        await quota_service.check_credits(test_user.id, db_session)

        charge = await quota_service.deduct_credits(
            test_user.id,
            db_session,
            model_id="paper-smart",
            usage=FakeUsage(input_tokens=1_000, output_tokens=500),
        )

        assert charge == 4_500
        assert await _balance(db_session, test_user.id) == 200_000 - 4_500

    async def test_cached_tokens_are_not_charged_twice(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr(
            "app.services.config_service.config_service.credit_multiplier_for",
            lambda model_id: 1.0,
        )
        await quota_service.check_credits(test_user.id, db_session)

        # cached_tokens already arrive inside input_tokens; adding them would
        # bill the cache-hit discount as a surcharge.
        charge = await quota_service.deduct_credits(
            test_user.id,
            db_session,
            model_id="paper-fast",
            usage=FakeUsage(input_tokens=800, output_tokens=200, cached_tokens=600),
        )

        assert charge == 1_000

    async def test_fractional_multiplier_rounds_up(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr(
            "app.services.config_service.config_service.credit_multiplier_for",
            lambda model_id: 1.5,
        )
        await quota_service.check_credits(test_user.id, db_session)

        # Rounding down would make a long tail of tiny calls free.
        charge = await quota_service.deduct_credits(
            test_user.id,
            db_session,
            model_id="paper-x",
            usage=FakeUsage(input_tokens=1, output_tokens=0),
        )

        assert charge == 2

    async def test_no_usage_falls_back_to_the_unreported_default(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr(
            "app.services.config_service.config_service.credit_multiplier_for",
            lambda model_id: 2.0,
        )
        await quota_service.check_credits(test_user.id, db_session)

        # A provider that reports nothing must not be free to spin on.
        charge = await quota_service.deduct_credits(
            test_user.id, db_session, model_id="paper-balanced", usage=None
        )

        assert charge == 2_000

    async def test_all_null_token_fields_count_as_unreported(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr(
            "app.services.config_service.config_service.credit_multiplier_for",
            lambda model_id: 1.0,
        )
        await quota_service.check_credits(test_user.id, db_session)

        # Null means "the provider said nothing", not zero.
        charge = await quota_service.deduct_credits(
            test_user.id, db_session, model_id="paper-fast", usage=FakeUsage()
        )

        assert charge == 1_000

    async def test_estimated_tokens_beat_the_flat_default(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr(
            "app.services.config_service.config_service.credit_multiplier_for",
            lambda model_id: 1.0,
        )
        await quota_service.check_credits(test_user.id, db_session)

        charge = await quota_service.deduct_credits(
            test_user.id,
            db_session,
            model_id="paper-fast",
            usage=None,
            estimated_tokens=7_500,
        )

        assert charge == 7_500

    async def test_overspend_floors_at_zero(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr(
            "app.services.config_service.config_service.credit_multiplier_for",
            lambda model_id: 1.0,
        )
        db_session.add(
            UserUsageQuota(
                user_id=test_user.id,
                credit_balance_millis=500,
                reset_at=_utc_today(),
            )
        )
        await db_session.commit()

        # The call already happened; the overshoot is bounded to this one
        # request and the next gate refuses normally.
        await quota_service.deduct_credits(
            test_user.id,
            db_session,
            model_id="paper-fast",
            usage=FakeUsage(input_tokens=50_000, output_tokens=50_000),
        )

        assert await _balance(db_session, test_user.id) == 0
        with pytest.raises(QuotaExhaustedError):
            await quota_service.check_credits(test_user.id, db_session)

    async def test_unlimited_tier_is_never_charged(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr("app.core.config.settings.QUOTA_PAID_CREDITS_DAILY", -1)
        db_session.add(
            UserUsageQuota(
                user_id=test_user.id,
                credit_balance_millis=200_000,
                reset_at=_utc_today(),
            )
        )
        await db_session.commit()

        charge = await quota_service.deduct_credits(
            test_user.id,
            db_session,
            model_id="paper-fast",
            usage=FakeUsage(input_tokens=5_000, output_tokens=5_000),
            tier="paid",
        )

        assert charge == 0
        assert await _balance(db_session, test_user.id) == 200_000

    async def test_stale_row_rolls_over_and_is_charged(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        """A call that outlives the UTC rollover still costs something.

        Skipping a stale row instead made the charge match no row at all: the
        UPDATE succeeded with rowcount 0, no exception, and the caller was
        told it had been charged. Every batch of a long run that crossed
        midnight was silently free.
        """
        monkeypatch.setattr(
            "app.services.config_service.config_service.credit_multiplier_for",
            lambda model_id: 1.0,
        )
        db_session.add(
            UserUsageQuota(
                user_id=test_user.id,
                credit_balance_millis=100_000,
                reset_at=date(2020, 1, 1),
            )
        )
        await db_session.commit()

        charge = await quota_service.deduct_credits(
            test_user.id,
            db_session,
            model_id="paper-fast",
            usage=FakeUsage(input_tokens=1_000, output_tokens=0),
        )

        # Charged against the *new* day's budget, not yesterday's leftovers.
        assert charge == 1_000
        assert await _balance(db_session, test_user.id) == 200_000 - 1_000
        row = (
            await db_session.execute(
                select(UserUsageQuota).where(UserUsageQuota.user_id == test_user.id)
            )
        ).scalar_one()
        assert row.reset_at == _utc_today()

    async def test_missing_row_reports_no_charge(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        """Never report a charge the database did not take.

        Every charged path gates first and the gate seeds the row, so this is
        a call site that skipped the gate — worth a zero and a warning rather
        than a number that only exists in the logs.
        """
        monkeypatch.setattr(
            "app.services.config_service.config_service.credit_multiplier_for",
            lambda model_id: 1.0,
        )

        charge = await quota_service.deduct_credits(
            test_user.id,
            db_session,
            model_id="paper-fast",
            usage=FakeUsage(input_tokens=1_000, output_tokens=0),
        )

        assert charge == 0

    async def test_a_failed_charge_leaves_the_transaction_usable(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        """Fail-open cannot mean "abort the caller's transaction".

        Swallowing a failed statement on the caller's own session left it
        needing a rollback, so their next commit — the one saving the reply
        this deduction must never break — raised PendingRollbackError instead.
        """
        monkeypatch.setattr(
            "app.services.config_service.config_service.credit_multiplier_for",
            lambda model_id: 1.0,
        )
        await quota_service.check_credits(test_user.id, db_session)
        before = await _balance(db_session, test_user.id)

        monkeypatch.setattr(
            "app.services.quota_service.text",
            lambda _sql: sa_text("UPDATE user_usage_quotas SET no_such_column = 1"),
        )
        charge = await quota_service.deduct_credits(
            test_user.id,
            db_session,
            model_id="paper-fast",
            usage=FakeUsage(input_tokens=1_000, output_tokens=0),
        )
        monkeypatch.undo()

        assert charge == 0
        # The session still works, and still holds what the caller had done.
        assert await _balance(db_session, test_user.id) == before
        await db_session.commit()

    async def test_repeated_deductions_accumulate(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        """The agent loop's whole point: every call in a turn is charged."""
        monkeypatch.setattr(
            "app.services.config_service.config_service.credit_multiplier_for",
            lambda model_id: 1.0,
        )
        await quota_service.check_credits(test_user.id, db_session)

        for _ in range(4):
            await quota_service.deduct_credits(
                test_user.id,
                db_session,
                model_id="paper-fast",
                usage=FakeUsage(input_tokens=2_000, output_tokens=500),
            )

        assert await _balance(db_session, test_user.id) == 200_000 - 4 * 2_500

    async def test_unknown_model_prices_at_the_neutral_multiplier(
        self, db_session, test_user, quota_service
    ):
        """The OpenCode fallback target has no catalog row, by design."""
        await quota_service.check_credits(test_user.id, db_session)

        charge = await quota_service.deduct_credits(
            test_user.id,
            db_session,
            model_id="ox-alpha-free",
            usage=FakeUsage(input_tokens=1_000, output_tokens=1_000),
        )

        assert charge == 2_000


@pytest.mark.asyncio
class TestSnapshotAndReset:
    async def test_snapshot_reports_whole_credits_and_key_status(
        self, db_session, test_user, quota_service
    ):
        db_session.add(
            UserUsageQuota(
                user_id=test_user.id,
                credit_balance_millis=142_600,
                reset_at=_utc_today(),
            )
        )
        db_session.add(
            UserApiKey(
                user_id=test_user.id,
                provider="openrouter",
                encrypted_key=encrypt_token("sk-test"),
            )
        )
        await db_session.commit()

        snapshot = await quota_service.get_all_quotas(test_user.id, db_session)

        assert snapshot.credits_remaining == pytest.approx(142.6)
        assert snapshot.credits_total == 200.0
        assert snapshot.has_own_key is True
        assert snapshot.providers == ["openrouter"]
        # Keys connected doesn't mean keys in use: each pick names its source.
        assert snapshot.conversation_source == "paperstack"
        assert snapshot.analysis_source == "paperstack"

    async def test_snapshot_resets_a_stale_row_without_consuming_it(
        self, db_session, test_user, quota_service
    ):
        db_session.add(
            UserUsageQuota(
                user_id=test_user.id,
                credit_balance_millis=0,
                reset_at=date(2020, 1, 1),
            )
        )
        await db_session.commit()

        snapshot = await quota_service.get_all_quotas(test_user.id, db_session)

        assert snapshot.credits_remaining == 200.0
        assert snapshot.reset_at == _utc_today()

    async def test_snapshot_totals_follow_the_tier(
        self, db_session, test_user, quota_service
    ):
        snapshot = await quota_service.get_all_quotas(
            test_user.id, db_session, tier="paid"
        )

        assert snapshot.credits_total == 2000.0
        assert snapshot.tier == "paid"

    async def test_snapshot_masks_the_meter_when_unlimited(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr("app.core.config.settings.QUOTA_PAID_CREDITS_DAILY", -1)

        snapshot = await quota_service.get_all_quotas(
            test_user.id, db_session, tier="paid"
        )

        # A countdown for something that never runs out would be worse than
        # showing nothing.
        assert snapshot.credits_total == -1
        assert snapshot.credits_remaining == -1

    async def test_snapshot_lists_every_key_and_each_picks_source(
        self, db_session, test_user, quota_service
    ):
        from app.db.models import UserLLMPreferences

        for provider in ("opencode", "openrouter"):
            db_session.add(
                UserApiKey(
                    user_id=test_user.id,
                    provider=provider,
                    encrypted_key=encrypt_token(f"{provider}-key"),
                )
            )
        db_session.add(
            UserLLMPreferences(
                user_id=test_user.id,
                conversation_source="opencode-go",
                conversation_model="glm-5.3",
            )
        )
        await db_session.commit()

        snapshot = await quota_service.get_all_quotas(test_user.id, db_session)

        assert snapshot.providers == ["opencode", "openrouter"]
        assert snapshot.conversation_source == "opencode-go"
        assert snapshot.analysis_source == "paperstack"

    async def test_reset_user_quota_restores_the_budget_now(
        self, db_session, test_user, quota_service
    ):
        db_session.add(
            UserUsageQuota(
                user_id=test_user.id,
                credit_balance_millis=0,
                reset_at=_utc_today(),
            )
        )
        await db_session.commit()

        await quota_service.reset_user_quota(test_user.id, db_session, tier="free")

        assert await _balance(db_session, test_user.id) == 200_000

    async def test_credits_remaining_reads_todays_balance(
        self, db_session, test_user, quota_service
    ):
        db_session.add(
            UserUsageQuota(
                user_id=test_user.id,
                credit_balance_millis=95_500,
                reset_at=_utc_today(),
            )
        )
        await db_session.commit()

        assert await quota_service.credits_remaining(
            test_user.id, db_session
        ) == pytest.approx(95.5)

    async def test_credits_remaining_reports_the_budget_for_a_missing_row(
        self, db_session, test_user, quota_service
    ):
        # A user who has never spent anything has their whole budget, and this
        # accessor must not seed a row just to say so.
        assert await quota_service.credits_remaining(test_user.id, db_session) == 200.0

    async def test_credits_remaining_is_minus_one_when_unlimited(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr("app.core.config.settings.QUOTA_PAID_CREDITS_DAILY", -1)

        assert (
            await quota_service.credits_remaining(test_user.id, db_session, tier="paid")
            == -1.0
        )


@pytest.mark.asyncio
class TestBudgetResolution:
    async def test_tier_quotas_row_wins_over_the_env_setting(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr(
            "app.services.config_service.config_service.tier_quota",
            lambda tier, feature: (
                42 if (tier, feature) == ("free", "daily_credits") else None
            ),
        )

        assert quota_service.daily_credits_for("free") == 42
        assert quota_service.daily_credits_for("paid") == 2000
