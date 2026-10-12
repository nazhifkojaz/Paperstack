"""Tests for the OpenAI Chat-shaped history <-> Responses API boundary."""

import json

from app.services import native_turns
from app.services.responses_adapter import (
    output_text,
    parse_tool_round,
    to_responses_input,
    to_responses_tools,
    usage_counts,
)

GROK = {"provider": "opencode", "model": "grok-4.7"}

_TOOL = {
    "type": "function",
    "function": {
        "name": "search",
        "description": "Search the paper",
        "parameters": {"type": "object", "properties": {"q": {"type": "string"}}},
    },
}

# A Grok tool round as OpenCode returned it (2026-10-12), trimmed.
_ROUND_OUTPUT = [
    {
        "type": "reasoning",
        "id": "rs_1",
        "summary": [],
        "encrypted_content": "enc-1",
        "status": "completed",
    },
    {
        "type": "function_call",
        "id": "fc_1",
        "call_id": "call_1",
        "name": "search",
        "arguments": '{"q": "loss"}',
        "status": "completed",
    },
]


def _history_with(turn: dict) -> list[dict]:
    return [
        {"role": "user", "content": "what loss?"},
        turn,
        {"role": "tool", "tool_call_id": "call_1", "content": "cross-entropy"},
    ]


class TestInput:
    def test_user_tool_and_rebuilt_assistant_turns(self):
        items = to_responses_input(
            _history_with(
                {
                    "role": "assistant",
                    "content": "Looking.",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {
                                "name": "search",
                                "arguments": '{"q": "loss"}',
                            },
                        }
                    ],
                }
            ),
            **GROK,
        )
        assert items == [
            {"role": "user", "content": "what loss?"},
            {"role": "assistant", "content": "Looking."},
            # No id: a rebuilt call needs no reasoning item beside it.
            {
                "type": "function_call",
                "call_id": "call_1",
                "name": "search",
                "arguments": '{"q": "loss"}',
            },
            {
                "type": "function_call_output",
                "call_id": "call_1",
                "output": "cross-entropy",
            },
        ]

    def test_the_same_models_turn_goes_back_verbatim(self):
        parsed = parse_tool_round(_ROUND_OUTPUT, **GROK)
        items = to_responses_input(_history_with(parsed.raw_message), **GROK)
        assert items[1:3] == _ROUND_OUTPUT

    def test_another_models_turn_is_rebuilt(self):
        parsed = parse_tool_round(_ROUND_OUTPUT, **GROK)
        history = _history_with(parsed.raw_message)
        for other in (
            {"provider": "opencode", "model": "gpt-6-luna"},
            {"provider": "opencode-go", "model": "grok-4.7"},
        ):
            items = to_responses_input(history, **other)
            assert [i.get("type") for i in items[1:3]] == [
                "function_call",
                "function_call_output",
            ]
            assert "id" not in items[1]
            assert all(i.get("type") != "reasoning" for i in items)

    def test_a_claude_native_turn_is_rebuilt_too(self):
        turn = native_turns.attach(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": "call_1", "function": {"name": "search", "arguments": {}}}
                ],
            },
            fmt="messages",
            provider="anthropic",
            model="claude-sonnet-5-5",
            items=[{"type": "thinking", "thinking": "", "signature": "s"}],
        )
        items = to_responses_input(_history_with(turn), **GROK)
        assert items[1] == {
            "type": "function_call",
            "call_id": "call_1",
            "name": "search",
            "arguments": "{}",
        }

    def test_list_content_is_joined_and_empty_turns_skipped(self):
        items = to_responses_input(
            [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "a"},
                        {"type": "text", "text": "b"},
                    ],
                },
                {"role": "user", "content": ""},
                {"role": "system", "content": "nudge"},
            ],
            **GROK,
        )
        assert items == [
            {"role": "user", "content": "ab"},
            {"role": "user", "content": "nudge"},
        ]

    def test_translation_is_deterministic(self):
        history = _history_with(parse_tool_round(_ROUND_OUTPUT, **GROK).raw_message)
        assert json.dumps(to_responses_input(history, **GROK)) == json.dumps(
            to_responses_input(history, **GROK)
        )


class TestTools:
    def test_chat_tools_become_flat(self):
        assert to_responses_tools([_TOOL]) == [
            {
                "type": "function",
                "name": "search",
                "description": "Search the paper",
                "parameters": {
                    "type": "object",
                    "properties": {"q": {"type": "string"}},
                },
            }
        ]


class TestOutput:
    def test_tool_round_carries_native_items_and_chat_fields(self):
        parsed = parse_tool_round(_ROUND_OUTPUT, **GROK)
        assert parsed.text is None
        assert parsed.tool_calls == [("call_1", "search", {"q": "loss"})]
        raw = parsed.raw_message
        assert raw["tool_calls"] == [
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "search", "arguments": '{"q": "loss"}'},
            }
        ]
        native = raw[native_turns.NATIVE_KEY]
        assert native["items"] == _ROUND_OUTPUT
        assert (native["format"], native["provider"], native["model"]) == (
            "responses",
            "opencode",
            "grok-4.7",
        )

    def test_text_is_read_from_message_items_only(self):
        output = [
            {"type": "reasoning", "summary": [{"type": "summary_text", "text": "hm"}]},
            {
                "type": "message",
                "content": [
                    {"type": "output_text", "text": "Hello "},
                    {"type": "output_text", "text": "world"},
                ],
            },
        ]
        assert output_text(output) == "Hello world"

    def test_a_refusal_is_the_text_when_there_is_nothing_else(self):
        output = [
            {"type": "message", "content": [{"type": "refusal", "refusal": "No."}]}
        ]
        assert output_text(output) == "No."

    def test_usage_is_already_in_openai_accounting(self):
        # Grok's own numbers: cached is part of input, reasoning part of output.
        usage = {
            "input_tokens": 1251,
            "output_tokens": 64,
            "input_tokens_details": {"cached_tokens": 1152},
            "output_tokens_details": {"reasoning_tokens": 63},
        }
        assert usage_counts(usage) == (1251, 64, 1152)

    def test_missing_usage_is_not_zero(self):
        assert usage_counts(None) == (None, None, None)
        assert usage_counts({"input_tokens": 5}) == (5, None, None)
