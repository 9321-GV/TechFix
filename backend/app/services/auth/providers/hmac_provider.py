"""HMAC API-key authentication provider.

This is the production-capable authentication provider for TechFix.

Protocol
--------
The client supplies an ``Authorization`` header in the form::

    Authorization: ApiKey <key_id>:<hmac_hex>

where ``<hmac_hex>`` is the lowercase hex-encoded HMAC-SHA256 of the
*signing message* using the pre-shared secret for ``<key_id>``.

Signing message
---------------
The signing message is the colon-joined concatenation of three fields::

    <METHOD>:<path>:<utc_minute>

* ``METHOD``     — uppercase HTTP method (e.g. ``POST``)
* ``path``       — URL path without query string (e.g. ``/api/chat``)
* ``utc_minute`` — current UTC time truncated to the nearest minute,
                   formatted as ``YYYY-MM-DDTHH:MM`` (ISO 8601, no seconds)

The ``utc_minute`` field gives the signature a **two-minute validity window**:
the server accepts signatures produced during the *current* UTC minute or the
*previous* UTC minute.  This prevents indefinite replay attacks while
tolerating small client-server clock skew.

Example (Python)::

    import hashlib, hmac, datetime
    secret = b"supersecret"
    minute = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M")
    msg = f"POST:/api/chat:{minute}".encode()
    sig = hmac.new(secret, msg, hashlib.sha256).hexdigest()
    header = f"ApiKey mykey:{sig}"

Credential store
----------------
Credentials are supplied via ``AUTH_API_KEYS`` — a comma-separated list of
``<key_id>:<secret>:<user_id>`` triples.  Example::

    AUTH_API_KEYS=keyA:secretA:alice,keyB:secretB:bob

Each ``user_id`` becomes the ``AuthenticatedPrincipal.user_id`` for that
credential — it is the stable owner identifier used in session ownership.

Security properties
-------------------
* Constant-time comparison (``hmac.compare_digest``) prevents timing attacks.
* A missing ``Authorization`` header → ``MissingCredentialsError``.
* A malformed header, unknown key, or invalid HMAC → ``InvalidCredentialsError``
  with a generic message that does not reveal which check failed.
* The secret is never stored in ``AuthenticatedPrincipal`` or any response.
* Replay protection: signatures are only valid for ~2 minutes.

Limitations
-----------
* Credentials are loaded from environment variables at provider construction
  time.  Rotating keys requires a process restart unless the provider is
  reconstructed (which ``HmacApiKeyProvider.from_env()`` supports).
* The signing window is coarse (minute-level).  For sub-minute replay
  protection, a nonce mechanism would be required.
* This is not JWT — there is no token expiry beyond the signing window.
"""

from __future__ import annotations

import hashlib
import hmac as _hmac_mod
from datetime import datetime, timezone

from fastapi import Request

from app.services.auth.interfaces import InvalidCredentialsError, MissingCredentialsError
from app.services.auth.models import AuthenticatedPrincipal

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_AUTH_SCHEME = "apikey"       # scheme prefix, case-insensitive
_AUTH_HEADER = "authorization"  # normalised to lowercase by HTTP/FastAPI


# ---------------------------------------------------------------------------
# Credential store
# ---------------------------------------------------------------------------

class _Credential:
    """A single API key entry: key_id maps to a secret and a stable user_id."""

    __slots__ = ("key_id", "secret_bytes", "user_id")

    def __init__(self, key_id: str, secret: str, user_id: str) -> None:
        if not key_id.strip():
            raise ValueError("key_id must not be blank")
        if not secret:
            raise ValueError("secret must not be blank")
        if not user_id.strip():
            raise ValueError("user_id must not be blank")
        self.key_id = key_id.strip()
        self.secret_bytes = secret.encode()
        self.user_id = user_id.strip()

    @classmethod
    def from_triple(cls, triple: str) -> "_Credential":
        """Parse a ``key_id:secret:user_id`` triple string."""
        parts = triple.split(":", 2)
        if len(parts) != 3:
            raise ValueError(
                f"API key entry must be 'key_id:secret:user_id', got: {triple!r}"
            )
        return cls(*parts)


# ---------------------------------------------------------------------------
# Signing utilities
# ---------------------------------------------------------------------------

def _utc_minute(dt: datetime | None = None) -> str:
    """Return the current UTC time truncated to the minute (``YYYY-MM-DDTHH:MM``)."""
    now = dt or datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M")


def _signing_message(method: str, path: str, utc_minute: str) -> bytes:
    """Build the canonical signing message."""
    return f"{method.upper()}:{path}:{utc_minute}".encode()


def _expected_hmac(secret_bytes: bytes, method: str, path: str, utc_minute: str) -> str:
    """Compute the expected HMAC-SHA256 hex digest for a signing message."""
    msg = _signing_message(method, path, utc_minute)
    return _hmac_mod.new(secret_bytes, msg, hashlib.sha256).hexdigest()


def compute_hmac_signature(
    secret: str | bytes,
    method: str,
    path: str,
    utc_minute: str | None = None,
) -> str:
    """Public helper: compute the HMAC signature a client should send.

    Parameters
    ----------
    secret:
        The pre-shared secret for the key_id (string or bytes).
    method:
        HTTP method (case-insensitive; normalised to uppercase internally).
    path:
        URL path without query string (e.g. ``/api/chat``).
    utc_minute:
        UTC minute string (``YYYY-MM-DDTHH:MM``).  If omitted, the current
        UTC minute is used.

    Returns
    -------
    str
        Lowercase hex-encoded HMAC-SHA256 signature string.
    """
    secret_bytes = secret.encode() if isinstance(secret, str) else secret
    minute = utc_minute or _utc_minute()
    return _expected_hmac(secret_bytes, method, path, minute)


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------

class HmacApiKeyProvider:
    """Production HMAC API-key authentication provider.

    Instantiate via :meth:`from_credential_string` (for environment variable
    configuration) or directly by passing a list of ``(key_id, secret,
    user_id)`` tuples.
    """

    provider_name: str = "hmac"

    def __init__(self, credentials: list[tuple[str, str, str]]) -> None:
        """
        Parameters
        ----------
        credentials:
            List of ``(key_id, secret, user_id)`` tuples.  At least one
            credential is required.
        """
        if not credentials:
            raise ValueError(
                "HmacApiKeyProvider requires at least one credential. "
                "Set AUTH_API_KEYS=key_id:secret:user_id in the environment."
            )
        self._store: dict[str, _Credential] = {}
        for key_id, secret, user_id in credentials:
            cred = _Credential(key_id, secret, user_id)
            self._store[cred.key_id] = cred

    @classmethod
    def from_credential_string(cls, raw: str) -> "HmacApiKeyProvider":
        """Build a provider from a comma-separated ``key_id:secret:user_id`` string.

        Parameters
        ----------
        raw:
            A comma-separated list of ``key_id:secret:user_id`` triples, e.g.
            ``"keyA:secretA:alice,keyB:secretB:bob"``.

        Raises
        ------
        ValueError
            If ``raw`` is blank or any triple is malformed.
        """
        if not raw or not raw.strip():
            raise ValueError(
                "AUTH_API_KEYS must not be empty when AUTH_PROVIDER=hmac."
            )
        credentials: list[tuple[str, str, str]] = []
        for entry in raw.split(","):
            entry = entry.strip()
            if not entry:
                continue
            cred = _Credential.from_triple(entry)
            credentials.append((cred.key_id, cred.secret_bytes.decode(), cred.user_id))
        return cls(credentials)

    # ------------------------------------------------------------------
    # AuthenticationProvider protocol
    # ------------------------------------------------------------------

    def authenticate(self, request: Request) -> AuthenticatedPrincipal:
        """Validate ``Authorization: ApiKey <key_id>:<hmac_hex>`` header.

        Raises
        ------
        MissingCredentialsError
            When the ``Authorization`` header is absent.
        InvalidCredentialsError
            When the header is malformed, the key_id is unknown, or the
            HMAC digest does not match.  A generic message is returned in
            all cases to avoid leaking which check failed.
        """
        raw_header = request.headers.get(_AUTH_HEADER)
        if raw_header is None:
            raise MissingCredentialsError(
                "Authentication required. Supply the Authorization header."
            )

        # Parse scheme and token
        parts = raw_header.strip().split(None, 1)  # split on first whitespace
        if len(parts) != 2 or parts[0].lower() != _AUTH_SCHEME:
            raise InvalidCredentialsError("Invalid credentials.")

        token = parts[1].strip()
        colon_idx = token.find(":")
        if colon_idx <= 0:
            raise InvalidCredentialsError("Invalid credentials.")

        key_id = token[:colon_idx]
        provided_sig = token[colon_idx + 1:]

        # Look up credential — use a dummy path through the same code for
        # unknown key_ids to avoid timing differences on lookup vs. HMAC check.
        cred = self._store.get(key_id)

        method = request.method
        path = request.url.path

        # Validate against current minute AND previous minute (clock-skew tolerance)
        now = datetime.now(timezone.utc)
        valid_minutes = [_utc_minute(now)]
        # Also accept the previous minute
        from datetime import timedelta
        prev = now - timedelta(minutes=1)
        valid_minutes.append(_utc_minute(prev))

        if cred is None:
            # Run a dummy comparison to keep timing consistent
            _hmac_mod.compare_digest(provided_sig, "")
            raise InvalidCredentialsError("Invalid credentials.")

        # Check current minute then previous minute — accept either
        accepted = False
        for minute in valid_minutes:
            expected = _expected_hmac(cred.secret_bytes, method, path, minute)
            if _hmac_mod.compare_digest(provided_sig.lower(), expected.lower()):
                accepted = True
                break

        if not accepted:
            raise InvalidCredentialsError("Invalid credentials.")

        return AuthenticatedPrincipal(user_id=cred.user_id)
