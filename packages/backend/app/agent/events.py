"""Typed SSE event builders for the agent chat stream.

The stream keeps the legacy ``data: {json}\\n\\n`` shape: token/done/error
events mirror their legacy keys at top level so the current frontend
(``streamChat`` reads ``data.token`` / ``data.done`` / ``data.error``)
keeps working untouched; the ``type`` field is authoritative for the new
frontend (plan Task 6). Step events carry only ``type`` + ``step`` — legacy
parsers skip unknown events.
"""

from __future__ import annotations

from typing import Optional


def step_event(step: dict) -> dict:
    """A tool_call / tool_result / loop bookkeeping record, live on the wire."""
    return {"type": "step", "step": step}


def token_event(token: str) -> dict:
    return {"type": "token", "token": token}


def done_event(
    *,
    message_id: str,
    context_chunks: list[dict],
    agent_steps: Optional[list[dict]] = None,
    mode: str = "agent",
) -> dict:
    """mode: "agent" | "agent_text" | "oneshot" — badges fallback replies."""
    return {
        "type": "done",
        "done": True,
        "message_id": message_id,
        "context_chunks": context_chunks,
        "agent_steps": agent_steps,
        "mode": mode,
    }


def error_event(error: str, code: Optional[str] = None) -> dict:
    event: dict = {"type": "error", "error": error}
    if code:
        event["code"] = code
    return event


def typed_event(event: dict) -> dict:
    """Add the ``type`` discriminator to a legacy-shaped event dict.

    Events yielded by the pre-agent ``stream_and_save`` carry only the legacy
    keys; the agent path runs them through this so one wire format serves
    both. Unknown shapes pass through untouched.
    """
    if "type" in event:
        return event
    if "token" in event:
        return {"type": "token", **event}
    if "done" in event:
        return {"type": "done", **event}
    if "error" in event:
        return {"type": "error", **event}
    return event
