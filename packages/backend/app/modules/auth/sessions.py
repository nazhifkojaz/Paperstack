"""Signed-in browsers. The cookie holds a random token, the database its hash."""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User, UserSession

# A session ends when it hasn't been used for this long.
LIFETIME = timedelta(days=30)
# Using one is noted at most this often, so that reading doesn't always write.
_NOTE_USE_EVERY = timedelta(hours=1)


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


async def start(db: AsyncSession, user_id: UUID, device: str) -> str:
    """Create a session and return its token. The caller commits."""
    now = datetime.now(timezone.utc)
    await db.execute(
        delete(UserSession).where(
            UserSession.user_id == user_id, UserSession.expires_at <= now
        )
    )
    token = secrets.token_urlsafe(32)
    db.add(
        UserSession(
            token_hash=hash_token(token),
            user_id=user_id,
            device=device[:255],
            expires_at=now + LIFETIME,
        )
    )
    return token


async def find_user(db: AsyncSession, token: str) -> User | None:
    """The user a token belongs to, or None if its session has ended."""
    now = datetime.now(timezone.utc)
    row = (
        await db.execute(
            select(User, UserSession.id, UserSession.last_seen_at)
            .join(UserSession, UserSession.user_id == User.id)
            .where(
                UserSession.token_hash == hash_token(token),
                UserSession.expires_at > now,
            )
        )
    ).one_or_none()
    if row is None:
        return None
    user, session_id, last_seen_at = row
    if last_seen_at < now - _NOTE_USE_EVERY:
        await db.execute(
            update(UserSession)
            .where(UserSession.id == session_id)
            .values(last_seen_at=now, expires_at=now + LIFETIME)
        )
        await db.commit()
    return user


async def end(db: AsyncSession, token: str) -> None:
    """Sign out the browser this token belongs to. The caller commits."""
    await db.execute(
        delete(UserSession).where(UserSession.token_hash == hash_token(token))
    )
