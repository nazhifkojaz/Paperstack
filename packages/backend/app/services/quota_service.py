"""Daily per-user credit budget for in-house free-tier AI usage.

One pool, not five per-feature counters: a user spends their daily budget on
whatever mix of chat, highlighting, and summaries they actually want. The unit
is the **millicredit**, where 1 credit = 1,000 weighted tokens — so one
millicredit is one weighted token and every charge is integer arithmetic, with
no float drift and no NUMERIC row math.

**Charging is gate-then-settle.** ``check_credits`` runs before the call and
only asks whether the balance is above zero; ``deduct_credits`` runs after it,
from the token counts the provider actually reported. Nothing else works for a
streaming reply or an agent loop, where the cost is unknown until the call is
over. The overshoot is therefore bounded to the one request in flight — the
same fail-open trade the rest of this codebase already makes.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import date
from typing import Literal
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.models import UserApiKey, UserLLMPreferences, UserUsageQuota
from app.services.exceptions import QuotaExhaustedError

logger = logging.getLogger(__name__)


UserTier = Literal["free", "paid"]

# Callers that omit a tier fall back to free. Under-granting a paid user is a
# support ticket; over-granting a free one is an unbounded cost leak, so the
# default deliberately errs toward the cheaper side.
DEFAULT_TIER: str = "free"

# The tier_quotas key holding a tier's daily budget. Feature is a free string
# in that table, so this is the only thing naming the row.
CREDIT_FEATURE = "daily_credits"

# Millicredits per credit. Also weighted tokens per credit — the two are the
# same number by construction, which is the point of the unit.
MILLICREDITS_PER_CREDIT = 1000

# Last-resort positive balance written to a quota row when the tier's budget is
# unlimited. Never zero: zero is indistinguishable from "exhausted" to the gate.
_ROW_BASELINE_FLOOR = 1


@dataclass(frozen=True)
class QuotaCheckResult:
    """Outcome of a pre-flight gate.

    ``remaining`` is in millicredits, matching the stored column; the API
    layer converts to whole credits for display.
    """

    remaining: int
    reset_at: date | None
    was_reset: bool = False
    unlimited: bool = False


@dataclass(frozen=True)
class UserQuotaSnapshot:
    """Display view of the budget, in whole credits (not millicredits).

    ``credits_remaining``/``credits_total`` are floats because a balance is
    rarely a round number of credits — 142.6 of 200 is the honest reading of
    142,600 millicredits. Unlimited is masked as -1/-1, as before.
    """

    credits_remaining: float
    credits_total: float
    reset_at: date
    has_own_key: bool
    providers: list[str]
    # Who pays for each pick: 'paperstack' (these credits) or a key source.
    conversation_source: str = "paperstack"
    analysis_source: str = "paperstack"
    tier: str = DEFAULT_TIER


class QuotaService:
    """Daily credit reset, gating, deduction, and display snapshots."""

    @staticmethod
    def unlimited() -> QuotaCheckResult:
        return QuotaCheckResult(remaining=-1, reset_at=None, unlimited=True)

    def daily_credits_for(self, tier: str = DEFAULT_TIER) -> int:
        """Effective daily budget in whole credits. -1 means unlimited.

        The tier_quotas table wins when it has a row; the env setting is the
        fallback for an unseeded or unreachable database.
        """
        from app.services.config_service import config_service

        override = config_service.tier_quota(tier, CREDIT_FEATURE)
        if override is not None:
            return int(override)

        setting_name = (
            "QUOTA_PAID_CREDITS_DAILY" if tier == "paid" else "QUOTA_CREDITS_DAILY"
        )
        return int(getattr(settings, setting_name))

    def charge_for(self, model_id: str | None, total_tokens: int) -> int:
        """Millicredits owed for ``total_tokens`` on ``model_id``.

        Rounds up: a call that reported a handful of tokens still costs
        something, and rounding down would make a long tail of tiny calls free.
        """
        from app.services.config_service import config_service

        if total_tokens <= 0:
            return 0
        multiplier = config_service.credit_multiplier_for(model_id)
        return math.ceil(total_tokens * multiplier)

    async def reset_user_quota(
        self, user_id: UUID, db: AsyncSession, *, tier: str = DEFAULT_TIER
    ) -> None:
        """Restore a user's balance to their tier budget immediately.

        The escape hatch for the "budget changes apply at next reset" rule: an
        admin raising a limit can hand it to a specific user today instead of
        making them wait for the UTC rollover.
        """
        await self._insert_if_missing(user_id, db, tier)
        await db.execute(
            text("""
                UPDATE user_usage_quotas
                SET credit_balance_millis = :balance,
                    reset_at = (now() AT TIME ZONE 'UTC')::date,
                    updated_at = now()
                WHERE user_id = :user_id
            """),
            {"user_id": user_id, "balance": self._storage_balance_for(tier)},
        )
        await db.flush()

    async def check_credits(
        self,
        user_id: UUID,
        db: AsyncSession,
        *,
        tier: str = DEFAULT_TIER,
    ) -> QuotaCheckResult:
        """Gate a request on having any budget left. Deducts nothing.

        Resets a stale row on the way through, so the first request after
        midnight UTC sees the new day's budget. Passing only requires a
        positive balance — the actual cost is unknown until the call returns,
        and is settled by ``deduct_credits`` afterwards.

        ``tier`` selects the budget. A tier change takes effect at the next
        daily reset, not retroactively. An unlimited budget short-circuits
        before the row is touched at all.
        """
        if self.daily_credits_for(tier) < 0:
            return self.unlimited()

        await self._insert_if_missing(user_id, db, tier)

        # One statement, so a concurrent request cannot slip between the
        # staleness test and the reset. The UPDATE is scoped to a stale row, so
        # the common case reads without writing; the outer SELECT still sees
        # the pre-statement snapshot of the row, which is why the reset values
        # have to be COALESCEd back in from the CTE rather than re-read.
        stmt = text("""
            WITH reset AS (
                UPDATE user_usage_quotas
                SET credit_balance_millis = :balance,
                    reset_at = (now() AT TIME ZONE 'UTC')::date,
                    updated_at = now()
                WHERE user_id = :user_id
                  AND reset_at < (now() AT TIME ZONE 'UTC')::date
                RETURNING credit_balance_millis, reset_at
            )
            SELECT
                COALESCE(reset.credit_balance_millis, q.credit_balance_millis)
                    AS remaining,
                COALESCE(reset.reset_at, q.reset_at) AS reset_at,
                reset.reset_at IS NOT NULL AS was_reset
            FROM user_usage_quotas AS q
            LEFT JOIN reset ON true
            WHERE q.user_id = :user_id
        """)
        row = (
            (
                await db.execute(
                    stmt,
                    {"user_id": user_id, "balance": self._storage_balance_for(tier)},
                )
            )
            .mappings()
            .one()
        )
        await db.flush()

        remaining = int(row["remaining"])
        if remaining <= 0:
            raise QuotaExhaustedError(
                "daily credit", remaining=self._to_credits_int(remaining)
            )

        return QuotaCheckResult(
            remaining=remaining,
            reset_at=row["reset_at"],
            was_reset=bool(row["was_reset"]),
        )

    async def deduct_credits(
        self,
        user_id: UUID,
        db: AsyncSession,
        *,
        model_id: str | None,
        usage: object | None = None,
        estimated_tokens: int | None = None,
        tier: str = DEFAULT_TIER,
    ) -> int:
        """Charge one completed LLM call against the balance. Returns the charge.

        ``usage`` is an ``LLMService.TokenUsage`` (or None when the provider
        reported nothing). Input and output tokens are weighted by the model's
        ``credit_multiplier``; cached tokens are deliberately not counted
        twice, since they already arrive inside ``input_tokens``.

        When no usage is available the call still costs something —
        ``estimated_tokens`` if the caller has a better guess, otherwise
        ``DEFAULT_UNREPORTED_CALL_TOKENS``. A model whose provider omits the
        usage block must not be free to spin on.

        Floors at zero rather than raising: the call already happened, so the
        overspend is bounded to the request in flight and the next gate refuses
        normally. Fail-open by contract — credit accounting must never break a
        reply that is already streaming. Never commits, riding the caller's
        transaction exactly like telemetry does.

        Returns what actually landed, which is zero when the deduction failed
        or matched no row. Reporting a charge the database never saw would make
        the logs and the balance disagree with nothing to say so.
        """
        if self.daily_credits_for(tier) < 0:  # unlimited tier
            return 0

        tokens = self._tokens_for(usage, estimated_tokens)
        charge = self.charge_for(model_id, tokens)
        if charge <= 0:
            return 0

        try:
            # Inside a SAVEPOINT, because this is fail-open: swallowing a
            # failed statement on the caller's own transaction would leave it
            # aborted, and their next commit — the one saving the reply this
            # function must never break — would raise PendingRollbackError
            # instead. Rolling back to the savepoint undoes the failed charge
            # and nothing else.
            async with db.begin_nested():
                # Rolls a stale row over rather than skipping it. Scoping the
                # UPDATE to today's row instead leaves a call that started
                # before the UTC rollover and finished after it matching no row
                # at all: silently free, and still reported as charged.
                result = await db.execute(
                    text("""
                        UPDATE user_usage_quotas
                        SET credit_balance_millis = GREATEST(
                                0,
                                CASE
                                    WHEN reset_at
                                         < (now() AT TIME ZONE 'UTC')::date
                                    THEN :balance
                                    ELSE credit_balance_millis
                                END - :charge
                            ),
                            reset_at = GREATEST(
                                reset_at, (now() AT TIME ZONE 'UTC')::date
                            ),
                            updated_at = now()
                        WHERE user_id = :user_id
                    """),
                    {
                        "user_id": user_id,
                        "charge": charge,
                        "balance": self._storage_balance_for(tier),
                    },
                )
        except Exception:
            logger.warning(
                "Failed to deduct %d millicredits (model=%s) for user %s",
                charge,
                model_id,
                user_id,
                exc_info=True,
            )
            return 0

        if not result.rowcount:
            # Every charged path gates first, and the gate seeds the row, so a
            # miss here means a call site charged without gating. Returning the
            # charge anyway would hide that.
            logger.warning(
                "No quota row to charge %d millicredits (model=%s) for user %s",
                charge,
                model_id,
                user_id,
            )
            return 0
        return charge

    async def credits_remaining(
        self,
        user_id: UUID,
        db: AsyncSession,
        *,
        tier: str = DEFAULT_TIER,
    ) -> float:
        """Current balance in whole credits, or -1.0 on an unlimited tier.

        One SELECT, for call sites that want to hand the number back on a
        response after the charge has landed — cheaper than the full snapshot,
        which also touches keys and preferences. Never seeds or resets a row:
        a missing row reports the full budget, which is what it would be.
        """
        if self.daily_credits_for(tier) < 0:
            return -1.0
        result = await db.execute(
            text("""
                SELECT credit_balance_millis
                FROM user_usage_quotas
                WHERE user_id = :user_id
                  AND reset_at >= (now() AT TIME ZONE 'UTC')::date
            """),
            {"user_id": user_id},
        )
        millis = result.scalar_one_or_none()
        if millis is None:
            millis = self._storage_balance_for(tier)
        return int(millis) / MILLICREDITS_PER_CREDIT

    async def get_all_quotas(
        self,
        user_id: UUID,
        db: AsyncSession,
        *,
        tier: str = DEFAULT_TIER,
    ) -> UserQuotaSnapshot:
        """Return the credit meter, resetting a stale row without consuming it."""
        await self._insert_if_missing(user_id, db, tier)
        await self._reset_if_stale(user_id, db, tier)

        result = await db.execute(
            select(UserUsageQuota).where(UserUsageQuota.user_id == user_id)
        )
        quota = result.scalar_one()

        keys_result = await db.execute(
            select(UserApiKey.provider)
            .where(UserApiKey.user_id == user_id)
            .order_by(UserApiKey.provider)
        )
        providers = [row[0] for row in keys_result.all()]

        sources = (
            await db.execute(
                select(
                    UserLLMPreferences.conversation_source,
                    UserLLMPreferences.analysis_source,
                ).where(UserLLMPreferences.user_id == user_id)
            )
        ).first()

        # The stored balance is a real positive number even on an unlimited
        # tier (see _storage_balance_for), so unlimited is masked here rather
        # than surfaced — otherwise the UI would show a countdown for a budget
        # that never runs out.
        total = self.daily_credits_for(tier)
        remaining, total_display = (
            (-1.0, -1.0)
            if total < 0
            else (quota.credit_balance_millis / MILLICREDITS_PER_CREDIT, float(total))
        )

        return UserQuotaSnapshot(
            credits_remaining=remaining,
            credits_total=total_display,
            reset_at=quota.reset_at,
            has_own_key=bool(providers),
            providers=providers,
            conversation_source=sources.conversation_source
            if sources
            else "paperstack",
            analysis_source=sources.analysis_source if sources else "paperstack",
            tier=tier,
        )

    def _tokens_for(self, usage: object | None, estimated_tokens: int | None) -> int:
        """Billable token count for one call.

        Null token fields mean "the provider reported nothing", not zero — so a
        usage object whose counts are all null is treated the same as no usage
        object at all.
        """
        reported = 0
        if usage is not None:
            for field in ("input_tokens", "output_tokens"):
                value = getattr(usage, field, None)
                if isinstance(value, int) and value > 0:
                    reported += value
        if reported > 0:
            return reported
        if estimated_tokens is not None and estimated_tokens > 0:
            return int(estimated_tokens)
        return int(settings.DEFAULT_UNREPORTED_CALL_TOKENS)

    async def _insert_if_missing(
        self, user_id: UUID, db: AsyncSession, tier: str = DEFAULT_TIER
    ) -> None:
        """Seed a new quota row from the tier's budget.

        The balance is set explicitly rather than left to the column
        server_default: that default duplicates the free-tier seed and knows
        nothing about tiers, so relying on it would hand every new paid user a
        free-tier budget on their first request of the day.
        """
        await db.execute(
            text("""
                INSERT INTO user_usage_quotas (user_id, credit_balance_millis)
                VALUES (:user_id, :balance)
                ON CONFLICT (user_id) DO NOTHING
            """),
            {"user_id": user_id, "balance": self._storage_balance_for(tier)},
        )
        await db.flush()

    async def _reset_if_stale(
        self, user_id: UUID, db: AsyncSession, tier: str = DEFAULT_TIER
    ) -> None:
        await db.execute(
            text("""
                UPDATE user_usage_quotas
                SET credit_balance_millis = :balance,
                    reset_at = (now() AT TIME ZONE 'UTC')::date,
                    updated_at = now()
                WHERE user_id = :user_id
                  AND reset_at < (now() AT TIME ZONE 'UTC')::date
            """),
            {"user_id": user_id, "balance": self._storage_balance_for(tier)},
        )
        await db.flush()

    def _storage_balance_for(self, tier: str) -> int:
        """Positive millicredit balance actually written into a quota row.

        Unlimited (-1) must never be *persisted*. The row outlives a tier
        change, so a stored -1 would fail the ``> 0`` gate after a paid user
        was moved back to free — locking them out of a budget they still have.
        Unlimited is a decision made at read time, not a value at rest.

        Each candidate is tried in turn because the -1 can come from *either*
        source: a tier_quotas row set to unlimited, or the env setting itself.
        Falling back to "the env setting for this tier" is not enough — that is
        exactly where the -1 may have come from.
        """
        candidates = (
            self.daily_credits_for(tier),
            int(settings.QUOTA_CREDITS_DAILY),
            int(settings.QUOTA_PAID_CREDITS_DAILY),
        )
        for candidate in candidates:
            if candidate >= 0:
                return candidate * MILLICREDITS_PER_CREDIT
        # Every configured budget is unlimited. Store a non-zero placeholder so
        # a same-day downgrade degrades to "almost none" rather than a hard
        # lockout; the next daily reset restores the real budget.
        return _ROW_BASELINE_FLOOR

    @staticmethod
    def _to_credits_int(millis: int) -> int:
        """Whole credits, for the exhausted-error message. Floors at zero."""
        return max(0, millis) // MILLICREDITS_PER_CREDIT


quota_service = QuotaService()
