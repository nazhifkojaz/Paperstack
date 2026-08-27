"""Tool protocol, context, and registry for the agent loop.

Tools are read-only and scope-bound server-side: ``ToolContext`` derives
pdf_id / collection_id / user from the conversation, never from tool
arguments, so a crafted ``read_pages(pdf_id=...)`` call cannot cross user or
conversation boundaries — the ids here simply win.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional, Protocol, runtime_checkable

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolContext:
    """Everything a tool may touch. Built by the orchestrator per request."""

    user: User
    db: AsyncSession
    pdf_id: Optional[uuid.UUID] = None
    collection_id: Optional[uuid.UUID] = None
    # Retrieval tools embed their queries; the orchestrator injects the
    # request-scoped EmbeddingService (user key fallback included).
    embedding_service: Any = None
    # Carried for forward compatibility (v1 tools make no LLM calls).
    llm_service: Any = None

    @property
    def scope_type(self) -> str:
        return "single_pdf" if self.pdf_id is not None else "collection"


@dataclass
class ToolResult:
    """Outcome of one tool execution.

    ``content`` is what the model sees (a JSON string); ``summary`` is the
    human-readable line for the activity trace; ``chunks`` carries retrieved
    chunk payloads for the orchestrator's union assembly (empty for metadata
    tools).
    """

    ok: bool
    content: str
    summary: str = ""
    chunks: list[dict] = field(default_factory=list)


def error_result(message: str) -> ToolResult:
    """A tool failure the model can react to (never raised to the loop)."""
    return ToolResult(
        ok=False,
        content=json.dumps({"error": message}),
        summary=f"error: {message}",
    )


@runtime_checkable
class Tool(Protocol):
    """One read-only capability exposed to the model."""

    name: str
    description: str
    # JSON Schema for the arguments object.
    parameters: dict
    # Retrieval/metadata tools count toward the grounding gate.
    grounding: bool

    async def run(self, args: dict, ctx: ToolContext) -> ToolResult: ...


class ToolRegistry:
    """Name → tool mapping plus the OpenAI tools payload builder."""

    def __init__(self, tools: Optional[list[Tool]] = None):
        self._tools: dict[str, Tool] = {}
        for tool in tools or []:
            self.add(tool)

    def add(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools)

    def openai_schemas(self) -> list[dict]:
        """The ``tools=[...]`` payload for an OpenAI-compatible call."""
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                },
            }
            for tool in self._tools.values()
        ]

    async def execute(self, name: str, args: dict, ctx: ToolContext) -> ToolResult:
        """Run one tool; every failure becomes an error result, never a raise.

        Tool bugs and infra blips are information for the model ("this
        retrieval failed"), not reasons to kill the user's chat stream.

        Each run gets its own SAVEPOINT so undoing a failed tool undoes only
        that tool. Tools share the orchestrator's session with the turn's
        credit deductions and usage rows, and a blanket rollback would discard
        every one of them — a tool failure in round 1 would make the whole
        multi-call turn free.
        """
        tool = self.get(name)
        if tool is None:
            return error_result(f"Unknown tool: {name}")
        savepoint = await self._open_savepoint(ctx, name)
        try:
            result = await tool.run(args, ctx)
        except Exception as exc:
            logger.exception("Agent tool %s failed", name)
            await self._undo(ctx, name, savepoint)
            detail = str(exc)[:200] or exc.__class__.__name__
            return error_result(f"{name} failed: {detail}")
        await self._release(name, savepoint)
        return result

    @staticmethod
    async def _open_savepoint(ctx: ToolContext, name: str) -> Any:
        """Begin a nested transaction around one tool run, or None."""
        if ctx.db is None:
            return None
        try:
            return await ctx.db.begin_nested()
        except Exception:
            logger.warning("Could not open a savepoint for %s", name, exc_info=True)
            return None

    @staticmethod
    async def _release(name: str, savepoint: Any) -> None:
        """Keep a successful tool's work by releasing its savepoint."""
        if savepoint is None:
            return
        try:
            await savepoint.commit()
        except Exception:
            logger.warning(
                "Releasing the savepoint after %s failed", name, exc_info=True
            )

    @staticmethod
    async def _undo(ctx: ToolContext, name: str, savepoint: Any) -> None:
        """Undo a failed tool before continuing the loop.

        A database error leaves the session needing a rollback: without one,
        every later tool query and the orchestrator's own commit raise
        PendingRollbackError, and the user loses a reply that already streamed.
        Swallowing the tool error is only safe once the session is usable
        again — but rolling back to this tool's savepoint is enough, and keeps
        the charges and telemetry the turn has already accumulated.

        The full rollback is the last resort for when there is no savepoint to
        roll back to, or rolling back to it fails. That costs the turn's
        pending work, which beats stranding the stream on a dead session.
        """
        if ctx.db is None:
            return
        if savepoint is not None:
            try:
                await savepoint.rollback()
                return
            except Exception:
                logger.warning(
                    "Rolling back to the savepoint after %s failed; "
                    "falling back to a full rollback",
                    name,
                    exc_info=True,
                )
        try:
            await ctx.db.rollback()
        except Exception:
            logger.warning("Rollback after %s failed", name, exc_info=True)


class NullToolRegistry(ToolRegistry):
    """A registry with no tools — the loop's dependency-free default."""

    def __init__(self) -> None:
        super().__init__(tools=[])
