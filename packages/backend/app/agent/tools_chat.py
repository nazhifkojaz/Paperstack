"""Chat tool implementations: read-only retrieval over the conversation scope.

Every tool derives its scope from ``ToolContext`` (set server-side from the
conversation row) and ignores any scope-ish ids in its arguments. Scope
mismatches return error results — the model can see all five schemas in any
conversation, so a collection tool invoked in a paper chat degrades into a
correctable error instead of a protocol failure.
"""

from __future__ import annotations

import json
import logging

from sqlalchemy import select

from app.agent.tools import ToolContext, ToolRegistry, ToolResult, error_result
from app.core.config import settings
from app.db.models import Citation, Pdf, PdfChunk, PdfCollection

logger = logging.getLogger(__name__)

DEFAULT_TOP_K = 5
MAX_TOP_K = 10
MAX_PAGE_SPAN = 20
MAX_READ_CHUNKS = 40


def _clamp_top_k(raw) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_TOP_K
    return max(1, min(MAX_TOP_K, value))


def _coerce_page(raw) -> int | None:
    """A page number, or None if the argument is not one.

    Stricter than ``int()``: booleans and non-integral floats are rejected
    rather than silently becoming page 1 or the floor of the value, and the
    caller distinguishes "absent" from "not a page" itself.
    """
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if value != int(value):
        return None
    return int(value)


def _chunk_payload(result) -> dict:
    """Canonical chunk dict: one shape for tool output, union, and context."""
    return {
        "chunk_id": str(result.chunk_id) if result.chunk_id else None,
        "content": result.content,
        "page_number": result.page_number,
        "end_page_number": getattr(result, "end_page_number", None),
        "section_title": getattr(result, "section_title", None),
        "section_level": getattr(result, "section_level", None),
        "score": float(getattr(result, "score", 0.0) or 0.0),
        "pdf_id": str(result.pdf_id) if getattr(result, "pdf_id", None) else None,
        "pdf_title": getattr(result, "pdf_title", None),
    }


def _pages_summary(chunks: list[dict]) -> str:
    if not chunks:
        return "0 chunks"
    pages = sorted({c["page_number"] for c in chunks})
    span = (
        f"pages {pages[0]}–{pages[-1]}" if pages[0] != pages[-1] else f"page {pages[0]}"
    )
    return f"{len(chunks)} chunks, {span}"


def _chunks_result(
    chunks: list[dict], summary: str, truncated: dict | None = None
) -> ToolResult:
    payload: dict = {"chunks": chunks}
    if truncated:
        payload["truncated"] = truncated
    return ToolResult(
        ok=True,
        content=json.dumps(payload),
        summary=summary,
        chunks=chunks,
    )


async def _search_with_rerank(search_fn, query: str, query_vector: list, top_k: int):
    """Two-stage retrieval when a reranker is configured, mirroring the
    one-shot orchestrator path; plain hybrid otherwise. Rerank blips degrade
    to hybrid rather than failing the tool."""
    if settings.RERANKER_MODEL:
        from app.services.reranker_service import get_reranker, RerankError

        reranker = get_reranker()
        if reranker is not None:
            try:
                return await search_fn(query, query_vector, top_k, reranker)
            except RerankError:
                logger.warning("Agent tool rerank failed; falling back to hybrid")
    return None


class SearchPaperTool:
    name = "search_paper"
    description = (
        "Semantic and keyword search over this paper. Best with focused queries; "
        "rewrite or narrow the query when results look thin."
    )
    parameters = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What to look for."},
            "top_k": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_TOP_K,
                "description": f"Chunks to return (default {DEFAULT_TOP_K}).",
            },
        },
        "required": ["query"],
    }
    grounding = True

    async def run(self, args: dict, ctx: ToolContext) -> ToolResult:
        if ctx.pdf_id is None:
            return error_result(
                "search_paper is only available in a single-paper conversation; "
                "use search_collection."
            )
        query = str(args.get("query") or "").strip()
        if not query:
            return error_result("query is required")
        if ctx.embedding_service is None:
            return error_result("no embedding service configured")
        top_k = _clamp_top_k(args.get("top_k"))

        try:
            query_vector = await ctx.embedding_service.embed_query(query)
        except Exception as exc:  # EmbeddingError plus transport blips
            return error_result(f"embedding failed: {exc}")

        from app.services.vector_search_service import vector_search_service

        async def _reranked(q: str, qv: list, k: int, reranker):
            from app.services.reranker_service import retrieve_with_rerank

            return await retrieve_with_rerank(
                vector_search_service,
                reranker,
                q,
                qv,
                ctx.pdf_id,
                ctx.user.id,
                k,
                ctx.db,
            )

        results = await _search_with_rerank(_reranked, query, query_vector, top_k)
        # ``not results`` (rather than ``is None``) also covers an empty
        # result from a *successful* rerank — same fallback rule as the
        # one-shot orchestrator path.
        if not results:
            results = await vector_search_service.search_pdf(
                query_vector=query_vector,
                pdf_id=ctx.pdf_id,
                user_id=ctx.user.id,
                top_k=top_k,
                db=ctx.db,
                query_text=query,
            )
        chunks = [_chunk_payload(r) for r in results]
        return _chunks_result(chunks, _pages_summary(chunks))


class SearchCollectionTool:
    name = "search_collection"
    description = (
        "Semantic and keyword search across every indexed paper in this "
        "collection. Results are labelled with their paper title."
    )
    parameters = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What to look for."},
            "top_k": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_TOP_K,
                "description": f"Chunks to return (default {DEFAULT_TOP_K}).",
            },
        },
        "required": ["query"],
    }
    grounding = True

    async def run(self, args: dict, ctx: ToolContext) -> ToolResult:
        if ctx.collection_id is None:
            return error_result(
                "search_collection is only available in a collection conversation; "
                "use search_paper."
            )
        query = str(args.get("query") or "").strip()
        if not query:
            return error_result("query is required")
        if ctx.embedding_service is None:
            return error_result("no embedding service configured")
        top_k = _clamp_top_k(args.get("top_k"))

        try:
            query_vector = await ctx.embedding_service.embed_query(query)
        except Exception as exc:  # EmbeddingError plus transport blips
            return error_result(f"embedding failed: {exc}")

        from app.services.vector_search_service import vector_search_service

        async def _reranked(q: str, qv: list, k: int, reranker):
            from app.services.reranker_service import retrieve_collection_with_rerank

            return await retrieve_collection_with_rerank(
                vector_search_service,
                reranker,
                q,
                qv,
                ctx.collection_id,
                ctx.user.id,
                k,
                ctx.db,
            )

        results = await _search_with_rerank(_reranked, query, query_vector, top_k)
        # ``not results`` (rather than ``is None``) also covers an empty
        # result from a *successful* rerank — same fallback rule as the
        # one-shot orchestrator path.
        if not results:
            results = await vector_search_service.search_collection(
                query_vector=query_vector,
                collection_id=ctx.collection_id,
                user_id=ctx.user.id,
                top_k=top_k,
                db=ctx.db,
                query_text=query,
            )
        chunks = [_chunk_payload(r) for r in results]
        return _chunks_result(chunks, _pages_summary(chunks))


class ReadPagesTool:
    name = "read_pages"
    description = (
        "Read the indexed text of a page range from this paper, in order. Use "
        "after a search to follow up on a specific passage or section."
    )
    parameters = {
        "type": "object",
        "properties": {
            "page_start": {"type": "integer", "description": "First page (1-based)."},
            "page_end": {"type": "integer", "description": "Last page (optional)."},
        },
        "required": ["page_start"],
    }
    grounding = True

    async def run(self, args: dict, ctx: ToolContext) -> ToolResult:
        if ctx.pdf_id is None:
            return error_result(
                "read_pages is only available in a single-paper conversation."
            )
        page_start = _coerce_page(args.get("page_start"))
        if page_start is None:
            return error_result("page_start must be an integer")
        # page_end is optional, and models doing strict schema completion send
        # optional properties as an explicit null — which is "absent", not a
        # bad value.
        raw_end = args.get("page_end")
        page_end = page_start if raw_end is None else _coerce_page(raw_end)
        if page_end is None:
            return error_result("page_end must be an integer")
        if page_start < 1 or page_end < page_start:
            return error_result("page range must satisfy 1 <= page_start <= page_end")
        if page_end - page_start + 1 > MAX_PAGE_SPAN:
            return error_result(
                f"page span too wide; read at most {MAX_PAGE_SPAN} pages at a time"
            )

        # One row over the cap, so a range that exceeds it can be reported as
        # truncated instead of silently answering about the pages it reached.
        rows = list(
            (
                await ctx.db.execute(
                    select(PdfChunk)
                    .where(
                        PdfChunk.pdf_id == ctx.pdf_id,
                        PdfChunk.user_id == ctx.user.id,
                        PdfChunk.page_number <= page_end,
                        PdfChunk.end_page_number >= page_start,
                    )
                    .order_by(PdfChunk.chunk_index)
                    .limit(MAX_READ_CHUNKS + 1)
                )
            )
            .scalars()
            .all()
        )
        capped = len(rows) > MAX_READ_CHUNKS
        rows = rows[:MAX_READ_CHUNKS]
        chunks = [
            {
                "chunk_id": str(row.id),
                "content": row.content,
                "page_number": row.page_number,
                "end_page_number": row.end_page_number,
                "section_title": row.section_title,
                "section_level": row.section_level,
                # Explicitly unscored: these chunks were selected by page, never
                # ranked against a query. A stand-in relevance score here would
                # outrank real search hits downstream and mislabel training rows.
                "score": None,
                "pdf_id": str(row.pdf_id),
                "pdf_title": None,
            }
            for row in rows
        ]
        if not chunks:
            return error_result(
                f"no indexed text on pages {page_start}–{page_end} of this paper"
            )
        summary = _pages_summary(chunks)
        if not capped:
            return _chunks_result(chunks, summary)
        last_page = max(c["end_page_number"] or c["page_number"] for c in chunks)
        return _chunks_result(
            chunks,
            f"{summary} (capped at {MAX_READ_CHUNKS} chunks)",
            truncated={
                "returned_through_page": last_page,
                "requested_through_page": page_end,
                "note": (
                    f"This range is denser than the {MAX_READ_CHUNKS}-chunk read "
                    f"limit; text past page {last_page} was not returned. Read a "
                    "narrower range to see the rest."
                ),
            },
        )


class GetPaperMetadataTool:
    name = "get_paper_metadata"
    description = (
        "Bibliographic metadata of this paper: title, authors, year, DOI, "
        "abstract when known. Cheap — use it for 'what paper is this?' style "
        "questions instead of searching."
    )
    parameters = {"type": "object", "properties": {}}
    grounding = True

    async def run(self, args: dict, ctx: ToolContext) -> ToolResult:
        if ctx.pdf_id is None:
            return error_result(
                "get_paper_metadata is only available in a single-paper "
                "conversation; use list_collection_papers."
            )
        pdf_row = (
            await ctx.db.execute(
                select(Pdf).where(Pdf.id == ctx.pdf_id, Pdf.user_id == ctx.user.id)
            )
        ).scalar_one_or_none()
        if pdf_row is None:
            return error_result("paper not found in your library")

        citation = (
            await ctx.db.execute(
                select(Citation).where(
                    Citation.pdf_id == ctx.pdf_id, Citation.user_id == ctx.user.id
                )
            )
        ).scalar_one_or_none()

        metadata: dict = {"title": pdf_row.title}
        if citation is not None:
            if citation.authors:
                metadata["authors"] = citation.authors
            if citation.year:
                metadata["year"] = citation.year
            csl = citation.csl_json if isinstance(citation.csl_json, dict) else {}
            abstract = csl.get("abstract")
            if isinstance(abstract, str) and abstract.strip():
                metadata["abstract"] = abstract.strip()[:1500]
        if pdf_row.doi:
            metadata["doi"] = pdf_row.doi
        if pdf_row.page_count:
            metadata["page_count"] = pdf_row.page_count

        return ToolResult(
            ok=True,
            content=json.dumps(metadata),
            summary=f"metadata: {pdf_row.title[:60]}",
        )


class ListCollectionPapersTool:
    name = "list_collection_papers"
    description = (
        "Every paper in this collection with its title (and page count/DOI when "
        "known). Use it to see what the collection covers before searching."
    )
    parameters = {"type": "object", "properties": {}}
    grounding = True

    async def run(self, args: dict, ctx: ToolContext) -> ToolResult:
        if ctx.collection_id is None:
            return error_result(
                "list_collection_papers is only available in a collection conversation."
            )
        rows = (
            (
                await ctx.db.execute(
                    select(Pdf)
                    .join(PdfCollection, PdfCollection.pdf_id == Pdf.id)
                    .where(
                        PdfCollection.collection_id == ctx.collection_id,
                        Pdf.user_id == ctx.user.id,
                    )
                    .order_by(Pdf.title)
                )
            )
            .scalars()
            .all()
        )
        papers = [
            {
                "pdf_id": str(row.id),
                "title": row.title,
                **({"page_count": row.page_count} if row.page_count else {}),
                **({"doi": row.doi} if row.doi else {}),
            }
            for row in rows
        ]
        return ToolResult(
            ok=True,
            content=json.dumps({"papers": papers}),
            summary=f"{len(papers)} papers in collection",
        )


def build_chat_tool_registry() -> ToolRegistry:
    """All five chat tools; scope is enforced inside each tool."""
    return ToolRegistry(
        [
            SearchPaperTool(),
            SearchCollectionTool(),
            ReadPagesTool(),
            GetPaperMetadataTool(),
            ListCollectionPapersTool(),
        ]
    )
