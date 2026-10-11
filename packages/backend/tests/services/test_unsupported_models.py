"""Tests for the learned set of models OpenCode won't serve over /chat/completions.

Pinned here: a refusal is remembered under the plan it was met on (our key is
on Go), persisted in the background so other workers learn it on their next
refresh, readable without waiting on the database, and forgettable.
"""

import asyncio

import pytest
from sqlalchemy import delete, select

from app.db.models import UnsupportedUpstreamModel
from app.services.unsupported_models import UnsupportedModels, source_for_provider


@pytest.fixture
async def clean_table(concurrent_session_factory):
    async def wipe():
        async with concurrent_session_factory() as db:
            await db.execute(delete(UnsupportedUpstreamModel))
            await db.commit()

    await wipe()
    yield
    await wipe()


def test_each_opencode_key_maps_to_its_plan():
    # Our key is on Go: what it learns holds for users' Go keys too.
    assert source_for_provider("opencode") == "opencode-go"
    assert source_for_provider("opencode-go") == "opencode-go"
    assert source_for_provider("opencode-zen") == "opencode-zen"
    # OpenRouter and Claude never answer ModelProtocolUnsupported.
    assert source_for_provider("openrouter") is None
    assert source_for_provider("anthropic") is None


def test_a_refusal_is_known_at_once_without_a_database():
    known = UnsupportedModels()

    known.record("opencode-zen", "gpt-6-luna")
    known.record("openrouter", "anything")  # not an OpenCode source: ignored
    known.record("opencode", "")  # no model: ignored

    assert known.is_unsupported("opencode-zen", "gpt-6-luna")
    assert not known.is_unsupported("opencode-go", "gpt-6-luna")
    assert known.for_source("opencode-zen") == {"gpt-6-luna"}
    assert known.all() == {("opencode-zen", "gpt-6-luna")}
    assert not known.is_unsupported("opencode-zen", None)


@pytest.mark.asyncio
async def test_a_refusal_is_persisted_and_reaches_other_workers(
    concurrent_session_factory, clean_table
):
    learner = UnsupportedModels()
    learner.configure(concurrent_session_factory)
    learner.record("opencode", "claude-haiku-5-5")
    learner.record("opencode", "claude-haiku-5-5")  # seen again: one row
    await asyncio.gather(*learner._pending)

    other_worker = UnsupportedModels()
    async with concurrent_session_factory() as db:
        await other_worker.refresh(db)
        rows = (await db.execute(select(UnsupportedUpstreamModel))).scalars().all()

    assert other_worker.is_unsupported("opencode-go", "claude-haiku-5-5")
    assert [(r.source, r.model_id, r.reason) for r in rows] == [
        ("opencode-go", "claude-haiku-5-5", "protocol_unsupported")
    ]


@pytest.mark.asyncio
async def test_a_failed_write_never_reaches_the_caller():
    class Broken:
        def __call__(self):
            raise RuntimeError("database down")

    learner = UnsupportedModels()
    learner.configure(Broken())
    learner.record("opencode-go", "grok-4.7")
    await asyncio.gather(*learner._pending)

    # Still known in this process; the write is retried by the next refusal.
    assert learner.is_unsupported("opencode-go", "grok-4.7")


@pytest.mark.asyncio
async def test_forget_clears_it_everywhere(concurrent_session_factory, clean_table):
    known = UnsupportedModels()
    async with concurrent_session_factory() as db:
        db.add(
            UnsupportedUpstreamModel(
                source="opencode-go",
                model_id="minimax-m3",
                reason="protocol_unsupported",
            )
        )
        await db.commit()
        await known.refresh(db)
        assert known.is_unsupported("opencode-go", "minimax-m3")

        assert await known.forget(db, "opencode-go", "minimax-m3") is True
        await db.commit()
        assert await known.forget(db, "opencode-go", "minimax-m3") is False

    assert not known.is_unsupported("opencode-go", "minimax-m3")
