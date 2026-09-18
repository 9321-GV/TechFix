"""Rate-limiter singleton and FastAPI dependency.

The application-scoped ``InMemoryRateLimiter`` instance is created once at
module import time and reused across all requests.  Tests can replace it via
``app.dependency_overrides`` or by patching ``_app_rate_limiter``.

Rate-limit identity strategy
-----------------------------
* Auth enabled  → ``principal.user_id``
* Auth disabled → ``request.client.host`` (remote IP) or ``"anonymous"``

Client IP is never logged or stored in session state.
"""

from __future__ import annotations

from fastapi import HTTPException, Request, status

from app.services.auth.models import AuthenticatedPrincipal
from app.services.ratelimit.interfaces import RateLimitExceeded, RateLimiter
from app.services.ratelimit.memory import InMemoryRateLimiter

# ---------------------------------------------------------------------------
# Application-scoped singleton
# ---------------------------------------------------------------------------

_app_rate_limiter: RateLimiter = InMemoryRateLimiter()


def get_rate_limiter() -> RateLimiter:
    """Return the application-scoped rate limiter.

    Exposed as a factory so it can be overridden via
    ``app.dependency_overrides[get_rate_limiter]`` in tests.
    """
    return _app_rate_limiter


# ---------------------------------------------------------------------------
# Shared enforcement helper (used by routes)
# ---------------------------------------------------------------------------

def enforce_rate_limit(
    request: Request,
    principal: AuthenticatedPrincipal | None,
    endpoint: str,
    limiter: RateLimiter,
    limit: int,
    window_seconds: int,
) -> None:
    """Apply rate limiting for the current request.

    Parameters
    ----------
    request:
        Incoming FastAPI request (used for IP fallback when auth disabled).
    principal:
        Authenticated principal, or ``None`` when auth is disabled.
    endpoint:
        Logical endpoint name for per-resource counter isolation.
    limiter:
        The active ``RateLimiter`` implementation.
    limit:
        Maximum requests per window.  ``<= 0`` disables limiting.
    window_seconds:
        Window duration in seconds.

    Raises
    ------
    HTTPException(429)
        When the rate limit is exceeded.  Includes a ``Retry-After`` header.
        Never exposes internal counters or identity details.
    """
    if limit <= 0:
        return  # Disabled for this endpoint

    # Derive a safe identity key — never use client-supplied arbitrary strings
    if principal is not None:
        key = f"user:{principal.user_id}"
    else:
        # Fallback: use remote host; ``request.client`` may be None in tests
        host = (request.client.host if request.client else None) or "anonymous"
        key = f"ip:{host}"

    try:
        limiter.check(key, endpoint, limit, window_seconds)
    except RateLimitExceeded as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Please wait before retrying.",
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
