"""LLM service for auto-highlight paper analysis and chat streaming."""

from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass
from typing import Any, AsyncIterator, Callable, Optional

import httpx

from app.schemas.types import ChatMessageDict, HighlightDict
from app.services.config_service import config_service
from app.services.exceptions import LLMRateLimitError, LLMProviderError
from app.core.config import settings

logger = logging.getLogger(__name__)

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENCODE_BASE_URL = "https://opencode.ai/zen/go/v1"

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

    Rate limits (dollar-cap exhaustion), timeouts (status 0), and server-side
    errors qualify; other 4xx responses indicate a request bug and would fail
    on the fallback model too.
    """
    if isinstance(exc, LLMRateLimitError):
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


class LLMService:
    """Service for calling LLM providers.

    Requires a shared httpx.AsyncClient for connection pooling.
    """

    def __init__(self, http_client: Optional[httpx.AsyncClient] = None):
        self._client = http_client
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

    def _require_client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("LLMService requires a shared HTTP client")
        return self._client

    def _handle_http_error(self, exc: httpx.HTTPStatusError, provider: str) -> None:
        """Translate httpx HTTP errors into domain exceptions."""
        if exc.response.status_code == 429:
            raise LLMRateLimitError(provider) from exc
        raise LLMProviderError(
            provider, exc.response.status_code, exc.response.text[:200]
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
            self._handle_http_error(exc, provider_name)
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
        # Resolved here rather than as a default argument: default args are
        # evaluated once at import, which would pin the boot-time catalog.
        model = model or default_model_for("openrouter")
        self.last_model = model
        self.last_model_alias = None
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
        """Call the OpenCode Go API (OpenAI-compatible) and return text content.

        No reasoning parameter is sent — Go's support for it is unverified.

        ``model`` is a catalog id, which may be a branded alias; the payload
        always carries the upstream id it resolves to.
        """
        alias, upstream, alias_used = resolve_opencode_model(model)
        self.last_model = upstream
        self.last_model_alias = alias_used
        logger.info(
            "Calling OpenCode %s (prompt: %d chars)",
            f"{alias} -> {upstream}" if alias_used else upstream,
            len(user_prompt),
        )
        self.last_reasoning_trace = None
        result = await self._call_provider(
            url=f"{OPENCODE_BASE_URL}/chat/completions",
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
            provider_name="opencode",
            pre_check_fn=_check_opencode_error,
        )
        logger.info("OpenCode responded successfully")
        return result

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
        """
        self.last_model = None
        self.last_model_alias = None
        if provider == "openrouter":
            return await self.call_openrouter(
                system_prompt,
                user_prompt,
                api_key,
                model=model or default_model_for("openrouter"),
                reasoning_effort=reasoning_effort,
            )
        if provider == "opencode":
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
                fallback = settings.OPENCODE_FALLBACK_MODEL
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
        message = await self._call_provider(
            url=url,
            headers=(
                _opencode_headers(api_key, session_id)
                if provider_name == "opencode"
                else {"Authorization": f"Bearer {api_key}"}
            ),
            json_body={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    *messages,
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
                else _check_opencode_error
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
        rate-limited, timed out, or 5xxed — same ladder as call_llm.
        """
        self.last_model = None
        self.last_model_alias = None
        if provider == "openrouter":
            return await self._call_chat_with_tools(
                url=f"{OPENROUTER_BASE_URL}/chat/completions",
                provider_name="openrouter",
                system_prompt=system_prompt,
                messages=messages,
                tools=tools,
                api_key=api_key,
                model=model or default_model_for("openrouter"),
            )
        if provider == "opencode":
            primary, primary_upstream, alias_used = resolve_opencode_model(model)
            try:
                return await self._call_chat_with_tools(
                    url=f"{OPENCODE_BASE_URL}/chat/completions",
                    provider_name="opencode",
                    system_prompt=system_prompt,
                    messages=messages,
                    tools=tools,
                    api_key=api_key,
                    model=primary_upstream,
                    model_alias=alias_used,
                    session_id=session_id,
                )
            except (LLMRateLimitError, LLMProviderError) as exc:
                fallback = settings.OPENCODE_FALLBACK_MODEL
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
                return await self._call_chat_with_tools(
                    url=f"{OPENCODE_BASE_URL}/chat/completions",
                    provider_name="opencode",
                    system_prompt=system_prompt,
                    messages=messages,
                    tools=tools,
                    api_key=api_key,
                    model=fallback,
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
                self._handle_http_error(exc, provider_name)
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
        self.last_model = model or default_model_for("openrouter")
        self.last_model_alias = None
        async for token in self._stream_openai_compatible(
            url=f"{OPENROUTER_BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            payload={
                "model": model or default_model_for("openrouter"),
                "messages": [{"role": "system", "content": system_prompt}] + messages,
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
        """Stream tokens from OpenCode Go (OpenAI-compatible SSE).

        ``model`` is a catalog id, possibly a branded alias; the payload
        carries the upstream id it resolves to.
        """
        _, upstream, alias_used = resolve_opencode_model(model)
        self.last_model = upstream
        self.last_model_alias = alias_used
        return self._stream_openai_compatible(
            url=f"{OPENCODE_BASE_URL}/chat/completions",
            headers=_opencode_headers(api_key, session_id),
            payload={
                "model": upstream,
                "messages": [{"role": "system", "content": system_prompt}] + messages,
                "temperature": 0.3,
                "stream": True,
                "stream_options": {"include_usage": True},
            },
            provider_name="opencode",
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
        client.
        """
        self.last_model = None
        self.last_model_alias = None
        if provider == "openrouter":
            async for token in self.stream_openrouter(
                system_prompt,
                messages,
                api_key,
                model=model or default_model_for("openrouter"),
            ):
                yield token
            return
        if provider != "opencode":
            raise ValueError(f"Unknown provider: {provider}")

        primary, primary_upstream, _ = resolve_opencode_model(model)
        stream = self.stream_opencode(
            system_prompt, messages, api_key, model=primary, session_id=session_id
        )
        try:
            first = await anext(stream)
        except StopAsyncIteration:
            return
        except (LLMRateLimitError, LLMProviderError) as exc:
            fallback = settings.OPENCODE_FALLBACK_MODEL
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
