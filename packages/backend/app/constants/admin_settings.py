"""Allowlist of runtime-editable settings.

``Settings`` also holds ``DATABASE_URL``, ``JWT_SECRET``, ``ENCRYPTION_KEY``,
and every OAuth secret. A generic "edit any setting" endpoint over that object
is a credential-disclosure and remote-compromise primitive one bug away from
disaster, so this module exists to make the editable surface explicit.

Three rules, all load-bearing:

1. **Allowlist, never denylist, never reflection.** Adding a field to
   ``Settings`` must not silently make it editable. A new secret added next
   year is safe by default because it is absent from this list.
2. **The GET endpoint reads only these keys.** Secrets are therefore not merely
   uneditable but unreadable through the admin API.
3. **Start-only values are excluded.** ``EXTRACTION_BACKEND``, the ``HTTP_*``
   pool sizes, and the concurrency caps are read once at process start; the
   console cannot restart the app, so offering them would imply a change that
   silently does not happen.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional


@dataclass(frozen=True)
class SettingSpec:
    key: str
    type: Literal["int", "float", "bool", "str"]
    label: str
    description: str
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    choices: Optional[tuple[str, ...]] = None

    def coerce(self, value: object) -> object:
        """Validate and normalise an incoming value.

        Raises ValueError with a user-facing message on anything invalid.
        """
        if self.type == "bool":
            if isinstance(value, bool):
                return value
            raise ValueError(f"{self.key} must be a boolean")

        if self.type == "str":
            if not isinstance(value, str):
                raise ValueError(f"{self.key} must be a string")
            if self.choices and value not in self.choices:
                raise ValueError(
                    f"{self.key} must be one of: {', '.join(self.choices)}"
                )
            return value

        # Reject bools before numbers: bool is a subclass of int in Python, so
        # `True` would otherwise sail through as the integer 1.
        if isinstance(value, bool):
            raise ValueError(f"{self.key} must be a number")
        if not isinstance(value, (int, float)):
            raise ValueError(f"{self.key} must be a number")

        number = int(value) if self.type == "int" else float(value)
        if self.type == "int" and float(value) != number:
            raise ValueError(f"{self.key} must be a whole number")
        if self.minimum is not None and number < self.minimum:
            raise ValueError(f"{self.key} must be >= {self.minimum}")
        if self.maximum is not None and number > self.maximum:
            raise ValueError(f"{self.key} must be <= {self.maximum}")
        return number


_SPECS: tuple[SettingSpec, ...] = (
    # --- Retrieval ---
    SettingSpec(
        "CHAT_TOP_K_SINGLE_PDF",
        "int",
        "Chat top-K (single PDF)",
        "Chunks retrieved for a single-paper chat turn.",
        minimum=1,
        maximum=50,
    ),
    SettingSpec(
        "CHAT_TOP_K_COLLECTION",
        "int",
        "Chat top-K (collection)",
        "Chunks retrieved for a collection chat turn.",
        minimum=1,
        maximum=50,
    ),
    SettingSpec(
        "EXPLAIN_TOP_K",
        "int",
        "Explain top-K",
        "Chunks retrieved for explain/paraphrase.",
        minimum=1,
        maximum=20,
    ),
    SettingSpec(
        "HYBRID_SEMANTIC_WEIGHT",
        "float",
        "Hybrid semantic weight",
        "Weight of vector similarity in hybrid search.",
        minimum=0.0,
        maximum=1.0,
    ),
    SettingSpec(
        "HYBRID_KEYWORD_WEIGHT",
        "float",
        "Hybrid keyword weight",
        "Weight of keyword matching in hybrid search.",
        minimum=0.0,
        maximum=1.0,
    ),
    # --- Reranker ---
    SettingSpec(
        "RERANKER_POOL_K",
        "int",
        "Reranker pool size",
        "Candidates pulled before reranking. Voyage bills per token, so cost "
        "scales with this value.",
        minimum=1,
        maximum=200,
    ),
    SettingSpec(
        "COLLECTION_RERANK_PER_PDF_CAP",
        "int",
        "Per-PDF rerank cap",
        "Max pool candidates one paper may contribute in collection chat.",
        minimum=1,
        maximum=50,
    ),
    # --- Collection analysis ---
    SettingSpec(
        "DUPLICATE_SIMILARITY_THRESHOLD",
        "float",
        "Duplicate threshold",
        "Cosine similarity above which two papers are near-duplicates.",
        minimum=0.5,
        maximum=1.0,
    ),
    SettingSpec(
        "DUPLICATE_MAX_PAIRS",
        "int",
        "Duplicate pair cap",
        "Max near-duplicate pairs returned per collection.",
        minimum=1,
        maximum=200,
    ),
    # --- Knowledge graph ---
    SettingSpec(
        "GRAPH_MAX_NODES",
        "int",
        "Graph max nodes",
        "Node cap for the collection knowledge graph.",
        minimum=10,
        maximum=1000,
    ),
    SettingSpec(
        "GRAPH_SEMANTIC_EDGE_FLOOR",
        "float",
        "Graph semantic floor",
        "Minimum similarity for a semantic edge.",
        minimum=0.0,
        maximum=1.0,
    ),
    SettingSpec(
        "GRAPH_SEMANTIC_TOP_K",
        "int",
        "Graph semantic top-K",
        "Semantic edges kept per node.",
        minimum=1,
        maximum=50,
    ),
    SettingSpec(
        "GRAPH_SHARED_REF_JACCARD",
        "float",
        "Graph shared-ref Jaccard",
        "Minimum Jaccard overlap for a shared-reference edge.",
        minimum=0.0,
        maximum=1.0,
    ),
    SettingSpec(
        "GRAPH_SHARED_TOP_K",
        "int",
        "Graph shared-ref top-K",
        "Shared-reference edges kept per node.",
        minimum=1,
        maximum=50,
    ),
    # --- Recommendations ---
    SettingSpec(
        "RECOMMENDATIONS_MAX_RESULTS",
        "int",
        "Recommendation results",
        "Max related works suggested per collection.",
        minimum=1,
        maximum=50,
    ),
    SettingSpec(
        "RECOMMENDATIONS_MIN_CITING",
        "int",
        "Recommendation min citing",
        "How many member papers must cite a work before it is suggested.",
        minimum=1,
        maximum=20,
    ),
    SettingSpec(
        "RECOMMENDATIONS_MAX_BACKFILL",
        "int",
        "Recommendation backfill cap",
        "OpenAlex lookups per recommendations request.",
        minimum=1,
        maximum=200,
    ),
    # --- Reasoning ---
    SettingSpec(
        "OPENROUTER_REASONING_ENABLED",
        "bool",
        "Reasoning enabled",
        "Enable extended reasoning on OpenRouter calls.",
    ),
    SettingSpec(
        "OPENROUTER_REASONING_EFFORT",
        "str",
        "Reasoning effort",
        "Reasoning depth for OpenRouter calls.",
        choices=("low", "medium", "high"),
    ),
    SettingSpec(
        "ANTHROPIC_EFFORT",
        "str",
        "Claude effort",
        "Thinking depth for one-shot Claude calls: chat replies, summaries, "
        "highlights. Higher costs more credits and adds latency.",
        choices=("low", "medium", "high"),
    ),
    SettingSpec(
        "ANTHROPIC_AGENT_EFFORT",
        "str",
        "Claude agent effort",
        "Thinking depth for Claude's agent tool rounds.",
        choices=("low", "medium", "high"),
    ),
    # --- Agent chat harness ---
    SettingSpec(
        "AGENT_CHAT_ENABLED",
        "bool",
        "Agent chat enabled",
        "Kill switch for the agentic chat loop. Only models flagged as "
        "tool-calling in the catalog use it; everything else stays one-shot.",
    ),
    SettingSpec(
        "AGENT_MAX_STEPS",
        "int",
        "Agent max steps",
        "Hard cap on LLM calls per message in the agent loop.",
        minimum=1,
        maximum=20,
    ),
    SettingSpec(
        "AGENT_MAX_TOOL_OUTPUT_CHARS",
        "int",
        "Agent tool output cap",
        "Characters kept per tool result fed back to the model.",
        minimum=500,
        maximum=20000,
    ),
    SettingSpec(
        "AGENT_TEXT_PROTOCOL_ENABLED",
        "bool",
        "Text protocol enabled",
        "Reserved for the text-protocol fallback rung; has no effect until "
        "that ships. Models without native tool calling go straight to "
        "one-shot RAG for now.",
    ),
    SettingSpec(
        "AGENT_REQUIRE_GROUNDING",
        "bool",
        "Require grounding",
        "When the model tries to finalize without any tool call, nudge it "
        "once to verify against the paper or give a scoped redirect.",
    ),
    SettingSpec(
        "AGENT_INTENT_GATE_ENABLED",
        "bool",
        "Intent gate enabled",
        "Embedding-similarity pre-gate that short-circuits clearly "
        "off-scope messages before any LLM call. Tune the threshold from "
        "telemetry before enabling.",
    ),
    SettingSpec(
        "AGENT_INTENT_GATE_MIN_SIMILARITY",
        "float",
        "Intent gate threshold",
        "Max chunk similarity below which the pre-gate short-circuits.",
        minimum=0.0,
        maximum=1.0,
    ),
)

EDITABLE_SETTINGS: dict[str, SettingSpec] = {spec.key: spec for spec in _SPECS}
