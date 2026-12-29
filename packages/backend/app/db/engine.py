from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from app.core.config import settings

# Notes on connection lifecycle (Neon free tier + long background tasks):
#   * pool_pre_ping validates a connection at checkout time only. If a session
#     holds a connection across a long external await (LLM call), it can die
#     idle and the next query fails. The real fix is short-scoped sessions in
#     background tasks; this engine config is a best-effort mitigation.
#   * server_settings.tcp_keepalives_* makes Postgres send keepalives on its
#     side of the socket so Neon's load balancer is more likely to notice and
#     cleanly close dead connections (lets pool_pre_ping catch them sooner).
#   * pool_recycle ensures no pooled connection lives longer than N seconds,
#     so a stale connection is replaced before it gets used.
engine = create_async_engine(
    settings.effective_database_url,
    pool_pre_ping=True,
    pool_recycle=1800,  # 30 min
    # Errors go to the logs, and the values can be someone's email address or text.
    hide_parameters=True,
    connect_args={
        "server_settings": {
            "tcp_keepalives_idle": "30",
            "tcp_keepalives_interval": "10",
            "tcp_keepalives_count": "3",
            "statement_timeout": "60000",  # 60s — kill runaway queries
            # Vector search looks at the nearest passages of all users first, and
            # drops those of others afterwards. This makes it look further until
            # it has enough; without it, someone can get no results at all.
            "hnsw.iterative_scan": "strict_order",
            # How many it looks at in one go. The default of 40 misses too many of
            # the best ones; this takes a few milliseconds more.
            "hnsw.ef_search": "200",
        },
    },
)

SessionLocal = async_sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency: a session for one request."""
    async with SessionLocal() as session:
        yield session
