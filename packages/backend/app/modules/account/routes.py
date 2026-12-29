"""A user's own account, under /v2/account."""

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.engine import get_db
from app.db.models import User, UserOAuthAccount
from app.modules.auth import get_current_user
from app.services import storage_room

router = APIRouter()


class Login(BaseModel):
    provider: Literal["github", "google"]
    email: str | None


class Account(BaseModel):
    logins: list[Login]
    # The papers in our own storage, and how much they take there.
    files: int
    bytes: int
    # None if there is no limit.
    bytes_limit: int | None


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
    files, size = await storage_room.used(db, user.id)
    return Account(
        logins=[Login.model_validate(row, from_attributes=True) for row in logins],
        files=files,
        bytes=size,
        bytes_limit=storage_room.limit_bytes(user.tier),
    )
