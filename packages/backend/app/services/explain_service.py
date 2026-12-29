"""Service for explaining annotations using RAG.

This service handles the complete workflow for explaining highlighted passages:
1. Ensure PDF is indexed (lazy indexing)
2. Embed the selected text as query
3. Vector search for relevant context
4. Build prompt and call LLM

Services raise custom exceptions, never HTTPException.
Route handlers translate to appropriate HTTP status codes.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from time import perf_counter
from typing import Any, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Pdf, User
from app.core.config import settings
from app.schemas.types import ContextChunkDict
from app.services.chat_service import ChatService
from app.services.embedding_service import EmbeddingService
from app.services.indexing_service import (
    REQUEST_WAIT_SECONDS,
    IndexingService,
    get_indexing_service,
)
from app.services.llm_service import LLMService
from app.services.pdf_download_service import pdf_download_service
from app.services.quota_service import DEFAULT_TIER
from app.services.usage_service import charge_and_record
from app.services.vector_search_service import vector_search_service


logger = logging.getLogger(__name__)


EXPLAIN_SYSTEM_PROMPT = (
    "You are a research assistant. Explain the following highlighted passage "
    "from an academic paper in clear, concise language. "
    "Use the context excerpts provided to enrich your explanation — include why "
    "the passage matters and how it connects to the paper's broader argument. "
    "Keep the explanation under 200 words. Use plain language. "
    "You may use **bold** for key terms. Cite page numbers as [p.N] when relevant."
)

PARAPHRASE_SYSTEM_PROMPT = (
    "You are a precise academic writing assistant. Paraphrase the highlighted "
    "passage without adding interpretation, claims, examples, citations, or "
    "outside context. Preserve the original meaning, technical terms, hedging, "
    "and scope. Return only the paraphrase."
)

PARAPHRASE_LEVEL_INSTRUCTIONS = {
    "same": (
        "Use the same technical level as the original passage while changing "
        "the wording and sentence structure."
    ),
    "simpler": (
        "Use simpler wording than the original passage while keeping important "
        "academic terms when replacing them would change the meaning."
    ),
    "plain": (
        "Use beginner-friendly plain language while preserving the original "
        "meaning and avoiding extra explanation."
    ),
}


@dataclass
class ExplainResult:
    explanation: str
    context_chunks: list[ContextChunkDict]
    generated_at: str


@dataclass
class ParaphraseResult:
    paraphrase: str
    generated_at: str
    level: str


class ExplainService:
    """Service for explaining highlighted passages using RAG.

    Accepts optional service instances for dependency injection.
    """

    def __init__(
        self,
        embedding_service: Optional[EmbeddingService] = None,
        llm_service: Optional[LLMService] = None,
        chat_service: Optional[ChatService] = None,
        indexing_service: Optional[IndexingService] = None,
    ):
        self._embedding_service = embedding_service or EmbeddingService()
        self._llm_service = llm_service or LLMService()
        self._chat_service = chat_service or ChatService()
        self._indexing_service = indexing_service or get_indexing_service(
            pdf_download_service
        )

    async def _call_provider(
        self,
        provider: str,
        api_key: str,
        system_prompt: str,
        user_prompt: str,
        model: Optional[str] = None,
    ) -> str:
        kwargs: dict[str, Any] = {
            "system_prompt": system_prompt,
            "user_prompt": user_prompt,
            "api_key": api_key,
            "model": model,
        }
        if settings.OPENROUTER_REASONING_ENABLED:
            kwargs["reasoning_effort"] = settings.OPENROUTER_REASONING_EFFORT
        return await self._llm_service.call_llm(provider, **kwargs)

    async def _record_usage(
        self,
        db: Optional[AsyncSession],
        user_id: Optional[uuid.UUID],
        key_mode: Optional[str],
        provider: str,
        model: Optional[str],
        usage,
        latency_ms: int,
        status: str = "ok",
        *,
        tier: str = DEFAULT_TIER,
    ) -> None:
        """Record one explain_paraphrase usage event and charge its credits.

        A missing ``key_mode`` records nothing, matching the other three charge
        sites: the column is not nullable, so recording one anyway would have
        to invent a value, and "app" is the one that bills.

        On success the row and the deduction ride the caller's commit; on the
        error path the caller commits explicitly (nothing else is pending by
        then, and an error is not charged anyway). Fail-open end to end: even a
        telemetry or accounting bug must never break the explain/paraphrase
        call.
        """
        if db is None or user_id is None or key_mode is None:
            return
        try:
            await charge_and_record(
                db,
                self._llm_service,
                user_id=user_id,
                tier=tier,
                feature="explain_paraphrase",
                provider=provider,
                model=model,
                key_mode=key_mode,
                usage=usage,
                latency_ms=latency_ms,
                status=status,
            )
        except Exception:
            logger.warning(
                "Failed to record explain_paraphrase usage event", exc_info=True
            )

    async def explain_with_provider(
        self,
        selected_text: str,
        page_number: int,
        pdf_row: Pdf,
        user: User,
        provider: str,
        api_key: str,
        db: AsyncSession,
        model: Optional[str] = None,
        key_mode: Optional[str] = None,
    ) -> ExplainResult:
        """Generate explanation with explicit provider and API key. Main entry point for routes."""
        index_status = await self._indexing_service.get_or_create_status(
            str(pdf_row.id), str(user.id), db
        )

        try:
            await self._indexing_service.ensure_indexed(
                pdf_row, user, index_status, db, wait_seconds=REQUEST_WAIT_SECONDS
            )
            await db.commit()
        except Exception:
            await db.commit()
            raise

        query_vector = await self._embedding_service.embed_query(selected_text)

        # Vector search for context (top 4 — tighter than chat's 6)
        top_chunks = await vector_search_service.search_pdf(
            query_vector=query_vector,
            pdf_id=pdf_row.id,
            user_id=user.id,
            top_k=settings.EXPLAIN_TOP_K,
            db=db,
            query_text=selected_text,
        )

        context = self._chat_service.build_context(
            [
                {
                    "page_number": c.page_number,
                    "end_page_number": c.end_page_number,
                    "content": c.content,
                }
                for c in top_chunks
            ]
        )

        system_prompt = (
            EXPLAIN_SYSTEM_PROMPT + "\n\n## Context from the paper:\n\n" + context
        )
        user_message = (
            f'Explain this passage from page {page_number}:\n\n"{selected_text}"'
        )

        llm_started = perf_counter()
        try:
            explanation = await self._call_provider(
                provider=provider,
                api_key=api_key,
                system_prompt=system_prompt,
                user_prompt=user_message,
                model=model,
            )
        except Exception:
            # Telemetry only — the original exception propagates untouched.
            try:
                await self._record_usage(
                    db,
                    user.id,
                    key_mode,
                    provider,
                    model,
                    None,
                    int((perf_counter() - llm_started) * 1000),
                    status="error",
                    tier=user.tier,
                )
                await db.commit()
            except Exception:
                logger.warning(
                    "Failed to record explain usage error event", exc_info=True
                )
            raise

        await self._record_usage(
            db,
            user.id,
            key_mode,
            provider,
            model,
            getattr(self._llm_service, "last_usage", None),
            int((perf_counter() - llm_started) * 1000),
            tier=user.tier,
        )

        context_chunks_payload = [
            {
                "chunk_id": c.chunk_id,
                "page_number": c.page_number,
                "snippet": c.content[:200],
            }
            for c in top_chunks
        ]

        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        return ExplainResult(
            explanation=explanation,
            context_chunks=context_chunks_payload,
            generated_at=timestamp,
        )

    async def paraphrase_with_provider(
        self,
        selected_text: str,
        page_number: int,
        provider: str,
        api_key: str,
        level: str = "same",
        model: Optional[str] = None,
        db: Optional[AsyncSession] = None,
        user_id: Optional[uuid.UUID] = None,
        key_mode: Optional[str] = None,
        user_tier: str = DEFAULT_TIER,
    ) -> ParaphraseResult:
        """Generate a paraphrase with explicit provider and API key.

        ``db``/``user_id``/``key_mode``/``user_tier`` are optional telemetry
        and billing context; when ``db``/``user_id`` are omitted (legacy
        callers) no usage event is recorded and nothing is charged.
        """
        normalized_level = level if level in PARAPHRASE_LEVEL_INSTRUCTIONS else "same"
        system_prompt = (
            PARAPHRASE_SYSTEM_PROMPT
            + "\n\n"
            + PARAPHRASE_LEVEL_INSTRUCTIONS[normalized_level]
        )
        user_message = (
            f'Paraphrase this passage from page {page_number}:\n\n"{selected_text}"'
        )

        llm_started = perf_counter()
        try:
            paraphrase = await self._call_provider(
                provider=provider,
                api_key=api_key,
                system_prompt=system_prompt,
                user_prompt=user_message,
                model=model,
            )
        except Exception:
            try:
                if db is not None:
                    await self._record_usage(
                        db,
                        user_id,
                        key_mode,
                        provider,
                        model,
                        None,
                        int((perf_counter() - llm_started) * 1000),
                        status="error",
                        tier=user_tier,
                    )
                    await db.commit()
            except Exception:
                logger.warning(
                    "Failed to record paraphrase usage error event", exc_info=True
                )
            raise

        await self._record_usage(
            db,
            user_id,
            key_mode,
            provider,
            model,
            getattr(self._llm_service, "last_usage", None),
            int((perf_counter() - llm_started) * 1000),
            tier=user_tier,
        )

        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        return ParaphraseResult(
            paraphrase=paraphrase,
            generated_at=timestamp,
            level=normalized_level,
        )
