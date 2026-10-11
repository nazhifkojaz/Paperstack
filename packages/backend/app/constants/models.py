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
    requires_byok: bool,
    supports_tools: bool = False,
    upstream_model: str | None = None,
    credit_multiplier: float = 1.0,
) -> ModelEntry:
    return {
        "id": model_id,
        "label": label,
        "description": description,
        "requires_byok": requires_byok,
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
        False,
        supports_tools,
        upstream_model=upstream_model,
        credit_multiplier=credit_multiplier,
    )


def _openrouter_model(
    model_id: str,
    label: str,
    description: str,
    supports_tools: bool = False,
) -> ModelEntry:
    return _model_entry(model_id, label, description, True, supports_tools)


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
# supports_tools values come from scripts/smoke_tool_calling.py, re-run
# 2026-08-26 against the upstream ids below. Every one passed the two-round
# probe; see the note after the list on the one Go model deliberately left out.
FALLBACK_OPENCODE_MODELS: list[ModelEntry] = [
    _opencode_model(
        "paper-fast",
        "PaperFast",
        "Fastest responses, lightest on your credits",
        supports_tools=True,
        upstream_model="deepseek-v4-flash",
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
# ox-alpha-free is likewise absent from the catalog but still very much in
# use: it is settings.OPENCODE_FALLBACK_MODEL, the retry target when a
# primary is capped or down. The retry sends it as a raw upstream id, which
# needs no catalog row and charges at the default 1.0x multiplier.

# BYOK-only models served through the user's own OpenRouter key.
# supports_tools values verified live via scripts/smoke_tool_calling.py
# (qwen/qwen3.6-plus fails round 2 of the tool loop — empty final content).
FALLBACK_OPENROUTER_MODELS: list[ModelEntry] = [
    _openrouter_model(
        "anthropic/claude-fable-5",
        "Claude Fable 5",
        "Anthropic's Claude Fable model through OpenRouter",
        supports_tools=True,
    ),
    _openrouter_model(
        "qwen/qwen3.7-plus",
        "Qwen3.7 Plus",
        "Qwen's plus model through OpenRouter",
        supports_tools=True,
    ),
    _openrouter_model(
        "minimax/minimax-m3",
        "MiniMax M3",
        "MiniMax's M3 model through OpenRouter",
        supports_tools=True,
    ),
    _openrouter_model(
        "anthropic/claude-opus-4.8",
        "Claude Opus 4.8",
        "Anthropic's Claude Opus model through OpenRouter",
        supports_tools=True,
    ),
    _openrouter_model(
        "x-ai/grok-4.3",
        "Grok 4.3",
        "xAI's Grok model through OpenRouter",
        supports_tools=True,
    ),
    _openrouter_model(
        "openai/gpt-5.5",
        "GPT-5.5",
        "OpenAI's GPT model through OpenRouter",
        supports_tools=True,
    ),
    _openrouter_model(
        "deepseek/deepseek-v4-pro",
        "DeepSeek V4 Pro",
        "DeepSeek's V4 Pro model through OpenRouter",
        supports_tools=True,
    ),
    _openrouter_model(
        "deepseek/deepseek-v4-flash",
        "DeepSeek V4 Flash",
        "DeepSeek's V4 Flash model through OpenRouter",
        supports_tools=True,
    ),
    _openrouter_model(
        "qwen/qwen3.6-plus",
        "Qwen3.6 Plus",
        "Qwen's plus model through OpenRouter",
    ),
]

# Provider defaults used when the catalog has no row flagged is_provider_default.
FALLBACK_DEFAULT_OPENCODE_MODEL = "paper-fast"
# BYOK users without a model preference keep the pre-migration default; the
# :free slug is valid on OpenRouter but intentionally not user-selectable, so it
# is not part of FALLBACK_OPENROUTER_MODELS.
FALLBACK_DEFAULT_OPENROUTER_MODEL = "nvidia/nemotron-3-super-120b-a12b:free"
