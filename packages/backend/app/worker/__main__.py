import asyncio
import logging
import os
import signal
from contextlib import suppress
from datetime import timedelta
from pathlib import Path

import asyncpg
from pgqueuer import PgQueuer
from pgqueuer.db import AsyncpgDriver
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.core.http_client import new_http_client
from app.db.engine import SessionLocal
from app.modules.jobs import forget_old_errors
from app.services.runtime import runtime
from app.worker.handlers import register_handlers

logger = logging.getLogger("app.worker")

# A job whose worker stops reporting for this long is given to another one.
HEARTBEAT_TIMEOUT = timedelta(seconds=60)
# Touched while the worker is alive; the container's health check reads its age.
ALIVE_FILE = Path(os.environ.get("WORKER_ALIVE_FILE", "/tmp/worker-alive"))
ALIVE_EVERY_SECONDS = 10
TIDY_UP_EVERY_SECONDS = 24 * 3600


async def run_worker(stop: asyncio.Event) -> None:
    """Run jobs until ``stop`` is set, then finish the ones already running."""
    url = make_url(settings.effective_database_url).set(drivername="postgresql")
    connection = await asyncpg.connect(url.render_as_string(hide_password=False))
    try:
        async with runtime(), new_http_client() as llm_client:
            pgq = PgQueuer(AsyncpgDriver(connection))
            register_handlers(pgq, llm_client)
            background = [
                asyncio.create_task(_shut_down_on(stop, pgq)),
                asyncio.create_task(_report_alive(pgq)),
                asyncio.create_task(_tidy_up()),
            ]
            try:
                await pgq.run(heartbeat_timeout=HEARTBEAT_TIMEOUT)
            finally:
                for task in background:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
    finally:
        await connection.close()


async def _shut_down_on(stop: asyncio.Event, pgq: PgQueuer) -> None:
    await stop.wait()
    logger.info("Stopping: taking no new jobs, finishing the running ones")
    pgq.shutdown.set()


async def _report_alive(pgq: PgQueuer) -> None:
    await pgq.qm.listening.wait()
    logger.info("Waiting for jobs")
    while True:
        ALIVE_FILE.touch()
        await asyncio.sleep(ALIVE_EVERY_SECONDS)


async def _tidy_up() -> None:
    while True:
        try:
            async with SessionLocal() as db:
                await forget_old_errors(db)
                await db.commit()
        except Exception:
            logger.exception("Removing old errors failed; trying again tomorrow")
        await asyncio.sleep(TIDY_UP_EVERY_SECONDS)


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    # Logs one line per request, with the full address.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signal_number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signal_number, stop.set)
    await run_worker(stop)


if __name__ == "__main__":
    asyncio.run(main())
