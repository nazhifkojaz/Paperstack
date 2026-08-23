"""Tests for the /v1/admin/dashboard endpoints (Phase C).

Seeded usage_events → aggregation correctness for all four endpoints: day
buckets, token sums (null semantics), key_mode splits, top-user ordering,
LIMIT, ``days`` validation, and admin-only access.
"""

from datetime import datetime, timedelta, timezone
from typing import AsyncGenerator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.db.models import ChatMessage, Pdf, UsageEvent, User
from app.main import app


def _utc_today_start() -> datetime:
    return datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


@pytest_asyncio.fixture
async def platform_admin(db_session) -> User:
    from app.core import security

    now = datetime.now(timezone.utc)
    user = User(
        github_id=424243,
        github_login="dashboard-admin",
        display_name="Dashboard Admin",
        email="dashboard-admin@example.com",
        role="admin",
        access_token=security.encrypt_token("gh_dash_admin"),
        created_at=now - timedelta(days=90),
        updated_at=now,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest_asyncio.fixture
async def admin_api(db_session, platform_admin) -> AsyncGenerator[AsyncClient, None]:
    from app.api import deps

    async def override_get_db():
        yield db_session

    async def override_current_user():
        return platform_admin

    app.dependency_overrides[deps.get_db] = override_get_db
    app.dependency_overrides[deps.get_current_user] = override_current_user
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as ac:
            yield ac
    finally:
        app.dependency_overrides = {}


async def _add_event(
    db_session,
    *,
    user_id=None,
    feature="chat",
    provider="openrouter",
    model="vendor/m",
    key_mode="app",
    input_tokens=None,
    output_tokens=None,
    cached_tokens=None,
    latency_ms=None,
    status="ok",
    created_at=None,
):
    db_session.add(
        UsageEvent(
            user_id=user_id,
            feature=feature,
            provider=provider,
            model=model,
            key_mode=key_mode,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
            latency_ms=latency_ms,
            status=status,
            created_at=created_at or datetime.now(timezone.utc),
        )
    )
    await db_session.flush()


@pytest.mark.asyncio
class TestDashboardOverview:
    async def test_counts_and_token_sums(self, admin_api, db_session, platform_admin):
        today = _utc_today_start()
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            input_tokens=10,
            output_tokens=20,
            cached_tokens=5,
            latency_ms=100,
        )
        # Null-token row: ignored by the sums, still counted as an event.
        await _add_event(db_session, user_id=platform_admin.id)
        # Error row: counted in events AND errors.
        await _add_event(
            db_session, user_id=platform_admin.id, status="error", latency_ms=50
        )
        # Yesterday's row: outside "today", must not appear.
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            input_tokens=999,
            created_at=today - timedelta(hours=1),
        )

        resp = await admin_api.get("/v1/admin/dashboard/overview")
        assert resp.status_code == 200
        data = resp.json()
        assert data["events_today"] == 3
        assert data["errors_today"] == 1
        assert data["active_users_today"] == 1
        assert data["tokens_in_today"] == 10
        assert data["tokens_out_today"] == 20
        assert data["tokens_cached_today"] == 5
        # platform_admin was created 90d ago; the signup windows stay clean.
        assert data["signups_7d"] == 0
        assert data["signups_30d"] == 0

    async def test_signup_windows(self, admin_api, db_session, platform_admin):
        now = datetime.now(timezone.utc)
        db_session.add_all(
            [
                User(
                    github_id=1001,
                    github_login="old-user",
                    display_name="Old",
                    created_at=now - timedelta(days=60),
                ),
                User(
                    github_id=1002,
                    github_login="month-user",
                    display_name="Month",
                    created_at=now - timedelta(days=10),
                ),
                User(
                    github_id=1003,
                    github_login="week-user",
                    display_name="Week",
                    created_at=now - timedelta(days=2),
                ),
            ]
        )
        await db_session.flush()

        data = (await admin_api.get("/v1/admin/dashboard/overview")).json()
        assert data["total_users"] == 4  # 3 seeded + the admin
        assert data["signups_30d"] == 2
        assert data["signups_7d"] == 1

    async def test_all_null_tokens_stay_null(
        self, admin_api, db_session, platform_admin
    ):
        """Null is 'not reported', never 0 (landmine 2)."""
        await _add_event(db_session, user_id=platform_admin.id)

        data = (await admin_api.get("/v1/admin/dashboard/overview")).json()
        assert data["events_today"] == 1
        assert data["tokens_in_today"] is None
        assert data["tokens_out_today"] is None
        assert data["tokens_cached_today"] is None


@pytest.mark.asyncio
class TestDashboardUsage:
    async def test_day_buckets_and_feature_totals(
        self, admin_api, db_session, platform_admin
    ):
        today = _utc_today_start()
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            feature="chat",
            input_tokens=10,
            output_tokens=5,
            cached_tokens=2,
            created_at=today + timedelta(hours=2),
        )
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            feature="summary",
            input_tokens=7,
            created_at=today - timedelta(days=1),
        )
        # Outside the 7-day window entirely.
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            input_tokens=1000,
            created_at=today - timedelta(days=10),
        )

        resp = await admin_api.get("/v1/admin/dashboard/usage", params={"days": 7})
        assert resp.status_code == 200
        data = resp.json()

        assert data["days"] == 7
        assert len(data["series"]) == 7  # zero-filled
        by_date = {d["date"]: d for d in data["series"]}
        today_key = today.replace(tzinfo=None).isoformat()
        yesterday_key = (today - timedelta(days=1)).replace(tzinfo=None).isoformat()
        assert by_date[today_key]["events"] == 1
        assert by_date[today_key]["input_tokens"] == 10
        assert by_date[today_key]["active_users"] == 1
        assert by_date[yesterday_key]["events"] == 1
        assert by_date[yesterday_key]["input_tokens"] == 7
        # Empty day: zero events, null tokens (not zero).
        empty = by_date[(today - timedelta(days=5)).replace(tzinfo=None).isoformat()]
        assert empty["events"] == 0
        assert empty["input_tokens"] is None
        assert empty["active_users"] == 0

        features = {f["feature"]: f for f in data["features"]}
        assert features["chat"]["events"] == 1
        assert features["summary"]["input_tokens"] == 7
        assert len(features) == 2  # the 10-day-old event is out of window

    async def test_growth_and_activity_come_from_source_tables(
        self, admin_api, db_session, platform_admin
    ):
        today = _utc_today_start()
        db_session.add(
            User(
                github_id=2001,
                github_login="grown-user",
                display_name="Grown",
                created_at=today + timedelta(hours=1),
            )
        )
        pdf = Pdf(
            user_id=platform_admin.id,
            title="Growth PDF",
            filename="g.pdf",
            uploaded_at=today + timedelta(hours=1),
        )
        db_session.add(pdf)
        await db_session.flush()
        from app.db.models import ChatConversation

        conversation = ChatConversation(user_id=platform_admin.id)
        db_session.add(conversation)
        await db_session.flush()
        db_session.add(
            ChatMessage(
                conversation_id=conversation.id,
                role="user",
                content="hello",
                created_at=today + timedelta(hours=1),
            )
        )
        # usage_events stays empty for this test on purpose.
        await db_session.flush()

        data = (
            await admin_api.get("/v1/admin/dashboard/usage", params={"days": 7})
        ).json()
        today_key = today.replace(tzinfo=None).isoformat()

        growth = {d["date"]: d["signups"] for d in data["growth"]}
        assert growth[today_key] >= 1  # grown-user (admin fixture user is 90d old)

        activity = {d["date"]: d for d in data["activity"]}
        assert activity[today_key]["pdfs"] == 1
        assert activity[today_key]["chat_messages"] == 1

        # Every day of the window is present in each series, zero-filled.
        assert len(data["series"]) == 7
        assert len(data["growth"]) == 7
        assert len(data["activity"]) == 7

    async def test_days_must_be_7_or_30(self, admin_api):
        for bad in (0, 1, 14, 31, 365):
            resp = await admin_api.get(
                "/v1/admin/dashboard/usage", params={"days": bad}
            )
            assert resp.status_code == 422, f"days={bad} should be rejected"
        assert (
            await admin_api.get("/v1/admin/dashboard/usage", params={"days": 30})
        ).status_code == 200


@pytest.mark.asyncio
class TestDashboardModels:
    async def test_rows_split_by_key_mode(self, admin_api, db_session, platform_admin):
        now = datetime.now(timezone.utc)
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            model="vendor/x",
            provider="openrouter",
            key_mode="app",
            input_tokens=10,
            output_tokens=5,
            latency_ms=100,
        )
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            model="vendor/x",
            provider="openrouter",
            key_mode="app",
            input_tokens=20,
            latency_ms=300,
            status="error",
        )
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            model="vendor/x",
            provider="openrouter",
            key_mode="byok",
            input_tokens=40,
            latency_ms=200,
        )
        # Same model id, different provider → its own row.
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            model="vendor/x",
            provider="opencode",
            key_mode="app",
        )
        # Out of window.
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            model="vendor/old",
            created_at=now - timedelta(days=40),
        )

        resp = await admin_api.get("/v1/admin/dashboard/models", params={"days": 30})
        assert resp.status_code == 200
        rows = {
            (r["model"], r["provider"], r["key_mode"]): r for r in resp.json()["models"]
        }
        assert set(rows) == {
            ("vendor/x", "openrouter", "app"),
            ("vendor/x", "openrouter", "byok"),
            ("vendor/x", "opencode", "app"),
        }

        app_row = rows[("vendor/x", "openrouter", "app")]
        assert app_row["requests"] == 2
        assert app_row["input_tokens"] == 30
        assert app_row["output_tokens"] == 5
        assert app_row["errors"] == 1
        assert app_row["avg_latency_ms"] == 200.0  # (100+300)/2

        byok_row = rows[("vendor/x", "openrouter", "byok")]
        assert byok_row["requests"] == 1
        assert byok_row["errors"] == 0  # SUM(CASE) — 0, not null
        assert byok_row["cached_tokens"] is None  # no event reported any

    async def test_days_must_be_7_or_30(self, admin_api):
        resp = await admin_api.get("/v1/admin/dashboard/models", params={"days": 14})
        assert resp.status_code == 422


@pytest.mark.asyncio
class TestDashboardTopUsers:
    async def _seed_users(self, db_session, count):
        from app.core import security

        users = []
        for i in range(count):
            user = User(
                github_id=3000 + i,
                github_login=f"top-user-{i}",
                display_name=f"Top {i}",
                email=f"top{i}@example.com",
                access_token=security.encrypt_token(f"gh_top_{i}"),
                created_at=datetime.now(timezone.utc) - timedelta(days=1),
            )
            db_session.add(user)
            users.append(user)
        await db_session.flush()
        return users

    async def test_ordering_by_tokens_then_events_with_limit(
        self, admin_api, db_session, platform_admin
    ):
        users = await self._seed_users(db_session, 3)

        # user 0: biggest tokens (100) via one event
        await _add_event(
            db_session, user_id=users[0].id, input_tokens=60, output_tokens=40
        )
        # user 1: 50 tokens across two events — more events, fewer tokens
        await _add_event(
            db_session, user_id=users[1].id, input_tokens=25, output_tokens=25
        )
        await _add_event(
            db_session, user_id=users[1].id, input_tokens=0, output_tokens=0
        )
        # user 2: no events at all — absent
        # system (null user_id): present with null identity
        await _add_event(db_session, user_id=None, input_tokens=1)
        # Out of window.
        await _add_event(
            db_session,
            user_id=users[2].id,
            input_tokens=500,
            created_at=datetime.now(timezone.utc) - timedelta(days=40),
        )

        resp = await admin_api.get("/v1/admin/dashboard/users/top", params={"days": 30})
        assert resp.status_code == 200
        rows = resp.json()["users"]

        assert len(rows) == 3
        assert rows[0]["user_id"] == str(users[0].id)
        assert rows[0]["email"] == "top0@example.com"
        assert rows[0]["total_tokens"] == 100
        assert rows[1]["user_id"] == str(users[1].id)
        assert rows[1]["events"] == 2
        assert rows[1]["total_tokens"] == 50
        assert rows[2]["user_id"] is None  # system row, ordered last (1 token)
        assert rows[2]["email"] is None

    async def test_limit_bounds_and_cap(self, admin_api):
        assert (
            await admin_api.get("/v1/admin/dashboard/users/top", params={"limit": 26})
        ).status_code == 422
        assert (
            await admin_api.get("/v1/admin/dashboard/users/top", params={"limit": 0})
        ).status_code == 422
        assert (
            await admin_api.get("/v1/admin/dashboard/users/top", params={"limit": 25})
        ).status_code == 200

    async def test_days_must_be_7_or_30(self, admin_api):
        resp = await admin_api.get("/v1/admin/dashboard/users/top", params={"days": 14})
        assert resp.status_code == 422


@pytest.mark.asyncio
class TestDashboardAuthorization:
    async def test_non_admin_gets_403_on_every_dashboard_route(
        self, client, auth_headers
    ):
        for path in (
            "/v1/admin/dashboard/overview",
            "/v1/admin/dashboard/usage",
            "/v1/admin/dashboard/models",
            "/v1/admin/dashboard/users/top",
        ):
            resp = await client.get(path, headers=auth_headers)
            assert resp.status_code == 403, f"GET {path} was not 403"

    async def test_anonymous_gets_401(self, client):
        resp = await client.get("/v1/admin/dashboard/overview")
        assert resp.status_code == 401
