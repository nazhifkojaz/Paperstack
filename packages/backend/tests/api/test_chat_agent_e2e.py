"""API-level e2e for the agentic chat harness (plan Task 8 case matrix).

Real FastAPI route → orchestrator → agent loop → tools against the seeded
test database. Only the provider boundary is faked: respx scripts the raw
OpenAI-compatible responses (tool rounds non-streaming, final answer as an
SSE stream), so payload building and parsing run for real. Embeddings go
through the real EmbeddingService against a scripted endpoint; retrieval hits
real pgvector over seeded chunks.

Case matrix (plan § Testing strategy):
 1. happy path — one search, cited answer
 2. multi-question on-topic — multiple searches
 3. fully off-topic — nudge → scoped redirect
 4. mixed intent — answered part + redirect
 5. step-budget exhaustion → close-out from gathered context
 6. tool failure mid-loop → error fed back, run completes
 7. provider failure pre-token → silent one-shot fallback (mode: oneshot)
 8. supports_tools=false model → straight one-shot (legacy wire shape)
 9. quota decremented once; one usage_events row per LLM step
 10. agent_steps persisted and re-served on history reload
 11. honest empty search (grounded, zero chunks) → streamed empty-context
     answer, NOT the off-topic scoped redirect
 12. intent gate on + below-threshold similarity → short-circuit before
     any LLM call, intent_gate step persisted
 13. intent gate on + on-topic similarity → gate passes, loop runs
 14. intent gate search failure → gate fails open, loop runs normally
"""

import json
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import respx
from httpx import Response
from sqlalchemy import select

from app.core.config import settings
from app.db.models import ChatMessage, PdfChunk, UsageEvent
from app.services.config_service import config_service
from tests.fixtures import create_test_pdf
from tests.helpers import TEST_EMBEDDING, make_resolve_result

OPENROUTER_CHAT = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_EMBED = "https://openrouter.ai/api/v1/embeddings"

TOOL_MODEL = "qwen/qwen3.7-plus"  # supports_tools=true in the fallback catalog
NO_TOOL_MODEL = "qwen/qwen3.6-plus"  # verified false


def _tool_round(call_id: str, name: str, arguments: dict) -> dict:
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": json.dumps(arguments),
                            },
                        }
                    ],
                }
            }
        ],
        "usage": {"prompt_tokens": 120, "completion_tokens": 20},
    }


def _text_round(text: str) -> dict:
    return {
        "choices": [{"message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 10},
    }


def _sse_response(tokens: list[str]) -> Response:
    parts = [
        "data: " + json.dumps({"choices": [{"delta": {"content": t}}]}) + "\n\n"
        for t in tokens
    ]
    parts.append("data: [DONE]\n\n")
    return Response(
        200,
        content="".join(parts).encode(),
        headers={"content-type": "text/event-stream"},
    )


class ProviderScript:
    """Routes the OpenAI-compatible endpoints; records every chat request."""

    def __init__(self, router: respx.MockRouter):
        self.non_stream_script: list[dict | Exception] = []
        self.final_tokens: list[str] = ["Grounded ", "answer [p.2]."]
        self.chat_calls: list[dict] = []
        self.fail_first_non_stream = False
        # Query embedding served for every embed request; tests may swap it
        # (e.g. negate it) to steer similarity-based paths.
        self.embedding: list = list(TEST_EMBEDDING)
        router.post(OPENROUTER_CHAT).side_effect = self._handle_chat
        router.post(OPENROUTER_EMBED).side_effect = self._handle_embed

    def _handle_embed(self, request) -> Response:
        return Response(
            200,
            json={"data": [{"index": 0, "embedding": self.embedding}]},
        )

    def _handle_chat(self, request) -> Response:
        body = json.loads(request.content)
        self.chat_calls.append(body)
        if body.get("stream"):
            return _sse_response(self.final_tokens)
        if self.fail_first_non_stream and len(self.chat_calls) == 1:
            return Response(500, text="provider exploded")
        if not self.non_stream_script:
            raise AssertionError("non-stream script exhausted")
        item = self.non_stream_script.pop(0)
        if isinstance(item, Exception):
            raise item
        return Response(200, json=item)

    def non_stream_requests(self) -> list[dict]:
        return [c for c in self.chat_calls if not c.get("stream")]


@pytest.fixture(autouse=True)
def _reset_rate_limit_storage():
    """The whole suite shares one in-memory limiter; ten rapid conversation
    creations here can trip the 30/minute chat limit mid-run otherwise."""
    from app.middleware.rate_limit import limiter

    limiter.limiter.storage.reset()
    yield


@pytest.fixture
def provider():
    with respx.mock(assert_all_called=False) as router:
        yield ProviderScript(router)


@pytest.fixture
def agent_env(monkeypatch):
    """Agent harness on, reranker off, deterministic fallback catalog.

    The embedding service runs for real (against the scripted endpoint), so
    it needs a non-null app key — conftest clears them globally.
    """
    monkeypatch.setattr(settings, "AGENT_CHAT_ENABLED", True)
    monkeypatch.setattr(settings, "RERANKER_MODEL", None)
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "test-embedding-key")
    config_service.reset()


def _setup_http_clients():
    from tests.helpers import (
        override_get_embedding_http_client,
        override_get_llm_http_client,
        init_http_clients,
    )

    init_http_clients()
    from app.api import deps

    deps.get_llm_http_client = override_get_llm_http_client
    deps.get_embedding_http_client = override_get_embedding_http_client


def _indexing_patch():
    mock_indexing = MagicMock()
    mock_indexing.get_or_create_status = AsyncMock(
        return_value=MagicMock(status="indexed")
    )
    mock_indexing.ensure_indexed = AsyncMock(return_value=MagicMock(status="indexed"))
    return patch(
        "app.services.chat_orchestrator.get_indexing_service",
        return_value=mock_indexing,
    )


def _resolve_patch(model: str = TOOL_MODEL):
    resolver = AsyncMock()
    resolver.return_value = make_resolve_result(
        provider="openrouter",
        api_key="fake-key",
        model=model,
        is_in_house=True,
    )
    return (
        patch(
            "app.api.routes.chat.resolve_api_key_with_quota",
            resolver,
        ),
        resolver,
    )


async def _make_pdf_conversation(client, auth_headers, db_session, test_user):
    pdf = await create_test_pdf(db_session, user_id=test_user.id, title="E2E Paper")
    db_session.add_all(
        [
            PdfChunk(
                pdf_id=pdf.id,
                user_id=test_user.id,
                chunk_index=0,
                page_number=1,
                end_page_number=1,
                content="introductory remarks about transformers",
                embedding=TEST_EMBEDDING,
                chunk_type="paragraph",
            ),
            PdfChunk(
                pdf_id=pdf.id,
                user_id=test_user.id,
                chunk_index=1,
                page_number=2,
                end_page_number=2,
                content="the retrieval pipeline uses hybrid search over dense vectors",
                section_title="Methods",
                embedding=TEST_EMBEDDING,
                chunk_type="paragraph",
            ),
            PdfChunk(
                pdf_id=pdf.id,
                user_id=test_user.id,
                chunk_index=2,
                page_number=3,
                end_page_number=3,
                content="experiments run on the GLUE benchmark dataset",
                section_title="Results",
                embedding=TEST_EMBEDDING,
                chunk_type="paragraph",
            ),
        ]
    )
    await db_session.commit()

    conv_resp = await client.post(
        "/v1/chat/conversations",
        json={"pdf_id": str(pdf.id)},
        headers=auth_headers,
    )
    return pdf, uuid.UUID(conv_resp.json()["id"])


async def _stream(client, auth_headers, conv_id: uuid.UUID, content: str) -> list[dict]:
    response = await client.post(
        f"/v1/chat/conversations/{conv_id}/stream",
        json={"content": content},
        headers=auth_headers,
    )
    assert response.status_code == 200
    events = []
    for part in response.text.split("\n\n"):
        part = part.strip()
        if part.startswith("data: "):
            events.append(json.loads(part[6:]))
    return events


def _done(events: list[dict]) -> dict:
    matches = [e for e in events if e.get("done")]
    assert len(matches) == 1, events
    return matches[0]


@pytest.mark.asyncio
class TestAgentChatE2E:
    async def test_01_happy_path_single_search_cited_answer(
        self, client, auth_headers, db_session, test_user, agent_env, provider
    ):
        _setup_http_clients()
        _, conv_id = await _make_pdf_conversation(
            client, auth_headers, db_session, test_user
        )
        provider.non_stream_script = [
            _tool_round("call-1", "search_paper", {"query": "hybrid search retrieval"}),
            _text_round("Found the retrieval section."),
        ]
        provider.final_tokens = ["The pipeline ", "uses hybrid search [p.2]."]

        resolve_patch, _resolver = _resolve_patch()
        with resolve_patch, _indexing_patch():
            events = await _stream(
                client, auth_headers, conv_id, "How does retrieval work?"
            )

        # Two planning rounds (search + finalize), then the streamed reply.
        assert len(provider.non_stream_requests()) == 2
        sent_tools = provider.non_stream_requests()[0]["tools"]
        assert {t["function"]["name"] for t in sent_tools} == {
            "search_paper",
            "search_collection",
            "read_pages",
            "get_paper_metadata",
            "list_collection_papers",
        }

        steps = [e["step"] for e in events if e.get("type") == "step"]
        assert [(s["kind"], s.get("status")) for s in steps] == [
            ("tool_call", "running"),
            ("tool_result", "ok"),
        ]
        assert steps[1]["summary"].startswith("3 chunks")

        # Legacy keys still ride along for the old frontend.
        assert any(e.get("token") == "The pipeline " for e in events)
        done = _done(events)
        assert done["mode"] == "agent"
        assert done["agent_steps"] == steps
        assert done["context_chunks"][0]["chunk_id"]
        assert done["context_chunks"][0]["snippet"].startswith("the retrieval pipeline")

        result = await db_session.execute(
            select(ChatMessage)
            .where(ChatMessage.conversation_id == conv_id)
            .order_by(ChatMessage.created_at.asc())
        )
        messages = result.scalars().all()
        assert [m.role for m in messages] == ["user", "assistant"]
        assert messages[1].content == "The pipeline uses hybrid search [p.2]."
        assert messages[1].agent_steps == steps
        assert messages[1].context_chunks[0]["chunk_id"]

    async def test_02_multi_question_runs_multiple_searches(
        self, client, auth_headers, db_session, test_user, agent_env, provider
    ):
        _setup_http_clients()
        _, conv_id = await _make_pdf_conversation(
            client, auth_headers, db_session, test_user
        )
        provider.non_stream_script = [
            _tool_round("call-1", "search_paper", {"query": "retrieval method"}),
            _tool_round("call-2", "search_paper", {"query": "benchmark dataset"}),
            _text_round("Both parts grounded."),
        ]
        provider.final_tokens = ["Hybrid retrieval [p.2]; GLUE dataset [p.3]."]

        resolve_patch, _ = _resolve_patch()
        with resolve_patch, _indexing_patch():
            events = await _stream(
                client,
                auth_headers,
                conv_id,
                "What retrieval does it use, and what dataset?",
            )

        steps = [e["step"] for e in events if e.get("type") == "step"]
        tool_results = [s for s in steps if s["kind"] == "tool_result"]
        assert len(tool_results) == 2
        done = _done(events)
        chunk_ids = {c["chunk_id"] for c in done["context_chunks"]}
        assert len(chunk_ids) >= 2  # both parts contributed grounded chunks

    async def test_03_off_topic_gets_nudge_then_scoped_redirect(
        self, client, auth_headers, db_session, test_user, agent_env, provider
    ):
        _setup_http_clients()
        _, conv_id = await _make_pdf_conversation(
            client, auth_headers, db_session, test_user
        )
        provider.non_stream_script = [
            _text_round("This looks off topic."),
            _text_round("Still off topic."),
        ]

        resolve_patch, _ = _resolve_patch()
        with resolve_patch, _indexing_patch():
            events = await _stream(
                client, auth_headers, conv_id, "How do I center a div in CSS?"
            )

        steps = [e["step"] for e in events if e.get("type") == "step"]
        kinds = [s["kind"] for s in steps]
        assert "grounding_nudge" in kinds
        # No tool was ever executed.
        assert "tool_result" not in kinds

        done = _done(events)
        assert done["mode"] == "agent"
        assert done["context_chunks"] == []
        tokens = "".join(e["token"] for e in events if e.get("token"))
        # Canned redirect: no invented CSS knowledge.
        assert tokens.startswith('I\'m tuned to the paper "E2E Paper"')
        assert "methods" in tokens

        result = await db_session.execute(
            select(ChatMessage)
            .where(ChatMessage.conversation_id == conv_id)
            .order_by(ChatMessage.created_at.asc())
        )
        messages = result.scalars().all()
        assert messages[-1].content == tokens
        assert messages[-1].context_chunks == []

    async def test_04_mixed_intent_answers_on_topic_redirects_rest(
        self, client, auth_headers, db_session, test_user, agent_env, provider
    ):
        _setup_http_clients()
        _, conv_id = await _make_pdf_conversation(
            client, auth_headers, db_session, test_user
        )
        provider.non_stream_script = [
            _tool_round("call-1", "search_paper", {"query": "hybrid search"})
        ]
        provider.final_tokens = [
            "Retrieval is hybrid [p.2]. Centering a div is outside this paper."
        ]

        resolve_patch, _ = _resolve_patch()
        with resolve_patch, _indexing_patch():
            events = await _stream(
                client,
                auth_headers,
                conv_id,
                "Summarize the retrieval approach — and how do I center a div?",
            )

        done = _done(events)
        assert done["context_chunks"]  # on-topic part is grounded+cited
        tokens = "".join(e["token"] for e in events if e.get("token"))
        assert "[p.2]" in tokens
        assert "outside this paper" in tokens

    async def test_05_budget_exhaustion_still_answers(
        self,
        client,
        auth_headers,
        db_session,
        test_user,
        agent_env,
        provider,
        monkeypatch,
    ):
        _setup_http_clients()
        _, conv_id = await _make_pdf_conversation(
            client, auth_headers, db_session, test_user
        )
        monkeypatch.setattr(settings, "AGENT_MAX_STEPS", 2)
        provider.non_stream_script = [
            _tool_round(f"call-{i}", "search_paper", {"query": f"topic {i}"})
            for i in range(5)
        ]
        provider.final_tokens = ["Best effort ", "answer [p.2]."]

        resolve_patch, _ = _resolve_patch()
        with resolve_patch, _indexing_patch():
            events = await _stream(client, auth_headers, conv_id, "Tell me everything.")

        # Exactly max_steps planning calls happened despite the longer script.
        assert len(provider.non_stream_requests()) == 2
        steps = [e["step"] for e in events if e.get("type") == "step"]
        assert steps[-1]["kind"] == "budget_exhausted"
        assert "budget (2)" in steps[-1]["summary"]
        done = _done(events)
        assert done["context_chunks"]  # close-out over gathered chunks
        assert any(e.get("token") for e in events)

    async def test_06_tool_failure_is_fed_back_and_run_completes(
        self, client, auth_headers, db_session, test_user, agent_env, provider
    ):
        _setup_http_clients()
        _, conv_id = await _make_pdf_conversation(
            client, auth_headers, db_session, test_user
        )
        provider.non_stream_script = [
            _tool_round("call-1", "read_pages", {"page_start": 999}),
            _tool_round("call-2", "search_paper", {"query": "hybrid search retrieval"}),
            _text_round("Recovered with a fresh search."),
        ]
        provider.final_tokens = ["Recovered ", "answer [p.2]."]

        resolve_patch, _ = _resolve_patch()
        with resolve_patch, _indexing_patch():
            events = await _stream(
                client, auth_headers, conv_id, "Read page 999 then search."
            )

        steps = [e["step"] for e in events if e.get("type") == "step"]
        results = [s for s in steps if s["kind"] == "tool_result"]
        assert results[0]["status"] == "error"
        assert results[1]["status"] == "ok"
        # The error reached the model as a tool message it could recover from.
        second_request = provider.non_stream_requests()[1]["messages"]
        assert second_request[-1]["role"] == "tool"
        assert "no indexed text" in second_request[-1]["content"]
        done = _done(events)
        assert done["mode"] == "agent"
        assert done["context_chunks"]

    async def test_07_provider_failure_before_first_token_falls_back_to_oneshot(
        self, client, auth_headers, db_session, test_user, agent_env, provider
    ):
        _setup_http_clients()
        _, conv_id = await _make_pdf_conversation(
            client, auth_headers, db_session, test_user
        )
        provider.fail_first_non_stream = True
        provider.final_tokens = ["Classic ", "pipeline answer [p.2]."]

        resolve_patch, _ = _resolve_patch()
        with resolve_patch, _indexing_patch():
            events = await _stream(client, auth_headers, conv_id, "What is this about?")

        done = _done(events)
        # Silent rescue onto the one-shot pipeline, badged for the UI.
        assert done["mode"] == "oneshot"
        assert "agent_steps" not in done
        assert not [e for e in events if e.get("type") == "step"]
        assert any(e.get("token") == "Classic " for e in events)

        result = await db_session.execute(
            select(ChatMessage)
            .where(ChatMessage.conversation_id == conv_id)
            .order_by(ChatMessage.created_at.asc())
        )
        messages = result.scalars().all()
        assert messages[-1].content == "Classic pipeline answer [p.2]."
        assert messages[-1].agent_steps is None

    async def test_08_no_tool_model_goes_straight_one_shot(
        self, client, auth_headers, db_session, test_user, agent_env, provider
    ):
        _setup_http_clients()
        _, conv_id = await _make_pdf_conversation(
            client, auth_headers, db_session, test_user
        )
        provider.final_tokens = ["Plain ", "one-shot answer."]

        resolve_patch, _ = _resolve_patch(model=NO_TOOL_MODEL)
        with resolve_patch, _indexing_patch():
            events = await _stream(client, auth_headers, conv_id, "What is this?")

        # Never entered the agent loop: no tool schemas ever went upstream,
        # no typed step events, and the done event keeps its legacy shape.
        assert provider.chat_calls
        assert all("tools" not in c for c in provider.chat_calls)
        assert not [e for e in events if e.get("type") == "step"]
        done = _done(events)
        assert "mode" not in done
        assert "agent_steps" not in done

    async def test_09_quota_once_and_usage_row_per_llm_step(
        self, client, auth_headers, db_session, test_user, agent_env, provider
    ):
        _setup_http_clients()
        _, conv_id = await _make_pdf_conversation(
            client, auth_headers, db_session, test_user
        )
        provider.non_stream_script = [
            _tool_round("call-1", "search_paper", {"query": "hybrid search retrieval"}),
            _text_round("Found it."),
        ]
        provider.final_tokens = ["Answer [p.2]."]

        resolve_patch, resolver = _resolve_patch()
        with resolve_patch, _indexing_patch():
            events = await _stream(
                client, auth_headers, conv_id, "How does it retrieve?"
            )

        # 1 user message = 1 quota decrement (the unchanged call site).
        assert resolver.await_count == 1

        rows = (
            (
                await db_session.execute(
                    select(UsageEvent).where(
                        UsageEvent.user_id == test_user.id,
                        UsageEvent.feature == "chat",
                    )
                )
            )
            .scalars()
            .all()
        )
        # One row per loop LLM call (search round + finalize round) + one for
        # the streamed reply.
        assert len(rows) == 3
        assert all(r.provider == "openrouter" for r in rows)
        assert all(r.model == TOOL_MODEL for r in rows)
        step_rows = [r for r in rows if r.output_tokens == 20]
        assert len(step_rows) == 1
        _ = _done(events)

    async def test_10_agent_steps_persisted_and_re_served_on_reload(
        self, client, auth_headers, db_session, test_user, agent_env, provider
    ):
        _setup_http_clients()
        _, conv_id = await _make_pdf_conversation(
            client, auth_headers, db_session, test_user
        )
        provider.non_stream_script = [
            _tool_round("call-1", "search_paper", {"query": "hybrid search retrieval"}),
            _text_round("Found the retrieval section."),
        ]

        resolve_patch, _ = _resolve_patch()
        with resolve_patch, _indexing_patch():
            events = await _stream(
                client, auth_headers, conv_id, "How does it retrieve?"
            )
            live_steps = [e["step"] for e in events if e.get("type") == "step"]
            done = _done(events)

            history_resp = await client.get(
                f"/v1/chat/conversations/{conv_id}/messages",
                headers=auth_headers,
            )

        assert history_resp.status_code == 200
        messages = history_resp.json()
        assistant = [m for m in messages if m["role"] == "assistant"][0]
        assert assistant["agent_steps"] == done["agent_steps"] == live_steps
        assert [s["kind"] for s in assistant["agent_steps"]] == [
            "tool_call",
            "tool_result",
        ]

    async def test_11_honest_empty_search_streams_not_covered_answer(
        self, client, auth_headers, db_session, test_user, agent_env, provider
    ):
        """Grounded-but-empty: the model searched, found nothing, and gets to
        say so — instead of the misleading off-topic redirect."""
        _setup_http_clients()
        pdf = await create_test_pdf(
            db_session, user_id=test_user.id, title="Chunkless Paper"
        )
        await db_session.commit()
        conv_resp = await client.post(
            "/v1/chat/conversations",
            json={"pdf_id": str(pdf.id)},
            headers=auth_headers,
        )
        conv_id = uuid.UUID(conv_resp.json()["id"])
        provider.non_stream_script = [
            _tool_round("call-1", "search_paper", {"query": "quantum computing"}),
            _text_round("Nothing in this paper about that."),
        ]
        provider.final_tokens = ["This paper ", "doesn't cover that topic."]

        resolve_patch, _ = _resolve_patch()
        with resolve_patch, _indexing_patch():
            events = await _stream(
                client, auth_headers, conv_id, "Does it discuss quantum computing?"
            )

        steps = [e["step"] for e in events if e.get("type") == "step"]
        assert [(s["kind"], s.get("status")) for s in steps] == [
            ("tool_call", "running"),
            ("tool_result", "ok"),
        ]
        assert steps[1]["summary"] == "0 chunks"  # the search ran, honestly empty

        done = _done(events)
        assert done["mode"] == "agent"
        assert done["context_chunks"] == []
        tokens = "".join(e["token"] for e in events if e.get("token"))
        assert tokens == "This paper doesn't cover that topic."
        assert not tokens.startswith("I'm tuned to")

        result = await db_session.execute(
            select(ChatMessage)
            .where(ChatMessage.conversation_id == conv_id)
            .order_by(ChatMessage.created_at.asc())
        )
        messages = result.scalars().all()
        assert messages[-1].content == tokens
        assert messages[-1].agent_steps == steps
        assert messages[-1].context_chunks == []

    async def test_12_intent_gate_short_circuits_before_any_llm_call(
        self,
        client,
        auth_headers,
        db_session,
        test_user,
        agent_env,
        provider,
        monkeypatch,
    ):
        _setup_http_clients()
        _, conv_id = await _make_pdf_conversation(
            client, auth_headers, db_session, test_user
        )
        monkeypatch.setattr(settings, "AGENT_INTENT_GATE_ENABLED", True)
        monkeypatch.setattr(settings, "AGENT_INTENT_GATE_MIN_SIMILARITY", 0.5)
        # Negated query vector → max similarity ≈ −1, far below threshold.
        provider.embedding = [-x for x in TEST_EMBEDDING]

        resolve_patch, _ = _resolve_patch()
        with resolve_patch, _indexing_patch():
            events = await _stream(
                client, auth_headers, conv_id, "How do I center a div in CSS?"
            )

        # Zero LLM calls: the short-circuit is LLM-free by design.
        assert provider.chat_calls == []
        done = _done(events)
        assert done["mode"] == "agent"
        assert done["context_chunks"] == []
        assert done["agent_steps"][0]["kind"] == "intent_gate"
        tokens = "".join(e["token"] for e in events if e.get("token"))
        assert tokens.startswith('I\'m tuned to the paper "E2E Paper"')

        result = await db_session.execute(
            select(ChatMessage)
            .where(ChatMessage.conversation_id == conv_id)
            .order_by(ChatMessage.created_at.asc())
        )
        messages = result.scalars().all()
        assert messages[-1].content == tokens
        assert messages[-1].agent_steps[0]["kind"] == "intent_gate"

    async def test_13_intent_gate_passes_on_topic_messages_through(
        self,
        client,
        auth_headers,
        db_session,
        test_user,
        agent_env,
        provider,
        monkeypatch,
    ):
        _setup_http_clients()
        _, conv_id = await _make_pdf_conversation(
            client, auth_headers, db_session, test_user
        )
        monkeypatch.setattr(settings, "AGENT_INTENT_GATE_ENABLED", True)
        # Default threshold; identical embeddings → similarity ≈ 1 passes.
        provider.non_stream_script = [
            _tool_round("call-1", "search_paper", {"query": "hybrid search retrieval"}),
            _text_round("Found it."),
        ]
        provider.final_tokens = ["Grounded ", "answer [p.2]."]

        resolve_patch, _ = _resolve_patch()
        with resolve_patch, _indexing_patch():
            events = await _stream(
                client, auth_headers, conv_id, "How does retrieval work?"
            )

        # The gate let the loop run: normal two-round planning + streamed reply.
        assert len(provider.non_stream_requests()) == 2
        done = _done(events)
        assert done["mode"] == "agent"
        assert done["context_chunks"]
        kinds = [s["kind"] for s in done["agent_steps"]]
        assert kinds == ["tool_call", "tool_result"]
        assert "intent_gate" not in kinds

    async def test_14_intent_gate_failure_fails_open(
        self,
        client,
        auth_headers,
        db_session,
        test_user,
        agent_env,
        provider,
        monkeypatch,
    ):
        _setup_http_clients()
        _, conv_id = await _make_pdf_conversation(
            client, auth_headers, db_session, test_user
        )
        monkeypatch.setattr(settings, "AGENT_INTENT_GATE_ENABLED", True)

        # The gate's similarity search explodes (it is the only search_pdf
        # caller without query_text); the tool's searches keep working.
        import app.services.chat_orchestrator as orchestrator_module

        real_search = orchestrator_module.vector_search_service.search_pdf

        async def _gate_only_failure(*args, **kwargs):
            if kwargs.get("query_text") is None:
                raise RuntimeError("simulated gate search failure")
            return await real_search(*args, **kwargs)

        provider.non_stream_script = [
            _tool_round("call-1", "search_paper", {"query": "hybrid search retrieval"}),
            _text_round("Found it."),
        ]
        provider.final_tokens = ["Grounded ", "anyway [p.2]."]

        resolve_patch, _ = _resolve_patch()
        with (
            resolve_patch,
            _indexing_patch(),
            patch.object(
                orchestrator_module.vector_search_service,
                "search_pdf",
                _gate_only_failure,
            ),
        ):
            events = await _stream(
                client, auth_headers, conv_id, "How does retrieval work?"
            )

        assert len(provider.non_stream_requests()) == 2
        done = _done(events)
        assert done["mode"] == "agent"
        assert done["context_chunks"]
