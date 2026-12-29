"""Orchestrates the full RAG pipeline for chat message streaming.

Encapsulates: embedding, indexing, vector search, context building,
citation fetching, message persistence, and LLM streaming.

Services raise custom exceptions, never HTTPException.
Route handlers translate to appropriate HTTP status codes.
"""

import logging
import uuid
from dataclasses import dataclass
from time import perf_counter
from types import SimpleNamespace
from typing import Any, AsyncIterator, Optional

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import events as agent_events
from app.agent.loop import AgentRunner
from app.agent.prompts import build_agent_system_prompt, build_scoped_redirect
from app.agent.tools import ToolContext
from app.agent.tools_chat import build_chat_tool_registry
from app.db.models import (
    ChatConversation,
    ChatMessage,
    Citation,
    Collection,
    Pdf,
    PdfChunk,
    PdfCollection,
    User,
)
from app.core.config import settings
from app.schemas.types import ChatMessageDict, PaperMetadata
from app.services.chat_service import (
    ChatService,
    COLLECTION_SYSTEM_PROMPT,
    _count_tokens,
)
from app.services.config_service import config_service
from app.services.embedding_service import EmbeddingService
from app.services.exceptions import (
    EmbeddingError,
    IndexInProgressError,
    IndexingError,
    LLMRateLimitError,
    QuotaExhaustedError,
    RerankError,
)
from app.services.indexing_service import (
    REQUEST_WAIT_SECONDS,
    IndexingService,
    get_indexing_service,
)
from app.services.llm_service import LLMService, default_model_for
from app.services.pdf_download_service import pdf_download_service
from app.services.quota_service import DEFAULT_TIER, quota_service
from app.services.training_log_service import (
    ScopeType,
    TrainingLogContext,
    TrainingLogService,
    training_log_service,
)
from app.services.provider_errors import own_key_error_message
from app.services.upstream_models_service import tools_flag
from app.services.usage_service import charge_and_record
from app.services.vector_search_service import vector_search_service


logger = logging.getLogger(__name__)


def _generation_config(key_mode: str | None) -> dict:
    """The route's generation_config, rebuilt from the key mode it derived it from.

    Agent replies log into the same training table as classic ones, so leaving
    is_in_house off them would silently split any dataset that filters on it.
    """
    return {"is_in_house": (key_mode or "app") == "app"}


def _format_agent_notes(notes: list[dict]) -> str:
    """Render non-chunk tool observations as context excerpts.

    Metadata and paper-list lookups answer a question outright but return no
    passages, so they need their own place in the assembled context — without
    it, a run that answered by looking something up would compose over nothing
    and report that the answer is not in the context.
    """
    return "\n\n---\n\n".join(
        f"[Lookup: {n['tool']}]\n{n['content']}" for n in notes if n.get("content")
    )


@dataclass
class PreparedContext:
    context: str
    top_chunks: list
    paper_metadata: PaperMetadata | list[PaperMetadata] | None
    context_chunks_payload: list[dict[str, Any]]
    query_embedding: list[float]
    scope_type: ScopeType
    pdf_id: uuid.UUID | None
    collection_id: uuid.UUID | None
    training_chunks_payload: list[dict]
    retrieval_top_k: int
    retrieval_config: dict


@dataclass
class PreparedMessages:
    system_prompt: str
    messages: list[ChatMessageDict]


@dataclass
class AgentScope:
    """Conversation scope resolved before the agent stream starts."""

    scope_type: ScopeType
    scope_label: str
    pdf_row: Optional[Pdf] = None


class ChatOrchestrator:
    """Orchestrates the full RAG pipeline for chat message streaming.

    Accepts optional service instances for dependency injection.
    """

    def __init__(
        self,
        embedding_service: Optional[EmbeddingService] = None,
        llm_service: Optional[LLMService] = None,
        chat_service: Optional[ChatService] = None,
        indexing_service: Optional[IndexingService] = None,
        training_logger: Optional[TrainingLogService] = None,
    ):
        self._embedding_service = embedding_service or EmbeddingService()
        self._llm_service = llm_service or LLMService()
        self._chat_service = chat_service or ChatService(llm_service=self._llm_service)
        self._indexing_service = indexing_service or get_indexing_service(
            pdf_download_service
        )
        self._training_log_service = training_logger or training_log_service

    async def prepare_context(
        self,
        *,
        query: str,
        pdf_id: uuid.UUID | None,
        collection_id: uuid.UUID | None,
        user: User,
        db: AsyncSession,
    ) -> PreparedContext:
        """Embed query, run vector search, build context, fetch citations."""
        query_vector = await self._embedding_service.embed_query(query)

        if pdf_id is not None:
            return await self._prepare_pdf_context(
                query_vector=query_vector,
                query_text=query,
                pdf_id=pdf_id,
                user=user,
                db=db,
            )
        else:
            return await self._prepare_collection_context(
                query_vector=query_vector,
                query_text=query,
                collection_id=collection_id,
                user=user,
                db=db,
            )

    async def _prepare_pdf_context(
        self,
        *,
        query_vector: list,
        query_text: str,
        pdf_id: uuid.UUID,
        user: User,
        db: AsyncSession,
    ) -> PreparedContext:
        pdf_result = await db.execute(
            select(Pdf).where(Pdf.id == pdf_id, Pdf.user_id == user.id)
        )
        pdf_row = pdf_result.scalar_one_or_none()
        if not pdf_row:
            raise ValueError("PDF not found.")

        index_status = await self._indexing_service.get_or_create_status(
            str(pdf_id), str(user.id), db
        )

        try:
            await self._indexing_service.ensure_indexed(
                pdf_row, user, index_status, db, wait_seconds=REQUEST_WAIT_SECONDS
            )
            await db.commit()
        except IndexInProgressError:
            raise
        except (EmbeddingError, IndexingError):
            await db.commit()
            raise

        # Two-stage retrieval (hybrid pool → cross-encoder rerank) when enabled.
        # Falls back to plain hybrid retrieval on any rerank failure so a
        # Cohere/OpenRouter blip never breaks chat.
        top_chunks: list | None = None
        if settings.RERANKER_MODEL:
            from app.services.reranker_service import get_reranker, retrieve_with_rerank

            reranker = get_reranker()
            if reranker is not None:
                try:
                    top_chunks = await retrieve_with_rerank(
                        vector_search_service,
                        reranker,
                        query_text,
                        query_vector,
                        pdf_id,
                        user.id,
                        settings.CHAT_TOP_K_SINGLE_PDF,
                        db,
                    )
                except RerankError:
                    logger.warning(
                        "Rerank failed for pdf %s; falling back to hybrid retrieval",
                        pdf_id,
                    )
        # ``not top_chunks`` (rather than ``is None``) also covers an empty
        # result returned by a *successful* rerank (e.g. an empty candidate
        # pool) — give plain hybrid retrieval a chance before serving no context.
        if not top_chunks:
            top_chunks = await vector_search_service.search_pdf(
                query_vector=query_vector,
                pdf_id=pdf_id,
                user_id=user.id,
                top_k=settings.CHAT_TOP_K_SINGLE_PDF,
                db=db,
                query_text=query_text,
            )
        context_input = [
            {
                "chunk_id": c.chunk_id,
                "page_number": c.page_number,
                "end_page_number": c.end_page_number,
                "content": c.content,
                "section_title": c.section_title,
            }
            for c in top_chunks
        ]
        built_context = self._chat_service.build_context_with_metadata(context_input)
        context = built_context.context

        paper_metadata = await self._fetch_pdf_citation(pdf_id, pdf_row, user, db)

        context_chunks_payload = self._build_chunks_payload(top_chunks)
        training_chunks_payload = self._build_training_chunks_payload(
            top_chunks,
            included_chunk_ids=built_context.included_chunk_ids,
            fallback_pdf_id=str(pdf_id),
            fallback_pdf_title=pdf_row.title,
        )

        return PreparedContext(
            context=context,
            top_chunks=top_chunks,
            paper_metadata=paper_metadata,
            context_chunks_payload=context_chunks_payload,
            query_embedding=query_vector,
            scope_type="single_pdf",
            pdf_id=pdf_id,
            collection_id=None,
            training_chunks_payload=training_chunks_payload,
            retrieval_top_k=settings.CHAT_TOP_K_SINGLE_PDF,
            retrieval_config=self._retrieval_config(
                scope_type="single_pdf",
                top_k=settings.CHAT_TOP_K_SINGLE_PDF,
                query_text=query_text,
            ),
        )

    async def _prepare_collection_context(
        self,
        *,
        query_vector: list,
        query_text: str,
        collection_id: uuid.UUID | None,
        user: User,
        db: AsyncSession,
    ) -> PreparedContext:
        if collection_id is None:
            raise ValueError("Conversation has neither pdf_id nor collection_id.")

        # Two-stage retrieval (hybrid pool → cross-encoder rerank) when enabled.
        # Falls back to plain hybrid retrieval on any rerank failure so a
        # Cohere/OpenRouter blip never breaks collection chat. Mirrors the
        # single-PDF path (_prepare_pdf_context).
        top_chunks: list | None = None
        if settings.RERANKER_MODEL:
            from app.services.reranker_service import (
                get_reranker,
                retrieve_collection_with_rerank,
            )

            reranker = get_reranker()
            if reranker is not None:
                try:
                    top_chunks = await retrieve_collection_with_rerank(
                        vector_search_service,
                        reranker,
                        query_text,
                        query_vector,
                        collection_id,
                        user.id,
                        settings.CHAT_TOP_K_COLLECTION,
                        db,
                    )
                except RerankError:
                    logger.warning(
                        "Rerank failed for collection %s; falling back to hybrid retrieval",
                        collection_id,
                    )
        if not top_chunks:
            top_chunks = await vector_search_service.search_collection(
                query_vector=query_vector,
                collection_id=collection_id,
                user_id=user.id,
                top_k=settings.CHAT_TOP_K_COLLECTION,
                db=db,
                query_text=query_text,
            )
        if not top_chunks:
            raise ValueError("No indexed PDFs found in this collection.")

        context_parts = []
        for c in top_chunks:
            end_page = getattr(c, "end_page_number", None)
            if end_page and end_page > c.page_number:
                page_label = f"Pages {c.page_number}-{end_page}"
            else:
                page_label = f"Page {c.page_number}"
            context_parts.append(f"[{c.pdf_title}, {page_label}]\n{c.content}")
        context = "\n\n---\n\n".join(context_parts)
        included_chunk_ids = [str(c.chunk_id) for c in top_chunks if c.chunk_id]

        paper_metadata = await self._fetch_collection_citations(top_chunks, user, db)

        context_chunks_payload = self._build_chunks_payload(top_chunks)
        training_chunks_payload = self._build_training_chunks_payload(
            top_chunks,
            included_chunk_ids=included_chunk_ids,
        )

        return PreparedContext(
            context=context,
            top_chunks=top_chunks,
            paper_metadata=paper_metadata,
            context_chunks_payload=context_chunks_payload,
            query_embedding=query_vector,
            scope_type="collection",
            pdf_id=None,
            collection_id=collection_id,
            training_chunks_payload=training_chunks_payload,
            retrieval_top_k=settings.CHAT_TOP_K_COLLECTION,
            retrieval_config=self._retrieval_config(
                scope_type="collection",
                top_k=settings.CHAT_TOP_K_COLLECTION,
                query_text=query_text,
            ),
        )

    async def _fetch_pdf_citation(
        self,
        pdf_id: uuid.UUID,
        pdf_row: Pdf,
        user: User,
        db: AsyncSession,
    ) -> PaperMetadata | None:
        citation_result = await db.execute(
            select(Citation).where(
                Citation.pdf_id == pdf_id,
                Citation.user_id == user.id,
            )
        )
        citation_row = citation_result.scalar_one_or_none()
        if citation_row:
            metadata: PaperMetadata = {"title": pdf_row.title}
            if citation_row.authors:
                metadata["authors"] = citation_row.authors
            if citation_row.year:
                metadata["year"] = citation_row.year
            return metadata
        elif pdf_row.title:
            return {"title": pdf_row.title}
        return None

    async def _fetch_collection_citations(
        self,
        top_chunks: list,
        user: User,
        db: AsyncSession,
    ) -> list[PaperMetadata] | None:
        unique_pdf_ids = {c.pdf_id for c in top_chunks if c.pdf_id}
        if not unique_pdf_ids:
            return None

        citation_rows = await db.execute(
            select(Citation).where(
                Citation.pdf_id.in_(unique_pdf_ids),
                Citation.user_id == user.id,
            )
        )
        citation_by_pdf = {str(c.pdf_id): c for c in citation_rows.scalars().all()}

        seen_titles = set()
        metadata_list: list[PaperMetadata] = []
        for c in top_chunks:
            if not c.pdf_id or c.pdf_title in seen_titles:
                continue
            seen_titles.add(c.pdf_title)
            entry: PaperMetadata = {"title": c.pdf_title}
            cit = citation_by_pdf.get(str(c.pdf_id))
            if cit:
                if cit.authors:
                    entry["authors"] = cit.authors
                if cit.year:
                    entry["year"] = cit.year
            metadata_list.append(entry)

        return metadata_list if metadata_list else None

    def _build_chunks_payload(self, top_chunks: list) -> list[dict]:
        return [
            {
                "chunk_id": c.chunk_id,
                "page_number": c.page_number,
                "end_page_number": c.end_page_number,
                "snippet": c.content[:200],
                "section_title": c.section_title,
                "section_level": c.section_level,
                **({"pdf_id": c.pdf_id, "pdf_title": c.pdf_title} if c.pdf_id else {}),
            }
            for c in top_chunks
        ]

    def _build_training_chunks_payload(
        self,
        top_chunks: list,
        *,
        included_chunk_ids: list[str],
        fallback_pdf_id: str | None = None,
        fallback_pdf_title: str | None = None,
    ) -> list[dict]:
        prompt_rank_by_chunk_id = {
            chunk_id: rank for rank, chunk_id in enumerate(included_chunk_ids, 1)
        }
        payload = []
        for retrieval_rank, chunk in enumerate(top_chunks, 1):
            chunk_id = str(chunk.chunk_id) if chunk.chunk_id else None
            prompt_rank = prompt_rank_by_chunk_id.get(chunk_id)
            content = chunk.content or ""
            payload.append(
                {
                    "chunk_id": chunk_id,
                    "pdf_id": (
                        str(chunk.pdf_id)
                        if getattr(chunk, "pdf_id", None)
                        else fallback_pdf_id
                    ),
                    "pdf_title": (
                        chunk.pdf_title
                        if getattr(chunk, "pdf_title", None)
                        else fallback_pdf_title
                    ),
                    "page_number": chunk.page_number,
                    "end_page_number": chunk.end_page_number,
                    "section_title": chunk.section_title,
                    "section_level": chunk.section_level,
                    "retrieval_rank": retrieval_rank,
                    # None, not 0.0: page reads are never scored against the
                    # query, and recording them as zero-relevance would be as
                    # wrong for a downstream reranker as recording them as 1.0.
                    "retrieval_score": (
                        float(chunk.score)
                        if getattr(chunk, "score", None) is not None
                        else None
                    ),
                    "content": content,
                    "snippet": content[:200],
                    "included_in_prompt": prompt_rank is not None,
                    "prompt_rank": prompt_rank,
                }
            )
        return payload

    def _agent_retrieval_config(
        self, *, scope_type: str, top_k: int, steps: int
    ) -> dict:
        """Agent counterpart to _retrieval_config, same keys plus the step count.

        Training rows from both paths land in one table, so anything that
        filters or joins on the classic keys has to find them here too.
        """
        return {
            "scope_type": scope_type,
            "top_k": top_k,
            "mode": "agent",
            "steps": steps,
            "hybrid_semantic_weight": settings.HYBRID_SEMANTIC_WEIGHT,
            "hybrid_keyword_weight": settings.HYBRID_KEYWORD_WEIGHT,
        }

    def _retrieval_config(
        self,
        *,
        scope_type: str,
        top_k: int,
        query_text: str | None,
    ) -> dict:
        return {
            "scope_type": scope_type,
            "top_k": top_k,
            "mode": "hybrid" if query_text else "vector",
            "hybrid_semantic_weight": settings.HYBRID_SEMANTIC_WEIGHT,
            "hybrid_keyword_weight": settings.HYBRID_KEYWORD_WEIGHT,
        }

    async def build_messages(
        self,
        *,
        context: str,
        history: list[ChatMessageDict],
        user_message: str,
        collection_id: uuid.UUID | None,
        paper_metadata: PaperMetadata | list[PaperMetadata] | None,
    ) -> PreparedMessages:
        system_prompt, messages = self._chat_service.build_messages(
            context,
            history,
            user_message,
            base_prompt=COLLECTION_SYSTEM_PROMPT if collection_id else None,
            paper_metadata=paper_metadata,
        )
        return PreparedMessages(
            system_prompt=system_prompt,
            messages=messages,
        )

    async def persist_user_message(
        self,
        *,
        conversation_id: uuid.UUID,
        content: str,
        conv: ChatConversation,
        db: AsyncSession,
    ) -> uuid.UUID:
        message_id = uuid.uuid4()
        user_msg = ChatMessage(
            id=message_id,
            conversation_id=conversation_id,
            role="user",
            content=content,
        )
        db.add(user_msg)
        if not conv.title:
            truncated = content.strip()
            conv.title = truncated[:60] + ("…" if len(truncated) > 60 else "")
        await db.commit()
        return message_id

    async def stream_and_save(
        self,
        *,
        system_prompt: str,
        messages: list[ChatMessageDict],
        provider: str,
        api_key: str,
        model: str | None,
        conversation_id: uuid.UUID,
        context_chunks_payload: list[dict[str, Any]],
        db: AsyncSession,
        training_log_context: TrainingLogContext | None = None,
        user_id: uuid.UUID | None = None,
        key_mode: str | None = None,
        user_tier: str = DEFAULT_TIER,
        agent_steps: list[dict[str, Any]] | None = None,
        mode: str | None = None,
        feature: str = "chat",
    ) -> AsyncIterator[dict[str, Any]]:
        """Stream LLM reply, persist assistant message, yield SSE event dicts.

        When ``user_id``/``key_mode`` are supplied (the route derives them
        from the feature-key resolution), one usage_events row is recorded and
        the call is charged against the user's credits: ``ok`` riding the
        assistant-message commit, ``error`` (with its own best-effort commit)
        when the stream dies rate-limited before any token, and ``ok`` with
        null tokens when it dies mid-stream after tokens were already sent
        (accepted v1 limitation — the provider usage chunk never arrives in
        that case anyway). ``user_tier`` prices that charge; only the error
        branch escapes it, since a 429 produced nothing to pay for.

        ``agent_steps``/``mode`` are set only by the agent path: the step
        trace is persisted onto the message and surfaced on the done event.
        Legacy callers leave them unset and see byte-for-byte the previous
        behavior.
        """
        full_reply: list[str] = []
        assistant_message_id = uuid.uuid4()
        started_at = perf_counter()
        # Set once the call has been recorded *and charged*. The mid-stream
        # rescue below runs for any failure after the success path, including
        # one raised by its own commit, and re-recording there would bill the
        # same provider call a second time.
        usage_settled = False

        async def _record_usage(status: str, latency_ms: int) -> None:
            nonlocal usage_settled
            await charge_and_record(
                db,
                self._llm_service,
                user_id=user_id,
                tier=user_tier,
                feature=feature,
                provider=provider,
                model=model,
                key_mode=key_mode,
                usage=getattr(self._llm_service, "last_stream_usage", None)
                if status == "ok"
                else None,
                latency_ms=latency_ms,
                status=status,
            )
            usage_settled = True

        try:
            try:
                async for token in self._chat_service.stream_reply(
                    system_prompt,
                    messages,
                    provider,
                    api_key,
                    model=model,
                    # One stable OpenCode session per conversation, so every
                    # turn of this chat is recognisably the same session.
                    session_id=str(conversation_id),
                ):
                    full_reply.append(token)
                    yield {"token": token}
            except LLMRateLimitError as exc:
                if user_id is not None:
                    try:
                        await _record_usage(
                            "error", int((perf_counter() - started_at) * 1000)
                        )
                        await db.commit()
                    except Exception:
                        logger.warning(
                            "Failed to record chat usage error event for "
                            "conversation %s",
                            conversation_id,
                            exc_info=True,
                        )
                yield {
                    "error": own_key_error_message(exc)
                    or "Free tier rate limited. Please try again later or use your own API key.",
                    "code": "rate_limited",
                }
                return

            latency_ms = int((perf_counter() - started_at) * 1000)

            msg = ChatMessage(
                id=assistant_message_id,
                conversation_id=conversation_id,
                role="assistant",
                content="".join(full_reply),
                context_chunks=[
                    {
                        "chunk_id": c["chunk_id"],
                        "page_number": c["page_number"],
                        "end_page_number": c.get("end_page_number"),
                        "snippet": c["snippet"],
                        "section_title": c.get("section_title"),
                        "section_level": c.get("section_level"),
                        **(
                            {"pdf_id": c["pdf_id"], "pdf_title": c["pdf_title"]}
                            if c.get("pdf_id")
                            else {}
                        ),
                    }
                    for c in context_chunks_payload
                ],
                agent_steps=agent_steps,
            )
            db.add(msg)
            if user_id is not None:
                # Adds only — rides the assistant-message commit below.
                # Fail-open: even a telemetry bug must not break the reply.
                try:
                    await _record_usage("ok", latency_ms)
                except Exception:
                    logger.warning(
                        "Failed to record chat usage event for conversation %s",
                        conversation_id,
                        exc_info=True,
                    )
            await db.commit()
            assistant_reply = "".join(full_reply)
            logger.info(
                "Saved assistant message for conversation %s (%d chars, %d chunks)",
                conversation_id,
                len(assistant_reply),
                len(context_chunks_payload),
            )

            try:
                self._training_log_service.schedule_interaction_log(
                    training_log_context,
                    assistant_message_id=assistant_message_id,
                    assistant_reply=assistant_reply,
                    latency_ms=latency_ms,
                    token_count=_count_tokens(assistant_reply),
                )
            except Exception:
                logger.exception(
                    "Failed to schedule training data logging for conversation %s",
                    conversation_id,
                )

            done_event: dict = {
                "done": True,
                "message_id": str(assistant_message_id),
                "context_chunks": context_chunks_payload,
            }
            if agent_steps is not None:
                done_event["agent_steps"] = agent_steps
            if mode is not None:
                done_event["mode"] = mode
            yield done_event

        except Exception as exc:
            logger.exception("Streaming error for conversation %s", conversation_id)
            if user_id is not None and full_reply and not usage_settled:
                # Mid-stream failure after tokens reached the client: the
                # call happened and likely billed, so it records as ok with
                # null tokens (v1 limitation). Best-effort own commit; the
                # assistant message may still be pending, and losing it to a
                # rollback is better than losing the charge with it.
                try:
                    await _record_usage("ok", int((perf_counter() - started_at) * 1000))
                    await db.commit()
                except Exception:
                    logger.warning(
                        "Failed to record chat usage event after stream "
                        "failure for conversation %s",
                        conversation_id,
                        exc_info=True,
                    )
            # On the user's own key the failure is theirs to fix (a revoked
            # key, an empty balance), so it says which; on ours it's a retry.
            own_key = own_key_error_message(exc)
            yield {
                "error": own_key or "The answer was interrupted. Try again.",
                "code": "provider_error" if own_key else "stream_error",
            }

    # --- Agent harness entry (plan: 2026-08-24-agentic-chat-harness) ------
    # Nothing outside app/agent knows loop internals; the route keeps talking
    # to this orchestrator. The final answer reuses the one-shot machinery
    # (build_messages → stream_and_save) over the union of retrieved chunks,
    # so citations, persistence, and training logs keep their exact shape.

    @staticmethod
    async def agent_mode_enabled(
        *,
        provider: str,
        model: str | None,
        http_client: httpx.AsyncClient | None = None,
    ) -> bool:
        """Per-request mode selection: native agent loop vs one-shot RAG.

        The loop sends tools, so it runs only where someone vouches for them:

        * our models: the catalog's supports_tools, set from the smoke script;
        * a user's OpenRouter model: OpenRouter's own list says it takes tools;
        * a user's OpenCode model: one of our models is served by the same
          upstream id with tools on. OpenCode's list says nothing about tools.

        Anything else gets one-shot RAG. A loop that fails anyway falls back to
        one-shot (stream_agent_reply), so an optimistic flag costs a retry,
        not an answer.

        AGENT_TEXT_PROTOCOL_ENABLED is deliberately not consulted yet — the
        text-protocol rung is plan Task 7, so supports_tools=false models go
        straight to one-shot until it lands.
        """
        if not settings.AGENT_CHAT_ENABLED:
            return False
        if provider == "opencode":
            return config_service.model_supports_tools(
                model or default_model_for(provider)
            )
        if not model:
            return False
        if provider == "openrouter":
            if http_client is None:
                return False
            return await tools_flag("openrouter", model, http_client) is True
        if provider in ("opencode-go", "opencode-zen"):
            return config_service.upstream_supports_tools(model)
        return False

    async def prepare_agent_run(
        self,
        *,
        pdf_id: uuid.UUID | None,
        collection_id: uuid.UUID | None,
        user: User,
        db: AsyncSession,
    ) -> AgentScope:
        """Pre-stream prep for agent mode: ensure indexing + resolve scope.

        Runs before the StreamingResponse starts so indexing failures keep
        their HTTP status mapping (409 in-progress, 502 failed), exactly like
        prepare_context does for the one-shot path.
        """
        if pdf_id is not None:
            pdf_result = await db.execute(
                select(Pdf).where(Pdf.id == pdf_id, Pdf.user_id == user.id)
            )
            pdf_row = pdf_result.scalar_one_or_none()
            if not pdf_row:
                raise ValueError("PDF not found.")

            index_status = await self._indexing_service.get_or_create_status(
                str(pdf_id), str(user.id), db
            )
            try:
                await self._indexing_service.ensure_indexed(
                    pdf_row, user, index_status, db, wait_seconds=REQUEST_WAIT_SECONDS
                )
                await db.commit()
            except IndexInProgressError:
                raise
            except (EmbeddingError, IndexingError):
                await db.commit()
                raise

            label = f'the paper "{pdf_row.title}"'
            return AgentScope(
                scope_type="single_pdf", scope_label=label, pdf_row=pdf_row
            )

        if collection_id is not None:
            col_result = await db.execute(
                select(Collection).where(
                    Collection.id == collection_id, Collection.user_id == user.id
                )
            )
            col_row = col_result.scalar_one_or_none()
            if not col_row:
                raise ValueError("Collection not found.")

            # Same guard prepare_context applies on the one-shot path. Without
            # it the loop searches an empty collection, gets an honest zero
            # results, and streams a confident "not covered by these papers"
            # instead of the 422 that tells the user to index.
            indexed = await db.execute(
                select(PdfChunk.id)
                .join(PdfCollection, PdfCollection.pdf_id == PdfChunk.pdf_id)
                .where(
                    PdfCollection.collection_id == collection_id,
                    PdfChunk.user_id == user.id,
                )
                .limit(1)
            )
            if indexed.scalar_one_or_none() is None:
                raise ValueError("No indexed PDFs found in this collection.")

            return AgentScope(
                scope_type="collection",
                scope_label=f'the collection "{col_row.name}"',
            )

        raise ValueError("Conversation has neither pdf_id nor collection_id.")

    async def stream_agent_reply(
        self,
        *,
        query: str,
        history: list[ChatMessageDict],
        conversation_id: uuid.UUID,
        pdf_id: uuid.UUID | None,
        collection_id: uuid.UUID | None,
        user: User,
        db: AsyncSession,
        provider: str,
        api_key: str,
        model: str | None,
        scope: AgentScope,
        user_message_id: uuid.UUID | None = None,
        user_id: uuid.UUID | None = None,
        key_mode: str | None = None,
    ) -> AsyncIterator[dict]:
        """Agent-mode SSE generator: typed step events + streamed reply.

        Failure posture (plan § Guardrails): any exception before the first
        streamed token falls back silently onto the one-shot pipeline;
        LLMRateLimitError is the deliberate exception — it surfaces as the
        standard rate-limit event because a one-shot retry would just repeat
        the 429.
        """
        if settings.AGENT_INTENT_GATE_ENABLED:
            gate_summary = await self._intent_gate(
                query=query,
                pdf_id=pdf_id,
                collection_id=collection_id,
                user=user,
                db=db,
            )
            if gate_summary:
                logger.info(
                    "Intent gate short-circuited conversation %s (%s)",
                    conversation_id,
                    gate_summary,
                )
                async for event in self._short_circuit_reply(
                    conversation_id=conversation_id,
                    db=db,
                    scope=scope,
                    summary=gate_summary,
                    kind="intent_gate",
                ):
                    yield event
                return

        tool_context = ToolContext(
            user=user,
            db=db,
            pdf_id=pdf_id,
            collection_id=collection_id,
            embedding_service=self._embedding_service,
            llm_service=self._llm_service,
        )
        runner = AgentRunner(
            llm_service=self._llm_service,
            registry=build_chat_tool_registry(),
        )

        async def _usage_callback(*, status: str, latency_ms: int) -> None:
            if user_id is None:
                return
            # One row *and* one charge per LLM call in the loop, feature="chat"
            # like the one-shot path. Charging per call from real token counts
            # is what makes the agent loop cost what it costs — the old
            # one-unit-per-request reservation plus a settle-up patch could
            # only approximate it. Fail-open by contract.
            await charge_and_record(
                db,
                self._llm_service,
                user_id=user_id,
                tier=user.tier,
                feature="chat",
                provider=provider,
                model=model,
                key_mode=key_mode,
                usage=self._llm_service.last_usage if status == "ok" else None,
                latency_ms=latency_ms,
                status=status,
            )
            # Committed per call, not left pending for the turn. The deduction
            # takes a row lock on user_usage_quotas that is only released at
            # commit, so holding it across a multi-round turn blocks every
            # other charge for this user — bulk summarize fans out on its own
            # sessions — until statement_timeout cancels them and their calls
            # go silently unbilled. The rate-limit branch below commits queued
            # rows for the same reason. The user message is already committed
            # by this point, so this commits the charge and its telemetry row
            # and nothing else.
            try:
                await db.commit()
            except Exception:
                # Fail-open like the rest of the credit path, but the session
                # has to end usable or every later tool call fails with it.
                logger.warning(
                    "Failed to commit agent step usage for conversation %s",
                    conversation_id,
                    exc_info=True,
                )
                await self._safe_rollback(db)

        async def _budget_check() -> bool:
            """Does this user still have credits for another round?

            The route gated once, before round 1, and could not have known how
            many rounds the model would ask for. Committing keeps the row lock
            off the turn's transaction, exactly like the charge above.
            BYOK spends the user's own key, so it is never gated.
            """
            if user_id is None or key_mode != "app":
                return True
            exhausted = False
            try:
                await quota_service.check_credits(user_id, db, tier=user.tier)
            except QuotaExhaustedError:
                exhausted = True
            await db.commit()
            return not exhausted

        try:
            async for event in runner.run(
                system_prompt=build_agent_system_prompt(scope.scope_label),
                user_message=query,
                history=history,
                provider=provider,
                api_key=api_key,
                model=model,
                tool_context=tool_context,
                scope_label=scope.scope_label,
                usage_callback=_usage_callback,
                budget_check=_budget_check,
                session_id=str(conversation_id),
            ):
                yield event
        except LLMRateLimitError as exc:
            # Mirror stream_and_save's rate-limit branch: commit the error
            # usage rows the runner queued, then surface the standard error.
            try:
                await db.commit()
            except Exception:
                logger.warning(
                    "Failed to commit agent rate-limit usage for conversation %s",
                    conversation_id,
                    exc_info=True,
                )
            yield agent_events.error_event(
                own_key_error_message(exc)
                or "Free tier rate limited. Please try again later or use your own API key.",
                "rate_limited",
            )
            return
        except Exception:
            logger.exception(
                "Agent loop failed for conversation %s; falling back to one-shot RAG",
                conversation_id,
            )
            async for event in self._oneshot_fallback(
                query=query,
                history=history,
                conversation_id=conversation_id,
                pdf_id=pdf_id,
                collection_id=collection_id,
                user=user,
                db=db,
                provider=provider,
                api_key=api_key,
                model=model,
                user_message_id=user_message_id,
                user_id=user_id,
                key_mode=key_mode,
            ):
                yield event
            return

        result = runner.result
        if (
            not result.chunks
            and not result.notes
            and result.grounding_calls == 0
            and settings.AGENT_REQUIRE_GROUNDING
        ):
            # Ungrounded finalize: the model declined to consult the scope
            # even after the nudge. The only tool-free answer is the scoped
            # redirect.
            async for event in self._short_circuit_reply(
                conversation_id=conversation_id,
                db=db,
                scope=scope,
                steps=result.steps or None,
                summary="no grounded context after agent run",
                kind="ungrounded_finalize",
            ):
                yield event
            return

        # Grounded runs stream the final answer over whatever the union
        # holds — possibly empty after an honest search that found nothing,
        # which reproduces the one-shot path's empty-context "not covered
        # by this paper" reply instead of a misleading off-topic redirect.
        # With the gate disabled, an ungrounded finalize lands here too,
        # respecting the operator's choice to allow tool-free answers.
        #
        # Guarded like the loop above: this method does real work before it
        # streams anything (context assembly, citation lookups, the training
        # embedding), and an escape from here would end the SSE body with no
        # done and no error event, leaving the client spinning forever.
        streamed = False
        try:
            async for event in self._stream_grounded_reply(
                query=query,
                history=history,
                conversation_id=conversation_id,
                pdf_id=pdf_id,
                collection_id=collection_id,
                user=user,
                db=db,
                provider=provider,
                api_key=api_key,
                model=model,
                user_message_id=user_message_id,
                user_id=user_id,
                key_mode=key_mode,
                scope=scope,
                chunks=result.chunks,
                notes=result.notes,
                steps=result.steps,
            ):
                streamed = streamed or event.get("type") == "token"
                yield event
        except Exception:
            logger.exception(
                "Grounded reply failed for conversation %s", conversation_id
            )
            if streamed:
                # Tokens are already on the wire; the one-shot rescue would
                # append a second answer to the first.
                yield agent_events.error_event(
                    "The answer was interrupted. Try again.", "stream_error"
                )
                return
            # The rescue re-queries; a database failure here would otherwise
            # leave the session needing a rollback and fail it too.
            await self._safe_rollback(db)
            async for event in self._oneshot_fallback(
                query=query,
                history=history,
                conversation_id=conversation_id,
                pdf_id=pdf_id,
                collection_id=collection_id,
                user=user,
                db=db,
                provider=provider,
                api_key=api_key,
                model=model,
                user_message_id=user_message_id,
                user_id=user_id,
                key_mode=key_mode,
            ):
                yield event

    async def _intent_gate(
        self,
        *,
        query: str,
        pdf_id: uuid.UUID | None,
        collection_id: uuid.UUID | None,
        user: User,
        db: AsyncSession,
    ) -> str | None:
        """Optional off-topic pre-gate; returns a summary when short-circuiting.

        Pure max-similarity against the scope's chunk vectors (no keyword
        signal), conservative threshold, and fail-open on any error: mixed
        messages must pass through to the loop, and the gate must never be
        the reason chat breaks.
        """
        threshold = settings.AGENT_INTENT_GATE_MIN_SIMILARITY
        try:
            query_vector = await self._embedding_service.embed_query(query)
            if pdf_id is not None:
                results = await vector_search_service.search_pdf(
                    query_vector=query_vector,
                    pdf_id=pdf_id,
                    user_id=user.id,
                    top_k=1,
                    db=db,
                )
            else:
                results = await vector_search_service.search_collection(
                    query_vector=query_vector,
                    collection_id=collection_id,
                    user_id=user.id,
                    top_k=1,
                    db=db,
                )
        except Exception:
            logger.warning(
                "Intent gate check failed; letting the loop run", exc_info=True
            )
            return None
        if not results:
            # An unindexed scope says nothing about topical relevance.
            return None
        top_score = float(results[0].score or 0.0)
        if top_score < threshold:
            return f"max similarity {top_score:.2f} < {threshold:.2f}"
        return None

    async def _short_circuit_reply(
        self,
        *,
        conversation_id: uuid.UUID,
        db: AsyncSession,
        scope: AgentScope,
        summary: str,
        kind: str,
        steps: list[dict] | None = None,
    ) -> AsyncIterator[dict]:
        """Canned scoped redirect with zero further LLM calls.

        Used by the intent pre-gate (``kind="intent_gate"``, before any call)
        and the zero-grounding finalize (``kind="ungrounded_finalize"``, after
        the loop). The two are different events and must not be reported as
        one: the trace labels intent_gate "Off-scope question", which is a
        false account of a run whose model simply never called a tool.
        Persisted like any assistant message so reload shows it; no training
        log — there was no generation.
        """
        text = build_scoped_redirect(scope.scope_label)
        message_id = uuid.uuid4()
        # Appended, never substituted: when the loop produced steps they are
        # the run's history, and the short circuit is what happened at the end
        # of it. Substituting would drop the reason on exactly the runs where
        # it explains the most.
        gate_steps = [
            *(steps or []),
            {
                "n": (steps[-1].get("n", 0) if steps else 0),
                "kind": kind,
                "status": "short_circuit",
                "summary": summary,
            },
        ]
        db.add(
            ChatMessage(
                id=message_id,
                conversation_id=conversation_id,
                role="assistant",
                content=text,
                context_chunks=[],
                agent_steps=gate_steps,
            )
        )
        try:
            await db.commit()
        except Exception:
            # Announcing a message_id for a row that was never written makes
            # the redirect vanish on the next history refetch, with nothing
            # shown to explain it. Report the failure instead.
            logger.exception(
                "Failed to persist short-circuit reply for conversation %s",
                conversation_id,
            )
            await self._safe_rollback(db)
            yield agent_events.error_event(
                "The answer was interrupted. Try again.", "stream_error"
            )
            return
        yield agent_events.token_event(text)
        yield agent_events.done_event(
            message_id=str(message_id),
            context_chunks=[],
            agent_steps=gate_steps,
            mode="agent",
        )

    @staticmethod
    async def _safe_rollback(db: AsyncSession) -> None:
        """Return the session to a usable state after a failed write."""
        try:
            await db.rollback()
        except Exception:
            logger.warning("Rollback failed", exc_info=True)

    async def _stream_grounded_reply(
        self,
        *,
        query: str,
        history: list[ChatMessageDict],
        conversation_id: uuid.UUID,
        pdf_id: uuid.UUID | None,
        collection_id: uuid.UUID | None,
        user: User,
        db: AsyncSession,
        provider: str,
        api_key: str,
        model: str | None,
        user_message_id: uuid.UUID | None,
        user_id: uuid.UUID | None,
        key_mode: str | None,
        scope: AgentScope,
        chunks: list[dict],
        steps: list[dict],
        notes: list[dict] | None = None,
    ) -> AsyncIterator[dict]:
        """Final answer over the union of tool-retrieved chunks and lookups.

        Deliberately the same assembly as the one-shot path: dedup/rank →
        build_context_with_metadata → build_messages → stream_and_save — so
        the persisted message, citation payload, and training log are
        indistinguishable in shape from a classic reply. That includes the
        per-excerpt paper title in collection scope, which the collection
        prompt's [Short Title, p.N] citation contract reads from the context
        header.
        """
        chunk_objs = [SimpleNamespace(**c) for c in chunks]
        context_input = [
            {
                "chunk_id": c.chunk_id,
                "page_number": c.page_number,
                "end_page_number": c.end_page_number,
                "content": c.content,
                "section_title": c.section_title,
                # Only collection scope needs it: the single-paper prompt cites
                # page numbers alone, and its one title is already in the
                # metadata block.
                **(
                    {"pdf_title": getattr(c, "pdf_title", None)}
                    if collection_id is not None and getattr(c, "pdf_title", None)
                    else {}
                ),
            }
            for c in chunk_objs
        ]
        built = self._chat_service.build_context_with_metadata(context_input)
        context = built.context
        notes_text = _format_agent_notes(notes or [])
        if notes_text:
            context = f"{notes_text}\n\n---\n\n{context}" if context else notes_text

        if scope.pdf_row is not None:
            paper_metadata = await self._fetch_pdf_citation(
                scope.pdf_row.id, scope.pdf_row, user, db
            )
        else:
            paper_metadata = await self._fetch_collection_citations(
                chunk_objs, user, db
            )
        prepared_msgs = await self.build_messages(
            context=context,
            history=history,
            user_message=query,
            collection_id=collection_id,
            paper_metadata=paper_metadata,
        )

        training_log_context = None
        if settings.TRAINING_DATA_LOGGING_ENABLED and user_message_id is not None:
            query_embedding: list = []
            try:
                query_embedding = await self._embedding_service.embed_query(query)
            except EmbeddingError:
                logger.warning(
                    "Agent training-log embedding failed; logging without vector"
                )
            training_log_context = TrainingLogContext(
                user_id=user.id,
                conversation_id=conversation_id,
                user_message_id=user_message_id,
                query_text=query,
                query_embedding=query_embedding,
                embedding_model=EmbeddingService.MODEL,
                embedding_dimensions=EmbeddingService.DIMENSIONS,
                scope_type=scope.scope_type,
                pdf_id=pdf_id,
                collection_id=collection_id,
                retrieved_chunks=self._build_training_chunks_payload(
                    chunk_objs,
                    included_chunk_ids=built.included_chunk_ids,
                    fallback_pdf_id=str(pdf_id) if pdf_id else None,
                    fallback_pdf_title=scope.pdf_row.title if scope.pdf_row else None,
                ),
                retrieval_top_k=len(chunks),
                # v1 logs the final assembled context only; per-step retrieval
                # traces are a later extension (plan § Persistence).
                retrieval_config=self._agent_retrieval_config(
                    scope_type=scope.scope_type,
                    top_k=len(chunks),
                    steps=len(steps),
                ),
                prompt_context=context,
                system_prompt=prepared_msgs.system_prompt,
                prompt_messages=prepared_msgs.messages,
                llm_provider=provider,
                llm_model=model or default_model_for(provider),
                generation_config=_generation_config(key_mode),
                training_eligible=settings.TRAINING_DATA_DEFAULT_ELIGIBLE,
                consent_version=settings.TRAINING_DATA_CONSENT_VERSION,
            )

        async for event in self.stream_and_save(
            system_prompt=prepared_msgs.system_prompt,
            messages=prepared_msgs.messages,
            provider=provider,
            api_key=api_key,
            model=model,
            conversation_id=conversation_id,
            context_chunks_payload=self._build_chunks_payload(chunk_objs),
            db=db,
            training_log_context=training_log_context,
            user_id=user_id,
            key_mode=key_mode,
            user_tier=user.tier,
            agent_steps=steps,
            mode="agent",
        ):
            yield agent_events.typed_event(event)

    async def _oneshot_fallback(
        self,
        *,
        query: str,
        history: list[ChatMessageDict],
        conversation_id: uuid.UUID,
        pdf_id: uuid.UUID | None,
        collection_id: uuid.UUID | None,
        user: User,
        db: AsyncSession,
        provider: str,
        api_key: str,
        model: str | None,
        user_message_id: uuid.UUID | None,
        user_id: uuid.UUID | None,
        key_mode: str | None,
    ) -> AsyncIterator[dict]:
        """Rescue net onto the classic pipeline, tagged ``mode:"oneshot"``.

        The rescue itself can still fail (e.g. embedding down); that yields
        the standard stream error rather than a 500, since headers are
        already sent by the time the agent path runs.
        """
        try:
            prepared = await self.prepare_context(
                query=query,
                pdf_id=pdf_id,
                collection_id=collection_id,
                user=user,
                db=db,
            )
            prepared_msgs = await self.build_messages(
                context=prepared.context,
                history=history,
                user_message=query,
                collection_id=collection_id,
                paper_metadata=prepared.paper_metadata,
            )
        except Exception:
            logger.exception(
                "One-shot fallback failed for conversation %s", conversation_id
            )
            yield agent_events.error_event(
                "The answer was interrupted. Try again.", "stream_error"
            )
            return

        training_log_context = None
        if settings.TRAINING_DATA_LOGGING_ENABLED and user_message_id is not None:
            training_log_context = TrainingLogContext(
                user_id=user.id,
                conversation_id=conversation_id,
                user_message_id=user_message_id,
                query_text=query,
                query_embedding=prepared.query_embedding,
                embedding_model=EmbeddingService.MODEL,
                embedding_dimensions=EmbeddingService.DIMENSIONS,
                scope_type=prepared.scope_type,
                pdf_id=prepared.pdf_id,
                collection_id=prepared.collection_id,
                retrieved_chunks=prepared.training_chunks_payload,
                retrieval_top_k=prepared.retrieval_top_k,
                retrieval_config={**prepared.retrieval_config, "agent_fallback": True},
                prompt_context=prepared.context,
                system_prompt=prepared_msgs.system_prompt,
                prompt_messages=prepared_msgs.messages,
                llm_provider=provider,
                llm_model=model or default_model_for(provider),
                generation_config=_generation_config(key_mode),
                training_eligible=settings.TRAINING_DATA_DEFAULT_ELIGIBLE,
                consent_version=settings.TRAINING_DATA_CONSENT_VERSION,
            )

        async for event in self.stream_and_save(
            system_prompt=prepared_msgs.system_prompt,
            messages=prepared_msgs.messages,
            provider=provider,
            api_key=api_key,
            model=model,
            conversation_id=conversation_id,
            context_chunks_payload=prepared.context_chunks_payload,
            db=db,
            training_log_context=training_log_context,
            user_id=user_id,
            key_mode=key_mode,
            user_tier=user.tier,
            mode="oneshot",
        ):
            yield agent_events.typed_event(event)
