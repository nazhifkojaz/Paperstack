"""Background jobs: how the API hands slow work to the worker (app/worker).

A job says what to do, never how to pay for it: API keys are looked up by the
worker and must not go in a payload, because payloads sit in the database.
"""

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
    "IndexPdf",
    "JobPayload",
    "Priority",
    "SummarizePdf",
    "active_keys",
    "cancel",
    "count_active",
    "drop_waiting",
    "enqueue",
    "enqueue_bulk",
    "is_active",
]
