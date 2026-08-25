"""Unit tests for the agent loop with a scripted fake LLMService.

The provider boundary is the only thing faked: the runner, registry, guard
rails, and event stream all run for real.
"""

import json
from dataclasses import dataclass, field
from unittest.mock import MagicMock

import pytest
from unittest.mock import patch

from app.agent.loop import AgentRunner
from app.agent.tools import NullToolRegistry, ToolRegistry, ToolResult
from app.core.config import settings
from app.services.exceptions import LLMRateLimitError, LLMProviderError


@dataclass
class FakeToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class FakeResponse:
    tool_calls: list = field(default_factory=list)
    content: str | None = None
    raw_message: dict = field(default_factory=dict)

    @staticmethod
    def tool(call: FakeToolCall) -> "FakeResponse":
        return FakeResponse(
            tool_calls=[call],
            content=None,
            raw_message={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {
                            "name": call.name,
                            "arguments": json.dumps(call.arguments),
                        },
                    }
                ],
            },
        )

    @staticmethod
    def text(text: str) -> "FakeResponse":
        return FakeResponse(
            tool_calls=[],
            content=text,
            raw_message={"role": "assistant", "content": text},
        )


class ScriptedLLM:
    """Pops one scripted FakeResponse (or Exception) per call."""

    def __init__(self, script: list):
        self.script = list(script)
        self.calls: list[dict] = []

    async def call_llm_with_tools(
        self, provider, *, system_prompt, messages, tools, api_key, model=None
    ):
        import copy

        self.calls.append(
            {
                "system_prompt": system_prompt,
                "messages": copy.deepcopy(messages),
                "tools": tools,
                "model": model,
            }
        )
        if not self.script:
            raise AssertionError("script exhausted — loop ran past its script")
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FakeTool:
    grounding = True
    name = "fake_search"
    description = "Search the paper."
    parameters = {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
    }

    def __init__(self, chunks=None, fail=False, name="fake_search"):
        self.chunks = chunks or []
        self.fail = fail
        self.executions: list[dict] = []
        if name != self.name:
            self.name = name

    async def run(self, args, ctx):
        self.executions.append(args)
        if self.fail:
            raise RuntimeError("retrieval exploded")
        return ToolResult(
            ok=True,
            content=json.dumps({"chunks": self.chunks}),
            summary=f"{len(self.chunks)} chunks",
            chunks=self.chunks,
        )


def _chunk(chunk_id: str, content: str = "passage") -> dict:
    return {
        "chunk_id": chunk_id,
        "content": content,
        "page_number": 1,
        "end_page_number": 1,
        "section_title": None,
        "section_level": None,
        "score": 0.9,
        "pdf_id": None,
        "pdf_title": None,
    }


def _ctx():
    return MagicMock(pdf_id="pdf-1", collection_id=None)


async def _run(runner, **kwargs):
    events = []
    async for event in runner.run(**kwargs):
        events.append(event)
    return events


def _kwargs(llm, registry, **overrides):
    kwargs = dict(
        system_prompt="agent prompt",
        user_message="What is the method?",
        history=[
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
        ],
        provider="opencode",
        api_key="key",
        model="some-model",
        tool_context=_ctx(),
        scope_label='the paper "Test Paper"',
    )
    kwargs.update(overrides)
    return kwargs


@pytest.mark.asyncio
class TestLoopBasics:
    async def test_grounded_finalize_breaks_loop(self):
        tool = FakeTool(chunks=[_chunk("c1")])
        llm = ScriptedLLM(
            [
                FakeResponse.tool(
                    FakeToolCall("call-1", "fake_search", {"query": "method"})
                ),
                FakeResponse.text("Found the method section."),
            ]
        )
        runner = AgentRunner(llm_service=llm, registry=ToolRegistry([tool]))

        events = await _run(runner, **_kwargs(llm, tool))

        assert llm.calls[0]["messages"][-1] == {
            "role": "user",
            "content": "What is the method?",
        }
        assert llm.calls[0]["messages"][0] == {"role": "user", "content": "hi"}
        assert llm.calls[0]["tools"][0]["function"]["name"] == "fake_search"
        assert runner.result.llm_calls == 2
        assert runner.result.grounding_calls == 1
        assert [c["chunk_id"] for c in runner.result.chunks] == ["c1"]
        assert [s["kind"] for s in runner.result.steps] == ["tool_call", "tool_result"]
        kinds = [e["step"]["kind"] for e in events if e["type"] == "step"]
        assert kinds == ["tool_call", "tool_result"]
        # The assistant tool_calls message and the tool response are both in
        # the follow-up call's history.
        assert llm.calls[1]["messages"][-2]["role"] == "assistant"
        assert llm.calls[1]["messages"][-1]["role"] == "tool"
        assert llm.calls[1]["messages"][-1]["tool_call_id"] == "call-1"

    async def test_step_budget_bounds_llm_calls(self):
        tool = FakeTool(chunks=[_chunk("c1")])
        loop_call = FakeToolCall("call-x", "fake_search", {"query": "more"})
        llm = ScriptedLLM([FakeResponse.tool(loop_call)] * 10)
        runner = AgentRunner(llm_service=llm, registry=ToolRegistry([tool]))

        with patch.object(settings, "AGENT_MAX_STEPS", 3):
            events = await _run(runner, **_kwargs(llm, tool))

        assert runner.result.llm_calls == 3
        assert runner.result.steps[-1]["kind"] == "budget_exhausted"
        assert events[-1]["step"]["kind"] == "budget_exhausted"
        # Chunks gathered before exhaustion survive into the union.
        assert runner.result.chunks

    async def test_tool_error_is_fed_back_not_raised(self):
        tool = FakeTool(fail=True)
        llm = ScriptedLLM(
            [
                FakeResponse.tool(
                    FakeToolCall("call-1", "fake_search", {"query": "x"})
                ),
                FakeResponse.text("gave up"),
                # The failed search left grounding at zero, so the gate nudges
                # once more; the model declines again and the loop breaks.
                FakeResponse.text("still giving up"),
            ]
        )
        runner = AgentRunner(llm_service=llm, registry=ToolRegistry([tool]))

        events = await _run(runner, **_kwargs(llm, tool))

        tool_step = [s for s in runner.result.steps if s["kind"] == "tool_result"][0]
        assert tool_step["status"] == "error"
        tool_message = llm.calls[1]["messages"][-1]
        assert tool_message["role"] == "tool"
        assert "retrieval exploded" in tool_message["content"]
        # Errors don't count as grounding; the nudge fired on the finalize.
        assert runner.result.grounding_calls == 0
        assert runner.result.nudged is True
        assert events[0]["step"]["kind"] == "tool_call"
        assert events[0]["step"]["status"] == "running"
        assert events[1]["step"]["status"] == "error"

    async def test_rate_limit_propagates_for_caller_handling(self):
        tool = FakeTool()
        llm = ScriptedLLM([LLMRateLimitError("opencode")])
        runner = AgentRunner(llm_service=llm, registry=ToolRegistry([tool]))

        with pytest.raises(LLMRateLimitError):
            await _run(runner, **_kwargs(llm, tool))

        assert runner.result.llm_calls == 0

    async def test_provider_error_propagates_for_one_shot_fallback(self):
        tool = FakeTool()
        llm = ScriptedLLM([LLMProviderError("opencode", 500, "boom")])
        runner = AgentRunner(llm_service=llm, registry=ToolRegistry([tool]))

        with pytest.raises(LLMProviderError):
            await _run(runner, **_kwargs(llm, tool))


@pytest.mark.asyncio
class TestGroundingGate:
    async def test_nudge_then_tool_call_recovers(self):
        tool = FakeTool(chunks=[_chunk("c1")])
        llm = ScriptedLLM(
            [
                FakeResponse.text("The method is X."),  # finalize, zero grounding
                FakeResponse.tool(
                    FakeToolCall("call-1", "fake_search", {"query": "method"})
                ),
                FakeResponse.text("verified"),
            ]
        )
        runner = AgentRunner(llm_service=llm, registry=ToolRegistry([tool]))

        await _run(runner, **_kwargs(llm, tool))

        assert runner.result.nudged is True
        assert runner.result.grounding_calls == 1
        nudge_steps = [s for s in runner.result.steps if s["kind"] == "grounding_nudge"]
        assert len(nudge_steps) == 1
        # The nudge arrives as a user-role message after the model's own text.
        second_call = llm.calls[1]["messages"]
        assert second_call[-2]["role"] == "assistant"
        assert second_call[-1]["role"] == "user"
        assert "verify against" in second_call[-1]["content"]
        assert 'the paper "Test Paper"' in second_call[-1]["content"]

    async def test_nudge_once_then_decline_breaks(self):
        llm = ScriptedLLM(
            [
                FakeResponse.text("out of scope"),
                FakeResponse.text("still out of scope"),
            ]
        )
        runner = AgentRunner(llm_service=llm, registry=ToolRegistry([FakeTool()]))

        await _run(runner, **_kwargs(llm, FakeTool()))

        assert runner.result.nudged is True
        assert runner.result.grounding_calls == 0
        assert runner.result.llm_calls == 2
        assert runner.result.chunks == []
        assert runner.result.steps[-1]["kind"] == "grounding_nudge"

    async def test_no_nudge_when_gate_disabled(self):
        llm = ScriptedLLM([FakeResponse.text("direct answer")])
        runner = AgentRunner(llm_service=llm, registry=ToolRegistry([FakeTool()]))

        with patch.object(settings, "AGENT_REQUIRE_GROUNDING", False):
            await _run(runner, **_kwargs(llm, FakeTool()))

        assert runner.result.nudged is False
        assert runner.result.llm_calls == 1

    async def test_no_nudge_on_final_step(self):
        # A nudge consumes the remaining step; at the budget edge no call
        # remains to answer it, so the loop finalizes cleanly instead of
        # leaving dead nudge/budget_exhausted noise in the trace.
        llm = ScriptedLLM([FakeResponse.text("direct answer")])
        runner = AgentRunner(llm_service=llm, registry=ToolRegistry([FakeTool()]))

        with patch.object(settings, "AGENT_MAX_STEPS", 1):
            await _run(runner, **_kwargs(llm, FakeTool()))

        assert runner.result.nudged is False
        assert runner.result.llm_calls == 1
        assert runner.result.steps == []

    async def test_no_second_nudge_after_grounding(self):
        # Grounded once, then the model finalizes, then (post-nudge semantics
        # aside) grounding>0 means no nudge can fire again.
        tool = FakeTool(chunks=[_chunk("c1")])
        llm = ScriptedLLM(
            [
                FakeResponse.tool(FakeToolCall("c1", "fake_search", {"query": "a"})),
                FakeResponse.text("done"),
                FakeResponse.text("really done"),
            ]
        )
        runner = AgentRunner(llm_service=llm, registry=ToolRegistry([tool]))

        await _run(runner, **_kwargs(llm, tool))

        assert runner.result.nudged is False
        assert runner.result.llm_calls == 2  # second text never triggered a call


@pytest.mark.asyncio
class TestDuplicateCallGuard:
    async def test_identical_consecutive_call_is_not_reexecuted(self):
        tool = FakeTool(chunks=[_chunk("c1")])
        call = FakeToolCall("call-1", "fake_search", {"query": "same"})
        llm = ScriptedLLM(
            [
                FakeResponse.tool(call),
                FakeResponse.tool(
                    FakeToolCall("call-2", "fake_search", {"query": "same"})
                ),
                FakeResponse.text("done"),
            ]
        )
        runner = AgentRunner(llm_service=llm, registry=ToolRegistry([tool]))

        await _run(runner, **_kwargs(llm, tool))

        assert len(tool.executions) == 1
        # The duplicate still gets a tool message (providers require one per
        # tool_call_id) — carrying the note instead of the result.
        third_call = llm.calls[2]["messages"]
        dup_message = [m for m in third_call if m.get("tool_call_id") == "call-2"][0]
        assert "already have this result" in dup_message["content"]
        dup_step = [s for s in runner.result.steps if s["kind"] == "tool_result"][1]
        assert dup_step["summary"] == "duplicate call skipped"

    async def test_same_tool_different_args_still_executes(self):
        tool = FakeTool(chunks=[_chunk("c1")])
        llm = ScriptedLLM(
            [
                FakeResponse.tool(FakeToolCall("c1", "fake_search", {"query": "a"})),
                FakeResponse.tool(FakeToolCall("c2", "fake_search", {"query": "b"})),
                FakeResponse.text("done"),
            ]
        )
        runner = AgentRunner(llm_service=llm, registry=ToolRegistry([tool]))

        await _run(runner, **_kwargs(llm, tool))

        assert len(tool.executions) == 2


@pytest.mark.asyncio
class TestContextGuards:
    async def test_union_chunks_dedup_by_chunk_id(self):
        tool = FakeTool(chunks=[_chunk("c1", "first"), _chunk("c2", "second")])
        other = FakeTool(chunks=[_chunk("c1", "first-dup"), _chunk("c3", "third")])
        other.name = "fake_read"
        llm = ScriptedLLM(
            [
                FakeResponse.tool(FakeToolCall("c1", "fake_search", {"query": "a"})),
                FakeResponse.tool(FakeToolCall("c2", "fake_read", {"page": 1})),
                FakeResponse.text("done"),
            ]
        )
        runner = AgentRunner(llm_service=llm, registry=ToolRegistry([tool, other]))

        await _run(runner, **_kwargs(llm, tool))

        assert [c["chunk_id"] for c in runner.result.chunks] == ["c1", "c2", "c3"]
        assert runner.result.chunks[0]["content"] == "first"  # first seen wins

    async def test_tool_output_truncated_to_cap(self):
        tool = FakeTool(chunks=[_chunk("c1", "x" * 5000)])
        llm = ScriptedLLM(
            [
                FakeResponse.tool(FakeToolCall("c1", "fake_search", {"query": "a"})),
                FakeResponse.text("done"),
            ]
        )
        runner = AgentRunner(llm_service=llm, registry=ToolRegistry([tool]))

        with patch.object(settings, "AGENT_MAX_TOOL_OUTPUT_CHARS", 100):
            await _run(runner, **_kwargs(llm, tool))

        tool_message = llm.calls[1]["messages"][-1]
        assert len(tool_message["content"]) < 130
        assert tool_message["content"].endswith("…[truncated]")

    async def test_old_tool_outputs_blanked_under_context_budget(self):
        big = "y" * 4000  # ~1000 tokens each; 30 of these blow the 24k cap
        calls = []
        for i in range(30):
            calls.append(
                FakeResponse.tool(
                    FakeToolCall(f"c{i}", "fake_search", {"query": f"q{i}"})
                )
            )
        calls.append(FakeResponse.text("done"))
        tool = FakeTool(chunks=[_chunk(f"chunk-{i}", big) for i in range(30)])
        llm = ScriptedLLM(calls)
        runner = AgentRunner(llm_service=llm, registry=ToolRegistry([tool]))

        with patch.object(settings, "AGENT_MAX_STEPS", 40):
            await _run(runner, **_kwargs(llm, tool))

        final_messages = llm.calls[-1]["messages"]
        tool_messages = [m for m in final_messages if m.get("role") == "tool"]
        blanked = [
            m for m in tool_messages if m["content"] == "[older tool output omitted]"
        ]
        kept = [
            m for m in tool_messages if m["content"] != "[older tool output omitted]"
        ]
        assert blanked and kept  # oldest blanked, newest kept
        # The user question always survives untouched.
        assert final_messages[0]["content"] == "hi"


@pytest.mark.asyncio
class TestRegistryAndEvents:
    async def test_usage_callback_invoked_per_llm_call(self):
        tool = FakeTool(chunks=[_chunk("c1")])
        llm = ScriptedLLM(
            [
                FakeResponse.tool(FakeToolCall("c1", "fake_search", {"query": "a"})),
                FakeResponse.text("done"),
            ]
        )
        recorded = []

        async def cb(*, status, latency_ms):
            recorded.append((status, latency_ms))

        runner = AgentRunner(llm_service=llm, registry=ToolRegistry([tool]))
        await _run(runner, **_kwargs(llm, tool), usage_callback=cb)

        assert [r[0] for r in recorded] == ["ok", "ok"]

    async def test_null_registry_unknown_tool_returns_error_result(self):
        llm = ScriptedLLM(
            [
                FakeResponse.tool(FakeToolCall("c1", "hallucinated_tool", {"q": 1})),
                FakeResponse.text("ok fine"),
                # Hallucinated tool = no grounding, so the gate nudges once.
                FakeResponse.text("redirecting"),
            ]
        )
        runner = AgentRunner(llm_service=llm, registry=NullToolRegistry())

        await _run(runner, **_kwargs(llm, None))

        tool_message = llm.calls[1]["messages"][-1]
        assert "Unknown tool" in tool_message["content"]
        assert [s["kind"] for s in runner.result.steps] == [
            "tool_call",
            "tool_result",
            "grounding_nudge",
        ]
        assert runner.result.steps[1]["status"] == "error"
        assert runner.result.llm_calls == 3

    async def test_step_events_carry_the_wire_shape(self):
        tool = FakeTool(chunks=[_chunk("c1")])
        llm = ScriptedLLM(
            [
                FakeResponse.tool(FakeToolCall("c1", "fake_search", {"query": "a"})),
                FakeResponse.text("done"),
            ]
        )
        runner = AgentRunner(llm_service=llm, registry=ToolRegistry([tool]))

        events = await _run(runner, **_kwargs(llm, tool))

        assert len(events) == 2
        call_step = events[0]["step"]
        assert call_step["kind"] == "tool_call"
        assert call_step["tool"] == "fake_search"
        assert call_step["args"] == {"query": "a"}
        assert call_step["status"] == "running"
        result_step = events[1]["step"]
        assert result_step["kind"] == "tool_result"
        assert result_step["status"] == "ok"
        assert isinstance(result_step["duration_ms"], int)
