"""Deleting an account. It waits a week, in which its owner can take it back.

What is in the owner's own GitHub repo or Google Drive stays there: it's theirs.
"""

import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.engine import SessionLocal
from app.db.models import Pdf, User
from app.modules.jobs import DeleteAccount, cancel, enqueue, forget_errors_of
from app.services import pdf_files

logger = logging.getLogger(__name__)

WAIT = timedelta(days=7)
# The job starts a little after that, so that it can't cross with a change of mind.
_MARGIN = timedelta(minutes=1)
_PAPERS_AT_ONCE = 50


class TooLateError(Exception):
    """The week is over: the account is being deleted."""


async def request_deletion(db: AsyncSession, user: User) -> datetime:
    """Returns when the account goes. Asking twice doesn't move that."""
    await db.refresh(user, ["delete_after"], with_for_update=True)
    if user.delete_after is None:
        user.delete_after = datetime.now(timezone.utc) + WAIT
        await enqueue(db, DeleteAccount(user_id=user.id), delay=WAIT + _MARGIN)
    when = user.delete_after
    await db.commit()
    return when


async def take_back(db: AsyncSession, user: User) -> None:
    await db.refresh(user, ["delete_after"], with_for_update=True)
    if user.delete_after is None:
        return
    if user.delete_after <= datetime.now(timezone.utc):
        raise TooLateError
    user.delete_after = None
    await cancel(db, DeleteAccount(user_id=user.id))
    await db.commit()


async def run_account_deletion(user_id: UUID) -> None:
    """The job. If it was stopped halfway, the next run does the rest."""
    async with SessionLocal() as db:
        user = await db.get(User, user_id)
        if user is not None:
            if user.delete_after is None or user.delete_after > datetime.now(
                timezone.utc
            ):
                return
            await _delete_rows(db, user_id)
        await forget_errors_of(db, user_id)
        await db.commit()
    # Last, because an upload may have been going on until the account was gone.
    await pdf_files.delete_all_of(user_id)
    logger.info("Deleted account %s", user_id)


async def _delete_rows(db: AsyncSession, user_id: UUID) -> None:
    """Everything else hangs on the account, and goes with it in the database."""
    # Papers have by far the most rows, so they go in small steps.
    some = select(Pdf.id).where(Pdf.user_id == user_id).limit(_PAPERS_AT_ONCE)
    while paper_ids := (await db.scalars(some)).all():
        await db.execute(delete(Pdf).where(Pdf.id.in_(paper_ids)))
        await db.commit()
    # This looks through some large tables that have no index on the account.
    await db.execute(text("SET LOCAL statement_timeout = '10min'"))
    await db.execute(delete(User).where(User.id == user_id))
    await db.commit()
