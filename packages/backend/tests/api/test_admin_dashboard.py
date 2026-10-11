"""Tests for the /v1/admin/dashboard endpoints (Phase C).

Seeded usage_events → aggregation correctness for all endpoints: day
buckets, token sums (null semantics), key_mode splits, top-user ordering,
LIMIT, ``days`` validation, feature-slug validation, and admin-only
access.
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

    async def test_days_must_be_7_30_or_90(self, admin_api):
        for bad in (0, 1, 14, 31, 365):
            resp = await admin_api.get(
                "/v1/admin/dashboard/usage", params={"days": bad}
            )
            assert resp.status_code == 422, f"days={bad} should be rejected"
        for good in (7, 30, 90):
            assert (
                await admin_api.get("/v1/admin/dashboard/usage", params={"days": good})
            ).status_code == 200, f"days={good} should be accepted"

    async def test_series_carries_per_day_error_counts(
        self, admin_api, db_session, platform_admin
    ):
        """The error overlay needs per-day error counts, on the calls scale."""
        today = _utc_today_start()
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            created_at=today + timedelta(hours=1),
        )
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            status="error",
            created_at=today + timedelta(hours=2),
        )
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            status="error",
            created_at=today - timedelta(days=1),
        )

        data = (
            await admin_api.get("/v1/admin/dashboard/usage", params={"days": 7})
        ).json()
        by_date = {d["date"]: d for d in data["series"]}
        today_key = today.replace(tzinfo=None).isoformat()
        yesterday_key = (today - timedelta(days=1)).replace(tzinfo=None).isoformat()
        assert by_date[today_key]["events"] == 2
        assert by_date[today_key]["errors"] == 1
        assert by_date[yesterday_key]["events"] == 1
        assert by_date[yesterday_key]["errors"] == 1
        empty = by_date[(today - timedelta(days=5)).replace(tzinfo=None).isoformat()]
        assert empty["events"] == 0
        assert empty["errors"] == 0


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

    async def test_users_own_keys_stay_traceable_by_plan(
        self, admin_api, db_session, platform_admin
    ):
        """BYOK has no catalog rows any more; the dashboard never needed them.

        A user's OpenCode traffic is recorded per plan, apart from ours on the
        same Go models, and each opens its own detail page.
        """
        for provider, key_mode in (
            ("opencode", "app"),
            ("opencode-go", "byok"),
            ("opencode-zen", "byok"),
        ):
            await _add_event(
                db_session,
                user_id=platform_admin.id,
                model="glm-5.3",
                provider=provider,
                key_mode=key_mode,
                input_tokens=10,
            )

        resp = await admin_api.get("/v1/admin/dashboard/models", params={"days": 7})
        rows = {(r["provider"], r["key_mode"]) for r in resp.json()["models"]}
        assert rows == {
            ("opencode", "app"),
            ("opencode-go", "byok"),
            ("opencode-zen", "byok"),
        }

        detail = await admin_api.get("/v1/admin/dashboard/models/opencode-zen/glm-5.3")
        assert detail.status_code == 200
        assert detail.json()["requests"] == 1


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
class TestDashboardFeatureDetail:
    async def test_detail_aggregations_series_models_users(
        self, admin_api, db_session, platform_admin
    ):
        from app.core import security

        today = _utc_today_start()
        other = User(
            github_id=4001,
            github_login="detail-user",
            display_name="Detail User",
            email="detail@example.com",
            access_token=security.encrypt_token("gh_detail"),
        )
        db_session.add(other)
        await db_session.flush()

        # chat, today, admin, app key
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            feature="chat",
            input_tokens=10,
            output_tokens=5,
            cached_tokens=2,
            latency_ms=100,
            created_at=today + timedelta(hours=1),
        )
        # chat, yesterday, other user, byok — errored
        await _add_event(
            db_session,
            user_id=other.id,
            feature="chat",
            model="vendor/y",
            key_mode="byok",
            input_tokens=20,
            latency_ms=300,
            status="error",
            created_at=today - timedelta(days=1) + timedelta(hours=2),
        )
        # Different feature — excluded everywhere.
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            feature="summary",
            input_tokens=999,
            latency_ms=999,
        )
        # Same feature, out of window — excluded.
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            feature="chat",
            input_tokens=1000,
            created_at=today - timedelta(days=10),
        )

        resp = await admin_api.get("/v1/admin/dashboard/features/chat")
        assert resp.status_code == 200
        data = resp.json()

        assert data["feature"] == "chat"
        assert data["days"] == 7
        assert data["events"] == 2
        assert data["errors"] == 1
        assert data["distinct_users"] == 2
        assert data["input_tokens"] == 30
        assert data["output_tokens"] == 5
        assert data["cached_tokens"] == 2
        assert data["avg_latency_ms"] == 200.0  # (100+300)/2

        # Series: 7 zero-filled days, only chat events, null tokens on
        # empty days — never 0.
        assert len(data["series"]) == 7
        by_date = {d["date"]: d for d in data["series"]}
        today_key = today.replace(tzinfo=None).isoformat()
        yesterday_key = (today - timedelta(days=1)).replace(tzinfo=None).isoformat()
        assert by_date[today_key]["events"] == 1
        assert by_date[today_key]["active_users"] == 1
        assert by_date[yesterday_key]["input_tokens"] == 20
        empty = by_date[(today - timedelta(days=5)).replace(tzinfo=None).isoformat()]
        assert empty["events"] == 0
        assert empty["input_tokens"] is None

        models = {(m["model"], m["provider"], m["key_mode"]): m for m in data["models"]}
        assert set(models) == {
            ("vendor/m", "openrouter", "app"),
            ("vendor/y", "openrouter", "byok"),
        }
        byok = models[("vendor/y", "openrouter", "byok")]
        assert byok["requests"] == 1
        assert byok["errors"] == 1

        users = data["users"]
        assert len(users) == 2
        assert users[0]["user_id"] == str(other.id)  # 20 tokens > 15
        assert users[0]["email"] == "detail@example.com"
        assert users[1]["total_tokens"] == 15

    async def test_all_null_tokens_stay_null(
        self, admin_api, db_session, platform_admin
    ):
        """Null is 'not reported', never 0 (landmine 2)."""
        await _add_event(
            db_session, user_id=platform_admin.id, feature="chat", latency_ms=90
        )

        data = (await admin_api.get("/v1/admin/dashboard/features/chat")).json()
        assert data["events"] == 1
        assert data["input_tokens"] is None
        assert data["output_tokens"] is None
        assert data["cached_tokens"] is None
        assert data["avg_latency_ms"] == 90.0

    async def test_users_capped_at_10(self, admin_api, db_session, platform_admin):
        from app.core import security

        now = datetime.now(timezone.utc)
        consumers = [
            User(
                github_id=5000 + i,
                github_login=f"consumer-{i}",
                display_name=f"Consumer {i}",
                access_token=security.encrypt_token(f"gh_c_{i}"),
                created_at=now - timedelta(days=1),
            )
            for i in range(12)
        ]
        db_session.add_all(consumers)
        await db_session.flush()
        for i, u in enumerate(consumers):
            await _add_event(
                db_session,
                user_id=u.id,
                feature="chat",
                input_tokens=100 - i,  # deterministic ordering
            )

        data = (await admin_api.get("/v1/admin/dashboard/features/chat")).json()
        assert len(data["users"]) == 10
        assert data["users"][0]["user_id"] == str(consumers[0].id)
        assert data["users"][-1]["input_tokens"] == 91  # consumers[9]

    async def test_unknown_feature_slug_is_422(self, admin_api):
        resp = await admin_api.get("/v1/admin/dashboard/features/not-a-feature")
        assert resp.status_code == 422

    async def test_days_must_be_7_or_30(self, admin_api):
        resp = await admin_api.get(
            "/v1/admin/dashboard/features/chat", params={"days": 14}
        )
        assert resp.status_code == 422
        assert (
            await admin_api.get(
                "/v1/admin/dashboard/features/chat", params={"days": 30}
            )
        ).status_code == 200


@pytest.mark.asyncio
class TestDashboardModelDetail:
    async def test_slashed_model_id_end_to_end_and_provider_scoping(
        self, admin_api, db_session, platform_admin
    ):
        """OpenRouter ids contain slashes — the :path param must capture
        them whole, and the same id under another provider must stay a
        separate model."""
        today = _utc_today_start()
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            provider="openrouter",
            model="openai/gpt-4o",
            input_tokens=100,
            output_tokens=40,
            cached_tokens=20,
            latency_ms=200,
            created_at=today + timedelta(hours=1),
        )
        # Same id, other provider: invisible to the openrouter detail.
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            provider="opencode",
            model="openai/gpt-4o",
            input_tokens=999,
        )

        for path in (
            "/v1/admin/dashboard/models/openrouter/openai/gpt-4o",
            "/v1/admin/dashboard/models/openrouter/openai%2Fgpt-4o",
        ):
            resp = await admin_api.get(path)
            assert resp.status_code == 200, path
            data = resp.json()
            assert data["provider"] == "openrouter"
            assert data["model"] == "openai/gpt-4o"
            assert data["requests"] == 1
            assert data["input_tokens"] == 100
            assert data["cache_share"] == 0.2

        # The opencode twin only sees its own event.
        resp = await admin_api.get("/v1/admin/dashboard/models/opencode/openai/gpt-4o")
        assert resp.status_code == 200
        twin = resp.json()
        assert twin["requests"] == 1
        assert twin["input_tokens"] == 999
        assert twin["cache_share"] is None  # no tokens reported → no share

    async def test_kpis_error_rate_and_cache_share_with_nulls(
        self, admin_api, db_session, platform_admin
    ):
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            provider="openrouter",
            model="openai/gpt-4o",
            input_tokens=60,
            cached_tokens=20,
            latency_ms=100,
        )
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            provider="openrouter",
            model="openai/gpt-4o",
            input_tokens=40,
            latency_ms=300,
            status="error",
        )
        # Two rows that report nothing — counted, but never as zero tokens.
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            provider="openrouter",
            model="openai/gpt-4o",
        )
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            provider="openrouter",
            model="openai/gpt-4o",
        )

        data = (
            await admin_api.get("/v1/admin/dashboard/models/openrouter/openai/gpt-4o")
        ).json()
        assert data["requests"] == 4
        assert data["errors"] == 1
        assert data["error_rate"] == 0.25
        assert data["input_tokens"] == 100
        assert data["output_tokens"] is None
        assert data["cached_tokens"] == 20
        assert data["cache_share"] == 0.2
        assert data["avg_latency_ms"] == 200.0  # avg over reported latencies

    async def test_series_features_and_key_modes(
        self, admin_api, db_session, platform_admin
    ):
        today = _utc_today_start()
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            feature="chat",
            provider="openrouter",
            model="openai/gpt-4o",
            key_mode="app",
            input_tokens=10,
            output_tokens=5,
            latency_ms=100,
            created_at=today + timedelta(hours=1),
        )
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            feature="summary",
            provider="openrouter",
            model="openai/gpt-4o",
            key_mode="byok",
            input_tokens=20,
            latency_ms=300,
            status="error",
            created_at=today - timedelta(days=1) + timedelta(hours=2),
        )
        # Different model — excluded everywhere.
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            provider="openrouter",
            model="vendor/other",
            input_tokens=1000,
        )
        # Same model, out of window — excluded.
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            provider="openrouter",
            model="openai/gpt-4o",
            feature="chat",
            created_at=today - timedelta(days=10),
        )

        data = (
            await admin_api.get("/v1/admin/dashboard/models/openrouter/openai/gpt-4o")
        ).json()

        assert len(data["series"]) == 7  # zero-filled
        by_date = {d["date"]: d for d in data["series"]}
        today_key = today.replace(tzinfo=None).isoformat()
        yesterday_key = (today - timedelta(days=1)).replace(tzinfo=None).isoformat()
        assert by_date[today_key]["requests"] == 1
        assert by_date[today_key]["errors"] == 0
        assert by_date[today_key]["avg_latency_ms"] == 100.0
        assert by_date[yesterday_key]["requests"] == 1
        assert by_date[yesterday_key]["errors"] == 1
        empty = by_date[(today - timedelta(days=5)).replace(tzinfo=None).isoformat()]
        assert empty["requests"] == 0
        assert empty["input_tokens"] is None
        assert empty["avg_latency_ms"] is None

        features = {f["feature"]: f for f in data["features"]}
        assert set(features) == {"chat", "summary"}
        assert features["summary"]["input_tokens"] == 20

        key_modes = {k["key_mode"]: k for k in data["key_modes"]}
        assert set(key_modes) == {"app", "byok"}
        assert key_modes["app"]["requests"] == 1
        assert key_modes["byok"]["input_tokens"] == 20

    async def test_unknown_model_in_window_is_404(
        self, admin_api, db_session, platform_admin
    ):
        # Model ids are only known from usage_events: no rows, no model.
        resp = await admin_api.get("/v1/admin/dashboard/models/openrouter/vendor/nope")
        assert resp.status_code == 404

        # Events exist, but outside both windows.
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            provider="openrouter",
            model="openai/old",
            created_at=datetime.now(timezone.utc) - timedelta(days=40),
        )
        base = "/v1/admin/dashboard/models/openrouter/openai/old"
        assert (await admin_api.get(base)).status_code == 404
        assert (await admin_api.get(base, params={"days": 30})).status_code == 404

    async def test_empty_model_segment_is_422(self, admin_api):
        resp = await admin_api.get("/v1/admin/dashboard/models/openrouter/")
        assert resp.status_code == 422

    async def test_days_must_be_7_or_30(self, admin_api, db_session, platform_admin):
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            provider="openrouter",
            model="openai/gpt-4o",
        )
        base = "/v1/admin/dashboard/models/openrouter/openai/gpt-4o"
        assert (await admin_api.get(base, params={"days": 14})).status_code == 422
        assert (await admin_api.get(base, params={"days": 30})).status_code == 200


@pytest.mark.asyncio
class TestDashboardUserDetail:
    async def test_system_sentinel_maps_to_null_user_rows(
        self, admin_api, db_session, platform_admin
    ):
        today = _utc_today_start()
        await _add_event(
            db_session,
            user_id=None,
            feature="chat",
            input_tokens=10,
            output_tokens=5,
            latency_ms=100,
            created_at=today + timedelta(hours=1),
        )
        await _add_event(
            db_session,
            user_id=None,
            feature="summary",
            input_tokens=20,
            created_at=today - timedelta(days=1) + timedelta(hours=2),
        )
        # A real user's events — invisible to the system sentinel.
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            input_tokens=999,
        )

        resp = await admin_api.get("/v1/admin/dashboard/users/system")
        assert resp.status_code == 200
        data = resp.json()
        assert data["is_system"] is True
        assert data["user_id"] is None
        assert data["email"] is None
        assert data["display_name"] is None
        assert data["calls"] == 2
        assert data["input_tokens"] == 30

        assert len(data["series"]) == 7
        by_date = {d["date"]: d for d in data["series"]}
        today_key = today.replace(tzinfo=None).isoformat()
        assert by_date[today_key]["events"] == 1
        assert by_date[today_key]["active_users"] == 1  # derived, not COUNT(NULL)
        assert (
            by_date[(today - timedelta(days=5)).replace(tzinfo=None).isoformat()][
                "events"
            ]
            == 0
        )

        assert {f["feature"] for f in data["features"]} == {"chat", "summary"}

    async def test_system_sentinel_with_no_events_is_not_404(self, admin_api):
        """Emptiness is never a 404 for the sentinel (landmine)."""
        resp = await admin_api.get("/v1/admin/dashboard/users/system")
        assert resp.status_code == 200
        data = resp.json()
        assert data["is_system"] is True
        assert data["calls"] == 0
        assert data["active_days"] == 0
        assert data["input_tokens"] is None  # not reported, not zero
        assert len(data["series"]) == 7  # zero-filled

    async def test_user_with_events_and_active_days(
        self, admin_api, db_session, platform_admin
    ):
        today = _utc_today_start()
        for offset, feature in ((0, "chat"), (1, "chat"), (3, "summary")):
            await _add_event(
                db_session,
                user_id=platform_admin.id,
                feature=feature,
                provider="openrouter",
                model="openai/gpt-4o",
                key_mode="app",
                input_tokens=10,
                output_tokens=5,
                latency_ms=100,
                created_at=today - timedelta(days=offset) + timedelta(hours=1),
            )
        # Errored call today still counts as an active day.
        await _add_event(
            db_session,
            user_id=platform_admin.id,
            feature="chat",
            provider="openrouter",
            model="openai/gpt-4o",
            key_mode="app",
            status="error",
            created_at=today + timedelta(hours=2),
        )
        # Another user's events — excluded.
        await _add_event(db_session, user_id=None, input_tokens=999)

        resp = await admin_api.get(f"/v1/admin/dashboard/users/{platform_admin.id}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["is_system"] is False
        assert data["user_id"] == str(platform_admin.id)
        assert data["email"] == "dashboard-admin@example.com"
        assert data["calls"] == 4
        assert data["errors"] == 1
        assert data["active_days"] == 3  # days 0, 1, 3
        assert data["features_used"] == 2

        models = {(m["model"], m["provider"], m["key_mode"]) for m in data["models"]}
        assert models == {("openai/gpt-4o", "openrouter", "app")}

    async def test_existing_user_with_no_events_is_valid_empty_state(
        self, admin_api, db_session, platform_admin
    ):
        """404 only when the user row doesn't exist — not for emptiness."""
        resp = await admin_api.get(f"/v1/admin/dashboard/users/{platform_admin.id}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["calls"] == 0
        assert data["active_days"] == 0
        assert data["features_used"] == 0
        assert data["input_tokens"] is None
        assert data["series"][-1]["events"] == 0
        assert data["features"] == []
        assert data["models"] == []

    async def test_unknown_user_uuid_is_404(self, admin_api):
        import uuid as uuidlib

        unknown = uuidlib.uuid4()
        resp = await admin_api.get(f"/v1/admin/dashboard/users/{unknown}")
        assert resp.status_code == 404

    async def test_malformed_user_id_is_422(self, admin_api):
        # "top" itself must still reach the sibling route, so anything
        # that is neither a UUID nor "system" is a validation error.
        for bad in ("not-a-uuid", "top-ish", "system_backup"):
            resp = await admin_api.get(f"/v1/admin/dashboard/users/{bad}")
            assert resp.status_code == 422, bad

    async def test_days_must_be_7_or_30(self, admin_api):
        assert (
            await admin_api.get("/v1/admin/dashboard/users/system", params={"days": 14})
        ).status_code == 422
        assert (
            await admin_api.get("/v1/admin/dashboard/users/system", params={"days": 30})
        ).status_code == 200


@pytest.mark.asyncio
class TestDashboardAuthorization:
    async def test_non_admin_gets_403_on_every_dashboard_route(
        self, client, auth_headers
    ):
        for path in (
            "/v1/admin/dashboard/overview",
            "/v1/admin/dashboard/usage",
            "/v1/admin/dashboard/models",
            "/v1/admin/dashboard/models/openrouter/vendor/x",
            "/v1/admin/dashboard/users/top",
            "/v1/admin/dashboard/users/system",
            "/v1/admin/dashboard/features/chat",
        ):
            resp = await client.get(path, headers=auth_headers)
            assert resp.status_code == 403, f"GET {path} was not 403"

    async def test_anonymous_gets_401(self, client):
        resp = await client.get("/v1/admin/dashboard/overview")
        assert resp.status_code == 401
