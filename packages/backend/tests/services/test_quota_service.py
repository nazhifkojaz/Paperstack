"""Tests for daily per-user quota management."""

from datetime import date

import pytest
from sqlalchemy import select

from app.core.security import encrypt_token
from app.db.models import UserApiKey, UserUsageQuota
from app.services.exceptions import QuotaExhaustedError
from app.services.quota_service import QuotaService


@pytest.fixture
def quota_service():
    return QuotaService()


@pytest.mark.asyncio
class TestQuotaService:
    async def test_creates_row_and_decrements_chat_quota(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr("app.core.config.settings.QUOTA_CHAT_DAILY", 50)

        result = await quota_service.check_and_decrement(
            test_user.id,
            db_session,
            "chat",
        )

        assert result.remaining == 49
        assert result.unlimited is False

        row_result = await db_session.execute(
            select(UserUsageQuota).where(UserUsageQuota.user_id == test_user.id)
        )
        quota_row = row_result.scalar_one()
        assert quota_row.chat_uses_remaining == 49

    async def test_exhaustion_does_not_persist_negative_counter(
        self, db_session, test_user, quota_service
    ):
        today = date.today()
        quota_row = UserUsageQuota(
            user_id=test_user.id,
            chat_uses_remaining=0,
            explain_uses_remaining=30,
            auto_highlight_quick_remaining=5,
            auto_highlight_thorough_remaining=3,
            reset_at=today,
        )
        db_session.add(quota_row)
        await db_session.commit()

        with pytest.raises(QuotaExhaustedError):
            await quota_service.check_and_decrement(test_user.id, db_session, "chat")

        await db_session.refresh(quota_row)
        assert quota_row.chat_uses_remaining == 0

    async def test_stale_quota_resets_before_decrement(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr("app.core.config.settings.QUOTA_CHAT_DAILY", 50)
        quota_row = UserUsageQuota(
            user_id=test_user.id,
            chat_uses_remaining=0,
            explain_uses_remaining=0,
            auto_highlight_quick_remaining=0,
            auto_highlight_thorough_remaining=0,
            reset_at=date(2020, 1, 1),
        )
        db_session.add(quota_row)
        await db_session.commit()

        result = await quota_service.check_and_decrement(
            test_user.id,
            db_session,
            "chat",
        )

        assert result.remaining == 49
        assert result.was_reset is True
        await db_session.refresh(quota_row)
        assert quota_row.chat_uses_remaining == 49
        assert quota_row.reset_at != date(2020, 1, 1)

    async def test_get_all_quotas_resets_stale_row_and_includes_key_status(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr("app.core.config.settings.QUOTA_CHAT_DAILY", 50)
        monkeypatch.setattr(
            "app.core.config.settings.QUOTA_EXPLAIN_PARAPHRASE_DAILY", 30
        )
        monkeypatch.setattr(
            "app.core.config.settings.QUOTA_AUTO_HIGHLIGHT_QUICK_DAILY", 5
        )
        monkeypatch.setattr(
            "app.core.config.settings.QUOTA_AUTO_HIGHLIGHT_THOROUGH_DAILY", 3
        )

        db_session.add(
            UserUsageQuota(
                user_id=test_user.id,
                chat_uses_remaining=0,
                explain_uses_remaining=0,
                auto_highlight_quick_remaining=0,
                auto_highlight_thorough_remaining=0,
                reset_at=date(2020, 1, 1),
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

        assert snapshot.chat_remaining == 50
        assert snapshot.explain_paraphrase_remaining == 30
        assert snapshot.auto_highlight_quick_remaining == 5
        assert snapshot.auto_highlight_thorough_remaining == 3
        assert snapshot.has_own_key is True
        assert snapshot.providers == ["openrouter"]
        assert snapshot.openrouter_key_mode == "app"

    async def test_paid_tier_seeds_and_decrements_paid_allowance(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr("app.core.config.settings.QUOTA_CHAT_DAILY", 50)
        monkeypatch.setattr("app.core.config.settings.QUOTA_PAID_CHAT_DAILY", 500)

        result = await quota_service.check_and_decrement(
            test_user.id, db_session, "chat", tier="paid"
        )

        # Seeded from the paid allowance, not the users_usage_quotas column
        # server_default (50) — that default knows nothing about tiers.
        assert result.remaining == 499

    async def test_free_tier_is_the_default_when_tier_is_omitted(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        # Under-granting a paid user is a support ticket; over-granting a free
        # one is an unbounded cost leak, so an omitted tier must mean free.
        monkeypatch.setattr("app.core.config.settings.QUOTA_CHAT_DAILY", 50)
        monkeypatch.setattr("app.core.config.settings.QUOTA_PAID_CHAT_DAILY", 500)

        result = await quota_service.check_and_decrement(
            test_user.id, db_session, "chat"
        )

        assert result.remaining == 49

    async def test_stale_paid_row_resets_to_paid_allowance(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr("app.core.config.settings.QUOTA_PAID_CHAT_DAILY", 500)
        quota_row = UserUsageQuota(
            user_id=test_user.id,
            chat_uses_remaining=0,
            explain_uses_remaining=0,
            auto_highlight_quick_remaining=0,
            auto_highlight_thorough_remaining=0,
            reset_at=date(2020, 1, 1),
        )
        db_session.add(quota_row)
        await db_session.commit()

        result = await quota_service.check_and_decrement(
            test_user.id, db_session, "chat", tier="paid"
        )

        assert result.was_reset is True
        assert result.remaining == 499

    async def test_snapshot_totals_follow_the_tier(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr("app.core.config.settings.QUOTA_CHAT_DAILY", 50)
        monkeypatch.setattr("app.core.config.settings.QUOTA_PAID_CHAT_DAILY", 500)
        monkeypatch.setattr("app.core.config.settings.QUOTA_PAID_SUMMARY_DAILY", 100)

        snapshot = await quota_service.get_all_quotas(
            test_user.id, db_session, tier="paid"
        )

        assert snapshot.chat_total == 500
        assert snapshot.summary_total == 100
        assert snapshot.tier == "paid"

    async def test_unlimited_tier_never_consumes_a_counter(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr("app.core.config.settings.QUOTA_PAID_CHAT_DAILY", -1)

        first = await quota_service.check_and_decrement(
            test_user.id, db_session, "chat", tier="paid"
        )
        second = await quota_service.check_and_decrement(
            test_user.id, db_session, "chat", tier="paid"
        )

        assert first.unlimited is True
        assert second.unlimited is True

    async def test_unlimited_is_never_persisted_to_the_row(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        """A stored -1 would lock the user out after a downgrade.

        The decrement CTE guards on ``counter > 0``. If an unlimited tier wrote
        -1 into the row and the user was later moved back to free, that guard
        fails and every request 402s despite a full daily allowance.
        """
        monkeypatch.setattr("app.core.config.settings.QUOTA_PAID_CHAT_DAILY", -1)
        monkeypatch.setattr("app.core.config.settings.QUOTA_CHAT_DAILY", 50)

        # Materialise the row while the user is unlimited...
        await quota_service.get_all_quotas(test_user.id, db_session, tier="paid")

        row_result = await db_session.execute(
            select(UserUsageQuota).where(UserUsageQuota.user_id == test_user.id)
        )
        assert row_result.scalar_one().chat_uses_remaining > 0

        # ...then downgrade. The user must still be able to spend quota.
        result = await quota_service.check_and_decrement(
            test_user.id, db_session, "chat", tier="free"
        )
        assert result.unlimited is False
        assert result.remaining >= 0

    async def test_snapshot_masks_the_counter_when_unlimited(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr("app.core.config.settings.QUOTA_PAID_CHAT_DAILY", -1)

        snapshot = await quota_service.get_all_quotas(
            test_user.id, db_session, tier="paid"
        )

        # Showing a countdown for something that never runs out would be worse
        # than showing nothing.
        assert snapshot.chat_total == -1
        assert snapshot.chat_remaining == -1

    async def test_reset_user_quota_restores_the_allowance_now(
        self, db_session, test_user, quota_service, monkeypatch
    ):
        monkeypatch.setattr("app.core.config.settings.QUOTA_CHAT_DAILY", 50)
        quota_row = UserUsageQuota(
            user_id=test_user.id,
            chat_uses_remaining=0,
            explain_uses_remaining=0,
            auto_highlight_quick_remaining=0,
            auto_highlight_thorough_remaining=0,
            reset_at=date.today(),
        )
        db_session.add(quota_row)
        await db_session.commit()

        await quota_service.reset_user_quota(test_user.id, db_session, tier="free")

        await db_session.refresh(quota_row)
        assert quota_row.chat_uses_remaining == 50

    async def test_get_all_quotas_ignores_legacy_non_openrouter_keys(
        self, db_session, test_user, quota_service
    ):
        db_session.add(
            UserApiKey(
                user_id=test_user.id,
                provider="gemini",
                encrypted_key=encrypt_token("legacy-key"),
            )
        )
        await db_session.commit()

        snapshot = await quota_service.get_all_quotas(test_user.id, db_session)

        assert snapshot.has_own_key is False
        assert snapshot.providers == []
        assert snapshot.openrouter_key_mode == "app"
