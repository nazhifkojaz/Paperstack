"""Explaining and paraphrasing a passage, as a question in the paper's chat."""

import json
from collections.abc import AsyncIterator
from typing import Any, Literal
from uuid import UUID

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Annotation, ChatConversation, Pdf, User
from app.services.api_key_service import ApiKeyResolution, api_key_service
from app.services.chat_orchestrator import ChatOrchestrator
from app.services.embedding_service import EmbeddingService
from app.services.exceptions import (
    ApiKeyNotFoundError,
    EmbeddingError,
    IndexingError,
    IndexInProgressError,
    ModelUnavailableForUser,
    QuotaExhaustedError,
)
from app.services.explain_service import (
    EXPLAIN_SYSTEM_PROMPT,
    PARAPHRASE_LEVEL_INSTRUCTIONS,
    PARAPHRASE_SYSTEM_PROMPT,
)
from app.services.llm_service import LLMService
from app.services.quota_service import quota_service

Task = Literal["explain", "same", "simpler", "plain"]

_QUESTIONS: dict[Task, str] = {
    "explain": "Explain this",
    "same": "Paraphrase this",
    "simpler": "Paraphrase this in simpler words",
    "plain": "Paraphrase this in plain language",
}


class PassageQuestion(BaseModel):
    """What to do with a passage. All but "explain" are ways to paraphrase it."""

    task: Task
    text: str = Field(min_length=1, max_length=4000)
    page: int = Field(ge=1)
    # The answer is also kept with this highlight.
    highlight_id: UUID | None = None


async def answer(
    db: AsyncSession,
    user: User,
    pdf: Pdf,
    conversation: ChatConversation,
    highlight: Annotation | None,
    question: PassageQuestion,
    llm_client: httpx.AsyncClient,
    embedding_client: httpx.AsyncClient,
) -> AsyncIterator[str]:
    """Everything that can be refused is refused here, before the answer starts."""
    access = await _access(db, user)
    orchestrator = ChatOrchestrator(
        embedding_service=EmbeddingService(http_client=embedding_client),
        llm_service=LLMService(http_client=llm_client),
    )
    prompt, sources = await _prompt(orchestrator, db, user, pdf, question)

    asked = _QUESTIONS[question.task]
    if not conversation.title:
        conversation.title = f"{asked}: {question.text}"[:60]
    quote = " ".join(question.text.split())
    await orchestrator.persist_user_message(
        conversation_id=conversation.id,
        content=f"{asked}\n\n> {quote} (p. {question.page})",
        conv=conversation,
        db=db,
    )
    verb = "Explain" if question.task == "explain" else "Paraphrase"
    events = orchestrator.stream_and_save(
        system_prompt=prompt,
        messages=[
            {
                "role": "user",
                "content": f"{verb} this passage from page {question.page}:"
                f'\n\n"{question.text}"',
            }
        ],
        provider=access.provider,
        api_key=access.api_key,
        model=access.model,
        conversation_id=conversation.id,
        context_chunks_payload=sources,
        db=db,
        user_id=user.id,
        key_mode="app" if access.is_in_house else "byok",
        user_tier=user.tier,
        feature="explain_paraphrase",
    )
    return _stream(db, events, highlight, question.task)


async def _access(db: AsyncSession, user: User) -> ApiKeyResolution:
    try:
        access = await api_key_service.resolve_for_feature(
            user, db, "explain_paraphrase"
        )
        if access.is_in_house:
            await quota_service.check_credits(user.id, db, tier=user.tier)
    except (QuotaExhaustedError, ApiKeyNotFoundError) as exc:
        raise HTTPException(status_code=402, detail=str(exc)) from exc
    except ModelUnavailableForUser as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await db.commit()
    return access


async def _prompt(
    orchestrator: ChatOrchestrator,
    db: AsyncSession,
    user: User,
    pdf: Pdf,
    question: PassageQuestion,
) -> tuple[str, list[dict[str, Any]]]:
    """The instructions, and the passages of the paper that go with them."""
    if question.task != "explain":
        level = PARAPHRASE_LEVEL_INSTRUCTIONS[question.task]
        return f"{PARAPHRASE_SYSTEM_PROMPT}\n\n{level}", []
    try:
        found = await orchestrator.prepare_context(
            query=question.text, pdf_id=pdf.id, collection_id=None, user=user, db=db
        )
    except IndexInProgressError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (EmbeddingError, IndexingError) as exc:
        raise HTTPException(
            status_code=502, detail="This paper can't be searched at the moment."
        ) from exc
    prompt = f"{EXPLAIN_SYSTEM_PROMPT}\n\n## Context from the paper:\n\n{found.context}"
    return prompt, found.context_chunks_payload


async def _stream(
    db: AsyncSession,
    events: AsyncIterator[dict[str, Any]],
    highlight: Annotation | None,
    task: Task,
) -> AsyncIterator[str]:
    """The events as the chat sends them (see app/agent/events.py)."""
    written: list[str] = []
    async for event in events:
        if "token" in event:
            written.append(event["token"])
        if highlight is not None and event.get("done"):
            await _keep(db, highlight, task, "".join(written))
        yield f"data: {json.dumps(event)}\n\n"


async def _keep(db: AsyncSession, highlight: Annotation, task: Task, text: str) -> None:
    # A note may have been typed, or the highlight deleted, while this was written.
    row = await db.get(Annotation, highlight.id, populate_existing=True)
    if row is None:
        return
    name = "ai_explanation" if task == "explain" else "ai_paraphrase"
    kept = {"content": text} if task == "explain" else {"content": text, "level": task}
    row.ann_metadata = {**(row.ann_metadata or {}), name: kept}
    await db.commit()
