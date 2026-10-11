"""Models a provider lists but won't serve over /chat/completions.

OpenCode serves some model families only over other protocols and answers
``ModelProtocolUnsupported`` when one is asked for over chat completions. Its
model list doesn't say which ones, and finding out costs a real call on
somebody's key, so the first refusal is recorded and every picker flags the
model from then on: users can't pick it, and the admin sees why.

Reads are synchronous, like ``config_service``: the resolver and the pickers
ask on every request and have no reason to wait on the database. The set is
filled at startup and by the same periodic refresh as the config cache, so a
refusal learned by one worker reaches the others within a minute. Writes go
through their own session, fire-and-forget: a learned refusal must never slow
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

from app.db.models import UnsupportedUpstreamModel

logger = logging.getLogger(__name__)

PROTOCOL_UNSUPPORTED = "protocol_unsupported"

# Wire provider name -> the source whose model list it serves. Our own OpenCode
# key is on the Go plan, so a refusal there holds for users' Go keys too.
_SOURCE_FOR_PROVIDER = {
    "opencode": "opencode-go",
    "opencode-go": "opencode-go",
    "opencode-zen": "opencode-zen",
}


def source_for_provider(provider: str) -> str | None:
    return _SOURCE_FOR_PROVIDER.get(provider)


class UnsupportedModels:
    def __init__(self) -> None:
        self._known: frozenset[tuple[str, str]] = frozenset()
        self._pending: set[asyncio.Task] = set()
        self._session_factory = None

    def configure(self, session_factory) -> None:
        """Where learned refusals are written. Unset in tests: memory only."""
        self._session_factory = session_factory

    def is_unsupported(self, source: str, model_id: str | None) -> bool:
        return bool(model_id) and (source, model_id) in self._known

    def for_source(self, source: str) -> frozenset[str]:
        return frozenset(m for s, m in self._known if s == source)

    def all(self) -> frozenset[tuple[str, str]]:
        return self._known

    def record(self, provider: str, model_id: str) -> None:
        """Note a refusal seen on ``provider``; persisted in the background."""
        source = source_for_provider(provider)
        if source is None or not model_id:
            return
        if (source, model_id) not in self._known:
            logger.warning(
                "%s refused %s over /chat/completions; flagging it as unsupported",
                source,
                model_id,
            )
        self._known = self._known | {(source, model_id)}
        if self._session_factory is None:
            return
        try:
            task = asyncio.get_running_loop().create_task(
                self._persist(source, model_id)
            )
        except RuntimeError:
            return
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _persist(self, source: str, model_id: str) -> None:
        try:
            async with self._session_factory() as db:
                await db.execute(
                    insert(UnsupportedUpstreamModel)
                    .values(
                        source=source, model_id=model_id, reason=PROTOCOL_UNSUPPORTED
                    )
                    .on_conflict_do_update(
                        index_elements=["source", "model_id"],
                        set_={"last_seen_at": func.now()},
                    )
                )
                await db.commit()
        except Exception:
            logger.warning(
                "Couldn't record %s/%s as unsupported", source, model_id, exc_info=True
            )

    async def refresh(self, db: AsyncSession) -> None:
        """Replace the set from the table. Never raises; keeps the old set on error."""
        try:
            rows = (
                await db.execute(
                    select(
                        UnsupportedUpstreamModel.source,
                        UnsupportedUpstreamModel.model_id,
                    )
                )
            ).all()
        except SQLAlchemyError:
            logger.exception(
                "Refreshing unsupported models failed; keeping the old set"
            )
            return
        self._known = frozenset((r.source, r.model_id) for r in rows)

    async def forget(self, db: AsyncSession, source: str, model_id: str) -> bool:
        """Clear one entry (the admin's "Allow again"). True if it existed."""
        result = await db.execute(
            delete(UnsupportedUpstreamModel).where(
                UnsupportedUpstreamModel.source == source,
                UnsupportedUpstreamModel.model_id == model_id,
            )
        )
        self._known = self._known - {(source, model_id)}
        return bool(result.rowcount)

    def reset(self) -> None:
        """Test helper."""
        self._known = frozenset()


unsupported_models = UnsupportedModels()
