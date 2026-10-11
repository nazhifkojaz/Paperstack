"""Audit trail for admin mutations.

Runtime-editable config has no git blame. When "the models changed and chat
broke", the before/after payloads here are the only record of what happened,
who did it, and when.

Rows are added to the *caller's* session and committed with the mutation they
describe, so a failed edit cannot leave a phantom entry claiming it succeeded.
"""

from __future__ import annotations

import logging
from typing import Any, Optional
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AdminAuditLog, User

logger = logging.getLogger(__name__)

# Never record these, whatever a caller passes. Belt-and-braces: the settings
# allowlist should already keep secrets out of admin payloads, but the audit
# log is the one place that persists arbitrary before/after values.
_REDACTED_KEY_PARTS = ("secret", "token", "password", "key", "dsn", "url")
_REDACTED = "***redacted***"


def _scrub(payload: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    if payload is None:
        return None
    scrubbed: dict[str, Any] = {}
    for key, value in payload.items():
        lowered = key.lower()
        if any(part in lowered for part in _REDACTED_KEY_PARTS):
            scrubbed[key] = _REDACTED
        else:
            scrubbed[key] = value
    return scrubbed


def record_admin_action(
    db: AsyncSession,
    *,
    actor: User,
    action: str,
    target_type: str,
    target_id: Optional[str] = None,
    before: Optional[dict[str, Any]] = None,
    after: Optional[dict[str, Any]] = None,
) -> AdminAuditLog:
    """Stage an audit row on the caller's session.

    Does not commit. The caller commits it alongside the mutation so the two
    succeed or fail together.

    ``actor_email`` is denormalised because the FK is ON DELETE SET NULL:
    deleting an admin must not erase the record of what they changed, and an
    orphaned row with no identifying information is close to useless.
    """
    entry = AdminAuditLog(
        actor_user_id=actor.id,
        actor_email=actor.email,
        action=action,
        target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
        before=_scrub(before),
        after=_scrub(after),
    )
    db.add(entry)
    logger.info(
        "Admin action %s on %s/%s by %s",
        action,
        target_type,
        target_id,
        actor.id,
    )
    return entry


def model_snapshot(row: Any) -> dict[str, Any]:
    """Serialise an LLMModelConfig row for the before/after payload."""
    return {
        "model_id": row.model_id,
        "upstream_model": row.upstream_model,
        "fallback_model": row.fallback_model,
        "provider": row.provider,
        "label": row.label,
        "description": row.description,
        "requires_byok": row.requires_byok,
        "enabled": row.enabled,
        "min_tier": row.min_tier,
        "sort_order": row.sort_order,
        "is_provider_default": row.is_provider_default,
        "supports_tools": row.supports_tools,
        # Numeric -> float: the payload is JSONB, which has no Decimal.
        "credit_multiplier": float(row.credit_multiplier),
    }


def user_snapshot(row: User) -> dict[str, Any]:
    """Serialise a User row for the before/after payload.

    Deliberately narrow: role and tier are the only fields the admin console
    can change, and the audit log has no business persisting profile data or
    anything adjacent to credentials.
    """
    return {"role": row.role, "tier": row.tier}


def uuid_or_none(value: Any) -> Optional[UUID]:
    try:
        return UUID(str(value))
    except (ValueError, TypeError):
        return None
