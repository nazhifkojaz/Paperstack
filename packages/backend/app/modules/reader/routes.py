"""The reader of the new app, under /v2."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants.colors import COLOR_HEX, ColorName
from app.core.config import settings
from app.core.http_client import HTTPClientState
from app.db.engine import get_db
from app.db.models import Annotation, AnnotationSet, ChatConversation, Pdf, User
from app.middleware.rate_limit import rate_limit
from app.modules.auth import get_current_user
from app.modules.library import own_paper
from app.modules.reader import highlights, passages
from app.modules.reader.highlights import (
    FoundPlace,
    Highlight,
    HighlightChange,
    HighlightColor,
    HighlightList,
    HighlightSet,
    Label,
    Name,
    NewHighlight,
    Section,
)

router = APIRouter()


async def _own_highlight(
    highlight_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Annotation:
    row = await db.get(Annotation, highlight_id)
    set_ = await db.get(AnnotationSet, row.set_id) if row else None
    if row is None or set_ is None or set_.user_id != user.id:
        raise HTTPException(status_code=404, detail="Highlight not found")
    return row


async def _own_conversation(
    conversation_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ChatConversation:
    row = await db.get(ChatConversation, conversation_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return row


async def _own_set(
    set_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> AnnotationSet:
    return await highlights.own_set(db, user.id, set_id)


@router.get("/papers/{paper_id}/sections", response_model=list[Section])
async def list_sections(
    pdf: Pdf = Depends(own_paper), db: AsyncSession = Depends(get_db)
) -> list[Section]:
    """The paper's headings, for PDFs that have no outline of their own."""
    return await highlights.read_sections(db, pdf)


@router.get("/papers/{paper_id}/highlights", response_model=HighlightList)
async def list_highlights(
    pdf: Pdf = Depends(own_paper),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> HighlightList:
    return await highlights.read_highlights(db, user, pdf)


@router.post("/papers/{paper_id}/highlights", response_model=Highlight, status_code=201)
async def add_highlight(
    data: NewHighlight,
    pdf: Pdf = Depends(own_paper),
    db: AsyncSession = Depends(get_db),
) -> Highlight:
    highlight = await highlights.add_highlight(db, pdf, data)
    await db.commit()
    return highlight


@router.post("/papers/{paper_id}/highlights/places", status_code=204)
async def save_highlight_places(
    data: Annotated[list[FoundPlace], Field(min_length=1, max_length=1000)],
    pdf: Pdf = Depends(own_paper),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Save where on the page automatic highlights are."""
    await highlights.save_places(db, pdf, data)
    await db.commit()


@router.patch("/highlights/{highlight_id}", response_model=Highlight)
async def change_highlight(
    data: HighlightChange,
    row: Annotation = Depends(_own_highlight),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Highlight:
    highlight = await highlights.change_highlight(db, row, user.id, data)
    await db.commit()
    return highlight


@router.delete("/highlights/{highlight_id}", status_code=204)
async def delete_highlight(
    row: Annotation = Depends(_own_highlight), db: AsyncSession = Depends(get_db)
) -> None:
    await db.delete(row)
    await db.commit()


class SetName(BaseModel):
    name: Name


@router.post(
    "/papers/{paper_id}/highlight-sets", response_model=HighlightSet, status_code=201
)
async def add_highlight_set(
    data: SetName, pdf: Pdf = Depends(own_paper), db: AsyncSession = Depends(get_db)
) -> HighlightSet:
    row = highlights.new_set(pdf, data.name)
    db.add(row)
    await db.commit()
    return highlights.as_set(row)


@router.patch("/highlight-sets/{set_id}", response_model=HighlightSet)
async def rename_highlight_set(
    data: SetName,
    row: AnnotationSet = Depends(_own_set),
    db: AsyncSession = Depends(get_db),
) -> HighlightSet:
    row.name = data.name
    await db.commit()
    return highlights.as_set(row)


@router.delete("/highlight-sets/{set_id}", status_code=204)
async def delete_highlight_set(
    row: AnnotationSet = Depends(_own_set), db: AsyncSession = Depends(get_db)
) -> None:
    """Delete a set with all its highlights."""
    await db.delete(row)
    await db.commit()


class ColorLabel(BaseModel):
    label: Label


@router.put("/highlight-colors/{color}", response_model=list[HighlightColor])
async def rename_highlight_color(
    color: ColorName,
    data: ColorLabel,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[HighlightColor]:
    """Give a colour another name, in all papers."""
    user.color_labels = {**(user.color_labels or {}), COLOR_HEX[color]: data.label}
    await db.commit()
    return highlights.read_colors(user)


@router.post("/conversations/{conversation_id}/passages")
@rate_limit(settings.RATE_LIMIT_AI_GENERATION)
async def ask_about_passage(
    request: Request,
    data: passages.PassageQuestion,
    conversation: ChatConversation = Depends(_own_conversation),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> StreamingResponse:
    """Explain or paraphrase a passage. Streams the answer like the chat does."""
    pdf = await db.get(Pdf, conversation.pdf_id) if conversation.pdf_id else None
    if pdf is None or pdf.user_id != user.id:
        raise HTTPException(status_code=404, detail="Paper not found")
    highlight = None
    if data.highlight_id:
        highlight = await _own_highlight(data.highlight_id, db, user)
        await highlights.own_set(db, user.id, highlight.set_id, pdf_id=pdf.id)
    events = await passages.answer(
        db,
        user,
        pdf,
        conversation,
        highlight,
        data,
        HTTPClientState.get_llm_client(request.app),
        HTTPClientState.get_embedding_client(request.app),
    )
    return StreamingResponse(
        events,
        media_type="text/event-stream",
        # Without the second one, Nginx keeps the answer until it is complete.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
