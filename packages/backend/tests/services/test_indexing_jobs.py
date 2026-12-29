"""Indexing runs in the worker; everyone else queues it and waits."""

import asyncio

import pytest
import pytest_asyncio

from app.db.models import Pdf, PdfIndexStatus, User
from app.services import indexing_service as module
from app.services.exceptions import IndexingError, IndexInProgressError
from app.services.extractors.base import ExtractedDocument, RawBlock
from app.services.indexing_service import (
    IndexingService,
    mark_index_failed,
    run_indexing,
)
from tests.fixtures import create_test_pdf
from tests.helpers import TEST_EMBEDDING, queued_jobs


@pytest.fixture(autouse=True)
def _poll_quickly(monkeypatch):
    monkeypatch.setattr(module, "_POLL_SECONDS", 0.02)


@pytest_asyncio.fixture
async def pdf(job_sessions, concurrent_user) -> Pdf:
    async with job_sessions() as db:
        pdf = await create_test_pdf(db, user_id=concurrent_user.id)
        await db.commit()
    return pdf


async def _status(sessions, pdf: Pdf) -> PdfIndexStatus | None:
    async with sessions() as db:
        return await db.get(PdfIndexStatus, (pdf.id, pdf.user_id))


async def _set_status(sessions, pdf: Pdf, **values) -> None:
    async with sessions() as db:
        row = await db.get(PdfIndexStatus, (pdf.id, pdf.user_id))
        if row is None:
            row = PdfIndexStatus(pdf_id=pdf.id, user_id=pdf.user_id)
            db.add(row)
        for name, value in values.items():
            setattr(row, name, value)
        await db.commit()


async def _ensure_indexed(sessions, pdf: Pdf, user: User, wait_seconds: float = 5):
    service = IndexingService(download_service=None)
    async with sessions() as db:
        status = await service.get_or_create_status(str(pdf.id), str(user.id), db)
        return await service.ensure_indexed(
            pdf, user, status, db, wait_seconds=wait_seconds
        )


async def _wait_for_job(sessions, pdf: Pdf) -> None:
    async with asyncio.timeout(5):
        while True:
            async with sessions() as db:
                if await queued_jobs(db) == [f"index_pdf:{pdf.id}"]:
                    return
            await asyncio.sleep(0.02)


async def test_queues_the_job_and_returns_when_it_is_done(
    job_sessions, concurrent_user, pdf
):
    waiting = asyncio.create_task(_ensure_indexed(job_sessions, pdf, concurrent_user))
    await _wait_for_job(job_sessions, pdf)
    assert not waiting.done()

    await _set_status(job_sessions, pdf, status="indexed", chunk_count=3)

    assert (await waiting).chunk_count == 3


async def test_an_indexed_pdf_queues_nothing(job_sessions, concurrent_user, pdf):
    await _set_status(job_sessions, pdf, status="indexed")

    await _ensure_indexed(job_sessions, pdf, concurrent_user)

    async with job_sessions() as db:
        assert await queued_jobs(db) == []


async def test_the_reason_for_a_failure_reaches_the_caller(
    job_sessions, concurrent_user, pdf
):
    waiting = asyncio.create_task(_ensure_indexed(job_sessions, pdf, concurrent_user))
    await _wait_for_job(job_sessions, pdf)

    await mark_index_failed(pdf.id, concurrent_user.id, "PDF has no extractable text")

    with pytest.raises(IndexingError, match="no extractable text"):
        await waiting


async def test_a_failed_pdf_is_tried_again(job_sessions, concurrent_user, pdf):
    await _set_status(job_sessions, pdf, status="failed", error_message="old error")

    waiting = asyncio.create_task(_ensure_indexed(job_sessions, pdf, concurrent_user))
    await _wait_for_job(job_sessions, pdf)
    status = await _status(job_sessions, pdf)
    assert (status.status, status.error_message) == ("not_indexed", None)

    await _set_status(job_sessions, pdf, status="indexed")
    await waiting


async def test_gives_up_waiting_with_in_progress(job_sessions, concurrent_user, pdf):
    with pytest.raises(IndexInProgressError):
        await _ensure_indexed(job_sessions, pdf, concurrent_user, wait_seconds=0.05)


async def test_other_sessions_see_indexing_while_it_runs(
    job_sessions, concurrent_user, pdf, monkeypatch, tmp_path
):
    seen: list[str] = []

    async def read(path):
        seen.append((await _status(job_sessions, pdf)).status)
        block = RawBlock(
            block_type="paragraph",
            content="A finding about retrieval that is long enough to keep. " * 5,
            page_number=1,
        )
        return ExtractedDocument(
            title=None, blocks=[block], page_count=1, extraction_backend="pymupdf"
        )

    async def download(self, pdf_row, user, db):
        return tmp_path / "paper.pdf"

    async def embed(self, texts):
        return [TEST_EMBEDDING for _ in texts]

    monkeypatch.setattr(module, "extract_in_own_process", read)
    monkeypatch.setattr(IndexingService, "download_pdf_for_row", download)
    monkeypatch.setattr(module.EmbeddingService, "embed_texts", embed)

    await run_indexing(pdf.id, concurrent_user.id)
    await run_indexing(pdf.id, concurrent_user.id)  # already indexed: does nothing

    assert seen == ["indexing"]
    assert (await _status(job_sessions, pdf)).status == "indexed"


async def test_a_failure_is_recorded(job_sessions, concurrent_user, pdf, monkeypatch):
    async def download(self, pdf_row, user, db):
        raise IndexingError("Failed to download PDF: gone")

    monkeypatch.setattr(IndexingService, "download_pdf_for_row", download)

    await run_indexing(pdf.id, concurrent_user.id)

    status = await _status(job_sessions, pdf)
    assert (status.status, status.error_message) == (
        "failed",
        "Failed to download PDF: gone",
    )


async def test_a_deleted_pdf_is_skipped(job_sessions, concurrent_user, pdf):
    async with job_sessions() as db:
        await db.delete(await db.get_one(Pdf, pdf.id))
        await db.commit()

    await run_indexing(pdf.id, concurrent_user.id)

    assert await _status(job_sessions, pdf) is None
