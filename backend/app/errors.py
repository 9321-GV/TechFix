"""Consistent API error response helpers.

All TechFix error responses share one safe JSON shape::

    {
        "error": "<category>",
        "detail": "<human-readable safe message>"
    }

Categories
----------
authentication_error  — 401
authorization_error   — 403
validation_error      — 400 / 422
not_found             — 404
conflict              — 409
rate_limit_exceeded   — 429
provider_error        — 502 / 503
internal_error        — 500

Never exposed in error bodies
------------------------------
* Python exception types or tracebacks
* API keys or HMAC secrets
* Authorization header values
* Filesystem paths
* Raw provider exception messages containing sensitive information
* Session credentials or diagnostic/fix callable details

FastAPI's default validation response (422 Unprocessable Entity) is left
intact — it contains structured field-level detail useful to API consumers and
does not expose secrets.  Only the top-level ``detail`` key is preserved.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette import status
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger("techfix.errors")


# ---------------------------------------------------------------------------
# Error category constants
# ---------------------------------------------------------------------------

AUTHENTICATION_ERROR = "authentication_error"
AUTHORIZATION_ERROR = "authorization_error"
VALIDATION_ERROR = "validation_error"
NOT_FOUND = "not_found"
CONFLICT = "conflict"
RATE_LIMIT_EXCEEDED = "rate_limit_exceeded"
PROVIDER_ERROR = "provider_error"
INTERNAL_ERROR = "internal_error"


def _error_body(error: str, detail: str) -> dict[str, str]:
    return {"error": error, "detail": detail}


def _status_to_category(status_code: int) -> str:
    """Map an HTTP status code to a safe error category string."""
    return {
        400: VALIDATION_ERROR,
        401: AUTHENTICATION_ERROR,
        403: AUTHORIZATION_ERROR,
        404: NOT_FOUND,
        409: CONFLICT,
        413: VALIDATION_ERROR,
        422: VALIDATION_ERROR,
        429: RATE_LIMIT_EXCEEDED,
        502: PROVIDER_ERROR,
        503: PROVIDER_ERROR,
        500: INTERNAL_ERROR,
    }.get(status_code, INTERNAL_ERROR)


# ---------------------------------------------------------------------------
# Exception handlers (registered in main.py)
# ---------------------------------------------------------------------------

async def http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Handle FastAPI / Starlette HTTPException with a consistent body."""
    assert isinstance(exc, (HTTPException, StarletteHTTPException))
    category = _status_to_category(exc.status_code)
    detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)

    # Preserve Retry-After header for 429 responses
    headers: dict[str, Any] = {}
    if hasattr(exc, "headers") and exc.headers:
        for key in ("Retry-After", "WWW-Authenticate"):
            if key in exc.headers:
                headers[key] = exc.headers[key]

    return JSONResponse(
        status_code=exc.status_code,
        content=_error_body(category, detail),
        headers=headers or None,
    )


async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Handle Pydantic / FastAPI 422 validation errors.

    Preserves the structured ``detail`` list from FastAPI so consumers get
    field-level error information.  Does not expose internal class names or
    tracebacks.  The ``ctx.error`` values are serialized to safe strings.
    """
    # FastAPI's errors() can contain non-serializable Exception objects in ctx
    def _safe_errors(errors: list) -> list:
        safe = []
        for err in errors:
            e = dict(err)
            if "ctx" in e:
                ctx = dict(e["ctx"])
                for k, v in ctx.items():
                    if isinstance(v, Exception):
                        ctx[k] = str(v)
                e["ctx"] = ctx
            safe.append(e)
        return safe

    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "error": VALIDATION_ERROR,
            "detail": _safe_errors(exc.errors()),
        },
    )


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Catch-all for unexpected exceptions — never expose internal details."""
    # Log the full traceback internally but return only a safe message
    logger.exception(
        "Unhandled exception for %s %s",
        request.method,
        request.url.path,
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=_error_body(INTERNAL_ERROR, "An unexpected error occurred."),
    )


def register_error_handlers(app: FastAPI) -> None:
    """Register all TechFix error handlers on *app*.

    Call this once during application construction (in ``main.py``).
    """
    app.add_exception_handler(HTTPException, http_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, unhandled_exception_handler)  # type: ignore[arg-type]
