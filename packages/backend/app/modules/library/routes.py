"""The library of the new app, under /v2."""

import logging
from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.http_client import HTTPClientState
from app.db.engine import get_db
from app.db.models import Collection, CollectionInsight, Pdf, PdfCollection, User
from app.middleware.rate_limit import rate_limit
from app.modules.auth import get_current_user
from app.modules.library import adding, details, papers, passages
from app.modules.library.details import PaperDetails
from app.modules.library.papers import (
    AddedPaper,
    Library,
    Paper,
    PaperPage,
    Show,
    Sort,
)
from app.modules.library.passages import Passage
from app.services import pdf_files
from app.services.insight_service import mark_collections_stale_for_pdf

logger = logging.getLogger(__name__)
router = APIRouter()

Ids = Annotated[list[UUID], Field(min_length=1, max_length=1000)]


def _embedding_client(request: Request) -> httpx.AsyncClient:
    return HTTPClientState.get_embedding_client(request.app)


async def own_paper(
    paper_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Pdf:
    pdf = await db.get(Pdf, paper_id)
    if pdf is None or pdf.user_id != user.id:
        raise HTTPException(status_code=404, detail="Paper not found")
    return pdf


# --- finding ----------------------------------------------------------------


@router.get("/library", response_model=Library)
async def get_library(
    db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> Library:
    """The collections, and how many papers are where."""
    return await papers.read_library(db, user.id)


class CollectionOrder(BaseModel):
    """Collections that are in the same place, in the order to show them."""

    collection_ids: Ids


@router.put("/library/order", status_code=204)
async def order_collections(
    data: CollectionOrder,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    rows = await db.scalars(
        select(Collection)
        .where(Collection.id.in_(data.collection_ids), Collection.user_id == user.id)
        .order_by(Collection.id)
        .with_for_update()
    )
    found = {collection.id: collection for collection in rows}
    # One that was deleted in the meantime is no reason to refuse the others.
    for position, collection_id in enumerate(data.collection_ids):
        if collection := found.get(collection_id):
            collection.position = position
    await db.commit()


@router.get("/papers", response_model=PaperPage)
async def list_papers(
    show: Show = "all",
    collection_id: UUID | None = None,
    q: Annotated[str, Query(max_length=300)] = "",
    sort: Sort = "added",
    reverse: bool = False,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 24,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PaperPage:
    """Papers with everything their cards show. ``q`` looks in title, authors, year
    and DOI."""
    return await papers.list_papers(
        db,
        user.id,
        show=show,
        collection_id=collection_id,
        words=q,
        sort=sort,
        reverse=reverse,
        offset=offset,
        limit=limit,
    )


@router.get("/papers/{paper_id}", response_model=Paper)
async def get_paper(
    pdf: Pdf = Depends(own_paper), db: AsyncSession = Depends(get_db)
) -> Paper:
    (paper,) = await papers.read_papers(db, pdf.user_id, [pdf.id])
    return paper


@router.get("/passages", response_model=list[Passage])
@rate_limit(settings.RATE_LIMIT_PASSAGES)
async def find_passages(
    request: Request,
    q: Annotated[str, Query(min_length=2, max_length=300)],
    collection_id: UUID | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    client: httpx.AsyncClient = Depends(_embedding_client),
) -> list[Passage]:
    """Passages inside papers that say this, or something like it."""
    return await passages.find_passages(
        db, user.id, q, client, collection_id=collection_id
    )


# --- adding -----------------------------------------------------------------


async def _read_pdf(file: UploadFile) -> bytes:
    data = await file.read(settings.MAX_PDF_BYTES + 1)
    if len(data) > settings.MAX_PDF_BYTES:
        raise adding.too_large()
    if not adding.looks_like_pdf(data):
        raise HTTPException(status_code=422, detail="This file isn't a PDF.")
    return data


@router.post("/papers", response_model=AddedPaper)
async def add_paper(
    file: UploadFile,
    collection_id: Annotated[UUID | None, Form()] = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> AddedPaper:
    """Add a PDF. Its title and authors are looked up in the background."""
    data = await _read_pdf(file)
    paper_id, is_new = await adding.save_paper(
        db, user, data, file.filename or "paper.pdf", collection_id=collection_id
    )
    return await _added(db, user, paper_id, is_new)


class PaperAddress(BaseModel):
    address: str = Field(min_length=3, max_length=2000)
    collection_id: UUID | None = None


@router.post("/papers/from-address", response_model=AddedPaper)
@rate_limit(settings.RATE_LIMIT_PDF_CHECK_URL)
async def add_paper_from_address(
    request: Request,
    data: PaperAddress,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> AddedPaper:
    """Add the paper behind a link, a DOI or an arXiv number."""
    user_id = user.id
    await db.commit()  # hold no connection while downloading
    found = await adding.find_pdf(data.address)
    user = await db.get_one(User, user_id)
    paper_id, is_new = await adding.save_paper(
        db,
        user,
        found.data,
        found.name,
        collection_id=data.collection_id,
        doi=found.doi,
        source_url=found.url,
    )
    return await _added(db, user, paper_id, is_new)


@router.post("/papers/{paper_id}/file", response_model=Paper)
@rate_limit(settings.RATE_LIMIT_PDF_CHECK_URL)
async def fetch_paper_file(
    request: Request, pdf: Pdf = Depends(own_paper), db: AsyncSession = Depends(get_db)
) -> Paper:
    """Get a copy of a paper that so far is only a link."""
    user_id, paper_id = pdf.user_id, pdf.id
    await adding.fetch_file(db, user_id, paper_id)
    (paper,) = await papers.read_papers(db, user_id, [paper_id])
    return paper


@router.put("/papers/{paper_id}/file", response_model=Paper)
async def upload_paper_file(
    file: UploadFile, pdf: Pdf = Depends(own_paper), db: AsyncSession = Depends(get_db)
) -> Paper:
    """Add the PDF of a paper that so far is only a link."""
    user_id, paper_id = pdf.user_id, pdf.id
    if pdf.has_file:
        raise HTTPException(status_code=409, detail="This paper has a file already.")
    await adding.save_file(db, user_id, paper_id, await _read_pdf(file))
    (paper,) = await papers.read_papers(db, user_id, [paper_id])
    return paper


async def _added(
    db: AsyncSession, user: User, paper_id: UUID, is_new: bool
) -> AddedPaper:
    (paper,) = await papers.read_papers(db, user.id, [paper_id])
    return AddedPaper(paper=paper, is_new=is_new)


# --- changing one paper -----------------------------------------------------


@router.get("/papers/{paper_id}/details", response_model=PaperDetails)
async def get_paper_details(
    pdf: Pdf = Depends(own_paper), db: AsyncSession = Depends(get_db)
) -> PaperDetails:
    return await details.read_details(db, pdf)


@router.put("/papers/{paper_id}/details", response_model=PaperDetails)
async def save_paper_details(
    data: PaperDetails,
    pdf: Pdf = Depends(own_paper),
    db: AsyncSession = Depends(get_db),
) -> PaperDetails:
    """Correct a paper's title, authors, year or DOI."""
    await details.save_details(db, pdf, data)
    await db.commit()
    return await details.read_details(db, pdf)


class Identifier(BaseModel):
    """A DOI, or a book's ISBN."""

    identifier: str = Field(min_length=5, max_length=255)


@router.post("/papers/{paper_id}/details/look-up", response_model=PaperDetails)
@rate_limit(settings.RATE_LIMIT_PDF_CHECK_URL)
async def look_up_paper_details(
    request: Request,
    data: Identifier,
    pdf: Pdf = Depends(own_paper),
    db: AsyncSession = Depends(get_db),
) -> PaperDetails:
    """Replace a paper's details by what is registered under a DOI or ISBN."""
    await details.look_up(db, pdf, data.identifier.strip())
    await db.commit()
    return await details.read_details(db, pdf)


class Place(BaseModel):
    page: int = Field(ge=1, le=100_000)


@router.put("/papers/{paper_id}/place", status_code=204)
async def save_place(
    data: Place, pdf: Pdf = Depends(own_paper), db: AsyncSession = Depends(get_db)
) -> None:
    """Remember how far someone has read."""
    await db.execute(
        update(Pdf)
        .where(Pdf.id == pdf.id)
        .values(
            last_page=func.least(data.page, func.coalesce(Pdf.page_count, data.page)),
            last_read_at=datetime.now(timezone.utc),
            updated_at=Pdf.updated_at,  # reading doesn't change the paper
        )
    )
    await db.commit()


# --- changing many papers ---------------------------------------------------


class CollectionChange(BaseModel):
    paper_ids: Ids
    add_to: list[UUID] = []
    remove_from: list[UUID] = []


@router.post("/papers/collections", status_code=204)
async def set_paper_collections(
    data: CollectionChange,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    """Add papers to collections, and take them out of others."""
    changed = {*data.add_to, *data.remove_from}
    paper_ids = (
        await db.scalars(
            select(Pdf.id).where(Pdf.user_id == user.id, Pdf.id.in_(data.paper_ids))
        )
    ).all()
    own = await db.scalar(
        select(func.count()).where(
            Collection.user_id == user.id, Collection.id.in_(changed)
        )
    )
    if own != len(changed) or len(paper_ids) != len(set(data.paper_ids)):
        raise HTTPException(status_code=404, detail="Paper or collection not found")

    if data.remove_from:
        await db.execute(
            delete(PdfCollection).where(
                PdfCollection.pdf_id.in_(paper_ids),
                PdfCollection.collection_id.in_(data.remove_from),
            )
        )
    if data.add_to:
        await db.execute(
            insert(PdfCollection)
            .values(
                [
                    {"pdf_id": paper_id, "collection_id": collection_id}
                    for collection_id in set(data.add_to)
                    for paper_id in paper_ids
                ]
            )
            .on_conflict_do_nothing()
        )
    await db.execute(
        update(CollectionInsight)
        .where(CollectionInsight.collection_id.in_(changed))
        .values(is_stale=True)
    )
    await db.commit()


class ChosenPapers(BaseModel):
    paper_ids: Ids


class DeletedPapers(BaseModel):
    deleted: int
    failed: int  # still there, because their file couldn't be deleted


@router.post("/papers/delete", response_model=DeletedPapers)
async def delete_papers(
    data: ChosenPapers,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DeletedPapers:
    """Delete papers with their files, highlights and chats."""
    user_id = user.id
    result = DeletedPapers(deleted=0, failed=0)
    for paper_id in set(data.paper_ids):
        pdf = await db.get(Pdf, paper_id)
        if pdf is None or pdf.user_id != user_id:
            continue
        try:
            # Older files are in the user's own GitHub repo or Google Drive, which
            # can refuse. The other papers shouldn't stay because of that.
            await pdf_files.delete(pdf, user, db)
            await mark_collections_stale_for_pdf(db, paper_id, user_id)
            await db.delete(pdf)
            await db.commit()
            result.deleted += 1
        except Exception:
            logger.exception("Could not delete pdf %s", paper_id)
            await db.rollback()
            await db.refresh(user)
            result.failed += 1
    return result


class Bibtex(BaseModel):
    bibtex: str


@router.post("/papers/bibtex", response_model=Bibtex)
async def export_papers(
    data: ChosenPapers,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Bibtex:
    """The papers as BibTeX, for a reference manager or LaTeX."""
    return Bibtex(bibtex=await details.export_bibtex(db, user.id, data.paper_ids))
