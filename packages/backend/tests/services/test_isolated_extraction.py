"""Reading a PDF in its own process, with real processes."""

import asyncio
import sys

import pymupdf
import pytest

from app.services.exceptions import TextExtractionError
from app.services.extractors import isolated


@pytest.fixture(autouse=True)
def _fast_backend(monkeypatch):
    # The default backend loads a layout model for seconds in every process.
    monkeypatch.setattr(isolated.settings, "EXTRACTION_BACKEND", "pymupdf")


@pytest.fixture
def pdf_path(tmp_path):
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "Retrieval improves grounded answers.")
    path = tmp_path / "paper.pdf"
    document.save(path)
    return path


@pytest.fixture
def child(monkeypatch):
    """Replace what the child process runs."""

    def _set(code: str) -> None:
        start = asyncio.create_subprocess_exec
        monkeypatch.setattr(
            isolated.asyncio,
            "create_subprocess_exec",
            lambda *args: start(sys.executable, "-c", code),
        )

    return _set


async def test_reads_with_the_configured_backend(pdf_path):
    document = await isolated.extract_in_own_process(pdf_path)

    assert document.extraction_backend == "pymupdf"
    assert document.page_count == 1
    assert "Retrieval improves" in document.blocks[0].content


async def test_a_broken_file_fails_with_a_readable_message(tmp_path):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"not a pdf")

    with pytest.raises(TextExtractionError, match="could not be read"):
        await isolated.extract_in_own_process(path)


async def test_a_locked_file_says_so(pdf_path, tmp_path):
    locked = tmp_path / "locked.pdf"
    with pymupdf.open(pdf_path) as document:
        document.save(
            locked, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="a", owner_pw="b"
        )

    with pytest.raises(TextExtractionError, match="locked with a password"):
        await isolated.extract_in_own_process(locked)


async def test_a_killed_reader_fails_only_that_pdf(pdf_path, child):
    child("import os, signal; os.kill(os.getpid(), signal.SIGKILL)")

    with pytest.raises(TextExtractionError, match="out of memory"):
        await isolated.extract_in_own_process(pdf_path)


async def test_a_stuck_reader_is_stopped(pdf_path, child, monkeypatch):
    child("import time; time.sleep(60)")
    monkeypatch.setattr(isolated, "TIMEOUT_SECONDS", 0.3)

    with pytest.raises(TextExtractionError, match="took too long"):
        await asyncio.wait_for(isolated.extract_in_own_process(pdf_path), timeout=5)


async def test_one_pdf_at_a_time(pdf_path, monkeypatch):
    running = 0
    most = 0
    start = asyncio.create_subprocess_exec

    async def counting(*args):
        nonlocal running, most
        running += 1
        most = max(most, running)
        process = await start(sys.executable, "-c", "import time; time.sleep(0.1)")
        await process.wait()
        running -= 1
        return process

    monkeypatch.setattr(isolated.asyncio, "create_subprocess_exec", counting)

    results = await asyncio.gather(
        *(isolated.extract_in_own_process(pdf_path) for _ in range(3)),
        return_exceptions=True,
    )

    assert most == 1
    assert len(results) == 3
