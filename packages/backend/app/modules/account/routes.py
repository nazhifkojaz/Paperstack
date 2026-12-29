"""A user's own account, under /v2/account."""

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.engine import get_db
from app.db.models import Pdf, User, UserOAuthAccount
from app.modules.auth import get_current_user

router = APIRouter()


class Login(BaseModel):
    provider: Literal["github", "google"]
    email: str | None


class Account(BaseModel):
    logins: list[Login]
    # The papers in our own storage, and how much they take there.
    files: int
    bytes: int


@router.get("", response_model=Account)
async def get_account(
    db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> Account:
    """How this user signs in, and what they keep here."""
    logins = await db.execute(
        select(UserOAuthAccount.provider, UserOAuthAccount.email)
        .where(UserOAuthAccount.user_id == user.id)
        .order_by(UserOAuthAccount.provider)
    )
    files, size = (
        await db.execute(
            select(func.count(), func.coalesce(func.sum(Pdf.file_size), 0)).where(
                Pdf.user_id == user.id, Pdf.storage_key.is_not(None)
            )
        )
    ).one()
    return Account(
        logins=[Login.model_validate(row, from_attributes=True) for row in logins],
        files=files,
        bytes=int(size),
    )
