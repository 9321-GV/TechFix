"""Rate-limiter protocol and error types.

All rate-limiter implementations must satisfy the ``RateLimiter`` protocol.
The protocol is intentionally minimal so an in-memory implementation,
a Redis-backed implementation, or a test double can all be substituted without
changing any route code.
"""

from typing import Protocol, runtime_checkable


class RateLimitExceeded(Exception):
    """Raised when a caller has exceeded the allowed request rate.

    Attributes
    ----------
    retry_after_seconds:
        Approximate number of seconds the caller should wait before retrying.
        This value is safe to surface in a ``Retry-After`` response header.
    """

    def __init__(self, retry_after_seconds: int = 60) -> None:
        super().__init__(f"Rate limit exceeded. Retry after {retry_after_seconds}s.")
        self.retry_after_seconds = retry_after_seconds


@runtime_checkable
class RateLimiter(Protocol):
    """Contract for rate-limit implementations.

    Implementations track request counts per (key, endpoint) pair within a
    configured time window and raise ``RateLimitExceeded`` when a caller
    exceeds the configured limit.

    Design constraints
    ------------------
    * Implementations must NOT call the LLM, RAG retriever, image analyzer,
      or any OS/shell command.
    * Implementations must NOT store raw API keys, passwords, or secrets.
    * Rate-limit keys must be derived from caller identity (principal user_id
      or a safe IP representation), never from client-supplied arbitrary data.
    """

    def check(self, key: str, endpoint: str, limit: int, window_seconds: int) -> None:
        """Check whether the caller identified by *key* may proceed.

        Parameters
        ----------
        key:
            Caller identity string.  When auth is enabled this is the
            ``AuthenticatedPrincipal.user_id``.  When auth is disabled it
            should be a safe representation of the client address (e.g.
            the first element of ``X-Forwarded-For`` or the remote host).
        endpoint:
            Logical endpoint name used to maintain separate counters per
            resource (e.g. ``"chat"`` or ``"media"``) so limits are not
            shared across different API surfaces.
        limit:
            Maximum number of requests allowed within *window_seconds*.
            A value of ``0`` or negative disables limiting for this call.
        window_seconds:
            Duration of the sliding window in seconds.

        Raises
        ------
        RateLimitExceeded
            When the caller has exceeded *limit* requests in the current window.
        """
        ...

    def reset(self, key: str, endpoint: str) -> None:
        """Clear the counter for *key* / *endpoint*.

        Primarily useful for testing.  Implementations may provide a no-op
        if resetting is not supported (e.g. a Redis TTL-based approach).
        """
        ...
