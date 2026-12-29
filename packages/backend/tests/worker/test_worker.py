"""The worker process against a real queue."""

import asyncio
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from pgqueuer import PgQueuer
from pgqueuer.db import AsyncpgDriver
from sqlalchemy import text

from app.modules.jobs import (
    IndexPdf,
    JobPayload,
    enqueue,
    failed_jobs,
    retry_failed,
)
from app.worker import __main__ as worker
from app.worker import handlers


@pytest_asyncio.fixture
async def run_worker(job_sessions, test_engine, monkeypatch, tmp_path):
    """Start the worker on the test database; always stopped afterwards."""
    monkeypatch.setattr(
        worker,
        "settings",
        SimpleNamespace(
            effective_database_url=test_engine.url.render_as_string(hide_password=False)
        ),
    )
    monkeypatch.setattr(worker, "ALIVE_FILE", tmp_path / "alive")
    started: list[tuple[asyncio.Event, asyncio.Task[None]]] = []

    def _start() -> tuple[asyncio.Event, asyncio.Task[None]]:
        stop = asyncio.Event()
        started.append((stop, asyncio.create_task(worker.run_worker(stop))))
        return started[-1]

    yield _start
    for stop, task in started:
        stop.set()
        await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 10)
    async with job_sessions() as db:
        await db.execute(text("DELETE FROM pgqueuer"))
        await db.commit()


@pytest.fixture
def job() -> IndexPdf:
    return IndexPdf(user_id=uuid.uuid4(), pdf_id=uuid.uuid4())


async def _enqueue(sessions, job: JobPayload) -> None:
    async with sessions() as db:
        await enqueue(db, job)
        await db.commit()


async def _job_status(sessions, job: JobPayload) -> str | None:
    async with sessions() as db:
        return await db.scalar(
            text("SELECT status::text FROM pgqueuer WHERE dedupe_key = :key"),
            {"key": job.key},
        )


async def _until(condition) -> None:
    async with asyncio.timeout(10):
        while not await condition():
            await asyncio.sleep(0.02)


async def test_every_kind_of_job_has_a_handler():
    pgq = PgQueuer(AsyncpgDriver(SimpleNamespace()))
    handlers.register_handlers(pgq, SimpleNamespace())

    kinds = {payload.kind for payload in JobPayload.__subclasses__()}
    assert set(pgq.qm.entrypoint_registry) == kinds


async def test_runs_a_job_and_finishes_it_before_stopping(
    run_worker, job_sessions, job, monkeypatch
):
    received, finish = [], asyncio.Event()

    async def run_indexing(pdf_id, user_id):
        received.append((pdf_id, user_id))
        await finish.wait()

    monkeypatch.setattr(handlers, "run_indexing", run_indexing)
    stop, task = run_worker()
    await _enqueue(job_sessions, job)

    async def picked_up() -> bool:
        return bool(received)

    await _until(picked_up)
    stop.set()
    await asyncio.sleep(0.3)
    assert not task.done(), "stopped with a job still running"

    finish.set()
    await asyncio.wait_for(task, 10)
    assert received == [(job.pdf_id, job.user_id)]
    assert await _job_status(job_sessions, job) is None


async def test_a_passing_problem_is_retried(run_worker, job_sessions, job, monkeypatch):
    attempts = 0

    async def run_indexing(pdf_id, user_id):
        nonlocal attempts
        attempts += 1
        if attempts < handlers.MAX_ATTEMPTS:
            raise ConnectionError("database is restarting")

    monkeypatch.setattr(handlers, "run_indexing", run_indexing)
    monkeypatch.setattr(handlers, "RETRY_DELAY", timedelta(milliseconds=10))
    await _enqueue(job_sessions, job)
    run_worker()

    async def done() -> bool:
        return await _job_status(job_sessions, job) is None

    await _until(done)
    assert attempts == handlers.MAX_ATTEMPTS


async def test_a_lasting_problem_is_kept_to_look_into(
    run_worker, job_sessions, job, monkeypatch
):
    attempts = 0

    async def run_indexing(pdf_id, user_id):
        nonlocal attempts
        attempts += 1
        raise ConnectionError("still broken")

    monkeypatch.setattr(handlers, "run_indexing", run_indexing)
    monkeypatch.setattr(handlers, "RETRY_DELAY", timedelta(milliseconds=10))
    await _enqueue(job_sessions, job)
    run_worker()

    async def failed() -> bool:
        return await _job_status(job_sessions, job) == "failed"

    await _until(failed)
    assert attempts == handlers.MAX_ATTEMPTS

    async with job_sessions() as db:
        (kept,) = await failed_jobs(db)
    assert (kept.kind, kept.user_id) == ("index_pdf", job.user_id)
    assert kept.error == "ConnectionError: still broken"
    assert "run_indexing" in (kept.traceback or "")

    # Once the trouble is over, an admin tries it again.
    async def works_again(pdf_id, user_id):
        nonlocal attempts
        attempts = 0

    monkeypatch.setattr(handlers, "run_indexing", works_again)
    async with job_sessions() as db:
        await retry_failed(db, kept.id)
        await db.commit()

    async def done() -> bool:
        return await _job_status(job_sessions, job) is None

    await _until(done)
    assert attempts == 0


async def test_reports_that_it_is_alive(run_worker):
    run_worker()

    async def alive() -> bool:
        return worker.ALIVE_FILE.exists()

    await _until(alive)
