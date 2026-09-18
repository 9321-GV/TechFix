"""Provider-neutral authentication abstraction for TechFix.

Phase 16 adds a minimal authentication boundary so that session ownership
is derived from an authenticated caller identity rather than trusting
arbitrary client-supplied owner_id values.

Public surface
--------------
AuthenticatedPrincipal   — the authenticated caller identity model
AuthenticationProvider   — protocol / interface all providers must satisfy
AuthenticationError      — raised when credentials are absent or invalid
get_auth_service         — FastAPI dependency that returns the configured service
"""

from app.services.auth.models import AuthenticatedPrincipal
from app.services.auth.interfaces import AuthenticationProvider, AuthenticationError

__all__ = [
    "AuthenticatedPrincipal",
    "AuthenticationProvider",
    "AuthenticationError",
]
