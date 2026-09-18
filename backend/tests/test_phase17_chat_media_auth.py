"""Phase 17 — Unified authentication across Chat and Media API surfaces.

Verifies that:
  * /api/chat and /api/media/image/analyze use the same get_authenticated_principal
    dependency as the troubleshooting routes.
  * When AUTH_ENABLED=false (default) both endpoints work without any header.
  * When AUTH_ENABLED=true missing/blank credentials return HTTP 401.
  * Authentication failure is raised BEFORE the orchestrator, retriever, LLM,
    or image analyzer is ever invoked.
  * No new auth logic was introduced — the same provider, same principal model,
    same config flags are reused.
  * All existing Phase 1-16 behavior remains intact.

Test strategy:
  Auth is toggled by patching app.config.settings (same pattern as Phase 16
  tests).  Service dependencies are overridden via app.dependency_overrides to
  avoid real OpenAI calls and to inject call-tracking fakes.

No real OS commands, OpenAI calls, internet access, DNS, or ping required.
"""

import json
import typing
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.api.routes.chat import chat as chat_handler
from app.api.routes.media import analyze_image as media_handler
from app.api.routes.troubleshoot import start as troubleshoot_start_handler
from app.main import app
from app.services.auth.interfaces import (
    AuthenticationError,
    InvalidCredentialsError,
    MissingCredentialsError,
)
from app.services.auth.models import AuthenticatedPrincipal
from app.services.auth.service import get_authenticated_principal
from app.services.chat.orchestrator import ChatOrchestrator, get_chat_orchestrator
from app.services.llm.exceptions import LLMProviderError
from app.services.media.models import ImageAnalysisResult
from app.services.media.service import ImageAnalysisService, get_image_analysis_service
from app.services.rag.models import RetrievalConfidence, RetrievalResult
from app.services.troubleshooter.manager import TroubleshooterSessionManager
from app.services.troubleshooter.service import TroubleshootingService, get_troubleshooting_service
from app.services.troubleshooter.agent import TroubleshootingAgent


# ---------------------------------------------------------------------------
# Fakes — deterministic, no I/O
# ---------------------------------------------------------------------------

_GOOD_IMAGE_RESULT = ImageAnalysisResult(
    status="success",
    observations=["Wi-Fi icon shows limited connectivity"],
    visible_text=["No internet"],
    ui_elements=["system tray"],
    error_messages=[],
    device_clues=[],
    findings=["Possible DNS issue"],
)

_GOOD_CHAT_RESULT_RESPONSE = "Try restarting your network adapter."
_GOOD_CHAT_RESULT_SOURCES: list[dict[str, str]] = [
    {"document_name": "wifi.md", "source": "windows/networking/wifi.md"}
]


class _FakeAnalyzer:
    """Image analyzer that records calls and returns a fixed result."""

    def __init__(self) -> None:
        self.calls: list[tuple[bytes, str]] = []

    def analyze(self, image_bytes: bytes, mime_type: str) -> ImageAnalysisResult:
        self.calls.append((image_bytes, mime_type))
        return _GOOD_IMAGE_RESULT


class _BlockingAnalyzer:
    """Image analyzer that must NEVER be called (for auth-failure tests)."""

    def analyze(self, image_bytes: bytes, mime_type: str) -> ImageAnalysisResult:
        raise AssertionError("ImageAnalyzer.analyze() was called despite auth failure")


class _FakeOrchestrator:
    """Chat orchestrator that records calls and returns a fixed response."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def respond(self, message: str):  # noqa: ANN
        from app.services.chat.orchestrator import GroundedChatResult
        self.calls.append(message)
        return GroundedChatResult(
            response=_GOOD_CHAT_RESULT_RESPONSE,
            sources=_GOOD_CHAT_RESULT_SOURCES,
        )


class _BlockingOrchestrator:
    """Chat orchestrator that must NEVER be called (for auth-failure tests)."""

    def respond(self, message: str):  # noqa: ANN
        raise AssertionError("ChatOrchestrator.respond() was called despite auth failure")


class _FakeLLM:
    def respond(self, message, context=None, instructions=None):
        return json.dumps(
            {"status": "needs_user_input",
             "step": {"step_id": "check_settings", "description": "Check settings"}}
        )


class _FakeRetriever:
    def retrieve(self, query, limit=3, context=None):
        return []

    def retrieve_with_confidence(self, query, limit=3, context=None):
        return RetrievalResult(
            chunks=[], confidence=RetrievalConfidence(level="none", score=0.0)
        )


# ---------------------------------------------------------------------------
# Helper factories
# ---------------------------------------------------------------------------

def _make_image_service(analyzer=None) -> ImageAnalysisService:
    return ImageAnalysisService(
        analyzer or _FakeAnalyzer(),
        max_size=1024 * 1024,
        supported_types=("image/png", "image/jpeg", "image/webp"),
    )


def _make_troubleshoot_service() -> TroubleshootingService:
    from app.services.fixes import create_default_registry
    from app.services.fixes.executor import FixExecutor
    from app.services.diagnostics.builtins import create_default_registry as diag_reg
    from app.services.diagnostics.executor import DiagnosticExecutor

    manager = TroubleshooterSessionManager()
    fix_registry = create_default_registry()
    diagnostic_registry = diag_reg()
    agent = TroubleshootingAgent(
        _FakeRetriever(), _FakeLLM(),
        fix_registry=fix_registry, diagnostic_registry=diagnostic_registry,
    )
    return TroubleshootingService(
        manager=manager, agent=agent,
        fix_registry=fix_registry, fix_executor=FixExecutor(fix_registry),
        diagnostic_registry=diagnostic_registry,
        diagnostic_executor=DiagnosticExecutor(diagnostic_registry),
    )


def _auth(user_id: str) -> dict[str, str]:
    return {"X-User-ID": user_id}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def client_no_auth():
    """TestClient with AUTH_ENABLED=false — default, backward-compatible mode."""
    app.dependency_overrides[get_chat_orchestrator] = lambda: _FakeOrchestrator()
    app.dependency_overrides[get_image_analysis_service] = lambda: _make_image_service()
    app.dependency_overrides[get_troubleshooting_service] = lambda: _make_troubleshoot_service()
    with patch("app.config.settings") as mock_settings:
        mock_settings.auth_enabled = False
        mock_settings.auth_provider = "development"
        mock_settings.session_expiry_minutes = 0
        mock_settings.rate_limit_enabled = False   # Phase 18: disable rate limiting in tests
        mock_settings.chat_rate_limit = 60
        mock_settings.media_rate_limit = 30
        mock_settings.rate_limit_window_seconds = 60
        yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture()
def client_auth_enabled():
    """TestClient with AUTH_ENABLED=true — all surfaces require X-User-ID."""
    app.dependency_overrides[get_chat_orchestrator] = lambda: _FakeOrchestrator()
    app.dependency_overrides[get_image_analysis_service] = lambda: _make_image_service()
    app.dependency_overrides[get_troubleshooting_service] = lambda: _make_troubleshoot_service()
    with patch("app.config.settings") as mock_settings:
        mock_settings.auth_enabled = True
        mock_settings.auth_provider = "development"
        mock_settings.session_expiry_minutes = 0
        mock_settings.rate_limit_enabled = False   # Phase 18: disable rate limiting in tests
        mock_settings.chat_rate_limit = 60
        mock_settings.media_rate_limit = 30
        mock_settings.rate_limit_window_seconds = 60
        yield TestClient(app)
    app.dependency_overrides.clear()


# ===========================================================================
# Section 1 — Chat: auth disabled (backward compatibility)
# ===========================================================================

class TestChatAuthDisabled:
    """Requirements 1 & 7: Auth disabled → chat works without any header."""

    def test_chat_succeeds_without_header(self, client_no_auth):
        """Requirement 1: Auth disabled → request succeeds."""
        r = client_no_auth.post("/api/chat", json={"message": "My laptop is slow"})
        assert r.status_code == 200

    def test_chat_returns_expected_fields(self, client_no_auth):
        r = client_no_auth.post("/api/chat", json={"message": "Wi-Fi not working"})
        body = r.json()
        assert "response" in body
        assert "sources" in body
        assert body["response"] == _GOOD_CHAT_RESULT_RESPONSE
        assert body["sources"] == _GOOD_CHAT_RESULT_SOURCES

    def test_chat_still_rejects_blank_message(self, client_no_auth):
        """Requirement 7: Existing validation (blank message → 422) still works."""
        r = client_no_auth.post("/api/chat", json={"message": "   "})
        assert r.status_code == 422

    def test_chat_still_returns_503_on_llm_config_error(self):
        """Requirement 7: LLM config error still surfaces as 503."""
        from app.services.llm.exceptions import LLMConfigurationError

        class _ConfigErrorOrchestrator:
            def respond(self, msg):
                raise LLMConfigurationError("no key")

        app.dependency_overrides[get_chat_orchestrator] = lambda: _ConfigErrorOrchestrator()
        with patch("app.config.settings") as s:
            s.auth_enabled = False
            s.auth_provider = "development"
            s.rate_limit_enabled = False
            try:
                r = TestClient(app).post("/api/chat", json={"message": "test"})
            finally:
                app.dependency_overrides.clear()
        assert r.status_code == 503

    def test_chat_still_returns_502_on_provider_error(self):
        """Requirement 7: LLM provider error still surfaces as 502."""
        class _ProviderErrorOrchestrator:
            def respond(self, msg):
                raise LLMProviderError("unavailable")

        app.dependency_overrides[get_chat_orchestrator] = lambda: _ProviderErrorOrchestrator()
        with patch("app.config.settings") as s:
            s.auth_enabled = False
            s.auth_provider = "development"
            s.rate_limit_enabled = False
            try:
                r = TestClient(app).post("/api/chat", json={"message": "test"})
            finally:
                app.dependency_overrides.clear()
        assert r.status_code == 502


# ===========================================================================
# Section 2 — Chat: auth enabled
# ===========================================================================

class TestChatAuthEnabled:
    """Requirements 2–6: Auth enforcement on /api/chat."""

    def test_missing_header_returns_401(self, client_auth_enabled):
        """Requirement 2: Auth enabled + missing header → 401."""
        r = client_auth_enabled.post("/api/chat", json={"message": "test"})
        assert r.status_code == 401

    def test_blank_header_returns_401(self, client_auth_enabled):
        """Requirement 3: Auth enabled + blank header → 401."""
        r = client_auth_enabled.post(
            "/api/chat",
            json={"message": "test"},
            headers={"X-User-ID": "   "},
        )
        assert r.status_code == 401

    def test_empty_string_header_returns_401(self, client_auth_enabled):
        r = client_auth_enabled.post(
            "/api/chat",
            json={"message": "test"},
            headers={"X-User-ID": ""},
        )
        assert r.status_code == 401

    def test_valid_header_returns_200(self, client_auth_enabled):
        """Requirement 4: Auth enabled + valid header → 200."""
        r = client_auth_enabled.post(
            "/api/chat",
            json={"message": "test"},
            headers=_auth("alice"),
        )
        assert r.status_code == 200

    def test_valid_header_returns_correct_response(self, client_auth_enabled):
        r = client_auth_enabled.post(
            "/api/chat",
            json={"message": "Wi-Fi not working"},
            headers=_auth("alice"),
        )
        body = r.json()
        assert body["response"] == _GOOD_CHAT_RESULT_RESPONSE
        assert body["sources"] == _GOOD_CHAT_RESULT_SOURCES

    def test_401_does_not_invoke_retriever(self):
        """Requirement 5: Unauthorized request does not call retriever."""
        retriever_calls: list[str] = []

        class TrackingRetriever:
            def retrieve(self, query, limit=3, context=None):
                retriever_calls.append(query)
                return []

            def retrieve_with_confidence(self, query, limit=3, context=None):
                retriever_calls.append(query)
                return RetrievalResult(
                    chunks=[],
                    confidence=RetrievalConfidence(level="none", score=0.0),
                )

        class TrackingOrchestrator:
            def __init__(self):
                self._retriever = TrackingRetriever()

            def respond(self, message: str):
                # This body must never be reached on auth failure
                self._retriever.retrieve(message)
                from app.services.chat.orchestrator import GroundedChatResult
                return GroundedChatResult(response="ok", sources=[])

        app.dependency_overrides[get_chat_orchestrator] = lambda: TrackingOrchestrator()
        with patch("app.config.settings") as s:
            s.auth_enabled = True
            s.auth_provider = "development"
            s.rate_limit_enabled = False
            try:
                r = TestClient(app).post("/api/chat", json={"message": "test"})
            finally:
                app.dependency_overrides.clear()

        assert r.status_code == 401
        assert retriever_calls == [], "Retriever must not be called on auth failure"

    def test_401_does_not_invoke_llm(self):
        """Requirement 6: Unauthorized request does not call LLM."""
        llm_calls: list[str] = []

        class TrackingOrchestrator:
            def respond(self, message: str):
                llm_calls.append(message)
                from app.services.chat.orchestrator import GroundedChatResult
                return GroundedChatResult(response="ok", sources=[])

        app.dependency_overrides[get_chat_orchestrator] = lambda: TrackingOrchestrator()
        with patch("app.config.settings") as s:
            s.auth_enabled = True
            s.auth_provider = "development"
            s.rate_limit_enabled = False
            try:
                r = TestClient(app).post("/api/chat", json={"message": "test"})
            finally:
                app.dependency_overrides.clear()

        assert r.status_code == 401
        assert llm_calls == [], "LLM must not be called on auth failure"

    def test_401_uses_blocking_orchestrator_confirms_no_call(self):
        """Extra confirmation: blocking orchestrator raises if called; 401 must not trigger it."""
        app.dependency_overrides[get_chat_orchestrator] = lambda: _BlockingOrchestrator()
        with patch("app.config.settings") as s:
            s.auth_enabled = True
            s.auth_provider = "development"
            s.rate_limit_enabled = False
            try:
                # This would raise AssertionError (not HTTP 401) if the orchestrator were called
                r = TestClient(app).post("/api/chat", json={"message": "test"})
            finally:
                app.dependency_overrides.clear()
        assert r.status_code == 401

    def test_401_detail_does_not_expose_internals(self, client_auth_enabled):
        """401 response must not leak stack traces, secrets, or provider details."""
        r = client_auth_enabled.post("/api/chat", json={"message": "test"})
        body = r.json()
        raw = json.dumps(body)
        assert "Traceback" not in raw
        assert "Exception" not in raw
        assert "openai" not in raw.lower()
        assert "provider" not in raw.lower()
        assert "secret" not in raw.lower()
        assert "key" not in raw.lower()


# ===========================================================================
# Section 3 — Media: auth disabled (backward compatibility)
# ===========================================================================

class TestMediaAuthDisabled:
    """Requirements 8 & 13–15: Auth disabled → media works without any header."""

    def test_media_succeeds_without_header(self, client_no_auth):
        """Requirement 8: Auth disabled → request succeeds."""
        r = client_no_auth.post(
            "/api/media/image/analyze",
            files={"file": ("screen.png", b"fakepng", "image/png")},
        )
        assert r.status_code == 200

    def test_media_returns_structured_result(self, client_no_auth):
        r = client_no_auth.post(
            "/api/media/image/analyze",
            files={"file": ("screen.png", b"fakepng", "image/png")},
        )
        body = r.json()
        assert body["status"] == "success"
        assert "observations" in body
        assert "visible_text" in body
        assert "findings" in body

    def test_media_mime_validation_still_works(self):
        """Requirement 13: Existing MIME validation (unsupported type → 400) intact."""
        app.dependency_overrides[get_image_analysis_service] = lambda: _make_image_service()
        with patch("app.config.settings") as s:
            s.auth_enabled = False
            s.auth_provider = "development"
            s.rate_limit_enabled = False
            try:
                r = TestClient(app).post(
                    "/api/media/image/analyze",
                    files={"file": ("doc.txt", b"text", "text/plain")},
                )
            finally:
                app.dependency_overrides.clear()
        assert r.status_code == 400

    def test_media_empty_file_validation_still_works(self):
        """Requirement 14: Existing empty-file validation (empty → 400) intact."""
        app.dependency_overrides[get_image_analysis_service] = lambda: _make_image_service()
        with patch("app.config.settings") as s:
            s.auth_enabled = False
            s.auth_provider = "development"
            s.rate_limit_enabled = False
            try:
                r = TestClient(app).post(
                    "/api/media/image/analyze",
                    files={"file": ("screen.png", b"", "image/png")},
                )
            finally:
                app.dependency_overrides.clear()
        assert r.status_code == 400

    def test_media_size_validation_still_works(self):
        """Requirement 15: Existing size validation (oversized → 413) intact."""
        # Use a service with max_size=4 so 5 bytes triggers 413
        tiny_service = ImageAnalysisService(_FakeAnalyzer(), max_size=4, supported_types=("image/png",))
        app.dependency_overrides[get_image_analysis_service] = lambda: tiny_service
        with patch("app.config.settings") as s:
            s.auth_enabled = False
            s.auth_provider = "development"
            s.rate_limit_enabled = False
            try:
                r = TestClient(app).post(
                    "/api/media/image/analyze",
                    files={"file": ("screen.png", b"12345", "image/png")},
                )
            finally:
                app.dependency_overrides.clear()
        assert r.status_code == 413

    def test_media_missing_filename_still_returns_400_or_422(self, client_no_auth):
        """Empty/missing filename is rejected early by FastAPI (400 or 422); handler not called."""
        r = client_no_auth.post(
            "/api/media/image/analyze",
            files={"file": ("", b"fakepng", "image/png")},
        )
        # FastAPI may return 400 (from handler guard) or 422 (from multipart validation)
        # depending on whether the empty filename is caught at the framework or handler level.
        # Either is acceptable — the important invariant is that it is rejected.
        assert r.status_code in (400, 422)


# ===========================================================================
# Section 4 — Media: auth enabled
# ===========================================================================

class TestMediaAuthEnabled:
    """Requirements 9–12: Auth enforcement on /api/media/image/analyze."""

    def test_missing_header_returns_401(self, client_auth_enabled):
        """Requirement 9: Auth enabled + missing header → 401."""
        r = client_auth_enabled.post(
            "/api/media/image/analyze",
            files={"file": ("screen.png", b"fakepng", "image/png")},
        )
        assert r.status_code == 401

    def test_blank_header_returns_401(self, client_auth_enabled):
        """Requirement 10: Auth enabled + blank header → 401."""
        r = client_auth_enabled.post(
            "/api/media/image/analyze",
            files={"file": ("screen.png", b"fakepng", "image/png")},
            headers={"X-User-ID": "   "},
        )
        assert r.status_code == 401

    def test_empty_string_header_returns_401(self, client_auth_enabled):
        r = client_auth_enabled.post(
            "/api/media/image/analyze",
            files={"file": ("screen.png", b"fakepng", "image/png")},
            headers={"X-User-ID": ""},
        )
        assert r.status_code == 401

    def test_valid_header_returns_200(self, client_auth_enabled):
        """Requirement 11: Auth enabled + valid header → 200."""
        r = client_auth_enabled.post(
            "/api/media/image/analyze",
            files={"file": ("screen.png", b"fakepng", "image/png")},
            headers=_auth("alice"),
        )
        assert r.status_code == 200

    def test_valid_header_returns_correct_result(self, client_auth_enabled):
        r = client_auth_enabled.post(
            "/api/media/image/analyze",
            files={"file": ("screen.png", b"fakepng", "image/png")},
            headers=_auth("alice"),
        )
        body = r.json()
        assert body["status"] == "success"
        assert "observations" in body

    def test_401_does_not_invoke_image_analyzer(self):
        """Requirement 12: Unauthorized request does not call image analyzer."""
        analyzer = _FakeAnalyzer()
        app.dependency_overrides[get_image_analysis_service] = lambda: _make_image_service(analyzer)
        with patch("app.config.settings") as s:
            s.auth_enabled = True
            s.auth_provider = "development"
            s.rate_limit_enabled = False
            try:
                r = TestClient(app).post(
                    "/api/media/image/analyze",
                    files={"file": ("screen.png", b"fakepng", "image/png")},
                )
            finally:
                app.dependency_overrides.clear()
        assert r.status_code == 401
        assert analyzer.calls == [], "ImageAnalyzer.analyze() must not be called on auth failure"

    def test_401_uses_blocking_analyzer_confirms_no_call(self):
        """Extra confirmation using a blocking analyzer: 401 must not trigger analyze()."""
        app.dependency_overrides[get_image_analysis_service] = lambda: _make_image_service(
            _BlockingAnalyzer()
        )
        with patch("app.config.settings") as s:
            s.auth_enabled = True
            s.auth_provider = "development"
            s.rate_limit_enabled = False
            try:
                r = TestClient(app).post(
                    "/api/media/image/analyze",
                    files={"file": ("screen.png", b"fakepng", "image/png")},
                )
            finally:
                app.dependency_overrides.clear()
        assert r.status_code == 401

    def test_401_detail_does_not_expose_internals(self, client_auth_enabled):
        """401 response must not leak stack traces or provider details."""
        r = client_auth_enabled.post(
            "/api/media/image/analyze",
            files={"file": ("screen.png", b"fakepng", "image/png")},
        )
        body = r.json()
        raw = json.dumps(body)
        assert "Traceback" not in raw
        assert "Exception" not in raw
        assert "openai" not in raw.lower()


# ===========================================================================
# Section 5 — Cross-surface: unified auth architecture
# ===========================================================================

class TestUnifiedAuthArchitecture:
    """Requirements 16–20: Single dependency, no duplication, correct model."""

    def test_chat_and_media_use_same_get_authenticated_principal(self):
        """Requirement 16: Both routes use the exact same dependency function."""
        chat_hints = typing.get_type_hints(chat_handler, include_extras=True)
        media_hints = typing.get_type_hints(media_handler, include_extras=True)

        # Extract Depends() callable from the Annotated[..., Depends(...)] hint
        def _extract_dep(hint):
            for arg in typing.get_args(hint):
                if hasattr(arg, "dependency"):
                    return arg.dependency
            return None

        chat_dep = _extract_dep(chat_hints.get("principal"))
        media_dep = _extract_dep(media_hints.get("principal"))

        assert chat_dep is get_authenticated_principal, \
            "chat route must use get_authenticated_principal"
        assert media_dep is get_authenticated_principal, \
            "media route must use get_authenticated_principal"
        assert chat_dep is media_dep, \
            "chat and media must use the identical dependency function object"

    def test_troubleshoot_still_uses_same_get_authenticated_principal(self):
        """Troubleshooting routes must still use the same dependency (regression)."""
        troubleshoot_hints = typing.get_type_hints(troubleshoot_start_handler, include_extras=True)

        def _extract_dep(hint):
            for arg in typing.get_args(hint):
                if hasattr(arg, "dependency"):
                    return arg.dependency
            return None

        ts_dep = _extract_dep(troubleshoot_hints.get("principal"))
        assert ts_dep is get_authenticated_principal, \
            "troubleshoot start must still use get_authenticated_principal"

    def test_no_second_auth_module_exists(self):
        """Requirement 18: There must not be a ChatAuthProvider or MediaAuthProvider in app.services."""
        import sys
        # Only check the application service modules, not test file names
        app_auth_modules = [
            name for name in sys.modules
            if name.startswith("app.services.") or name.startswith("app.api.")
        ]
        for module_name in app_auth_modules:
            clean = module_name.lower().replace("_", "").replace(".", "")
            assert "chatauth" not in clean, \
                f"Unexpected chat-specific auth module in app: {module_name}"
            assert "mediaauth" not in clean, \
                f"Unexpected media-specific auth module in app: {module_name}"
            assert "troubleshootauth" not in clean, \
                f"Unexpected troubleshoot-specific auth module in app: {module_name}"

    def test_authenticated_principal_has_no_execution_methods(self):
        """Requirement 19: AuthenticatedPrincipal remains a pure identity model."""
        p = AuthenticatedPrincipal(user_id="alice")
        forbidden = ["execute", "run", "analyze", "retrieve", "respond",
                     "diagnose", "fix", "call", "invoke"]
        for name in forbidden:
            assert not hasattr(p, name), \
                f"AuthenticatedPrincipal must not have method '{name}'"

    def test_auth_failure_never_reaches_orchestrator_or_analyzer(self):
        """Requirement 20: Auth failure must not reach LLM/RAG/vision code."""
        chat_called = []
        media_called = []

        class TrackingChatOrch:
            def respond(self, msg):
                chat_called.append(msg)
                from app.services.chat.orchestrator import GroundedChatResult
                return GroundedChatResult(response="ok", sources=[])

        class TrackingAnalyzer:
            def analyze(self, image_bytes, mime_type):
                media_called.append((image_bytes, mime_type))
                return _GOOD_IMAGE_RESULT

        app.dependency_overrides[get_chat_orchestrator] = lambda: TrackingChatOrch()
        app.dependency_overrides[get_image_analysis_service] = lambda: _make_image_service(TrackingAnalyzer())

        with patch("app.config.settings") as s:
            s.auth_enabled = True
            s.auth_provider = "development"
            s.rate_limit_enabled = False
            client = TestClient(app)
            try:
                client.post("/api/chat", json={"message": "test"})
                client.post(
                    "/api/media/image/analyze",
                    files={"file": ("x.png", b"fakepng", "image/png")},
                )
            finally:
                app.dependency_overrides.clear()

        assert chat_called == [], "ChatOrchestrator must not be called on auth failure"
        assert media_called == [], "ImageAnalyzer must not be called on auth failure"

    def test_troubleshoot_auth_still_works_after_phase17(self, client_auth_enabled):
        """Requirement 17: Troubleshooting authentication regression check."""
        # Without header → 401 on troubleshoot start
        r = client_auth_enabled.post("/api/troubleshoot/start", json={"problem": "test"})
        assert r.status_code == 401

        # With header → 200 on troubleshoot start
        r = client_auth_enabled.post(
            "/api/troubleshoot/start",
            json={"problem": "test"},
            headers=_auth("alice"),
        )
        assert r.status_code == 200
        assert r.json()["session_id"].startswith("session_")

    def test_health_and_root_remain_public(self):
        """GET / and GET /api/health must be publicly accessible regardless of auth."""
        with patch("app.config.settings") as s:
            s.auth_enabled = True
            s.auth_provider = "development"
            s.rate_limit_enabled = False
            s.app_name = "TechFix Backend"
            s.app_version = "0.1.0"
            client = TestClient(app)
            root = client.get("/")
            health = client.get("/api/health")

        assert root.status_code == 200
        assert health.status_code == 200

    def test_wwwauthenticate_header_present_on_401(self, client_auth_enabled):
        """401 responses should include WWW-Authenticate header (standard HTTP practice)."""
        r_chat = client_auth_enabled.post("/api/chat", json={"message": "test"})
        r_media = client_auth_enabled.post(
            "/api/media/image/analyze",
            files={"file": ("x.png", b"png", "image/png")},
        )
        assert r_chat.status_code == 401
        assert r_media.status_code == 401
        # Both should carry the WWW-Authenticate header set in get_authenticated_principal
        assert "www-authenticate" in {h.lower() for h in r_chat.headers}
        assert "www-authenticate" in {h.lower() for h in r_media.headers}

    def test_auth_config_flags_unchanged(self):
        """AUTH_ENABLED and AUTH_PROVIDER config fields are still present and have correct defaults."""
        from app.config import get_settings
        s = get_settings()
        assert hasattr(s, "auth_enabled")
        assert hasattr(s, "auth_provider")
        assert s.auth_enabled is False           # default must remain False
        assert s.auth_provider == "development"  # default provider unchanged

    def test_phase16_cross_user_isolation_intact(self, client_auth_enabled):
        """Phase 16 regression: Alice cannot read Bob's session."""
        # Create Bob's session via service directly
        svc = _make_troubleshoot_service()
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        bob_session = svc._manager.create_session("Bob's problem", owner_id="bob")

        with patch("app.config.settings") as s:
            s.auth_enabled = True
            s.auth_provider = "development"
            s.session_expiry_minutes = 0
            s.rate_limit_enabled = False
            client = TestClient(app)
            r = client.get(
                f"/api/troubleshoot/{bob_session.session_id}",
                headers=_auth("alice"),
            )
        app.dependency_overrides.clear()

        assert r.status_code == 404, "Alice must receive 404 for Bob's session"
