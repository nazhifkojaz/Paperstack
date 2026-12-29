"""The signed-in user of a request."""

from uuid import UUID

from fastapi import Depends, HTTPException, Request
from fastapi.security import APIKeyCookie, OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.config import settings
from app.db.engine import get_db
from app.db.models import User
from app.modules.auth import sessions

bearer_token = OAuth2PasswordBearer(tokenUrl="/v1/auth/github/login", auto_error=False)
session_token = APIKeyCookie(name=security.SESSION_COOKIE, auto_error=False)


def require_same_origin(request: Request) -> None:
    """Refuse changes that another website makes a signed-in browser ask for.

    Browsers add these headers themselves, and a page can't change them.
    """
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    site = request.headers.get("sec-fetch-site")
    if site == "same-origin":
        return
    # Browsers from before 2023 may only send the second one.
    if site is None and request.headers.get("origin") == settings.APP_URL:
        return
    raise HTTPException(status_code=403, detail="This didn't come from Paperstack.")


async def get_current_user(
    request: Request,
    db: AsyncSession = Depends(get_db),
    bearer: str | None = Depends(bearer_token),
    session: str | None = Depends(session_token),
) -> User:
    """The user of the new app's session cookie or the current site's token."""
    if bearer:
        user_id = security.verify_access_token(bearer)
        if not user_id:
            raise HTTPException(
                status_code=401, detail="Could not validate credentials"
            )
        user = await db.get(User, UUID(user_id))
        if user is None:
            raise HTTPException(status_code=404, detail="User not found")
        return user

    if session:
        require_same_origin(request)
        user = await sessions.find_user(db, session)
        if user is not None:
            return user
    raise HTTPException(
        status_code=401,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )
