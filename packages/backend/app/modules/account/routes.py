"""A user's own account, under /v2/account."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.engine import get_db
from app.db.models import User, UserOAuthAccount
from app.modules.account import deletion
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


class DeletionRequest(BaseModel):
    username: str  # typed by hand, to be sure


class Deletion(BaseModel):
    delete_after: datetime


@router.post("/deletion", response_model=Deletion)
async def request_account_deletion(
    data: DeletionRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Deletion:
    """Delete this account, with everything in it, after a week."""
    if data.username.strip().lower() != user.username.lower():
        raise HTTPException(status_code=422, detail="That isn't your username.")
    return Deletion(delete_after=await deletion.request_deletion(db, user))


@router.delete("/deletion", status_code=204)
async def keep_account(
    db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> None:
    """Take a deletion back."""
    try:
        await deletion.take_back(db, user)
    except deletion.TooLateError as exc:
        raise HTTPException(
            status_code=409, detail="This account is being deleted already."
        ) from exc
