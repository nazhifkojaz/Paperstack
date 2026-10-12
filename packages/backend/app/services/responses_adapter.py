"""Translation between the app's chat history and OpenAI's Responses API.

OpenCode serves some models only over Responses (GPT, Grok), and the app's
history is OpenAI Chat-shaped everywhere above ``LLMService``. This module is
the boundary, and like ``anthropic_adapter`` it is pure — no client, no I/O —
so it can be tested without one.

What differs from Chat Completions, as probed on OpenCode Go (2026-10-12):

* The system prompt is the top-level ``instructions``, not a message.
* History is a flat list of items: messages, ``function_call`` items and
  ``function_call_output`` items, joined by ``call_id``.
* Tools are flat: ``{"type": "function", "name", "description",
  "parameters"}``. The Chat shape, with a nested ``function``, is rejected.
* A tool round's own output items (reasoning included, encrypted when the
  request sets ``store: false``) can go back verbatim on the next round, and
  do, to the model that produced them (``native_turns``). Anyone else gets the
  turn rebuilt as a message plus ``function_call`` items without ``id``s,
  which needs no reasoning item beside it.
* Usage is already in OpenAI's accounting: ``input_tokens`` includes the
  cached share and ``output_tokens`` the reasoning.

Kept free of ``llm_service`` imports so that module can import this one.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Iterable

from app.services import native_turns

RESPONSES_FORMAT = "responses"


def _text_of(content: Any) -> str:
    """A Chat message's content as plain text (parts are joined)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(part.get("text") or "")
            for part in content
            if isinstance(part, dict) and part.get("type") in ("text", "input_text")
        )
    return "" if content is None else str(content)


def _arguments_text(raw: Any) -> str:
    """A tool call's arguments as the JSON string Responses expects."""
    if isinstance(raw, str):
        return raw
    if raw is None:
        return "{}"
    return json.dumps(raw, ensure_ascii=False)


def to_responses_input(
    messages: Iterable[dict], *, provider: str, model: str
) -> list[dict]:
    """OpenAI Chat-shaped history -> Responses ``input`` items, for one target.

    The system prompt is not part of ``messages`` here; callers pass it as
    ``instructions``. A mid-history ``system`` turn goes in as the user's, as
    on the Messages path: the agent loop injects its nudges as user turns.
    """
    items: list[dict] = []
    for message in messages:
        role = message.get("role")
        content = message.get("content")

        if role == "tool":
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": str(message.get("tool_call_id") or ""),
                    "output": _text_of(content),
                }
            )
            continue

        if role == "assistant":
            native = native_turns.native_for(
                message, fmt=RESPONSES_FORMAT, provider=provider, model=model
            )
            if native is not None:
                items.extend(native)
                continue
            text = _text_of(content)
            if text:
                items.append({"role": "assistant", "content": text})
            for call in message.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                fn = call.get("function") or {}
                items.append(
                    {
                        "type": "function_call",
                        "call_id": str(call.get("id") or ""),
                        "name": str(fn.get("name") or ""),
                        "arguments": _arguments_text(fn.get("arguments")),
                    }
                )
            continue

        text = _text_of(content)
        if text:
            items.append({"role": "user", "content": text})
    return items


def to_responses_tools(tools: Iterable[dict]) -> list[dict]:
    """OpenAI Chat ``{"type": "function", "function": {...}}`` -> flat tools."""
    converted: list[dict] = []
    for tool in tools:
        fn = tool.get("function", tool)
        converted.append(
            {
                "type": "function",
                "name": fn["name"],
                "description": fn.get("description") or "",
                "parameters": fn.get("parameters")
                or {"type": "object", "properties": {}},
            }
        )
    return converted


def _arguments_dict(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def output_text(output: Iterable[Any]) -> str:
    """Joined ``output_text`` parts of every message item, in order.

    A model that declines answers with a ``refusal`` part instead; its text is
    returned when there is nothing else, so the reply isn't silently empty.
    """
    texts: list[str] = []
    refusals: list[str] = []
    for item in output:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "output_text":
                texts.append(str(part.get("text") or ""))
            elif part.get("type") == "refusal":
                refusals.append(str(part.get("refusal") or ""))
    return "".join(texts) or "".join(refusals)


@dataclass(frozen=True)
class ParsedToolRound:
    """A Responses tool round, in the parts ``ToolCallResponse`` is built from."""

    text: str | None
    # (call_id, name, arguments) per function_call item, in order.
    tool_calls: list[tuple[str, str, dict]]
    # OpenAI Chat-shaped assistant message with the native items attached.
    raw_message: dict


def parse_tool_round(
    output: Iterable[Any], *, provider: str, model: str
) -> ParsedToolRound:
    """Split a Responses tool round; ``provider``/``model`` tag its native items."""
    native = [dict(item) for item in output if isinstance(item, dict)]
    text = output_text(native)
    calls = [
        (
            str(item.get("call_id") or ""),
            str(item.get("name") or ""),
            _arguments_dict(item.get("arguments")),
        )
        for item in native
        if item.get("type") == "function_call"
    ]
    raw_message: dict[str, Any] = {"role": "assistant", "content": text or None}
    if calls:
        raw_message["tool_calls"] = [
            {
                "id": call_id,
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": json.dumps(arguments, ensure_ascii=False),
                },
            }
            for call_id, name, arguments in calls
        ]
    native_turns.attach(
        raw_message, fmt=RESPONSES_FORMAT, provider=provider, model=model, items=native
    )
    return ParsedToolRound(text=text or None, tool_calls=calls, raw_message=raw_message)


def usage_counts(usage: Any) -> tuple[int | None, int | None, int | None]:
    """Responses usage -> (input, output, cached). None means "not reported"."""
    if not isinstance(usage, dict):
        return None, None, None
    details = usage.get("input_tokens_details")
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    tokens_in = usage.get("input_tokens")
    tokens_out = usage.get("output_tokens")
    return (
        tokens_in if isinstance(tokens_in, int) else None,
        tokens_out if isinstance(tokens_out, int) else None,
        cached if isinstance(cached, int) else None,
    )
