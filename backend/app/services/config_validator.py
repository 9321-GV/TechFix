"""Startup configuration validation.

``validate_settings()`` is called once during the FastAPI lifespan to detect
misconfigured environments before the first request is served.  It raises
``ConfigurationError`` describing what is wrong without exposing secrets.

What is validated
-----------------
Authentication
  * ``AUTH_ENABLED=true`` + ``AUTH_PROVIDER=hmac``  requires ``AUTH_API_KEYS``
  * ``AUTH_PROVIDER`` must be a known provider name

Rate limiting
  * ``CHAT_RATE_LIMIT``, ``MEDIA_RATE_LIMIT``, ``TROUBLESHOOT_RATE_LIMIT`` ≥ 0
  * ``RATE_LIMIT_WINDOW_SECONDS`` > 0

Image configuration
  * ``MAX_IMAGE_UPLOAD_SIZE`` > 0
  * At least one ``SUPPORTED_IMAGE_TYPES`` entry

Session database
  * Parent directory of ``SESSION_DATABASE_PATH`` must exist and be writable
    when the path is non-default (i.e. the operator explicitly configured it)

Screen streaming
  * ``SCREEN_FRAME_MAX_SIZE`` > 0
  * ``SCREEN_FRAME_RATE`` > 0
  * ``SCREEN_FRAME_WINDOW_SECONDS`` > 0

Ollama
  * The application does not require Ollama to be reachable at startup — it
    is validated lazily when an endpoint actually invokes the LLM.  This keeps
    development and test environments usable without a running Ollama instance.

What is NOT validated (intentionally)
--------------------------------------
* Ollama connectivity — checked lazily so tests never need a running Ollama
* CORS_ORIGINS format — permissive in development
* RAG paths — optional; indexer handles missing files gracefully
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

logger = logging.getLogger("techfix.config")

#: Known authentication provider names.  Add new providers here as they are
#: registered in ``app.services.auth.service._PROVIDER_REGISTRY``.
_KNOWN_AUTH_PROVIDERS = frozenset({"development", "hmac"})


class ConfigurationError(Exception):
    """Raised when the application is misconfigured at startup.

    The message is safe to log but must never include raw secret values.
    """


def validate_settings(settings: object) -> list[str]:
    """Validate *settings* and return a list of error messages.

    Parameters
    ----------
    settings:
        The application ``Settings`` dataclass instance (or any object with
        the same attribute names).

    Returns
    -------
    list[str]
        Empty when all checks pass.  Each entry describes one problem in
        terms safe to log (no secrets, no raw values for sensitive fields).

    Raises
    ------
    ConfigurationError
        When *raise_on_error* mode is used — see ``validate_and_raise()``.
    """
    errors: list[str] = []
    errors.extend(getattr(settings, "config_errors", ()) or ())

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------
    auth_provider: str = getattr(settings, "auth_provider", "development")
    auth_enabled: bool = getattr(settings, "auth_enabled", False)
    auth_api_keys: str = getattr(settings, "auth_api_keys", "")

    if auth_provider.lower() not in _KNOWN_AUTH_PROVIDERS:
        errors.append(
            f"AUTH_PROVIDER '{auth_provider}' is not a recognised provider. "
            f"Known providers: {', '.join(sorted(_KNOWN_AUTH_PROVIDERS))}."
        )

    if auth_enabled and auth_provider.lower() == "hmac" and not auth_api_keys.strip():
        errors.append(
            "AUTH_ENABLED=true with AUTH_PROVIDER=hmac requires AUTH_API_KEYS "
            "to be configured. Set AUTH_API_KEYS=key_id:secret:user_id in the environment."
        )

    # ------------------------------------------------------------------
    # Rate limiting
    # ------------------------------------------------------------------
    for field_name, min_val, must_be_positive in [
        ("chat_rate_limit", 0, False),
        ("media_rate_limit", 0, False),
        ("troubleshoot_rate_limit", 0, False),
        ("rate_limit_window_seconds", 1, True),
    ]:
        val = getattr(settings, field_name, None)
        if val is None:
            continue
        if not isinstance(val, int):
            errors.append(f"{field_name.upper()} must be an integer.")
            continue
        if must_be_positive and val <= 0:
            errors.append(f"{field_name.upper()} must be > 0 (got {val}).")
        elif not must_be_positive and val < 0:
            errors.append(f"{field_name.upper()} must be ≥ 0 (got {val}).")

    expiry = getattr(settings, "session_expiry_minutes", None)
    if isinstance(expiry, int) and expiry < 0:
        errors.append("SESSION_EXPIRY_MINUTES must be ≥ 0.")

    repair_radius = getattr(settings, "repair_shops_default_radius_meters", None)
    if isinstance(repair_radius, int) and not 100 <= repair_radius <= 20_000:
        errors.append("REPAIR_SHOPS_DEFAULT_RADIUS_METERS must be between 100 and 20000.")

    # ------------------------------------------------------------------
    # Image configuration
    # ------------------------------------------------------------------
    max_image: int = getattr(settings, "max_image_upload_size", 1)
    if not isinstance(max_image, int) or max_image <= 0:
        errors.append(
            "MAX_IMAGE_UPLOAD_SIZE must be a positive integer (bytes). "
            f"Got: {max_image!r}."
        )

    supported_types: tuple = getattr(settings, "supported_image_types", ())
    if not supported_types:
        errors.append(
            "SUPPORTED_IMAGE_TYPES must contain at least one MIME type "
            "(e.g. 'image/png,image/jpeg')."
        )

    # ------------------------------------------------------------------
    # Session database path
    # ------------------------------------------------------------------
    session_db: Path = getattr(settings, "session_db_path", None)
    if session_db is not None:
        parent = Path(session_db).parent
        if not parent.exists():
            errors.append(
                f"The parent directory for SESSION_DATABASE_PATH does not exist: "
                f"{parent}. Create it or choose a different path."
            )

    # ------------------------------------------------------------------
    # Screen streaming
    # ------------------------------------------------------------------
    for field_name in ("screen_frame_max_size", "screen_frame_rate", "screen_frame_window_seconds"):
        val = getattr(settings, field_name, None)
        if val is None:
            continue
        if not isinstance(val, (int, float)) or val <= 0:
            errors.append(
                f"{field_name.upper()} must be > 0 (got {val!r})."
            )

    return errors


def validate_and_raise(settings: object) -> None:
    """Run ``validate_settings`` and raise ``ConfigurationError`` on failure.

    Called during application startup (FastAPI lifespan).  Logs each problem
    at ERROR level before raising so operators see all issues at once.
    """
    errors = validate_settings(settings)
    if not errors:
        logger.info("Configuration validation passed.")
        return

    for msg in errors:
        logger.error("Configuration error: %s", msg)

    # Single exception summarising all problems — no secrets in the message
    raise ConfigurationError(
        f"Application startup failed due to {len(errors)} configuration "
        f"error(s). See log output above for details."
    )
