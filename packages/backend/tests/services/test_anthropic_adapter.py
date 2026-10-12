"""Tests for the OpenAI-shaped history <-> Claude Messages API boundary."""

import json

from anthropic.types import Message

from app.services import native_turns
from app.services.anthropic_adapter import (
    parse_tool_round,
    replayable_content,
    response_text,
    strip_private_keys,
    to_anthropic_messages,
    to_anthropic_tools,
    usage_counts,
)

CLAUDE = {"provider": "anthropic", "model": "claude-sonnet-5-5"}


def _claude_turn(native: list[dict], **fields) -> dict:
    """An assistant turn Claude (direct, Sonnet) produced, native blocks attached."""
    turn = {"role": "assistant", "content": None, **fields}
    return native_turns.attach(turn, fmt="messages", items=native, **CLAUDE)


def _message(content, stop_reason="end_turn", usage=None):
    return Message.model_validate(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-sonnet-5-5",
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": usage or {"input_tokens": 1, "output_tokens": 1},
        }
    )


class TestToAnthropicMessages:
    def test_plain_chat_history(self):
        out = to_anthropic_messages(
            [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "hello"},
                {"role": "user", "content": "and?"},
            ],
            **CLAUDE,
        )
        assert out == [
            {"role": "user", "content": [{"type": "text", "text": "hi"}]},
            {"role": "assistant", "content": [{"type": "text", "text": "hello"}]},
            {"role": "user", "content": [{"type": "text", "text": "and?"}]},
        ]

    def test_parallel_tool_results_share_one_user_turn(self):
        # Splitting parallel results across messages teaches the model to stop
        # making parallel calls.
        out = to_anthropic_messages(
            [
                {"role": "user", "content": "q"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "a",
                            "type": "function",
                            "function": {"name": "search", "arguments": '{"q": 1}'},
                        },
                        {
                            "id": "b",
                            "type": "function",
                            "function": {"name": "meta", "arguments": "{}"},
                        },
                    ],
                },
                {"role": "tool", "tool_call_id": "a", "content": "r1"},
                {"role": "tool", "tool_call_id": "b", "content": "r2"},
            ],
            **CLAUDE,
        )
        assert out[1] == {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": "a", "name": "search", "input": {"q": 1}},
                {"type": "tool_use", "id": "b", "name": "meta", "input": {}},
            ],
        }
        assert out[2] == {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "a", "content": "r1"},
                {"type": "tool_result", "tool_use_id": "b", "content": "r2"},
            ],
        }

    def test_claude_turn_replays_its_native_blocks_verbatim(self):
        # Thinking blocks must go back unchanged; the OpenAI-shaped fields
        # beside them are for other providers only.
        native = [
            {"type": "thinking", "thinking": "", "signature": "sig"},
            {"type": "tool_use", "id": "t1", "name": "search", "input": {"q": "x"}},
        ]
        out = to_anthropic_messages(
            [
                {"role": "user", "content": "q"},
                _claude_turn(native, tool_calls=[{"id": "ignored"}]),
            ],
            **CLAUDE,
        )
        assert out[1] == {"role": "assistant", "content": native}

    def test_another_models_native_turn_is_rebuilt_not_replayed(self):
        # Claude's signed thinking sent to another model — a mid-loop fallback
        # from Claude direct to a model OpenCode serves over Messages — is a
        # 400 at best. That target gets the OpenAI-shaped fields as blocks.
        native = [
            {"type": "thinking", "thinking": "", "signature": "sig"},
            {"type": "tool_use", "id": "t1", "name": "search", "input": {"q": "x"}},
        ]
        history = [
            {"role": "user", "content": "q"},
            _claude_turn(
                native,
                tool_calls=[
                    {
                        "id": "t1",
                        "function": {"name": "search", "arguments": '{"q": "x"}'},
                    }
                ],
            ),
        ]
        rebuilt = [
            {"type": "tool_use", "id": "t1", "name": "search", "input": {"q": "x"}}
        ]
        for other in (
            {"provider": "opencode", "model": "minimax-m2.7"},
            {"provider": "anthropic", "model": "claude-haiku-5-5"},
            {"provider": "opencode", "model": "claude-sonnet-5-5"},
        ):
            out = to_anthropic_messages(history, **other)
            assert out[1] == {"role": "assistant", "content": rebuilt}, other

    def test_text_after_tool_results_joins_their_turn(self):
        out = to_anthropic_messages(
            [
                {"role": "user", "content": "q"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {"id": "a", "function": {"name": "s", "arguments": "{}"}}
                    ],
                },
                {"role": "tool", "tool_call_id": "a", "content": "r"},
                {"role": "user", "content": "please verify"},
            ],
            **CLAUDE,
        )
        assert out[-1]["content"][-1] == {"type": "text", "text": "please verify"}
        assert len(out) == 3

    def test_leading_assistant_turns_are_dropped(self):
        out = to_anthropic_messages(
            [
                {"role": "assistant", "content": "orphaned reply"},
                {"role": "user", "content": "hi"},
            ],
            **CLAUDE,
        )
        assert [m["role"] for m in out] == ["user"]

    def test_empty_turns_are_skipped(self):
        out = to_anthropic_messages(
            [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": ""},
                {"role": "user", "content": ""},
            ],
            **CLAUDE,
        )
        assert out == [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]

    def test_translation_is_deterministic(self):
        # The prompt cache and the history-editing check compare bytes.
        history = [
            {"role": "user", "content": "q"},
            {
                "role": "assistant",
                "content": "x",
                "tool_calls": [
                    {"id": "a", "function": {"name": "s", "arguments": '{"b":1,"a":2}'}}
                ],
            },
            {"role": "tool", "tool_call_id": "a", "content": "r"},
        ]
        assert json.dumps(to_anthropic_messages(history, **CLAUDE)) == json.dumps(
            to_anthropic_messages(history, **CLAUDE)
        )


class TestToAnthropicTools:
    def test_openai_schema_maps_to_input_schema_in_order(self):
        tools = to_anthropic_tools(
            [
                {
                    "type": "function",
                    "function": {
                        "name": "search",
                        "description": "find",
                        "parameters": {"type": "object", "properties": {"q": {}}},
                    },
                },
                {"type": "function", "function": {"name": "noargs"}},
            ]
        )
        assert tools == [
            {
                "name": "search",
                "description": "find",
                "input_schema": {"type": "object", "properties": {"q": {}}},
            },
            {
                "name": "noargs",
                "description": "",
                "input_schema": {"type": "object", "properties": {}},
            },
        ]


class TestResponses:
    def test_text_is_read_by_block_type(self):
        message = _message(
            [
                {"type": "thinking", "thinking": "", "signature": "s"},
                {"type": "text", "text": "Hello "},
                {"type": "text", "text": "world"},
            ]
        )
        assert response_text(message.content) == "Hello world"

    def test_tool_round_carries_native_blocks_and_openai_fields(self):
        message = _message(
            [
                {"type": "thinking", "thinking": "", "signature": "s"},
                {"type": "text", "text": "Looking."},
                {"type": "tool_use", "id": "t1", "name": "search", "input": {"q": "x"}},
            ],
            stop_reason="tool_use",
        )
        parsed = parse_tool_round(message.content, **CLAUDE)
        assert parsed.text == "Looking."
        assert parsed.tool_calls == [("t1", "search", {"q": "x"})]
        raw = parsed.raw_message
        assert raw["tool_calls"][0]["function"] == {
            "name": "search",
            "arguments": '{"q": "x"}',
        }
        assert raw[native_turns.NATIVE_KEY]["items"][0] == {
            "type": "thinking",
            "thinking": "",
            "signature": "s",
        }
        # Tagged with who produced it, so only that model gets it back.
        assert {
            k: v for k, v in raw[native_turns.NATIVE_KEY].items() if k != "items"
        } == {
            "format": "messages",
            **CLAUDE,
        }

    def test_blocks_before_a_server_fallback_marker_keep_only_text(self):
        blocks = replayable_content(
            [
                {"type": "thinking", "thinking": "", "signature": "declined"},
                {"type": "text", "text": "partial "},
                {"type": "tool_use", "id": "x", "name": "n", "input": {}},
                {"type": "fallback", "from": {}, "to": {}},
                {"type": "text", "text": "rest"},
            ]
        )
        assert blocks == [
            {"type": "text", "text": "partial "},
            {"type": "text", "text": "rest"},
        ]

    def test_usage_counts_input_the_openai_way(self):
        # Claude reports cache reads and writes outside input_tokens; OpenAI's
        # prompt_tokens includes them. Credits must mean the same either way.
        message = _message(
            [{"type": "text", "text": "x"}],
            usage={
                "input_tokens": 100,
                "output_tokens": 20,
                "cache_read_input_tokens": 900,
                "cache_creation_input_tokens": 50,
            },
        )
        assert usage_counts(message.usage) == (1050, 20, 900)

    def test_usage_without_cache_fields(self):
        message = _message(
            [{"type": "text", "text": "x"}],
            usage={"input_tokens": 7, "output_tokens": 3},
        )
        assert usage_counts(message.usage) == (7, 3, None)


def test_strip_private_keys_removes_native_blocks_only():
    plain = {"role": "user", "content": "q"}
    claude_turn = _claude_turn([], content="a")
    stripped = strip_private_keys([plain, claude_turn])
    assert stripped[0] is plain  # untouched messages are not copied
    assert stripped[1] == {"role": "assistant", "content": "a"}
    assert native_turns.NATIVE_KEY in claude_turn  # the loop's history is not mutated
