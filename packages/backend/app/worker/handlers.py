"""Which function runs each kind of job, and how many of a kind run at once.

A job whose process died is started again by the next worker, so every function
here has to cope with running twice.
"""

import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta

import httpx
from pgqueuer import PgQueuer
from pgqueuer.errors import RetryRequested
from pgqueuer.models import Job

from app.modules.account import run_account_deletion
from app.modules.jobs import (
    AutoHighlight,
    BuildGraph,
    BuildInsight,
    CopyFile,
    DeleteAccount,
    DeleteFile,
    IndexPdf,
    JobPayload,
    SummarizePdf,
)
from app.modules.library import find_details
from app.services.auto_highlight_service import run_auto_highlight_job
from app.services.file_copy_service import run_copy_job
from app.services.graph_service import run_graph_build
from app.services.indexing_service import run_indexing
from app.services.insight_service import run_insight_job
from app.services.pdf_files import run_delete_file
from app.services.suggestion_service import run_suggestions
from app.services.summary_service import run_summary_job

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
RETRY_DELAY = timedelta(seconds=30)


def register_handlers(pgq: PgQueuer, llm_client: httpx.AsyncClient) -> None:
    async def index_pdf(job: IndexPdf) -> None:
        try:
            await find_details(job.pdf_id, job.user_id)
        except Exception:
            # Search and chat work without them, and people can type them in.
            logger.exception("Finding the details of pdf %s failed", job.pdf_id)
        await run_indexing(job.pdf_id, job.user_id)

    async def summarize_pdf(job: SummarizePdf) -> None:
        await run_summary_job(job.pdf_id, job.user_id, llm_client)

    async def build_insight(job: BuildInsight) -> None:
        await run_insight_job(job.collection_id, job.user_id, job.insight, llm_client)

    async def build_graph(job: BuildGraph) -> None:
        await run_graph_build(job.collection_id, job.user_id)
        # It needs the same references, which the graph has just looked up.
        await run_suggestions(job.collection_id, job.user_id)

    async def auto_highlight(job: AutoHighlight) -> None:
        await run_auto_highlight_job(job.cache_id, job.user_id, llm_client)

    async def delete_file(job: DeleteFile) -> None:
        await run_delete_file(job.storage_key)

    async def copy_file(job: CopyFile) -> None:
        await run_copy_job(job.pdf_id, job.user_id)

    async def delete_account(job: DeleteAccount) -> None:
        await run_account_deletion(job.user_id)

    # Summaries and highlights wait for their paper's index job, so indexing has
    # to keep a limit of its own: under a shared one they could fill every slot
    # and wait for each other forever.
    _register(pgq, IndexPdf, index_pdf, at_once=3)
    _register(pgq, SummarizePdf, summarize_pdf, at_once=4)
    _register(pgq, AutoHighlight, auto_highlight, at_once=4)
    _register(pgq, BuildInsight, build_insight, at_once=4)
    _register(pgq, BuildGraph, build_graph, at_once=2)
    _register(pgq, DeleteFile, delete_file, at_once=4)
    _register(pgq, CopyFile, copy_file, at_once=2)
    _register(pgq, DeleteAccount, delete_account, at_once=1)


def _register[Payload: JobPayload](
    pgq: PgQueuer,
    payload_type: type[Payload],
    run: Callable[[Payload], Awaitable[None]],
    *,
    at_once: int,
) -> None:
    async def handle(job: Job) -> None:
        payload = payload_type.model_validate_json(job.payload or b"")
        try:
            await run(payload)
        except Exception as exc:
            # The functions record their own failures. What still gets here is
            # trouble around them, such as the database restarting.
            if job.attempts + 1 >= MAX_ATTEMPTS:
                raise
            raise RetryRequested(delay=RETRY_DELAY, reason=repr(exc)) from exc

    # "hold" keeps a job that failed for good in the queue table, to look into.
    pgq.entrypoint(payload_type.kind, concurrency_limit=at_once, on_failure="hold")(
        handle
    )
