"""Translation between the app's chat history and the Claude Messages API.

Everything above ``LLMService`` speaks one dialect: OpenAI-shaped messages
(``role``/``content``, assistant ``tool_calls``, ``role: "tool"`` results) and
OpenAI-shaped tool schemas. That stays true when a Paper* alias is served by
Claude; this module is the boundary, and it is pure — no SDK client, no I/O —
so it can be tested without one.

Two properties matter more than they look:

* **A Messages model's own turns go back verbatim.** An assistant turn
  carries thinking blocks that must be replayed unchanged on the next tool
  round, and the OpenAI shape has nowhere to put them. The native blocks ride
  along on the assistant message (``native_turns``), tagged with the provider
  and model that produced them, and go back as-is to that same model only;
  the OpenAI-shaped fields beside them are what everyone else reads. Besides
  Claude itself, OpenCode serves some models over Messages
  (claude-haiku-5-5, minimax-m2.7), and those turns are tagged the same way.
* **Translation is deterministic.** The prompt cache and the API's
  history-editing check both compare the request byte for byte, so the same
  history must always translate to the same messages.

Kept free of ``llm_service`` imports so that module can import this one.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Iterable

from app.services import native_turns

MESSAGES_FORMAT = "messages"


def strip_private_keys(messages: Iterable[dict]) -> list[dict]:
    """Drop underscore-prefixed keys an OpenAI-compatible server would reject."""
    return [
        {k: v for k, v in m.items() if not str(k).startswith("_")}
        if any(str(k).startswith("_") for k in m)
        else m
        for m in messages
    ]


def _arguments_dict(raw: Any) -> dict:
    """An OpenAI tool_call's arguments (usually a JSON string) as a dict."""
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _is_tool_result_turn(message: dict) -> bool:
    content = message.get("content")
    return (
        message.get("role") == "user"
        and isinstance(content, list)
        and bool(content)
        and all(isinstance(b, dict) and b.get("type") == "tool_result" for b in content)
    )


def to_anthropic_messages(
    messages: Iterable[dict], *, provider: str, model: str
) -> list[dict]:
    """OpenAI-shaped history -> Messages API ``messages``, for one target.

    ``provider`` and ``model`` name who the request goes to: an assistant turn
    that same target produced is replayed verbatim, any other is rebuilt. The
    system prompt is not part of ``messages`` here; callers pass it as the
    top-level ``system`` field.
    """
    out: list[dict] = []
    for message in messages:
        role = message.get("role")
        content = message.get("content")

        if role == "tool":
            block: dict[str, Any] = {
                "type": "tool_result",
                "tool_use_id": str(message.get("tool_call_id") or ""),
            }
            if content:
                block["content"] = str(content)
            # Every result of one round goes in ONE user message: splitting
            # parallel results across messages teaches the model to stop
            # making parallel calls.
            if out and _is_tool_result_turn(out[-1]):
                out[-1]["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
            continue

        if role == "assistant":
            native = native_turns.native_for(
                message, fmt=MESSAGES_FORMAT, provider=provider, model=model
            )
            if native is not None:
                out.append({"role": "assistant", "content": native})
                continue
            # A turn some other model produced — the mid-loop OpenCode
            # fallback, or plain chat history. Rebuild it as blocks.
            blocks: list[dict] = []
            if content:
                blocks.append({"type": "text", "text": str(content)})
            for call in message.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                fn = call.get("function") or {}
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": str(call.get("id") or ""),
                        "name": str(fn.get("name") or ""),
                        "input": _arguments_dict(fn.get("arguments")),
                    }
                )
            if blocks:
                out.append({"role": "assistant", "content": blocks})
            continue

        # user — and, defensively, any mid-history "system" turn: the agent
        # loop deliberately injects its nudges as user turns, and a stray
        # system role would be subject to placement rules this boundary can't
        # check. An empty turn is skipped rather than sent as an empty block.
        if not content:
            continue
        if isinstance(content, list):
            out.append({"role": "user", "content": list(content)})
            continue
        text_block = {"type": "text", "text": str(content)}
        if out and _is_tool_result_turn(out[-1]):
            # Text typed after tool results belongs after the last result in
            # the same user message, not in a turn of its own.
            out[-1]["content"].append(text_block)
        else:
            out.append({"role": "user", "content": [text_block]})
    # The Messages API requires the first turn to be the user's. Chat history
    # trimmed to a token budget can start mid-exchange on a reply.
    while out and out[0]["role"] == "assistant":
        out.pop(0)
    return out


def to_anthropic_tools(tools: Iterable[dict]) -> list[dict]:
    """OpenAI ``{"type": "function", "function": {...}}`` -> Messages API tools.

    Order is preserved: the tool set is part of the cached prefix.
    """
    converted: list[dict] = []
    for tool in tools:
        fn = tool.get("function", tool)
        converted.append(
            {
                "name": fn["name"],
                "description": fn.get("description") or "",
                "input_schema": fn.get("parameters")
                or {"type": "object", "properties": {}},
            }
        )
    return converted


def _block_dicts(content: Iterable[Any]) -> list[dict]:
    return [
        block.to_dict(exclude_none=True) if hasattr(block, "to_dict") else dict(block)
        for block in content
    ]


def replayable_content(content: Iterable[Any]) -> list[dict]:
    """The blocks of a response that may be sent back on the next request.

    After a server-side refusal fallback the content carries a ``fallback``
    marker block. Before the last one, only ``text`` blocks may be echoed —
    the declined model's thinking and tool calls belong to a model that is no
    longer answering. The marker itself is an audit record and is dropped.
    Responses without a marker come back unchanged.
    """
    blocks = _block_dicts(content)
    boundary = max(
        (i for i, b in enumerate(blocks) if b.get("type") == "fallback"),
        default=None,
    )
    if boundary is None:
        return blocks
    before = [b for b in blocks[:boundary] if b.get("type") == "text"]
    return before + blocks[boundary + 1 :]


def response_text(content: Iterable[Any]) -> str:
    """Joined ``text`` blocks, read by type: a reply may open with thinking."""
    return "".join(
        b.get("text") or ""
        for b in replayable_content(content)
        if b.get("type") == "text"
    )


@dataclass(frozen=True)
class ParsedToolRound:
    """A Messages tool round, in the parts ``ToolCallResponse`` is built from."""

    text: str | None
    # (id, name, input) per tool_use block, in order.
    tool_calls: list[tuple[str, str, dict]]
    # OpenAI-shaped assistant message with the native blocks attached.
    raw_message: dict


def parse_tool_round(
    content: Iterable[Any], *, provider: str, model: str
) -> ParsedToolRound:
    """Split a Messages tool round; ``provider``/``model`` tag its native blocks."""
    native = replayable_content(content)
    text = "".join(b.get("text") or "" for b in native if b.get("type") == "text")
    calls = [
        (
            str(b.get("id") or ""),
            str(b.get("name") or ""),
            _arguments_dict(b.get("input")),
        )
        for b in native
        if b.get("type") == "tool_use"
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
        raw_message, fmt=MESSAGES_FORMAT, provider=provider, model=model, items=native
    )
    return ParsedToolRound(text=text or None, tool_calls=calls, raw_message=raw_message)


def usage_counts(usage: Any) -> tuple[int | None, int | None, int | None]:
    """Messages usage -> (input, output, cached), in OpenAI's accounting.

    Messages reports cache reads and cache writes *outside* ``input_tokens``;
    OpenAI's ``prompt_tokens`` includes cached tokens. Input is summed back up
    so a credit charge means the same thing whichever provider answered, and
    ``cached`` is the cache-read share of it. None means "not reported".
    """
    if usage is None:
        return None, None, None
    base = getattr(usage, "input_tokens", None)
    read = getattr(usage, "cache_read_input_tokens", None) or 0
    written = getattr(usage, "cache_creation_input_tokens", None) or 0
    total_input = base + read + written if isinstance(base, int) else None
    output = getattr(usage, "output_tokens", None)
    cached = getattr(usage, "cache_read_input_tokens", None)
    return total_input, output if isinstance(output, int) else None, cached
