"""Opt-in live e2e for the agent harness (plan Task 8, tier 3).

Runs against real providers — never CI, never default runs:

    PAPERSTACK_LIVE_E2E=1 uv run pytest tests/live -m live

Optional env:
    PAPERSTACK_LIVE_PROVIDER  opencode | openrouter   (default opencode)
    PAPERSTACK_LIVE_MODEL     model id override       (default per provider)

Asserts, per plan § Testing strategy: tool calls actually happen against a
real model, the answer cites real pages of the seeded fixture, and the step
count stays under the cap. The smoke probe from scripts/smoke_tool_calling.py
is reused for the raw capability check.
"""

import sys
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.db.models import ChatConversation, ChatMessage, PdfChunk
from app.services.chat_orchestrator import AgentScope, ChatOrchestrator
from app.services.embedding_service import EmbeddingService
from app.services.llm_service import LLMService

# scripts/ is not a package; make scripts.smoke_tool_calling importable.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.smoke_tool_calling import (
    OPENROUTER_BASE_URL,
    probe_model,
    probe_opencode,
)  # noqa: E402

PAGE_TEXTS = [
    # Small public-domain-flavoured fixture text about information retrieval.
    (
        "Chapter 1. Vector search ranks documents by cosine similarity between "
        "query and document embeddings. Dense retrieval complements sparse "
        "lexical matching such as BM25."
    ),
    (
        "Chapter 2. Hybrid retrieval fuses semantic and keyword scores. A "
        "cross-encoder reranker reorders the candidate pool before truncation "
        "to the final top-k context."
    ),
    (
        "Chapter 3. Evaluation on the GLUE benchmark shows hybrid search "
        "beats either signal alone. We report nDCG@10 across all datasets."
    ),
]


@pytest.mark.live
class TestLiveToolCalling:
    async def test_model_supports_tools(self, live_provider, live_model, live_api_key):
        """Task 0's probe: the chosen model completes the two-round loop.

        OpenCode models go through the app's own format layer, so a model
        served over Messages or Responses is probed in that format.
        """
        async with httpx.AsyncClient(timeout=90.0) as client:
            if live_provider == "opencode":
                ok, detail = await probe_opencode(client, live_api_key, live_model)
            else:
                ok, detail = await probe_model(
                    client,
                    base_url=OPENROUTER_BASE_URL,
                    api_key=live_api_key,
                    model=live_model,
                    provider_name=live_provider,
                )
        assert ok, detail


@pytest.mark.live
class TestLiveAgentRun:
    async def test_full_agent_run_cites_real_pages(
        self,
        db_session,
        test_user,
        live_provider,
        live_model,
        live_api_key,
    ):
        embedding_service = EmbeddingService()
        vectors = await embedding_service.embed_texts(PAGE_TEXTS)
        pdf = await _seed_pdf(db_session, test_user.id, vectors)
        conversation = ChatConversation(user_id=test_user.id, pdf_id=pdf.id)
        db_session.add(conversation)
        await db_session.flush()
        await db_session.commit()

        llm_service = LLMService(http_client=httpx.AsyncClient(timeout=120.0))
        orchestrator = ChatOrchestrator(
            embedding_service=embedding_service,
            llm_service=llm_service,
        )
        scope = AgentScope(
            scope_type="single_pdf",
            scope_label=f'the paper "{pdf.title}"',
            pdf_row=pdf,
        )

        events = []
        try:
            async for event in orchestrator.stream_agent_reply(
                query="How does the paper evaluate its retrieval approach?",
                history=[],
                conversation_id=conversation.id,
                pdf_id=pdf.id,
                collection_id=None,
                user=test_user,
                db=db_session,
                provider=live_provider,
                api_key=live_api_key,
                model=live_model,
                scope=scope,
            ):
                events.append(event)
        finally:
            await llm_service._client.aclose()

        steps = [e["step"] for e in events if e.get("type") == "step"]
        tool_results = [s for s in steps if s.get("kind") == "tool_result"]
        assert tool_results, "agent made no tool calls against the live model"
        assert any(s["status"] == "ok" for s in tool_results), steps
        # Rounds are capped by AGENT_MAX_STEPS; one round may carry several
        # parallel tool calls, so bound the round index, not the record count.
        assert max(s["n"] for s in steps) <= settings.AGENT_MAX_STEPS

        done = [e for e in events if e.get("done")]
        assert done, "no done event"
        reply = "".join(e.get("token", "") for e in events)
        assert reply.strip()
        assert "[p." in reply, f"answer does not cite pages: {reply[:200]!r}"

        result = await db_session.execute(
            select(ChatMessage).where(ChatMessage.role == "assistant")
        )
        assistant_rows = result.scalars().all()
        assert assistant_rows, "assistant message not persisted"

        # Sanity: the union chunks really exist in this database.
        chunk_rows = (await db_session.execute(select(PdfChunk))).scalars().all()
        assert {c.page_number for c in chunk_rows} == {1, 2, 3}


async def _seed_pdf(db_session, user_id, vectors):
    from app.db.models import Pdf

    pdf = Pdf(
        user_id=user_id,
        title="Hybrid Retrieval Notes",
        filename="hybrid-retrieval-notes.pdf",
        github_sha="live-fixture",
        page_count=len(PAGE_TEXTS),
    )
    db_session.add(pdf)
    await db_session.flush()
    for index, (content, vector) in enumerate(zip(PAGE_TEXTS, vectors)):
        db_session.add(
            PdfChunk(
                pdf_id=pdf.id,
                user_id=user_id,
                chunk_index=index,
                page_number=index + 1,
                end_page_number=index + 1,
                content=content,
                section_title=f"Chapter {index + 1}",
                section_level=1,
                embedding=vector,
                chunk_type="paragraph",
            )
        )
    await db_session.flush()
    return pdf
