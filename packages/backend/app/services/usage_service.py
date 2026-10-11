"""Append-only usage telemetry, and the credit charge that rides with it.

One row per LLM call, written by call sites via ``charge_and_record`` on the
caller's session. Recording is fail-open (landmine 3): a telemetry bug must
never break a user-facing LLM call, so every failure is swallowed with a
warning. This module never commits — callers own their transaction.

``charge_and_record`` is the pairing every call site should reach for: it
writes the telemetry row *and* deducts the call's credits, because both are
computed from the same token counts at the same moment. ``record_usage_event``
remains available for the rare site that has telemetry to write and nothing to
charge.
"""

import logging
from typing import Literal, Optional
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import UsageEvent
from app.services.llm_service import TokenUsage, default_model_for

logger = logging.getLogger(__name__)

# Single source of truth for the feature vocabulary (landmine 4): telemetry
# (Phase B call sites) and the dashboard schemas (Phase C) import this
# Literal — never a module-level set copied around.
UsageFeature = Literal[
    "chat",
    "explain_paraphrase",
    "auto_highlight_quick",
    "auto_highlight_thorough",
    "summary",
    "collection_insight",
    "paper_queries",
]


def effective_model(
    llm_service: object, provider: str, model: str | None
) -> str | None:
    """Model id a usage event should attribute, post-fallback.

    Prefers ``LLMService.last_model`` (set where the request payload's model
    is resolved: None -> provider default, and the OpenCode fallback retry),
    falling back to the call site's own model-or-default. ``getattr`` keeps
    this safe against the MagicMock LLM services used in test suites, where
    the attribute would otherwise be an unusable mock object.
    """
    resolved = getattr(llm_service, "last_model", None)
    if isinstance(resolved, str) and resolved:
        return resolved
    if model:
        return model
    try:
        fallback = default_model_for(provider)
    except ValueError:
        # Only our keys have a default; telemetry must never raise over it.
        return None
    return fallback if isinstance(fallback, str) else None


def effective_provider(llm_service: object, provider: str) -> str:
    """Provider a usage event should attribute: who actually answered.

    Call sites pass the key path they resolved, and for our key that is always
    'opencode' — but an app-key alias may be served by Claude, or by OpenCode
    after Claude fell back. ``LLMService.last_provider`` knows which; the call
    site's value is the fallback for services that never set it (and for the
    MagicMock services in tests, hence the isinstance guard).
    """
    resolved = getattr(llm_service, "last_provider", None)
    return resolved if isinstance(resolved, str) and resolved else provider


def effective_model_alias(llm_service: object) -> str | None:
    """Branded catalog id the last call was made under, if it had one.

    ``effective_model`` reports what went on the wire; this reports what the
    user picked. They differ only for the Paper* aliases, where the upstream
    is re-pointable from /admin — recording both is what keeps "what did
    PaperSmart cost us" answerable separately from "what did glm-5.3 cost us".

    Same ``getattr``/``isinstance`` guard as ``effective_model``: the MagicMock
    LLM services in the test suites would otherwise yield a mock object.
    """
    alias = getattr(llm_service, "last_model_alias", None)
    return alias if isinstance(alias, str) and alias else None


async def charge_and_record(
    db: AsyncSession,
    llm_service: object,
    *,
    user_id: UUID | None,
    tier: str,
    feature: UsageFeature,
    provider: str,
    model: str | None,
    key_mode: str | None,
    usage: TokenUsage | None,
    latency_ms: Optional[int],
    status: str = "ok",
    estimated_tokens: int | None = None,
) -> None:
    """Record one call's telemetry and charge it against the user's credits.

    The two belong together: telemetry is written exactly where the token
    counts are known, which is exactly where the credit charge has to be
    computed. Pairing them in one helper is what stops a new call site from
    recording usage it never charges for — the failure mode that let the agent
    loop run a whole multi-call turn on a single quota unit.

    **BYOK is fully exempt.** A user spending their own OpenRouter key is
    neither gated nor charged, so only ``key_mode == "app"`` reaches the
    deduction — literally, not ``(key_mode or "app")``: a caller that could
    not say which key paid for the call has not established that ours did.
    The charge is priced off the *branded* id where there is one
    (``last_model_alias``), because that is the row carrying the multiplier;
    the fallback-retry target has no alias and no catalog row, so it prices at
    the neutral 1.0x on its own.

    **Failed calls are not charged.** ``status != "ok"`` means the provider
    produced nothing — a 429 above all — and charging the unreported-call
    default for those would let a provider outage drain every user's budget.
    A stream that dies *after* tokens were sent is recorded as ``ok`` with null
    usage and does get charged, which is right: those tokens were real.

    Like ``record_usage_event`` and the rest of the credit path, this never
    commits — it rides the caller's transaction.
    """
    upstream = effective_model(llm_service, provider, model) or "unknown"
    alias = effective_model_alias(llm_service)

    await record_usage_event(
        db,
        user_id=user_id,
        feature=feature,
        provider=effective_provider(llm_service, provider),
        model=upstream,
        model_alias=alias,
        key_mode=key_mode or "app",
        usage=usage,
        latency_ms=latency_ms,
        status=status,
    )

    if user_id is None or key_mode != "app" or status != "ok":
        return

    from app.services.quota_service import quota_service

    await quota_service.deduct_credits(
        user_id,
        db,
        model_id=alias or upstream,
        usage=usage,
        estimated_tokens=estimated_tokens,
        tier=tier,
    )


async def record_usage_event(
    db: AsyncSession,
    *,
    user_id: UUID | None,
    feature: UsageFeature,
    provider: str,
    model: str,
    key_mode: str,
    usage: TokenUsage | None,
    latency_ms: Optional[int],
    status: str = "ok",
    model_alias: str | None = None,
) -> None:
    """Queue one usage_events row on the caller's session.

    ``model`` is the id actually sent upstream; ``model_alias`` is the branded
    catalog id it was selected as, or None when the two are the same.

    Fail-open: any failure is logged and swallowed. Inserts only — never
    flushes or commits. The INSERT rides the caller's own flush/commit, so
    a telemetry failure cannot poison the caller's transaction from here
    (a swallowed flush error would leave an aborted transaction behind and
    break their commit later — worse than losing one telemetry row).
    """
    try:
        db.add(
            UsageEvent(
                user_id=user_id,
                feature=feature,
                provider=provider,
                model=model,
                model_alias=model_alias,
                key_mode=key_mode,
                input_tokens=usage.input_tokens if usage else None,
                output_tokens=usage.output_tokens if usage else None,
                cached_tokens=usage.cached_tokens if usage else None,
                latency_ms=latency_ms,
                status=status,
            )
        )
    except Exception:
        logger.warning(
            "Failed to record usage event (feature=%s, provider=%s, model=%s)",
            feature,
            provider,
            model,
            exc_info=True,
        )
