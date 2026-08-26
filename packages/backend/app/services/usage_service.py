"""Append-only usage telemetry for the admin usage dashboard.

One row per LLM call, written by call sites via record_usage_event on the
caller's session. Recording is fail-open (landmine 3): a telemetry bug must
never break a user-facing LLM call, so every failure is swallowed with a
warning. This module never commits — callers own their transaction, and
several hold pending quota decrements from resolve_feature_access(commit=
False).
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
    fallback = model or default_model_for(provider)
    return fallback if isinstance(fallback, str) else None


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
