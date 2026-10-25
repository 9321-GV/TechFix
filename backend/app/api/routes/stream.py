"""WebSocket screen-sharing endpoint.

WS /api/troubleshoot/{session_id}/stream

Phase 19 — Enhanced Screen Sharing Foundation
----------------------------------------------
This endpoint allows an authenticated client to stream individual screen
frames into an existing troubleshooting session.  Each frame is validated,
analyzed by the existing ``ImageAnalysisService`` / ``MediaAnalyzer``
pipeline, and stored as a ``VisualObservation`` in the session.  Raw frame
bytes are discarded immediately after analysis — they are never stored in
session state, logs, or filesystem.

Protocol
--------
Client → Server:  binary message containing one screen frame (JPEG/PNG/WebP)
Server → Client:  JSON text message with one of two shapes:

  Success::

      {
          "type": "analysis",
          "status": "success" | "skipped",
          "observation": {           # only present when status=success
              "observations": [...],
              "visible_text": [...],
              "error_messages": [...],
              "device_clues": [...],
              "ui_elements": [...],
              "findings": [...]
          },
          "next_step": null          # reserved for future agent integration
      }

  Error (frame rejected, session problem, etc.)::

      {
          "type": "error",
          "error": "<category>",
          "detail": "<safe human-readable message>"
      }

  The connection is closed after a fatal error (auth failure, missing/terminal
  session, rate limit with closure).  Recoverable per-frame errors (oversized
  frame, bad format) send an error message but keep the connection open.

Authentication
--------------
The WebSocket uses the same ``get_authenticated_principal`` dependency logic
via a manual provider call on the initial HTTP upgrade request.  FastAPI
Depends() does not run for WebSocket handlers the same way as HTTP routes,
so authentication is performed explicitly at the top of the handler using the
same provider registry and ``AUTH_ENABLED`` flag.

Ownership
---------
The authenticated user must own the session (owner_id match).  Cross-user
access returns a safe 4008 close code without revealing the session contents.

Frame throttling
----------------
Uses the existing ``InMemoryRateLimiter`` with a tight per-principal window
(default: 2 frames per second per principal) to prevent unlimited vision API
calls.  Throttled frames receive an ``error`` message and the connection
remains open so the client can slow down and retry.

Security invariants preserved
------------------------------
* Raw frame bytes are discarded after analysis — never stored
* Only ``VisualObservation`` (structured text) enters the session
* No OS commands, no diagnostic execution, no fix execution from this path
* The agent is not invoked per-frame to prevent runaway LLM usage
* Terminal sessions reject new connections immediately
"""
from __future__ import annotations
from typing_inspection import introspection
from typing_extensions import override

import inspect
import json
import logging
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status
from starlette.websockets import WebSocketState

from app.services.auth.models import AuthenticatedPrincipal
from app.services.media.models import ImageAnalysisResult
from app.services.media.service import ImageAnalysisService, MediaValidationError, get_image_analysis_service
from app.services.ratelimit.interfaces import RateLimitExceeded
from app.services.ratelimit.memory import InMemoryRateLimiter
from app.services.ratelimit.service import get_rate_limiter
from app.services.troubleshooter.manager import SessionNotFoundError
from app.services.troubleshooter.models import VisualObservation
from app.services.troubleshooter.service import (
    InvalidDiagnosticRequestError,
    TroubleshootingService,
    get_troubleshooting_service,
)

logger = logging.getLogger("techfix.stream")

router = APIRouter(prefix="/troubleshoot", tags=["screen-sharing"])

# ---------------------------------------------------------------------------
# WebSocket close codes (RFC 6455 / IANA)
# ---------------------------------------------------------------------------
_WS_POLICY_VIOLATION = 1008      # authentication / policy failure
_WS_NORMAL_CLOSURE = 1000
_WS_INTERNAL_ERROR = 1011


# ---------------------------------------------------------------------------
# Safe JSON helpers
# ---------------------------------------------------------------------------

def _analysis_message(observation: VisualObservation) -> str:
    return json.dumps({
        "type": "analysis",
        "status": "success",
        "observation": {
            "observations": observation.observations,
            "visible_text": observation.visible_text,
            "error_messages": observation.error_messages,
            "device_clues": observation.device_clues,
            "ui_elements": observation.ui_elements,
            "findings": observation.findings,
        },
        "next_step": None,
    })


def _skipped_message(reason: str) -> str:
    return json.dumps({"type": "analysis", "status": "skipped", "reason": reason})


def _error_message(error: str, detail: str) -> str:
    return json.dumps({"type": "error", "error": error, "detail": detail})


# ---------------------------------------------------------------------------
# Authentication helper for WebSocket
# ---------------------------------------------------------------------------

def _authenticate_ws(websocket: WebSocket) -> AuthenticatedPrincipal | None:
    """Authenticate the WebSocket upgrade request.

    Reuses the same provider registry and ``AUTH_ENABLED`` flag as HTTP routes.
    Returns ``None`` when auth is disabled (backward-compatible dev mode).
    Raises ``ValueError`` with a safe message on authentication failure.

    For the HMAC provider the signing message uses ``GET`` as the method
    (WebSocket upgrades are HTTP GET requests) and the WebSocket path.
    """
    from app.config import settings
    from app.services.auth.interfaces import AuthenticationError
    from app.services.auth.service import _get_provider  # internal registry

    if not settings.auth_enabled:
        return None

    # Wrap the WebSocket as a request-like object so providers can read headers.
    # The HMAC provider needs `method` and `url.path`; we supply them via a shim.
    class _WSRequestShim:
        """Minimal shim that exposes the WebSocket headers as HTTP-request attributes."""
        def __init__(self, ws: WebSocket) -> None:
            self.headers = ws.headers
            self.method = "GET"   # WebSocket upgrades are always HTTP GET

            class _URL:
                def __init__(self, ws_: WebSocket) -> None:
                    self.path = ws_.url.path

            self.url = _URL(ws)

    shim = _WSRequestShim(websocket)

    try:
        provider = _get_provider(settings.auth_provider)
        return provider.authenticate(shim)  # type: ignore[arg-type]
    except AuthenticationError as exc:
        raise ValueError("Authentication required.") from exc


# ---------------------------------------------------------------------------
# Frame throttle helper (reuses InMemoryRateLimiter)
# ---------------------------------------------------------------------------

def _check_frame_rate(
    limiter: Any,
    principal: AuthenticatedPrincipal | None,
    websocket: WebSocket,
) -> None:
    """Raise ``RateLimitExceeded`` when the frame rate is exceeded."""
    from app.config import settings

    if principal is not None:
        key = f"user:{principal.user_id}"
    else:
        host = (websocket.client.host if websocket.client else None) or "anonymous"
        key = f"ip:{host}"

    limiter.check(
        key,
        "screen_stream",
        settings.screen_frame_rate,
        settings.screen_frame_window_seconds,
    )


# ---------------------------------------------------------------------------
# Main WebSocket handler
# ---------------------------------------------------------------------------

@router.websocket("/{session_id}/stream")
async def screen_stream(
    session_id: str,
    websocket: WebSocket,
) -> None:
    """Stream screen frames into a troubleshooting session.

    Accepts binary frames (JPEG / PNG / WebP).  Each frame is validated,
    analyzed, and stored as a ``VisualObservation``.  Raw bytes are discarded.
    """
    from app.config import settings

    # Resolve dependencies via FastAPI's dependency injection where possible.
    # For WebSocket handlers we resolve them explicitly using the overridable
    # factory functions so that test dependency_overrides are respected.
    from fastapi import Request as _Request
    from fastapi.dependencies.utils import solve_dependencies
    # Simpler approach: read from app.dependency_overrides directly.
    from app.main import app as _app

    def _resolve(factory):
        override = _app.dependency_overrides.get(factory)
        target = override or factory

        if inspect.signature(target).parameters:
            return target(websocket)

        return target()
    
    svc: TroubleshootingService = _resolve(get_troubleshooting_service)
    img_svc: ImageAnalysisService = _resolve(get_image_analysis_service)
    limiter = _resolve(get_rate_limiter)

    # ------------------------------------------------------------------
    # 1. Authentication
    # ------------------------------------------------------------------
    try:
        principal = _authenticate_ws(websocket)
    except ValueError as exc:
        await websocket.close(code=_WS_POLICY_VIOLATION, reason="Authentication required.")
        return

    # ------------------------------------------------------------------
    # 2. Feature flag
    # ------------------------------------------------------------------
    if not settings.screen_stream_enabled:
        await websocket.close(code=_WS_POLICY_VIOLATION, reason="Screen sharing is disabled.")
        return

    # ------------------------------------------------------------------
    # 3. Accept the connection
    # ------------------------------------------------------------------
    await websocket.accept()

    # ------------------------------------------------------------------
    # 4. Session validation (after accept so we can send JSON errors)
    # ------------------------------------------------------------------
    owner_id = principal.user_id if principal is not None else None
    try:
        session = svc.get_session(session_id, owner_id=owner_id)
    except SessionNotFoundError:
        await websocket.send_text(_error_message("not_found", "Session not found."))
        await websocket.close(code=_WS_POLICY_VIOLATION, reason="Session not found.")
        return

    if session.demo_mode:
        await websocket.send_text(
            _error_message("conflict", "Screen sharing is disabled for demo sessions.")
        )
        await websocket.close(code=_WS_POLICY_VIOLATION, reason="Demo session.")
        return

    if session.status in {"resolved", "failed", "unresolved", "cancelled"}:
        await websocket.send_text(
            _error_message("conflict", "Session is already closed and cannot accept frames.")
        )
        await websocket.close(code=_WS_POLICY_VIOLATION, reason="Terminal session.")
        return

    # ------------------------------------------------------------------
    # 5. Frame receive loop
    # ------------------------------------------------------------------
    try:
        while True:
            # Receive binary frame (disconnect raises WebSocketDisconnect)
            try:
                frame_bytes = await websocket.receive_bytes()
            except WebSocketDisconnect:
                break

            # Re-validate session ownership and liveness on each frame
            try:
                session = svc.get_session(session_id, owner_id=owner_id)
            except SessionNotFoundError:
                await websocket.send_text(
                    _error_message("not_found", "Session not found.")
                )
                await websocket.close(code=_WS_POLICY_VIOLATION)
                break

            if session.status in {"resolved", "failed", "unresolved", "cancelled"}:
                await websocket.send_text(
                    _error_message("conflict", "Session has been closed.")
                )
                await websocket.close(code=_WS_NORMAL_CLOSURE)
                break

            # ---- Frame size check ----
            if len(frame_bytes) > settings.screen_frame_max_size:
                await websocket.send_text(
                    _error_message(
                        "invalid_frame",
                        f"Frame exceeds maximum size of {settings.screen_frame_max_size} bytes.",
                    )
                )
                continue  # Recoverable — keep connection open

            # ---- Frame rate throttle ----
            try:
                _check_frame_rate(limiter, principal, websocket)
            except RateLimitExceeded as exc:
                await websocket.send_text(
                    _error_message(
                        "rate_limit_exceeded",
                        f"Frame rate limit exceeded. Retry after {exc.retry_after_seconds}s.",
                    )
                )
                continue  # Recoverable — client should slow down

            # ---- Empty frame check ----
            if not frame_bytes:
                await websocket.send_text(
                    _error_message("invalid_frame", "Received an empty frame.")
                )
                continue

            # ---- Image analysis ----
            # Detect MIME type heuristically from magic bytes (never trust client)
            mime_type = _detect_mime(frame_bytes)
            if mime_type is None:
                await websocket.send_text(
                    _error_message(
                        "invalid_frame",
                        "Unsupported image format. Send JPEG, PNG, or WebP frames.",
                    )
                )
                continue

            try:
                analysis: ImageAnalysisResult = img_svc.analyze(frame_bytes, mime_type)
            except MediaValidationError as exc:
                await websocket.send_text(
                    _error_message("invalid_frame", "Frame validation failed.")
                )
                continue
            except Exception:
                logger.exception("Image analysis failed for frame in session %s", session_id)
                await websocket.send_text(
                    _error_message("provider_error", "Image analysis could not process the frame.")
                )
                continue
            finally:
                # Raw bytes are discarded regardless of outcome
                del frame_bytes

            if analysis.status != "success":
                await websocket.send_text(_skipped_message("analysis did not produce results"))
                continue

            # ---- Store VisualObservation (no raw bytes) ----
            observation = VisualObservation.from_analysis(analysis)
            try:
                svc._manager.add_visual_observation(
                    session_id, observation, owner_id=owner_id
                )
            except (SessionNotFoundError, Exception) as exc:
                # Non-fatal: log and continue
                logger.warning("Could not store visual observation: %s", exc)
                await websocket.send_text(
                    _skipped_message("observation could not be stored")
                )
                continue

            await websocket.send_text(_analysis_message(observation))

    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("Unexpected error in screen stream for session %s", session_id)
        if websocket.client_state != WebSocketState.DISCONNECTED:
            try:
                await websocket.close(code=_WS_INTERNAL_ERROR)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# MIME detection from magic bytes (never trust client-supplied content-type)
# ---------------------------------------------------------------------------

_MAGIC: list[tuple[bytes, str]] = [
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"RIFF", "image/webp"),          # RIFF....WEBP — checked more carefully below
]


def _detect_mime(data: bytes) -> str | None:
    """Detect image MIME type from magic bytes; return None if unrecognised."""
    if len(data) < 12:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None
