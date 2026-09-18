"""Authentication domain models.

Intentionally minimal.  The only guaranteed field is ``user_id`` — a stable,
non-secret caller identifier suitable for use as a session owner key.

What is NOT stored here
-----------------------
* Passwords or password hashes
* Raw tokens or secrets
* Roles or permission sets (Phase 16 has no RBAC)
* Session identifiers (separate from troubleshooting session IDs)
"""

from pydantic import BaseModel, Field, field_validator


class AuthenticatedPrincipal(BaseModel):
    """An authenticated caller identity produced by an AuthenticationProvider.

    ``user_id`` is the canonical owner identifier used throughout the session
    ownership layer.  It is derived from the incoming request by the active
    provider and is never supplied directly by the client as a trust source.
    """

    model_config = {"frozen": True}

    user_id: str = Field(..., description="Stable caller identifier used as session owner key.")

    @field_validator("user_id")
    @classmethod
    def user_id_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("user_id must not be blank")
        return value
