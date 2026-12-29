"""What the API and the worker both need for as long as they run."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from app.core.anthropic_client import close_anthropic_client
from app.db.engine import SessionLocal
from app.services.config_service import config_service, refresh_config_periodically
from app.services.model_formats import model_formats


@asynccontextmanager
async def runtime() -> AsyncIterator[None]:
    """Load the settings kept in the database, and keep them fresh.

    Loading before any work starts means the first call reads the live catalog
    rather than the built-in fallback. A failure is logged and swallowed inside
    refresh(): the process still starts, on the fallback catalog, rather than
    refusing to over a database blip.
    """
    async with SessionLocal() as session:
        await config_service.refresh(session)
        await model_formats.refresh(session)
    model_formats.configure(SessionLocal)
    refresh_task = asyncio.create_task(refresh_config_periodically(SessionLocal))
    try:
        yield
    finally:
        refresh_task.cancel()
        with suppress(asyncio.CancelledError):
            await refresh_task
        await close_anthropic_client()
