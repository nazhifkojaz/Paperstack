"""Tests for the learned wire format of each OpenCode model.

Pinned here: a format is remembered under the plan it was met on (our key is
on Go), chat is the default and is never stored, a learned format is persisted
in the background so other workers pick it up on their next refresh, it is
readable without waiting on the database, and it is forgettable.
"""

import pytest
from sqlalchemy import delete, select

from app.db.models import UpstreamModelFormat
from app.services.model_formats import ModelFormats, source_for_provider


@pytest.fixture
async def clean_table(concurrent_session_factory):
    async def wipe():
        async with concurrent_session_factory() as db:
            await db.execute(delete(UpstreamModelFormat))
            await db.commit()

    await wipe()
    yield
    await wipe()


def test_each_opencode_key_maps_to_its_plan():
    # Our key is on Go: what it learns holds for users' Go keys too.
    assert source_for_provider("opencode") == "opencode-go"
    assert source_for_provider("opencode-go") == "opencode-go"
    assert source_for_provider("opencode-zen") == "opencode-zen"
    # OpenRouter and Claude speak one format each; nothing to learn.
    assert source_for_provider("openrouter") is None
    assert source_for_provider("anthropic") is None


def test_unknown_models_speak_chat():
    formats = ModelFormats()
    assert formats.format_for("opencode-go", "glm-5.3") == "chat"
    assert formats.format_for(None, "glm-5.3") == "chat"
    assert formats.format_for("opencode-go", None) == "chat"
    assert not formats.is_unsupported("opencode-go", "glm-5.3")


def test_a_format_is_known_at_once_without_a_database():
    formats = ModelFormats()

    formats.record("opencode-zen", "gpt-6-luna", "responses")
    formats.record("opencode", "claude-haiku-5-5", "messages")
    formats.record("opencode-zen", "gemini-3.8-flash", "none")
    formats.record("openrouter", "anything", "messages")  # not OpenCode: ignored
    formats.record("opencode", "", "messages")  # no model: ignored
    formats.record("opencode", "glm-5.3", "telepathy")  # not a format: ignored

    assert formats.format_for("opencode-zen", "gpt-6-luna") == "responses"
    assert formats.format_for("opencode-go", "gpt-6-luna") == "chat"
    assert formats.format_for("opencode-go", "claude-haiku-5-5") == "messages"
    assert formats.is_unsupported("opencode-zen", "gemini-3.8-flash")
    assert formats.for_source("opencode-zen") == {
        "gpt-6-luna": "responses",
        "gemini-3.8-flash": "none",
    }
    assert formats.unsupported_for_source("opencode-zen") == {"gemini-3.8-flash"}
    assert len(formats.all()) == 3


def test_recording_chat_clears_the_entry():
    formats = ModelFormats()
    formats.record("opencode-go", "minimax-m3", "messages")
    formats.record("opencode-go", "minimax-m3", "chat")
    assert formats.all() == {}


@pytest.mark.asyncio
async def test_a_format_is_persisted_and_reaches_other_workers(
    concurrent_session_factory, clean_table
):
    learner = ModelFormats()
    learner.configure(concurrent_session_factory)
    learner.record("opencode", "claude-haiku-5-5", "messages")
    await learner.flush()
    learner.record("opencode", "claude-haiku-5-5", "responses")  # changed: one row
    await learner.flush()

    other_worker = ModelFormats()
    async with concurrent_session_factory() as db:
        await other_worker.refresh(db)
        rows = (await db.execute(select(UpstreamModelFormat))).scalars().all()

    assert other_worker.format_for("opencode-go", "claude-haiku-5-5") == "responses"
    assert [(r.source, r.model_id, r.format) for r in rows] == [
        ("opencode-go", "claude-haiku-5-5", "responses")
    ]


@pytest.mark.asyncio
async def test_recording_chat_deletes_the_row(concurrent_session_factory, clean_table):
    learner = ModelFormats()
    learner.configure(concurrent_session_factory)
    learner.record("opencode-go", "minimax-m3", "messages")
    await learner.flush()
    learner.record("opencode-go", "minimax-m3", "chat")
    await learner.flush()

    async with concurrent_session_factory() as db:
        rows = (await db.execute(select(UpstreamModelFormat))).scalars().all()
    assert rows == []


@pytest.mark.asyncio
async def test_a_failed_write_never_reaches_the_caller():
    class Broken:
        def __call__(self):
            raise RuntimeError("database down")

    learner = ModelFormats()
    learner.configure(Broken())
    learner.record("opencode-go", "grok-4.7", "responses")
    await learner.flush()

    # Still known in this process; the write is retried by the next detection.
    assert learner.format_for("opencode-go", "grok-4.7") == "responses"


@pytest.mark.asyncio
async def test_flush_waits_for_every_write(concurrent_session_factory, clean_table):
    # What a short-lived script relies on: nothing learned is lost at exit.
    learner = ModelFormats()
    learner.configure(concurrent_session_factory)
    for model in ("gpt-6-luna", "grok-4.7", "grok-4.6"):
        learner.record("opencode-go", model, "responses")
    await learner.flush()

    assert not learner._pending
    async with concurrent_session_factory() as db:
        rows = (await db.execute(select(UpstreamModelFormat))).scalars().all()
    assert {r.model_id for r in rows} == {"gpt-6-luna", "grok-4.7", "grok-4.6"}


@pytest.mark.asyncio
async def test_flush_with_nothing_pending_returns():
    await ModelFormats().flush()


@pytest.mark.asyncio
async def test_forget_clears_it_everywhere(concurrent_session_factory, clean_table):
    formats = ModelFormats()
    async with concurrent_session_factory() as db:
        db.add(
            UpstreamModelFormat(
                source="opencode-zen", model_id="gemini-3.8-flash", format="none"
            )
        )
        await db.commit()
        await formats.refresh(db)
        assert formats.is_unsupported("opencode-zen", "gemini-3.8-flash")

        assert await formats.forget(db, "opencode-zen", "gemini-3.8-flash") is True
        await db.commit()
        assert await formats.forget(db, "opencode-zen", "gemini-3.8-flash") is False

    assert formats.format_for("opencode-zen", "gemini-3.8-flash") == "chat"


@pytest.mark.asyncio
async def test_the_table_rejects_an_unknown_format(
    concurrent_session_factory, clean_table
):
    from sqlalchemy.exc import IntegrityError

    async with concurrent_session_factory() as db:
        db.add(UpstreamModelFormat(source="opencode-go", model_id="x", format="grpc"))
        with pytest.raises(IntegrityError):
            await db.commit()
