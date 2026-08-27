"""Tests for the chat tools against a seeded database.

The vector search and DB queries run for real (testcontainer Postgres); only
the embedding service is faked so query vectors match the seeded chunk
vectors deterministically.
"""

import json
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.agent.tools_chat import build_chat_tool_registry
from app.agent.tools import ToolContext, ToolRegistry
from app.core.config import settings
from app.db.models import Citation, PdfChunk, PdfCollection, UserUsageQuota
from app.services.exceptions import EmbeddingError
from app.services.quota_service import quota_service
from tests.fixtures import create_test_collection, create_test_pdf
from tests.helpers import TEST_EMBEDDING


class FakeEmbeddingService:
    async def embed_query(self, text: str) -> list[float]:
        return TEST_EMBEDDING


class ExplodingEmbeddingService:
    async def embed_query(self, text: str) -> list[float]:
        raise EmbeddingError("embedding down")


async def _seed_chunks(db, pdf_id, user_id, specs: list[dict]):
    for index, spec in enumerate(specs):
        db.add(
            PdfChunk(
                pdf_id=pdf_id,
                user_id=user_id,
                chunk_index=spec.get("chunk_index", index),
                page_number=spec["page"],
                end_page_number=spec.get("end_page", spec["page"]),
                content=spec["content"],
                section_title=spec.get("section_title"),
                section_level=spec.get("section_level"),
                embedding=spec.get("embedding", TEST_EMBEDDING),
                chunk_type="paragraph",
            )
        )
    await db.flush()


def _pdf_ctx(user, db, pdf_id, embedding=None) -> ToolContext:
    return ToolContext(
        user=user,
        db=db,
        pdf_id=pdf_id,
        collection_id=None,
        embedding_service=embedding or FakeEmbeddingService(),
    )


def _collection_ctx(user, db, collection_id, embedding=None) -> ToolContext:
    return ToolContext(
        user=user,
        db=db,
        pdf_id=None,
        collection_id=collection_id,
        embedding_service=embedding or FakeEmbeddingService(),
    )


@pytest.mark.asyncio
class TestSearchPaper:
    async def test_returns_chunks_for_matching_query(self, db_session, test_user):
        pdf = await create_test_pdf(
            db_session, user_id=test_user.id, title="Methods Paper"
        )
        await _seed_chunks(
            db_session,
            pdf.id,
            test_user.id,
            [
                {"page": 1, "content": "random unrelated text about apples"},
                {
                    "page": 2,
                    "content": "the retrieval pipeline uses hybrid search",
                    "section_title": "Methods",
                },
            ],
        )

        tool = build_chat_tool_registry().get("search_paper")
        with patch.object(settings, "RERANKER_MODEL", None):
            result = await tool.run(
                {"query": "hybrid search retrieval"},
                _pdf_ctx(test_user, db_session, pdf.id),
            )

        assert result.ok
        assert len(result.chunks) >= 1
        top = result.chunks[0]
        assert top["chunk_id"]
        assert top["page_number"] == 2
        assert top["section_title"] == "Methods"
        assert "hybrid search" in top["content"]
        assert "2 chunks" in result.summary or "1 chunk" in result.summary
        parsed = json.loads(result.content)
        assert parsed["chunks"]

    async def test_scope_error_in_collection_chat(self, db_session, test_user):
        tool = build_chat_tool_registry().get("search_paper")
        ctx = ToolContext(user=test_user, db=db_session, collection_id=None)

        result = await tool.run({"query": "anything"}, ctx)

        assert not result.ok
        assert "single-paper conversation" in result.content

    async def test_missing_query_is_an_error_result(self, db_session, test_user):
        pdf = await create_test_pdf(db_session, user_id=test_user.id)
        tool = build_chat_tool_registry().get("search_paper")

        result = await tool.run(
            {"query": "  "}, _pdf_ctx(test_user, db_session, pdf.id)
        )

        assert not result.ok
        assert "query is required" in result.content

    async def test_embedding_failure_is_an_error_result(self, db_session, test_user):
        pdf = await create_test_pdf(db_session, user_id=test_user.id)
        tool = build_chat_tool_registry().get("search_paper")
        ctx = _pdf_ctx(
            test_user, db_session, pdf.id, embedding=ExplodingEmbeddingService()
        )

        result = await tool.run({"query": "x"}, ctx)

        assert not result.ok
        assert "embedding failed" in result.content


@pytest.mark.asyncio
class TestSearchCollection:
    async def test_returns_chunks_labelled_with_pdf_title(self, db_session, test_user):
        pdf_a = await create_test_pdf(
            db_session, user_id=test_user.id, title="Paper A", filename="a.pdf"
        )
        pdf_b = await create_test_pdf(
            db_session, user_id=test_user.id, title="Paper B", filename="b.pdf"
        )
        collection = await create_test_collection(db_session, user_id=test_user.id)
        db_session.add_all(
            [
                PdfCollection(pdf_id=pdf_a.id, collection_id=collection.id),
                PdfCollection(pdf_id=pdf_b.id, collection_id=collection.id),
            ]
        )
        await _seed_chunks(
            db_session,
            pdf_a.id,
            test_user.id,
            [{"page": 1, "content": "transformer attention mechanism details"}],
        )
        await _seed_chunks(
            db_session,
            pdf_b.id,
            test_user.id,
            [{"page": 5, "content": "completely different topic on diffusion models"}],
        )

        tool = build_chat_tool_registry().get("search_collection")
        with patch.object(settings, "RERANKER_MODEL", None):
            result = await tool.run(
                {"query": "transformer attention"},
                _collection_ctx(test_user, db_session, collection.id),
            )

        assert result.ok
        assert result.chunks
        assert result.chunks[0]["pdf_title"] == "Paper A"
        assert result.chunks[0]["pdf_id"] == str(pdf_a.id)

    async def test_scope_error_in_pdf_chat(self, db_session, test_user):
        pdf = await create_test_pdf(db_session, user_id=test_user.id)
        tool = build_chat_tool_registry().get("search_collection")

        result = await tool.run({"query": "x"}, _pdf_ctx(test_user, db_session, pdf.id))

        assert not result.ok
        assert "collection conversation" in result.content


@pytest.mark.asyncio
class TestReadPages:
    async def test_returns_ordered_chunks_for_page_range(self, db_session, test_user):
        pdf = await create_test_pdf(db_session, user_id=test_user.id)
        await _seed_chunks(
            db_session,
            pdf.id,
            test_user.id,
            [
                {"page": 1, "content": "intro paragraph"},
                {"page": 2, "content": "methods part one", "chunk_index": 1},
                {"page": 2, "content": "methods part two", "chunk_index": 2},
                {"page": 3, "content": "results section"},
            ],
        )

        tool = build_chat_tool_registry().get("read_pages")
        result = await tool.run(
            {"page_start": 2}, _pdf_ctx(test_user, db_session, pdf.id)
        )

        assert result.ok
        contents = [c["content"] for c in result.chunks]
        assert contents == ["methods part one", "methods part two"]

    async def test_ignores_scope_ids_in_arguments(
        self, db_session, test_user, test_user_2
    ):
        """Server-side scope: a crafted pdf_id argument cannot redirect the read."""
        mine = await create_test_pdf(
            db_session, user_id=test_user.id, title="Mine", filename="mine.pdf"
        )
        theirs = await create_test_pdf(
            db_session, user_id=test_user_2.id, title="Theirs", filename="theirs.pdf"
        )
        await _seed_chunks(
            db_session,
            mine.id,
            test_user.id,
            [{"page": 1, "content": "my secret notes"}],
        )
        await _seed_chunks(
            db_session,
            theirs.id,
            test_user_2.id,
            [{"page": 1, "content": "their private text"}],
        )

        tool = build_chat_tool_registry().get("read_pages")
        result = await tool.run(
            {"page_start": 1, "pdf_id": str(theirs.id)},
            _pdf_ctx(test_user, db_session, mine.id),
        )

        assert result.ok
        assert [c["content"] for c in result.chunks] == ["my secret notes"]

    async def test_invalid_ranges_are_error_results(self, db_session, test_user):
        pdf = await create_test_pdf(db_session, user_id=test_user.id)
        # Page 1 is readable, so an argument that wrongly coerces to it comes
        # back ok rather than hiding behind "no indexed text".
        await _seed_chunks(
            db_session, pdf.id, test_user.id, [{"page": 1, "content": "intro"}]
        )
        tool = build_chat_tool_registry().get("read_pages")
        ctx = _pdf_ctx(test_user, db_session, pdf.id)

        bad_ranges = [
            {"page_start": 0},
            {"page_start": 5, "page_end": 2},
            {"page_start": 1, "page_end": 50},
            {"page_start": "one"},
            # Silently truncating these to a page number would read the wrong
            # pages and report success.
            {"page_start": 3.7},
            {"page_start": True},
        ]
        for args in bad_ranges:
            result = await tool.run(args, ctx)
            assert not result.ok, args
            assert "error" in result.content

    async def test_null_page_end_reads_the_single_page(self, db_session, test_user):
        """Models doing strict schema completion send optional args as null."""
        pdf = await create_test_pdf(db_session, user_id=test_user.id)
        await _seed_chunks(
            db_session,
            pdf.id,
            test_user.id,
            [
                {"page": 1, "content": "intro paragraph"},
                {"page": 2, "content": "methods section"},
            ],
        )

        tool = build_chat_tool_registry().get("read_pages")
        result = await tool.run(
            {"page_start": 2, "page_end": None}, _pdf_ctx(test_user, db_session, pdf.id)
        )

        assert result.ok
        assert [c["content"] for c in result.chunks] == ["methods section"]

    async def test_read_chunks_are_unscored(self, db_session, test_user):
        """A stand-in score would outrank real search hits and mislabel training rows."""
        pdf = await create_test_pdf(db_session, user_id=test_user.id)
        await _seed_chunks(
            db_session, pdf.id, test_user.id, [{"page": 1, "content": "intro"}]
        )

        tool = build_chat_tool_registry().get("read_pages")
        result = await tool.run(
            {"page_start": 1}, _pdf_ctx(test_user, db_session, pdf.id)
        )

        assert result.ok
        assert [c["score"] for c in result.chunks] == [None]

    async def test_dense_range_reports_being_capped(self, db_session, test_user):
        """Otherwise the model answers about pages it was never shown."""
        from app.agent.tools_chat import MAX_READ_CHUNKS

        pdf = await create_test_pdf(db_session, user_id=test_user.id)
        await _seed_chunks(
            db_session,
            pdf.id,
            test_user.id,
            [
                {"page": 1 + i // 5, "content": f"paragraph {i}"}
                for i in range(MAX_READ_CHUNKS + 10)
            ],
        )

        tool = build_chat_tool_registry().get("read_pages")
        result = await tool.run(
            {"page_start": 1, "page_end": 10}, _pdf_ctx(test_user, db_session, pdf.id)
        )

        assert result.ok
        assert len(result.chunks) == MAX_READ_CHUNKS
        payload = json.loads(result.content)
        assert payload["truncated"]["requested_through_page"] == 10
        assert payload["truncated"]["returned_through_page"] < 10
        assert "capped" in result.summary

    async def test_range_within_the_cap_reports_no_truncation(
        self, db_session, test_user
    ):
        pdf = await create_test_pdf(db_session, user_id=test_user.id)
        await _seed_chunks(
            db_session, pdf.id, test_user.id, [{"page": 1, "content": "only one"}]
        )

        tool = build_chat_tool_registry().get("read_pages")
        result = await tool.run(
            {"page_start": 1}, _pdf_ctx(test_user, db_session, pdf.id)
        )

        assert "truncated" not in json.loads(result.content)

    async def test_empty_range_is_an_error_result(self, db_session, test_user):
        pdf = await create_test_pdf(db_session, user_id=test_user.id)
        tool = build_chat_tool_registry().get("read_pages")

        result = await tool.run(
            {"page_start": 99}, _pdf_ctx(test_user, db_session, pdf.id)
        )

        assert not result.ok
        assert "no indexed text" in result.content


@pytest.mark.asyncio
class TestMetadataTools:
    async def test_get_paper_metadata_returns_citation_fields(
        self, db_session, test_user
    ):
        pdf = await create_test_pdf(
            db_session, user_id=test_user.id, title="Cited Paper", page_count=12
        )
        db_session.add(
            Citation(
                pdf_id=pdf.id,
                user_id=test_user.id,
                bibtex="@article{x}",
                authors="Ada Lovelace",
                year=2024,
                csl_json={"abstract": "We study tool calling in agents."},
            )
        )
        await db_session.flush()

        tool = build_chat_tool_registry().get("get_paper_metadata")
        result = await tool.run({}, _pdf_ctx(test_user, db_session, pdf.id))

        assert result.ok
        parsed = json.loads(result.content)
        assert parsed["title"] == "Cited Paper"
        assert parsed["authors"] == "Ada Lovelace"
        assert parsed["year"] == 2024
        assert parsed["abstract"].startswith("We study tool calling")
        assert parsed["page_count"] == 12
        assert result.chunks == []

    async def test_get_paper_metadata_scope_error(self, db_session, test_user):
        collection = await create_test_collection(db_session, user_id=test_user.id)
        tool = build_chat_tool_registry().get("get_paper_metadata")

        result = await tool.run(
            {}, _collection_ctx(test_user, db_session, collection.id)
        )

        assert not result.ok

    async def test_list_collection_papers_returns_titles(self, db_session, test_user):
        pdf_a = await create_test_pdf(
            db_session, user_id=test_user.id, title="Alpha Paper", filename="alpha.pdf"
        )
        await create_test_pdf(
            db_session, user_id=test_user.id, title="Beta Paper", filename="beta.pdf"
        )
        collection = await create_test_collection(db_session, user_id=test_user.id)
        db_session.add(PdfCollection(pdf_id=pdf_a.id, collection_id=collection.id))
        await db_session.flush()

        tool = build_chat_tool_registry().get("list_collection_papers")
        result = await tool.run(
            {}, _collection_ctx(test_user, db_session, collection.id)
        )

        assert result.ok
        parsed = json.loads(result.content)
        assert [p["title"] for p in parsed["papers"]] == ["Alpha Paper"]
        assert "1 papers" in result.summary

    async def test_list_collection_papers_scope_error(self, db_session, test_user):
        pdf = await create_test_pdf(db_session, user_id=test_user.id)
        tool = build_chat_tool_registry().get("list_collection_papers")

        result = await tool.run({}, _pdf_ctx(test_user, db_session, pdf.id))

        assert not result.ok


class ExplodingTool:
    """A tool whose database work blows up mid-run."""

    grounding = True
    name = "boom"
    description = "Always fails."
    parameters = {"type": "object", "properties": {}}

    async def run(self, args, ctx):
        raise RuntimeError("connection went away")


@pytest.mark.asyncio
class TestFailedToolIsolation:
    async def test_failing_tool_keeps_the_turns_earlier_charges(
        self, db_session, test_user
    ):
        """Tools share the session with the turn's credit charges.

        Undoing a failed tool by rolling the whole session back discarded
        every deduction and usage row the turn had already settled, so a tool
        failure in round 1 made the entire multi-call turn free.
        """
        await quota_service.check_credits(test_user.id, db_session)
        seeded = await _balance(db_session, test_user.id)
        await quota_service.deduct_credits(
            test_user.id, db_session, model_id="paper-fast", usage=None
        )
        charged = await _balance(db_session, test_user.id)
        assert charged < seeded  # the setup actually spent something

        result = await ToolRegistry([ExplodingTool()]).execute(
            "boom", {}, _pdf_ctx(test_user, db_session, None)
        )

        assert not result.ok
        assert await _balance(db_session, test_user.id) == charged


async def _balance(db, user_id) -> int:
    row = await db.execute(
        select(UserUsageQuota).where(UserUsageQuota.user_id == user_id)
    )
    return row.scalar_one().credit_balance_millis


def test_registry_exposes_all_five_tools():
    registry = build_chat_tool_registry()

    assert set(registry.names()) == {
        "search_paper",
        "search_collection",
        "read_pages",
        "get_paper_metadata",
        "list_collection_papers",
    }
    schemas = registry.openai_schemas()
    assert all(s["type"] == "function" for s in schemas)
    assert all("parameters" in s["function"] for s in schemas)
