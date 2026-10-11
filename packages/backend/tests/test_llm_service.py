import json
import pytest
import httpx
from unittest.mock import AsyncMock, patch
from app.constants.colors import CATEGORY_COLORS
from app.services.llm_service import (
    LLMService,
    TokenUsage,
    _parse_highlights_json,
    _parse_token_usage,
    strip_markdown_fences,
)


def test_strip_markdown_fences_json():
    raw = '```json\n[{"text": "hello", "page": 1, "category": "findings", "reason": "test"}]\n```'
    assert (
        strip_markdown_fences(raw)
        == '[{"text": "hello", "page": 1, "category": "findings", "reason": "test"}]'
    )


def test_strip_markdown_fences_no_fence():
    raw = '[{"text": "hello"}]'
    assert strip_markdown_fences(raw) == '[{"text": "hello"}]'


def test_strip_markdown_fences_plain_backticks():
    raw = '```\n[{"text": "x"}]\n```'
    assert strip_markdown_fences(raw) == '[{"text": "x"}]'


def test_parse_highlights_json_valid():
    raw = json.dumps(
        [
            {
                "text": "Some finding",
                "page": 1,
                "category": "findings",
                "reason": "Important result",
            },
            {
                "text": "A method",
                "page": 3,
                "category": "methods",
                "reason": "Core technique",
            },
        ]
    )
    highlights = _parse_highlights_json(raw)
    assert len(highlights) == 2
    assert highlights[0]["text"] == "Some finding"
    assert highlights[0]["category"] == "findings"


def test_parse_highlights_json_with_fences():
    raw = '```json\n[{"text": "x", "page": 1, "category": "findings", "reason": "y"}]\n```'
    highlights = _parse_highlights_json(raw)
    assert len(highlights) == 1


def test_parse_highlights_json_invalid_json():
    with pytest.raises(ValueError, match="Failed to parse"):
        _parse_highlights_json("not json at all")


def test_parse_highlights_json_missing_fields():
    raw = json.dumps([{"text": "hello"}])  # missing page, category, reason
    highlights = _parse_highlights_json(raw)
    assert len(highlights) == 1
    assert highlights[0]["page"] == 0
    assert highlights[0]["category"] == "unknown"
    assert highlights[0]["reason"] == ""


def test_parse_highlights_json_not_list():
    raw = json.dumps({"text": "not a list"})
    with pytest.raises(ValueError, match="Expected JSON array"):
        _parse_highlights_json(raw)


def test_category_colors():
    assert "findings" in CATEGORY_COLORS
    assert "methods" in CATEGORY_COLORS
    assert "definitions" in CATEGORY_COLORS
    assert "limitations" in CATEGORY_COLORS
    assert "background" in CATEGORY_COLORS
    for color in CATEGORY_COLORS.values():
        assert color.startswith("#")
        assert len(color) == 7


# --- extract_highlights_from_passages ---


@pytest.mark.asyncio
async def test_extract_highlights_from_passages_openrouter():
    service = LLMService()
    mock_response = json.dumps(
        [
            {
                "text": "Key result",
                "page": 1,
                "category": "findings",
                "reason": "Primary finding",
            },
        ]
    )
    passage = type(
        "P", (), {"content": "some text", "page_number": 1, "categories": ["findings"]}
    )()
    with patch.object(
        service, "call_openrouter", new=AsyncMock(return_value=mock_response)
    ):
        highlights = await service.extract_highlights_from_passages(
            [passage],
            ["findings"],
            "openrouter",
            "fake-key",
            model="openai/gpt-5.5",
        )
    assert len(highlights) == 1
    assert highlights[0]["text"] == "Key result"


@pytest.mark.asyncio
async def test_extract_highlights_from_passages_empty():
    service = LLMService()
    result = await service.extract_highlights_from_passages(
        [],
        ["findings"],
        "openrouter",
        "fake-key",
    )
    assert result == []


@pytest.mark.asyncio
async def test_extract_highlights_from_passages_unknown_provider():
    service = LLMService()
    passage = type(
        "P", (), {"content": "text", "page_number": 1, "categories": ["findings"]}
    )()
    with pytest.raises(ValueError, match="Unknown provider"):
        await service.extract_highlights_from_passages(
            [passage],
            ["findings"],
            "unknown_provider",
            "key",
        )


# --- Direct OpenRouter method tests (Phase 7.1) ---


class TestCallOpenRouter:
    """Direct unit tests for LLMService.call_openrouter."""

    @pytest.mark.asyncio
    async def test_success_returns_text(self):
        """Successful call returns the content from the response."""
        import respx
        from app.services.llm_service import OPENROUTER_BASE_URL

        async with httpx.AsyncClient() as client:
            service = LLMService(http_client=client)
            with respx.mock:
                respx.post(f"{OPENROUTER_BASE_URL}/chat/completions").mock(
                    return_value=httpx.Response(
                        200,
                        json={
                            "choices": [
                                {"message": {"content": "Hello from OpenRouter"}}
                            ]
                        },
                    )
                )
                result = await service.call_openrouter(
                    "sys", "user", "test-key", model="openai/gpt-5.5"
                )
        assert result == "Hello from OpenRouter"

    @pytest.mark.asyncio
    async def test_429_raises_rate_limit_error(self):
        """429 response should raise LLMRateLimitError."""
        import respx
        from app.services.llm_service import OPENROUTER_BASE_URL
        from app.services.exceptions import LLMRateLimitError

        async with httpx.AsyncClient() as client:
            service = LLMService(http_client=client)
            with respx.mock:
                respx.post(f"{OPENROUTER_BASE_URL}/chat/completions").mock(
                    return_value=httpx.Response(429, text="Rate limited")
                )
                with pytest.raises(LLMRateLimitError):
                    await service.call_openrouter(
                        "sys", "user", "test-key", model="openai/gpt-5.5"
                    )

    @pytest.mark.asyncio
    async def test_timeout_raises_provider_error(self):
        """Timeout should raise LLMProviderError."""
        import respx
        from app.services.llm_service import OPENROUTER_BASE_URL
        from app.services.exceptions import LLMProviderError

        async with httpx.AsyncClient() as client:
            service = LLMService(http_client=client)
            with respx.mock:
                respx.post(f"{OPENROUTER_BASE_URL}/chat/completions").mock(
                    side_effect=httpx.TimeoutException("timed out")
                )
                with pytest.raises(LLMProviderError, match="timed out"):
                    await service.call_openrouter(
                        "sys", "user", "test-key", model="openai/gpt-5.5"
                    )

    @pytest.mark.asyncio
    async def test_500_raises_provider_error(self):
        """500 response should raise LLMProviderError."""
        import respx
        from app.services.llm_service import OPENROUTER_BASE_URL
        from app.services.exceptions import LLMProviderError

        async with httpx.AsyncClient() as client:
            service = LLMService(http_client=client)
            with respx.mock:
                respx.post(f"{OPENROUTER_BASE_URL}/chat/completions").mock(
                    return_value=httpx.Response(500, text="Internal Server Error")
                )
                with pytest.raises(LLMProviderError) as exc_info:
                    await service.call_openrouter(
                        "sys", "user", "test-key", model="openai/gpt-5.5"
                    )
                assert exc_info.value.status_code == 500


class TestStreamOpenRouter:
    """Direct unit tests for LLMService.stream_openrouter."""

    @pytest.mark.asyncio
    async def test_yields_tokens(self):
        """Should yield content tokens from SSE stream."""
        import respx
        from app.services.llm_service import OPENROUTER_BASE_URL

        sse_body = (
            'data: {"choices":[{"delta":{"content":"Hello "}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"world"}}]}\n\n'
            "data: [DONE]\n\n"
        )

        async with httpx.AsyncClient() as client:
            service = LLMService(http_client=client)
            with respx.mock:
                respx.post(f"{OPENROUTER_BASE_URL}/chat/completions").mock(
                    return_value=httpx.Response(
                        200,
                        text=sse_body,
                        headers={"content-type": "text/event-stream"},
                    )
                )
                tokens = []
                async for token in service.stream_openrouter(
                    "sys",
                    [{"role": "user", "content": "hi"}],
                    "test-key",
                    model="openai/gpt-5.5",
                ):
                    tokens.append(token)
        assert tokens == ["Hello ", "world"]

    @pytest.mark.asyncio
    async def test_skips_empty_delta(self):
        """Should skip SSE chunks with empty content."""
        import respx
        from app.services.llm_service import OPENROUTER_BASE_URL

        sse_body = (
            'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"token"}}]}\n\n'
            "data: [DONE]\n\n"
        )

        async with httpx.AsyncClient() as client:
            service = LLMService(http_client=client)
            with respx.mock:
                respx.post(f"{OPENROUTER_BASE_URL}/chat/completions").mock(
                    return_value=httpx.Response(
                        200,
                        text=sse_body,
                        headers={"content-type": "text/event-stream"},
                    )
                )
                tokens = []
                async for token in service.stream_openrouter(
                    "sys",
                    [{"role": "user", "content": "hi"}],
                    "test-key",
                    model="openai/gpt-5.5",
                ):
                    tokens.append(token)
        assert tokens == ["token"]

    @pytest.mark.asyncio
    async def test_429_before_stream_raises_http_error(self):
        """429 on streaming endpoint should raise LLMRateLimitError."""
        import respx
        from app.services.llm_service import OPENROUTER_BASE_URL
        from app.services.exceptions import LLMRateLimitError

        async with httpx.AsyncClient() as client:
            service = LLMService(http_client=client)
            with respx.mock:
                respx.post(f"{OPENROUTER_BASE_URL}/chat/completions").mock(
                    return_value=httpx.Response(429, text="Rate limited")
                )
                with pytest.raises(LLMRateLimitError) as exc_info:
                    async for _ in service.stream_openrouter(
                        "sys",
                        [{"role": "user", "content": "hi"}],
                        "test-key",
                        model="openai/gpt-5.5",
                    ):
                        pass
                assert "OPENROUTER" in str(exc_info.value)


# --- TokenUsage parsing (Phase A2) ---


def test_parse_token_usage_full_block():
    usage = {
        "prompt_tokens": 100,
        "completion_tokens": 42,
        "prompt_tokens_details": {"cached_tokens": 64},
    }
    assert _parse_token_usage(usage) == TokenUsage(100, 42, 64)


def test_parse_token_usage_missing_usage():
    assert _parse_token_usage(None) is None
    assert _parse_token_usage("not a dict") is None


def test_parse_token_usage_missing_prompt_tokens_details():
    usage = {"prompt_tokens": 10, "completion_tokens": 20}
    assert _parse_token_usage(usage) == TokenUsage(10, 20, None)


def test_parse_token_usage_cached_tokens_absent_in_details():
    usage = {"prompt_tokens": 1, "completion_tokens": 2, "prompt_tokens_details": {}}
    assert _parse_token_usage(usage) == TokenUsage(1, 2, None)


# --- last_usage capture on non-streaming calls (Phase A2) ---


class TestLastUsage:
    @pytest.mark.asyncio
    async def test_success_sets_last_usage(self):
        """Successful call captures the usage block on self.last_usage."""
        import respx
        from app.services.llm_service import OPENROUTER_BASE_URL

        async with httpx.AsyncClient() as client:
            service = LLMService(http_client=client)
            with respx.mock:
                respx.post(f"{OPENROUTER_BASE_URL}/chat/completions").mock(
                    return_value=httpx.Response(
                        200,
                        json={
                            "choices": [{"message": {"content": "Hi"}}],
                            "usage": {
                                "prompt_tokens": 12,
                                "completion_tokens": 3,
                                "prompt_tokens_details": {"cached_tokens": 4},
                            },
                        },
                    )
                )
                result = await service.call_openrouter(
                    "sys", "user", "key", model="openai/gpt-5.5"
                )
        assert result == "Hi"
        assert service.last_usage == TokenUsage(12, 3, 4)

    @pytest.mark.asyncio
    async def test_opencode_success_sets_last_usage(self):
        """call_opencode passes no on_response yet still captures usage."""
        import respx
        from app.services.llm_service import OPENCODE_BASE_URL

        async with httpx.AsyncClient() as client:
            service = LLMService(http_client=client)
            with respx.mock:
                respx.post(f"{OPENCODE_BASE_URL}/chat/completions").mock(
                    return_value=httpx.Response(
                        200,
                        json={
                            "choices": [{"message": {"content": "Hi"}}],
                            "usage": {"prompt_tokens": 5, "completion_tokens": 6},
                        },
                    )
                )
                await service.call_opencode("sys", "user", "key")
        assert service.last_usage == TokenUsage(5, 6, None)

    @pytest.mark.asyncio
    async def test_missing_usage_block_leaves_last_usage_null(self):
        """No usage in the response body → last_usage stays None."""
        import respx
        from app.services.llm_service import OPENROUTER_BASE_URL

        async with httpx.AsyncClient() as client:
            service = LLMService(http_client=client)
            with respx.mock:
                respx.post(f"{OPENROUTER_BASE_URL}/chat/completions").mock(
                    return_value=httpx.Response(
                        200, json={"choices": [{"message": {"content": "Hi"}}]}
                    )
                )
                await service.call_openrouter(
                    "sys", "user", "key", model="openai/gpt-5.5"
                )
        assert service.last_usage is None

    @pytest.mark.asyncio
    async def test_failure_clears_stale_last_usage(self):
        """A failed call must not leave a previous call's usage behind."""
        import respx
        from app.services.llm_service import OPENROUTER_BASE_URL
        from app.services.exceptions import LLMRateLimitError

        async with httpx.AsyncClient() as client:
            service = LLMService(http_client=client)
            service.last_usage = TokenUsage(999, 999, None)  # stale from before
            with respx.mock:
                respx.post(f"{OPENROUTER_BASE_URL}/chat/completions").mock(
                    return_value=httpx.Response(429, text="Rate limited")
                )
                with pytest.raises(LLMRateLimitError):
                    await service.call_openrouter(
                        "sys", "user", "key", model="openai/gpt-5.5"
                    )
        assert service.last_usage is None


# --- Streaming usage capture (Phase A3) ---


class TestStreamUsage:
    @pytest.mark.asyncio
    async def test_payload_requests_include_usage(self):
        """Both stream payloads must carry stream_options.include_usage."""
        import respx
        from app.services.llm_service import (
            OPENCODE_BASE_URL,
            OPENROUTER_BASE_URL,
        )

        async with httpx.AsyncClient() as client:
            service = LLMService(http_client=client)
            sse_body = (
                'data: {"choices":[{"delta":{"content":"Hi"}}]}\n\ndata: [DONE]\n\n'
            )
            with respx.mock:
                for base in (OPENROUTER_BASE_URL, OPENCODE_BASE_URL):
                    respx.post(f"{base}/chat/completions").mock(
                        return_value=httpx.Response(
                            200,
                            text=sse_body,
                            headers={"content-type": "text/event-stream"},
                        )
                    )
                async for _ in service.stream_openrouter(
                    "sys",
                    [{"role": "user", "content": "hi"}],
                    "key",
                    model="openai/gpt-5.5",
                ):
                    pass
                async for _ in service.stream_opencode(
                    "sys", [{"role": "user", "content": "hi"}], "key"
                ):
                    pass
        for call in respx.calls:
            assert json.loads(call.request.content)["stream_options"] == {
                "include_usage": True
            }

    @pytest.mark.asyncio
    async def test_terminal_usage_chunk_captured(self):
        """Terminal usage chunk (empty choices) populates last_stream_usage."""
        import respx
        from app.services.llm_service import OPENROUTER_BASE_URL

        sse_body = (
            'data: {"choices":[{"delta":{"content":"Hello "}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"world"}}]}\n\n'
            'data: {"choices":[],"usage":{"prompt_tokens":11,"completion_tokens":7,'
            '"prompt_tokens_details":{"cached_tokens":5}}}\n\n'
            "data: [DONE]\n\n"
        )

        async with httpx.AsyncClient() as client:
            service = LLMService(http_client=client)
            with respx.mock:
                respx.post(f"{OPENROUTER_BASE_URL}/chat/completions").mock(
                    return_value=httpx.Response(
                        200,
                        text=sse_body,
                        headers={"content-type": "text/event-stream"},
                    )
                )
                tokens = [
                    token
                    async for token in service.stream_openrouter(
                        "sys",
                        [{"role": "user", "content": "hi"}],
                        "test-key",
                        model="openai/gpt-5.5",
                    )
                ]
        # Content stream is unchanged by the usage chunk.
        assert tokens == ["Hello ", "world"]
        assert service.last_stream_usage == TokenUsage(11, 7, 5)

    @pytest.mark.asyncio
    async def test_stream_without_usage_chunk_leaves_null(self):
        """Provider that omits usage → last_stream_usage stays None."""
        import respx
        from app.services.llm_service import OPENCODE_BASE_URL

        sse_body = 'data: {"choices":[{"delta":{"content":"Hi"}}]}\n\ndata: [DONE]\n\n'

        async with httpx.AsyncClient() as client:
            service = LLMService(http_client=client)
            with respx.mock:
                respx.post(f"{OPENCODE_BASE_URL}/chat/completions").mock(
                    return_value=httpx.Response(
                        200,
                        text=sse_body,
                        headers={"content-type": "text/event-stream"},
                    )
                )
                tokens = [
                    token
                    async for token in service.stream_opencode(
                        "sys", [{"role": "user", "content": "hi"}], "test-key"
                    )
                ]
        assert tokens == ["Hi"]
        assert service.last_stream_usage is None

    @pytest.mark.asyncio
    async def test_last_stream_usage_resets_between_streams(self):
        """A stale value from a previous stream must not survive a new one."""
        import respx
        from app.services.llm_service import OPENCODE_BASE_URL

        sse_body = 'data: {"choices":[{"delta":{"content":"Hi"}}]}\n\ndata: [DONE]\n\n'

        async with httpx.AsyncClient() as client:
            service = LLMService(http_client=client)
            service.last_stream_usage = TokenUsage(1, 2, None)  # stale
            with respx.mock:
                respx.post(f"{OPENCODE_BASE_URL}/chat/completions").mock(
                    return_value=httpx.Response(
                        200,
                        text=sse_body,
                        headers={"content-type": "text/event-stream"},
                    )
                )
                async for _ in service.stream_opencode(
                    "sys", [{"role": "user", "content": "hi"}], "test-key"
                ):
                    pass
        assert service.last_stream_usage is None
