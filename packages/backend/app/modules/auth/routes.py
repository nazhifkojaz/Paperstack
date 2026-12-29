"""Sign-in and sessions for the new app, under /v2/auth."""

import logging
import secrets
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import SESSION_COOKIE
from app.db.engine import get_db
from app.db.models import User, UserSession
from app.middleware.rate_limit import rate_limit
from app.modules.auth import sessions
from app.modules.auth.accounts import UseOtherProviderError, find_or_create_user
from app.modules.auth.current_user import (
    get_current_user,
    require_same_origin,
    session_token,
)
from app.modules.auth.login_attempt import LIFETIME_SECONDS, LoginAttempt, safe_next
from app.modules.auth.providers import (
    ProviderName,
    SignInFailedError,
    authorize_url,
    identify,
)

logger = logging.getLogger(__name__)
router = APIRouter()

_LOGIN_COOKIE = "__Host-login"
# The longest browsers allow. The database decides when a session really ends.
_COOKIE_SECONDS = 400 * 24 * 3600


def _set_cookie(response: Response, name: str, value: str, max_age: int) -> None:
    # "__Host-" makes browsers insist on Secure, Path=/ and no Domain, so no other
    # subdomain can set or read it.
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )


def _require_app() -> None:
    if not settings.APP_URL:
        raise HTTPException(status_code=404, detail="Not Found")


@router.get(
    "/{provider}/login", include_in_schema=False, dependencies=[Depends(_require_app)]
)
@rate_limit(settings.RATE_LIMIT_AUTH_OAUTH)
async def start_login(
    request: Request, provider: ProviderName, next: str = "/"
) -> RedirectResponse:
    """Send the browser to GitHub or Google to sign in."""
    attempt = LoginAttempt(provider=provider, next=safe_next(next))
    response = RedirectResponse(
        authorize_url(
            provider, state=attempt.state, code_challenge=attempt.code_challenge
        ),
        status_code=303,
        headers={"Cache-Control": "no-store"},
    )
    _set_cookie(response, _LOGIN_COOKIE, attempt.to_cookie(), LIFETIME_SECONDS)
    return response


@router.get(
    "/{provider}/callback",
    include_in_schema=False,
    dependencies=[Depends(_require_app)],
)
@rate_limit(settings.RATE_LIMIT_AUTH_OAUTH)
async def finish_login(
    request: Request,
    provider: ProviderName,
    state: str = "",
    code: str = "",
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Where GitHub and Google send the browser back to."""
    attempt = LoginAttempt.from_cookie(request.cookies.get(_LOGIN_COOKIE))
    if (
        attempt is None
        or attempt.provider != provider
        or not secrets.compare_digest(attempt.state.encode(), state.encode())
    ):
        return _back("/login?error=expired")
    if not code:  # they chose "Cancel" there
        return _back("/login?error=cancelled")
    try:
        identity = await identify(
            provider, code=code, code_verifier=attempt.code_verifier
        )
    except SignInFailedError as exc:
        logger.warning("Sign-in failed: %s", exc)
        return _back("/login?error=failed")

    if not settings.may_use_app(identity.email):
        return _back("/login?error=not_invited")
    try:
        user = await find_or_create_user(db, identity)
    except UseOtherProviderError as exc:
        return _back(f"/login?error=use_{exc.provider}")
    if previous := request.cookies.get(SESSION_COOKIE):
        await sessions.end(db, previous)
    token = await sessions.start(db, user.id, request.headers.get("user-agent", ""))
    await db.commit()

    response = _back(attempt.next)
    _set_cookie(response, SESSION_COOKIE, token, _COOKIE_SECONDS)
    return response


def _back(path: str) -> RedirectResponse:
    """Go to a page of the app. Each attempt works once, so its cookie goes."""
    response = RedirectResponse(
        path, status_code=303, headers={"Cache-Control": "no-store"}
    )
    _set_cookie(response, _LOGIN_COOKIE, "", 0)
    return response


@router.post("/logout", status_code=204, dependencies=[Depends(require_same_origin)])
async def sign_out(
    response: Response,
    db: AsyncSession = Depends(get_db),
    token: str | None = Depends(session_token),
) -> None:
    """End this browser's session."""
    if token:
        await sessions.end(db, token)
        await db.commit()
    _set_cookie(response, SESSION_COOKIE, "", 0)


class SessionInfo(BaseModel):
    id: UUID
    device: str
    created_at: datetime
    last_seen_at: datetime
    current: bool


@router.get("/sessions", response_model=list[SessionInfo])
async def list_sessions(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    token: str | None = Depends(session_token),
) -> list[SessionInfo]:
    """The browsers this user is signed in on, the last used first."""
    rows = await db.scalars(
        select(UserSession)
        .where(
            UserSession.user_id == user.id,
            UserSession.expires_at > datetime.now(timezone.utc),
        )
        .order_by(UserSession.last_seen_at.desc())
    )
    current = sessions.hash_token(token) if token else None
    return [
        SessionInfo(
            id=row.id,
            device=row.device,
            created_at=row.created_at,
            last_seen_at=row.last_seen_at,
            current=row.token_hash == current,
        )
        for row in rows
    ]


@router.delete("/sessions/{session_id}", status_code=204)
async def end_session(
    session_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    """Sign out one browser."""
    await db.execute(
        delete(UserSession).where(
            UserSession.id == session_id, UserSession.user_id == user.id
        )
    )
    await db.commit()


@router.delete("/sessions", status_code=204)
async def end_other_sessions(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    token: str | None = Depends(session_token),
) -> None:
    """Sign out everywhere except in this browser."""
    others = delete(UserSession).where(UserSession.user_id == user.id)
    if token:
        others = others.where(UserSession.token_hash != sessions.hash_token(token))
    await db.execute(others)
    await db.commit()
