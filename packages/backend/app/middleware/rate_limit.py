"""Rate limiting middleware for Paperstack backend."""

import hashlib
import logging
from collections.abc import Callable

from fastapi import Request
from fastapi.responses import JSONResponse
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from app.core import security

logger = logging.getLogger(__name__)


def get_identifier(request: Request) -> str:
    """Get client identifier for rate limiting.

    Uses IP address. Authenticated routes where per-IP is the wrong unit should
    pass ``key_func=user_or_ip`` on the decorator instead.
    """
    return get_remote_address(request)


def user_or_ip(request: Request) -> str:
    """Rate-limit key that prefers the authenticated user over their address.

    Per-IP is the right default for anonymous traffic, but it is actively wrong
    for a route every account must call once: a lab, a department, or any
    CGNAT mobile carrier puts dozens of unrelated users behind one address, so
    a per-IP budget on signup throttles exactly the burst a launch produces.

    Reads the token or cookie directly rather than depending on
    ``get_current_user``, because slowapi resolves the key before dependencies
    run. Falls back to the address when there is no usable token, so an
    unauthenticated caller is still limited.
    """
    header = request.headers.get("authorization") or ""
    scheme, _, token = header.partition(" ")
    if scheme.lower() == "bearer" and token:
        user_id = security.verify_access_token(token.strip())
        if user_id:
            return f"user:{user_id}"
    if session := request.cookies.get(security.SESSION_COOKIE):
        return f"session:{hashlib.sha256(session.encode()).hexdigest()}"
    return get_remote_address(request)


# Create limiter instance
limiter = Limiter(key_func=get_identifier)


def rate_limit[**P, R](rate: str) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """``limiter.limit`` with types, for code that is checked in strict mode."""
    return limiter.limit(rate)


async def rate_limit_exceeded_handler(
    request: Request, exc: RateLimitExceeded
) -> JSONResponse:
    """Custom handler for rate limit exceeded errors.

    Returns a 429 response with JSON body including retry_after seconds.
    Uses request.state.view_rate_limit set by slowapi.
    """
    import time

    # Get the rate limit info from request.state set by slowapi
    view_rate_limit = getattr(request.state, "view_rate_limit", None)

    # Default values if not available
    limit = 10
    remaining = 0
    reset_in = 60

    if view_rate_limit:
        # view_rate_limit is a tuple of (RateLimitItem, [key, ...])
        limit_item = view_rate_limit[0]
        limit = limit_item.amount

        # Get window stats for remaining count and reset time
        try:
            window_stats = request.app.state.limiter.limiter.get_window_stats(
                limit_item, *view_rate_limit[1]
            )
            reset_in = 1 + window_stats[0]
            remaining = window_stats[1]  # noqa: F841
        except Exception as exc:
            logger.debug("Could not get rate limit window stats: %s", exc)

    retry_after = max(1, int(reset_in - time.time()))

    return JSONResponse(
        status_code=429,
        content={
            "detail": f"Rate limit exceeded. Try again in {retry_after} seconds.",
            "retry_after": retry_after,
        },
        headers={
            "X-RateLimit-Limit": str(limit),
            "X-RateLimit-Remaining": "0",
            "X-RateLimit-Reset": str(int(reset_in)),
            "Retry-After": str(retry_after),
        },
    )
