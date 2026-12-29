"""Everything someone has here, as files that they can read without us."""

import logging
from collections import Counter
from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timezone
from uuid import UUID

import httpx
from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.engine import SessionLocal
from app.db.models import (
    ChatConversation,
    ChatMessage,
    Citation,
    Collection,
    Pdf,
    PdfCollection,
    PdfSummary,
    PdfTag,
    Tag,
    User,
)
from app.modules.account import as_markdown
from app.modules.account.archive import FileNames, ZipStream
from app.modules.collections import Briefing, read_briefing
from app.modules.files import FileMissingError
from app.modules.library import export_bibtex, family_names
from app.modules.reader import HighlightList, read_highlights
from app.services import pdf_files

logger = logging.getLogger(__name__)


class ExportedMessage(BaseModel):
    role: str
    text: str
    sent_at: datetime


class ExportedChat(BaseModel):
    title: str | None
    started_at: datetime
    messages: list[ExportedMessage]


class ExportedSummary(BaseModel):
    tldr: str | None
    problem: str | None
    method: str | None
    dataset: str | None
    result: str | None
    contribution: str | None
    key_claims: list[str] | None


class ExportedPaper(BaseModel):
    id: UUID
    title: str
    authors: str | None
    year: int | None
    doi: str | None
    isbn: str | None
    source_url: str | None
    added_at: datetime
    pages: int | None
    last_page: int | None
    last_read_at: datetime | None
    pdf: str | None = None  # where it is in the ZIP file
    tags: list[str]
    collections: list[UUID]
    bibtex: str | None
    summary: ExportedSummary | None
    highlights: HighlightList
    chats: list[ExportedChat]


class ExportedCollection(BaseModel):
    id: UUID
    name: str
    parent_id: UUID | None
    created_at: datetime
    briefing: Briefing | None
    chats: list[ExportedChat]


class ExportedAccount(BaseModel):
    username: str
    display_name: str | None
    email: str | None
    affiliation: str | None
    research_interests: list[str]
    joined_at: datetime


class Everything(BaseModel):
    """``library.json``."""

    exported_at: datetime
    account: ExportedAccount
    collections: list[ExportedCollection]
    papers: list[ExportedPaper]


async def export_everything(user_id: UUID) -> AsyncIterator[bytes]:
    """The ZIP file, in pieces. No connection is held while someone downloads."""
    now = datetime.now(timezone.utc)
    zip_file = ZipStream()
    names = FileNames()
    missing: list[str] = []

    async with SessionLocal() as db:
        user = await db.get_one(User, user_id)
        everything = Everything(
            exported_at=now,
            account=_account(user),
            collections=await _collections(db, user_id),
            papers=[],
        )
        mine = select(Pdf.id).where(Pdf.user_id == user_id).order_by(Pdf.uploaded_at)
        paper_ids = list(await db.scalars(mine))
        references = await export_bibtex(db, user_id, paper_ids)

    for paper_id in paper_ids:
        async with SessionLocal() as db:
            user = await db.get_one(User, user_id)
            pdf = await db.get(Pdf, paper_id)
            if pdf is None:  # deleted a moment ago
                continue
            paper = await _paper(db, user, pdf)
            await db.commit()  # gives the connection back

            name = names.make(_file_name(paper))
            if pdf_files.has_file(pdf):
                try:
                    _, pieces = await pdf_files.stream(pdf, user, db)
                except (FileMissingError, HTTPException, httpx.HTTPError) as exc:
                    # Deleted there, or we may no longer look into their account.
                    logger.warning("Exporting pdf %s failed: %r", pdf.id, exc)
                    missing.append(paper.title)
                else:
                    paper.pdf = f"papers/{name}.pdf"
                    await db.commit()
                    async for piece in zip_file.add_file(
                        paper.pdf, pieces, paper.added_at
                    ):
                        yield piece
        yield zip_file.add_text(f"notes/{name}.md", as_markdown.paper(paper), now)
        everything.papers.append(paper)

    names = FileNames()
    short_names = _short_names(everything.papers)
    for collection in everything.collections:
        inside = [p for p in everything.papers if collection.id in p.collections]
        text = as_markdown.collection(collection, inside, short_names)
        name = names.make(collection.name)
        yield zip_file.add_text(f"collections/{name}.md", text, now)

    yield zip_file.add_text("references.bib", references, now)
    yield zip_file.add_text(
        "library.json", everything.model_dump_json(indent=2, exclude_none=True), now
    )
    yield zip_file.add_text("README.txt", as_markdown.read_me(now, missing), now)
    yield zip_file.finish()


def _account(user: User) -> ExportedAccount:
    return ExportedAccount(
        username=user.username,
        display_name=user.display_name,
        email=user.email,
        affiliation=user.affiliation,
        research_interests=user.research_interests or [],
        joined_at=user.created_at,
    )


async def _collections(db: AsyncSession, user_id: UUID) -> list[ExportedCollection]:
    rows = await db.scalars(
        select(Collection)
        .where(Collection.user_id == user_id)
        .order_by(Collection.position, Collection.name)
    )
    found: list[ExportedCollection] = []
    for row in rows.all():
        briefing = await read_briefing(db, user_id, row.id)
        found.append(
            ExportedCollection(
                id=row.id,
                name=row.name,
                parent_id=row.parent_id,
                created_at=row.created_at,
                briefing=briefing if briefing.written_at else None,
                chats=await _chats(db, user_id, collection_id=row.id),
            )
        )
    return found


async def _paper(db: AsyncSession, user: User, pdf: Pdf) -> ExportedPaper:
    citation = await db.scalar(select(Citation).where(Citation.pdf_id == pdf.id))
    summary = await db.scalar(select(PdfSummary).where(PdfSummary.pdf_id == pdf.id))
    tags = select(Tag.name).join(PdfTag).where(PdfTag.pdf_id == pdf.id)
    inside = select(PdfCollection.collection_id).where(PdfCollection.pdf_id == pdf.id)
    return ExportedPaper(
        id=pdf.id,
        title=pdf.title,
        authors=citation and citation.authors,
        year=citation and citation.year,
        doi=(citation and citation.doi) or pdf.doi,
        isbn=pdf.isbn,
        source_url=pdf.source_url,
        added_at=pdf.uploaded_at,
        pages=pdf.page_count,
        last_page=pdf.last_page,
        last_read_at=pdf.last_read_at,
        tags=list(await db.scalars(tags.order_by(Tag.name))),
        collections=list(await db.scalars(inside)),
        bibtex=citation and citation.bibtex,
        summary=ExportedSummary.model_validate(summary, from_attributes=True)
        if summary and summary.generated_at
        else None,
        highlights=await read_highlights(db, user, pdf),
        chats=await _chats(db, user.id, pdf_id=pdf.id),
    )


async def _chats(
    db: AsyncSession,
    user_id: UUID,
    *,
    pdf_id: UUID | None = None,
    collection_id: UUID | None = None,
) -> list[ExportedChat]:
    rows = await db.scalars(
        select(ChatConversation)
        .where(
            ChatConversation.user_id == user_id,
            ChatConversation.pdf_id == pdf_id,
            ChatConversation.collection_id == collection_id,
        )
        .order_by(ChatConversation.created_at)
    )
    chats: list[ExportedChat] = []
    for row in rows.all():
        messages = await db.scalars(
            select(ChatMessage)
            .where(ChatMessage.conversation_id == row.id)
            .order_by(ChatMessage.created_at, ChatMessage.id)
        )
        chats.append(
            ExportedChat(
                title=row.title,
                started_at=row.created_at,
                messages=[
                    ExportedMessage(role=m.role, text=m.content, sent_at=m.created_at)
                    for m in messages
                ],
            )
        )
    return [chat for chat in chats if chat.messages]


def _file_name(paper: ExportedPaper) -> str:
    """Devlin 2018 - BERT Pre-training of ..."""
    about = _who_and_when(paper)
    return f"{about} - {paper.title}" if about else paper.title


def _short_names(papers: Sequence[ExportedPaper]) -> dict[UUID, str]:
    """What to call each paper in a sentence. Its title if the rest isn't enough."""
    names = {paper.id: _who_and_when(paper) for paper in papers}
    count = Counter(names.values())
    return {
        paper.id: names[paper.id]
        if names[paper.id] and count[names[paper.id]] == 1
        else paper.title
        for paper in papers
    }


def _who_and_when(paper: ExportedPaper) -> str:
    who = family_names(paper.authors)[:1]
    return " ".join([*who, str(paper.year)]) if who and paper.year else "".join(who)
