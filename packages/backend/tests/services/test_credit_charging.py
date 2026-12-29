"""The pairing of telemetry and credit charging (``charge_and_record``).

The failure mode this guards against is drift: a call site that records usage
but forgets to charge it, or charges a BYOK user who spends their own key. Both
are silent — the request succeeds either way — so they need tests rather than
review.
"""

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.db.models import UsageEvent, UserUsageQuota
from app.services.llm_service import TokenUsage
from app.services.quota_service import quota_service
from app.services.usage_service import charge_and_record


def _llm(*, last_model: str, last_model_alias: str | None = None) -> MagicMock:
    svc = MagicMock()
    svc.last_model = last_model
    svc.last_model_alias = last_model_alias
    return svc


async def _balance(db, user_id) -> int:
    row = await db.execute(
        select(UserUsageQuota).where(UserUsageQuota.user_id == user_id)
    )
    return row.scalar_one().credit_balance_millis


async def _events(db, user_id) -> list[UsageEvent]:
    rows = await db.execute(
        select(UsageEvent).where(UsageEvent.user_id == user_id).order_by(UsageEvent.id)
    )
    return list(rows.scalars().all())


@pytest.fixture(autouse=True)
def credit_settings(monkeypatch):
    monkeypatch.setattr("app.core.config.settings.QUOTA_CREDITS_DAILY", 200)
    monkeypatch.setattr("app.core.config.settings.DEFAULT_UNREPORTED_CALL_TOKENS", 1000)


@pytest.fixture
def priced_at(monkeypatch):
    """Pin the catalog multiplier so a case tests one thing at a time."""

    def _apply(multiplier: float):
        monkeypatch.setattr(
            "app.services.config_service.config_service.credit_multiplier_for",
            lambda model_id: multiplier,
        )

    return _apply


@pytest.mark.asyncio
class TestChargeAndRecord:
    async def test_records_the_event_and_charges_the_call(
        self, db_session, test_user, priced_at
    ):
        priced_at(1.0)
        await quota_service.check_credits(test_user.id, db_session)

        await charge_and_record(
            db_session,
            _llm(last_model="deepseek-v4-flash", last_model_alias="paper-fast"),
            user_id=test_user.id,
            tier="free",
            feature="chat",
            provider="opencode",
            model="paper-fast",
            key_mode="app",
            usage=TokenUsage(input_tokens=900, output_tokens=100),
            latency_ms=120,
        )
        await db_session.flush()

        (event,) = await _events(db_session, test_user.id)
        # The wire id and the branded id are both recorded, and they differ.
        assert event.model == "deepseek-v4-flash"
        assert event.model_alias == "paper-fast"
        assert await _balance(db_session, test_user.id) == 200_000 - 1_000

    async def test_prices_off_the_alias_not_the_upstream(
        self, db_session, test_user, monkeypatch
    ):
        """The multiplier lives on the branded row, not the provider's id."""
        seen: list[str | None] = []

        def _multiplier(model_id):
            seen.append(model_id)
            return 3.0

        monkeypatch.setattr(
            "app.services.config_service.config_service.credit_multiplier_for",
            _multiplier,
        )
        await quota_service.check_credits(test_user.id, db_session)

        await charge_and_record(
            db_session,
            _llm(last_model="glm-5.3", last_model_alias="paper-smart"),
            user_id=test_user.id,
            tier="free",
            feature="chat",
            provider="opencode",
            model="paper-smart",
            key_mode="app",
            usage=TokenUsage(input_tokens=100, output_tokens=100),
            latency_ms=10,
        )

        assert seen == ["paper-smart"]
        assert await _balance(db_session, test_user.id) == 200_000 - 600

    async def test_fallback_target_prices_at_the_neutral_multiplier(
        self, db_session, test_user
    ):
        """The OpenCode fallback has no alias and no catalog row, by design.

        ``last_model_alias or last_model`` therefore hands the raw fallback id
        to the pricing lookup, which returns 1.0 for an unknown model — no
        special-casing needed inside the charge path.
        """
        await quota_service.check_credits(test_user.id, db_session)

        await charge_and_record(
            db_session,
            _llm(last_model="ox-alpha-free", last_model_alias=None),
            user_id=test_user.id,
            tier="free",
            feature="chat",
            provider="opencode",
            model="paper-fast",
            key_mode="app",
            usage=TokenUsage(input_tokens=1_500, output_tokens=500),
            latency_ms=10,
        )

        assert await _balance(db_session, test_user.id) == 200_000 - 2_000

    async def test_byok_records_but_never_charges(
        self, db_session, test_user, priced_at
    ):
        priced_at(1.0)
        await quota_service.check_credits(test_user.id, db_session)

        await charge_and_record(
            db_session,
            _llm(last_model="qwen/qwen3.7-plus"),
            user_id=test_user.id,
            tier="free",
            feature="chat",
            provider="opencode-go",
            model="qwen/qwen3.7-plus",
            key_mode="byok",
            usage=TokenUsage(input_tokens=50_000, output_tokens=10_000),
            latency_ms=10,
        )
        await db_session.flush()

        # The user is spending their own key: the telemetry row still lands,
        # the budget does not move.
        assert len(await _events(db_session, test_user.id)) == 1
        assert await _balance(db_session, test_user.id) == 200_000

    async def test_error_status_records_but_never_charges(
        self, db_session, test_user, priced_at
    ):
        priced_at(1.0)
        await quota_service.check_credits(test_user.id, db_session)

        await charge_and_record(
            db_session,
            _llm(last_model="deepseek-v4-flash", last_model_alias="paper-fast"),
            user_id=test_user.id,
            tier="free",
            feature="chat",
            provider="opencode",
            model="paper-fast",
            key_mode="app",
            usage=None,
            latency_ms=10,
            status="error",
        )
        await db_session.flush()

        # A 429 produced nothing. Charging the unreported default for provider
        # failures would let an outage drain every user's budget.
        (event,) = await _events(db_session, test_user.id)
        assert event.status == "error"
        assert await _balance(db_session, test_user.id) == 200_000

    async def test_ok_with_no_usage_still_costs_something(
        self, db_session, test_user, priced_at
    ):
        priced_at(1.0)
        await quota_service.check_credits(test_user.id, db_session)

        # A stream that died after tokens were sent records ok with null
        # tokens. Those tokens were real, so the flat estimate applies.
        await charge_and_record(
            db_session,
            _llm(last_model="deepseek-v4-flash", last_model_alias="paper-fast"),
            user_id=test_user.id,
            tier="free",
            feature="chat",
            provider="opencode",
            model="paper-fast",
            key_mode="app",
            usage=None,
            latency_ms=10,
        )

        assert (
            await _balance(db_session, test_user.id)
            == 200_000 - settings.DEFAULT_UNREPORTED_CALL_TOKENS
        )

    async def test_unknown_key_mode_is_not_charged(
        self, db_session, test_user, priced_at
    ):
        """A caller that cannot say whose key paid has not said it was ours.

        ``(key_mode or "app")`` coerced the unknown case to billable, which is
        the wrong default for the one branch that moves a user's money.
        """
        priced_at(1.0)
        await quota_service.check_credits(test_user.id, db_session)

        await charge_and_record(
            db_session,
            _llm(last_model="deepseek-v4-flash", last_model_alias="paper-fast"),
            user_id=test_user.id,
            tier="free",
            feature="chat",
            provider="opencode",
            model="paper-fast",
            key_mode=None,
            usage=TokenUsage(input_tokens=5_000, output_tokens=1_000),
            latency_ms=10,
        )
        await db_session.flush()

        assert await _balance(db_session, test_user.id) == 200_000

    async def test_anonymous_call_charges_nobody(
        self, db_session, test_user, priced_at
    ):
        priced_at(1.0)
        await quota_service.check_credits(test_user.id, db_session)

        await charge_and_record(
            db_session,
            _llm(last_model="deepseek-v4-flash"),
            user_id=None,
            tier="free",
            feature="chat",
            provider="opencode",
            model="paper-fast",
            key_mode="app",
            usage=TokenUsage(input_tokens=1_000, output_tokens=0),
            latency_ms=10,
        )

        assert await _balance(db_session, test_user.id) == 200_000

    async def test_never_commits(self, db_session, test_user, priced_at):
        """It rides the caller's transaction, exactly like telemetry does."""
        priced_at(1.0)
        db = MagicMock()
        db.add = MagicMock()
        db.execute = AsyncMock()
        db.flush = AsyncMock()
        db.commit = AsyncMock()

        await charge_and_record(
            db,
            _llm(last_model="deepseek-v4-flash", last_model_alias="paper-fast"),
            user_id=uuid.uuid4(),
            tier="free",
            feature="chat",
            provider="opencode",
            model="paper-fast",
            key_mode="app",
            usage=TokenUsage(input_tokens=10, output_tokens=10),
            latency_ms=10,
        )

        db.commit.assert_not_awaited()
