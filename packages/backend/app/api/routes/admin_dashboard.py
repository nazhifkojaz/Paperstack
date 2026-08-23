"""Read-only aggregation endpoints for the /admin usage dashboard.

Every query is bounded by the ``days`` window (7 or 30) and aggregated in
SQL (date_trunc + GROUP BY) over the append-only usage_events table, with
growth/activity series from users.created_at / pdfs / chat_messages — those
predate telemetry, which starts empty at deploy time.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from enum import IntEnum

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import case, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_admin
from app.core.config import settings
from app.db.models import ChatMessage, Pdf, UsageEvent, User
from app.middleware.rate_limit import limiter
from app.schemas.admin import (
    DashboardActivityDay,
    DashboardFeatureUsage,
    DashboardGrowthDay,
    DashboardModelsResponse,
    DashboardModelRow,
    DashboardOverview,
    DashboardTopUsersResponse,
    DashboardTopUserRow,
    DashboardUsageDay,
    DashboardUsageResponse,
)

router = APIRouter()


class DaysWindow(IntEnum):
    """IntEnum rather than Literal: query params arrive as strings, and
    Literal validation is strict-equality (no int coercion), so a Literal
    would reject every well-formed ?days=30 request."""

    d7 = 7
    d30 = 30


# error count within a group: SUM(CASE status='error') stays 0 (not null)
# when no row errored, unlike a filtered COUNT over an empty set.
_ERROR_COUNT = func.sum(case((UsageEvent.status == "error", 1), else_=0))


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _today_start(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def _window_start(days: int) -> datetime:
    """Start of the oldest day bucket: ``days`` buckets ending today (UTC)."""
    return _today_start(_utc_now()) - timedelta(days=days - 1)


def _day_range(days: int) -> list[datetime]:
    """Naive UTC midnights for each bucket — matches _day_bucket keys."""
    first = _window_start(days).replace(tzinfo=None)
    return [first + timedelta(days=i) for i in range(days)]


def _day_bucket(column):
    """date_trunc pinned to UTC.

    Plain ``date_trunc('day', ts)`` would follow the session TimeZone, so a
    server set to anything but UTC would hand back buckets that never match
    the zero-filled UTC day keys.
    """
    return func.date_trunc("day", column.op("AT TIME ZONE")("UTC")).label("day")


@router.get("/dashboard/overview", response_model=DashboardOverview)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def dashboard_overview(
    request: Request,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Headline stat cards: user totals, today's activity and tokens."""
    now = _utc_now()
    today_start = _today_start(now)

    user_counts = (
        await db.execute(
            select(
                func.count().label("total"),
                func.count()
                .filter(User.created_at >= now - timedelta(days=7))
                .label("signups_7d"),
                func.count()
                .filter(User.created_at >= now - timedelta(days=30))
                .label("signups_30d"),
            ).select_from(User)
        )
    ).one()

    event_counts = (
        await db.execute(
            select(
                func.count(distinct(UsageEvent.user_id)).label("active_users"),
                func.count().label("events"),
                _ERROR_COUNT.label("errors"),
                func.sum(UsageEvent.input_tokens).label("tokens_in"),
                func.sum(UsageEvent.output_tokens).label("tokens_out"),
                func.sum(UsageEvent.cached_tokens).label("tokens_cached"),
            ).where(UsageEvent.created_at >= today_start)
        )
    ).one()

    return DashboardOverview(
        total_users=user_counts.total,
        signups_7d=user_counts.signups_7d,
        signups_30d=user_counts.signups_30d,
        active_users_today=event_counts.active_users,
        events_today=event_counts.events,
        errors_today=int(event_counts.errors or 0),
        tokens_in_today=event_counts.tokens_in,
        tokens_out_today=event_counts.tokens_out,
        tokens_cached_today=event_counts.tokens_cached,
    )


async def _daily_series(
    db: AsyncSession,
    column,
    count_column,
    start: datetime,
) -> dict[datetime, int]:
    """Generic per-day counts of ``count_column`` grouped by UTC day bucket."""
    day = _day_bucket(column)
    rows = await db.execute(
        select(day, func.count(count_column)).where(column >= start).group_by(day)
    )
    return {r[0]: r[1] for r in rows.all()}


@router.get("/dashboard/usage", response_model=DashboardUsageResponse)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def dashboard_usage(
    request: Request,
    days: DaysWindow = Query(default=DaysWindow.d7),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Daily usage series, per-feature totals, and growth/activity series."""
    start = _window_start(days)

    day = _day_bucket(UsageEvent.created_at)
    usage_rows = (
        await db.execute(
            select(
                day,
                func.count().label("events"),
                func.sum(UsageEvent.input_tokens).label("tin"),
                func.sum(UsageEvent.output_tokens).label("tout"),
                func.sum(UsageEvent.cached_tokens).label("tcached"),
                func.count(distinct(UsageEvent.user_id)).label("active_users"),
            )
            .where(UsageEvent.created_at >= start)
            .group_by(day)
            .order_by(day)
        )
    ).all()

    usage_by_day = {r[0]: r for r in usage_rows}

    series = [
        DashboardUsageDay(
            date=d,
            events=usage_by_day[d][1] if d in usage_by_day else 0,
            input_tokens=usage_by_day[d][2] if d in usage_by_day else None,
            output_tokens=usage_by_day[d][3] if d in usage_by_day else None,
            cached_tokens=usage_by_day[d][4] if d in usage_by_day else None,
            active_users=usage_by_day[d][5] if d in usage_by_day else 0,
        )
        for d in _day_range(days)
    ]

    feature_rows = (
        await db.execute(
            select(
                UsageEvent.feature,
                func.count().label("events"),
                func.sum(UsageEvent.input_tokens),
                func.sum(UsageEvent.output_tokens),
                func.sum(UsageEvent.cached_tokens),
            )
            .where(UsageEvent.created_at >= start)
            .group_by(UsageEvent.feature)
            .order_by(func.count().desc())
        )
    ).all()
    features = [
        DashboardFeatureUsage(
            feature=r[0],
            events=r[1],
            input_tokens=r[2],
            output_tokens=r[3],
            cached_tokens=r[4],
        )
        for r in feature_rows
    ]

    # Growth/activity come from tables that predate telemetry — the series
    # is populated from deploy-minus-nothing, not from usage_events age.
    # (pdfs tracks upload time as uploaded_at, not created_at.)
    signups = await _daily_series(db, User.created_at, User.id, start)
    pdf_counts = await _daily_series(db, Pdf.uploaded_at, Pdf.id, start)
    message_counts = await _daily_series(
        db, ChatMessage.created_at, ChatMessage.id, start
    )
    growth = [
        DashboardGrowthDay(date=d, signups=signups.get(d, 0)) for d in _day_range(days)
    ]
    activity = [
        DashboardActivityDay(
            date=d,
            pdfs=pdf_counts.get(d, 0),
            chat_messages=message_counts.get(d, 0),
        )
        for d in _day_range(days)
    ]

    return DashboardUsageResponse(
        days=int(days),
        series=series,
        features=features,
        growth=growth,
        activity=activity,
    )


@router.get("/dashboard/models", response_model=DashboardModelsResponse)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def dashboard_models(
    request: Request,
    days: DaysWindow = Query(default=DaysWindow.d7),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Per-model aggregates over the window, split by key_mode."""
    start = _window_start(days)

    rows = (
        await db.execute(
            select(
                UsageEvent.model,
                UsageEvent.provider,
                UsageEvent.key_mode,
                func.count().label("requests"),
                func.sum(UsageEvent.input_tokens),
                func.sum(UsageEvent.output_tokens),
                func.sum(UsageEvent.cached_tokens),
                func.avg(UsageEvent.latency_ms),
                _ERROR_COUNT.label("errors"),
            )
            .where(UsageEvent.created_at >= start)
            .group_by(UsageEvent.model, UsageEvent.provider, UsageEvent.key_mode)
            .order_by(func.count().desc())
        )
    ).all()

    return DashboardModelsResponse(
        days=int(days),
        models=[
            DashboardModelRow(
                model=r[0],
                provider=r[1],
                key_mode=r[2],
                requests=r[3],
                input_tokens=r[4],
                output_tokens=r[5],
                cached_tokens=r[6],
                avg_latency_ms=round(r[7], 1) if r[7] is not None else None,
                errors=int(r[8] or 0),
            )
            for r in rows
        ],
    )


@router.get("/dashboard/users/top", response_model=DashboardTopUsersResponse)
@limiter.limit(settings.RATE_LIMIT_ADMIN)
async def dashboard_top_users(
    request: Request,
    days: DaysWindow = Query(default=DaysWindow.d7),
    limit: int = Query(default=25, ge=1, le=25),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Top consumers by total tokens (input+output), events as tiebreak."""
    start = _window_start(days)

    total_tokens = (
        func.sum(func.coalesce(UsageEvent.input_tokens, 0))
        + func.sum(func.coalesce(UsageEvent.output_tokens, 0))
    ).label("total_tokens")

    rows = (
        await db.execute(
            select(
                UsageEvent.user_id,
                User.email,
                User.display_name,
                func.count().label("events"),
                func.sum(UsageEvent.input_tokens),
                func.sum(UsageEvent.output_tokens),
                func.sum(UsageEvent.cached_tokens),
                total_tokens,
            )
            .outerjoin(User, UsageEvent.user_id == User.id)
            .where(UsageEvent.created_at >= start)
            .group_by(UsageEvent.user_id, User.email, User.display_name)
            .order_by(total_tokens.desc(), func.count().desc())
            .limit(limit)
        )
    ).all()

    return DashboardTopUsersResponse(
        days=int(days),
        users=[
            DashboardTopUserRow(
                user_id=r[0],
                email=r[1],
                display_name=r[2],
                events=r[3],
                input_tokens=r[4],
                output_tokens=r[5],
                cached_tokens=r[6],
                total_tokens=r[7],
            )
            for r in rows
        ],
    )
