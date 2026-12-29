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

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Pdf, User
from app.modules.files import Bucket, FileStorageError, paper_files
from app.modules.jobs import DeleteFile, enqueue
from app.services.storage.base import StorageBackend
from app.services.storage.factory import get_storage_backend

logger = logging.getLogger(__name__)


def has_file(pdf: Pdf) -> bool:
    return bool(pdf.storage_key or pdf.github_sha or pdf.drive_file_id)


def version(pdf: Pdf) -> str:
    """Changes whenever the file does, for the browser's cache."""
    return pdf.sha256 or _old_id(pdf)


async def store(pdf: Pdf, data: bytes, user: User, db: AsyncSession) -> None:
    """Save a new paper's file, and note on ``pdf`` where it is."""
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

    key = f"u/{user.id}/{pdf.id}.pdf"
    await bucket.put(key, data)
    pdf.storage_key = key
    pdf.sha256 = hashlib.sha256(data).hexdigest()
    pdf.stored_at = datetime.now(timezone.utc)


async def discard(pdf: Pdf) -> None:
    """Remove a file that was just stored, when saving its paper failed."""
    if pdf.storage_key:
        try:
            await _hosted().delete(pdf.storage_key)
        except FileStorageError:
            logger.exception("Left an unused file behind: %s", pdf.storage_key)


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
    # Last, because the code above may commit: the worker must not delete the
    # file unless the paper goes too.
    if pdf.storage_key:
        await enqueue(db, DeleteFile(user_id=user.id, storage_key=pdf.storage_key))


async def run_delete_file(storage_key: str) -> None:
    """The job queued by ``delete``."""
    await _hosted().delete(storage_key)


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
