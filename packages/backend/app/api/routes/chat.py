"""Chat routes: conversations, SSE streaming, and semantic search."""

import json
import logging
import re
import uuid

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_current_user,
    get_db,
    get_llm_http_client,
    get_embedding_http_client,
    resolve_api_key_with_quota,
)
from app.core.config import settings
from app.db.models import (
    Annotation,
    AnnotationSet,
    ChatConversation,
    ChatMessage,
    Pdf,
    User,
)
from app.middleware.rate_limit import limiter
from app.services.chat_orchestrator import ChatOrchestrator
from app.services.embedding_service import EmbeddingService
from app.services.exceptions import (
    EmbeddingError,
    IndexInProgressError,
    IndexingError,
    LLMProviderError,
    LLMRateLimitError,
)
from app.services.explain_service import ExplainService
from app.services.llm_service import LLMService, default_model_for
from app.services.provider_errors import own_key_error_message
from app.services.quota_service import quota_service
from app.services.training_log_service import TrainingLogContext
from app.services.vector_search_service import vector_search_service
from app.schemas.chat import (
    ConversationCreate,
    ConversationResponse,
    ExplainRequest,
    ExplainResponse,
    MessageCreate,
    MessageResponse,
    ParaphraseRequest,
    ParaphraseResponse,
    SemanticSearchRequest,
    SemanticSearchResult,
)

logger = logging.getLogger(__name__)

router = APIRouter()


LEGACY_AI_NOTE_BLOCK_RE = re.compile(
    r"(?:^|\n{2,})\[AI Explanation\s*[—-]\s*([^\]]+)\]\s*"
    r"([\s\S]*?)(?=\n{2,}\[AI Explanation\s*[—-]|\s*$)"
)


def _strip_legacy_ai_note_blocks(note_content: str | None) -> str | None:
    if not note_content:
        return None
    user_note = LEGACY_AI_NOTE_BLOCK_RE.sub("", note_content).strip()
    return user_note or None


async def _get_owned_pdf(
    db: AsyncSession,
    pdf_id: uuid.UUID,
    user_id: uuid.UUID,
) -> Pdf:
    result = await db.execute(
        select(Pdf).where(Pdf.id == pdf_id, Pdf.user_id == user_id)
    )
    pdf_row = result.scalar_one_or_none()
    if not pdf_row:
        raise HTTPException(status_code=404, detail="PDF not found.")
    return pdf_row


async def _get_owned_annotation_for_pdf(
    db: AsyncSession,
    annotation_id: uuid.UUID,
    pdf_id: uuid.UUID,
    user_id: uuid.UUID,
) -> Annotation:
    result = await db.execute(
        select(Annotation)
        .join(AnnotationSet, Annotation.set_id == AnnotationSet.id)
        .where(
            Annotation.id == annotation_id,
            AnnotationSet.pdf_id == pdf_id,
            AnnotationSet.user_id == user_id,
        )
    )
    annotation = result.scalar_one_or_none()
    if not annotation:
        raise HTTPException(status_code=404, detail="Annotation not found.")
    return annotation


async def _credits_after_call(user: User, db: AsyncSession, resolution) -> float:
    """Balance to report once an explain/paraphrase call has been charged.

    -1 is the unlimited sentinel the frontend keys its quota hint off
    (``AnnotationContextMenu`` shows the hint only when the number is >= 0).
    A user on their own key is neither gated nor charged, so they have no
    quota row at all: reading the balance back would hand them the tier
    default as a real-looking number that never moves.
    """
    if not resolution.is_in_house:
        return -1.0
    return await quota_service.credits_remaining(user.id, db, tier=user.tier)


@router.post("/conversations", response_model=ConversationResponse, status_code=201)
@limiter.limit(settings.RATE_LIMIT_CHAT_CONVERSATIONS)
async def create_conversation(
    request: Request,
    data: ConversationCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Create a new chat conversation scoped to a PDF or collection."""
    if data.pdf_id is None and data.collection_id is None:
        raise HTTPException(
            status_code=422, detail="Either pdf_id or collection_id is required."
        )

    conv = ChatConversation(
        user_id=current_user.id,
        pdf_id=data.pdf_id,
        collection_id=data.collection_id,
    )
    db.add(conv)
    await db.commit()
    await db.refresh(conv)
    return conv


@router.get("/conversations", response_model=list[ConversationResponse])
@limiter.limit(settings.RATE_LIMIT_CHAT_CONVERSATIONS)
async def list_conversations(
    request: Request,
    pdf_id: uuid.UUID | None = None,
    collection_id: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List conversations for the current user, filtered by pdf_id or collection_id."""
    q = select(ChatConversation).where(ChatConversation.user_id == current_user.id)
    if pdf_id is not None:
        q = q.where(ChatConversation.pdf_id == pdf_id)
    if collection_id is not None:
        q = q.where(ChatConversation.collection_id == collection_id)
    q = q.order_by(ChatConversation.updated_at.desc())
    result = await db.execute(q)
    return result.scalars().all()


@router.get(
    "/conversations/{conversation_id}/messages", response_model=list[MessageResponse]
)
@limiter.limit(settings.RATE_LIMIT_CHAT_CONVERSATIONS)
async def get_messages(
    request: Request,
    conversation_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return full message history for a conversation."""
    conv_result = await db.execute(
        select(ChatConversation).where(
            ChatConversation.id == conversation_id,
            ChatConversation.user_id == current_user.id,
        )
    )
    if not conv_result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Conversation not found.")

    result = await db.execute(
        select(ChatMessage)
        .where(ChatMessage.conversation_id == conversation_id)
        .order_by(ChatMessage.created_at.asc())
    )
    messages = result.scalars().all()

    # Deserialise context_chunks JSONB into ContextChunkResponse-compatible dicts
    out = []
    for msg in messages:
        chunks = None
        if msg.context_chunks:
            chunks = [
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
                for c in msg.context_chunks
            ]
        out.append(
            MessageResponse(
                id=msg.id,
                role=msg.role,
                content=msg.content,
                context_chunks=chunks,
                agent_steps=msg.agent_steps,
                created_at=msg.created_at,
            )
        )
    return out


@router.delete("/conversations/{conversation_id}", status_code=204)
@limiter.limit(settings.RATE_LIMIT_CHAT_CONVERSATIONS)
async def delete_conversation(
    request: Request,
    conversation_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Delete a conversation and all its messages."""
    result = await db.execute(
        select(ChatConversation).where(
            ChatConversation.id == conversation_id,
            ChatConversation.user_id == current_user.id,
        )
    )
    conv = result.scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    await db.execute(
        delete(ChatConversation).where(ChatConversation.id == conversation_id)
    )
    await db.commit()


@router.post("/conversations/{conversation_id}/stream")
@limiter.limit(settings.RATE_LIMIT_AI_GENERATION)
async def stream_message(
    request: Request,
    conversation_id: uuid.UUID,
    data: MessageCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    llm_client: httpx.AsyncClient = Depends(get_llm_http_client),
    embedding_client: httpx.AsyncClient = Depends(get_embedding_http_client),
):
    """Send a chat message and stream the assistant reply via SSE."""
    conv_result = await db.execute(
        select(ChatConversation).where(
            ChatConversation.id == conversation_id,
            ChatConversation.user_id == current_user.id,
        )
    )
    conv = conv_result.scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found.")

    resolution, _quota_result = await resolve_api_key_with_quota(
        current_user, db, "chat"
    )

    # Embeddings always run on the server key: a user's own key pays for the
    # model they picked, not for indexing.
    embedding_svc = EmbeddingService(http_client=embedding_client)
    llm_svc = LLMService(http_client=llm_client)
    orchestrator = ChatOrchestrator(
        embedding_service=embedding_svc,
        llm_service=llm_svc,
    )

    # Agent mode is chosen per request (plan § Architecture): the kill switch
    # plus the catalog's supports_tools flag for the resolved model. Indexing
    # prep happens here — before the StreamingResponse starts — so indexing
    # failures keep their HTTP status mapping on both paths.
    agent_scope = None
    if await ChatOrchestrator.agent_mode_enabled(
        provider=resolution.provider, model=resolution.model, http_client=llm_client
    ):
        try:
            agent_scope = await orchestrator.prepare_agent_run(
                pdf_id=conv.pdf_id,
                collection_id=conv.collection_id,
                user=current_user,
                db=db,
            )
        except EmbeddingError as exc:
            raise HTTPException(status_code=502, detail=f"Embedding failed: {exc}")
        except IndexInProgressError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        except IndexingError as exc:
            raise HTTPException(status_code=502, detail=f"Indexing failed: {exc}")
        except ValueError as exc:
            msg = str(exc)
            if msg == "PDF not found.":
                raise HTTPException(status_code=404, detail=msg)
            raise HTTPException(status_code=422, detail=msg)

    # Prepare RAG context (embedding, indexing, vector search, citations) —
    # one-shot path only; the agent path retrieves inside its tool loop.
    prepared = None
    if agent_scope is None:
        try:
            prepared = await orchestrator.prepare_context(
                query=data.content,
                pdf_id=conv.pdf_id,
                collection_id=conv.collection_id,
                user=current_user,
                db=db,
            )
        except EmbeddingError as exc:
            raise HTTPException(status_code=502, detail=f"Embedding failed: {exc}")
        except IndexInProgressError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        except IndexingError as exc:
            raise HTTPException(status_code=502, detail=f"Indexing failed: {exc}")
        except ValueError as exc:
            msg = str(exc)
            if msg == "PDF not found.":
                raise HTTPException(status_code=404, detail=msg)
            raise HTTPException(status_code=422, detail=msg)

    # Fetch history
    history_result = await db.execute(
        select(ChatMessage)
        .where(ChatMessage.conversation_id == conversation_id)
        .order_by(ChatMessage.created_at.asc())
    )
    history = [
        {"role": m.role, "content": m.content} for m in history_result.scalars().all()
    ]

    # Build LLM messages
    prepared_msgs = None
    if prepared is not None:
        prepared_msgs = await orchestrator.build_messages(
            context=prepared.context,
            history=history,
            user_message=data.content,
            collection_id=conv.collection_id,
            paper_metadata=prepared.paper_metadata,
        )

    # Persist user message
    user_message_id = await orchestrator.persist_user_message(
        conversation_id=conversation_id,
        content=data.content,
        conv=conv,
        db=db,
    )

    training_log_context = None
    if settings.TRAINING_DATA_LOGGING_ENABLED and prepared_msgs is not None:
        effective_model = resolution.model or default_model_for(resolution.provider)
        training_log_context = TrainingLogContext(
            user_id=current_user.id,
            conversation_id=conversation_id,
            user_message_id=user_message_id,
            query_text=data.content,
            query_embedding=prepared.query_embedding,
            embedding_model=EmbeddingService.MODEL,
            embedding_dimensions=EmbeddingService.DIMENSIONS,
            scope_type=prepared.scope_type,
            pdf_id=prepared.pdf_id,
            collection_id=prepared.collection_id,
            retrieved_chunks=prepared.training_chunks_payload,
            retrieval_top_k=prepared.retrieval_top_k,
            retrieval_config=prepared.retrieval_config,
            prompt_context=prepared.context,
            system_prompt=prepared_msgs.system_prompt,
            prompt_messages=prepared_msgs.messages,
            llm_provider=resolution.provider,
            llm_model=effective_model,
            generation_config={"is_in_house": resolution.is_in_house},
            training_eligible=settings.TRAINING_DATA_DEFAULT_ELIGIBLE,
            consent_version=settings.TRAINING_DATA_CONSENT_VERSION,
        )

    # Stream response
    async def event_stream():
        if agent_scope is not None:
            generator = orchestrator.stream_agent_reply(
                query=data.content,
                history=history,
                conversation_id=conversation_id,
                pdf_id=conv.pdf_id,
                collection_id=conv.collection_id,
                user=current_user,
                db=db,
                provider=resolution.provider,
                api_key=resolution.api_key,
                model=resolution.model,
                scope=agent_scope,
                user_message_id=user_message_id,
                user_id=current_user.id,
                key_mode="app" if resolution.is_in_house else "byok",
            )
        else:
            generator = orchestrator.stream_and_save(
                system_prompt=prepared_msgs.system_prompt,
                messages=prepared_msgs.messages,
                provider=resolution.provider,
                api_key=resolution.api_key,
                model=resolution.model,
                conversation_id=conversation_id,
                context_chunks_payload=prepared.context_chunks_payload,
                db=db,
                training_log_context=training_log_context,
                user_id=current_user.id,
                key_mode="app" if resolution.is_in_house else "byok",
                user_tier=current_user.tier,
            )
        async for event in generator:
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/semantic-search", response_model=list[SemanticSearchResult])
@limiter.limit(settings.RATE_LIMIT_SEMANTIC_SEARCH)
async def semantic_search(
    request: Request,
    data: SemanticSearchRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    embedding_client: httpx.AsyncClient = Depends(get_embedding_http_client),
):
    """Search across indexed PDFs using semantic similarity."""
    try:
        embedding_svc = EmbeddingService(http_client=embedding_client)
        query_vector = await embedding_svc.embed_query(data.query)
    except EmbeddingError as exc:
        raise HTTPException(status_code=502, detail=f"Embedding failed: {exc}")

    if data.collection_id is not None:
        results = await vector_search_service.search_collection(
            query_vector=query_vector,
            collection_id=data.collection_id,
            user_id=current_user.id,
            top_k=data.limit * 3,  # over-fetch for dedup
            db=db,
            query_text=data.query,
        )
    else:
        results = await vector_search_service.search_all(
            query_vector=query_vector,
            user_id=current_user.id,
            limit=data.limit,
            db=db,
            query_text=data.query,
        )

    # Convert SearchResult to SemanticSearchResult
    return [
        SemanticSearchResult(
            pdf_id=uuid.UUID(r.pdf_id) if r.pdf_id else None,
            pdf_title=r.pdf_title or "",
            page_number=r.page_number,
            snippet=r.content[:300] if r.content else "",
            score=r.score,
        )
        for r in results
    ]


@router.post("/explain", response_model=ExplainResponse)
@limiter.limit(settings.RATE_LIMIT_AI_GENERATION)
async def explain_annotation(
    request: Request,
    data: ExplainRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    llm_client: httpx.AsyncClient = Depends(get_llm_http_client),
    embedding_client: httpx.AsyncClient = Depends(get_embedding_http_client),
):
    """Explain a highlighted passage using RAG and save it separately from user notes."""
    pdf_row = await _get_owned_pdf(db, data.pdf_id, current_user.id)
    annotation = await _get_owned_annotation_for_pdf(
        db,
        data.annotation_id,
        data.pdf_id,
        current_user.id,
    )
    existing_note_content = (
        annotation.note_content
    )  # capture before any intermediate commit

    resolution, _quota_result = await resolve_api_key_with_quota(
        current_user,
        db,
        "explain_paraphrase",
    )
    provider = resolution.provider
    api_key = resolution.api_key

    # Use explain_service for RAG pipeline (indexing, embedding, search, LLM)
    embedding_svc = EmbeddingService(http_client=embedding_client)
    llm_svc = LLMService(http_client=llm_client)
    local_explain_service = ExplainService(
        embedding_service=embedding_svc,
        llm_service=llm_svc,
    )

    try:
        result = await local_explain_service.explain_with_provider(
            selected_text=data.selected_text,
            page_number=data.page_number,
            pdf_row=pdf_row,
            user=current_user,
            provider=provider,
            api_key=api_key,
            db=db,
            model=resolution.model,
            key_mode="app" if resolution.is_in_house else "byok",
        )
    except LLMRateLimitError as exc:
        raise HTTPException(
            status_code=429,
            detail=own_key_error_message(exc)
            or "Free tier rate limited. Please try again later or use your own API key.",
        )
    except LLMProviderError as exc:
        # Our keys already retried on the fallback; a failure left over there
        # stays an error. On the user's own key it's theirs to fix, so say how.
        own_key = own_key_error_message(exc)
        if own_key is None:
            raise
        raise HTTPException(status_code=502, detail=own_key)
    except IndexInProgressError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except (EmbeddingError, IndexingError) as exc:
        raise HTTPException(status_code=502, detail=f"Explanation failed: {exc}")

    user_note = _strip_legacy_ai_note_blocks(existing_note_content)
    metadata = dict(annotation.ann_metadata or {})
    metadata["ai_explanation"] = {
        "content": result.explanation,
        "generated_at": result.generated_at,
        "context_chunks": result.context_chunks,
    }
    annotation.note_content = user_note
    annotation.ann_metadata = metadata

    await db.commit()

    # Read the balance back rather than echoing the pre-flight gate: the gate
    # ran before the call, so its number is short by exactly this call's charge.
    return ExplainResponse(
        explanation=result.explanation,
        note_content=user_note,
        metadata=metadata,
        credits_remaining=await _credits_after_call(current_user, db, resolution),
    )


@router.post("/paraphrase", response_model=ParaphraseResponse)
@limiter.limit(settings.RATE_LIMIT_AI_GENERATION)
async def paraphrase_annotation(
    request: Request,
    data: ParaphraseRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    llm_client: httpx.AsyncClient = Depends(get_llm_http_client),
):
    """Paraphrase a highlighted passage and save it separately from user notes."""
    annotation = await _get_owned_annotation_for_pdf(
        db,
        data.annotation_id,
        data.pdf_id,
        current_user.id,
    )
    existing_note_content = annotation.note_content

    resolution, _quota_result = await resolve_api_key_with_quota(
        current_user,
        db,
        "explain_paraphrase",
    )
    provider = resolution.provider
    api_key = resolution.api_key

    llm_svc = LLMService(http_client=llm_client)
    local_explain_service = ExplainService(llm_service=llm_svc)

    try:
        result = await local_explain_service.paraphrase_with_provider(
            selected_text=data.selected_text,
            page_number=data.page_number,
            provider=provider,
            api_key=api_key,
            level=data.level,
            model=resolution.model,
            db=db,
            user_id=current_user.id,
            key_mode="app" if resolution.is_in_house else "byok",
            user_tier=current_user.tier,
        )
    except LLMRateLimitError as exc:
        raise HTTPException(
            status_code=429,
            detail=own_key_error_message(exc)
            or "Free tier rate limited. Please try again later or use your own API key.",
        )
    except LLMProviderError as exc:
        # Our keys already retried on the fallback; a failure left over there
        # stays an error. On the user's own key it's theirs to fix, so say how.
        own_key = own_key_error_message(exc)
        if own_key is None:
            raise
        raise HTTPException(status_code=502, detail=own_key)

    user_note = _strip_legacy_ai_note_blocks(existing_note_content)
    metadata = dict(annotation.ann_metadata or {})
    metadata["ai_paraphrase"] = {
        "content": result.paraphrase,
        "generated_at": result.generated_at,
        "level": result.level,
    }
    annotation.note_content = user_note
    annotation.ann_metadata = metadata

    await db.commit()

    return ParaphraseResponse(
        paraphrase=result.paraphrase,
        note_content=user_note,
        metadata=metadata,
        credits_remaining=await _credits_after_call(current_user, db, resolution),
    )
