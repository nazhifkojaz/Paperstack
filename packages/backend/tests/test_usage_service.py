"""Tests for usage_service.record_usage_event (Phase A4)."""

import pytest
from sqlalchemy import select

from app.db.models import UsageEvent
from app.services.llm_service import TokenUsage
from app.services.usage_service import effective_model_alias, record_usage_event


@pytest.mark.asyncio
async def test_record_usage_event_inserts_row(db_session, test_user):
    await record_usage_event(
        db_session,
        user_id=test_user.id,
        feature="chat",
        provider="openrouter",
        model="openai/gpt-5.5",
        key_mode="app",
        usage=TokenUsage(input_tokens=10, output_tokens=20, cached_tokens=5),
        latency_ms=1234,
    )
    await db_session.flush()

    row = (await db_session.execute(select(UsageEvent))).scalar_one()
    assert row.user_id == test_user.id
    assert row.feature == "chat"
    assert row.provider == "openrouter"
    assert row.model == "openai/gpt-5.5"
    assert row.key_mode == "app"
    assert row.input_tokens == 10
    assert row.output_tokens == 20
    assert row.cached_tokens == 5
    assert row.latency_ms == 1234
    assert row.status == "ok"
    # Unaliased model: nothing extra to attribute it to.
    assert row.model_alias is None


@pytest.mark.asyncio
async def test_record_usage_event_keeps_alias_and_upstream_apart(db_session, test_user):
    """`model` is what the provider was sent; `model_alias` is what was picked.

    Once PaperSmart is re-pointable from /admin, collapsing the two would make
    "what did PaperSmart cost us" unanswerable the moment it moves.
    """
    await record_usage_event(
        db_session,
        user_id=test_user.id,
        feature="chat",
        provider="opencode",
        model="glm-5.3",
        model_alias="paper-smart",
        key_mode="app",
        usage=TokenUsage(input_tokens=1, output_tokens=2),
        latency_ms=10,
    )
    await db_session.flush()

    row = (await db_session.execute(select(UsageEvent))).scalar_one()
    assert row.model == "glm-5.3"
    assert row.model_alias == "paper-smart"


@pytest.mark.asyncio
async def test_record_usage_event_null_usage_and_user(db_session):
    await record_usage_event(
        db_session,
        user_id=None,
        feature="auto_highlight_quick",
        provider="opencode",
        model="deepseek-v4-flash",
        key_mode="byok",
        usage=None,
        latency_ms=None,
        status="error",
    )
    await db_session.flush()

    row = (await db_session.execute(select(UsageEvent))).scalar_one()
    assert row.user_id is None
    assert row.input_tokens is None
    assert row.output_tokens is None
    assert row.cached_tokens is None
    assert row.latency_ms is None
    assert row.status == "error"


class _RaisingSession:
    """Session whose every operation raises — must not propagate."""

    def add(self, obj):
        raise RuntimeError("boom")

    async def flush(self):
        raise RuntimeError("boom")

    async def commit(self):
        raise RuntimeError("boom")


@pytest.mark.asyncio
async def test_record_usage_event_fail_open(caplog):
    with caplog.at_level("WARNING", logger="app.services.usage_service"):
        await record_usage_event(
            _RaisingSession(),
            user_id=None,
            feature="summary",
            provider="opencode",
            model="m",
            key_mode="app",
            usage=None,
            latency_ms=1,
        )
    assert any("Failed to record usage event" in r.message for r in caplog.records)


class _TrackingSession:
    """Session that records commit/flush calls but accepts adds."""

    def __init__(self):
        self.added = []
        self.commits = 0
        self.flushes = 0

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        self.flushes += 1

    async def commit(self):
        self.commits += 1


@pytest.mark.asyncio
async def test_record_usage_event_never_commits():
    session = _TrackingSession()
    await record_usage_event(
        session,
        user_id=None,
        feature="chat",
        provider="openrouter",
        model="m",
        key_mode="app",
        usage=None,
        latency_ms=5,
    )
    assert len(session.added) == 1
    assert session.commits == 0
    assert session.flushes == 0


class _Svc:
    def __init__(self, alias):
        self.last_model_alias = alias


def test_effective_model_alias_reads_the_service_attribute():
    assert effective_model_alias(_Svc("paper-smart")) == "paper-smart"
    assert effective_model_alias(_Svc(None)) is None


def test_effective_model_alias_survives_a_mock_llm_service():
    """The wiring suites pass MagicMock LLM services; a mock attribute is not
    a model id and must never reach the column."""
    from unittest.mock import MagicMock

    assert effective_model_alias(MagicMock()) is None
    assert effective_model_alias(object()) is None
