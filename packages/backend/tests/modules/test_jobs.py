"""The job queue: jobs appear with the caller's transaction, once each."""

import asyncio
import os
import sys
import uuid
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.modules.jobs import IndexPdf, Priority, SummarizePdf, enqueue, is_active
from tests.conftest import queue_tables

BACKEND = Path(__file__).parents[2]


@pytest.fixture
def job() -> IndexPdf:
    return IndexPdf(user_id=uuid.uuid4(), pdf_id=uuid.uuid4())


@pytest_asyncio.fixture
async def sessions(concurrent_session_factory):
    """Real transactions: the shared db_session never commits for real."""
    yield concurrent_session_factory
    async with concurrent_session_factory() as db:
        await db.execute(text("DELETE FROM pgqueuer"))
        await db.commit()


async def _priorities(sessions, job) -> list[int]:
    async with sessions() as db:
        rows = await db.execute(
            text("SELECT priority FROM pgqueuer WHERE dedupe_key = :key"),
            {"key": job.key},
        )
        return list(rows.scalars())


async def test_rolled_back_request_leaves_no_job(sessions, job):
    async with sessions() as db:
        # First thing in the session, before any other statement: the case where
        # the insert would otherwise commit on its own.
        await enqueue(db, job)
        await db.rollback()

    assert await _priorities(sessions, job) == []


async def test_job_appears_only_when_the_request_commits(sessions, job):
    async with sessions() as db:
        await enqueue(db, job)
        assert await _priorities(sessions, job) == []
        await db.commit()

    assert await _priorities(sessions, job) == [Priority.NORMAL]


async def test_same_job_is_queued_once_and_can_only_move_up(sessions, job):
    for priority in (Priority.NORMAL, Priority.WAITING, Priority.BULK):
        async with sessions() as db:
            await enqueue(db, job, priority)
            await db.commit()

    assert await _priorities(sessions, job) == [Priority.WAITING]


async def test_simultaneous_requests_queue_one_job(sessions, job):
    async def request() -> None:
        async with sessions() as db:
            await enqueue(db, job)
            await db.commit()

    await asyncio.gather(*(request() for _ in range(5)))

    assert len(await _priorities(sessions, job)) == 1


async def test_is_active(sessions, job):
    other_kind = SummarizePdf(user_id=job.user_id, pdf_id=job.pdf_id)
    async with sessions() as db:
        assert not await is_active(db, job)
        await enqueue(db, job)
        assert await is_active(db, job)
        assert not await is_active(db, other_kind)


async def test_migrations_create_the_tables_pgqueuer_expects(test_engine, _db_tables):
    """Fails when PgQueuer is upgraded without a migration."""
    name = f"migrated_{uuid.uuid4().hex[:8]}"
    url = make_url(str(test_engine.url.render_as_string(hide_password=False)))
    admin = create_async_engine(url, isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text(f"CREATE DATABASE {name}"))
    migrated_url = url.set(database=name).render_as_string(hide_password=False)
    migrated = create_async_engine(migrated_url)
    try:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "head",
            cwd=BACKEND,
            env={
                **os.environ,
                "DATABASE_URL": migrated_url,
                "DEV_DATABASE_URL": migrated_url,
            },
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        output, _ = await process.communicate()
        assert process.returncode == 0, output.decode()

        async with migrated.connect() as conn:
            await (await queue_tables(conn)).verify_schema()
    finally:
        await migrated.dispose()
        async with admin.connect() as conn:
            await conn.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))
        await admin.dispose()
