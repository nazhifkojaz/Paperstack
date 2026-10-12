"""Which wire format each OpenCode model answers in.

OpenCode serves every model in one native format (OpenAI Chat Completions,
Anthropic Messages or OpenAI Responses) and translates some models into the
others. Asked in a format it has no translation for, a model answers
``ModelProtocolUnsupported`` before anything runs. The app speaks all three, so
each model's format is learned the first time chat is refused
(``format_detection``) and remembered here; a model with no entry is spoken to
over chat. ``none`` means refused in all three, the only state a picker locks.

Reads are synchronous, like ``config_service``: the dispatcher and the pickers
ask on every request and have no reason to wait on the database. The map is
filled at startup and by the same periodic refresh as the config cache, so a
format learned by one worker reaches the others within a minute. Writes go
through their own session, fire-and-forget: learning a format must never slow
down or break the reply that discovered it.
"""

from __future__ import annotations

import asyncio
import logging

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from app.db.models import UpstreamModelFormat

logger = logging.getLogger(__name__)

CHAT = "chat"
MESSAGES = "messages"
RESPONSES = "responses"
NONE = "none"
# Every format the app can speak, in the order detection tries them.
FORMATS = (CHAT, MESSAGES, RESPONSES)

# Wire provider name -> the source whose model list it serves. Our own OpenCode
# key is on the Go plan, so a format learned there holds for users' Go keys too.
_SOURCE_FOR_PROVIDER = {
    "opencode": "opencode-go",
    "opencode-go": "opencode-go",
    "opencode-zen": "opencode-zen",
}


def source_for_provider(provider: str) -> str | None:
    return _SOURCE_FOR_PROVIDER.get(provider)


class ModelFormats:
    def __init__(self) -> None:
        # Only formats other than chat are kept: no entry means chat.
        self._known: dict[tuple[str, str], str] = {}
        self._pending: set[asyncio.Task] = set()
        self._session_factory = None

    def configure(self, session_factory) -> None:
        """Where learned formats are written. Unset in tests: memory only."""
        self._session_factory = session_factory

    @property
    def persists(self) -> bool:
        """Whether what is learned here is written to the database."""
        return self._session_factory is not None

    def format_for(self, source: str | None, model_id: str | None) -> str:
        if not source or not model_id:
            return CHAT
        return self._known.get((source, model_id), CHAT)

    def is_unsupported(self, source: str, model_id: str | None) -> bool:
        """Refused in every format the app speaks."""
        return self.format_for(source, model_id) == NONE

    def for_source(self, source: str) -> dict[str, str]:
        """Model id -> format, for every model of ``source`` not on chat."""
        return {m: f for (s, m), f in self._known.items() if s == source}

    def unsupported_for_source(self, source: str) -> frozenset[str]:
        return frozenset(m for m, f in self.for_source(source).items() if f == NONE)

    def all(self) -> dict[tuple[str, str], str]:
        return dict(self._known)

    def record(self, provider: str, model_id: str, fmt: str) -> None:
        """Note the format ``model_id`` answers in on ``provider``.

        Persisted in the background. Chat is the default, so recording it
        removes the entry instead of storing one.
        """
        source = source_for_provider(provider)
        if source is None or not model_id or fmt not in (*FORMATS, NONE):
            return
        key = (source, model_id)
        if self._known.get(key, CHAT) != fmt:
            logger.warning(
                "%s serves %s over %s; remembering it", source, model_id, fmt
            )
        known = dict(self._known)
        if fmt == CHAT:
            known.pop(key, None)
        else:
            known[key] = fmt
        self._known = known
        if self._session_factory is None:
            return
        try:
            task = asyncio.get_running_loop().create_task(
                self._persist(source, model_id, fmt)
            )
        except RuntimeError:
            return
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def flush(self) -> None:
        """Wait for the background writes in flight. For a process about to exit.

        A request never waits on these; a short-lived script (the smoke probe)
        does, or what it learned dies with it.
        """
        while self._pending:
            await asyncio.gather(*self._pending, return_exceptions=True)

    async def _persist(self, source: str, model_id: str, fmt: str) -> None:
        try:
            async with self._session_factory() as db:
                if fmt == CHAT:
                    await db.execute(
                        delete(UpstreamModelFormat).where(
                            UpstreamModelFormat.source == source,
                            UpstreamModelFormat.model_id == model_id,
                        )
                    )
                else:
                    await db.execute(
                        insert(UpstreamModelFormat)
                        .values(source=source, model_id=model_id, format=fmt)
                        .on_conflict_do_update(
                            index_elements=["source", "model_id"],
                            set_={
                                "format": fmt,
                                "detected_at": func.now(),
                                "last_seen_at": func.now(),
                            },
                        )
                    )
                await db.commit()
        except Exception:
            logger.warning(
                "Couldn't record %s/%s as %s", source, model_id, fmt, exc_info=True
            )

    async def refresh(self, db: AsyncSession) -> None:
        """Replace the map from the table. Never raises; keeps the old map on error."""
        try:
            rows = (
                await db.execute(
                    select(
                        UpstreamModelFormat.source,
                        UpstreamModelFormat.model_id,
                        UpstreamModelFormat.format,
                    )
                )
            ).all()
        except SQLAlchemyError:
            logger.exception("Refreshing model formats failed; keeping the old map")
            return
        self._known = {
            (r.source, r.model_id): r.format for r in rows if r.format != CHAT
        }

    async def forget(self, db: AsyncSession, source: str, model_id: str) -> bool:
        """Clear one entry (the admin's "Detect again"). True if it existed.

        The next call speaks chat again and, if refused, detects afresh.
        """
        result = await db.execute(
            delete(UpstreamModelFormat).where(
                UpstreamModelFormat.source == source,
                UpstreamModelFormat.model_id == model_id,
            )
        )
        known = dict(self._known)
        known.pop((source, model_id), None)
        self._known = known
        return bool(result.rowcount)

    def reset(self) -> None:
        """Test helper."""
        self._known = {}


model_formats = ModelFormats()
