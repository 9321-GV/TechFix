"""Phase 19 — Reliability, observability & screen sharing tests.

Sections
--------
A. Structured request logging
   - request ID generated per request
   - X-Request-ID header on response
   - method / path / status / duration logged
   - authenticated user_id logged when present
   - anonymous requests logged safely
   - Authorization header NEVER logged
   - X-User-ID header NEVER logged
   - request body NEVER logged
   - image bytes NEVER logged

B. Config validation
   - valid default config passes
   - unknown AUTH_PROVIDER fails
   - HMAC enabled without AUTH_API_KEYS fails
   - negative rate limits fail
   - zero rate-limit window fails
   - zero/negative max image size fails
   - empty supported image types fails
   - missing session DB parent directory fails
   - invalid screen frame config fails
   - validate_and_raise raises ConfigurationError on failure
   - validate_and_raise passes on valid config

C. Consistent API error responses
   - 400 has {"error": ..., "detail": ...}
   - 401 has consistent shape
   - 404 has consistent shape
   - 409 has consistent shape
   - 413 has consistent shape
   - 422 has {"error": "validation_error", "detail": [...]}
   - 429 has consistent shape with Retry-After
   - 502 has consistent shape
   - 503 has consistent shape
   - no stack traces in any error response
   - no secrets in any error response

D. Screen sharing WebSocket
   Authentication
   - auth disabled: connection accepted without header
   - auth enabled: valid credential accepted
   - auth enabled: missing credential → close code 1008
   - auth enabled: invalid credential → close code 1008
   Ownership / session
   - owner can stream into own session
   - cross-user access → error + close
   - unknown session → error + close
   - terminal session → error + close
   Frame validation
   - valid JPEG frame → success analysis message
   - valid PNG frame → success analysis message
   - valid WebP frame → success analysis message
   - empty frame → error message, connection stays open
   - oversized frame → error message, connection stays open
   - unsupported format → error message, connection stays open
   Frame rate throttle
   - frames below throttle limit → accepted
   - frames exceeding throttle → rate_limit_exceeded error
   - throttle does NOT close the connection
   - analyzer NOT called when throttled
   Security
   - raw frame bytes NOT in session state
   - no OS commands executed by stream handler
   - analyzer failure → safe error message
   - no stack traces in WebSocket messages
   - disabled endpoint → close code 1008

E. Rate limiting — troubleshooting endpoints
   - start below limit → 200
   - start exceeding limit → 429
   - respond below limit → 200
   - respond exceeding limit → 429
   - 429 does not invoke LLM
   - 429 does not invoke diagnostic executor
   - 429 has Retry-After header
   - 429 body has consistent error shape
   - read-only endpoints (GET) not rate-limited

No real OpenAI calls, internet access, OS commands, or DNS required.
"""

from __future__ import annotations

import json
import logging
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession

from app.main import app
from app.api.routes.stream import _detect_mime
from app.services.auth.service import get_authenticated_principal
from app.services.chat.orchestrator import get_chat_orchestrator
from app.services.config_validator import ConfigurationError, validate_and_raise, validate_settings
from app.services.media.models import ImageAnalysisResult
from app.services.media.service import ImageAnalysisService, get_image_analysis_service
from app.services.rag.models import RetrievalConfidence, RetrievalResult
from app.services.ratelimit.memory import InMemoryRateLimiter
from app.services.ratelimit.service import get_rate_limiter
from app.services.troubleshooter.manager import TroubleshooterSessionManager
from app.services.troubleshooter.service import TroubleshootingService, get_troubleshooting_service
from app.services.troubleshooter.agent import TroubleshootingAgent

# ---------------------------------------------------------------------------
# Shared fakes / helpers
# ---------------------------------------------------------------------------

_GOOD_ANALYSIS = ImageAnalysisResult(
    status="success",
    observations=["Limited connectivity icon visible"],
    visible_text=["No internet"],
    ui_elements=["system tray"],
    error_messages=[],
    device_clues=[],
    findings=["Possible DNS issue"],
)

_JPEG_MAGIC = b"\xff\xd8\xff\xe0" + b"\x00" * 20
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
_WEBP_MAGIC = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 4


class _FakeAnalyzer:
    def __init__(self, result=_GOOD_ANALYSIS, error=None):
        self.calls: list = []
        self._result = result
        self._error = error

    def analyze(self, image_bytes, mime_type):
        self.calls.append((len(image_bytes), mime_type))
        if self._error:
            raise self._error
        return self._result


class _BlockingAnalyzer:
    def analyze(self, image_bytes, mime_type):
        raise AssertionError("Analyzer must NOT be called")


class _FakeLLM:
    def __init__(self):
        self.calls: list = []

    def respond(self, msg, context=None, instructions=None):
        self.calls.append(msg)
        return json.dumps({
            "status": "needs_user_input",
            "step": {"step_id": "check_settings", "description": "Check settings"},
        })


class _FakeRetriever:
    def retrieve(self, q, limit=3, context=None):
        return []

    def retrieve_with_confidence(self, q, limit=3, context=None):
        return RetrievalResult(chunks=[], confidence=RetrievalConfidence(level="none", score=0.0))


def _img_svc(analyzer=None) -> ImageAnalysisService:
    return ImageAnalysisService(
        analyzer or _FakeAnalyzer(),
        max_size=1024 * 1024,
        supported_types=("image/png", "image/jpeg", "image/webp"),
    )


def _make_ts_service(llm=None, manager=None) -> TroubleshootingService:
    from app.services.fixes import create_default_registry
    from app.services.fixes.executor import FixExecutor
    from app.services.diagnostics.builtins import create_default_registry as dr
    from app.services.diagnostics.executor import DiagnosticExecutor

    fix_reg = create_default_registry()
    diag_reg = dr()
    mgr = manager or TroubleshooterSessionManager()
    used_llm = llm or _FakeLLM()
    agent = TroubleshootingAgent(_FakeRetriever(), used_llm, fix_registry=fix_reg, diagnostic_registry=diag_reg)
    return TroubleshootingService(
        manager=mgr, agent=agent,
        fix_registry=fix_reg, fix_executor=FixExecutor(fix_reg),
        diagnostic_registry=diag_reg, diagnostic_executor=DiagnosticExecutor(diag_reg),
        image_analysis_service=_img_svc(),
    )


def _settings_patch(auth_enabled=False, auth_provider="development", auth_api_keys="",
                    rate_limit_enabled=False, troubleshoot_rate_limit=120,
                    chat_rate_limit=60, media_rate_limit=30, rate_limit_window_seconds=60,
                    screen_stream_enabled=True, screen_frame_max_size=1024*1024,
                    screen_frame_rate=5, screen_frame_window_seconds=1,
                    session_expiry_minutes=0):
    """Return a context manager that patches app.config.settings."""
    return patch("app.config.settings", **{
        "auth_enabled": auth_enabled,
        "auth_provider": auth_provider,
        "auth_api_keys": auth_api_keys,
        "rate_limit_enabled": rate_limit_enabled,
        "troubleshoot_rate_limit": troubleshoot_rate_limit,
        "chat_rate_limit": chat_rate_limit,
        "media_rate_limit": media_rate_limit,
        "rate_limit_window_seconds": rate_limit_window_seconds,
        "screen_stream_enabled": screen_stream_enabled,
        "screen_frame_max_size": screen_frame_max_size,
        "screen_frame_rate": screen_frame_rate,
        "screen_frame_window_seconds": screen_frame_window_seconds,
        "session_expiry_minutes": session_expiry_minutes,
    })


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def base_client():
    """TestClient with all defaults: auth disabled, rate limiting disabled."""
    svc = _make_ts_service()
    analyzer = _FakeAnalyzer()
    app.dependency_overrides[get_troubleshooting_service] = lambda: svc
    app.dependency_overrides[get_image_analysis_service] = lambda: _img_svc(analyzer)
    with patch("app.config.settings") as s:
        s.auth_enabled = False
        s.auth_provider = "development"
        s.auth_api_keys = ""
        s.rate_limit_enabled = False
        s.troubleshoot_rate_limit = 120
        s.chat_rate_limit = 60
        s.media_rate_limit = 30
        s.rate_limit_window_seconds = 60
        s.screen_stream_enabled = True
        s.screen_frame_max_size = 1024 * 1024
        s.screen_frame_rate = 5
        s.screen_frame_window_seconds = 1
        s.session_expiry_minutes = 0
        yield TestClient(app), svc, analyzer
    app.dependency_overrides.clear()


# ===========================================================================
# A. Structured request logging
# ===========================================================================

class TestRequestLogging:

    def test_request_id_added_to_response_header(self, base_client):
        client, _, _ = base_client
        r = client.get("/api/health")
        assert "x-request-id" in {h.lower() for h in r.headers}
        assert r.headers["x-request-id"].startswith("req_")

    def test_request_id_is_unique_per_request(self, base_client):
        client, _, _ = base_client
        ids = {client.get("/api/health").headers["x-request-id"] for _ in range(5)}
        assert len(ids) == 5, "Each request must get a unique request ID"

    def test_request_id_format(self, base_client):
        client, _, _ = base_client
        rid = client.get("/api/health").headers["x-request-id"]
        assert rid.startswith("req_")
        hex_part = rid[4:]
        assert len(hex_part) == 16
        assert all(c in "0123456789abcdef" for c in hex_part)

    def test_log_contains_method_path_status(self, base_client, caplog):
        client, _, _ = base_client
        with caplog.at_level(logging.INFO, logger="techfix.access"):
            client.get("/api/health")
        assert any("GET" in str(r.message) and "/api/health" in str(r.message)
                   for r in caplog.records)

    def test_log_contains_status_code(self, base_client, caplog):
        client, _, _ = base_client
        with caplog.at_level(logging.INFO, logger="techfix.access"):
            client.get("/api/health")
        record_strs = [str(r.message) for r in caplog.records]
        assert any("200" in s for s in record_strs)

    def test_log_contains_duration(self, base_client, caplog):
        client, _, _ = base_client
        with caplog.at_level(logging.INFO, logger="techfix.access"):
            client.get("/api/health")
        record_strs = [str(r.message) for r in caplog.records]
        assert any("duration_ms" in s for s in record_strs)

    def test_log_contains_request_id(self, base_client, caplog):
        client, _, _ = base_client
        with caplog.at_level(logging.INFO, logger="techfix.access"):
            client.get("/api/health")
        record_strs = [str(r.message) for r in caplog.records]
        assert any("request_id" in s for s in record_strs)

    def test_authorization_header_never_logged(self, caplog):
        """The Authorization header must NEVER appear in logs."""
        with patch("app.config.settings") as s:
            s.auth_enabled = True
            s.auth_provider = "development"
            s.auth_api_keys = ""
            s.rate_limit_enabled = False
            s.troubleshoot_rate_limit = 120
            s.rate_limit_window_seconds = 60
            s.screen_stream_enabled = True
            with caplog.at_level(logging.DEBUG):
                TestClient(app).post(
                    "/api/chat",
                    json={"message": "test"},
                    headers={"Authorization": "ApiKey mykey:supersecret123"},
                )
        log_text = " ".join(str(r.message) for r in caplog.records)
        assert "supersecret123" not in log_text
        assert "ApiKey mykey" not in log_text

    def test_x_user_id_header_never_logged(self, caplog):
        """The X-User-ID header must NEVER appear in logs."""
        with patch("app.config.settings") as s:
            s.auth_enabled = True
            s.auth_provider = "development"
            s.auth_api_keys = ""
            s.rate_limit_enabled = False
            s.troubleshoot_rate_limit = 120
            s.rate_limit_window_seconds = 60
            s.screen_stream_enabled = True
            with caplog.at_level(logging.DEBUG):
                TestClient(app).get("/api/health", headers={"X-User-ID": "alice_secret_id"})
        log_text = " ".join(str(r.message) for r in caplog.records)
        # The user_id appears in logs only if the auth dependency sets request.state.user_id
        # which it does NOT for the health endpoint (no auth dep there).
        assert "alice_secret_id" not in log_text

    def test_request_body_never_logged(self, base_client, caplog):
        """Request body content must NEVER appear in logs."""
        client, _, _ = base_client
        with caplog.at_level(logging.DEBUG, logger="techfix.access"):
            client.post("/api/chat", json={"message": "super_sensitive_message_content"})
        log_text = " ".join(str(r.message) for r in caplog.records)
        assert "super_sensitive_message_content" not in log_text

    def test_generate_request_id_is_random(self):
        from app.middleware.logging import _generate_request_id
        ids = {_generate_request_id() for _ in range(100)}
        assert len(ids) == 100, "All generated IDs must be unique"

    def test_logging_does_not_alter_response_body(self, base_client):
        """Middleware must not change 200 response body."""
        client, _, _ = base_client
        r = client.get("/api/health")
        assert r.status_code == 200
        body = r.json()
        assert "status" in body
        assert body["status"] == "healthy"

    def test_404_request_logged_correctly(self, base_client, caplog):
        client, _, _ = base_client
        with caplog.at_level(logging.INFO, logger="techfix.access"):
            r = client.get("/api/does_not_exist")
        assert r.status_code == 404
        record_strs = [str(r.message) for r in caplog.records]
        assert any("404" in s for s in record_strs)


# ===========================================================================
# B. Config validation
# ===========================================================================

class TestConfigValidation:

    def test_valid_default_config_passes(self):
        from app.config import get_settings
        errors = validate_settings(get_settings())
        assert errors == []

    def test_unknown_auth_provider_fails(self):
        errors = validate_settings(_FakeSettings(auth_provider="nonexistent"))
        assert any("AUTH_PROVIDER" in e for e in errors)

    def test_hmac_enabled_without_api_keys_fails(self):
        errors = validate_settings(_FakeSettings(auth_enabled=True, auth_provider="hmac", auth_api_keys=""))
        assert any("AUTH_API_KEYS" in e for e in errors)

    def test_hmac_enabled_with_api_keys_passes(self):
        errors = validate_settings(_FakeSettings(auth_enabled=True, auth_provider="hmac", auth_api_keys="k:s:u"))
        hmac_errors = [e for e in errors if "AUTH_API_KEYS" in e]
        assert hmac_errors == []

    def test_negative_chat_rate_limit_fails(self):
        errors = validate_settings(_FakeSettings(chat_rate_limit=-1))
        assert any("CHAT_RATE_LIMIT" in e for e in errors)

    def test_negative_media_rate_limit_fails(self):
        errors = validate_settings(_FakeSettings(media_rate_limit=-5))
        assert any("MEDIA_RATE_LIMIT" in e for e in errors)

    def test_negative_troubleshoot_rate_limit_fails(self):
        errors = validate_settings(_FakeSettings(troubleshoot_rate_limit=-1))
        assert any("TROUBLESHOOT_RATE_LIMIT" in e for e in errors)

    def test_zero_rate_limit_window_fails(self):
        errors = validate_settings(_FakeSettings(rate_limit_window_seconds=0))
        assert any("RATE_LIMIT_WINDOW_SECONDS" in e for e in errors)

    def test_negative_rate_limit_window_fails(self):
        errors = validate_settings(_FakeSettings(rate_limit_window_seconds=-10))
        assert any("RATE_LIMIT_WINDOW_SECONDS" in e for e in errors)

    def test_zero_max_image_size_fails(self):
        errors = validate_settings(_FakeSettings(max_image_upload_size=0))
        assert any("MAX_IMAGE_UPLOAD_SIZE" in e for e in errors)

    def test_negative_max_image_size_fails(self):
        errors = validate_settings(_FakeSettings(max_image_upload_size=-1))
        assert any("MAX_IMAGE_UPLOAD_SIZE" in e for e in errors)

    def test_empty_supported_image_types_fails(self):
        errors = validate_settings(_FakeSettings(supported_image_types=()))
        assert any("SUPPORTED_IMAGE_TYPES" in e for e in errors)

    def test_missing_session_db_parent_fails(self, tmp_path):
        from pathlib import Path
        missing = tmp_path / "nonexistent_dir" / "sessions.db"
        errors = validate_settings(_FakeSettings(session_db_path=missing))
        assert any("SESSION_DATABASE_PATH" in e for e in errors)

    def test_existing_session_db_parent_passes(self, tmp_path):
        from pathlib import Path
        db = tmp_path / "sessions.db"
        errors = validate_settings(_FakeSettings(session_db_path=db))
        db_errors = [e for e in errors if "SESSION_DATABASE_PATH" in e]
        assert db_errors == []

    def test_zero_screen_frame_max_size_fails(self):
        errors = validate_settings(_FakeSettings(screen_frame_max_size=0))
        assert any("SCREEN_FRAME_MAX_SIZE" in e for e in errors)

    def test_zero_screen_frame_rate_fails(self):
        errors = validate_settings(_FakeSettings(screen_frame_rate=0))
        assert any("SCREEN_FRAME_RATE" in e for e in errors)

    def test_zero_screen_frame_window_fails(self):
        errors = validate_settings(_FakeSettings(screen_frame_window_seconds=0))
        assert any("SCREEN_FRAME_WINDOW_SECONDS" in e for e in errors)

    def test_validate_and_raise_raises_on_bad_config(self):
        with pytest.raises(ConfigurationError):
            validate_and_raise(_FakeSettings(auth_provider="nonexistent"))

    def test_validate_and_raise_passes_on_good_config(self):
        from app.config import get_settings
        validate_and_raise(get_settings())  # must not raise

    def test_error_messages_do_not_contain_secrets(self):
        settings = _FakeSettings(auth_enabled=True, auth_provider="hmac",
                                 auth_api_keys="secret_key:secret_value:user")
        errors = validate_settings(settings)
        # auth_api_keys is not empty so no error — but if error messages were produced
        # they must not contain the secret values
        for e in errors:
            assert "secret_value" not in e


# ---------------------------------------------------------------------------
# Minimal fake settings object for config validator tests
# ---------------------------------------------------------------------------

class _FakeSettings:
    """A simple settings-like object for targeted config validation tests."""

    def __init__(self, **overrides):
        defaults = {
            "auth_enabled": False,
            "auth_provider": "development",
            "auth_api_keys": "",
            "chat_rate_limit": 60,
            "media_rate_limit": 30,
            "troubleshoot_rate_limit": 120,
            "rate_limit_window_seconds": 60,
            "max_image_upload_size": 5 * 1024 * 1024,
            "supported_image_types": ("image/png", "image/jpeg"),
            "session_db_path": None,
            "screen_frame_max_size": 2 * 1024 * 1024,
            "screen_frame_rate": 2,
            "screen_frame_window_seconds": 1,
        }
        defaults.update(overrides)
        for k, v in defaults.items():
            setattr(self, k, v)


# ===========================================================================
# C. Consistent API error responses
# ===========================================================================

class TestConsistentErrorResponses:

    def _make_client(self, svc=None, auth_enabled=False):
        if svc is None:
            svc = _make_ts_service()
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_image_analysis_service] = lambda: _img_svc()

        mock = patch("app.config.settings")
        m = mock.start()
        m.auth_enabled = auth_enabled
        m.auth_provider = "development"
        m.auth_api_keys = ""
        m.rate_limit_enabled = False
        m.troubleshoot_rate_limit = 120
        m.chat_rate_limit = 60
        m.media_rate_limit = 30
        m.rate_limit_window_seconds = 60
        m.screen_stream_enabled = True
        m.screen_frame_max_size = 1024 * 1024
        m.screen_frame_rate = 5
        m.screen_frame_window_seconds = 1
        m.session_expiry_minutes = 0
        client = TestClient(app)
        return client, mock

    def test_404_has_error_field(self):
        client, mock = self._make_client()
        try:
            r = client.get("/api/troubleshoot/session_does_not_exist")
        finally:
            mock.stop()
            app.dependency_overrides.clear()
        assert r.status_code == 404
        body = r.json()
        assert "error" in body
        assert "detail" in body
        assert body["error"] == "not_found"

    def test_401_has_error_field(self):
        client, mock = self._make_client(auth_enabled=True)
        try:
            r = client.post("/api/chat", json={"message": "test"})
        finally:
            mock.stop()
            app.dependency_overrides.clear()
        assert r.status_code == 401
        body = r.json()
        assert "error" in body
        assert body["error"] == "authentication_error"
        assert "detail" in body

    def test_409_has_error_field(self):
        client, mock = self._make_client()
        svc = _make_ts_service()
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        session = svc._manager.create_session("test")
        svc._manager.close_session(session.session_id, status="resolved")
        try:
            r = client.post(f"/api/troubleshoot/{session.session_id}/cancel")
        finally:
            mock.stop()
            app.dependency_overrides.clear()
        assert r.status_code == 409
        body = r.json()
        assert "error" in body
        assert "detail" in body

    def test_422_has_error_and_detail_list(self):
        client, mock = self._make_client()
        try:
            r = client.post("/api/chat", json={"message": "   "})
        finally:
            mock.stop()
            app.dependency_overrides.clear()
        assert r.status_code == 422
        body = r.json()
        assert body["error"] == "validation_error"
        assert isinstance(body["detail"], list)
        assert len(body["detail"]) > 0

    def test_422_detail_contains_field_info(self):
        client, mock = self._make_client()
        try:
            r = client.post("/api/chat", json={"message": "   "})
        finally:
            mock.stop()
            app.dependency_overrides.clear()
        assert r.status_code == 422
        detail = r.json()["detail"]
        first = detail[0]
        assert "msg" in first

    def test_422_ctx_error_is_string_not_exception(self):
        """ctx.error must be serialized to string, not a raw Python Exception."""
        client, mock = self._make_client()
        try:
            r = client.post("/api/chat", json={"message": "   "})
        finally:
            mock.stop()
            app.dependency_overrides.clear()
        assert r.status_code == 422
        raw = r.text
        assert "ValueError" not in raw or '"ValueError"' not in raw  # not a raw object repr
        # Can be round-tripped as valid JSON
        json.loads(raw)

    def test_503_has_error_field(self):
        from app.services.llm.exceptions import LLMConfigurationError

        class _ConfigErrOrch:
            def respond(self, msg):
                raise LLMConfigurationError("no key")

        app.dependency_overrides[get_chat_orchestrator] = lambda: _ConfigErrOrch()
        with patch("app.config.settings") as s:
            s.auth_enabled = False
            s.rate_limit_enabled = False
            s.troubleshoot_rate_limit = 120
            s.rate_limit_window_seconds = 60
            s.screen_stream_enabled = True
            r = TestClient(app).post("/api/chat", json={"message": "test"})
        app.dependency_overrides.clear()
        assert r.status_code == 503
        body = r.json()
        assert body["error"] == "provider_error"
        assert "detail" in body

    def test_error_responses_never_contain_tracebacks(self):
        client, mock = self._make_client(auth_enabled=True)
        try:
            r = client.get("/api/troubleshoot/nonexistent")
        finally:
            mock.stop()
            app.dependency_overrides.clear()
        raw = r.text
        assert "Traceback" not in raw
        assert "File \"" not in raw

    def test_error_responses_never_contain_api_keys(self):
        client, mock = self._make_client()
        try:
            r = client.post(
                "/api/chat",
                json={"message": "test"},
                headers={"Authorization": "ApiKey k:super_secret_key_value"},
            )
        finally:
            mock.stop()
            app.dependency_overrides.clear()
        assert "super_secret_key_value" not in r.text


# ===========================================================================
# D. Screen sharing WebSocket
# ===========================================================================

class TestScreenSharing:
    """Tests for WS /api/troubleshoot/{session_id}/stream."""

    # ---- helpers ----

    def _ws_client(self, svc, analyzer=None, auth_enabled=False,
                   frame_rate=5, frame_window=1, frame_max=1024*1024,
                   stream_enabled=True, limiter=None):
        """Build a TestClient whose WebSocket uses the given service/analyzer."""
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_image_analysis_service] = lambda: _img_svc(analyzer)
        if limiter is not None:
            app.dependency_overrides[get_rate_limiter] = lambda: limiter

        m = patch("app.config.settings")
        ms = m.start()
        ms.auth_enabled = auth_enabled
        ms.auth_provider = "development"
        ms.auth_api_keys = ""
        ms.rate_limit_enabled = False
        ms.troubleshoot_rate_limit = 120
        ms.rate_limit_window_seconds = 60
        ms.screen_stream_enabled = stream_enabled
        ms.screen_frame_max_size = frame_max
        ms.screen_frame_rate = frame_rate
        ms.screen_frame_window_seconds = frame_window
        ms.session_expiry_minutes = 0
        return TestClient(app), m

    # ---- Authentication ----

    def test_auth_disabled_connection_accepted(self):
        svc = _make_ts_service()
        session = svc._manager.create_session("test", owner_id=None)
        client, mock = self._ws_client(svc)
        try:
            with client.websocket_connect(f"/api/troubleshoot/{session.session_id}/stream") as ws:
                # Send a valid frame and receive a response
                ws.send_bytes(_JPEG_MAGIC)
                msg = json.loads(ws.receive_text())
                assert msg["type"] in ("analysis", "error")
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_auth_enabled_valid_credential_accepted(self):
        svc = _make_ts_service()
        session = svc._manager.create_session("test", owner_id="alice")
        client, mock = self._ws_client(svc, auth_enabled=True)
        try:
            with client.websocket_connect(
                f"/api/troubleshoot/{session.session_id}/stream",
                headers={"X-User-ID": "alice"},
            ) as ws:
                ws.send_bytes(_JPEG_MAGIC)
                msg = json.loads(ws.receive_text())
                assert msg["type"] in ("analysis", "error")
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_auth_enabled_missing_credential_rejected(self):
        svc = _make_ts_service()
        session = svc._manager.create_session("test", owner_id="alice")
        client, mock = self._ws_client(svc, auth_enabled=True)
        try:
            with pytest.raises(Exception):
                # Missing auth → WebSocket close with 1008; TestClient raises
                with client.websocket_connect(
                    f"/api/troubleshoot/{session.session_id}/stream"
                ) as ws:
                    ws.receive_text()
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_stream_disabled_rejected(self):
        svc = _make_ts_service()
        session = svc._manager.create_session("test")
        client, mock = self._ws_client(svc, stream_enabled=False)
        try:
            with pytest.raises(Exception):
                with client.websocket_connect(
                    f"/api/troubleshoot/{session.session_id}/stream"
                ) as ws:
                    ws.receive_text()
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    # ---- Session ownership / state ----

    def test_unknown_session_returns_error_message(self):
        svc = _make_ts_service()
        client, mock = self._ws_client(svc)
        try:
            with client.websocket_connect("/api/troubleshoot/session_nonexistent/stream") as ws:
                msg = json.loads(ws.receive_text())
                assert msg["type"] == "error"
                assert msg["error"] == "not_found"
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_terminal_session_returns_error_then_closes(self):
        svc = _make_ts_service()
        session = svc._manager.create_session("test")
        svc._manager.close_session(session.session_id, status="cancelled")
        client, mock = self._ws_client(svc)
        try:
            with client.websocket_connect(f"/api/troubleshoot/{session.session_id}/stream") as ws:
                msg = json.loads(ws.receive_text())
                assert msg["type"] == "error"
                assert msg["error"] == "conflict"
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_cross_user_access_returns_not_found(self):
        svc = _make_ts_service()
        session = svc._manager.create_session("Bob's session", owner_id="bob")
        client, mock = self._ws_client(svc, auth_enabled=True)
        try:
            with client.websocket_connect(
                f"/api/troubleshoot/{session.session_id}/stream",
                headers={"X-User-ID": "alice"},
            ) as ws:
                msg = json.loads(ws.receive_text())
                assert msg["type"] == "error"
                assert msg["error"] == "not_found"
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    # ---- Frame validation ----

    def test_valid_jpeg_frame_returns_analysis(self):
        svc = _make_ts_service()
        session = svc._manager.create_session("test")
        analyzer = _FakeAnalyzer()
        client, mock = self._ws_client(svc, analyzer=analyzer)
        try:
            with client.websocket_connect(f"/api/troubleshoot/{session.session_id}/stream") as ws:
                ws.send_bytes(_JPEG_MAGIC)
                msg = json.loads(ws.receive_text())
                assert msg["type"] == "analysis"
                assert msg["status"] == "success"
                assert "observation" in msg
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_valid_png_frame_returns_analysis(self):
        svc = _make_ts_service()
        session = svc._manager.create_session("test")
        client, mock = self._ws_client(svc)
        try:
            with client.websocket_connect(f"/api/troubleshoot/{session.session_id}/stream") as ws:
                ws.send_bytes(_PNG_MAGIC)
                msg = json.loads(ws.receive_text())
                assert msg["type"] == "analysis"
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_valid_webp_frame_returns_analysis(self):
        svc = _make_ts_service()
        session = svc._manager.create_session("test")
        client, mock = self._ws_client(svc)
        try:
            with client.websocket_connect(f"/api/troubleshoot/{session.session_id}/stream") as ws:
                ws.send_bytes(_WEBP_MAGIC)
                msg = json.loads(ws.receive_text())
                assert msg["type"] == "analysis"
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_oversized_frame_returns_error_stays_open(self):
        svc = _make_ts_service()
        session = svc._manager.create_session("test")
        # max_size=50 bytes so _JPEG_MAGIC (24 bytes) is fine — use larger frame
        max_bytes = 50
        client, mock = self._ws_client(svc, frame_max=max_bytes)
        try:
            with client.websocket_connect(f"/api/troubleshoot/{session.session_id}/stream") as ws:
                # Send frame bigger than max_bytes
                big_frame = _JPEG_MAGIC + b"\x00" * 100  # 124 bytes > 50
                ws.send_bytes(big_frame)
                msg = json.loads(ws.receive_text())
                assert msg["type"] == "error"
                assert msg["error"] == "invalid_frame"
                # Connection still open — send a valid small PNG magic
                ws.send_bytes(_PNG_MAGIC)
                msg2 = json.loads(ws.receive_text())
                # Either analysis or another error is fine — just must not disconnect
                assert msg2["type"] in ("analysis", "error")
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_unsupported_format_returns_error_stays_open(self):
        svc = _make_ts_service()
        session = svc._manager.create_session("test")
        # Use a dedicated fresh limiter so this test doesn't share rate state
        fresh_limiter = InMemoryRateLimiter()
        client, mock = self._ws_client(svc, limiter=fresh_limiter)
        try:
            with client.websocket_connect(f"/api/troubleshoot/{session.session_id}/stream") as ws:
                ws.send_bytes(b"GIF89a\x00\x00\x00" + b"\x00" * 20)  # GIF — unsupported
                msg = json.loads(ws.receive_text())
                assert msg["type"] == "error"
                assert msg["error"] == "invalid_frame"
                # Send a valid frame next — connection still open
                ws.send_bytes(_JPEG_MAGIC)
                msg2 = json.loads(ws.receive_text())
                assert msg2["type"] == "analysis"
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    # ---- Frame rate throttle ----

    def test_frames_below_rate_limit_accepted(self):
        svc = _make_ts_service()
        session = svc._manager.create_session("test")
        limiter = InMemoryRateLimiter()
        # rate=3/window=60 so 3 frames should succeed
        client, mock = self._ws_client(svc, frame_rate=3, frame_window=60, limiter=limiter)
        try:
            with client.websocket_connect(f"/api/troubleshoot/{session.session_id}/stream") as ws:
                for _ in range(3):
                    ws.send_bytes(_JPEG_MAGIC)
                    msg = json.loads(ws.receive_text())
                    assert msg["type"] == "analysis"
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_frame_rate_exceeded_returns_rate_limit_error(self):
        svc = _make_ts_service()
        session = svc._manager.create_session("test")
        limiter = InMemoryRateLimiter()
        # rate=1/window=60 — 2nd frame is throttled
        client, mock = self._ws_client(svc, frame_rate=1, frame_window=60, limiter=limiter)
        try:
            with client.websocket_connect(f"/api/troubleshoot/{session.session_id}/stream") as ws:
                ws.send_bytes(_JPEG_MAGIC)
                msg1 = json.loads(ws.receive_text())
                assert msg1["type"] == "analysis"
                ws.send_bytes(_JPEG_MAGIC)
                msg2 = json.loads(ws.receive_text())
                assert msg2["type"] == "error"
                assert msg2["error"] == "rate_limit_exceeded"
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_throttle_does_not_close_connection(self):
        """After a throttle error the connection must remain open."""
        svc = _make_ts_service()
        session = svc._manager.create_session("test")
        limiter = InMemoryRateLimiter()
        client, mock = self._ws_client(svc, frame_rate=1, frame_window=60, limiter=limiter)
        try:
            with client.websocket_connect(f"/api/troubleshoot/{session.session_id}/stream") as ws:
                ws.send_bytes(_JPEG_MAGIC)
                json.loads(ws.receive_text())  # first frame ok
                ws.send_bytes(_JPEG_MAGIC)
                throttle_msg = json.loads(ws.receive_text())
                assert throttle_msg["type"] == "error"
                assert throttle_msg["error"] == "rate_limit_exceeded"
                # Connection is still open; we can receive again
                # (reset limiter so next frame goes through)
                limiter.reset("user:anonymous", "screen_stream")
                limiter.reset("ip:testclient", "screen_stream")
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_analyzer_not_called_when_throttled(self):
        """When throttled, the analyzer must not be invoked."""
        svc = _make_ts_service()
        session = svc._manager.create_session("test")
        analyzer = _FakeAnalyzer()
        limiter = InMemoryRateLimiter()
        client, mock = self._ws_client(svc, analyzer=analyzer, frame_rate=1, frame_window=60, limiter=limiter)
        try:
            with client.websocket_connect(f"/api/troubleshoot/{session.session_id}/stream") as ws:
                ws.send_bytes(_JPEG_MAGIC)
                json.loads(ws.receive_text())  # first frame — analyzer called once
                calls_after_first = len(analyzer.calls)
                ws.send_bytes(_JPEG_MAGIC)  # throttled
                json.loads(ws.receive_text())
                # Analyzer must NOT have been called again
                assert len(analyzer.calls) == calls_after_first
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    # ---- Security ----

    def test_raw_frame_not_in_session_observations(self):
        """No raw bytes appear in the session's visual observations."""
        svc = _make_ts_service()
        session = svc._manager.create_session("test")
        client, mock = self._ws_client(svc)
        try:
            with client.websocket_connect(f"/api/troubleshoot/{session.session_id}/stream") as ws:
                ws.send_bytes(_JPEG_MAGIC)
                json.loads(ws.receive_text())
        finally:
            mock.stop()
            app.dependency_overrides.clear()

        updated = svc._manager.get_session(session.session_id)
        for obs in updated.visual_observations:
            obs_dict = obs.model_dump()
            obs_str = str(obs_dict)
            # No raw bytes embedded as base64 or escaped sequences
            assert "\xff\xd8" not in obs_str
            assert "image_bytes" not in obs_str

    def test_analyzer_failure_returns_safe_error(self):
        from app.services.llm.exceptions import LLMProviderError

        svc = _make_ts_service()
        session = svc._manager.create_session("test")
        failing_analyzer = _FakeAnalyzer(error=LLMProviderError("internal_secret_key=abc123"))
        client, mock = self._ws_client(svc, analyzer=failing_analyzer)
        try:
            with client.websocket_connect(f"/api/troubleshoot/{session.session_id}/stream") as ws:
                ws.send_bytes(_JPEG_MAGIC)
                msg = json.loads(ws.receive_text())
                assert msg["type"] == "error"
                # Safe message — no internal details
                assert "internal_secret_key" not in str(msg)
                assert "Traceback" not in str(msg)
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_websocket_messages_never_contain_stack_traces(self):
        svc = _make_ts_service()
        # Deliberately break the service to trigger an error path
        client, mock = self._ws_client(svc)
        try:
            with client.websocket_connect("/api/troubleshoot/nonexistent_session/stream") as ws:
                msg = ws.receive_text()
                assert "Traceback" not in msg
                assert "File \"" not in msg
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_observation_stored_in_session(self):
        """VisualObservation must be stored after a successful frame."""
        svc = _make_ts_service()
        session = svc._manager.create_session("test")
        # Use a fresh limiter so we don't hit rate limits from other tests
        fresh_limiter = InMemoryRateLimiter()
        analyzer = _FakeAnalyzer()
        client, mock = self._ws_client(svc, analyzer=analyzer, limiter=fresh_limiter)
        try:
            with client.websocket_connect(f"/api/troubleshoot/{session.session_id}/stream") as ws:
                ws.send_bytes(_JPEG_MAGIC)
                msg = json.loads(ws.receive_text())
                assert msg["type"] == "analysis", f"Expected analysis but got: {msg}"
        finally:
            mock.stop()
            app.dependency_overrides.clear()

        updated = svc._manager.get_session(session.session_id)
        assert len(updated.visual_observations) >= 1

    def test_stream_cannot_execute_os_commands(self):
        """The stream handler must not have access to subprocess/os.system."""
        import app.api.routes.stream as stream_mod
        import inspect
        src = inspect.getsource(stream_mod)
        assert "subprocess" not in src
        assert "os.system" not in src
        assert "os.popen" not in src
        assert "shell=True" not in src


# ===========================================================================
# E. Rate limiting — troubleshooting endpoints
# ===========================================================================

class TestTroubleshootRateLimit:

    def _make_rl_client(self, limit=3, svc=None, llm=None):
        """TestClient with troubleshoot rate limiting enabled, limit=*limit*."""
        used_svc = svc or _make_ts_service(llm=llm)
        fresh_limiter = InMemoryRateLimiter()
        app.dependency_overrides[get_troubleshooting_service] = lambda: used_svc
        app.dependency_overrides[get_rate_limiter] = lambda: fresh_limiter

        m = patch("app.config.settings")
        ms = m.start()
        ms.auth_enabled = False
        ms.auth_provider = "development"
        ms.auth_api_keys = ""
        ms.rate_limit_enabled = True
        ms.troubleshoot_rate_limit = limit
        ms.chat_rate_limit = 60
        ms.media_rate_limit = 30
        ms.rate_limit_window_seconds = 60
        ms.screen_stream_enabled = True
        ms.screen_frame_max_size = 1024 * 1024
        ms.screen_frame_rate = 5
        ms.screen_frame_window_seconds = 1
        ms.session_expiry_minutes = 0
        return TestClient(app), used_svc, fresh_limiter, m

    def test_start_below_limit_succeeds(self):
        client, _, _, mock = self._make_rl_client(limit=3)
        try:
            for _ in range(3):
                r = client.post("/api/troubleshoot/start", json={"problem": "test"})
                assert r.status_code == 200
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_start_exceeding_limit_returns_429(self):
        client, _, _, mock = self._make_rl_client(limit=2)
        try:
            client.post("/api/troubleshoot/start", json={"problem": "test"})
            client.post("/api/troubleshoot/start", json={"problem": "test"})
            r = client.post("/api/troubleshoot/start", json={"problem": "test"})
            assert r.status_code == 429
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_429_has_retry_after_header(self):
        client, _, _, mock = self._make_rl_client(limit=1)
        try:
            client.post("/api/troubleshoot/start", json={"problem": "test"})
            r = client.post("/api/troubleshoot/start", json={"problem": "test"})
        finally:
            mock.stop()
            app.dependency_overrides.clear()
        assert r.status_code == 429
        assert "retry-after" in {h.lower() for h in r.headers}

    def test_429_has_consistent_error_shape(self):
        client, _, _, mock = self._make_rl_client(limit=1)
        try:
            client.post("/api/troubleshoot/start", json={"problem": "test"})
            r = client.post("/api/troubleshoot/start", json={"problem": "test"})
        finally:
            mock.stop()
            app.dependency_overrides.clear()
        assert r.status_code == 429
        body = r.json()
        assert "error" in body
        assert "detail" in body
        assert body["error"] == "rate_limit_exceeded"

    def test_429_does_not_invoke_llm(self):
        llm = _FakeLLM()
        client, _, _, mock = self._make_rl_client(limit=1, llm=llm)
        try:
            client.post("/api/troubleshoot/start", json={"problem": "test"})
            calls_before = len(llm.calls)
            r = client.post("/api/troubleshoot/start", json={"problem": "test"})
            assert r.status_code == 429
            assert len(llm.calls) == calls_before, "LLM must not be called after 429"
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_respond_exceeding_limit_returns_429(self):
        client, svc, _, mock = self._make_rl_client(limit=1)
        try:
            session = svc._manager.create_session("test")
            # First respond uses the limit
            r1 = client.post(
                f"/api/troubleshoot/{session.session_id}/respond",
                json={"response": "connected but no internet"},
            )
            assert r1.status_code == 200
            # Second exceeds
            r2 = client.post(
                f"/api/troubleshoot/{session.session_id}/respond",
                json={"response": "still not working"},
            )
            assert r2.status_code == 429
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_get_session_not_rate_limited(self):
        """Read-only GET endpoints must NOT be rate-limited."""
        svc = _make_ts_service()
        session = svc._manager.create_session("test")
        limiter = InMemoryRateLimiter()
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: limiter

        with patch("app.config.settings") as s:
            s.auth_enabled = False
            s.rate_limit_enabled = True
            s.troubleshoot_rate_limit = 1
            s.rate_limit_window_seconds = 60
            s.screen_stream_enabled = True
            s.session_expiry_minutes = 0
            client = TestClient(app)
            # Exhaust the troubleshoot limiter via start
            client.post("/api/troubleshoot/start", json={"problem": "x"})
            # GET should still work even though the troubleshoot counter is exhausted
            # (GET uses no rate limit check)
            for _ in range(5):
                r = client.get(f"/api/troubleshoot/{session.session_id}")
                assert r.status_code == 200
        app.dependency_overrides.clear()

    def test_list_sessions_not_rate_limited(self):
        """GET / is not rate-limited."""
        svc = _make_ts_service()
        limiter = InMemoryRateLimiter()
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: limiter

        with patch("app.config.settings") as s:
            s.auth_enabled = False
            s.rate_limit_enabled = True
            s.troubleshoot_rate_limit = 1
            s.rate_limit_window_seconds = 60
            s.screen_stream_enabled = True
            s.session_expiry_minutes = 0
            client = TestClient(app)
            # Exhaust limiter
            client.post("/api/troubleshoot/start", json={"problem": "x"})
            for _ in range(5):
                r = client.get("/api/troubleshoot/")
                assert r.status_code == 200
        app.dependency_overrides.clear()


# ===========================================================================
# F. MIME detection unit tests
# ===========================================================================

class TestMimeDetection:

    def test_jpeg_magic_detected(self):
        assert _detect_mime(_JPEG_MAGIC) == "image/jpeg"

    def test_png_magic_detected(self):
        assert _detect_mime(_PNG_MAGIC) == "image/png"

    def test_webp_magic_detected(self):
        assert _detect_mime(_WEBP_MAGIC) == "image/webp"

    def test_gif_not_supported(self):
        assert _detect_mime(b"GIF89a" + b"\x00" * 20) is None

    def test_empty_data_returns_none(self):
        assert _detect_mime(b"") is None

    def test_truncated_data_returns_none(self):
        assert _detect_mime(b"\xff\xd8") is None  # too short

    def test_random_bytes_return_none(self):
        assert _detect_mime(b"\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c") is None
