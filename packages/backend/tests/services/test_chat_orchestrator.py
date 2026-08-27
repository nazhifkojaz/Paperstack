"""Tests for the ChatOrchestrator RAG pipeline."""

import uuid
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from app.services.chat_orchestrator import (
    ChatOrchestrator,
    PreparedContext,
    PreparedMessages,
)
from app.services.chat_service import BuiltContext
from app.services.exceptions import (
    EmbeddingError,
    IndexInProgressError,
    LLMRateLimitError,
)
from app.services.training_log_service import TrainingLogContext

from tests.helpers import TEST_EMBEDDING


@pytest.fixture
def mock_embedding():
    svc = MagicMock()
    svc.embed_query = AsyncMock(return_value=TEST_EMBEDDING)
    return svc


@pytest.fixture
def mock_llm():
    return MagicMock()


@pytest.fixture
def mock_chat():
    svc = MagicMock()
    svc.build_context = MagicMock(return_value="[Page 1] chunk content")
    svc.build_context_with_metadata = MagicMock(
        return_value=BuiltContext(
            context="[Page 1] chunk content",
            included_chunk_ids=[],
        )
    )
    svc.build_messages = MagicMock(
        return_value=("system prompt", [{"role": "user", "content": "test"}])
    )
    return svc


@pytest.fixture
def mock_indexing():
    svc = MagicMock()
    svc.get_or_create_status = AsyncMock(return_value=MagicMock(status="indexed"))
    svc.ensure_indexed = AsyncMock(return_value=MagicMock(status="indexed"))
    svc.reset_if_stale = AsyncMock(return_value=False)
    return svc


@pytest.fixture
def orchestrator(mock_embedding, mock_llm, mock_chat, mock_indexing):
    return ChatOrchestrator(
        embedding_service=mock_embedding,
        llm_service=mock_llm,
        chat_service=mock_chat,
        indexing_service=mock_indexing,
    )


@pytest.fixture
def mock_user():
    user = MagicMock()
    user.id = uuid.uuid4()
    user.display_name = "Test User"
    return user


@pytest.fixture
def mock_db():
    db = MagicMock()
    db.execute = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.flush = AsyncMock()
    return db


# ---------------------------------------------------------------------------
# prepare_context — PDF path
# ---------------------------------------------------------------------------


class TestPreparePdfContext:
    async def test_prepare_pdf_context_success(
        self, orchestrator, mock_user, mock_db, mock_indexing
    ):
        pdf_id = uuid.uuid4()
        pdf_row = MagicMock()
        pdf_row.title = "Test Paper"
        pdf_row.id = pdf_id

        # Mock the Pdf lookup
        scalar_result = MagicMock()
        scalar_result.scalar_one_or_none = MagicMock(return_value=pdf_row)
        mock_db.execute = AsyncMock(return_value=scalar_result)

        # Mock vector search
        search_chunk = MagicMock()
        search_chunk.page_number = 1
        search_chunk.end_page_number = None
        search_chunk.content = "chunk text"
        search_chunk.section_title = None
        search_chunk.section_level = None
        search_chunk.chunk_id = str(uuid.uuid4())
        search_chunk.score = 0.82

        with patch(
            "app.services.chat_orchestrator.vector_search_service.search_pdf",
            new_callable=AsyncMock,
        ) as mock_search:
            mock_search.return_value = [search_chunk]

            result = await orchestrator.prepare_context(
                query="test query",
                pdf_id=pdf_id,
                collection_id=None,
                user=mock_user,
                db=mock_db,
            )

        assert isinstance(result, PreparedContext)
        assert "[Page 1]" in result.context
        assert len(result.top_chunks) == 1
        assert len(result.context_chunks_payload) == 1
        assert result.context_chunks_payload[0]["page_number"] == 1
        assert result.query_embedding == TEST_EMBEDDING
        assert result.scope_type == "single_pdf"
        assert result.pdf_id == pdf_id
        assert result.training_chunks_payload[0]["retrieval_score"] == 0.82
        assert result.training_chunks_payload[0]["content"] == "chunk text"

    async def test_prepare_pdf_context_uses_rerank_when_enabled(
        self, orchestrator, mock_user, mock_db, monkeypatch
    ):
        monkeypatch.setattr(
            "app.core.config.settings.RERANKER_MODEL", "cohere/rerank-v3.5"
        )
        pdf_id = uuid.uuid4()
        pdf_row = MagicMock()
        pdf_row.title = "Test Paper"
        pdf_row.id = pdf_id

        scalar_result = MagicMock()
        scalar_result.scalar_one_or_none = MagicMock(return_value=pdf_row)
        mock_db.execute = AsyncMock(return_value=scalar_result)

        rerank_chunk = MagicMock()
        rerank_chunk.page_number = 3
        rerank_chunk.end_page_number = None
        rerank_chunk.content = "reranked text"
        rerank_chunk.section_title = None
        rerank_chunk.section_level = None
        rerank_chunk.chunk_id = str(uuid.uuid4())
        rerank_chunk.score = 0.95

        with (
            patch(
                "app.services.reranker_service.get_reranker",
                return_value=MagicMock(pool_k=50),
            ) as mock_get,
            patch(
                "app.services.reranker_service.retrieve_with_rerank",
                new_callable=AsyncMock,
                return_value=[rerank_chunk],
            ) as mock_rerank,
            patch(
                "app.services.chat_orchestrator.vector_search_service.search_pdf",
                new_callable=AsyncMock,
            ) as mock_search,
        ):
            result = await orchestrator.prepare_context(
                query="test query",
                pdf_id=pdf_id,
                collection_id=None,
                user=mock_user,
                db=mock_db,
            )

        assert mock_get.called
        assert mock_rerank.called
        assert not mock_search.called  # rerank path taken, plain search skipped
        assert len(result.top_chunks) == 1
        assert result.top_chunks[0].content == "reranked text"

    async def test_prepare_pdf_context_rerank_failure_falls_back(
        self, orchestrator, mock_user, mock_db, monkeypatch
    ):
        from app.services.exceptions import RerankError

        monkeypatch.setattr(
            "app.core.config.settings.RERANKER_MODEL", "cohere/rerank-v3.5"
        )
        pdf_id = uuid.uuid4()
        pdf_row = MagicMock()
        pdf_row.title = "Test Paper"
        pdf_row.id = pdf_id

        scalar_result = MagicMock()
        scalar_result.scalar_one_or_none = MagicMock(return_value=pdf_row)
        mock_db.execute = AsyncMock(return_value=scalar_result)

        fallback_chunk = MagicMock()
        fallback_chunk.page_number = 1
        fallback_chunk.end_page_number = None
        fallback_chunk.content = "fallback chunk"
        fallback_chunk.section_title = None
        fallback_chunk.section_level = None
        fallback_chunk.chunk_id = str(uuid.uuid4())
        fallback_chunk.score = 0.5

        with (
            patch(
                "app.services.reranker_service.get_reranker",
                return_value=MagicMock(pool_k=50),
            ),
            patch(
                "app.services.reranker_service.retrieve_with_rerank",
                new_callable=AsyncMock,
                side_effect=RerankError("boom"),
            ),
            patch(
                "app.services.chat_orchestrator.vector_search_service.search_pdf",
                new_callable=AsyncMock,
                return_value=[fallback_chunk],
            ) as mock_search,
        ):
            result = await orchestrator.prepare_context(
                query="test query",
                pdf_id=pdf_id,
                collection_id=None,
                user=mock_user,
                db=mock_db,
            )

        assert mock_search.called  # fell back to plain hybrid retrieval
        assert len(result.top_chunks) == 1
        assert result.top_chunks[0].content == "fallback chunk"

    async def test_prepare_pdf_context_pdf_not_found(
        self, orchestrator, mock_user, mock_db
    ):
        scalar_result = MagicMock()
        scalar_result.scalar_one_or_none = MagicMock(return_value=None)
        mock_db.execute = AsyncMock(return_value=scalar_result)

        with pytest.raises(ValueError, match="PDF not found"):
            await orchestrator.prepare_context(
                query="test",
                pdf_id=uuid.uuid4(),
                collection_id=None,
                user=mock_user,
                db=mock_db,
            )

    async def test_prepare_pdf_context_embedding_error(
        self, orchestrator, mock_user, mock_db, mock_embedding
    ):
        mock_embedding.embed_query = AsyncMock(
            side_effect=EmbeddingError("embedding failure")
        )

        with pytest.raises(EmbeddingError, match="embedding failure"):
            await orchestrator.prepare_context(
                query="test",
                pdf_id=uuid.uuid4(),
                collection_id=None,
                user=mock_user,
                db=mock_db,
            )

    async def test_prepare_pdf_context_index_in_progress(
        self, orchestrator, mock_user, mock_db, mock_indexing
    ):
        mock_indexing.ensure_indexed = AsyncMock(
            side_effect=IndexInProgressError("pdf-123", mock_db)
        )
        pdf_id = uuid.uuid4()

        scalar_result = MagicMock()
        pdf_row = MagicMock()
        pdf_row.title = "Test"
        pdf_row.id = pdf_id
        scalar_result.scalar_one_or_none = MagicMock(return_value=pdf_row)
        mock_db.execute = AsyncMock(return_value=scalar_result)

        with pytest.raises(IndexInProgressError):
            await orchestrator.prepare_context(
                query="test",
                pdf_id=pdf_id,
                collection_id=None,
                user=mock_user,
                db=mock_db,
            )

    async def test_prepare_pdf_context_no_chunks(
        self, orchestrator, mock_user, mock_db
    ):
        pdf_id = uuid.uuid4()
        pdf_row = MagicMock()
        pdf_row.title = "Test Paper"
        pdf_row.id = pdf_id

        scalar_result = MagicMock()
        scalar_result.scalar_one_or_none = MagicMock(return_value=pdf_row)
        mock_db.execute = AsyncMock(return_value=scalar_result)

        with patch(
            "app.services.chat_orchestrator.vector_search_service.search_pdf",
            new_callable=AsyncMock,
        ) as mock_search:
            mock_search.return_value = []

            result = await orchestrator.prepare_context(
                query="test query",
                pdf_id=pdf_id,
                collection_id=None,
                user=mock_user,
                db=mock_db,
            )

        assert result.top_chunks == []
        assert result.context_chunks_payload == []


# ---------------------------------------------------------------------------
# prepare_context — Collection path
# ---------------------------------------------------------------------------


class TestPrepareCollectionContext:
    async def test_prepare_collection_context_success(
        self, orchestrator, mock_user, mock_db
    ):
        collection_id = uuid.uuid4()

        chunk = MagicMock()
        chunk.pdf_id = str(uuid.uuid4())
        chunk.pdf_title = "Paper One"
        chunk.page_number = 2
        chunk.end_page_number = 4
        chunk.content = "collection chunk text"
        chunk.section_title = "Methods"
        chunk.section_level = 2
        chunk.chunk_id = str(uuid.uuid4())
        chunk.score = 0.91

        # Mock citation fetch: execute returns scalar result with no citations
        cite_scalar_result = MagicMock()
        cite_scalar_result.scalars = MagicMock()
        cite_scalar_result.scalars.return_value.all = MagicMock(return_value=[])
        mock_db.execute = AsyncMock(return_value=cite_scalar_result)

        with patch(
            "app.services.chat_orchestrator.vector_search_service.search_collection",
            new_callable=AsyncMock,
        ) as mock_search:
            mock_search.return_value = [chunk]

            result = await orchestrator.prepare_context(
                query="test query",
                pdf_id=None,
                collection_id=collection_id,
                user=mock_user,
                db=mock_db,
            )

        assert isinstance(result, PreparedContext)
        assert "Paper One" in result.context
        assert "Pages 2-4" in result.context
        assert len(result.top_chunks) == 1
        assert len(result.context_chunks_payload) == 1
        assert result.context_chunks_payload[0]["pdf_title"] == "Paper One"
        assert result.scope_type == "collection"
        assert result.collection_id == collection_id
        assert result.training_chunks_payload[0]["included_in_prompt"] is True
        assert result.training_chunks_payload[0]["prompt_rank"] == 1

    async def test_prepare_collection_context_no_collection_id(
        self, orchestrator, mock_user, mock_db
    ):
        with pytest.raises(ValueError, match="neither pdf_id nor collection_id"):
            await orchestrator.prepare_context(
                query="test",
                pdf_id=None,
                collection_id=None,
                user=mock_user,
                db=mock_db,
            )

    async def test_prepare_collection_context_no_results(
        self, orchestrator, mock_user, mock_db
    ):
        with patch(
            "app.services.chat_orchestrator.vector_search_service.search_collection",
            new_callable=AsyncMock,
        ) as mock_search:
            mock_search.return_value = []

            with pytest.raises(ValueError, match="No indexed PDFs found"):
                await orchestrator.prepare_context(
                    query="test",
                    pdf_id=None,
                    collection_id=uuid.uuid4(),
                    user=mock_user,
                    db=mock_db,
                )

    async def test_prepare_collection_context_uses_rerank_when_enabled(
        self, orchestrator, mock_user, mock_db, monkeypatch
    ):
        monkeypatch.setattr(
            "app.core.config.settings.RERANKER_MODEL", "cohere/rerank-v3.5"
        )
        collection_id = uuid.uuid4()

        rerank_chunk = MagicMock()
        rerank_chunk.pdf_id = str(uuid.uuid4())
        rerank_chunk.pdf_title = "Reranked Paper"
        rerank_chunk.page_number = 1
        rerank_chunk.end_page_number = None
        rerank_chunk.content = "reranked collection text"
        rerank_chunk.section_title = None
        rerank_chunk.section_level = None
        rerank_chunk.chunk_id = str(uuid.uuid4())
        rerank_chunk.score = 0.95

        # Citation fetch mock.
        cite_scalar_result = MagicMock()
        cite_scalar_result.scalars = MagicMock()
        cite_scalar_result.scalars.return_value.all = MagicMock(return_value=[])
        mock_db.execute = AsyncMock(return_value=cite_scalar_result)

        with (
            patch(
                "app.services.reranker_service.get_reranker",
                return_value=MagicMock(pool_k=50),
            ) as mock_get,
            patch(
                "app.services.reranker_service.retrieve_collection_with_rerank",
                new_callable=AsyncMock,
                return_value=[rerank_chunk],
            ) as mock_rerank,
            patch(
                "app.services.chat_orchestrator.vector_search_service.search_collection",
                new_callable=AsyncMock,
            ) as mock_search,
        ):
            result = await orchestrator.prepare_context(
                query="test query",
                pdf_id=None,
                collection_id=collection_id,
                user=mock_user,
                db=mock_db,
            )

        assert mock_get.called
        assert mock_rerank.called
        assert not mock_search.called  # rerank path taken, plain search skipped
        assert len(result.top_chunks) == 1
        assert result.top_chunks[0].content == "reranked collection text"

    async def test_prepare_collection_context_rerank_failure_falls_back(
        self, orchestrator, mock_user, mock_db, monkeypatch
    ):
        from app.services.exceptions import RerankError

        monkeypatch.setattr(
            "app.core.config.settings.RERANKER_MODEL", "cohere/rerank-v3.5"
        )
        collection_id = uuid.uuid4()

        fallback_chunk = MagicMock()
        fallback_chunk.pdf_id = str(uuid.uuid4())
        fallback_chunk.pdf_title = "Fallback Paper"
        fallback_chunk.page_number = 2
        fallback_chunk.end_page_number = None
        fallback_chunk.content = "fallback chunk"
        fallback_chunk.section_title = None
        fallback_chunk.section_level = None
        fallback_chunk.chunk_id = str(uuid.uuid4())
        fallback_chunk.score = 0.5

        cite_scalar_result = MagicMock()
        cite_scalar_result.scalars = MagicMock()
        cite_scalar_result.scalars.return_value.all = MagicMock(return_value=[])
        mock_db.execute = AsyncMock(return_value=cite_scalar_result)

        with (
            patch(
                "app.services.reranker_service.get_reranker",
                return_value=MagicMock(pool_k=50),
            ),
            patch(
                "app.services.reranker_service.retrieve_collection_with_rerank",
                new_callable=AsyncMock,
                side_effect=RerankError("boom"),
            ),
            patch(
                "app.services.chat_orchestrator.vector_search_service.search_collection",
                new_callable=AsyncMock,
                return_value=[fallback_chunk],
            ) as mock_search,
        ):
            result = await orchestrator.prepare_context(
                query="test query",
                pdf_id=None,
                collection_id=collection_id,
                user=mock_user,
                db=mock_db,
            )

        assert mock_search.called  # fell back to plain hybrid retrieval
        assert len(result.top_chunks) == 1
        assert result.top_chunks[0].content == "fallback chunk"

    async def test_prepare_collection_context_reranker_none_uses_plain_search(
        self, orchestrator, mock_user, mock_db, monkeypatch
    ):
        # RERANKER_MODEL set but get_reranker() returns None (e.g. no key) —
        # plain search_collection must run.
        monkeypatch.setattr(
            "app.core.config.settings.RERANKER_MODEL", "cohere/rerank-v3.5"
        )
        collection_id = uuid.uuid4()

        chunk = MagicMock()
        chunk.pdf_id = str(uuid.uuid4())
        chunk.pdf_title = "Plain Paper"
        chunk.page_number = 1
        chunk.end_page_number = None
        chunk.content = "plain chunk"
        chunk.section_title = None
        chunk.section_level = None
        chunk.chunk_id = str(uuid.uuid4())
        chunk.score = 0.7

        cite_scalar_result = MagicMock()
        cite_scalar_result.scalars = MagicMock()
        cite_scalar_result.scalars.return_value.all = MagicMock(return_value=[])
        mock_db.execute = AsyncMock(return_value=cite_scalar_result)

        with (
            patch("app.services.reranker_service.get_reranker", return_value=None),
            patch(
                "app.services.reranker_service.retrieve_collection_with_rerank",
                new_callable=AsyncMock,
            ) as mock_rerank,
            patch(
                "app.services.chat_orchestrator.vector_search_service.search_collection",
                new_callable=AsyncMock,
                return_value=[chunk],
            ) as mock_search,
        ):
            result = await orchestrator.prepare_context(
                query="test query",
                pdf_id=None,
                collection_id=collection_id,
                user=mock_user,
                db=mock_db,
            )

        assert not mock_rerank.called
        assert mock_search.called
        assert len(result.top_chunks) == 1
        assert result.top_chunks[0].content == "plain chunk"


# ---------------------------------------------------------------------------
# build_messages
# ---------------------------------------------------------------------------


class TestBuildMessages:
    @pytest.mark.parametrize(
        "collection_id,expected_base_prompt,history,paper_metadata",
        [
            pytest.param(
                None,
                None,
                [{"role": "user", "content": "previous"}],
                {"title": "Test Paper"},
                id="pdf_context_with_history",
            ),
            pytest.param(
                uuid.uuid4(),
                "COLLECTION",
                [],
                [{"title": "Paper A"}, {"title": "Paper B"}],
                id="collection_context_no_history",
            ),
            pytest.param(
                None,
                None,
                [],
                None,
                id="no_history_no_metadata",
            ),
        ],
    )
    async def test_build_messages_passes_base_prompt(
        self,
        orchestrator,
        mock_chat,
        collection_id,
        expected_base_prompt,
        history,
        paper_metadata,
    ):
        from app.services.chat_service import COLLECTION_SYSTEM_PROMPT

        result = await orchestrator.build_messages(
            context="[Page 1] chunk",
            history=history,
            user_message="question",
            collection_id=collection_id,
            paper_metadata=paper_metadata,
        )

        assert isinstance(result, PreparedMessages)
        mock_chat.build_messages.assert_called_once()
        call_kwargs = mock_chat.build_messages.call_args[1]
        if expected_base_prompt == "COLLECTION":
            assert call_kwargs["base_prompt"] == COLLECTION_SYSTEM_PROMPT
        else:
            assert call_kwargs["base_prompt"] is None


# ---------------------------------------------------------------------------
# persist_user_message
# ---------------------------------------------------------------------------


class TestPersistUserMessage:
    async def test_persist_user_message_sets_title(self, orchestrator, mock_db):
        conv = MagicMock()
        conv.title = None

        message_id = await orchestrator.persist_user_message(
            conversation_id=uuid.uuid4(),
            content="What is the main finding of this paper?",
            conv=conv,
            db=mock_db,
        )

        assert isinstance(message_id, uuid.UUID)
        assert conv.title == "What is the main finding of this paper?"
        mock_db.add.assert_called_once()
        mock_db.commit.assert_called_once()

    async def test_persist_user_message_truncates_long_title(
        self, orchestrator, mock_db
    ):
        conv = MagicMock()
        conv.title = None
        long_content = "X" * 100

        message_id = await orchestrator.persist_user_message(
            conversation_id=uuid.uuid4(),
            content=long_content,
            conv=conv,
            db=mock_db,
        )

        assert isinstance(message_id, uuid.UUID)
        assert len(conv.title) <= 61  # 60 chars + "…"
        assert conv.title.endswith("…")

    async def test_persist_user_message_keeps_existing_title(
        self, orchestrator, mock_db
    ):
        conv = MagicMock()
        conv.title = "Existing Title"

        message_id = await orchestrator.persist_user_message(
            conversation_id=uuid.uuid4(),
            content="New message",
            conv=conv,
            db=mock_db,
        )

        assert isinstance(message_id, uuid.UUID)
        assert conv.title == "Existing Title"


# ---------------------------------------------------------------------------
# stream_and_save — success, rate limit, and error paths
# ---------------------------------------------------------------------------


class TestStreamAndSave:
    def _training_context(self, conversation_id: uuid.UUID) -> TrainingLogContext:
        return TrainingLogContext(
            user_id=uuid.uuid4(),
            conversation_id=conversation_id,
            user_message_id=uuid.uuid4(),
            query_text="hi",
            query_embedding=TEST_EMBEDDING,
            embedding_model="test-embedding",
            embedding_dimensions=1024,
            scope_type="single_pdf",
            pdf_id=uuid.uuid4(),
            collection_id=None,
            retrieved_chunks=[],
            retrieval_top_k=6,
            retrieval_config={"mode": "hybrid"},
            prompt_context="context",
            system_prompt="system",
            prompt_messages=[{"role": "user", "content": "hi"}],
            llm_provider="openrouter",
            llm_model="test-model",
            generation_config={},
            training_eligible=True,
            consent_version="test",
        )

    async def test_stream_and_save_success(self, orchestrator, mock_chat, mock_db):
        async def mock_stream(*args, **kwargs):
            yield "Hello"
            yield " world"

        mock_chat.stream_reply = mock_stream

        conversation_id = uuid.uuid4()
        events = []
        async for event in orchestrator.stream_and_save(
            system_prompt="system",
            messages=[{"role": "user", "content": "hi"}],
            provider="openrouter",
            api_key="test-key",
            model=None,
            conversation_id=conversation_id,
            context_chunks_payload=[],
            db=mock_db,
        ):
            events.append(event)

        assert len(events) == 3  # "Hello", " world", done
        assert events[-1]["done"] is True
        assert "message_id" in events[-1]
        mock_db.add.assert_called_once()
        mock_db.commit.assert_called()

    async def test_stream_and_save_dispatches_training_log(
        self, mock_embedding, mock_llm, mock_chat, mock_indexing, mock_db
    ):
        async def mock_stream(*args, **kwargs):
            yield "Logged"

        mock_chat.stream_reply = mock_stream
        training_logger = MagicMock()
        orchestrator = ChatOrchestrator(
            embedding_service=mock_embedding,
            llm_service=mock_llm,
            chat_service=mock_chat,
            indexing_service=mock_indexing,
            training_logger=training_logger,
        )
        conversation_id = uuid.uuid4()

        events = []
        async for event in orchestrator.stream_and_save(
            system_prompt="system",
            messages=[{"role": "user", "content": "hi"}],
            provider="openrouter",
            api_key="test-key",
            model="test-model",
            conversation_id=conversation_id,
            context_chunks_payload=[],
            db=mock_db,
            training_log_context=self._training_context(conversation_id),
        ):
            events.append(event)

        assert events[-1]["done"] is True
        training_logger.schedule_interaction_log.assert_called_once()
        call_kwargs = training_logger.schedule_interaction_log.call_args.kwargs
        assert call_kwargs["assistant_reply"] == "Logged"
        assert call_kwargs["token_count"] > 0

    async def test_stream_and_save_isolates_training_log_schedule_failure(
        self, mock_embedding, mock_llm, mock_chat, mock_indexing, mock_db
    ):
        async def mock_stream(*args, **kwargs):
            yield "Still succeeds"

        mock_chat.stream_reply = mock_stream
        training_logger = MagicMock()
        training_logger.schedule_interaction_log.side_effect = RuntimeError("boom")
        orchestrator = ChatOrchestrator(
            embedding_service=mock_embedding,
            llm_service=mock_llm,
            chat_service=mock_chat,
            indexing_service=mock_indexing,
            training_logger=training_logger,
        )
        conversation_id = uuid.uuid4()

        events = []
        async for event in orchestrator.stream_and_save(
            system_prompt="system",
            messages=[{"role": "user", "content": "hi"}],
            provider="openrouter",
            api_key="test-key",
            model="test-model",
            conversation_id=conversation_id,
            context_chunks_payload=[],
            db=mock_db,
            training_log_context=self._training_context(conversation_id),
        ):
            events.append(event)

        assert events[-1]["done"] is True
        assert "message_id" in events[-1]

    async def test_stream_and_save_rate_limit(self, orchestrator, mock_chat, mock_db):
        async def mock_stream(*args, **kwargs):
            raise LLMRateLimitError("openrouter")
            yield

        mock_chat.stream_reply = mock_stream

        events = []
        async for event in orchestrator.stream_and_save(
            system_prompt="system",
            messages=[{"role": "user", "content": "hi"}],
            provider="openrouter",
            api_key="test-key",
            model=None,
            conversation_id=uuid.uuid4(),
            context_chunks_payload=[],
            db=mock_db,
        ):
            events.append(event)

        # Should yield a rate_limited error then stop
        assert len(events) == 1
        assert events[0]["code"] == "rate_limited"
        # No DB save should have happened
        mock_db.add.assert_not_called()

    async def test_stream_and_save_charges_once_when_the_tail_fails(
        self, orchestrator, mock_chat, mock_db
    ):
        """The rescue re-recorded a call the success path had already charged.

        Everything after the success-path charge — the commit, the training
        log, the done event — runs inside the same try, so anything raising
        there took the mid-stream rescue with `full_reply` non-empty. One
        provider call, two UsageEvents, two deductions.
        """

        async def mock_stream(*args, **kwargs):
            yield "Hello"

        mock_chat.stream_reply = mock_stream
        mock_db.commit = AsyncMock(side_effect=RuntimeError("commit blew up"))

        with patch(
            "app.services.chat_orchestrator.charge_and_record",
            new_callable=AsyncMock,
        ) as charge:
            events = []
            async for event in orchestrator.stream_and_save(
                system_prompt="system",
                messages=[{"role": "user", "content": "hi"}],
                provider="openrouter",
                api_key="test-key",
                model=None,
                conversation_id=uuid.uuid4(),
                context_chunks_payload=[],
                db=mock_db,
                user_id=uuid.uuid4(),
                key_mode="app",
            ):
                events.append(event)

        assert events[-1]["code"] == "stream_error"
        assert charge.await_count == 1

    async def test_stream_and_save_unexpected_error(
        self, orchestrator, mock_chat, mock_db
    ):
        async def mock_stream(*args, **kwargs):
            raise RuntimeError("unexpected crash")
            yield

        mock_chat.stream_reply = mock_stream

        events = []
        async for event in orchestrator.stream_and_save(
            system_prompt="system",
            messages=[{"role": "user", "content": "hi"}],
            provider="openrouter",
            api_key="test-key",
            model=None,
            conversation_id=uuid.uuid4(),
            context_chunks_payload=[],
            db=mock_db,
        ):
            events.append(event)

        assert len(events) == 1
        assert events[0]["code"] == "stream_error"
