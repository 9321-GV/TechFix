"""Authentication service and FastAPI dependency factory.

This module is the single wiring point between the configuration layer and
the active authentication provider.  API routes import only
``get_authenticated_principal`` — they never reference a concrete provider
class directly, keeping the provider fully replaceable.

Dependency behaviour
--------------------
When ``AUTH_ENABLED=true``:
    The configured provider is invoked.  Missing or invalid credentials raise
    ``AuthenticationError``, which the route dependency translates to HTTP 401.

When ``AUTH_ENABLED=false`` (default for development / legacy tests):
    The dependency returns ``None``.  Routes that receive ``None`` treat the
    request as unauthenticated and apply ``owner_id=None`` to all service
    calls, preserving full backward compatibility with pre-Phase-16 behaviour.

Adding a new provider
---------------------
1. Create a class in ``app/services/auth/providers/`` that satisfies the
   ``AuthenticationProvider`` protocol (i.e. has an ``authenticate(request)``
   method).
2. Register it in ``_build_provider_registry`` below with a short string key.
3. Set ``AUTH_PROVIDER=<key>`` in the environment.

Phase 18 providers
------------------
``development``  X-User-ID header (dev/test only)
``hmac``         HMAC-SHA256 API-key (production-capable)
"""

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

from app.services.auth.interfaces import AuthenticationError, AuthenticationProvider
from app.services.auth.models import AuthenticatedPrincipal
from app.services.auth.providers.development import DevelopmentAuthProvider


def _build_provider_registry() -> dict[str, AuthenticationProvider]:
    """Build the provider registry, lazily importing the HMAC provider.

    The registry is rebuilt on every call to ``get_authenticated_principal``
    so that test-time config patches are picked up without restarting.
    However, for the HMAC provider we only construct it when it is actually
    requested, since its constructor validates that credentials are present.
    """
    registry: dict[str, AuthenticationProvider] = {
        "development": DevelopmentAuthProvider(),
    }
    # HMAC provider is imported lazily to avoid import-time failures when
    # AUTH_API_KEYS is not configured (which is normal in development mode).
    try:
        from app.services.auth.providers.hmac_provider import HmacApiKeyProvider
        from app.config import settings as _s
        if _s.auth_api_keys:
            registry["hmac"] = HmacApiKeyProvider.from_credential_string(_s.auth_api_keys)
        else:
            # Register a sentinel that raises a clear error when selected without keys
            class _UnconfiguredHmacProvider:
                provider_name = "hmac"

                def authenticate(self, request: Request) -> AuthenticatedPrincipal:
                    raise InvalidCredentialsError(
                        "AUTH_PROVIDER=hmac selected but AUTH_API_KEYS is not configured."
                    )

            from app.services.auth.interfaces import InvalidCredentialsError
            registry["hmac"] = _UnconfiguredHmacProvider()  # type: ignore[assignment]
    except Exception:
        pass  # HMAC module import failure is non-fatal; development provider remains
    return registry


def _get_provider(name: str) -> AuthenticationProvider:
    """Return the provider registered under *name*.

    Raises ``ValueError`` for unknown provider names so configuration errors
    surface at request time rather than silently falling back to no auth.
    """
    registry = _build_provider_registry()
    provider = registry.get(name.lower())
    if provider is None:
        known = ", ".join(sorted(registry))
        raise ValueError(
            f"Unknown AUTH_PROVIDER '{name}'. Known providers: {known}."
        )
    return provider


# ---------------------------------------------------------------------------
# FastAPI dependency
# ---------------------------------------------------------------------------

def get_authenticated_principal(
    request: Request,
) -> AuthenticatedPrincipal | None:
    """FastAPI dependency that resolves the authenticated caller identity.

    Reads ``auth_enabled`` and ``auth_provider`` from the application
    settings on every call (so tests can override settings without restarting
    the application).

    Returns
    -------
    AuthenticatedPrincipal
        When authentication is enabled and credentials are valid.
    None
        When authentication is disabled (``AUTH_ENABLED=false``).

    Raises
    ------
    HTTPException(401)
        When authentication is enabled and credentials are missing or invalid.
        The response body never reveals internal provider details.
    HTTPException(500)
        When the configured provider name is unknown (operator config error).
    """
    # Import here to pick up any test-time setting overrides
    from app.config import settings

    if not settings.auth_enabled:
        return None

    try:
        provider = _get_provider(settings.auth_provider)
        return provider.authenticate(request)
    except AuthenticationError as exc:
        # Surface a generic 401 — never leak internal provider details
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "ApiKey"},
        ) from exc
    except ValueError as exc:
        # Misconfigured provider — surface as 500, not 401, so operators notice
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Authentication provider misconfiguration.",
        ) from exc


# Annotated alias for concise Depends() usage in route signatures
RequiredPrincipal = Annotated[
    AuthenticatedPrincipal | None,
    Depends(get_authenticated_principal),
]
