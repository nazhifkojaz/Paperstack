"""Built-in LLM model catalog — the seed and the fallback.

The live catalog lives in the ``llm_models`` table and is edited from the admin
console. This module holds the values that catalog is *seeded* from, and that
``config_service`` falls back to when the table is empty or unreachable, so the
app still boots and serves chat with no database rows at all.

It deliberately imports nothing from ``app.services``: ``config_service`` reads
these constants and ``llm_service`` reads ``config_service``, so the fallback
has to sit below both to keep that chain acyclic.

Editing these values changes only the fallback and any *future* seed — a
database that has already been seeded is unaffected. Change models through the
admin console instead; this list exists for cold-start safety.
"""

from __future__ import annotations

ModelEntry = dict[str, object]


def _model_entry(
    model_id: str,
    label: str,
    description: str,
    supports_tools: bool = False,
    upstream_model: str | None = None,
    credit_multiplier: float = 1.0,
) -> ModelEntry:
    return {
        "id": model_id,
        "label": label,
        "description": description,
        "supports_tools": supports_tools,
        # Provider-side id to actually send. None means ``id`` is already the
        # provider's own spelling.
        "upstream_model": upstream_model,
        # OpenCode model to retry on when this one's provider fails; None means
        # settings.OPENCODE_FALLBACK_MODEL. Only the database sets it today.
        "fallback_model": None,
        # Weight on (input + output) tokens when charging the credit budget.
        "credit_multiplier": credit_multiplier,
    }


def _opencode_model(
    model_id: str,
    label: str,
    description: str,
    supports_tools: bool = False,
    upstream_model: str | None = None,
    credit_multiplier: float = 1.0,
) -> ModelEntry:
    return _model_entry(
        model_id,
        label,
        description,
        supports_tools,
        upstream_model=upstream_model,
        credit_multiplier=credit_multiplier,
    )


# Free-tier models served through the in-house OpenCode Go subscription,
# published under branded ids rather than the provider's own.
#
# The alias is the contract: `upstream_model` is what actually goes on the
# wire, so re-pointing PaperSmart at a different Go model is an /admin edit,
# not a migration of every user preference that named the old id. Users pick
# a tier of capability; we pick what serves it.
#
# `credit_multiplier` weights each model against the shared daily credit
# budget, which is what makes all three safe to leave on min_tier='free':
# the heavy ones drain the pool faster instead of being locked away.
#
# supports_tools values come from scripts/smoke_tool_calling.py, last run on
# 2026-12-30 for PaperFast's upstream and on 2026-08-26 for the others. Every one
# passed the two-round probe; see the note after the list on the one Go model deliberately left out.
FALLBACK_OPENCODE_MODELS: list[ModelEntry] = [
    _opencode_model(
        "paper-fast",
        "PaperFast",
        "Fastest responses, lightest on your credits",
        supports_tools=True,
        upstream_model="deepseek-v4.1-flash",
        credit_multiplier=1.0,
    ),
    _opencode_model(
        "paper-balanced",
        "PaperBalanced",
        "Balanced quality and cost, 2x credits",
        supports_tools=True,
        upstream_model="deepseek-v4-pro",
        credit_multiplier=2.0,
    ),
    _opencode_model(
        "paper-smart",
        "PaperSmart",
        "Deepest reasoning, 3x credit cost",
        supports_tools=True,
        upstream_model="glm-5.3",
        credit_multiplier=3.0,
    ),
]

# kimi-k3 backs no Paper* alias. The provider lists it in /models, but this
# subscription's key gets HTTP 403 {"model":"kimi-k3"} on every request —
# plain chat included, not just tool calls. That is an entitlement gate, not
# a bad id: an unknown id returns 401 "Model X is not supported" instead. 403
# is not in _should_fall_back's retry set (llm_service.py), so pointing an
# alias at it would hand users a hard failure with no fallback. Reconsider it
# (and re-probe supports_tools) if the plan starts granting it.
#
# deepseek-v4.1-flash is likewise absent from the catalog but still very much
# in use: it is settings.OPENCODE_FALLBACK_MODEL, the retry target when a
# primary is capped or down. The retry sends it as a raw upstream id, which
# needs no catalog row and charges at the default 1.0x multiplier.

# The app-key default when the catalog has no row flagged is_provider_default.
FALLBACK_DEFAULT_OPENCODE_MODEL = "paper-fast"

# There is no BYOK catalog. A user on their own OpenCode key picks straight from
# OpenCode's model list, so there is nothing to seed and no default to fall back
# on: a BYOK pick always names its model.
