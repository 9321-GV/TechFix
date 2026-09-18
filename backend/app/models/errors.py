"""Shared error response models for OpenAPI documentation.

These models mirror the consistent error shape introduced in Phase 19:

    {"error": "<category>", "detail": "<safe message>"}

They are used exclusively for OpenAPI documentation (``responses=`` parameter
on route decorators).  The actual error responses are produced by the handlers
in ``app/errors.py``.
"""

from pydantic import BaseModel


class ApiError(BaseModel):
    """Standard TechFix error response body."""

    error: str
    """Error category (e.g. ``authentication_error``, ``not_found``)."""

    detail: str
    """Human-readable safe message describing the problem."""

    model_config = {"json_schema_extra": {"example": {"error": "authentication_error",
                                                       "detail": "Authentication required."}}}
