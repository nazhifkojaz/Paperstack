"""PDF indexing service for managing index status and coordinating indexing workflow.

Indexing (download → extract → chunk → embed) runs only in the worker, as an
``IndexPdf`` job: ``run_indexing``. Anything that needs an indexed PDF calls
``ensure_indexed``, which queues that job if needed and waits for it.

Services raise custom exceptions. Route handlers translate to HTTP status codes.
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import Optional

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.engine import SessionLocal
from app.db.models import Pdf, PdfChunk, PdfIndexStatus, User
from app.modules.jobs import IndexPdf, Priority, enqueue
from app.services.chunking_service import chunk_document
from app.services.contextualizer import build_embed_inputs
from app.services.embedding_service import EmbeddingService
from app.services.exceptions import (
    ChunkingError,
    EmbeddingError,
    IndexInProgressError,
    IndexingError,
    TextExtractionError,
)
from app.services.extractors.isolated import extract_in_own_process
from app.services.pdf_download_service import (
    PdfDownloadService,
    PdfSource,
    pdf_download_service,
)
from app.services.storage.factory import get_storage_backend
from app.services.text_extractor import validate_extraction


logger = logging.getLogger(__name__)


# How long ensure_indexed waits for the worker. A web request gives up well before
# the proxy does (300 s) and tells the user to try again; a job can wait out a queue.
REQUEST_WAIT_SECONDS = 120
JOB_WAIT_SECONDS = 1800
_POLL_SECONDS = 0.5


@dataclass
class IndexResult:
    status: str
    chunk_count: Optional[int]
    error_message: Optional[str]
    indexed_at: Optional[datetime]


class IndexingService:
    """Service for PDF indexing operations."""

    def __init__(
        self,
        download_service: PdfDownloadService,
        embedding_service: Optional[EmbeddingService] = None,
    ):
        self.download_service = download_service
        self._embedding_service = embedding_service or EmbeddingService()

    async def get_or_create_status(
        self,
        pdf_id: str,
        user_id: str,
        db: AsyncSession,
    ) -> PdfIndexStatus:
        """Get existing index status or create default 'not_indexed'."""
        result = await db.execute(
            select(PdfIndexStatus).where(
                PdfIndexStatus.pdf_id == pdf_id,
                PdfIndexStatus.user_id == user_id,
            )
        )
        row = result.scalar_one_or_none()

        if row is None:
            row = PdfIndexStatus(
                pdf_id=pdf_id,
                user_id=user_id,
                status="not_indexed",
            )
            db.add(row)
            await db.flush()

        return row

    async def index_pdf(
        self,
        pdf_row: Pdf,
        user: User,
        index_status: PdfIndexStatus,
        db: AsyncSession,
    ) -> IndexResult:
        """Full indexing workflow: download → extract → chunk → embed."""
        index_status.status = "indexing"
        index_status.updated_at = datetime.now(timezone.utc)
        await db.commit()  # so everyone watching the status sees it

        tmp_path: Path | None = None
        try:
            tmp_path = await self.download_pdf_for_row(pdf_row, user, db)
            await db.commit()  # hold no connection while reading and embedding

            # Extraction backend is selected by the EXTRACTION_BACKEND setting
            # (Phase 4 wiring). Both backends speak the ExtractedDocument
            # contract; chunk_document walks the typed block stream.
            doc = await extract_in_own_process(tmp_path)

            # Quality gate on the joined block stream. The legacy text with
            # ``--- PAGE N ---`` markers is gone; validate_extraction's
            # heuristics (length, alphabetic ratio, repetition) run on the
            # plain text the chunker will walk.
            joined_text = "\n\n".join(b.content for b in doc.blocks)
            if not joined_text.strip():
                raise TextExtractionError(
                    "PDF has no extractable text (may be image-only)."
                )

            quality = validate_extraction(joined_text)
            if not quality.is_usable:
                raise TextExtractionError(
                    f"Extracted text quality too low (score: {quality.score:.1f}). "
                    f"Issues: {'; '.join(quality.warnings)}. "
                    f"This PDF may be image-only or have an unsupported layout."
                )
            if quality.warnings:
                logger.warning(
                    "Extraction quality warnings for PDF %s: %s",
                    pdf_row.id,
                    quality.warnings,
                )

            chunks = await asyncio.to_thread(chunk_document, doc)
            if not chunks:
                raise ChunkingError("No chunks produced from PDF text.")

            # Build the text that will actually be embedded. When contextual
            # retrieval is enabled, each chunk is prefixed with paper/section
            # context so the embedding vector encodes its source. The raw
            # chunk content is still what we persist to `content` (for display
            # and keyword search); only the embedding uses the contextualized
            # text. See contextualizer.build_embed_inputs for details.
            contextualize = settings.CONTEXTUAL_RETRIEVAL_ENABLED
            embed_inputs = build_embed_inputs(chunks, pdf_row.title, contextualize)

            embeddings = await self._embedding_service.embed_texts(embed_inputs)

            # Delete stale chunks and insert new ones
            await db.execute(
                delete(PdfChunk).where(
                    PdfChunk.pdf_id == pdf_row.id,
                    PdfChunk.user_id == user.id,
                )
            )

            for chunk, embedding, embed_input in zip(chunks, embeddings, embed_inputs):
                db.add(
                    PdfChunk(
                        pdf_id=pdf_row.id,
                        user_id=user.id,
                        chunk_index=chunk.chunk_index,
                        page_number=chunk.page_number,
                        end_page_number=chunk.end_page_number,
                        content=chunk.content.replace("\x00", ""),
                        content_for_embedding=embed_input if contextualize else None,
                        embedding=embedding,
                        section_title=chunk.section_title,
                        section_level=chunk.section_level,
                        chunk_type=chunk.chunk_type,
                    )
                )

            now = datetime.now(timezone.utc)
            index_status.status = "indexed"
            index_status.chunk_count = len(chunks)
            index_status.extraction_backend = doc.extraction_backend
            index_status.indexed_at = now
            index_status.updated_at = now
            index_status.error_message = None

            logger.info(
                "Successfully indexed PDF %s (user %s): %d chunks",
                pdf_row.id,
                user.id,
                len(chunks),
            )

            return IndexResult(
                status="indexed",
                chunk_count=len(chunks),
                error_message=None,
                indexed_at=now,
            )

        except (EmbeddingError, TextExtractionError, ChunkingError) as exc:
            index_status.status = "failed"
            index_status.error_message = str(exc)
            index_status.updated_at = datetime.now(timezone.utc)
            logger.error(
                "Indexing failed for PDF %s: %s",
                pdf_row.id,
                exc,
            )
            raise

        except Exception as exc:
            index_status.status = "failed"
            index_status.error_message = f"Unexpected error: {exc}"
            index_status.updated_at = datetime.now(timezone.utc)
            logger.exception(
                "Unexpected error indexing PDF %s",
                pdf_row.id,
            )
            raise IndexingError(str(exc)) from exc

        finally:
            # Clean up temp file
            if tmp_path:
                tmp_path.unlink(missing_ok=True)

    async def download_pdf_for_row(
        self,
        pdf_row: Pdf,
        user: User,
        db: AsyncSession,
    ) -> Path:
        try:
            # Case 1: URL-linked PDF (no stored content)
            if (
                pdf_row.source_url
                and not pdf_row.github_sha
                and not pdf_row.drive_file_id
            ):
                result = await self.download_service.download_to_tempfile(
                    source=PdfSource.EXTERNAL_URL,
                    external_url=pdf_row.source_url,
                )
                return result.file_path

            # Case 2: Stored PDF — delegate to the user's active storage backend
            file_id = pdf_row.drive_file_id or pdf_row.github_sha
            backend = await get_storage_backend(user, db)
            return await backend.download_to_tempfile(file_id, pdf_row.filename)

        except Exception as e:
            raise IndexingError(f"Failed to download PDF: {e}") from e

    async def ensure_indexed(
        self,
        pdf_row: Pdf,
        user: User,
        index_status: PdfIndexStatus,
        db: AsyncSession,
        *,
        wait_seconds: float = JOB_WAIT_SECONDS,
    ) -> PdfIndexStatus:
        """Return once the PDF is indexed, having the worker index it if needed.

        Commits, so that the worker can see the job and no database connection is
        held while waiting.

        Raises:
            IndexInProgressError: still not done after ``wait_seconds``
            IndexingError: indexing failed
        """
        if index_status.status == "indexed":
            return index_status

        queued = await enqueue(
            db, IndexPdf(user_id=user.id, pdf_id=pdf_row.id), Priority.WAITING
        )
        if index_status.status == "failed":
            if not queued:  # it failed just now, and its job is still closing
                raise IndexingError(index_status.error_message or "Indexing failed.")
            index_status.status = "not_indexed"
            index_status.error_message = None
        await db.commit()

        deadline = monotonic() + wait_seconds
        while monotonic() < deadline:
            await asyncio.sleep(_POLL_SECONDS)
            await db.refresh(index_status)
            await db.commit()
            if index_status.status == "indexed":
                return index_status
            if index_status.status == "failed":
                raise IndexingError(index_status.error_message or "Indexing failed.")

        raise IndexInProgressError(
            pdf_id=str(index_status.pdf_id), updated_at=index_status.updated_at
        )


async def run_indexing(pdf_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Worker job: index one PDF. The outcome is recorded in its index status."""
    async with SessionLocal() as db:
        pdf = await db.get(Pdf, pdf_id)
        user = await db.get(User, user_id)
        if not pdf or not user:
            return  # deleted since it was queued
        service = IndexingService(download_service=pdf_download_service)
        status = await service.get_or_create_status(str(pdf_id), str(user_id), db)
        await db.commit()
        if status.status == "indexed":
            return
        try:
            await service.index_pdf(pdf, user, status, db)
            await db.commit()
        except (IndexingError, EmbeddingError) as exc:
            await db.rollback()
            await mark_index_failed(pdf_id, user_id, str(exc))


async def mark_index_failed(pdf_id: uuid.UUID, user_id: uuid.UUID, error: str) -> None:
    async with SessionLocal() as db:
        status = await db.get(PdfIndexStatus, (pdf_id, user_id))
        if status and status.status != "indexed":
            status.status = "failed"
            status.error_message = error[:500]
            status.updated_at = datetime.now(timezone.utc)
            await db.commit()


# Singleton instance for use in routes
# Note: This needs to be initialized after the app starts to get the download service
# We'll create a factory function for this
_indexing_service_instance: Optional[IndexingService] = None


def get_indexing_service(download_service: PdfDownloadService) -> IndexingService:
    global _indexing_service_instance
    if _indexing_service_instance is None:
        _indexing_service_instance = IndexingService(download_service)
    return _indexing_service_instance
