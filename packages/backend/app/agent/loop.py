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
- **Credit budget**: every round after the first re-gates on the caller's
  remaining balance. The request's pre-flight gate only ever covered round 1,
  and each round is charged separately.
- **Context guards**: each tool result truncated to
  AGENT_MAX_TOOL_OUTPUT_CHARS — structurally, by dropping whole list entries,
  so the model always receives parseable JSON and an explicit count of what
  was dropped; accumulated tool context soft-capped (oldest tool outputs are
  blanked first); the chunk union ranked by score and capped.
- **Grounding gate**: finalizing with zero grounding calls injects one nudge
  (verify with a tool, or produce the scoped redirect). One nudge per run,
  never more — and never on the final step, where no call remains to
  answer it.
- **Duplicate-call guard**: the identical tool+args called twice in a row
  gets a note instead of a re-execution — reporting what the first call
  actually did, so replaying a failure cannot satisfy the grounding gate.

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
from app.schemas.types import ChatMessageDict
from app.services.chat_service import CONTEXT_WINDOW, _count_tokens
from app.services.exceptions import LLMRateLimitError

logger = logging.getLogger(__name__)

# Soft cap on accumulated tool-output tokens inside the loop conversation
# (plan § The loop). A structural bound, not a tuning knob: per-result size
# and step count are the admin-editable ones.
_MAX_LOOP_CONTEXT_TOKENS = 24_000

# Ceiling on the chunk union handed to the orchestrator. Also structural: the
# downstream context builder stops at DEFAULT_CONTEXT_MAX_TOKENS (~15 chunks),
# and every union entry becomes a citation badge and a training-log row, so an
# unbounded union costs far more than it can ever contribute to the prompt.
_MAX_UNION_CHUNKS = 24

_OMITTED_TOOL_OUTPUT = "[older tool output omitted]"

_CLIP_MARKER = "…[clipped]"

# Payload keys whose list values can be shortened without breaking the JSON.
_TRUNCATABLE_LIST_KEYS = ("chunks", "papers")


@dataclass
class AgentRunResult:
    """What the orchestrator needs once the loop finishes."""

    steps: list[dict] = field(default_factory=list)
    # Union of retrieved chunks across all tool calls, deduped by chunk_id and
    # ranked by retrieval score (see _rank_union).
    chunks: list[dict] = field(default_factory=list)
    # Observations from grounding tools that answer with facts rather than
    # chunks (get_paper_metadata, list_collection_papers). They carry the whole
    # answer for "what paper is this?" style questions, so dropping them would
    # leave the final composition with nothing to work from.
    notes: list[dict] = field(default_factory=list)
    grounding_calls: int = 0
    nudged: bool = False
    llm_calls: int = 0


def _truncate_tool_content(content: str, max_chars: int) -> str:
    """Fit a tool result into the per-result budget without breaking its JSON.

    Tool content is a JSON document, so a raw character slice hands the model
    an unparseable fragment — unbalanced braces, a string cut mid-token — for
    every result that overflows, which at realistic chunk sizes is most
    searches and every page read. Truncating structurally instead drops whole
    list entries from the tail and records how many went, so the model can both
    parse the result and see that it is partial.
    """
    if len(content) <= max_chars:
        return content
    try:
        payload = json.loads(content)
    except (TypeError, ValueError):
        # Not JSON after all (or malformed) — the raw slice is all there is.
        return content[:max_chars] + "\n…[truncated]"
    if not isinstance(payload, dict):
        return content[:max_chars] + "\n…[truncated]"
    key = next(
        (k for k in _TRUNCATABLE_LIST_KEYS if isinstance(payload.get(k), list)),
        None,
    )
    if key is None or not payload[key]:
        return content[:max_chars] + "\n…[truncated]"
    return _truncate_json_list(payload, key, max_chars)


def _truncate_json_list(payload: dict, key: str, max_chars: int) -> str:
    """Drop tail entries of ``payload[key]`` until the document fits."""
    items = list(payload[key])
    kept = list(items)
    while len(kept) > 1:
        rendered = json.dumps(_with_truncation_note(payload, key, kept, len(items)))
        if len(rendered) <= max_chars:
            return rendered
        kept.pop()

    rendered = json.dumps(_with_truncation_note(payload, key, kept, len(items)))
    if len(rendered) <= max_chars:
        return rendered

    # One entry and it still overflows: clip its text rather than return an
    # empty list, so a lone oversized chunk is degraded instead of lost. A
    # budget too small to hold even the empty envelope is a misconfiguration,
    # not a case to design for — that alone can exceed the cap.
    lone = dict(kept[0])
    text = str(lone.get("content") or "")

    def _render(keep_chars: int) -> str:
        lone["content"] = (text[:keep_chars] if keep_chars > 0 else "") + _CLIP_MARKER
        return json.dumps(
            _with_truncation_note(payload, key, [lone], len(items), clipped=True)
        )

    room = max_chars - len(_render(0))
    rendered = _render(room)
    # JSON escaping expands quotes, newlines, and non-ASCII, so a character
    # count is only an estimate. Rescale by the expansion actually measured
    # rather than subtracting the raw excess, which would throw away most of a
    # heavily-escaped chunk to save a few characters.
    while len(rendered) > max_chars and room > 0:
        room = min(room - 1, room * max_chars // len(rendered))
        rendered = _render(room)
    return rendered


def _with_truncation_note(
    payload: dict, key: str, kept: list, total: int, clipped: bool = False
) -> dict:
    out = dict(payload)
    out[key] = kept
    dropped = total - len(kept)
    if dropped <= 0 and not clipped:
        return out
    what = []
    if dropped > 0:
        what.append(f"{dropped} of {total} {key} omitted")
    if clipped:
        what.append("the remaining entry's text clipped")
    out["truncated"] = {
        "dropped": dropped,
        "returned": len(kept),
        "clipped": clipped,
        "note": (
            f"{' and '.join(what)} to fit the tool-output budget. Narrow the "
            "query or read a smaller range to see the rest."
        ),
    }
    return out


def _rank_union(chunks) -> list[dict]:
    """Rank the gathered chunks by retrieval score, then cap.

    The union accumulates in tool-call order, so without this an early bulk
    read_pages fills the downstream context budget ahead of the targeted search
    hits that came later and they never reach the prompt at all. Sorting by
    score puts the chunks with an actual relevance signal first; unscored ones
    (page reads) keep their natural order behind them, since ``sorted`` is
    stable. The cap then bounds what is persisted, streamed as citation badges,
    and written to the training log.
    """
    ranked = sorted(chunks, key=lambda c: -float(c.get("score") or 0.0))
    return ranked[:_MAX_UNION_CHUNKS]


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
        history: list[ChatMessageDict],
        provider: str,
        api_key: str,
        model: Optional[str] = None,
        tool_context: ToolContext,
        scope_label: str = "this chat",
        usage_callback: Optional[Callable] = None,
        budget_check: Optional[Callable] = None,
        session_id: Optional[str] = None,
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
        last_call_ok = False

        async def _record_usage(status: str, latency_ms: int) -> None:
            if usage_callback is None:
                return
            try:
                await usage_callback(status=status, latency_ms=latency_ms)
            except Exception:  # telemetry is fail-open, never loop-fatal
                logger.warning("Agent step usage callback failed", exc_info=True)

        async def _within_budget() -> bool:
            """Re-gate between rounds. Fail-open: a broken check never stops."""
            if budget_check is None:
                return True
            try:
                return bool(await budget_check())
            except Exception:
                logger.warning("Agent step budget check failed", exc_info=True)
                return True

        for step_n in range(1, max_steps + 1):
            # Round 1 is covered by the request's pre-flight gate. Every round
            # after it is a separately charged call, so without this the loop
            # could run the whole step budget on a balance of one millicredit.
            if step_n > 1 and not await _within_budget():
                exhausted = {
                    "n": step_n,
                    "kind": "credits_exhausted",
                    "status": "error",
                    "summary": "daily credit budget spent; answering with "
                    "gathered context",
                }
                result.steps.append(exhausted)
                yield events.step_event(exhausted)
                break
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
                    # Every round of the loop is one conversation to the
                    # provider, so the id is set once by the caller and reused
                    # for all of them.
                    session_id=session_id,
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
                suppressed = signature == last_signature
                if suppressed:
                    # Duplicate-call guard: same tool+args as the immediately
                    # previous call. Feed back what that call actually did
                    # instead of re-executing it — replaying a failure as a
                    # success would let a call that never produced anything
                    # satisfy the grounding gate.
                    if last_call_ok:
                        tool_result = ToolResult(
                            ok=True,
                            content=json.dumps(
                                {
                                    "note": "You already have this result — the "
                                    "identical call was just executed. Use it, "
                                    "call a different tool, or finish."
                                }
                            ),
                            summary="duplicate call skipped",
                        )
                    else:
                        tool_result = ToolResult(
                            ok=False,
                            content=json.dumps(
                                {
                                    "error": "That identical call just failed. "
                                    "Change the arguments, call a different "
                                    "tool, or answer without it."
                                }
                            ),
                            summary="duplicate failed call skipped",
                        )
                    duration_ms = 0
                else:
                    call_started = perf_counter()
                    tool_result = await self._registry.execute(
                        call.name, call.arguments, tool_context
                    )
                    duration_ms = int((perf_counter() - call_started) * 1000)
                    last_signature = signature
                    last_call_ok = tool_result.ok

                tool = self._registry.get(call.name)
                grounded_call = (
                    not suppressed
                    and tool_result.ok
                    and tool is not None
                    and tool.grounding
                )
                if grounded_call:
                    result.grounding_calls += 1
                for chunk in tool_result.chunks:
                    chunk_id = str(chunk.get("chunk_id") or "")
                    if chunk_id and chunk_id in union:
                        continue
                    union[chunk_id or f"_{len(union)}"] = chunk
                if grounded_call and not tool_result.chunks and tool_result.content:
                    # A grounding tool that answers with facts rather than
                    # passages (metadata, paper lists). Carried separately so
                    # the orchestrator can compose over it — the chunk union
                    # alone would be empty.
                    result.notes.append(
                        {"tool": call.name, "content": tool_result.content}
                    )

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

        result.chunks = _rank_union(union.values())
