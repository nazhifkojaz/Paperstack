"""What the privacy page and the terms need to know, under /v2/about."""

from fastapi import APIRouter
from pydantic import BaseModel

from app.core.config import settings

router = APIRouter()


class About(BaseModel):
    # None while the person who runs this copy hasn't filled it in.
    operator: str | None
    contact: str | None
    # A sentence about where the server and the files are.
    hosting: str | None
    source_url: str


@router.get("", response_model=About)
async def get_about() -> About:
    """Who runs this copy of Paperstack, and where its source code is."""
    return About(
        operator=settings.OPERATOR_NAME or None,
        contact=settings.CONTACT_EMAIL or None,
        hosting=settings.HOSTING or None,
        source_url=settings.SOURCE_URL,
    )
