"""Profile routes: claim a handle at signup, edit the rest later.

Three jobs, deliberately separate: advise while the user types, claim once, and
edit afterwards.
"""

from datetime import datetime, timezone
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from app.core.config import settings
from app.core.username import normalize_username, validate_username
from app.db.models import User
from app.middleware.rate_limit import limiter, user_or_ip
from app.schemas.auth import UserResponse
from app.schemas.profile import (
    MAX_USERNAME_SUBMITTED_LENGTH,
    ProfileSetupRequest,
    ProfileUpdateRequest,
    UsernameAvailability,
)

logger = logging.getLogger(__name__)

router = APIRouter()

_TAKEN = "That handle is taken. Try another."

# The one constraint on `users` that means "this handle is spoken for".
_USERNAME_INDEX = "uq_users_username_lower"


def _is_handle_conflict(exc: IntegrityError) -> bool:
    """Whether this IntegrityError is the handle's unique index and nothing else.

    ``db.commit()`` flushes the whole session, so every constraint on `users`
    surfaces through the same except clause — ck_users_role, ck_users_tier, or
    anything added later. Reporting one of those as a taken handle sends the
    user off retrying names that were never the problem, and leaves the log
    line pointing at a race that did not happen.

    Drivers disagree on where the constraint name lives, and some do not report
    one, so walk the chain and fall back to the message text.
    """
    seen: BaseException | None = exc
    while seen is not None:
        name = getattr(seen, "constraint_name", None)
        if name:
            return name == _USERNAME_INDEX
        seen = seen.__cause__ if seen.__cause__ is not seen else None
    return _USERNAME_INDEX in str(getattr(exc, "orig", None) or exc)


def _apply_optional_fields(
    user: User, body: ProfileSetupRequest | ProfileUpdateRequest
) -> None:
    """Copy the three optional profile fields onto the user.

    `None` means "not supplied, leave it alone"; an empty string means "clear
    it". Collapsing those two would make it impossible to blank an affiliation
    once set.
    """
    if body.display_name is not None:
        user.display_name = body.display_name.strip() or None
    if body.affiliation is not None:
        user.affiliation = body.affiliation.strip() or None
    if body.research_interests is not None:
        user.research_interests = body.research_interests


@router.get("/username-available", response_model=UsernameAvailability)
@limiter.limit(settings.RATE_LIMIT_PROFILE_USERNAME, key_func=user_or_ip)
async def username_available(
    request: Request,
    username: str = Query(max_length=MAX_USERNAME_SUBMITTED_LENGTH),
    db: AsyncSession = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
) -> UsernameAvailability:
    """Advisory availability check for the signup typeahead.

    Authenticated on purpose: an open version of this is a username
    enumeration oracle. And advisory only — two callers can both be told yes a
    millisecond apart. The unique index on ``lower(username)`` is what actually
    prevents a collision; see ``setup_profile``.
    """
    name = normalize_username(username)

    ok, reason = validate_username(name)
    if not ok:
        return UsernameAvailability(username=name, available=False, reason=reason)

    # The caller's own current handle reads as available, so re-submitting the
    # value prefilled on the setup screen is not an error.
    stmt = select(User.id).where(
        func.lower(User.username) == name, User.id != current_user.id
    )
    taken = (await db.execute(stmt)).first() is not None

    return UsernameAvailability(
        username=name,
        available=not taken,
        reason=_TAKEN if taken else None,
    )


@router.post("/setup", response_model=UserResponse)
@limiter.limit(settings.RATE_LIMIT_PROFILE_SETUP, key_func=user_or_ip)
async def setup_profile(
    request: Request,
    body: ProfileSetupRequest,
    db: AsyncSession = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
) -> User:
    """Complete signup. Runs once per account."""
    if current_user.profile_completed:
        # A stale tab must not be able to re-run setup and stomp a finished
        # profile. The client turns this into a redirect to the library.
        raise HTTPException(status_code=409, detail="Profile is already set up")

    name = normalize_username(body.username)
    ok, reason = validate_username(name)
    if not ok:
        raise HTTPException(status_code=422, detail=reason)

    current_user.username = name
    _apply_optional_fields(current_user, body)
    current_user.profile_completed_at = datetime.now(timezone.utc)

    db.add(current_user)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if not _is_handle_conflict(exc):
            raise
        # Lost the race on lower(username): the advisory check said yes and the
        # index said no. The index wins.
        logger.info("Handle %r lost a concurrent claim", name)
        raise HTTPException(status_code=409, detail=_TAKEN)

    await db.refresh(current_user)
    return current_user


@router.patch("", response_model=UserResponse)
@limiter.limit(settings.RATE_LIMIT_PROFILE_UPDATE, key_func=user_or_ip)
async def update_profile(
    request: Request,
    body: ProfileUpdateRequest,
    db: AsyncSession = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
) -> User:
    """Edit the optional profile fields. Never touches the handle or the gate."""
    _apply_optional_fields(current_user, body)

    db.add(current_user)
    await db.commit()
    await db.refresh(current_user)
    return current_user
