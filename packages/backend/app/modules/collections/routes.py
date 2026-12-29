"""A collection in the new app, under /v2/collections."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.engine import get_db
from app.db.models import Collection, User
from app.middleware.rate_limit import rate_limit
from app.modules.auth import get_current_user
from app.modules.collections import briefing, connections, table
from app.modules.collections.briefing import Briefing
from app.modules.collections.connections import Connections
from app.modules.collections.table import Table
from app.modules.library import AddedPaper, Paper, read_collection, read_papers

router = APIRouter()


class CollectionContents(BaseModel):
    id: UUID
    name: str
    papers: list[Paper]


async def own_collection(
    collection_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Collection:
    collection = await db.get(Collection, collection_id)
    if collection is None or collection.user_id != user.id:
        raise HTTPException(status_code=404, detail="Collection not found")
    return collection


@router.get("/{collection_id}", response_model=CollectionContents)
async def get_collection_contents(
    collection: Collection = Depends(own_collection),
    db: AsyncSession = Depends(get_db),
) -> CollectionContents:
    """A collection with all its papers. The other answers here only give their ids."""
    papers = await read_collection(db, collection.user_id, collection.id)
    return CollectionContents(id=collection.id, name=collection.name, papers=papers)


@router.get("/{collection_id}/table", response_model=Table)
async def get_collection_table(
    collection: Collection = Depends(own_collection),
    db: AsyncSession = Depends(get_db),
) -> Table:
    """What each paper is about, to compare them."""
    return await table.read_table(db, collection.user_id, collection.id)


@router.get("/{collection_id}/briefing", response_model=Briefing)
async def get_briefing(
    collection: Collection = Depends(own_collection),
    db: AsyncSession = Depends(get_db),
) -> Briefing:
    """What the papers say together."""
    return await briefing.read_briefing(db, collection.user_id, collection.id)


@router.post("/{collection_id}/briefing", response_model=Briefing, status_code=202)
@rate_limit(settings.RATE_LIMIT_AI_GENERATION)
async def write_briefing(
    request: Request,
    collection: Collection = Depends(own_collection),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Briefing:
    """Have it written, or written again. This costs credits."""
    collection_id = collection.id
    await briefing.start_briefing(db, user, collection_id)
    return await briefing.read_briefing(db, user.id, collection_id)


@router.get("/{collection_id}/connections", response_model=Connections)
async def get_connections(
    collection: Collection = Depends(own_collection),
    db: AsyncSession = Depends(get_db),
) -> Connections:
    """Which papers cite or resemble each other, and what else they cite."""
    return await connections.read_connections(db, collection.user_id, collection.id)


@router.post(
    "/{collection_id}/connections", response_model=Connections, status_code=202
)
async def refresh_connections(
    collection: Collection = Depends(own_collection),
    db: AsyncSession = Depends(get_db),
) -> Connections:
    """Work them out again."""
    user_id, collection_id = collection.user_id, collection.id
    await connections.start_connections(db, user_id, collection_id)
    return await connections.read_connections(db, user_id, collection_id)


@router.post("/{collection_id}/suggestions/{work_id}", response_model=AddedPaper)
@rate_limit(settings.RATE_LIMIT_PDF_CHECK_URL)
async def add_suggested_paper(
    request: Request,
    work_id: Annotated[str, Path(pattern=r"^W\d{1,15}$")],
    collection: Collection = Depends(own_collection),
    db: AsyncSession = Depends(get_db),
) -> AddedPaper:
    """Add a suggested paper to this collection: a free copy of it if there is one,
    or else a link."""
    user_id = collection.user_id
    paper_id, is_new = await connections.add_suggestion(
        db, user_id, collection.id, work_id
    )
    (paper,) = await read_papers(db, user_id, [paper_id])
    return AddedPaper(paper=paper, is_new=is_new)
