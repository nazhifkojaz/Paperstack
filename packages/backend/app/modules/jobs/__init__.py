"""Background jobs: how the API hands slow work to the worker (app/worker).

A job says what to do, never how to pay for it: API keys are looked up by the
worker and must not go in a payload, because payloads sit in the database.
"""

from app.modules.jobs.failed import (
    FailedJob,
    QueueState,
    failed_jobs,
    failed_kind,
    forget_errors_of,
    forget_failed,
    forget_old_errors,
    queue_state,
    retry_failed,
)
from app.modules.jobs.queue import (
    AutoHighlight,
    BuildGraph,
    BuildInsight,
    CopyFile,
    DeleteAccount,
    DeleteFile,
    IndexPdf,
    JobPayload,
    Priority,
    SummarizePdf,
    active_keys,
    cancel,
    count_active,
    drop_waiting,
    enqueue,
    enqueue_bulk,
    is_active,
)

__all__ = [
    "AutoHighlight",
    "BuildGraph",
    "BuildInsight",
    "CopyFile",
    "DeleteAccount",
    "DeleteFile",
    "FailedJob",
    "IndexPdf",
    "JobPayload",
    "Priority",
    "QueueState",
    "SummarizePdf",
    "active_keys",
    "cancel",
    "count_active",
    "drop_waiting",
    "enqueue",
    "enqueue_bulk",
    "failed_jobs",
    "failed_kind",
    "forget_errors_of",
    "forget_failed",
    "forget_old_errors",
    "is_active",
    "queue_state",
    "retry_failed",
]
