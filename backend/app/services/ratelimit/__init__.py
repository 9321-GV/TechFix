"""Rate-limiting abstraction for TechFix.

Phase 18 adds per-principal (or per-IP) rate limiting at the API boundary.

Public surface
--------------
RateLimiter          — protocol all implementations must satisfy
InMemoryRateLimiter  — sliding-window, thread-safe in-process implementation
RateLimitExceeded    — raised when a limit is exceeded
get_rate_limiter     — FastAPI dependency returning the app-scoped singleton
"""

from app.services.ratelimit.interfaces import RateLimiter, RateLimitExceeded
from app.services.ratelimit.memory import InMemoryRateLimiter
from app.services.ratelimit.service import get_rate_limiter

__all__ = [
    "RateLimiter",
    "RateLimitExceeded",
    "InMemoryRateLimiter",
    "get_rate_limiter",
]
