"""In-memory sliding-window rate limiter.

Implements a **fixed-window** counter per (key, endpoint) bucket refreshed
every ``window_seconds``.  This is simpler than a true sliding window but
sufficient for abuse prevention in single-process deployments.

Thread safety
-------------
A single ``threading.Lock`` protects the counter dictionary.  All check and
reset operations are O(1) amortised so the lock is held only briefly.

Limitations
-----------
* State is process-local — does not work across multiple Uvicorn workers.
  A future ``RedisRateLimiter`` implementation can replace this without
  changing route code.
* Window boundaries are wall-clock aligned to UTC epoch multiples, so up to
  2× the configured limit is theoretically possible across a window boundary.
  This is acceptable for abuse prevention; it is not a hard token-bucket.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from typing import NamedTuple

from app.services.ratelimit.interfaces import RateLimitExceeded


class _Bucket(NamedTuple):
    count: int
    window_start: float  # Unix timestamp of window start


class InMemoryRateLimiter:
    """Fixed-window, thread-safe in-memory rate limiter.

    Each ``(key, endpoint)`` pair has its own counter and window.  The window
    resets automatically when ``window_seconds`` has elapsed since the window
    start time recorded in the bucket.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # (key, endpoint) → _Bucket
        self._buckets: dict[tuple[str, str], _Bucket] = defaultdict(
            lambda: _Bucket(count=0, window_start=time.monotonic())
        )

    def check(self, key: str, endpoint: str, limit: int, window_seconds: int) -> None:
        """Increment counter and raise ``RateLimitExceeded`` if over limit.

        Parameters
        ----------
        key:
            Caller identity (``user_id`` or safe IP representation).
        endpoint:
            Logical endpoint name (e.g. ``"chat"`` or ``"media"``).
        limit:
            Maximum requests allowed per window.  ``<= 0`` disables limiting.
        window_seconds:
            Window duration in seconds.

        Raises
        ------
        RateLimitExceeded
            When the caller has exceeded *limit* requests in the current window.
        """
        if limit <= 0:
            return  # Limiting disabled for this endpoint

        bucket_key = (key, endpoint)
        now = time.monotonic()

        with self._lock:
            bucket = self._buckets[bucket_key]
            # Check if current window has expired
            if now - bucket.window_start >= window_seconds:
                # Start a new window
                bucket = _Bucket(count=1, window_start=now)
                self._buckets[bucket_key] = bucket
            else:
                new_count = bucket.count + 1
                if new_count > limit:
                    elapsed = now - bucket.window_start
                    retry_after = max(1, int(window_seconds - elapsed))
                    raise RateLimitExceeded(retry_after_seconds=retry_after)
                self._buckets[bucket_key] = _Bucket(count=new_count, window_start=bucket.window_start)

    def reset(self, key: str, endpoint: str) -> None:
        """Clear the counter for the given key/endpoint (useful for tests)."""
        bucket_key = (key, endpoint)
        with self._lock:
            self._buckets.pop(bucket_key, None)
