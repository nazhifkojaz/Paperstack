"""Daily per-user quota management for in-house free-tier AI usage."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from typing import ClassVar, Literal
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.models import UserApiKey, UserLLMPreferences, UserUsageQuota
from app.services.exceptions import QuotaExhaustedError

logger = logging.getLogger(__name__)


QuotaFeature = Literal[
    "chat",
    "explain_paraphrase",
    "auto_highlight_quick",
    "auto_highlight_thorough",
    "summary",
]


UserTier = Literal["free", "paid"]

# Callers that omit a tier fall back to free. Under-granting a paid user is a
# support ticket; over-granting a free one is an unbounded cost leak, so the
# default deliberately errs toward the cheaper side.
DEFAULT_TIER: str = "free"

# Last-resort positive value written to a quota row when every configured
# allowance for a feature is unlimited. Never zero: zero is indistinguishable
# from "exhausted" to the decrement guard.
_ROW_BASELINE_FLOOR = 1


@dataclass(frozen=True)
class QuotaFeatureConfig:
    column: str
    setting_name: str
    paid_setting_name: str


@dataclass(frozen=True)
class QuotaCheckResult:
    remaining: int
    reset_at: date | None
    was_reset: bool = False
    unlimited: bool = False


@dataclass(frozen=True)
class UserQuotaSnapshot:
    chat_remaining: int
    chat_total: int
    explain_paraphrase_remaining: int
    explain_paraphrase_total: int
    auto_highlight_quick_remaining: int
    auto_highlight_quick_total: int
    auto_highlight_thorough_remaining: int
    auto_highlight_thorough_total: int
    summary_remaining: int
    summary_total: int
    reset_at: date
    has_own_key: bool
    providers: list[str]
    openrouter_key_mode: str
    tier: str = DEFAULT_TIER


_FEATURES: dict[QuotaFeature, QuotaFeatureConfig] = {
    "chat": QuotaFeatureConfig(
        "chat_uses_remaining",
        "QUOTA_CHAT_DAILY",
        "QUOTA_PAID_CHAT_DAILY",
    ),
    "explain_paraphrase": QuotaFeatureConfig(
        "explain_uses_remaining",
        "QUOTA_EXPLAIN_PARAPHRASE_DAILY",
        "QUOTA_PAID_EXPLAIN_PARAPHRASE_DAILY",
    ),
    "auto_highlight_quick": QuotaFeatureConfig(
        "auto_highlight_quick_remaining",
        "QUOTA_AUTO_HIGHLIGHT_QUICK_DAILY",
        "QUOTA_PAID_AUTO_HIGHLIGHT_QUICK_DAILY",
    ),
    "auto_highlight_thorough": QuotaFeatureConfig(
        "auto_highlight_thorough_remaining",
        "QUOTA_AUTO_HIGHLIGHT_THOROUGH_DAILY",
        "QUOTA_PAID_AUTO_HIGHLIGHT_THOROUGH_DAILY",
    ),
    "summary": QuotaFeatureConfig(
        "summary_uses_remaining",
        "QUOTA_SUMMARY_DAILY",
        "QUOTA_PAID_SUMMARY_DAILY",
    ),
}


class QuotaService:
    """Service for daily quota reset, decrement, and display snapshots."""

    @staticmethod
    def unlimited() -> QuotaCheckResult:
        return QuotaCheckResult(remaining=-1, reset_at=None, unlimited=True)

    def default_for(self, feature: QuotaFeature, tier: str = DEFAULT_TIER) -> int:
        """Public view of the effective daily allowance. -1 means unlimited."""
        return self._default_for(feature, tier)

    async def reset_user_quota(
        self, user_id: UUID, db: AsyncSession, *, tier: str = DEFAULT_TIER
    ) -> None:
        """Restore a user's counters to their tier allowance immediately.

        The escape hatch for the "quota changes apply at next reset" rule: an
        admin raising a limit can hand it to a specific user today instead of
        making them wait for the UTC rollover.
        """
        await self._insert_if_missing(user_id, db, tier)
        await db.execute(
            text("""
                UPDATE user_usage_quotas
                SET chat_uses_remaining = :chat_default,
                    explain_uses_remaining = :explain_default,
                    auto_highlight_quick_remaining = :quick_default,
                    auto_highlight_thorough_remaining = :thorough_default,
                    summary_uses_remaining = :summary_default,
                    reset_at = (now() AT TIME ZONE 'UTC')::date,
                    updated_at = now()
                WHERE user_id = :user_id
            """),
            {"user_id": user_id, **self._defaults_payload(tier)},
        )
        await db.flush()

    async def check_and_decrement(
        self,
        user_id: UUID,
        db: AsyncSession,
        feature: QuotaFeature,
        *,
        tier: str = DEFAULT_TIER,
    ) -> QuotaCheckResult:
        """Atomically reset stale quota rows and decrement one unit for a feature.

        ``tier`` selects the daily allowance. A tier change takes effect at the
        next daily reset, not retroactively — today's row keeps whatever
        allowance it was seeded with.

        A negative allowance means unlimited and short-circuits before the row
        is touched at all, so no counter is consumed and none is written.
        """
        config = _FEATURES[feature]
        default = self._default_for(feature, tier)
        if default < 0:
            return self.unlimited()

        await self._insert_if_missing(user_id, db, tier)

        stmt = text(f"""
            WITH current_day AS (
                SELECT (now() AT TIME ZONE 'UTC')::date AS today
            ),
            candidate AS (
                SELECT
                    user_usage_quotas.user_id,
                    user_usage_quotas.reset_at < current_day.today AS was_reset
                FROM user_usage_quotas, current_day
                WHERE user_usage_quotas.user_id = :user_id
            ),
            updated AS (
                UPDATE user_usage_quotas
                SET {config.column} = CASE
                        WHEN candidate.was_reset THEN :default - 1
                        ELSE {config.column} - 1
                    END,
                    reset_at = CASE
                        WHEN candidate.was_reset THEN current_day.today
                        ELSE user_usage_quotas.reset_at
                    END,
                    updated_at = now()
                FROM current_day, candidate
                WHERE user_usage_quotas.user_id = candidate.user_id
                  AND (
                      candidate.was_reset
                      OR user_usage_quotas.{config.column} > 0
                  )
                RETURNING
                    user_usage_quotas.{config.column} AS remaining,
                    user_usage_quotas.reset_at AS reset_at,
                    candidate.was_reset AS was_reset
            )
            SELECT remaining, reset_at, was_reset FROM updated
        """)
        result = await db.execute(
            stmt,
            {
                "user_id": user_id,
                "default": default,
            },
        )
        row = result.mappings().one_or_none()
        if row is None:
            current = await self._current_remaining(user_id, db, config.column)
            raise QuotaExhaustedError(feature, remaining=current)

        await db.flush()
        return QuotaCheckResult(
            remaining=row["remaining"],
            reset_at=row["reset_at"],
            was_reset=row["was_reset"],
        )

    async def settle_extra_usage(
        self,
        user_id: UUID,
        db: AsyncSession,
        feature: QuotaFeature,
        units: int = 1,
        *,
        tier: str = DEFAULT_TIER,
    ) -> None:
        """Charge additional units for a request that made more than one LLM call.

        The route reserves exactly one unit per HTTP request, which held while
        every feature was one provider call. The agent loop is not: it issues
        one call per step plus the streamed reply, so without settling up, a
        single quota unit buys the whole run and the daily allowance stops
        bounding provider spend at all.

        Floors at zero rather than raising: the calls already happened, so the
        overspend is bounded to the request in flight and the next one is
        refused normally. Fail-open by contract — quota accounting must never
        break a reply that is already streaming. Like check_and_decrement, this
        flushes and leaves the commit to the caller.
        """
        if units < 1:
            return
        config = _FEATURES[feature]
        if self._default_for(feature, tier) < 0:  # unlimited tier
            return
        try:
            await db.execute(
                text(f"""
                    UPDATE user_usage_quotas
                    SET {config.column} = GREATEST(0, {config.column} - :units),
                        updated_at = now()
                    WHERE user_id = :user_id
                      AND reset_at >= (now() AT TIME ZONE 'UTC')::date
                """),
                {"user_id": user_id, "units": units},
            )
            await db.flush()
        except Exception:
            logger.warning(
                "Failed to settle %d extra %s unit(s) for user %s",
                units,
                feature,
                user_id,
                exc_info=True,
            )

    async def get_all_quotas(
        self,
        user_id: UUID,
        db: AsyncSession,
        *,
        tier: str = DEFAULT_TIER,
    ) -> UserQuotaSnapshot:
        """Return all quota counters, resetting stale rows without consuming usage."""
        await self._insert_if_missing(user_id, db, tier)
        await self._reset_if_stale(user_id, db, tier)

        result = await db.execute(
            select(UserUsageQuota).where(UserUsageQuota.user_id == user_id)
        )
        quota = result.scalar_one()

        keys_result = await db.execute(
            select(UserApiKey.provider).where(
                UserApiKey.user_id == user_id,
                UserApiKey.provider == "openrouter",
            )
        )
        providers = [row[0] for row in keys_result.all()]

        mode_result = await db.execute(
            select(UserLLMPreferences.openrouter_key_mode).where(
                UserLLMPreferences.user_id == user_id
            )
        )
        openrouter_key_mode = mode_result.scalar_one_or_none() or "app"

        def _pair(feature: QuotaFeature, remaining: int) -> tuple[int, int]:
            """(remaining, total), reporting -1/-1 for an unlimited allowance.

            The stored counter is a real positive number even on an unlimited
            tier (see _storage_default_for), so it is masked here rather than
            surfaced — otherwise the UI would show a countdown for a feature
            that never runs out.
            """
            total = self._default_for(feature, tier)
            return (-1, -1) if total < 0 else (remaining, total)

        chat = _pair("chat", quota.chat_uses_remaining)
        explain = _pair("explain_paraphrase", quota.explain_uses_remaining)
        quick = _pair("auto_highlight_quick", quota.auto_highlight_quick_remaining)
        thorough = _pair(
            "auto_highlight_thorough", quota.auto_highlight_thorough_remaining
        )
        summary = _pair("summary", quota.summary_uses_remaining)

        return UserQuotaSnapshot(
            chat_remaining=chat[0],
            chat_total=chat[1],
            explain_paraphrase_remaining=explain[0],
            explain_paraphrase_total=explain[1],
            auto_highlight_quick_remaining=quick[0],
            auto_highlight_quick_total=quick[1],
            auto_highlight_thorough_remaining=thorough[0],
            auto_highlight_thorough_total=thorough[1],
            summary_remaining=summary[0],
            summary_total=summary[1],
            reset_at=quota.reset_at,
            has_own_key=bool(providers),
            providers=providers,
            openrouter_key_mode=openrouter_key_mode,
            tier=tier,
        )

    async def _insert_if_missing(
        self, user_id: UUID, db: AsyncSession, tier: str = DEFAULT_TIER
    ) -> None:
        """Seed a new quota row from the tier's allowance.

        The counters are set explicitly rather than left to the column
        server_defaults: those defaults duplicate the free-tier values and know
        nothing about tiers, so relying on them would silently hand every new
        paid user free-tier counters on their first request of the day.
        """
        await db.execute(
            text("""
                INSERT INTO user_usage_quotas (
                    user_id,
                    chat_uses_remaining,
                    explain_uses_remaining,
                    auto_highlight_quick_remaining,
                    auto_highlight_thorough_remaining,
                    summary_uses_remaining
                )
                VALUES (
                    :user_id,
                    :chat_default,
                    :explain_default,
                    :quick_default,
                    :thorough_default,
                    :summary_default
                )
                ON CONFLICT (user_id) DO NOTHING
            """),
            {"user_id": user_id, **self._defaults_payload(tier)},
        )
        await db.flush()

    async def _reset_if_stale(
        self, user_id: UUID, db: AsyncSession, tier: str = DEFAULT_TIER
    ) -> None:
        await db.execute(
            text("""
                UPDATE user_usage_quotas
                SET chat_uses_remaining = :chat_default,
                    explain_uses_remaining = :explain_default,
                    auto_highlight_quick_remaining = :quick_default,
                    auto_highlight_thorough_remaining = :thorough_default,
                    summary_uses_remaining = :summary_default,
                    reset_at = (now() AT TIME ZONE 'UTC')::date,
                    updated_at = now()
                WHERE user_id = :user_id
                  AND reset_at < (now() AT TIME ZONE 'UTC')::date
            """),
            {"user_id": user_id, **self._defaults_payload(tier)},
        )
        await db.flush()

    def _defaults_payload(self, tier: str) -> dict[str, int]:
        """Bind parameters for the five per-feature daily allowances."""
        return {
            "chat_default": self._storage_default_for("chat", tier),
            "explain_default": self._storage_default_for("explain_paraphrase", tier),
            "quick_default": self._storage_default_for("auto_highlight_quick", tier),
            "thorough_default": self._storage_default_for(
                "auto_highlight_thorough", tier
            ),
            "summary_default": self._storage_default_for("summary", tier),
        }

    def _storage_default_for(self, feature: QuotaFeature, tier: str) -> int:
        """Positive baseline actually written into a quota row.

        Unlimited (-1) must never be *persisted*. The row outlives a tier
        change, so a stored -1 would fail the ``> 0`` guard in the decrement
        CTE after a paid user was moved back to free — locking them out of a
        feature they still have quota for. Unlimited is a decision made at read
        time, not a value at rest.

        Each candidate is tried in turn because the -1 can come from *either*
        source: a tier_quotas row set to unlimited, or the env setting itself.
        Falling back to "the env setting for this tier" is not enough — that is
        exactly where the -1 may have come from.
        """
        config = _FEATURES[feature]
        candidates = (
            self._default_for(feature, tier),
            int(getattr(settings, config.setting_name)),
            int(getattr(settings, config.paid_setting_name)),
        )
        for candidate in candidates:
            if candidate >= 0:
                return candidate
        # Every configured allowance is unlimited. Store a non-zero placeholder
        # so a same-day downgrade degrades to "almost none" rather than a hard
        # lockout; the next daily reset restores the real allowance.
        return _ROW_BASELINE_FLOOR

    _VALID_COLUMNS: ClassVar[frozenset[str]] = frozenset(
        config.column for config in _FEATURES.values()
    )

    async def _current_remaining(
        self,
        user_id: UUID,
        db: AsyncSession,
        column: str,
    ) -> int:
        if column not in self._VALID_COLUMNS:
            raise ValueError(f"Unknown quota column: {column}")
        result = await db.execute(
            text(f"""
                SELECT {column}
                FROM user_usage_quotas
                WHERE user_id = :user_id
            """),
            {"user_id": user_id},
        )
        value = result.scalar_one_or_none()
        return int(value or 0)

    def _default_for(self, feature: QuotaFeature, tier: str = DEFAULT_TIER) -> int:
        """Daily allowance for a feature on a tier.

        The tier_quotas table wins when it has a row; the env settings are the
        fallback for an unseeded or unreachable database.
        """
        from app.services.config_service import config_service

        override = config_service.tier_quota(tier, feature)
        if override is not None:
            return int(override)

        config = _FEATURES[feature]
        setting_name = (
            config.paid_setting_name if tier == "paid" else config.setting_name
        )
        return int(getattr(settings, setting_name))


quota_service = QuotaService()
