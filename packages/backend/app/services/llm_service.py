"""LLM service for auto-highlight paper analysis and chat streaming."""

from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass
from typing import Any, AsyncIterator, Awaitable, Callable, Optional

import anthropic
import httpx

from app.core.anthropic_client import (
    get_anthropic_client,
    get_opencode_messages_client,
)
from app.schemas.types import ChatMessageDict, HighlightDict
from app.services import anthropic_adapter, responses_adapter
from app.services.config_service import APP_KEY_PROVIDERS, config_service
from app.services.exceptions import (
    AnthropicUnavailableError,
    LLMProviderError,
    LLMRateLimitError,
    LLMRefusalError,
    ModelUnavailableError,
    ModelUnsupportedError,
)
from app.services.format_detection import detect_format
from app.services.model_formats import (
    MESSAGES,
    NONE,
    RESPONSES,
    model_formats,
    source_for_provider,
)
from app.core.config import settings

logger = logging.getLogger(__name__)

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
# OpenCode Go (the subscription) and OpenCode Zen (pay-as-you-go) share one
# account-wide key and differ only in base URL. Our own key is on Go.
OPENCODE_BASE_URL = "https://opencode.ai/zen/go/v1"
OPENCODE_ZEN_BASE_URL = "https://opencode.ai/zen/v1"

# Wire provider name -> base URL, for everything OpenCode serves. 'opencode' is
# our key (branded aliases, the fallback ladder); the other two are a user's
# own key, called with the model they picked and nothing in between.
_OPENCODE_BASE_URLS = {
    "opencode": OPENCODE_BASE_URL,
    "opencode-go": OPENCODE_BASE_URL,
    "opencode-zen": OPENCODE_ZEN_BASE_URL,
}
BYOK_OPENCODE_PROVIDERS = frozenset({"opencode-go", "opencode-zen"})

# OpenCode Go requires `x-opencode-session` on every request. From 2026-09-06 a
# request without it may be rejected outright, so this is a hard dependency and
# not a nicety.
OPENCODE_SESSION_HEADER = "x-opencode-session"


def default_model_for(provider: str) -> str:
    """Resolve the default model for a provider from the live catalog.

    This is a function, never a module constant. The previous
    ``DEFAULT_FREE_MODEL = FREE_MODELS[0]["id"]`` form was evaluated once at
    import and copied by every ``from ... import`` consumer, so an admin edit
    could never reach them.
    """
    return config_service.default_model_for(provider)


def resolve_opencode_model(model: str | None) -> tuple[str, str, str | None]:
    """Turn a requested OpenCode model into (alias, upstream, alias_or_None).

    The catalog publishes branded ids (``paper-fast``) that map to whatever
    provider model currently serves them. This is the one place that mapping
    is applied, so every OpenCode entry point — plain call, tool round, stream
    — brands identically and no call site has to know aliases exist.

    The third element is the alias *only when it differs* from the upstream id,
    which is exactly the value telemetry and the credit charge want: null for a
    model sent under its own name, including the fallback target, which has no
    catalog row and is therefore priced at the default multiplier.
    """
    alias = model or default_model_for("opencode")
    upstream = config_service.upstream_model_for(alias)
    return alias, upstream, (alias if alias != upstream else None)


@dataclass(frozen=True)
class AppModelRoute:
    """Where an app-key model id is served, and where it falls back to."""

    alias: str
    # 'opencode' or 'anthropic' — whichever provider the catalog row names.
    provider: str
    upstream: str
    # The branded id when it differs from the upstream (telemetry, pricing).
    alias_used: str | None
    # OpenCode upstream to retry on when ``provider`` can't answer. None means
    # settings.OPENCODE_FALLBACK_MODEL.
    fallback: str | None


def resolve_app_model(model: str | None) -> AppModelRoute:
    """Resolve an app-key model id to its provider, upstream, and fallback.

    Extends ``resolve_opencode_model`` from "which model" to "which provider":
    the catalog row decides both, so moving PaperFast from OpenCode to Claude
    is an /admin edit, like moving it between two OpenCode models already is.
    Ids with no catalog row — the raw fallback targets — are OpenCode's.
    """
    alias, upstream, alias_used = resolve_opencode_model(model)
    provider = config_service.provider_for(alias)
    if provider not in APP_KEY_PROVIDERS:
        provider = "opencode"
    return AppModelRoute(
        alias=alias,
        provider=provider,
        upstream=upstream,
        alias_used=alias_used,
        fallback=config_service.fallback_model_for(alias),
    )


def _ladder_fallback(route: AppModelRoute) -> str | None:
    """The model the OpenCode ladder retries on when its first attempt fails.

    An OpenCode row's own ``fallback_model`` wins over the global one. After a
    Claude hop the first OpenCode attempt already *was* the row's fallback, so
    the next step down is the global ``OPENCODE_FALLBACK_MODEL``.
    """
    if route.provider == "opencode" and route.fallback:
        return route.fallback
    return settings.OPENCODE_FALLBACK_MODEL


# --- Claude request shape -------------------------------------------------
#
# The Claude path targets the 5.x models: adaptive thinking (on by default),
# effort as the depth control, and no sampling params — Haiku 5.5 and Sonnet
# 5.5 return 400 on a non-default temperature, which every other path sends.

# Room for adaptive thinking as well as the reply; thinking counts toward it.
_ANTHROPIC_MAX_TOKENS = 16_000

# Lets a tool round replay thinking blocks after the agent loop has blanked an
# old tool output. Accounts created on or after 2026-08-31 — any Console org
# made to claim the plan's credits — otherwise get a 400 for that history edit;
# with "drop_block" the API drops the invalidated reasoning instead.
_THINKING_BINDING_BETA = "thinking-binding-controls-2026-08-01"

# Server-side refusal rescue: a decline in a covered category (frontier_llm,
# cyber) is retried on another Claude model inside the same call, before our
# own OpenCode fallback is needed. Haiku 5.5 has none, and rejects the field.
_SERVER_FALLBACK_BETA = "server-side-fallback-2026-07-01"
_SERVER_FALLBACK_MODELS = frozenset(
    {"claude-sonnet-5-5", "claude-opus-5-5", "claude-opus-5", "claude-fable-5-1"}
)


def _anthropic_options(
    upstream: str, *, tool_round: bool
) -> tuple[list[str], dict[str, Any]]:
    """Beta flags and extra params for one Claude request."""
    betas: list[str] = []
    extras: dict[str, Any] = {}
    if tool_round:
        betas.append(_THINKING_BINDING_BETA)
        extras["thinking"] = {
            "type": "adaptive",
            "block_binding": {"prefix_mismatch_behavior": "drop_block"},
        }
    if upstream in _SERVER_FALLBACK_MODELS:
        betas.append(_SERVER_FALLBACK_BETA)
        extras["fallbacks"] = "default"
    return betas, extras


def _anthropic_error(exc: anthropic.APIError) -> LLMProviderError | LLMRateLimitError:
    """Translate an SDK error into the domain exceptions every caller handles."""
    if isinstance(exc, anthropic.APIStatusError):
        if exc.status_code == 429:
            return LLMRateLimitError("anthropic")
        kind = getattr(exc, "type", None) or "error"
        return LLMProviderError(
            "anthropic", exc.status_code, f"{kind}: {exc.message}"[:300]
        )
    return LLMProviderError("anthropic", 0, str(exc)[:300])


def _raise_on_refusal(message: Any, provider: str = "anthropic") -> None:
    if getattr(message, "stop_reason", None) == "refusal":
        details = getattr(message, "stop_details", None)
        raise LLMRefusalError(provider, getattr(details, "category", None))


def _anthropic_usage(usage: Any) -> TokenUsage | None:
    if usage is None:
        return None
    return TokenUsage(*anthropic_adapter.usage_counts(usage))


_POOL_EXHAUSTED_MARKERS = ("billing_error", "credit balance", "usage limit")


def _describe_anthropic_failure(exc: Exception) -> tuple[int, str]:
    """(log level, reason) for leaving Claude.

    The fallback is silent to users, so the log is the only place a broken
    Claude path shows up: anything that looks like our own request being wrong
    is an ERROR, while the pool running dry and transient outages are expected
    weather.
    """
    if isinstance(exc, AnthropicUnavailableError):
        return logging.WARNING, "ANTHROPIC_API_KEY is not configured"
    if isinstance(exc, LLMRefusalError):
        return logging.WARNING, f"Claude declined ({exc.category or 'uncategorised'})"
    if isinstance(exc, LLMRateLimitError):
        return logging.WARNING, "Claude rate limit"
    status = getattr(exc, "status_code", 0)
    text = str(exc).lower()
    if status == 402 or any(marker in text for marker in _POOL_EXHAUSTED_MARKERS):
        return logging.WARNING, "Claude credit pool exhausted or spend limit reached"
    if status == 0 or status >= 500:
        return logging.WARNING, "Claude unavailable"
    return logging.ERROR, "Claude rejected the request (payload or configuration bug?)"


CATEGORY_DEFINITIONS = {
    "findings": "Key results, conclusions, statistical outcomes, novel contributions",
    "methods": "Core experimental design, techniques, key parameters",
    "definitions": "Important terminology, formal definitions, acronyms introduced",
    "limitations": "Stated limitations, caveats, threats to validity, future work",
    "background": "Critical prior work referenced, foundational context",
}


def strip_markdown_fences(text: str | None) -> str:
    """Strip markdown code fences from LLM response."""
    if not text:
        return ""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```\w*\n?", "", text)
    if text.endswith("```"):
        text = text[:-3]
    return text.strip()


def _parse_highlights_json(raw_response: str | None) -> list[HighlightDict]:
    """Parse and validate LLM response into highlight list."""
    if not raw_response:
        logger.warning("Empty LLM response in highlight extraction")
        return []
    cleaned = strip_markdown_fences(raw_response)

    # Sanitize literal newlines inside JSON string values (some LLMs emit these)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        sanitized = re.sub(r'(?<=[^\\])\n(?=[^"]*")', " ", cleaned)
        try:
            data = json.loads(sanitized)
        except json.JSONDecodeError as e:
            raise ValueError(f"Failed to parse LLM response as JSON: {e}")

    if not isinstance(data, list):
        raise ValueError(f"Expected JSON array, got {type(data).__name__}")

    highlights = []
    for item in data:
        highlights.append(
            {
                "text": item.get("text", ""),
                "page": item.get("page", 0),
                "category": item.get("category", "unknown"),
                "reason": item.get("reason", ""),
            }
        )

    return highlights


@dataclass(frozen=True)
class ToolCall:
    """One parsed function call from an assistant message."""

    id: str
    name: str
    arguments: dict


@dataclass(frozen=True)
class ToolCallResponse:
    """A non-streaming completion that may carry tool calls."""

    content: str | None
    tool_calls: list[ToolCall]
    # The assistant message exactly as the provider emitted it. Callers echo
    # it verbatim before the role:"tool" responses — providers validate the
    # tool_calls block against what they themselves produced.
    raw_message: dict


def _parse_tool_arguments(raw: Any) -> dict:
    """Coerce a provider's tool_call arguments (usually a JSON string) to a dict.

    Malformed arguments become {} rather than an exception: the agent loop
    feeds the failure back to the model as an error tool result instead of
    killing the run. Uses the same literal-newline sanitize-and-retry as the
    other JSON parsers here.
    """
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        sanitized = re.sub(r'(?<=[^\\])\n(?=[^"]*")', " ", raw)
        try:
            parsed = json.loads(sanitized)
        except json.JSONDecodeError:
            logger.warning("Unparseable tool_call arguments: %.80s", raw)
            return {}
    return parsed if isinstance(parsed, dict) else {}


def _parse_tool_call_response(message: Any) -> ToolCallResponse:
    """Parse choices[0].message into ToolCallResponse; never raises."""
    if not isinstance(message, dict):
        return ToolCallResponse(content=None, tool_calls=[], raw_message={})
    calls: list[ToolCall] = []
    for call in message.get("tool_calls") or []:
        if not isinstance(call, dict):
            continue
        fn = call.get("function") or {}
        calls.append(
            ToolCall(
                id=str(call.get("id") or ""),
                name=str(fn.get("name") or "") if isinstance(fn, dict) else "",
                arguments=_parse_tool_arguments(
                    fn.get("arguments") if isinstance(fn, dict) else None
                ),
            )
        )
    content = message.get("content")
    return ToolCallResponse(
        content=content if isinstance(content, str) else None,
        tool_calls=calls,
        raw_message=message,
    )


def _make_error_checker(provider: str) -> Callable[[dict], None]:
    """Build a pre-check that raises on 200-with-error-body responses."""

    def _check(data: dict) -> None:
        if "error" in data:
            err = data["error"]
            logger.error("%s error response: %s", provider, err)
            error_msg = err.get("message", str(err))
            metadata = err.get("metadata", {})
            if metadata:
                error_msg = f"{error_msg} | {metadata}"
            raise LLMProviderError(provider, 0, error_msg)

    return _check


_check_openrouter_error = _make_error_checker("openrouter")
_check_opencode_error = _make_error_checker("opencode")
_OPENCODE_ERROR_CHECKERS = {
    "opencode": _check_opencode_error,
    "opencode-go": _make_error_checker("opencode-go"),
    "opencode-zen": _make_error_checker("opencode-zen"),
}


def _opencode_error_type(body: str) -> tuple[str | None, str]:
    """(error.type, error.message) from an OpenCode error body, as far as it parses."""
    try:
        err = json.loads(body).get("error")
    except (ValueError, AttributeError):
        return None, ""
    if not isinstance(err, dict):
        return None, ""
    return err.get("type"), str(err.get("message") or "")


def _provider_error(
    provider: str, status: int, body: str, model: str | None
) -> LLMProviderError:
    """The domain error for a failed provider response.

    Two OpenCode 400s are not request bugs, and get their own types:
    ``ModelProtocolUnsupported`` (this model doesn't speak the format asked;
    the dispatcher detects the one it does and retries) and ``Model is
    unavailable`` (the model is gone). Either way another attempt could
    answer, which is what the dispatcher and the fallback ladder need to know.
    """
    if provider in _OPENCODE_BASE_URLS and status == 400 and model:
        kind, message = _opencode_error_type(body)
        if kind == "ModelProtocolUnsupported":
            return ModelUnsupportedError(provider, model, message or body[:200])
        if "Model is unavailable" in message:
            return ModelUnavailableError(provider, model, message)
    return LLMProviderError(provider, status, body[:200])


def _require_model(provider: str, model: str | None) -> str:
    """A pick on a user's own key always names its model; there's no default."""
    if not model:
        raise ValueError(f"{provider} calls name their model")
    return model


@dataclass(frozen=True)
class TokenUsage:
    """Token counts from an OpenAI-compatible usage block.

    All fields nullable: providers differ in what they report. Null means
    "not reported" — never zero.
    """

    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None


def _parse_token_usage(usage: Any) -> TokenUsage | None:
    """Parse an OpenAI-compatible usage block; missing pieces yield nulls.

    A missing/None usage block returns None (provider reported nothing);
    a present block with missing prompt_tokens_details still returns a
    TokenUsage with cached_tokens=None. Never raises.
    """
    if not isinstance(usage, dict):
        return None
    details = usage.get("prompt_tokens_details")
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    return TokenUsage(
        input_tokens=usage.get("prompt_tokens"),
        output_tokens=usage.get("completion_tokens"),
        cached_tokens=cached,
    )


def _default_reasoning_effort() -> str | None:
    """Reasoning effort for OpenRouter calls; ignored by the OpenCode path."""
    return (
        settings.OPENROUTER_REASONING_EFFORT
        if settings.OPENROUTER_REASONING_ENABLED
        else None
    )


def _should_fall_back(exc: Exception) -> bool:
    """True when an OpenCode failure is worth one retry on the fallback model.

    Rate limits (dollar-cap exhaustion), timeouts (status 0), server-side
    errors, and a model the provider can't serve qualify; other 4xx responses
    indicate a request bug and would fail on the fallback model too.
    """
    if isinstance(exc, LLMRateLimitError):
        return True
    if isinstance(exc, (ModelUnsupportedError, ModelUnavailableError, LLMRefusalError)):
        # The request was fine; this model can't (or won't) answer it here. The
        # fallback is a different model, so it can. Refusals come from Claude
        # models OpenCode serves over Messages.
        return True
    if isinstance(exc, LLMProviderError):
        return exc.status_code in (0, 429) or exc.status_code >= 500
    return False


def _parse_queries_json(
    raw_response: str | None, categories: list[str]
) -> dict[str, str]:
    """Parse LLM response into a {category: query} dict."""
    if not raw_response:
        logger.warning("Empty LLM response in query generation")
        return {}
    cleaned = strip_markdown_fences(raw_response)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        sanitized = re.sub(r'(?<=[^\\])\n(?=[^"]*")', " ", cleaned)
        try:
            data = json.loads(sanitized)
        except json.JSONDecodeError as e:
            logger.warning("Failed to parse query-generation JSON: %s", e)
            return {}

    if not isinstance(data, dict):
        logger.warning("Expected dict from query generation, got %s", type(data))
        return {}

    result: dict[str, str] = {}
    for cat in categories:
        if cat in data and isinstance(data[cat], str) and data[cat].strip():
            result[cat] = data[cat].strip()
    return result


SUMMARY_FIELDS = (
    "tldr",
    "problem",
    "method",
    "dataset",
    "result",
    "contribution",
)


def _parse_summary_json(raw_response: str | None) -> dict[str, Any]:
    """Parse the paper-summary LLM response into a validated dict."""
    if not raw_response:
        raise ValueError("Empty LLM response in summary generation")
    cleaned = strip_markdown_fences(raw_response)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        sanitized = re.sub(r'(?<=[^\\])\n(?=[^"]*")', " ", cleaned)
        try:
            data = json.loads(sanitized)
        except json.JSONDecodeError as e:
            raise ValueError(f"Failed to parse summary JSON: {e}: {cleaned[:200]}")
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object, got {type(data).__name__}")

    parsed: dict[str, Any] = {}
    for field in SUMMARY_FIELDS:
        value = data.get(field)
        parsed[field] = (
            value.strip() if isinstance(value, str) and value.strip() else None
        )
    claims = data.get("key_claims")
    if isinstance(claims, list):
        parsed["key_claims"] = [
            c.strip() for c in claims if isinstance(c, str) and c.strip()
        ][:5]
    else:
        parsed["key_claims"] = []
    if not parsed["tldr"]:
        raise ValueError("Summary response missing required 'tldr' field")
    return parsed


def _parse_paper_indexes(raw_indexes: Any, paper_count: int) -> list[int]:
    """Coerce an LLM-provided paper_indexes value into a filtered list[int].

    Accepts ints or numeric strings; drops anything out of range
    (1 <= i <= paper_count) or non-numeric. De-duplicates while preserving
    order.
    """
    if not isinstance(raw_indexes, list):
        return []
    result: list[int] = []
    seen: set[int] = set()
    for item in raw_indexes:
        try:
            idx = int(item)
        except (ValueError, TypeError):
            continue
        if idx < 1 or idx > paper_count or idx in seen:
            continue
        seen.add(idx)
        result.append(idx)
    return result


def _parse_synthesis_json(raw_response: str | None, paper_count: int) -> dict[str, Any]:
    """Parse the collection-synthesis LLM response into a validated dict."""
    if not raw_response:
        raise ValueError("Empty LLM response in synthesis generation")
    cleaned = strip_markdown_fences(raw_response)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        sanitized = re.sub(r'(?<=[^\\])\n(?=[^"]*")', " ", cleaned)
        try:
            data = json.loads(sanitized)
        except json.JSONDecodeError as e:
            raise ValueError(f"Failed to parse synthesis JSON: {e}: {cleaned[:200]}")
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object, got {type(data).__name__}")

    synthesis = data.get("synthesis")
    if not isinstance(synthesis, str) or not synthesis.strip():
        raise ValueError("Synthesis response missing required 'synthesis' field")

    themes_raw = data.get("themes", [])
    if not isinstance(themes_raw, list):
        themes_raw = []
    themes = []
    for theme in themes_raw:
        if not isinstance(theme, dict):
            continue
        name = theme.get("name", "")
        description = theme.get("description", "")
        if not isinstance(name, str) or not name.strip():
            continue
        themes.append(
            {
                "name": name.strip(),
                "description": str(description).strip() if description else "",
                "paper_indexes": _parse_paper_indexes(
                    theme.get("paper_indexes"), paper_count
                ),
            }
        )
    return {"synthesis": synthesis.strip(), "themes": themes}


def _parse_gaps_json(raw_response: str | None, paper_count: int) -> dict[str, Any]:
    """Parse the gaps/contradictions/lineages LLM response."""
    if not raw_response:
        raise ValueError("Empty LLM response in gaps generation")
    cleaned = strip_markdown_fences(raw_response)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        sanitized = re.sub(r'(?<=[^\\])\n(?=[^"]*")', " ", cleaned)
        try:
            data = json.loads(sanitized)
        except json.JSONDecodeError as e:
            raise ValueError(f"Failed to parse gaps JSON: {e}: {cleaned[:200]}")
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object, got {type(data).__name__}")

    def _parse_list(key: str) -> list[dict[str, Any]]:
        raw = data.get(key, [])
        if not isinstance(raw, list):
            return []
        items = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            title = item.get("title", "")
            description = item.get("description", "")
            if not isinstance(title, str) or not title.strip():
                continue
            items.append(
                {
                    "title": title.strip(),
                    "description": str(description).strip() if description else "",
                    "paper_indexes": _parse_paper_indexes(
                        item.get("paper_indexes"), paper_count
                    ),
                }
            )
        return items

    return {
        "contradictions": _parse_list("contradictions"),
        "gaps": _parse_list("gaps"),
        "lineages": _parse_list("lineages"),
    }


def _opencode_headers(api_key: str, session_id: str | None) -> dict[str, str]:
    """Build the headers for one OpenCode Go request.

    The provider asks for "one stable ID per conversation" so it can optimise
    routing and caching. Callers that have a real conversation — chat and the
    agent loop — pass their conversation id, so every turn and every tool round
    of that conversation shares one value. A caller with no conversation, such
    as a summary or a highlight pass, gets a fresh id, which is honest rather
    than lazy: those calls genuinely are single-turn conversations, and pinning
    them all to one shared id would describe the traffic falsely.

    The id is generated here when absent rather than being a required argument.
    That is deliberate: a missing header becomes a hard provider error, so no
    call site should be able to drop it by forgetting to thread a parameter
    through. Being wrong in the direction of "an extra session" is free; being
    wrong in the direction of "no header" is an outage.

    The conversation UUID is sent as-is. It carries no personal data, and the
    provider already receives the prompt bodies, so hashing it would buy
    nothing while making a support conversation about a specific session
    impossible to trace back.
    """
    return {
        "Authorization": f"Bearer {api_key}",
        OPENCODE_SESSION_HEADER: session_id or str(uuid.uuid4()),
    }


# Messages API version header; OpenCode's Messages endpoint takes the SDK's.
_ANTHROPIC_VERSION = "2023-06-01"


def _opencode_probe_headers(api_key: str) -> dict[str, str]:
    """Headers that authenticate every OpenCode endpoint, for format probes.

    Chat and Responses take the Bearer token; Messages wants ``x-api-key``.
    """
    return {
        **_opencode_headers(api_key, None),
        "x-api-key": api_key,
        "anthropic-version": _ANTHROPIC_VERSION,
    }


@dataclass(frozen=True)
class _MessagesTarget:
    """Where a Messages API call goes: Claude direct, or OpenCode.

    Claude direct (``provider == 'anthropic'``) sends the extras tuned for it:
    effort, the thinking-binding beta on tool rounds, the server-side refusal
    rescue, prompt caching. OpenCode requests are plain — no temperature, no
    extras — which every model it serves over Messages accepts (probed
    2026-10-12), and carry the session header OpenCode requires.
    """

    provider: str
    upstream: str
    alias_used: str | None = None
    # OpenCode only: the key in hand (ours or the user's) and the session.
    api_key: str | None = None
    session_id: str | None = None

    @property
    def claude(self) -> bool:
        return self.provider == "anthropic"


def _sdk_error_body(exc: anthropic.APIStatusError) -> str:
    body = exc.body
    if isinstance(body, (dict, list)):
        return json.dumps(body)
    return str(body or exc.message)


def _responses_failure(provider: str, data: dict) -> LLMProviderError | None:
    """The error in a Responses body or stream event, if it carries one.

    A completed response has ``"error": null``; a failed one names its error
    under ``error`` or ``response.error``.
    """
    err = data.get("error")
    if not err and isinstance(data.get("response"), dict):
        err = data["response"].get("error")
    if not err and data.get("status") != "failed":
        return None
    if isinstance(err, dict):
        detail = str(err.get("message") or err.get("code") or err)
    else:
        detail = str(err or data.get("message") or "response failed")
    return LLMProviderError(provider, 0, detail[:300])


class LLMService:
    """Service for calling LLM providers.

    Requires a shared httpx.AsyncClient for connection pooling.
    """

    def __init__(
        self,
        http_client: Optional[httpx.AsyncClient] = None,
        anthropic_client: Optional[anthropic.AsyncAnthropic] = None,
    ):
        self._client = http_client
        # Claude has its own client: the SDK runs on httpx2 and cannot share
        # the pooled httpx client above. None means the process-wide one from
        # app.core.anthropic_client; tests pass a stub.
        self._anthropic_client = anthropic_client
        self.last_reasoning_trace: str | None = None
        # Token usage from the last non-streaming / streaming call, mirroring
        # the last_reasoning_trace pattern: set on success, cleared on
        # failure, never part of any method's return type.
        self.last_usage: TokenUsage | None = None
        self.last_stream_usage: TokenUsage | None = None
        # Model id actually sent on the last call (post default-resolution,
        # post alias translation, and post fallback-retry), set where the
        # payload model is resolved. Call sites read this for usage-event
        # attribution: the model they pass in may be None (resolved to a
        # default here), a branded alias (translated here), or superseded by
        # the OpenCode fallback model on a retried call.
        self.last_model: str | None = None
        # Branded catalog id the user actually selected, when it differs from
        # what went on the wire. None for unaliased models and for the
        # fallback retry, whose target has no catalog row.
        self.last_model_alias: str | None = None
        # Provider that actually answered the last call. Call sites pass the
        # key path they resolved ('opencode' for our key), but an app-key alias
        # may be served by Claude — or by OpenCode after Claude fell back — so
        # telemetry reads this instead. See usage_service.effective_provider.
        self.last_provider: str | None = None

    def _require_client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("LLMService requires a shared HTTP client")
        return self._client

    def _require_anthropic(self) -> anthropic.AsyncAnthropic:
        client = self._anthropic_client or get_anthropic_client()
        if client is None:
            raise AnthropicUnavailableError()
        return client

    def _reset_last_call(self) -> None:
        self.last_model = None
        self.last_model_alias = None
        self.last_provider = None

    def _leave_anthropic(self, route: AppModelRoute, exc: Exception, what: str) -> str:
        """Log why Claude couldn't serve ``route`` and name the OpenCode target.

        Raises the original failure when there is nowhere to fall back to.
        """
        level, reason = _describe_anthropic_failure(exc)
        target = route.fallback or settings.OPENCODE_FALLBACK_MODEL
        logger.log(
            level,
            "Leaving Claude for %s on %s (%s): %s — %s; serving fallback %s",
            what,
            route.alias,
            route.upstream,
            reason,
            exc,
            target or "none",
        )
        if not target:
            raise exc
        return target

    def _handle_http_error(
        self, exc: httpx.HTTPStatusError, provider: str, model: str | None = None
    ) -> None:
        """Translate httpx HTTP errors into domain exceptions."""
        if exc.response.status_code == 429:
            raise LLMRateLimitError(provider) from exc
        raise _provider_error(
            provider, exc.response.status_code, exc.response.text, model
        ) from exc

    async def _call_provider(
        self,
        url: str,
        headers: dict[str, str],
        json_body: dict[str, Any],
        extract_fn: Callable[[dict], str],
        provider_name: str,
        timeout_msg: str = "Request timed out.",
        pre_check_fn: Callable[[dict], None] | None = None,
        on_response: Callable[[dict], None] | None = None,
        timeout: httpx.Timeout | None = None,
    ) -> str:
        client = self._require_client()
        # Clear up front so a stale value from a previous call can never
        # survive a failure (timeout, HTTP error, or error-body pre-check).
        self.last_usage = None
        try:
            resp = await client.post(
                url, headers=headers, json=json_body, timeout=timeout
            )
        except httpx.TimeoutException:
            raise LLMProviderError(provider_name, 0, timeout_msg)
        try:
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            self._handle_http_error(exc, provider_name, json_body.get("model"))
        data = resp.json()
        if pre_check_fn:
            pre_check_fn(data)
        self.last_usage = _parse_token_usage(data.get("usage"))
        if on_response:
            on_response(data)
        return extract_fn(data)

    async def call_openrouter(
        self,
        system_prompt: str,
        user_prompt: str,
        api_key: str,
        model: str | None = None,
        reasoning_effort: str | None = None,
    ) -> str:
        """Call OpenRouter API (OpenAI-compatible) and return text content.

        When reasoning_effort is set (e.g. "medium"), OpenRouter will enable
        extended reasoning/thinking on the model and include a reasoning trace
        in the response. The trace is stored on self.last_reasoning_trace.

        If a reasoning call times out (httpx timeout or Cloudflare 524),
        the call is automatically retried without reasoning to avoid
        blocking the pipeline on slow model responses.
        """
        model = _require_model("openrouter", model)
        self.last_model = model
        self.last_model_alias = None
        self.last_provider = "openrouter"
        logger.info(
            "Calling OpenRouter %s (prompt: %d chars, reasoning: %s)",
            model,
            len(user_prompt),
            reasoning_effort or "off",
        )

        json_body: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.2,
        }
        if reasoning_effort:
            json_body["reasoning"] = {"effort": reasoning_effort}

        def _on_response(data: dict) -> None:
            reasoning = data["choices"][0]["message"].get("reasoning")
            if reasoning:
                self.last_reasoning_trace = reasoning
                logger.debug("OpenRouter reasoning trace (%d chars)", len(reasoning))
            else:
                self.last_reasoning_trace = None

        # Use a longer read timeout for reasoning calls to avoid
        # httpx-side timeouts while the model is thinking
        call_timeout = (
            httpx.Timeout(
                connect=10.0,
                read=settings.OPENROUTER_REASONING_TIMEOUT_READ,
                write=10.0,
                pool=10.0,
            )
            if reasoning_effort
            else None
        )

        try:
            result = await self._call_provider(
                url=f"{OPENROUTER_BASE_URL}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json_body=json_body,
                extract_fn=lambda d: d["choices"][0]["message"]["content"],
                provider_name="openrouter",
                pre_check_fn=_check_openrouter_error,
                on_response=_on_response,
                timeout=call_timeout,
            )
            logger.info("OpenRouter responded successfully")
            return result
        except LLMProviderError as e:
            if not reasoning_effort:
                raise
            if e.status_code not in (0, 400, 422, 524):
                raise
            logger.warning(
                "OpenRouter reasoning call failed (status=%d), retrying without reasoning: %s",
                e.status_code,
                e,
            )
            self.last_reasoning_trace = None
            del json_body["reasoning"]
            result = await self._call_provider(
                url=f"{OPENROUTER_BASE_URL}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json_body=json_body,
                extract_fn=lambda d: d["choices"][0]["message"]["content"],
                provider_name="openrouter",
                pre_check_fn=_check_openrouter_error,
            )
            logger.info(
                "OpenRouter responded successfully (fallback without reasoning)"
            )
            return result

    async def call_opencode(
        self,
        system_prompt: str,
        user_prompt: str,
        api_key: str,
        model: str | None = None,
        session_id: str | None = None,
    ) -> str:
        """Call OpenCode on our key and return text content.

        No reasoning parameter is sent — Go's support for it is unverified.

        ``model`` is a catalog id, which may be a branded alias; the payload
        always carries the upstream id it resolves to.
        """
        alias, upstream, alias_used = resolve_opencode_model(model)
        logger.info(
            "Calling OpenCode %s (prompt: %d chars)",
            f"{alias} -> {upstream}" if alias_used else upstream,
            len(user_prompt),
        )
        return await self._call_opencode_at(
            "opencode",
            upstream,
            alias_used,
            system_prompt,
            user_prompt,
            api_key,
            session_id,
        )

    # --- OpenCode in every wire format ---
    #
    # OpenCode serves each model in one native format and translates only some
    # into the others (see model_formats). Every OpenCode attempt — our key's
    # primary and fallback, and a user's own pick — goes through the three
    # methods below, which speak the model's learned format and, when it is
    # refused, detect the right one for free and retry once. The fallback
    # ladder above them only sees a refusal when no format works.

    async def _in_wire_format(
        self,
        provider: str,
        upstream: str,
        api_key: str,
        attempt: Callable[[str], Awaitable[Any]],
    ) -> Any:
        fmt = model_formats.format_for(source_for_provider(provider), upstream)
        if fmt == NONE:
            raise ModelUnsupportedError(
                provider, upstream, "answers in no format Paperstack speaks"
            )
        try:
            return await attempt(fmt)
        except ModelUnsupportedError:
            found = await self._detect_format(provider, upstream, api_key, fmt)
            if found in (None, NONE, fmt):
                raise
            logger.info("Retrying %s on %s over %s", upstream, provider, found)
            return await attempt(found)

    async def _detect_format(
        self, provider: str, upstream: str, api_key: str, refused: str
    ) -> str | None:
        return await detect_format(
            self._require_client(),
            provider=provider,
            model=upstream,
            base_url=_OPENCODE_BASE_URLS[provider],
            headers=_opencode_probe_headers(api_key),
            ruled_out=frozenset({refused}),
        )

    async def _call_opencode_at(
        self,
        provider: str,
        upstream: str,
        alias_used: str | None,
        system_prompt: str,
        user_prompt: str,
        api_key: str,
        session_id: str | None,
    ) -> str:
        """One OpenCode call, on our key or a user's, in the model's format.

        ``provider`` picks the plan's base URL and is what telemetry records:
        'opencode' for our key, 'opencode-go' / 'opencode-zen' for a user's.
        """

        async def attempt(fmt: str) -> str:
            if fmt == MESSAGES:
                return await self._messages_call(
                    _MessagesTarget(
                        provider, upstream, alias_used, api_key, session_id
                    ),
                    system_prompt,
                    user_prompt,
                )
            if fmt == RESPONSES:
                return await self._responses_call(
                    provider,
                    upstream,
                    alias_used,
                    system_prompt,
                    user_prompt,
                    api_key,
                    session_id,
                )
            return await self._chat_call(
                provider,
                upstream,
                alias_used,
                system_prompt,
                user_prompt,
                api_key,
                session_id,
            )

        result = await self._in_wire_format(provider, upstream, api_key, attempt)
        logger.info("%s responded successfully", provider)
        return result

    async def _opencode_tool_round(
        self,
        provider: str,
        upstream: str,
        alias_used: str | None,
        *,
        system_prompt: str,
        messages: list[ChatMessageDict],
        tools: list[dict],
        api_key: str,
        session_id: str | None,
    ) -> ToolCallResponse:
        """One agent round on OpenCode, in the model's format."""

        async def attempt(fmt: str) -> ToolCallResponse:
            if fmt == MESSAGES:
                return await self._messages_tool_round(
                    _MessagesTarget(
                        provider, upstream, alias_used, api_key, session_id
                    ),
                    system_prompt=system_prompt,
                    messages=messages,
                    tools=tools,
                )
            if fmt == RESPONSES:
                return await self._responses_tool_round(
                    provider,
                    upstream,
                    alias_used,
                    system_prompt=system_prompt,
                    messages=messages,
                    tools=tools,
                    api_key=api_key,
                    session_id=session_id,
                )
            return await self._call_chat_with_tools(
                url=f"{_OPENCODE_BASE_URLS[provider]}/chat/completions",
                provider_name=provider,
                system_prompt=system_prompt,
                messages=messages,
                tools=tools,
                api_key=api_key,
                model=upstream,
                model_alias=alias_used,
                session_id=session_id,
            )

        return await self._in_wire_format(provider, upstream, api_key, attempt)

    async def _stream_opencode_at(
        self,
        provider: str,
        upstream: str,
        alias_used: str | None,
        system_prompt: str,
        messages: list[ChatMessageDict],
        api_key: str,
        session_id: str | None,
    ) -> AsyncIterator[str]:
        """Stream from OpenCode on our key or a user's, in the model's format.

        A refusal arrives before the first token, so detection and the one
        retry happen there, where the caller can still change course.
        """

        def open_stream(fmt: str) -> AsyncIterator[str]:
            if fmt == MESSAGES:
                return self._messages_stream(
                    _MessagesTarget(
                        provider, upstream, alias_used, api_key, session_id
                    ),
                    system_prompt,
                    messages,
                )
            if fmt == RESPONSES:
                return self._responses_stream(
                    provider,
                    upstream,
                    alias_used,
                    system_prompt,
                    messages,
                    api_key,
                    session_id,
                )
            return self._chat_stream(
                provider,
                upstream,
                alias_used,
                system_prompt,
                messages,
                api_key,
                session_id,
            )

        fmt = model_formats.format_for(source_for_provider(provider), upstream)
        if fmt == NONE:
            raise ModelUnsupportedError(
                provider, upstream, "answers in no format Paperstack speaks"
            )
        stream = open_stream(fmt)
        try:
            first = await anext(stream)
        except StopAsyncIteration:
            return
        except ModelUnsupportedError:
            found = await self._detect_format(provider, upstream, api_key, fmt)
            if found in (None, NONE, fmt):
                raise
            logger.info("Retrying %s stream on %s over %s", upstream, provider, found)
            stream = open_stream(found)
            try:
                first = await anext(stream)
            except StopAsyncIteration:
                return
        yield first
        async for token in stream:
            yield token

    # --- Chat Completions on OpenCode ---

    async def _chat_call(
        self,
        provider: str,
        upstream: str,
        alias_used: str | None,
        system_prompt: str,
        user_prompt: str,
        api_key: str,
        session_id: str | None,
    ) -> str:
        """One OpenCode chat completion."""
        self.last_model = upstream
        self.last_model_alias = alias_used
        self.last_provider = provider
        self.last_reasoning_trace = None
        return await self._call_provider(
            url=f"{_OPENCODE_BASE_URLS[provider]}/chat/completions",
            headers=_opencode_headers(api_key, session_id),
            json_body={
                "model": upstream,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.2,
            },
            extract_fn=lambda d: d["choices"][0]["message"]["content"],
            provider_name=provider,
            pre_check_fn=_OPENCODE_ERROR_CHECKERS[provider],
        )

    def _chat_stream(
        self,
        provider: str,
        upstream: str,
        alias_used: str | None,
        system_prompt: str,
        messages: list[ChatMessageDict],
        api_key: str,
        session_id: str | None,
    ) -> AsyncIterator[str]:
        """Stream an OpenCode chat completion (OpenAI-compatible SSE)."""
        self.last_model = upstream
        self.last_model_alias = alias_used
        self.last_provider = provider
        return self._stream_openai_compatible(
            url=f"{_OPENCODE_BASE_URLS[provider]}/chat/completions",
            headers=_opencode_headers(api_key, session_id),
            payload={
                "model": upstream,
                "messages": [{"role": "system", "content": system_prompt}]
                + anthropic_adapter.strip_private_keys(messages),
                "temperature": 0.3,
                "stream": True,
                "stream_options": {"include_usage": True},
            },
            provider_name=provider,
        )

    # --- Messages API: Claude direct, and OpenCode models served over it ---

    def _messages_client(self, target: _MessagesTarget) -> anthropic.AsyncAnthropic:
        """Attribute the call to ``target`` up front, then hand back its client.

        Attribution comes first so a failure is still recorded against the
        model that failed; a successful call overwrites ``last_model`` with
        the id the response names (a server-side rescue answers as another
        Claude model).
        """
        self.last_model = target.upstream
        self.last_model_alias = target.alias_used
        self.last_provider = target.provider
        self.last_reasoning_trace = None
        if target.claude:
            return self._require_anthropic()
        return get_opencode_messages_client(
            _OPENCODE_BASE_URLS[target.provider].removesuffix("/v1"),
            target.api_key or "",
        )

    def _messages_params(
        self, target: _MessagesTarget, *, effort: str, tool_round: bool, **fields: Any
    ) -> tuple[list[str], dict[str, Any]]:
        """(betas, create() kwargs) for one Messages request to ``target``."""
        params: dict[str, Any] = {
            "model": target.upstream,
            "max_tokens": _ANTHROPIC_MAX_TOKENS,
            **fields,
        }
        if not target.claude:
            params["extra_headers"] = {
                OPENCODE_SESSION_HEADER: target.session_id or str(uuid.uuid4())
            }
            return [], params
        betas, extras = _anthropic_options(target.upstream, tool_round=tool_round)
        params["output_config"] = {"effort": effort}
        if tool_round:
            params["cache_control"] = {"type": "ephemeral"}
        params.update(extras)
        return betas, params

    def _messages_error(
        self, target: _MessagesTarget, exc: anthropic.APIError
    ) -> LLMProviderError | LLMRateLimitError:
        """An SDK error as the domain error every caller handles.

        OpenCode's own 400s (a refused format, a retired model) keep their
        types, so the dispatcher can detect and the ladder can fall back.
        """
        if target.claude:
            return _anthropic_error(exc)
        if isinstance(exc, anthropic.APIStatusError):
            if exc.status_code == 429:
                return LLMRateLimitError(target.provider)
            return _provider_error(
                target.provider, exc.status_code, _sdk_error_body(exc), target.upstream
            )
        return LLMProviderError(target.provider, 0, str(exc)[:300])

    async def _messages_call(
        self, target: _MessagesTarget, system_prompt: str, user_prompt: str
    ) -> str:
        """One-shot Messages call; returns the reply text."""
        self.last_usage = None
        client = self._messages_client(target)
        betas, params = self._messages_params(
            target,
            effort=settings.ANTHROPIC_EFFORT,
            tool_round=False,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        )
        try:
            if betas:
                response = await client.beta.messages.create(betas=betas, **params)
            else:
                response = await client.messages.create(**params)
        except anthropic.APIError as exc:
            raise self._messages_error(target, exc) from exc
        _raise_on_refusal(response, target.provider)
        self.last_model = response.model or target.upstream
        self.last_usage = _anthropic_usage(response.usage)
        return anthropic_adapter.response_text(response.content)

    async def _messages_tool_round(
        self,
        target: _MessagesTarget,
        *,
        system_prompt: str,
        messages: list[ChatMessageDict],
        tools: list[dict],
    ) -> ToolCallResponse:
        """One agent round over Messages, translated to the shared response shape.

        The returned ``raw_message`` carries the model's native blocks,
        thinking included, tagged with ``target``, so the loop's verbatim echo
        replays them on the next round to that same model. On Claude direct
        prompt caching is on: system and tools are identical every round, so
        from round two the prefix is read from cache at a tenth of the price.
        """
        self.last_usage = None
        client = self._messages_client(target)
        betas, params = self._messages_params(
            target,
            effort=settings.ANTHROPIC_AGENT_EFFORT,
            tool_round=True,
            system=system_prompt,
            messages=anthropic_adapter.to_anthropic_messages(
                messages, provider=target.provider, model=target.upstream
            ),
            tools=anthropic_adapter.to_anthropic_tools(tools),
            tool_choice={"type": "auto"},
        )
        try:
            if betas:
                response = await client.beta.messages.create(betas=betas, **params)
            else:
                response = await client.messages.create(**params)
        except anthropic.APIError as exc:
            raise self._messages_error(target, exc) from exc
        _raise_on_refusal(response, target.provider)
        self.last_model = response.model or target.upstream
        self.last_usage = _anthropic_usage(response.usage)
        parsed = anthropic_adapter.parse_tool_round(
            response.content, provider=target.provider, model=target.upstream
        )
        return ToolCallResponse(
            content=parsed.text,
            tool_calls=[
                ToolCall(id=call_id, name=name, arguments=arguments)
                for call_id, name, arguments in parsed.tool_calls
            ],
            raw_message=parsed.raw_message,
        )

    async def _messages_stream(
        self,
        target: _MessagesTarget,
        system_prompt: str,
        messages: list[ChatMessageDict],
    ) -> AsyncIterator[str]:
        """Stream a Messages reply as text deltas.

        A refusal that arrives before any text raises LLMRefusalError at the
        first ``anext`` — the point where the dispatcher can still fall back.
        After text has been sent, a refusal just ends the stream.
        """
        self.last_stream_usage = None
        client = self._messages_client(target)
        betas, params = self._messages_params(
            target,
            effort=settings.ANTHROPIC_EFFORT,
            tool_round=False,
            system=system_prompt,
            messages=anthropic_adapter.to_anthropic_messages(
                messages, provider=target.provider, model=target.upstream
            ),
        )
        manager = (
            client.beta.messages.stream(betas=betas, **params)
            if betas
            else client.messages.stream(**params)
        )
        sent_text = False
        try:
            async with manager as stream:
                async for text in stream.text_stream:
                    if text:
                        sent_text = True
                        yield text
                final = await stream.get_final_message()
        except anthropic.APIError as exc:
            raise self._messages_error(target, exc) from exc
        self.last_model = final.model or target.upstream
        self.last_stream_usage = _anthropic_usage(final.usage)
        if not sent_text:
            _raise_on_refusal(final, target.provider)

    # Claude direct (app-key aliases whose catalog row says 'anthropic'). Thin
    # names over the Messages methods, which the smoke probe drives directly.

    async def call_anthropic(
        self, system_prompt: str, user_prompt: str, route: AppModelRoute
    ) -> str:
        """One-shot Claude call; returns the reply text."""
        logger.info(
            "Calling Claude %s -> %s (prompt: %d chars)",
            route.alias,
            route.upstream,
            len(user_prompt),
        )
        return await self._messages_call(
            _MessagesTarget("anthropic", route.upstream, route.alias_used),
            system_prompt,
            user_prompt,
        )

    async def _call_anthropic_with_tools(
        self,
        *,
        system_prompt: str,
        messages: list[ChatMessageDict],
        tools: list[dict],
        route: AppModelRoute,
    ) -> ToolCallResponse:
        """One agent round on Claude."""
        return await self._messages_tool_round(
            _MessagesTarget("anthropic", route.upstream, route.alias_used),
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
        )

    def stream_anthropic(
        self,
        system_prompt: str,
        messages: list[ChatMessageDict],
        route: AppModelRoute,
    ) -> AsyncIterator[str]:
        """Stream a Claude reply as text deltas."""
        return self._messages_stream(
            _MessagesTarget("anthropic", route.upstream, route.alias_used),
            system_prompt,
            messages,
        )

    # --- Responses API: OpenCode models served over OpenAI Responses ---

    def _responses_request(
        self,
        provider: str,
        upstream: str,
        alias_used: str | None,
        api_key: str,
        session_id: str | None,
        **fields: Any,
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        """Attribute the call, then (url, headers, body) for one request.

        ``store: false`` keeps nothing at the provider: every round sends its
        whole history, with reasoning carried encrypted where it is replayed.
        No temperature: GPT models on Responses reject it.
        """
        self.last_model = upstream
        self.last_model_alias = alias_used
        self.last_provider = provider
        self.last_reasoning_trace = None
        return (
            f"{_OPENCODE_BASE_URLS[provider]}/responses",
            _opencode_headers(api_key, session_id),
            {"model": upstream, **fields, "store": False},
        )

    def _record_responses_usage(self, data: dict) -> None:
        usage = data.get("usage")
        self.last_usage = (
            TokenUsage(*responses_adapter.usage_counts(usage))
            if isinstance(usage, dict)
            else None
        )

    def _responses_check(self, provider: str) -> Callable[[dict], None]:
        def check(data: dict) -> None:
            failure = _responses_failure(provider, data)
            if failure is not None:
                logger.error("%s Responses failure: %s", provider, failure)
                raise failure

        return check

    async def _responses_call(
        self,
        provider: str,
        upstream: str,
        alias_used: str | None,
        system_prompt: str,
        user_prompt: str,
        api_key: str,
        session_id: str | None,
    ) -> str:
        """One-shot Responses call; returns the reply text."""
        url, headers, body = self._responses_request(
            provider,
            upstream,
            alias_used,
            api_key,
            session_id,
            instructions=system_prompt,
            input=[{"role": "user", "content": user_prompt}],
        )
        return await self._call_provider(
            url=url,
            headers=headers,
            json_body=body,
            extract_fn=lambda d: responses_adapter.output_text(d.get("output") or []),
            provider_name=provider,
            pre_check_fn=self._responses_check(provider),
            on_response=self._record_responses_usage,
        )

    async def _responses_tool_round(
        self,
        provider: str,
        upstream: str,
        alias_used: str | None,
        *,
        system_prompt: str,
        messages: list[ChatMessageDict],
        tools: list[dict],
        api_key: str,
        session_id: str | None,
    ) -> ToolCallResponse:
        """One agent round over Responses, in the shared response shape.

        The round's output items, encrypted reasoning included, ride on the
        ``raw_message`` tagged with this model, and go back verbatim on the
        next round to it (``responses_adapter``).
        """
        url, headers, body = self._responses_request(
            provider,
            upstream,
            alias_used,
            api_key,
            session_id,
            instructions=system_prompt,
            input=responses_adapter.to_responses_input(
                messages, provider=provider, model=upstream
            ),
            tools=responses_adapter.to_responses_tools(tools),
            tool_choice="auto",
            include=["reasoning.encrypted_content"],
        )
        output = await self._call_provider(
            url=url,
            headers=headers,
            json_body=body,
            extract_fn=lambda d: d.get("output") or [],
            provider_name=provider,
            pre_check_fn=self._responses_check(provider),
            on_response=self._record_responses_usage,
        )
        parsed = responses_adapter.parse_tool_round(
            output, provider=provider, model=upstream
        )
        return ToolCallResponse(
            content=parsed.text,
            tool_calls=[
                ToolCall(id=call_id, name=name, arguments=arguments)
                for call_id, name, arguments in parsed.tool_calls
            ],
            raw_message=parsed.raw_message,
        )

    async def _responses_stream(
        self,
        provider: str,
        upstream: str,
        alias_used: str | None,
        system_prompt: str,
        messages: list[ChatMessageDict],
        api_key: str,
        session_id: str | None,
    ) -> AsyncIterator[str]:
        """Stream a Responses reply as text deltas.

        Text arrives as ``response.output_text.delta`` events and usage on
        ``response.completed``; everything else (reasoning summaries, item
        bookkeeping) is ignored. A failure event raises, which before the first
        token is where the dispatcher can still fall back.
        """
        url, headers, body = self._responses_request(
            provider,
            upstream,
            alias_used,
            api_key,
            session_id,
            instructions=system_prompt,
            input=responses_adapter.to_responses_input(
                messages, provider=provider, model=upstream
            ),
            stream=True,
        )
        client = self._require_client()
        self.last_stream_usage = None
        async with client.stream("POST", url, headers=headers, json=body) as resp:
            try:
                resp.raise_for_status()
            except httpx.HTTPStatusError as exc:
                # A streamed response has no body until it is read, and the
                # body is what says why (a refused format, a 5xx).
                await resp.aread()
                self._handle_http_error(exc, provider, upstream)
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                try:
                    event = json.loads(line[6:])
                except json.JSONDecodeError:
                    continue
                if not isinstance(event, dict):
                    continue
                kind = event.get("type")
                if kind == "response.output_text.delta":
                    if event.get("delta"):
                        yield event["delta"]
                elif kind == "response.completed":
                    usage = (event.get("response") or {}).get("usage")
                    if isinstance(usage, dict):
                        self.last_stream_usage = TokenUsage(
                            *responses_adapter.usage_counts(usage)
                        )
                elif kind in ("response.failed", "error"):
                    raise _responses_failure(provider, event) or LLMProviderError(
                        provider, 0, "response failed"
                    )

    async def call_llm(
        self,
        provider: str,
        system_prompt: str,
        user_prompt: str,
        api_key: str,
        model: str | None = None,
        reasoning_effort: str | None = None,
        session_id: str | None = None,
    ) -> str:
        """Provider dispatch for non-streaming calls.

        reasoning_effort only applies on the OpenRouter path. OpenCode calls
        retry once on settings.OPENCODE_FALLBACK_MODEL when rate-limited,
        timed out, or 5xxed.

        ``provider == "opencode"`` is the in-house key path, not the wire: an
        alias whose catalog row says 'anthropic' is served by Claude, and any
        Claude failure — an outage, a refusal, the monthly pool running dry —
        moves the call to the alias's OpenCode fallback and on into the usual
        OpenCode ladder. Users always get an answer; the log says why.
        """
        self._reset_last_call()
        if provider == "openrouter":
            return await self.call_openrouter(
                system_prompt,
                user_prompt,
                api_key,
                model=_require_model(provider, model),
                reasoning_effort=reasoning_effort,
            )
        if provider in BYOK_OPENCODE_PROVIDERS:
            # A user's own key, with the model they picked: no alias, no Claude
            # hop, no fallback. Failures are theirs to see.
            return await self._call_opencode_at(
                provider,
                _require_model(provider, model),
                None,
                system_prompt,
                user_prompt,
                api_key,
                session_id,
            )
        if provider == "opencode":
            route = resolve_app_model(model)
            if route.provider == "anthropic":
                try:
                    return await self.call_anthropic(system_prompt, user_prompt, route)
                except (LLMRateLimitError, LLMProviderError) as exc:
                    model = self._leave_anthropic(route, exc, "call")
            primary, primary_upstream, _ = resolve_opencode_model(model)
            try:
                return await self.call_opencode(
                    system_prompt,
                    user_prompt,
                    api_key,
                    model=primary,
                    session_id=session_id,
                )
            except (LLMRateLimitError, LLMProviderError) as exc:
                fallback = _ladder_fallback(route)
                # Compared against the *upstream* id: an alias that already
                # resolves to the fallback target would otherwise retry the
                # identical request.
                if not (
                    fallback and fallback != primary_upstream and _should_fall_back(exc)
                ):
                    raise
                logger.warning(
                    "OpenCode %s failed (%s); retrying on fallback %s",
                    primary,
                    exc,
                    fallback,
                )
                # Same session id as the primary attempt: the fallback is a
                # retry of one conversation turn, not a new conversation.
                return await self.call_opencode(
                    system_prompt,
                    user_prompt,
                    api_key,
                    model=fallback,
                    session_id=session_id,
                )
        raise ValueError(f"Unknown provider: {provider}")

    # --- Native tool calling (agent loop rounds) ---

    async def _call_chat_with_tools(
        self,
        *,
        url: str,
        provider_name: str,
        system_prompt: str,
        messages: list[ChatMessageDict],
        tools: list[dict],
        api_key: str,
        model: str,
        model_alias: str | None = None,
        session_id: str | None = None,
    ) -> ToolCallResponse:
        """One non-streaming OpenAI-compatible chat/completions call with tools.

        Both providers speak the same protocol, so one request builder covers
        them; only the endpoint and the error pre-check differ. Usage lands in
        ``self.last_usage`` via ``_call_provider`` as usual.

        ``model`` is the upstream id to send; ``model_alias`` is the branded
        catalog id it came from, when there was one. Callers resolve the pair
        because only they know which provider's naming applies.
        """
        self.last_model = model
        self.last_model_alias = model_alias
        self.last_provider = provider_name
        message = await self._call_provider(
            url=url,
            headers=(
                _opencode_headers(api_key, session_id)
                if provider_name in _OPENCODE_BASE_URLS
                else {"Authorization": f"Bearer {api_key}"}
            ),
            json_body={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    # A round that fell back from Claude mid-loop still carries
                    # Claude's native blocks on earlier assistant turns.
                    *anthropic_adapter.strip_private_keys(messages),
                ],
                "temperature": 0.2,
                "tools": tools,
                "tool_choice": "auto",
            },
            extract_fn=lambda d: d["choices"][0]["message"],
            provider_name=provider_name,
            pre_check_fn=(
                _check_openrouter_error
                if provider_name == "openrouter"
                else _OPENCODE_ERROR_CHECKERS[provider_name]
            ),
        )
        return _parse_tool_call_response(message)

    async def call_llm_with_tools(
        self,
        provider: str,
        *,
        system_prompt: str,
        messages: list[ChatMessageDict],
        tools: list[dict],
        api_key: str,
        model: str | None = None,
        session_id: str | None = None,
    ) -> ToolCallResponse:
        """Provider dispatch for non-streaming tool-calling rounds.

        OpenCode rounds retry once on settings.OPENCODE_FALLBACK_MODEL when
        rate-limited, timed out, or 5xxed — same ladder as call_llm, including
        the Claude hop in front of it for Claude-served aliases. A round that
        falls back mid-loop leaves Claude's earlier turns in the history; the
        OpenCode request strips their native blocks, and the next round tries
        Claude again with them intact.
        """
        self._reset_last_call()
        if provider == "openrouter":
            return await self._call_chat_with_tools(
                url=f"{OPENROUTER_BASE_URL}/chat/completions",
                provider_name="openrouter",
                system_prompt=system_prompt,
                messages=messages,
                tools=tools,
                api_key=api_key,
                model=_require_model(provider, model),
            )
        if provider in BYOK_OPENCODE_PROVIDERS:
            return await self._opencode_tool_round(
                provider,
                _require_model(provider, model),
                None,
                system_prompt=system_prompt,
                messages=messages,
                tools=tools,
                api_key=api_key,
                session_id=session_id,
            )
        if provider == "opencode":
            route = resolve_app_model(model)
            if route.provider == "anthropic":
                try:
                    return await self._call_anthropic_with_tools(
                        system_prompt=system_prompt,
                        messages=messages,
                        tools=tools,
                        route=route,
                    )
                except (LLMRateLimitError, LLMProviderError) as exc:
                    model = self._leave_anthropic(route, exc, "tool round")
            primary, primary_upstream, alias_used = resolve_opencode_model(model)
            try:
                return await self._opencode_tool_round(
                    "opencode",
                    primary_upstream,
                    alias_used,
                    system_prompt=system_prompt,
                    messages=messages,
                    tools=tools,
                    api_key=api_key,
                    session_id=session_id,
                )
            except (LLMRateLimitError, LLMProviderError) as exc:
                fallback = _ladder_fallback(route)
                if not (
                    fallback and fallback != primary_upstream and _should_fall_back(exc)
                ):
                    raise
                logger.warning(
                    "OpenCode %s tool round failed (%s); retrying on fallback %s",
                    primary,
                    exc,
                    fallback,
                )
                _, fallback_upstream, fallback_alias = resolve_opencode_model(fallback)
                return await self._opencode_tool_round(
                    "opencode",
                    fallback_upstream,
                    fallback_alias,
                    system_prompt=system_prompt,
                    messages=messages,
                    tools=tools,
                    api_key=api_key,
                    # Same session id: a fallback round belongs to the same
                    # agent conversation as the round it replaces.
                    session_id=session_id,
                )
        raise ValueError(f"Unknown provider: {provider}")

    # --- Streaming methods for chat ---

    async def _stream_openai_compatible(
        self,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        provider_name: str = "openai",
    ) -> AsyncIterator[str]:
        """Stream tokens from an OpenAI-compatible SSE endpoint."""
        client = self._require_client()
        self.last_stream_usage = None
        async with client.stream("POST", url, headers=headers, json=payload) as resp:
            try:
                resp.raise_for_status()
            except httpx.HTTPStatusError as exc:
                # A streamed response has no body until it is read, and the
                # body is what says *why* (a 5xx to fall back from, a model
                # OpenCode can't serve here).
                await resp.aread()
                self._handle_http_error(exc, provider_name, payload.get("model"))
            async for line in resp.aiter_lines():
                if line.startswith("data: ") and line != "data: [DONE]":
                    try:
                        chunk = json.loads(line[6:])
                    except json.JSONDecodeError:
                        continue
                    # Terminal usage chunk (empty choices + usage) only
                    # arrives when the payload asked for include_usage; it
                    # carries no content delta, so the token stream is
                    # unchanged. Providers that omit usage leave it null.
                    usage = chunk.get("usage")
                    if isinstance(usage, dict):
                        self.last_stream_usage = _parse_token_usage(usage)
                    try:
                        delta = chunk["choices"][0].get("delta", {})
                        if "content" in delta and delta["content"]:
                            yield delta["content"]
                    except (KeyError, IndexError):
                        continue

    async def stream_openrouter(
        self,
        system_prompt: str,
        messages: list[ChatMessageDict],
        api_key: str,
        model: str | None = None,
    ) -> AsyncIterator[str]:
        """Stream tokens from OpenRouter (OpenAI-compatible SSE)."""
        model = _require_model("openrouter", model)
        self.last_model = model
        self.last_model_alias = None
        self.last_provider = "openrouter"
        async for token in self._stream_openai_compatible(
            url=f"{OPENROUTER_BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            payload={
                "model": model,
                "messages": [{"role": "system", "content": system_prompt}]
                + anthropic_adapter.strip_private_keys(messages),
                "temperature": 0.3,
                "stream": True,
                "stream_options": {"include_usage": True},
            },
            provider_name="openrouter",
        ):
            yield token

    def stream_opencode(
        self,
        system_prompt: str,
        messages: list[ChatMessageDict],
        api_key: str,
        model: str | None = None,
        session_id: str | None = None,
    ) -> AsyncIterator[str]:
        """Stream tokens from OpenCode on our key, in the model's wire format.

        ``model`` is a catalog id, possibly a branded alias; the payload
        carries the upstream id it resolves to.
        """
        _, upstream, alias_used = resolve_opencode_model(model)
        return self._stream_opencode_at(
            "opencode",
            upstream,
            alias_used,
            system_prompt,
            messages,
            api_key,
            session_id,
        )

    async def stream_llm(
        self,
        provider: str,
        system_prompt: str,
        messages: list[ChatMessageDict],
        api_key: str,
        model: str | None = None,
        session_id: str | None = None,
    ) -> AsyncIterator[str]:
        """Provider dispatch for streaming calls.

        OpenCode streams that fail before the first token (rate limit,
        timeout, 5xx) are retried once on settings.OPENCODE_FALLBACK_MODEL.
        Mid-stream failures are not retried — tokens already reached the
        client. Claude-served aliases get the same rule one step earlier: a
        failure before Claude's first token moves to the alias's OpenCode
        fallback, and from there into the OpenCode ladder.
        """
        self._reset_last_call()
        if provider == "openrouter":
            async for token in self.stream_openrouter(
                system_prompt,
                messages,
                api_key,
                model=_require_model(provider, model),
            ):
                yield token
            return
        if provider in BYOK_OPENCODE_PROVIDERS:
            async for token in self._stream_opencode_at(
                provider,
                _require_model(provider, model),
                None,
                system_prompt,
                messages,
                api_key,
                session_id,
            ):
                yield token
            return
        if provider != "opencode":
            raise ValueError(f"Unknown provider: {provider}")

        route = resolve_app_model(model)
        if route.provider == "anthropic":
            claude = self.stream_anthropic(system_prompt, messages, route)
            try:
                first = await anext(claude)
            except StopAsyncIteration:
                return
            except (LLMRateLimitError, LLMProviderError) as exc:
                model = self._leave_anthropic(route, exc, "stream")
            else:
                yield first
                async for token in claude:
                    yield token
                return

        primary, primary_upstream, _ = resolve_opencode_model(model)
        stream = self.stream_opencode(
            system_prompt, messages, api_key, model=primary, session_id=session_id
        )
        try:
            first = await anext(stream)
        except StopAsyncIteration:
            return
        except (LLMRateLimitError, LLMProviderError) as exc:
            fallback = _ladder_fallback(route)
            if not (
                fallback and fallback != primary_upstream and _should_fall_back(exc)
            ):
                raise
            logger.warning(
                "OpenCode %s stream failed before first token (%s); "
                "retrying on fallback %s",
                primary,
                exc,
                fallback,
            )
            # Same session id — the fallback continues the same conversation.
            stream = self.stream_opencode(
                system_prompt, messages, api_key, model=fallback, session_id=session_id
            )
        else:
            yield first
        async for token in stream:
            yield token

    async def extract_highlights_from_passages(
        self,
        passages: list,
        categories: list[str],
        provider: str,
        api_key: str,
        model: Optional[str] = None,
    ) -> list[HighlightDict]:
        """Given pre-filtered passages, pick verbatim highlight-worthy quotes.

        Each passage must have: content, page_number, categories (list[str]).
        Always a single non-streaming call.
        """
        if not passages:
            return []

        cat_defs = "\n".join(
            f"- {k}: {CATEGORY_DEFINITIONS[k]}"
            for k in categories
            if k in CATEGORY_DEFINITIONS
        )

        numbered = []
        for i, p in enumerate(passages, 1):
            cats = ",".join(p.categories)
            numbered.append(
                f"[Passage {i}] (page {p.page_number}; candidate categories: {cats})\n"
                f"{p.content}"
            )
        passages_block = "\n\n".join(numbered)

        system_prompt = (
            "You are an academic paper analysis assistant. You will be given a set of "
            "pre-filtered passages from a research paper. Your job is to select the most "
            "highlight-worthy VERBATIM sentences and classify them. You must copy text "
            "character-for-character from the provided passages — never paraphrase."
        )

        user_prompt = f"""Below are passages from an academic paper, each pre-tagged with candidate categories.

Categories to surface: {", ".join(categories)}

Category definitions:
{cat_defs}

Instructions:
1. From each passage, select 0-3 verbatim sentences that are highlight-worthy.
2. Aim for 2-4 quotes per requested category across the whole set.
3. Copy each quote EXACTLY as written. Preserve punctuation, spacing, casing.
4. Use the page number from the passage header.
5. Classify each quote into exactly one of the requested categories.
6. Write a short reason (under 20 words).

Return JSON (no markdown fencing):
[
  {{"text": "exact verbatim quote", "page": 3, "category": "findings", "reason": "..."}}
]

CRITICAL:
- text must be a substring of a passage above. Do NOT invent or rephrase.
- Skip any quote you cannot copy exactly.
- Prefer complete single sentences (1-3 sentences max).

--- PASSAGES ---
{passages_block}"""

        raw = await self.call_llm(
            provider,
            system_prompt,
            user_prompt,
            api_key,
            model=model,
            reasoning_effort=_default_reasoning_effort(),
        )

        return _parse_highlights_json(raw)

    async def generate_paper_queries(
        self,
        title: str,
        abstract: str,
        categories: list[str],
        provider: str,
        api_key: str,
        model: str | None = None,
    ) -> dict[str, str]:
        """Generate paper-specific search queries for highlight category retrieval.

        Uses the paper's title and abstract to produce category-specific search
        queries that match the paper's actual vocabulary, named entities, and
        key phrases.

        Provider failures propagate. The one caller already falls back to the
        canned queries on any exception, and swallowing them here left it
        unable to tell a 429 from a call that answered with nothing usable —
        so an outage was recorded as a successful call and charged for.
        An empty dict still means "the call worked, its answer was unusable",
        which is chargeable and must stay distinguishable.
        """
        cat_defs = "\n".join(
            f"- {k}: {CATEGORY_DEFINITIONS[k]}"
            for k in categories
            if k in CATEGORY_DEFINITIONS
        )

        system_prompt = (
            "You are an academic research assistant. Generate expanded search queries "
            "for vector similarity search to find relevant passages within a specific paper. "
            "Incorporate the paper's own terminology, named entities, and key phrases."
        )

        user_prompt = (
            f"Paper Title: {title}\n\n"
            f"Abstract:\n{abstract[:3000]}\n\n"
            f"For each category below, generate a search query (10-30 words) that "
            f"includes key terms, proper nouns, and technical vocabulary from THIS paper:\n\n"
            f"{cat_defs}\n\n"
            f"Return JSON (no markdown fences):\n"
            f'{{"findings": "query...", "methods": "query...", ...}}\n\n'
            f"CRITICAL: Use the paper's actual model names, datasets, metrics, "
            f"and domain terms. Do not use generic placeholder terms."
        )

        raw = await self.call_llm(
            provider,
            system_prompt,
            user_prompt,
            api_key,
            model=model,
            reasoning_effort=_default_reasoning_effort(),
        )
        return _parse_queries_json(raw, categories)

    async def generate_paper_summary(
        self,
        title: str,
        source_text: str,
        provider: str,
        api_key: str,
        model: str | None = None,
    ) -> dict[str, Any]:
        """Generate a structured summary of a paper from its abstract/conclusion.

        Returns {tldr, problem, method, dataset, result, contribution,
        key_claims}. Raises ValueError on unparseable responses and
        LLMProviderError/LLMRateLimitError on provider failures.
        """
        system_prompt = (
            "You are an academic paper analysis assistant. You produce faithful, "
            "compact structured summaries of research papers. Only state facts "
            "supported by the provided text; use null when a field cannot be "
            "determined."
        )
        user_prompt = (
            f"Paper Title: {title}\n\n"
            f"Text (abstract, and conclusion when available):\n{source_text[:6000]}\n\n"
            "Summarize into JSON (no markdown fences) with EXACTLY these keys:\n"
            "{\n"
            '  "tldr": "2-3 sentence plain-language summary",\n'
            '  "problem": "the problem addressed, 1-2 sentences or null",\n'
            '  "method": "the approach/technique, 1-2 sentences or null",\n'
            '  "dataset": "datasets/corpora/benchmarks used, or null",\n'
            '  "result": "headline quantitative/qualitative results, or null",\n'
            '  "contribution": "the main novel contribution, or null",\n'
            '  "key_claims": ["3-5 short verbatim-or-near-verbatim claims"]\n'
            "}\n\n"
            "CRITICAL: use the paper's actual terminology; do not invent "
            "numbers or datasets not present in the text."
        )
        raw = await self.call_llm(
            provider,
            system_prompt,
            user_prompt,
            api_key,
            model=model,
            reasoning_effort=_default_reasoning_effort(),
        )
        return _parse_summary_json(raw)

    # --- Collection-level analysis (Phase 3: synthesis + gaps) ---

    _COLLECTION_SYSTEM_PROMPT = (
        "You are an academic literature-review assistant. You synthesize "
        "cross-paper insights and identify gaps, contradictions, and lineages "
        "strictly from the provided paper summaries. Only reference papers by "
        "their bracketed index. Do not invent findings not present in the "
        "summaries."
    )

    def _build_collection_user_prompt(
        self, collection_name: str, papers_bundle: str, output_contract: str
    ) -> str:
        return (
            f"Collection: {collection_name}\n\n"
            f"Below are numbered summaries of the member papers:\n\n"
            f"{papers_bundle}\n\n"
            f"{output_contract}\n\n"
            "Prompt rules:\n"
            "- Only reference papers by their bracketed index (e.g. [1], [3]).\n"
            "- Do not invent findings not present in the summaries.\n"
            "- Return 2-5 items per list; return an empty list when nothing "
            "qualifies.\n"
            "CRITICAL: respond with JSON only, no markdown fences."
        )

    async def _call_collection_analysis(
        self,
        collection_name: str,
        papers_bundle: str,
        output_contract: str,
        provider: str,
        api_key: str,
        model: str | None,
    ) -> str:
        """Shared LLM call for collection-level analysis.

        Both synthesis and gaps build their output contract, then delegate
        here for the provider dispatch + reasoning pattern.
        """
        user_prompt = self._build_collection_user_prompt(
            collection_name, papers_bundle, output_contract
        )
        return await self.call_llm(
            provider,
            self._COLLECTION_SYSTEM_PROMPT,
            user_prompt,
            api_key,
            model=model,
            reasoning_effort=_default_reasoning_effort(),
        )

    async def generate_collection_synthesis(
        self,
        collection_name: str,
        papers_bundle: str,
        paper_count: int,
        provider: str,
        api_key: str,
        model: str | None = None,
    ) -> dict[str, Any]:
        """Generate a cross-paper synthesis (narrative + themes).

        Returns {"synthesis": str, "themes": [{"name", "description",
        "paper_indexes": [int]}]}. Raises ValueError on unparseable output.
        """
        output_contract = (
            "Return JSON (no markdown fences) with EXACTLY this shape:\n"
            "{\n"
            '  "synthesis": "3-6 paragraph literature-review narrative of '
            'how these papers relate",\n'
            '  "themes": [\n'
            '    {"name": "short theme name", '
            '"description": "1-2 sentences", "paper_indexes": [1, 3]}\n'
            "  ]\n"
            "}"
        )
        raw = await self._call_collection_analysis(
            collection_name, papers_bundle, output_contract, provider, api_key, model
        )
        return _parse_synthesis_json(raw, paper_count)

    async def generate_collection_gaps(
        self,
        collection_name: str,
        papers_bundle: str,
        paper_count: int,
        provider: str,
        api_key: str,
        model: str | None = None,
    ) -> dict[str, Any]:
        """Generate gap/contradiction/lineage analysis across papers.

        Returns {"contradictions": [...], "gaps": [...], "lineages": [...]}.
        Raises ValueError on unparseable output.
        """
        output_contract = (
            "Return JSON (no markdown fences) with EXACTLY this shape:\n"
            "{\n"
            '  "contradictions": [\n'
            '    {"title": "short label", "description": "what disagrees and '
            'how", "paper_indexes": [2, 5]}\n'
            "  ],\n"
            '  "gaps": [\n'
            '    {"title": "short label", "description": "what none of these '
            'papers address", "paper_indexes": []}\n'
            "  ],\n"
            '  "lineages": [\n'
            '    {"title": "short label", "description": "how idea X evolved '
            'across papers", "paper_indexes": [1, 4, 6]}\n'
            "  ]\n"
            "}"
        )
        raw = await self._call_collection_analysis(
            collection_name, papers_bundle, output_contract, provider, api_key, model
        )
        return _parse_gaps_json(raw, paper_count)
