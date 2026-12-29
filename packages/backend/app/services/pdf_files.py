"""Where a paper's PDF is, and how to read, store and delete it.

New papers go to our own storage. Older ones are in their owner's GitHub repo or
Google Drive until they are copied over. A linked paper has no file at all, only
the address it was found at.
"""

import hashlib
import logging
import tempfile
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Pdf, User
from app.modules.files import Bucket, FileStorageError, paper_files
from app.modules.jobs import DeleteFile, enqueue
from app.services import storage_room
from app.services.storage.base import StorageBackend
from app.services.storage.factory import get_storage_backend

logger = logging.getLogger(__name__)


# A paper whose file is still only in its owner's GitHub repo or Google Drive.
ONLY_ELSEWHERE = and_(
    Pdf.storage_key.is_(None),
    or_(Pdf.github_sha.is_not(None), Pdf.drive_file_id.is_not(None)),
)


class FileChangedError(Exception):
    """An older paper's file isn't the one that was saved."""


def has_file(pdf: Pdf) -> bool:
    return pdf.has_file


def version(pdf: Pdf) -> str:
    """Changes whenever the file does, for the browser's cache."""
    return pdf.sha256 or _old_id(pdf)


async def store(pdf: Pdf, data: bytes, user: User, db: AsyncSession) -> None:
    """Save a new paper's file, and note on ``pdf`` where it is.

    Raises ``StorageFullError`` if it doesn't fit. Commit soon afterwards: this
    user's other uploads wait for it.
    """
    bucket = paper_files()
    if bucket is None:
        backend = await get_storage_backend(user, db)
        await backend.ensure_container()
        result = await backend.upload(pdf.filename, data, pdf.title)
        if result.provider == "github":
            pdf.github_sha = result.file_id
        else:
            pdf.drive_file_id = result.file_id
        return

    await storage_room.check(db, user, len(data))
    stored = await _put(bucket, pdf, data)
    try:
        await storage_room.check_alone(db, user, len(data))
    except BaseException:
        await _drop(bucket, stored["storage_key"])
        raise
    for name, value in stored.items():
        setattr(pdf, name, value)


async def copy_here(pdf: Pdf, user: User, db: AsyncSession) -> None:
    """Copy an older paper's file to our storage, and commit that.

    Only reads the original, and leaves it where it is.
    """
    backend = await _old_backend(pdf, user, db)
    data = await backend.download_bytes(_old_id(pdf), pdf.filename)
    # Google Drive only knows the checksum of what is there now, so for papers from
    # there the size is what tells whether their owner replaced the file.
    if (
        (pdf.file_size is not None and len(data) != pdf.file_size)
        or b"%PDF-" not in data[:1024]
        or not await backend.is_same(_old_id(pdf), data)
    ):
        raise FileChangedError(f"{len(data)} bytes, not the file that was saved")

    bucket = _hosted()
    stored = await _put(bucket, pdf, data)
    await db.execute(
        update(Pdf)
        .where(Pdf.id == pdf.id)
        .values(**stored, file_size=len(data), copy_error=None)
    )
    await db.commit()
    # The paper may have been deleted in the meantime, and its file with it.
    if await db.scalar(select(Pdf.id).where(Pdf.id == pdf.id)) is None:
        await bucket.delete(stored["storage_key"])


async def discard(pdf: Pdf) -> None:
    """Remove a file that was just stored, when saving its paper failed."""
    if pdf.storage_key:
        await _drop(_hosted(), pdf.storage_key)


async def read(pdf: Pdf, user: User, db: AsyncSession) -> bytes:
    if pdf.storage_key:
        return await _hosted().read(pdf.storage_key)
    backend = await _old_backend(pdf, user, db)
    return await backend.download_bytes(_old_id(pdf), pdf.filename)


async def stream(pdf: Pdf, user: User, db: AsyncSession) -> tuple[int, Iterator[bytes]]:
    """The size of a paper's file, and its content in pieces."""
    if pdf.storage_key:
        return await _hosted().stream(pdf.storage_key)
    data = await read(pdf, user, db)
    return len(data), iter([data])


async def download(pdf: Pdf, user: User, db: AsyncSession) -> Path:
    """Save a paper's file in a temporary file, which the caller deletes."""
    if not pdf.storage_key:
        backend = await _old_backend(pdf, user, db)
        return await backend.download_to_tempfile(_old_id(pdf), pdf.filename)

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as file:
        path = Path(file.name)
    try:
        await _hosted().download(pdf.storage_key, path)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


async def delete(pdf: Pdf, user: User, db: AsyncSession) -> None:
    """Delete a paper's file everywhere. The caller deletes the row and commits."""
    if _old_id(pdf):
        try:
            backend = await _old_backend(pdf, user, db)
            await backend.delete(_old_id(pdf), pdf.filename)
        except Exception:
            if not pdf.storage_key:
                raise
            # An expired login there must not keep a paper from being deleted here.
            logger.warning("Could not delete the old copy of pdf %s", pdf.id)
    # After the code above, because that may commit: the worker must not delete
    # the file unless the paper goes too. The lock is for ``copy_here``, which
    # may be storing a copy right now.
    await db.refresh(pdf, ["storage_key"], with_for_update=True)
    if pdf.storage_key:
        await enqueue(db, DeleteFile(user_id=user.id, storage_key=pdf.storage_key))


async def run_delete_file(storage_key: str) -> None:
    """The job queued by ``delete``."""
    await _hosted().delete(storage_key)


async def delete_all_of(user_id: UUID) -> None:
    """Delete every file of an account that is gone, and any that were left behind."""
    bucket = paper_files()
    if bucket is not None:
        await bucket.delete_folder(_folder(user_id))


async def _put(bucket: Bucket, pdf: Pdf, data: bytes) -> dict[str, Any]:
    """Store a file, and return what to note on its paper."""
    key = f"{_folder(pdf.user_id)}{pdf.id}.pdf"
    await bucket.put(key, data)
    return {
        "storage_key": key,
        "sha256": hashlib.sha256(data).hexdigest(),
        "stored_at": datetime.now(timezone.utc),
    }


def _folder(user_id: UUID) -> str:
    return f"u/{user_id}/"


async def _drop(bucket: Bucket, key: str) -> None:
    """Delete a file that no paper uses, without hiding why it isn't used."""
    try:
        await bucket.delete(key)
    except FileStorageError:
        logger.exception("Left an unused file behind: %s", key)


def _hosted() -> Bucket:
    bucket = paper_files()
    if bucket is None:
        raise FileStorageError("The FILES_* settings are missing.")
    return bucket


def _old_id(pdf: Pdf) -> str:
    return pdf.drive_file_id or pdf.github_sha or ""


async def _old_backend(pdf: Pdf, user: User, db: AsyncSession) -> StorageBackend:
    """The provider that has this paper, which may not be the user's current one."""
    provider = "google" if pdf.drive_file_id else "github"
    return await get_storage_backend(user, db, provider)
