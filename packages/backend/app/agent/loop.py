"""The agent step loop: plan → act → observe → repeat.

The runner drives non-streaming tool rounds and yields step events; it never
streams the final answer. Final composition happens downstream in the
orchestrator: the union of retrieved chunks becomes the RAG context for the
existing streamed reply. That streamed reply is also the budget-exhaustion
close-out — when steps run out, gathering stops and the answer streams from
whatever was collected, so the user always gets a reply without a wasted
extra planning call.

Guardrails implemented here (see plan § The loop and § Guardrails):

- **Step budget**: AGENT_MAX_STEPS LLM calls per user message.
- **Context guards**: each tool result truncated to
  AGENT_MAX_TOOL_OUTPUT_CHARS; accumulated tool context soft-capped (oldest
  tool outputs are blanked first).
- **Grounding gate**: finalizing with zero grounding calls injects one nudge
  (verify with a tool, or produce the scoped redirect). One nudge per run,
  never more — and never on the final step, where no call remains to
  answer it.
- **Duplicate-call guard**: the identical tool+args called twice in a row
  gets a "you already have this result" note instead of a re-execution.

Tool errors are returned to the model as error ToolResults — never raised.
Only infra failures escape: LLMRateLimitError propagates for the caller to
surface as the standard rate-limit event (falling back to one-shot would just
repeat the 429), and any other exception propagates to trigger the one-shot
fallback before the first streamed token.

All knobs are read from ``settings`` at ``run()`` start — sync reads that pick
up admin overrides, per the AGENTS.md runtime-config rules.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from time import perf_counter
from typing import AsyncIterator, Callable, Optional

from app.agent import events
from app.agent.prompts import build_grounding_nudge
from app.agent.tools import ToolContext, ToolRegistry, ToolResult
from app.core.config import settings
from app.services.chat_service import CONTEXT_WINDOW, _count_tokens
from app.services.exceptions import LLMRateLimitError

logger = logging.getLogger(__name__)

# Soft cap on accumulated tool-output tokens inside the loop conversation
# (plan § The loop). A structural bound, not a tuning knob: per-result size
# and step count are the admin-editable ones.
_MAX_LOOP_CONTEXT_TOKENS = 24_000

_OMITTED_TOOL_OUTPUT = "[older tool output omitted]"


@dataclass
class AgentRunResult:
    """What the orchestrator needs once the loop finishes."""

    steps: list[dict] = field(default_factory=list)
    # Union of retrieved chunks across all tool calls, deduped by chunk_id in
    # first-seen (rank) order.
    chunks: list[dict] = field(default_factory=list)
    grounding_calls: int = 0
    nudged: bool = False
    llm_calls: int = 0


def _truncate_tool_content(content: str, max_chars: int) -> str:
    if len(content) <= max_chars:
        return content
    return content[:max_chars] + "\n…[truncated]"


def _message_token_cost(message: dict) -> int:
    """Content plus any tool_call arguments — the soft cap's unit of account."""
    cost = _count_tokens(str(message.get("content") or ""))
    for call in message.get("tool_calls") or []:
        if isinstance(call, dict):
            fn = call.get("function") or {}
            cost += _count_tokens(str(fn.get("arguments") or ""))
    return cost


def _enforce_context_budget(messages: list[dict], cap_tokens: int) -> None:
    """Blank the oldest tool outputs until the conversation fits the cap.

    Soft cap: in-place, oldest-first, and it never touches anything but
    role:"tool" contents — the model's own messages and the user question
    always survive intact.
    """
    total = sum(_message_token_cost(m) for m in messages)
    if total <= cap_tokens:
        return
    omitted_cost = _count_tokens(_OMITTED_TOOL_OUTPUT)
    for message in messages:
        if total <= cap_tokens:
            return
        if (
            message.get("role") == "tool"
            and message.get("content") != _OMITTED_TOOL_OUTPUT
        ):
            content = str(message.get("content") or "")
            total -= _count_tokens(content) - omitted_cost
            message["content"] = _OMITTED_TOOL_OUTPUT


class AgentRunner:
    """Owns one agent run over a user message.

    ``run`` is an async generator of SSE event dicts (step events only) and
    fills ``self.result`` just before it returns.
    """

    def __init__(
        self,
        *,
        llm_service,
        registry: Optional[ToolRegistry] = None,
    ):
        self._llm = llm_service
        self._registry = registry or ToolRegistry()
        self.result = AgentRunResult()

    async def run(
        self,
        *,
        system_prompt: str,
        user_message: str,
        history: list[dict],
        provider: str,
        api_key: str,
        model: Optional[str] = None,
        tool_context: ToolContext,
        scope_label: str = "this chat",
        usage_callback: Optional[Callable] = None,
    ) -> AsyncIterator[dict]:
        max_steps = settings.AGENT_MAX_STEPS
        max_tool_chars = settings.AGENT_MAX_TOOL_OUTPUT_CHARS
        require_grounding = settings.AGENT_REQUIRE_GROUNDING

        messages: list[dict] = [
            {"role": h["role"], "content": h["content"]}
            for h in (history or [])[-CONTEXT_WINDOW:]
        ]
        messages.append({"role": "user", "content": user_message})

        result = AgentRunResult()
        self.result = result
        union: dict[str, dict] = {}
        nudged = False
        last_signature: Optional[tuple] = None

        async def _record_usage(status: str, latency_ms: int) -> None:
            if usage_callback is None:
                return
            try:
                await usage_callback(status=status, latency_ms=latency_ms)
            except Exception:  # telemetry is fail-open, never loop-fatal
                logger.warning("Agent step usage callback failed", exc_info=True)

        for step_n in range(1, max_steps + 1):
            _enforce_context_budget(messages, _MAX_LOOP_CONTEXT_TOKENS)
            started = perf_counter()
            try:
                response = await self._llm.call_llm_with_tools(
                    provider,
                    system_prompt=system_prompt,
                    messages=messages,
                    tools=self._registry.openai_schemas(),
                    api_key=api_key,
                    model=model,
                )
            except LLMRateLimitError:
                # The caller surfaces the standard rate-limit SSE event; the
                # one-shot fallback would only repeat the 429.
                await _record_usage("error", int((perf_counter() - started) * 1000))
                raise
            except Exception:
                # Non-rate-limit infra failure: the caller re-runs the
                # classic pipeline, but the failed call still happened —
                # record it so the dashboard doesn't undercount.
                await _record_usage("error", int((perf_counter() - started) * 1000))
                raise
            result.llm_calls += 1
            await _record_usage("ok", int((perf_counter() - started) * 1000))

            if not response.tool_calls:
                if (
                    require_grounding
                    and result.grounding_calls == 0
                    and not nudged
                    and step_n < max_steps  # a nudge needs a step left to answer it
                ):
                    nudged = True
                    result.nudged = True
                    nudge_step = {
                        "n": step_n,
                        "kind": "grounding_nudge",
                        "status": "ok",
                        "summary": "finalized with zero grounding calls; nudged",
                    }
                    result.steps.append(nudge_step)
                    yield events.step_event(nudge_step)
                    # Echo the model's message, then inject the nudge as a
                    # user-role turn: mid-conversation system messages are
                    # rejected by several OpenRouter models.
                    messages.append(response.raw_message)
                    nudge = build_grounding_nudge(scope_label)
                    messages.append({"role": "user", "content": nudge})
                    continue
                break  # grounded finalize, or the gate is off, or post-nudge

            messages.append(response.raw_message)
            for call in response.tool_calls:
                running_record = {
                    "n": step_n,
                    "kind": "tool_call",
                    "tool": call.name,
                    "args": call.arguments,
                    "status": "running",
                }
                result.steps.append(running_record)
                yield events.step_event(running_record)

                signature = (
                    call.name,
                    json.dumps(call.arguments, sort_keys=True, default=str),
                )
                if signature == last_signature:
                    # Duplicate-call guard: same tool+args as the immediately
                    # previous call. Feed a note instead of re-executing.
                    note = (
                        "You already have this result — the identical call was "
                        "just executed. Use it, call a different tool, or finish."
                    )
                    tool_result = ToolResult(
                        ok=True,
                        content=json.dumps({"note": note}),
                        summary="duplicate call skipped",
                    )
                    duration_ms = 0
                else:
                    call_started = perf_counter()
                    tool_result = await self._registry.execute(
                        call.name, call.arguments, tool_context
                    )
                    duration_ms = int((perf_counter() - call_started) * 1000)
                    last_signature = signature

                tool = self._registry.get(call.name)
                if tool_result.ok and tool is not None and tool.grounding:
                    result.grounding_calls += 1
                for chunk in tool_result.chunks:
                    chunk_id = str(chunk.get("chunk_id") or "")
                    if chunk_id and chunk_id in union:
                        continue
                    union[chunk_id or f"_{len(union)}"] = chunk

                step_record = {
                    "n": step_n,
                    "kind": "tool_result",
                    "tool": call.name,
                    "status": "ok" if tool_result.ok else "error",
                    "summary": tool_result.summary,
                    "duration_ms": duration_ms,
                }
                result.steps.append(step_record)
                yield events.step_event(step_record)

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": _truncate_tool_content(
                            tool_result.content, max_tool_chars
                        ),
                    }
                )
        else:
            # Step budget exhausted without the model finalizing. Gathering
            # ends here; the orchestrator's streamed reply over the union
            # context is the close-out ("answer with what you have").
            exhausted = {
                "n": max_steps,
                "kind": "budget_exhausted",
                "status": "ok",
                "summary": f"step budget ({max_steps}) reached; answering with gathered context",
            }
            result.steps.append(exhausted)
            yield events.step_event(exhausted)

        result.chunks = list(union.values())
