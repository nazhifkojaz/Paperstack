"""Usage-event wiring tests (Phase B of the admin usage dashboard).

One test per recording site: exactly one usage_events row with the right
feature / key_mode / tokens, error paths recording status='error' with null
tokens, and telemetry never breaking its caller. The LLM layer is mocked at
the service boundary exactly like the existing suites.
"""

import uuid

import pytest
from sqlalchemy import select
from unittest.mock import AsyncMock, MagicMock

from app.db.models import Pdf, PdfSummary, Collection, CollectionInsight
from app.services.chat_orchestrator import ChatOrchestrator
from app.services.explain_service import ExplainService
from app.services import insight_service, summary_service
from app.services.exceptions import LLMProviderError, LLMRateLimitError
from app.services.llm_service import TokenUsage


class _FakeSessionCtx:
    """Async context manager yielding the shared test session (never closes)."""

    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *_):
        return False


def _usage_events_added(mock_db):
    return [
        call.args[0]
        for call in mock_db.add.call_args_list
        if "UsageEvent" in type(call.args[0]).__name__
    ]


# ---------------------------------------------------------------------------
# B1 — chat (ChatOrchestrator.stream_and_save)
# ---------------------------------------------------------------------------


class TestChatWiring:
    def _orchestrator(self, llm):
        chat = MagicMock()
        return ChatOrchestrator(llm_service=llm, chat_service=chat)

    async def test_success_records_one_ok_event(self):
        llm = MagicMock()
        llm.last_stream_usage = TokenUsage(input_tokens=10, output_tokens=20)
        llm.last_model = "openrouter/x"
        orchestrator = self._orchestrator(llm)

        async def mock_stream(*args, **kwargs):
            yield "Hello"

        orchestrator._chat_service.stream_reply = mock_stream
        db = MagicMock()
        db.commit = AsyncMock()

        events = [
            e
            async for e in orchestrator.stream_and_save(
                system_prompt="s",
                messages=[{"role": "user", "content": "hi"}],
                provider="openrouter",
                api_key="k",
                model=None,
                conversation_id=uuid.uuid4(),
                context_chunks_payload=[],
                db=db,
                user_id=uuid.uuid4(),
                key_mode="byok",
            )
        ]

        assert events[-1]["done"] is True
        recorded = _usage_events_added(db)
        assert len(recorded) == 1
        row = recorded[0]
        assert row.feature == "chat"
        assert row.key_mode == "byok"
        assert row.status == "ok"
        assert row.model == "openrouter/x"
        assert row.input_tokens == 10
        assert row.output_tokens == 20
        assert row.latency_ms is not None
        # ok event rides the assistant-message commit — no extra commit.
        assert db.commit.await_count == 1

    async def test_alias_is_recorded_alongside_the_upstream_model(self):
        """A branded call records both halves; the mock LLM service must not
        leak a MagicMock into either column."""
        llm = MagicMock()
        llm.last_stream_usage = TokenUsage(input_tokens=1, output_tokens=2)
        llm.last_model = "glm-5.3"
        llm.last_model_alias = "paper-smart"
        orchestrator = self._orchestrator(llm)

        async def mock_stream(*args, **kwargs):
            yield "Hello"

        orchestrator._chat_service.stream_reply = mock_stream
        db = MagicMock()
        db.commit = AsyncMock()

        [
            e
            async for e in orchestrator.stream_and_save(
                system_prompt="s",
                messages=[{"role": "user", "content": "hi"}],
                provider="opencode",
                api_key="k",
                model="paper-smart",
                conversation_id=uuid.uuid4(),
                context_chunks_payload=[],
                db=db,
                user_id=uuid.uuid4(),
                key_mode="app",
            )
        ]

        row = _usage_events_added(db)[0]
        assert row.model == "glm-5.3"
        assert row.model_alias == "paper-smart"

    async def test_rate_limit_records_error_event(self):
        llm = MagicMock()
        llm.last_stream_usage = None
        orchestrator = self._orchestrator(llm)

        async def mock_stream(*args, **kwargs):
            raise LLMRateLimitError("openrouter")
            yield  # pragma: no cover

        orchestrator._chat_service.stream_reply = mock_stream
        db = MagicMock()
        db.commit = AsyncMock()

        events = [
            e
            async for e in orchestrator.stream_and_save(
                system_prompt="s",
                messages=[],
                provider="openrouter",
                api_key="k",
                model="openrouter/x",
                conversation_id=uuid.uuid4(),
                context_chunks_payload=[],
                db=db,
                user_id=uuid.uuid4(),
                key_mode="app",
            )
        ]

        assert events[0]["code"] == "rate_limited"
        recorded = _usage_events_added(db)
        assert len(recorded) == 1
        row = recorded[0]
        assert row.status == "error"
        assert row.feature == "chat"
        assert row.key_mode == "app"
        assert row.input_tokens is None
        assert row.output_tokens is None
        # Error path has no message commit, so the event gets its own.
        assert db.commit.await_count == 1

    async def test_mid_stream_failure_after_tokens_records_ok(self):
        """Accepted v1 limitation: partial-token failures stay ok."""
        llm = MagicMock()
        llm.last_stream_usage = None
        orchestrator = self._orchestrator(llm)

        async def mock_stream(*args, **kwargs):
            yield "partial"
            raise RuntimeError("connection reset")

        orchestrator._chat_service.stream_reply = mock_stream
        db = MagicMock()
        db.commit = AsyncMock()

        events = [
            e
            async for e in orchestrator.stream_and_save(
                system_prompt="s",
                messages=[],
                provider="opencode",
                api_key="k",
                model=None,
                conversation_id=uuid.uuid4(),
                context_chunks_payload=[],
                db=db,
                user_id=uuid.uuid4(),
                key_mode="app",
            )
        ]

        assert events[0] == {"token": "partial"}
        assert events[1]["code"] == "stream_error"
        recorded = _usage_events_added(db)
        assert len(recorded) == 1
        assert recorded[0].status == "ok"
        assert recorded[0].input_tokens is None

    async def test_no_telemetry_context_records_nothing(self):
        """Legacy callers (tests) that omit user_id/key_mode record no events."""
        llm = MagicMock()
        orchestrator = self._orchestrator(llm)

        async def mock_stream(*args, **kwargs):
            yield "Hello"

        orchestrator._chat_service.stream_reply = mock_stream
        db = MagicMock()
        db.commit = AsyncMock()

        async for _ in orchestrator.stream_and_save(
            system_prompt="s",
            messages=[],
            provider="openrouter",
            api_key="k",
            model=None,
            conversation_id=uuid.uuid4(),
            context_chunks_payload=[],
            db=db,
        ):
            pass

        assert _usage_events_added(db) == []

    async def test_recording_failure_never_breaks_the_stream(self, monkeypatch):
        from app.services import chat_orchestrator

        monkeypatch.setattr(
            chat_orchestrator,
            "record_usage_event",
            AsyncMock(side_effect=RuntimeError("telemetry bug")),
        )
        llm = MagicMock()
        orchestrator = self._orchestrator(llm)

        async def mock_stream(*args, **kwargs):
            yield "Hello"

        orchestrator._chat_service.stream_reply = mock_stream
        db = MagicMock()
        db.commit = AsyncMock()

        events = [
            e
            async for e in orchestrator.stream_and_save(
                system_prompt="s",
                messages=[],
                provider="openrouter",
                api_key="k",
                model=None,
                conversation_id=uuid.uuid4(),
                context_chunks_payload=[],
                db=db,
                user_id=uuid.uuid4(),
                key_mode="app",
            )
        ]

        assert events[-1]["done"] is True


# ---------------------------------------------------------------------------
# B2 — explain / paraphrase (ExplainService)
# ---------------------------------------------------------------------------


class TestExplainWiring:
    def _service(self):
        llm = MagicMock()
        llm.call_llm = AsyncMock(return_value="an explanation")
        llm.last_usage = TokenUsage(input_tokens=5, output_tokens=7, cached_tokens=2)
        llm.last_model = "openrouter/x"
        embedding = MagicMock()
        embedding.embed_query = AsyncMock(return_value=[0.1] * 8)
        chat = MagicMock()
        chat.build_context.return_value = "[Page 1] ctx"
        indexing = MagicMock()
        indexing.get_or_create_status = AsyncMock(
            return_value=MagicMock(status="indexed")
        )
        indexing.ensure_indexed = AsyncMock(return_value=MagicMock(status="indexed"))
        return (
            ExplainService(
                embedding_service=embedding,
                llm_service=llm,
                chat_service=chat,
                indexing_service=indexing,
            ),
            llm,
        )

    async def _run_explain(self, service, db, key_mode="app"):
        pdf_row = MagicMock()
        pdf_row.id = uuid.uuid4()
        user = MagicMock()
        user.id = uuid.uuid4()

        search_result = MagicMock()
        search_result.page_number = 1
        search_result.end_page_number = None
        search_result.content = "ctx"
        search_result.chunk_id = str(uuid.uuid4())

        from unittest.mock import patch

        with patch(
            "app.services.explain_service.vector_search_service.search_pdf",
            new_callable=AsyncMock,
            return_value=[search_result],
        ):
            return await service.explain_with_provider(
                selected_text="text",
                page_number=1,
                pdf_row=pdf_row,
                user=user,
                provider="openrouter",
                api_key="k",
                db=db,
                model=None,
                key_mode=key_mode,
            )

    async def test_explain_records_one_ok_event(self):
        service, llm = self._service()
        db = MagicMock()
        db.commit = AsyncMock()

        await self._run_explain(service, db, key_mode="app")

        recorded = _usage_events_added(db)
        assert len(recorded) == 1
        row = recorded[0]
        assert row.feature == "explain_paraphrase"
        assert row.key_mode == "app"
        assert row.status == "ok"
        assert row.input_tokens == 5
        assert row.output_tokens == 7
        assert row.cached_tokens == 2
        # The success-path recording itself adds no commit — the row rides
        # the caller's (the mock's commit count here comes from indexing).
        assert db.commit.await_count == 1

    async def test_explain_error_records_error_event_and_reraises(self):
        service, llm = self._service()
        llm.call_llm = AsyncMock(side_effect=LLMRateLimitError("openrouter"))
        db = MagicMock()
        db.commit = AsyncMock()

        with pytest.raises(LLMRateLimitError):
            await self._run_explain(service, db)

        recorded = _usage_events_added(db)
        assert len(recorded) == 1
        assert recorded[0].status == "error"
        assert recorded[0].input_tokens is None
        # Indexing committed once; the error path committed the telemetry row.
        assert db.commit.await_count == 2

    async def test_paraphrase_records_one_ok_event(self, db_session, test_user):
        service, llm = self._service()
        await service.paraphrase_with_provider(
            selected_text="text",
            page_number=1,
            provider="openrouter",
            api_key="k",
            level="same",
            model=None,
            db=db_session,
            user_id=test_user.id,
            key_mode="byok",
        )
        await db_session.flush()

        rows = (await db_session.execute(select(_usage_row_cls()))).scalars().all()
        assert len(rows) == 1
        row = rows[0]
        assert row.feature == "explain_paraphrase"
        assert row.key_mode == "byok"
        assert row.user_id == test_user.id
        assert row.input_tokens == 5

    async def test_paraphrase_without_telemetry_context_records_nothing(self):
        service, llm = self._service()
        result = await service.paraphrase_with_provider(
            selected_text="text",
            page_number=1,
            provider="openrouter",
            api_key="k",
        )
        assert result.paraphrase == "an explanation"


def _usage_row_cls():
    from app.db.models import UsageEvent

    return UsageEvent


# ---------------------------------------------------------------------------
# B4 — summary (summary_service.run_generation)
# ---------------------------------------------------------------------------


class TestSummaryWiring:
    async def _seed(self, db_session, test_user):
        pdf = Pdf(user_id=test_user.id, title="S", filename="s.pdf")
        db_session.add(pdf)
        await db_session.flush()
        db_session.add(
            PdfSummary(
                pdf_id=pdf.id,
                user_id=test_user.id,
                status="generating",
            )
        )
        await db_session.flush()
        return pdf

    def _patch_session(self, monkeypatch, db_session):
        from tests.services.test_summary_service import _FakeIndexingService

        monkeypatch.setattr(
            summary_service, "SessionLocal", lambda: _FakeSessionCtx(db_session)
        )
        monkeypatch.setattr(db_session, "commit", db_session.flush)
        monkeypatch.setattr(summary_service, "IndexingService", _FakeIndexingService)

    async def test_records_ok_event(self, db_session, test_user, monkeypatch):
        pdf = await self._seed(db_session, test_user)
        self._patch_session(monkeypatch, db_session)
        monkeypatch.setattr(
            summary_service,
            "extract_summary_source_text",
            AsyncMock(return_value="x" * 200),
        )

        async def _fake_summary(self, **kwargs):
            self.last_usage = TokenUsage(input_tokens=30, output_tokens=40)
            self.last_model = "opencode/default"
            return {
                "tldr": "t",
                "problem": None,
                "method": None,
                "dataset": None,
                "result": None,
                "contribution": None,
                "key_claims": [],
            }

        monkeypatch.setattr(
            summary_service.LLMService, "generate_paper_summary", _fake_summary
        )

        await summary_service.run_generation(
            pdf_id=pdf.id,
            user_id=test_user.id,
            provider="opencode",
            api_key="k",
            model=None,
            llm_client=MagicMock(),
            key_mode="app",
        )

        rows = (await db_session.execute(select(_usage_row_cls()))).scalars().all()
        assert len(rows) == 1
        row = rows[0]
        assert row.feature == "summary"
        assert row.key_mode == "app"
        assert row.model == "opencode/default"
        assert row.input_tokens == 30
        assert row.output_tokens == 40
        assert row.status == "ok"

    async def test_llm_failure_records_error_event(
        self, db_session, test_user, monkeypatch
    ):
        pdf = await self._seed(db_session, test_user)
        self._patch_session(monkeypatch, db_session)
        monkeypatch.setattr(
            summary_service,
            "extract_summary_source_text",
            AsyncMock(return_value="x" * 200),
        )

        async def _boom(self, **kwargs):
            raise LLMProviderError("opencode", 500, "down")

        monkeypatch.setattr(summary_service.LLMService, "generate_paper_summary", _boom)

        await summary_service.run_generation(
            pdf_id=pdf.id,
            user_id=test_user.id,
            provider="opencode",
            api_key="k",
            model="opencode/x",
            llm_client=MagicMock(),
            key_mode="app",
        )

        rows = (await db_session.execute(select(_usage_row_cls()))).scalars().all()
        assert len(rows) == 1
        assert rows[0].status == "error"
        assert rows[0].input_tokens is None
        assert rows[0].model == "opencode/x"

    async def test_pre_llm_failure_records_nothing(
        self, db_session, test_user, monkeypatch
    ):
        """Indexing failures happen before the LLM call — no phantom rows."""
        pdf = await self._seed(db_session, test_user)
        self._patch_session(monkeypatch, db_session)
        monkeypatch.setattr(
            summary_service,
            "extract_summary_source_text",
            AsyncMock(side_effect=Exception("db down during indexing")),
        )
        called = AsyncMock()
        monkeypatch.setattr(
            summary_service.LLMService, "generate_paper_summary", called
        )

        await summary_service.run_generation(
            pdf_id=pdf.id,
            user_id=test_user.id,
            provider="opencode",
            api_key="k",
            model=None,
            llm_client=MagicMock(),
            key_mode="app",
        )

        called.assert_not_awaited()
        rows = (await db_session.execute(select(_usage_row_cls()))).scalars().all()
        assert rows == []

    async def test_legacy_caller_without_key_mode_records_nothing(
        self, db_session, test_user, monkeypatch
    ):
        pdf = await self._seed(db_session, test_user)
        self._patch_session(monkeypatch, db_session)
        monkeypatch.setattr(
            summary_service,
            "extract_summary_source_text",
            AsyncMock(return_value="x" * 200),
        )
        monkeypatch.setattr(
            summary_service.LLMService,
            "generate_paper_summary",
            AsyncMock(
                return_value={
                    "tldr": "t",
                    "problem": None,
                    "method": None,
                    "dataset": None,
                    "result": None,
                    "contribution": None,
                    "key_claims": [],
                }
            ),
        )

        await summary_service.run_generation(
            pdf_id=pdf.id,
            user_id=test_user.id,
            provider="opencode",
            api_key="k",
            model=None,
            llm_client=MagicMock(),
        )

        rows = (await db_session.execute(select(_usage_row_cls()))).scalars().all()
        assert rows == []


# ---------------------------------------------------------------------------
# B5 — collection insights (insight_service.run_insight)
# ---------------------------------------------------------------------------


class TestInsightWiring:
    async def _seed(self, db_session, test_user):
        collection = Collection(user_id=test_user.id, name="C")
        db_session.add(collection)
        await db_session.flush()
        pdf = Pdf(user_id=test_user.id, title="P", filename="p.pdf")
        db_session.add(pdf)
        await db_session.flush()
        db_session.add(
            CollectionInsight(
                collection_id=collection.id,
                user_id=test_user.id,
                kind="synthesis",
                status="generating",
            )
        )
        await db_session.flush()
        return collection, pdf

    def _patch_session(self, monkeypatch, db_session):
        monkeypatch.setattr(
            insight_service, "SessionLocal", lambda: _FakeSessionCtx(db_session)
        )
        monkeypatch.setattr(db_session, "commit", db_session.flush)

    async def test_records_ok_event(self, db_session, test_user, monkeypatch):
        collection, pdf = await self._seed(db_session, test_user)
        self._patch_session(monkeypatch, db_session)

        async def _fake_synthesis(self, **kwargs):
            self.last_usage = TokenUsage(input_tokens=100, output_tokens=200)
            self.last_model = "openrouter/x"
            return {
                "synthesis": "s",
                "themes": [],
            }

        monkeypatch.setattr(
            insight_service.LLMService, "generate_collection_synthesis", _fake_synthesis
        )

        await insight_service.run_insight(
            collection_id=collection.id,
            user_id=test_user.id,
            collection_name="C",
            kind="synthesis",
            paper_refs=[(pdf.id, "P", 2020)],
            total_members=1,
            provider="openrouter",
            api_key="k",
            model=None,
            llm_client=MagicMock(),
            key_mode="byok",
        )

        rows = (await db_session.execute(select(_usage_row_cls()))).scalars().all()
        assert len(rows) == 1
        row = rows[0]
        assert row.feature == "collection_insight"
        assert row.key_mode == "byok"
        assert row.input_tokens == 100
        assert row.output_tokens == 200
        assert row.status == "ok"

    async def test_llm_failure_records_error_event(
        self, db_session, test_user, monkeypatch
    ):
        collection, pdf = await self._seed(db_session, test_user)
        self._patch_session(monkeypatch, db_session)
        monkeypatch.setattr(
            insight_service.LLMService,
            "generate_collection_synthesis",
            AsyncMock(side_effect=LLMRateLimitError("openrouter")),
        )

        await insight_service.run_insight(
            collection_id=collection.id,
            user_id=test_user.id,
            collection_name="C",
            kind="synthesis",
            paper_refs=[(pdf.id, "P", 2020)],
            total_members=1,
            provider="openrouter",
            api_key="k",
            model="openrouter/x",
            llm_client=MagicMock(),
            key_mode="app",
        )

        rows = (await db_session.execute(select(_usage_row_cls()))).scalars().all()
        assert len(rows) == 1
        assert rows[0].status == "error"
        assert rows[0].input_tokens is None
