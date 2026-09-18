"""Authentication provider interface.

All concrete authentication providers must satisfy the ``AuthenticationProvider``
protocol.  The protocol is intentionally thin so that test doubles, development
providers, and future production providers can all implement it without
inheriting a heavy base class.

Error hierarchy
---------------
AuthenticationError          — base; credentials absent or structurally invalid
MissingCredentialsError      — no credentials supplied at all (→ 401)
InvalidCredentialsError      — credentials present but unacceptable (→ 401)
"""

from typing import Protocol, runtime_checkable

from fastapi import Request

from app.services.auth.models import AuthenticatedPrincipal


class AuthenticationError(Exception):
    """Base class for all authentication failures.

    Catching this exception at the API boundary is sufficient to return
    HTTP 401 for any authentication failure mode.
    """


class MissingCredentialsError(AuthenticationError):
    """No authentication credentials were supplied with the request."""


class InvalidCredentialsError(AuthenticationError):
    """Credentials were present but could not be validated."""


@runtime_checkable
class AuthenticationProvider(Protocol):
    """Contract for authentication providers.

    A provider inspects the incoming FastAPI ``Request`` and either returns a
    fully-constructed ``AuthenticatedPrincipal`` or raises an
    ``AuthenticationError`` subclass.

    Providers must NEVER:
    * Execute diagnostics, fixes, or OS commands.
    * Call the LLM or RAG retriever.
    * Read or write troubleshooting session state.
    * Accept ``owner_id`` from the request body as proof of identity.
    """

    def authenticate(self, request: Request) -> AuthenticatedPrincipal:
        """Extract and validate caller identity from the request.

        Parameters
        ----------
        request:
            The incoming FastAPI request object.

        Returns
        -------
        AuthenticatedPrincipal
            The validated caller identity.

        Raises
        ------
        MissingCredentialsError
            When no credentials are present in the request.
        InvalidCredentialsError
            When credentials are present but structurally invalid or rejected.
        """
        ...
