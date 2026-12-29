"""How much room each account has for papers in our own storage.

Papers that are still in their owner's GitHub repo or Google Drive don't count.
Copying those over (``pdf_files.copy_here``) isn't refused: an account can then be
over its limit, which only stops it from adding more.
"""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.models import Pdf, User
from app.services.config_service import config_service

STORAGE_FEATURE = "storage_mb"

# Decimal, like file managers and storage bills count.
_MB = 1_000_000


class StorageFullError(Exception):
    """A file doesn't fit in what is left. The message is for the user."""


def limit_mb(tier: str) -> int:
    """-1 means no limit. ``/admin`` wins over the server's own settings."""
    stored = config_service.tier_quota(tier, STORAGE_FEATURE)
    if stored is not None:
        return stored
    return (
        settings.STORAGE_PAID_LIMIT_MB if tier == "paid" else settings.STORAGE_LIMIT_MB
    )


def limit_bytes(tier: str) -> int | None:
    limit = limit_mb(tier)
    return None if limit < 0 else limit * _MB


async def used(db: AsyncSession, user_id: UUID) -> tuple[int, int]:
    """How many papers we keep for an account, and their bytes."""
    row = await db.execute(
        select(func.count(), func.coalesce(func.sum(Pdf.file_size), 0)).where(
            Pdf.user_id == user_id, Pdf.storage_key.is_not(None)
        )
    )
    files, size = row.one()
    return files, int(size)


async def check(db: AsyncSession, user: User, size: int) -> None:
    """Refuse a file of ``size`` bytes if it doesn't fit."""
    limit = limit_bytes(user.tier)
    if limit is None:
        return
    _, taken = await used(db, user.id)
    if taken + size > limit:
        raise StorageFullError(
            f"There isn't enough room for this file: {_as_size(taken)} of your"
            f" {_as_size(limit)} is in use. Delete papers that you don't need, then"
            " try again."
        )


async def check_alone(db: AsyncSession, user: User, size: int) -> None:
    """The same, but uploads at the same time can't both take the last room.

    The next one waits until the caller has committed, so do that soon.
    """
    if limit_bytes(user.tier) is None:
        return
    key = func.hashtextextended(f"storage:{user.id}", 0)
    await db.execute(select(func.pg_advisory_xact_lock(key)))
    await check(db, user, size)


def _as_size(size: int) -> str:
    if size >= 1000 * _MB:
        return f"{size / 1000 / _MB:.1f}".removesuffix(".0") + " GB"
    return f"{round(size / _MB)} MB"
