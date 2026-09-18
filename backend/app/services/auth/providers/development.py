"""Development-only authentication provider.

⚠️  THIS PROVIDER IS NOT SUITABLE FOR PRODUCTION USE.

It trusts the ``X-User-ID`` request header as sole proof of caller identity.
Any client that knows this header name can claim any user_id.  This is
intentional for local development and automated testing where a real identity
provider is not available.

How to use
----------
Set the following environment variables (or .env):

    AUTH_ENABLED=true
    AUTH_PROVIDER=development

Then include the header in every troubleshooting request:

    X-User-ID: alice

Behavior
--------
* Header present and non-blank  → AuthenticatedPrincipal(user_id=<value>)
* Header missing                → MissingCredentialsError  (→ HTTP 401)
* Header present but blank/whitespace-only → InvalidCredentialsError (→ HTTP 401)

The provider never reads ``owner_id`` from the request body.
The provider never executes commands, calls the LLM, or touches session state.
"""

from fastapi import Request

from app.services.auth.interfaces import InvalidCredentialsError, MissingCredentialsError
from app.services.auth.models import AuthenticatedPrincipal

#: Header name (case-insensitive in HTTP; FastAPI normalises to lowercase).
_HEADER = "x-user-id"


class DevelopmentAuthProvider:
    """Read ``X-User-ID`` header and return an ``AuthenticatedPrincipal``.

    This class is intentionally marked as *development-only*.  A future
    production provider (JWT, OAuth2, API-key HMAC, etc.) can replace it by
    satisfying the same ``AuthenticationProvider`` protocol without any changes
    to the rest of the codebase.
    """

    #: Human-readable identifier used in configuration and log messages.
    provider_name: str = "development"

    def authenticate(self, request: Request) -> AuthenticatedPrincipal:
        """Extract caller identity from ``X-User-ID`` header.

        Parameters
        ----------
        request:
            Incoming FastAPI request.

        Returns
        -------
        AuthenticatedPrincipal
            Principal whose ``user_id`` equals the trimmed header value.

        Raises
        ------
        MissingCredentialsError
            When the ``X-User-ID`` header is absent entirely.
        InvalidCredentialsError
            When the header is present but blank or whitespace-only.
        """
        raw = request.headers.get(_HEADER)
        if raw is None:
            raise MissingCredentialsError(
                "Authentication required. Supply the X-User-ID header."
            )
        trimmed = raw.strip()
        if not trimmed:
            raise InvalidCredentialsError(
                "X-User-ID header must not be blank."
            )
        return AuthenticatedPrincipal(user_id=trimmed)
