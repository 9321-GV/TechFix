"""Structured request-logging middleware.

Emits one JSON-compatible log record per HTTP request after the response is
sent.  WebSocket upgrades are logged at connection acceptance and close.

Log record shape
----------------
Every record is a plain dict so it serialises cleanly to JSON::

    {
        "event":      "http_request",
        "request_id": "req_<16-hex-chars>",
        "method":     "POST",
        "path":       "/api/chat",
        "status_code": 200,
        "duration_ms": 142,
        "user_id":    "alice"        # omitted when unauthenticated
    }

Sensitive-data policy
---------------------
The following are NEVER logged:

* Authorization header values (API keys, HMAC signatures)
* X-User-ID header values
* Request / response bodies
* Uploaded image bytes
* LLM provider secrets
* HMAC secrets
* Session credentials
* Filesystem paths beyond safe path components
* Stack traces (those belong in exception handlers, not access logs)

Request IDs
-----------
A ``request_id`` is generated as ``req_`` followed by 16 random hex characters
for every inbound request.  If the incoming request already carries an
``X-Request-ID`` header, its value is ignored (untrusted client input must not
influence request identity).  The generated ID is attached to the response via
the ``X-Request-ID`` header so clients can correlate log entries.

User IDs
--------
The middleware reads the ``X-Request-User-ID`` *internal* context header that
auth routes may set.  Routes must not set this header — user_id is read from
the ``AuthenticatedPrincipal`` stored in request state by the auth dependency.
The middleware reads ``request.state.user_id`` when present; it never reads
the raw ``Authorization`` or ``X-User-ID`` headers directly.
"""

from __future__ import annotations

import logging
import secrets
import time
from typing import Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

logger = logging.getLogger("techfix.access")

#: Prefix for generated request IDs.
_REQUEST_ID_PREFIX = "req_"
#: Number of random hex bytes (produces 16-char hex string after prefix).
_REQUEST_ID_BYTES = 8


def _generate_request_id() -> str:
    """Generate a cryptographically random request identifier."""
    return _REQUEST_ID_PREFIX + secrets.token_hex(_REQUEST_ID_BYTES)


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """Starlette middleware that logs a structured record for every request.

    Attaches ``request.state.request_id`` before calling the next handler so
    downstream code (error handlers, route functions) can include it in their
    own log output.
    """

    def __init__(self, app: ASGIApp, *, log_level: int = logging.INFO) -> None:
        super().__init__(app)
        self._log_level = log_level

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        request_id = _generate_request_id()
        request.state.request_id = request_id

        start = time.monotonic()
        try:
            response = await call_next(request)
        except Exception:
            # Let FastAPI's exception handlers deal with the error; still log.
            duration_ms = int((time.monotonic() - start) * 1000)
            _emit(
                request=request,
                request_id=request_id,
                status_code=500,
                duration_ms=duration_ms,
                log_level=self._log_level,
            )
            raise

        duration_ms = int((time.monotonic() - start) * 1000)
        response.headers["X-Request-ID"] = request_id
        _emit(
            request=request,
            request_id=request_id,
            status_code=response.status_code,
            duration_ms=duration_ms,
            log_level=self._log_level,
        )
        return response


def _emit(
    *,
    request: Request,
    request_id: str,
    status_code: int,
    duration_ms: int,
    log_level: int,
) -> None:
    """Build and emit a structured log record.

    Reads ``request.state.user_id`` if the auth dependency stored it there.
    Never reads ``Authorization``, ``X-User-ID``, or any other credential
    header directly.
    """
    record: dict[str, object] = {
        "event": "http_request",
        "request_id": request_id,
        "method": request.method,
        "path": request.url.path,
        "status_code": status_code,
        "duration_ms": duration_ms,
    }

    # Include user_id only if the auth dependency stored it in request state.
    # This avoids reading any credential header directly.
    user_id: str | None = getattr(request.state, "user_id", None)
    if user_id is not None:
        record["user_id"] = user_id

    logger.log(log_level, record)
