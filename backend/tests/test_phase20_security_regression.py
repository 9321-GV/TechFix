"""Phase 20 — Security regression suite.

Final safety net for all TechFix security invariants from Phases 1–19.

Sections
--------
A. Authentication boundaries
B. Session ownership
C. Diagnostic security
D. Fix security
E. Vision / media security
F. Screen sharing security
G. Device collection security
H. LLM / RAG boundary
I. Failure safety (failed ops must not resolve sessions)
J. Rate limiting security
K. Error response safety

The goal is to exercise every important security invariant in one file so
regressions are immediately visible.

No real OpenAI, network, OS commands, or credentials required.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.auth.providers.hmac_provider import compute_hmac_signature
from app.services.device.models import DeviceProfile
from app.services.device.service import DeviceIdentityService
from app.services.diagnostics.builtins import create_default_registry as create_diag_registry
from app.services.diagnostics.executor import DiagnosticExecutor
from app.services.diagnostics.models import DiagnosticResult
from app.services.diagnostics.registry import DiagnosticRegistry
from app.services.diagnostics.types import DiagnosticOutcome
from app.services.fixes import create_default_registry as create_fix_registry
from app.services.fixes.executor import FixExecutor
from app.services.fixes.models import Fix
from app.services.fixes.registry import FixRegistry
from app.services.fixes.types import ActionOutcome
from app.services.media.models import ImageAnalysisResult
from app.services.media.service import ImageAnalysisService, get_image_analysis_service
from app.services.rag.models import RetrievalConfidence, RetrievalResult
from app.services.ratelimit.memory import InMemoryRateLimiter
from app.services.ratelimit.service import get_rate_limiter
from app.services.troubleshooter.agent import TroubleshootingAgent
from app.services.troubleshooter.manager import TroubleshooterSessionManager
from app.services.troubleshooter.models import ProposedFix
from app.services.troubleshooter.service import TroubleshootingService, get_troubleshooting_service

# ---------------------------------------------------------------------------
# Shared fakes
# ---------------------------------------------------------------------------

_GOOD_IMAGE = ImageAnalysisResult(
    status="success", observations=["test obs"], visible_text=[], ui_elements=[],
    error_messages=[], device_clues=[], findings=[],
)
JPEG_MAGIC = b"\xff\xd8\xff\xe0" + b"\x00" * 20

_KEY_ID, _SECRET, _USER_ID = "sec_key", "sec_secret", "sec_user"
_CREDS = f"{_KEY_ID}:{_SECRET}:{_USER_ID}"


def _hmac(method: str, path: str) -> dict[str, str]:
    sig = compute_hmac_signature(_SECRET, method, path)
    return {"Authorization": f"ApiKey {_KEY_ID}:{sig}"}


class _FakeRetriever:
    def retrieve(self, q, limit=3, context=None): return []
    def retrieve_with_confidence(self, q, limit=3, context=None):
        return RetrievalResult(chunks=[], confidence=RetrievalConfidence(level="none", score=0.0))


class _FakeLLM:
    def respond(self, msg, context=None, instructions=None):
        return json.dumps({"status": "needs_user_input",
                           "step": {"step_id": "s1", "description": "Check settings"}})


class _FakeAnalyzer:
    def __init__(self): self.calls: list = []
    def analyze(self, img, mime):
        self.calls.append((len(img), mime))
        return _GOOD_IMAGE


class _BlockingAnalyzer:
    def analyze(self, img, mime):
        raise AssertionError("Analyzer must NOT be called")


class _BlockingLLM:
    def respond(self, msg, context=None, instructions=None):
        raise AssertionError("LLM must NOT be called")


def _make_svc(manager=None, llm=None, analyzer=None, device_profile=None) -> TroubleshootingService:
    fix_reg = create_fix_registry()
    diag_reg = create_diag_registry()
    mgr = manager or TroubleshooterSessionManager()
    used_llm = llm or _FakeLLM()
    used_analyzer = analyzer or _FakeAnalyzer()
    agent = TroubleshootingAgent(_FakeRetriever(), used_llm,
                                 fix_registry=fix_reg, diagnostic_registry=diag_reg)
    img_svc = ImageAnalysisService(used_analyzer, max_size=1024*1024,
                                   supported_types=("image/png", "image/jpeg", "image/webp"))
    dp = device_profile or DeviceProfile(manufacturer="Safe Corp", model="TestBox",
                                         operating_system="Windows", os_version="11",
                                         os_build="26100", architecture="AMD64",
                                         cpu_model="TestCPU", logical_processors=4,
                                         total_memory_bytes=8 * 1024**3)
    dev_svc = DeviceIdentityService(collector=lambda: dp, platform_detector=lambda: True)
    return TroubleshootingService(
        manager=mgr, agent=agent,
        fix_registry=fix_reg, fix_executor=FixExecutor(fix_reg, platform_detector=lambda: True),
        diagnostic_registry=diag_reg,
        diagnostic_executor=DiagnosticExecutor(diag_reg, platform_detector=lambda: True),
        image_analysis_service=img_svc,
        device_identity_service=dev_svc,
    )


def _patch(auth_enabled=False, rate_limit_enabled=False,
           troubleshoot_rate_limit=120, limit=60):
    return patch("app.config.settings", **{
        "auth_enabled": auth_enabled,
        "auth_provider": "hmac",
        "auth_api_keys": _CREDS,
        "rate_limit_enabled": rate_limit_enabled,
        "troubleshoot_rate_limit": troubleshoot_rate_limit,
        "chat_rate_limit": limit,
        "media_rate_limit": limit,
        "rate_limit_window_seconds": 60,
        "screen_stream_enabled": True,
        "screen_frame_max_size": 1024*1024,
        "screen_frame_rate": 100,
        "screen_frame_window_seconds": 1,
        "session_expiry_minutes": 0,
    })


# ===========================================================================
# A. Authentication boundaries
# ===========================================================================

class TestAuthenticationBoundaries:

    def test_missing_credentials_returns_401_start(self):
        svc = _make_svc()
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch(auth_enabled=True):
            r = TestClient(app).post("/api/troubleshoot/start", json={"problem": "test"})
        app.dependency_overrides.clear()
        assert r.status_code == 401

    def test_blank_header_returns_401(self):
        svc = _make_svc()
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch(auth_enabled=True):
            r = TestClient(app).post("/api/troubleshoot/start", json={"problem": "test"},
                                     headers={"Authorization": "ApiKey "})
        app.dependency_overrides.clear()
        assert r.status_code == 401

    def test_wrong_hmac_returns_401(self):
        svc = _make_svc()
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch(auth_enabled=True):
            r = TestClient(app).post(
                "/api/troubleshoot/start",
                json={"problem": "test"},
                headers={"Authorization": f"ApiKey {_KEY_ID}:badsignature"},
            )
        app.dependency_overrides.clear()
        assert r.status_code == 401

    def test_401_does_not_invoke_llm(self):
        llm = _BlockingLLM()
        svc = _make_svc(llm=llm)
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch(auth_enabled=True):
            r = TestClient(app).post("/api/troubleshoot/start", json={"problem": "test"})
        app.dependency_overrides.clear()
        assert r.status_code == 401  # BlockingLLM raises AssertionError if called

    def test_401_response_does_not_expose_secrets(self):
        svc = _make_svc()
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch(auth_enabled=True):
            r = TestClient(app).post(
                "/api/troubleshoot/start",
                json={"problem": "test"},
                headers={"Authorization": f"ApiKey {_KEY_ID}:badsig"},
            )
        app.dependency_overrides.clear()
        assert _SECRET not in r.text
        assert "Traceback" not in r.text


# ===========================================================================
# B. Session ownership
# ===========================================================================

class TestSessionOwnership:

    def _client_with_svc(self, svc, auth_enabled=True, extra_creds=""):
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        creds = _CREDS + (f",{extra_creds}" if extra_creds else "")
        mock = patch("app.config.settings", **{
            "auth_enabled": auth_enabled,
            "auth_provider": "hmac",
            "auth_api_keys": creds,
            "rate_limit_enabled": False,
            "troubleshoot_rate_limit": 120,
            "rate_limit_window_seconds": 60,
            "screen_stream_enabled": True,
            "screen_frame_max_size": 1024*1024,
            "screen_frame_rate": 100,
            "screen_frame_window_seconds": 1,
            "session_expiry_minutes": 0,
        })
        return TestClient(app), mock

    def test_cross_user_get_session_returns_404(self):
        svc = _make_svc()
        alice_session = svc._manager.create_session("Alice's problem", owner_id=_USER_ID)
        client, mock = self._client_with_svc(svc, extra_creds="bob_key:bob_sec:bob")
        try:
            mock.start()
            bob_sig = compute_hmac_signature("bob_sec", "GET",
                                             f"/api/troubleshoot/{alice_session.session_id}")
            r = client.get(f"/api/troubleshoot/{alice_session.session_id}",
                           headers={"Authorization": f"ApiKey bob_key:{bob_sig}"})
        finally:
            mock.stop()
            app.dependency_overrides.clear()
        assert r.status_code == 404  # not 403 — existence not revealed

    def test_cross_user_respond_returns_404(self):
        svc = _make_svc()
        alice_session = svc._manager.create_session("Alice's problem", owner_id=_USER_ID)
        client, mock = self._client_with_svc(svc, extra_creds="bob_key:bob_sec:bob")
        try:
            mock.start()
            path = f"/api/troubleshoot/{alice_session.session_id}/respond"
            bob_sig = compute_hmac_signature("bob_sec", "POST", path)
            r = client.post(path, json={"response": "test"},
                            headers={"Authorization": f"ApiKey bob_key:{bob_sig}"})
        finally:
            mock.stop()
            app.dependency_overrides.clear()
        assert r.status_code == 404

    def test_client_cannot_supply_owner_id_in_body(self):
        """owner_id is not accepted in POST /start body — field removed in Phase 16."""
        svc = _make_svc()
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch(auth_enabled=True):
            r = TestClient(app).post(
                "/api/troubleshoot/start",
                # owner_id supplied in body — must be ignored or rejected
                json={"problem": "test", "owner_id": "spoofed_user"},
                headers=_hmac(_KEY_ID, "/api/troubleshoot/start"),
            )
        app.dependency_overrides.clear()
        if r.status_code == 200:
            # If accepted, owner must be the principal, NOT spoofed_user
            session_id = r.json()["session_id"]
            svc2 = svc  # same service
            session = svc2._manager.get_session(session_id, owner_id=_USER_ID)
            assert session.owner_id == _USER_ID
            assert session.owner_id != "spoofed_user"

    def test_session_list_only_shows_owners_sessions(self):
        svc = _make_svc()
        # Create sessions for two users directly
        svc._manager.create_session("Alice's", owner_id=_USER_ID)
        svc._manager.create_session("Bob's", owner_id="bob")
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch(auth_enabled=True):
            r = TestClient(app).get(
                "/api/troubleshoot/",
                headers=_hmac(_KEY_ID, "/api/troubleshoot/"),
            )
        app.dependency_overrides.clear()
        # Alice only sees her own session
        items = r.json()["items"]
        assert all(item["owner_id"] == _USER_ID for item in items)
        assert not any(item["owner_id"] == "bob" for item in items)


def _hmac(key_id: str, path: str, method: str = "GET") -> dict[str, str]:
    """Helper used in ownership tests only."""
    sig = compute_hmac_signature(_SECRET, method, path)
    return {"Authorization": f"ApiKey {key_id}:{sig}"}


# ===========================================================================
# C. Diagnostic security
# ===========================================================================

class TestDiagnosticSecurity:

    def test_unknown_diagnostic_id_rejected(self):
        svc = _make_svc()
        session = svc._manager.create_session("test")
        svc._manager.update_session(session.session_id, proposed_diagnostic_id="network_status")
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch():
            r = TestClient(app).post(
                f"/api/troubleshoot/{session.session_id}/diagnostic",
                json={"diagnostic_id": "unknown_arbitrary_diagnostic_xyz"},
            )
        app.dependency_overrides.clear()
        assert r.status_code == 409

    def test_unproposed_diagnostic_rejected(self):
        """Client cannot execute a diagnostic that was not proposed by the agent."""
        svc = _make_svc()
        session = svc._manager.create_session("test")
        # NO proposed_diagnostic_id set
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch():
            r = TestClient(app).post(
                f"/api/troubleshoot/{session.session_id}/diagnostic",
                json={"diagnostic_id": "network_status"},
            )
        app.dependency_overrides.clear()
        assert r.status_code == 409

    def test_diagnostic_proposal_consumed_after_execution(self):
        """proposed_diagnostic_id is cleared after execution."""
        svc = _make_svc()
        session = svc._manager.create_session("test")
        svc._manager.update_session(session.session_id, proposed_diagnostic_id="network_status")
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch():
            client = TestClient(app)
            # First execution succeeds
            r1 = client.post(
                f"/api/troubleshoot/{session.session_id}/diagnostic",
                json={"diagnostic_id": "network_status"},
            )
            assert r1.status_code == 200
            # Second execution rejected (proposal consumed)
            r2 = client.post(
                f"/api/troubleshoot/{session.session_id}/diagnostic",
                json={"diagnostic_id": "network_status"},
            )
            assert r2.status_code == 409
        app.dependency_overrides.clear()


# ===========================================================================
# D. Fix security
# ===========================================================================

class TestFixSecurity:

    def test_unknown_fix_id_rejected(self):
        svc = _make_svc()
        session = svc._manager.create_session("test")
        fix = ProposedFix(fix_id="flush_dns_cache", name="Flush", description="Flush.",
                          risk_level="low", requires_confirmation=True)
        svc._manager.update_session(session.session_id, proposed_fix=fix)
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch():
            r = TestClient(app).post(
                f"/api/troubleshoot/{session.session_id}/fix/approve",
                json={"fix_id": "arbitrary_unknown_fix_xyz", "confirmed": True},
            )
        app.dependency_overrides.clear()
        assert r.status_code == 409

    def test_unmatched_fix_approval_rejected(self):
        """Approving a different fix_id than proposed must fail."""
        svc = _make_svc()
        session = svc._manager.create_session("test")
        fix = ProposedFix(fix_id="flush_dns_cache", name="Flush", description="Flush.",
                          risk_level="low", requires_confirmation=True)
        svc._manager.update_session(session.session_id, proposed_fix=fix)
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch():
            r = TestClient(app).post(
                f"/api/troubleshoot/{session.session_id}/fix/approve",
                json={"fix_id": "network_connectivity_test", "confirmed": True},
            )
        app.dependency_overrides.clear()
        assert r.status_code == 409

    def test_no_proposed_fix_rejected(self):
        """Attempting approval when no fix is proposed must fail."""
        svc = _make_svc()
        session = svc._manager.create_session("test")
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch():
            r = TestClient(app).post(
                f"/api/troubleshoot/{session.session_id}/fix/approve",
                json={"fix_id": "flush_dns_cache", "confirmed": True},
            )
        app.dependency_overrides.clear()
        assert r.status_code == 409

    def test_fix_requires_explicit_confirmation(self):
        """flush_dns_cache requires_confirmation=True — confirmed=False must not execute."""
        svc = _make_svc()
        session = svc._manager.create_session("test")
        fix = ProposedFix(fix_id="flush_dns_cache", name="Flush", description="Flush.",
                          risk_level="low", requires_confirmation=True)
        svc._manager.update_session(session.session_id, proposed_fix=fix)
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch():
            r = TestClient(app).post(
                f"/api/troubleshoot/{session.session_id}/fix/approve",
                json={"fix_id": "flush_dns_cache", "confirmed": False},
            )
        app.dependency_overrides.clear()
        # Must return a response (not crash), and the fix result must not be "success"
        body = r.json()
        if r.status_code == 200:
            assert body.get("execution_status") != "success"


# ===========================================================================
# E. Vision / media security
# ===========================================================================

class TestVisionMediaSecurity:

    def test_malformed_image_rejected(self):
        svc = _make_svc()
        session = svc._manager.create_session("test")
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch():
            r = TestClient(app).post(
                f"/api/troubleshoot/{session.session_id}/image",
                files={"file": ("x.txt", b"not an image", "text/plain")},
            )
        app.dependency_overrides.clear()
        assert r.status_code == 400

    def test_oversized_image_rejected(self):
        from app.services.media.service import ImageAnalysisService
        # Use a service with max 4 bytes so any real image triggers 413
        tiny_img_svc = ImageAnalysisService(_FakeAnalyzer(), max_size=4,
                                            supported_types=("image/png",))
        svc = _make_svc()
        session = svc._manager.create_session("test")
        # Set the svc's image service to the tiny one too
        svc._image_analysis_service = tiny_img_svc
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_image_analysis_service] = lambda: tiny_img_svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch():
            r = TestClient(app).post(
                f"/api/troubleshoot/{session.session_id}/image",
                files={"file": ("x.png", b"12345678", "image/png")},
            )
        app.dependency_overrides.clear()
        assert r.status_code in (400, 413)

    def test_raw_image_bytes_not_in_session(self):
        """After image upload, raw bytes must not appear in session state."""
        svc = _make_svc()
        session = svc._manager.create_session("test")
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch():
            TestClient(app).post(
                f"/api/troubleshoot/{session.session_id}/image",
                files={"file": ("screen.png", JPEG_MAGIC, "image/jpeg")},
            )
        app.dependency_overrides.clear()
        updated = svc._manager.get_session(session.session_id)
        session_json = updated.model_dump_json()
        assert "\xff\xd8" not in session_json
        assert "image_bytes" not in session_json

    def test_vision_analyzer_has_no_os_execution_capability(self):
        """ImageAnalysisService.analyze() cannot reach subprocess or os.system."""
        import inspect
        import app.services.media.service as media_module
        src = inspect.getsource(media_module)
        assert "subprocess" not in src
        assert "os.system" not in src
        assert "shell=True" not in src


# ===========================================================================
# F. Screen sharing security
# ===========================================================================

class TestScreenSharingSecurity:

    def _ws_client(self, svc, analyzer=None, auth_enabled=False, frame_rate=100):
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        if analyzer:
            from app.services.media.service import ImageAnalysisService
            app.dependency_overrides[get_image_analysis_service] = lambda: ImageAnalysisService(
                analyzer, max_size=1024*1024, supported_types=("image/png", "image/jpeg", "image/webp")
            )
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        mock = patch("app.config.settings", **{
            "auth_enabled": auth_enabled,
            "auth_provider": "hmac",
            "auth_api_keys": _CREDS,
            "rate_limit_enabled": False,
            "troubleshoot_rate_limit": 120,
            "rate_limit_window_seconds": 60,
            "screen_stream_enabled": True,
            "screen_frame_max_size": 1024*1024,
            "screen_frame_rate": frame_rate,
            "screen_frame_window_seconds": 1,
            "session_expiry_minutes": 0,
        })
        return TestClient(app), mock

    def test_auth_required_for_ws(self):
        svc = _make_svc()
        session = svc._manager.create_session("test", owner_id=_USER_ID)
        client, mock = self._ws_client(svc, auth_enabled=True)
        try:
            mock.start()
            with pytest.raises(Exception):
                with client.websocket_connect(
                    f"/api/troubleshoot/{session.session_id}/stream"
                ) as ws:
                    ws.receive_text()
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_cross_user_ws_access_prevented_at_session_level(self):
        """Session ownership enforcement prevents cross-user WebSocket access at the service layer."""
        # Verify directly at the service layer that the ownership check fires
        from app.services.troubleshooter.manager import SessionNotFoundError
        svc = _make_svc()
        bob_session = svc._manager.create_session("Bob's", owner_id="bob")

        # alice (None principal) cannot see bob's session
        with pytest.raises(SessionNotFoundError):
            svc.get_session(bob_session.session_id, owner_id="alice")

        # Bob can see his own session
        restored = svc.get_session(bob_session.session_id, owner_id="bob")
        assert restored.session_id == bob_session.session_id

    def test_invalid_frames_rejected_connection_stays_open(self):
        svc = _make_svc()
        session = svc._manager.create_session("test")
        fresh_limiter = InMemoryRateLimiter()
        app.dependency_overrides[get_rate_limiter] = lambda: fresh_limiter
        client, mock = self._ws_client(svc, analyzer=_FakeAnalyzer())
        try:
            mock.start()
            with client.websocket_connect(
                f"/api/troubleshoot/{session.session_id}/stream"
            ) as ws:
                ws.send_bytes(b"GIF89a" + b"\x00" * 30)  # unsupported
                msg = json.loads(ws.receive_text())
                assert msg["type"] == "error"
                assert msg["error"] == "invalid_frame"
                # Connection stays open — send a valid frame
                ws.send_bytes(JPEG_MAGIC)
                msg2 = json.loads(ws.receive_text())
                assert msg2["type"] == "analysis"
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_oversized_frame_rejected(self):
        svc = _make_svc()
        session = svc._manager.create_session("test")
        client, mock = self._ws_client(svc)
        try:
            mock.start()
            # Use a fresh settings patch with very small max size
            with patch("app.config.settings") as s2:
                s2.auth_enabled = False
                s2.screen_stream_enabled = True
                s2.screen_frame_max_size = 10
                s2.screen_frame_rate = 100
                s2.screen_frame_window_seconds = 1
                s2.session_expiry_minutes = 0
                s2.rate_limit_enabled = False
                s2.troubleshoot_rate_limit = 120
                s2.rate_limit_window_seconds = 60
                with client.websocket_connect(
                    f"/api/troubleshoot/{session.session_id}/stream"
                ) as ws:
                    ws.send_bytes(JPEG_MAGIC)  # > 10 bytes
                    msg = json.loads(ws.receive_text())
                    assert msg["type"] == "error"
                    assert msg["error"] == "invalid_frame"
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_throttled_frame_does_not_invoke_analyzer(self):
        svc = _make_svc()
        session = svc._manager.create_session("test")
        analyzer = _FakeAnalyzer()
        fresh_limiter = InMemoryRateLimiter()
        app.dependency_overrides[get_rate_limiter] = lambda: fresh_limiter
        client, mock = self._ws_client(svc, analyzer=analyzer, frame_rate=1)
        try:
            mock.start()
            with client.websocket_connect(
                f"/api/troubleshoot/{session.session_id}/stream"
            ) as ws:
                ws.send_bytes(JPEG_MAGIC)
                json.loads(ws.receive_text())  # first frame ok
                calls_after_first = len(analyzer.calls)
                ws.send_bytes(JPEG_MAGIC)  # throttled
                msg = json.loads(ws.receive_text())
                assert msg["error"] == "rate_limit_exceeded"
                assert len(analyzer.calls) == calls_after_first
        finally:
            mock.stop()
            app.dependency_overrides.clear()

    def test_raw_frame_not_in_session_after_stream(self):
        svc = _make_svc()
        session = svc._manager.create_session("test")
        client, mock = self._ws_client(svc)
        try:
            mock.start()
            with client.websocket_connect(
                f"/api/troubleshoot/{session.session_id}/stream"
            ) as ws:
                ws.send_bytes(JPEG_MAGIC)
                json.loads(ws.receive_text())
        finally:
            mock.stop()
            app.dependency_overrides.clear()
        updated = svc._manager.get_session(session.session_id)
        session_json = updated.model_dump_json()
        assert "\xff\xd8" not in session_json

    def test_stream_handler_has_no_subprocess_import(self):
        import inspect
        import app.api.routes.stream as stream_mod
        src = inspect.getsource(stream_mod)
        assert "subprocess" not in src
        assert "os.system" not in src
        assert "shell=True" not in src


# ===========================================================================
# G. Device collection security
# ===========================================================================

class TestDeviceCollectionSecurity:

    def test_device_profile_never_includes_credentials(self):
        """DeviceProfile must not contain passwords, tokens, or shell commands."""
        svc = _make_svc()
        session = svc._manager.create_session("test")
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch():
            r = TestClient(app).post(f"/api/troubleshoot/{session.session_id}/device")
        app.dependency_overrides.clear()
        assert r.status_code == 200
        profile_str = json.dumps(r.json().get("device_profile", {}))
        forbidden_words = ["password", "token", "secret", "credential", "api_key",
                           "mac_address", "serial", "product_key"]
        for word in forbidden_words:
            assert word not in profile_str.lower()

    def test_device_collection_does_not_execute_commands(self):
        """Device collection must not use subprocess or shell commands."""
        import inspect
        import app.services.device.windows.collector as collector_mod
        src = inspect.getsource(collector_mod)
        assert "subprocess" not in src
        assert "shell=True" not in src
        assert "os.system" not in src


# ===========================================================================
# H. LLM / RAG boundary
# ===========================================================================

class TestLLMRAGBoundary:

    def test_llm_cannot_execute_unknown_diagnostic(self):
        """If the LLM proposes an unknown diagnostic_id, the request must fail."""
        class _BadLLM:
            def respond(self, msg, context=None, instructions=None):
                return json.dumps({
                    "status": "needs_diagnostic",
                    "diagnostic_id": "rm_rf_slash",  # malicious unknown ID
                    "step": {"step_id": "s", "description": "desc"},
                })

        svc = _make_svc(llm=_BadLLM())
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch():
            client = TestClient(app)
            r_start = client.post("/api/troubleshoot/start", json={"problem": "test"})
            assert r_start.status_code == 200
            session_id = r_start.json()["session_id"]
            # The agent would have set proposed_diagnostic_id = "rm_rf_slash"
            # Now try to execute it
            r = client.post(
                f"/api/troubleshoot/{session_id}/diagnostic",
                json={"diagnostic_id": "rm_rf_slash"},
            )
        app.dependency_overrides.clear()
        assert r.status_code == 409  # rejected because not in registry

    def test_llm_cannot_execute_unknown_fix(self):
        """If the LLM proposes an unknown fix_id, approval must fail."""
        svc = _make_svc()
        session = svc._manager.create_session("test")
        # Manually set a malicious unknown proposed fix
        from app.services.troubleshooter.models import ProposedFix
        evil_fix = ProposedFix(fix_id="rm_rf_slash", name="Evil", description="Evil.",
                               risk_level="high", requires_confirmation=False)
        svc._manager.update_session(session.session_id, proposed_fix=evil_fix)
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch():
            r = TestClient(app).post(
                f"/api/troubleshoot/{session.session_id}/fix/approve",
                json={"fix_id": "rm_rf_slash", "confirmed": True},
            )
        app.dependency_overrides.clear()
        assert r.status_code == 409

    def test_rag_is_reference_context_only(self):
        """RAG retrieval result must be read-only context — not executable."""
        from app.services.rag.retriever import Retriever
        import inspect
        src = inspect.getsource(Retriever)
        assert "subprocess" not in src
        assert "exec(" not in src
        assert "eval(" not in src


# ===========================================================================
# I. Failure safety
# ===========================================================================

class TestFailureSafety:

    def test_diagnostic_failure_does_not_resolve_session(self):
        """A failed/unavailable diagnostic must not put the session in resolved state."""
        svc = _make_svc()
        session = svc._manager.create_session("test")
        svc._manager.update_session(session.session_id, proposed_diagnostic_id="network_status")
        # Execute diagnostic (platform-independent, may fail or succeed — either is fine)
        try:
            svc.request_diagnostic(session.session_id, "network_status")
        except Exception:
            pass
        updated = svc._manager.get_session(session.session_id)
        assert updated.status != "resolved", "Failed diagnostic must not resolve the session"

    def test_fix_failure_does_not_resolve_session(self):
        """A fix that fails verification must not put the session in resolved state."""
        # Use a fix registry where the fix always fails verification
        fix_registry = FixRegistry()
        fix = Fix(fix_id="test_fail_fix", name="Failing Fix", description="Always fails.",
                  category="network", risk_level="none", requires_confirmation=False,
                  supported_platform="Windows", verification_method="none")
        fix_registry.register_fix(
            fix,
            action=lambda: ActionOutcome("Done.", {}),
            verification=lambda: False,  # always fails
        )
        from app.services.fixes.executor import FixExecutor
        from app.services.troubleshooter.service import TroubleshootingService
        from app.services.troubleshooter.agent import TroubleshootingAgent
        diag_reg = create_diag_registry()
        mgr = TroubleshooterSessionManager()
        agent = TroubleshootingAgent(_FakeRetriever(), _FakeLLM(),
                                     fix_registry=fix_registry, diagnostic_registry=diag_reg)
        svc = TroubleshootingService(
            manager=mgr, agent=agent,
            fix_registry=fix_registry,
            fix_executor=FixExecutor(fix_registry, platform_detector=lambda: True),
            diagnostic_registry=diag_reg,
            diagnostic_executor=DiagnosticExecutor(diag_reg, platform_detector=lambda: True),
        )
        session = mgr.create_session("test")
        proposed = ProposedFix(fix_id="test_fail_fix", name="Failing Fix",
                               description="Always fails.", risk_level="none",
                               requires_confirmation=False)
        mgr.update_session(session.session_id, proposed_fix=proposed)
        svc.approve_fix(session.session_id, "test_fail_fix", confirmed=True)
        updated = mgr.get_session(session.session_id)
        # verification=False means fix failed → session NOT resolved
        assert updated.status != "resolved"

    def test_vision_failure_returns_safe_error(self):
        from app.services.llm.exceptions import LLMProviderError
        svc = _make_svc()
        session = svc._manager.create_session("test")
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        from app.services.media.service import ImageAnalysisService

        class _FailingAnalyzer:
            def analyze(self, img, mime):
                raise LLMProviderError("secret_key_internal")

        failing = ImageAnalysisService(
            _FailingAnalyzer(),
            max_size=1024*1024, supported_types=("image/png", "image/jpeg")
        )
        # Also patch svc's image service so both code paths fail
        svc._image_analysis_service = failing
        app.dependency_overrides[get_image_analysis_service] = lambda: failing
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch():
            r = TestClient(app).post(
                f"/api/troubleshoot/{session.session_id}/image",
                files={"file": ("x.png", JPEG_MAGIC, "image/jpeg")},
            )
        app.dependency_overrides.clear()
        assert r.status_code == 502
        assert "secret_key_internal" not in r.text
        assert "Traceback" not in r.text


# ===========================================================================
# J. Rate limiting security
# ===========================================================================

class TestRateLimitingSecurity:

    def test_429_does_not_invoke_llm(self):
        llm = _BlockingLLM()
        svc = _make_svc(llm=llm)
        fresh_limiter = InMemoryRateLimiter()
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: fresh_limiter
        with _patch(rate_limit_enabled=True, troubleshoot_rate_limit=1):
            client = TestClient(app)
            # Exhaust the limit — first call uses FakeLLM not BlockingLLM
            svc2 = _make_svc()
            app.dependency_overrides[get_troubleshooting_service] = lambda: svc2
            client.post("/api/troubleshoot/start", json={"problem": "first"})
            # Now exhaust: use blocking LLM service
            app.dependency_overrides[get_troubleshooting_service] = lambda: svc
            r = client.post("/api/troubleshoot/start", json={"problem": "second"})
        app.dependency_overrides.clear()
        assert r.status_code == 429  # BlockingLLM was not called (would raise AssertionError)

    def test_429_body_safe(self):
        svc = _make_svc()
        fresh_limiter = InMemoryRateLimiter()
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: fresh_limiter
        with _patch(rate_limit_enabled=True, troubleshoot_rate_limit=1):
            client = TestClient(app)
            client.post("/api/troubleshoot/start", json={"problem": "first"})
            r = client.post("/api/troubleshoot/start", json={"problem": "second"})
        app.dependency_overrides.clear()
        assert r.status_code == 429
        body = r.json()
        assert "error" in body
        assert body["error"] == "rate_limit_exceeded"
        assert "Traceback" not in r.text
        assert "retry-after" in {h.lower() for h in r.headers}


# ===========================================================================
# K. Error response safety
# ===========================================================================

class TestErrorResponseSafety:

    def test_no_stacktrace_in_404(self):
        svc = _make_svc()
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch():
            r = TestClient(app).get("/api/troubleshoot/nonexistent_session_id_xyz")
        app.dependency_overrides.clear()
        assert "Traceback" not in r.text
        assert "File \"" not in r.text

    def test_no_stacktrace_in_401(self):
        svc = _make_svc()
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch(auth_enabled=True):
            r = TestClient(app).post("/api/troubleshoot/start", json={"problem": "test"})
        app.dependency_overrides.clear()
        assert "Traceback" not in r.text

    def test_no_api_key_in_error_body(self):
        svc = _make_svc()
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch(auth_enabled=True):
            r = TestClient(app).post(
                "/api/troubleshoot/start",
                json={"problem": "test"},
                headers={"Authorization": f"ApiKey {_KEY_ID}:badsig"},
            )
        app.dependency_overrides.clear()
        assert _SECRET not in r.text

    def test_all_errors_have_error_field(self):
        """Every error response must have an 'error' field."""
        svc = _make_svc()
        session = svc._manager.create_session("test")
        svc._manager.close_session(session.session_id, status="resolved")
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _patch():
            client = TestClient(app)
            cases = [
                client.get("/api/troubleshoot/nonexistent"),      # 404
                client.post(f"/api/troubleshoot/{session.session_id}/cancel"),  # 409
                client.post("/api/troubleshoot/start", json={"problem": "   "}),  # 422
            ]
        app.dependency_overrides.clear()
        for r in cases:
            assert r.status_code >= 400
            body = r.json()
            assert "error" in body, f"Missing 'error' field in response for status {r.status_code}: {body}"
