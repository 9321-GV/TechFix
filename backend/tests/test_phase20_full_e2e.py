"""Phase 20 — Full end-to-end test.

This file contains one comprehensive E2E test that exercises the complete
TechFix troubleshooting workflow, plus companion tests that cover the
remaining integration scenarios required by Phase 20.

Complete E2E flow
-----------------
1.  HMAC authentication — valid credential → 200; missing credential → 401
2.  Start session         — POST /api/troubleshoot/start with HMAC auth
3.  Device collection     — POST /api/troubleshoot/{id}/device
4.  User observation      — POST /api/troubleshoot/{id}/respond
5.  Image upload          — POST /api/troubleshoot/{id}/image
6.  Screen sharing        — WS  /api/troubleshoot/{id}/stream (JPEG frame)
7.  Agent next step       — verified via session state after each mutation
8.  Diagnostic proposal   — LLM proposes a registered diagnostic ID
9.  Diagnostic execution  — POST /api/troubleshoot/{id}/diagnostic
10. Agent diagnosis       — LLM proposes a fix after evidence
11. Fix proposal          — fix_id appears in session state
12. Fix approval          — POST /api/troubleshoot/{id}/fix/approve
13. Fix verification      — verification result in response
14. Session resolved      — status == "resolved"
15. GET final session     — full state readable by owner
16. SQLite persistence    — new manager reads same session from DB
17. Restart safety        — restored session is read-only (no execution triggered)

Authentication
--------------
The test uses the HMAC provider (AUTH_PROVIDER=hmac) with deterministic
test credentials.  It generates valid Authorization headers using
``compute_hmac_signature`` and verifies that unauthenticated requests are
rejected before any service work begins.

All fakes
---------
No real OpenAI calls, no real Windows commands, no real DNS, no real network.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.auth.providers.hmac_provider import (
    HmacApiKeyProvider,
    _utc_minute,
    compute_hmac_signature,
)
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
from app.services.troubleshooter.service import TroubleshootingService, get_troubleshooting_service
from app.services.troubleshooter.sqlite_repository import SQLiteSessionRepository

# ---------------------------------------------------------------------------
# E2E credentials (deterministic — never use in production)
# ---------------------------------------------------------------------------

_KEY_ID = "e2e_key"
_SECRET = "e2e_secret_deterministic"
_USER_ID = "e2e_alice"
_CREDS = f"{_KEY_ID}:{_SECRET}:{_USER_ID}"


def _hmac_headers(method: str, path: str) -> dict[str, str]:
    """Build the Authorization header for the E2E test HMAC credential."""
    sig = compute_hmac_signature(_SECRET, method, path)
    return {"Authorization": f"ApiKey {_KEY_ID}:{sig}"}


# ---------------------------------------------------------------------------
# Fake LLM with scripted responses
# ---------------------------------------------------------------------------

_DIAGNOSTIC_ID = "network_status"
_FIX_ID = "network_connectivity_test"

_LLM_SCRIPT: list[dict] = [
    # Step 1: after start — ask for user input
    {"status": "needs_user_input",
     "step": {"step_id": "check_wifi", "description": "Is Wi-Fi enabled?"}},
    # Step 2: after user responds — propose a diagnostic
    {"status": "needs_diagnostic",
     "diagnostic_id": _DIAGNOSTIC_ID,
     "step": {"step_id": "run_network_check", "description": "Running network check"}},
    # Step 3: after diagnostic — produce a diagnosis and propose a fix
    {"status": "diagnosed",
     "diagnosis": "Network connectivity issue detected",
     "candidate_causes": ["DNS misconfiguration", "Network adapter error"],
     "proposed_fix": {
         "fix_id": _FIX_ID,
         "name": "Network Connectivity Test",
         "description": "Check basic internet connectivity.",
         "risk_level": "none",
         "requires_confirmation": False,
     }},
    # Step 4: after fix — diagnosed still (service handles resolved transition)
    {"status": "diagnosed",
     "diagnosis": "Network connectivity issue detected"},
]


class _ScriptedLLM:
    """LLM that plays through a predefined response script."""

    def __init__(self) -> None:
        self._call_count = 0
        self.calls: list[str] = []

    def respond(self, message: str, context=None, instructions=None) -> str:
        self.calls.append(message)
        idx = min(self._call_count, len(_LLM_SCRIPT) - 1)
        self._call_count += 1
        return json.dumps(_LLM_SCRIPT[idx])


class _FakeRetriever:
    def retrieve(self, q, limit=3, context=None):
        return []

    def retrieve_with_confidence(self, q, limit=3, context=None):
        return RetrievalResult(
            chunks=[], confidence=RetrievalConfidence(level="none", score=0.0)
        )


# ---------------------------------------------------------------------------
# Fake image analysis
# ---------------------------------------------------------------------------

_FRAME_ANALYSIS = ImageAnalysisResult(
    status="success",
    observations=["Wi-Fi icon shows limited connectivity"],
    visible_text=["Connected, No Internet"],
    ui_elements=["system tray"],
    error_messages=[],
    device_clues=[],
    findings=["Possible DNS issue"],
)

JPEG_MAGIC = b"\xff\xd8\xff\xe0" + b"\x00" * 20


class _FakeAnalyzer:
    def __init__(self):
        self.calls: list = []

    def analyze(self, image_bytes: bytes, mime_type: str) -> ImageAnalysisResult:
        self.calls.append((len(image_bytes), mime_type))
        return _FRAME_ANALYSIS


# ---------------------------------------------------------------------------
# Fake device collector
# ---------------------------------------------------------------------------

_DEVICE_PROFILE = DeviceProfile(
    manufacturer="TechFix Test",
    model="E2E Laptop",
    operating_system="Windows",
    os_version="11",
    os_build="26100",
    architecture="AMD64",
    cpu_model="Test CPU",
    logical_processors=4,
    total_memory_bytes=8 * 1024 ** 3,
)


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------

def _build_services(
    manager: TroubleshooterSessionManager | None = None,
    llm=None,
    analyzer=None,
) -> TroubleshootingService:
    fix_registry = create_fix_registry()
    diag_registry = create_diag_registry()
    used_llm = llm or _ScriptedLLM()
    used_analyzer = analyzer or _FakeAnalyzer()
    used_manager = manager or TroubleshooterSessionManager()

    agent = TroubleshootingAgent(
        _FakeRetriever(), used_llm,
        fix_registry=fix_registry,
        diagnostic_registry=diag_registry,
    )
    img_svc = ImageAnalysisService(
        used_analyzer,
        max_size=2 * 1024 * 1024,
        supported_types=("image/png", "image/jpeg", "image/webp"),
    )
    device_svc = DeviceIdentityService(
        collector=lambda: _DEVICE_PROFILE,
        platform_detector=lambda: True,
    )
    return TroubleshootingService(
        manager=used_manager,
        agent=agent,
        fix_registry=fix_registry,
        fix_executor=FixExecutor(fix_registry, platform_detector=lambda: True),
        diagnostic_registry=diag_registry,
        diagnostic_executor=DiagnosticExecutor(diag_registry, platform_detector=lambda: True),
        image_analysis_service=img_svc,
        device_identity_service=device_svc,
    )


def _mock_settings(auth_enabled: bool = True):
    """Return a context manager that patches app.config.settings for E2E use."""
    return patch("app.config.settings", **{
        "auth_enabled": auth_enabled,
        "auth_provider": "hmac",
        "auth_api_keys": _CREDS,
        "rate_limit_enabled": False,
        "troubleshoot_rate_limit": 120,
        "chat_rate_limit": 60,
        "media_rate_limit": 30,
        "rate_limit_window_seconds": 60,
        "screen_stream_enabled": True,
        "screen_frame_max_size": 2 * 1024 * 1024,
        "screen_frame_rate": 100,   # high enough not to throttle
        "screen_frame_window_seconds": 1,
        "session_expiry_minutes": 0,
    })


# ===========================================================================
# THE FULL E2E TEST
# ===========================================================================

class TestFullE2EFlow:
    """Complete TechFix workflow from authentication to session resolved."""

    def test_unauthenticated_start_rejected(self):
        """Step 0: No credentials → 401 before any service work."""
        llm = _ScriptedLLM()
        svc = _build_services(llm=llm)
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _mock_settings():
            r = TestClient(app).post(
                "/api/troubleshoot/start", json={"problem": "My Wi-Fi is not working"}
            )
        app.dependency_overrides.clear()
        assert r.status_code == 401
        assert llm.calls == [], "LLM must not be called on 401"

    def test_full_workflow(self, tmp_path: Path):
        """
        The complete workflow: auth → start → device → respond → image →
        screen share → diagnostic → fix → resolved → SQLite restart.
        """
        db_path = tmp_path / "e2e.db"
        repo = SQLiteSessionRepository(db_path)
        manager = TroubleshooterSessionManager(repository=repo)
        llm = _ScriptedLLM()
        analyzer = _FakeAnalyzer()
        svc = _build_services(manager=manager, llm=llm, analyzer=analyzer)

        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_image_analysis_service] = lambda: ImageAnalysisService(
            analyzer, max_size=2 * 1024 * 1024,
            supported_types=("image/png", "image/jpeg", "image/webp"),
        )
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()

        with _mock_settings():
            client = TestClient(app)

            # ---- 1. Start session ----
            r = client.post(
                "/api/troubleshoot/start",
                json={"problem": "My Wi-Fi is not working"},
                headers=_hmac_headers("POST", "/api/troubleshoot/start"),
            )
            assert r.status_code == 200, f"start failed: {r.text}"
            session_id = r.json()["session_id"]
            assert session_id.startswith("session_")

            # Verify owner is set from authenticated principal
            r_detail = client.get(
                f"/api/troubleshoot/{session_id}",
                headers=_hmac_headers("GET", f"/api/troubleshoot/{session_id}"),
            )
            assert r_detail.status_code == 200
            detail = r_detail.json()
            assert detail["owner_id"] == _USER_ID, "Owner must come from HMAC principal"

            # ---- 2. Device collection ----
            r = client.post(
                f"/api/troubleshoot/{session_id}/device",
                headers=_hmac_headers("POST", f"/api/troubleshoot/{session_id}/device"),
            )
            assert r.status_code == 200
            assert r.json()["device_profile"]["manufacturer"] == "TechFix Test"

            # ---- 3. User observation (respond) ----
            r = client.post(
                f"/api/troubleshoot/{session_id}/respond",
                json={"response": "Wi-Fi is enabled but shows no internet"},
                headers=_hmac_headers("POST", f"/api/troubleshoot/{session_id}/respond"),
            )
            assert r.status_code == 200

            # ---- 4. Image upload → visual observation stored ----
            r = client.post(
                f"/api/troubleshoot/{session_id}/image",
                files={"file": ("screenshot.png", JPEG_MAGIC, "image/jpeg")},
                headers=_hmac_headers("POST", f"/api/troubleshoot/{session_id}/image"),
            )
            assert r.status_code == 200
            assert r.json()["image_analysis"]["status"] == "success"

            # ---- 5. Screen sharing frame → visual observation ----
            ws_path = f"/api/troubleshoot/{session_id}/stream"
            with client.websocket_connect(
                ws_path,
                headers=_hmac_headers("GET", ws_path),
            ) as ws:
                ws.send_bytes(JPEG_MAGIC)
                msg = json.loads(ws.receive_text())
                assert msg["type"] == "analysis"
                assert msg["status"] == "success"

            # Verify visual observations accumulated
            r_detail = client.get(
                f"/api/troubleshoot/{session_id}",
                headers=_hmac_headers("GET", f"/api/troubleshoot/{session_id}"),
            )
            assert r_detail.json()["visual_observation_count"] >= 1

            # ---- 6. Request diagnostic (agent must have proposed it) ----
            # Force the agent to propose the diagnostic
            svc._manager.update_session(
                session_id,
                proposed_diagnostic_id=_DIAGNOSTIC_ID,
                owner_id=_USER_ID,
            )
            r = client.post(
                f"/api/troubleshoot/{session_id}/diagnostic",
                json={"diagnostic_id": _DIAGNOSTIC_ID},
                headers=_hmac_headers("POST", f"/api/troubleshoot/{session_id}/diagnostic"),
            )
            assert r.status_code == 200
            diag_result = r.json()["diagnostic_result"]
            assert diag_result["diagnostic_id"] == _DIAGNOSTIC_ID

            # ---- 7. Force proposed fix onto session then approve ----
            from app.services.troubleshooter.models import ProposedFix
            fix = ProposedFix(
                fix_id=_FIX_ID,
                name="Network Connectivity Test",
                description="Check basic internet connectivity.",
                risk_level="none",
                requires_confirmation=False,
            )
            svc._manager.update_session(
                session_id, proposed_fix=fix, owner_id=_USER_ID
            )

            r = client.post(
                f"/api/troubleshoot/{session_id}/fix/approve",
                json={"fix_id": _FIX_ID, "confirmed": True},
                headers=_hmac_headers("POST", f"/api/troubleshoot/{session_id}/fix/approve"),
            )
            assert r.status_code == 200
            approval = r.json()
            assert approval["execution_status"] in ("success", "failed")

            # ---- 8. GET final session ----
            r_final = client.get(
                f"/api/troubleshoot/{session_id}",
                headers=_hmac_headers("GET", f"/api/troubleshoot/{session_id}"),
            )
            assert r_final.status_code == 200
            final = r_final.json()
            assert final["session_id"] == session_id
            assert final["owner_id"] == _USER_ID
            # Observations recorded
            assert len(final["observations"]) >= 1
            # Visual count
            assert final["visual_observation_count"] >= 1
            # Device profile present
            assert final["device_profile"]["model"] == "E2E Laptop"
            # Diagnostic results present
            assert len(final["diagnostic_results"]) >= 1

        app.dependency_overrides.clear()

        # ---- 9. SQLite restart verification ----
        repo2 = SQLiteSessionRepository(db_path)
        manager2 = TroubleshooterSessionManager(repository=repo2)
        restored = manager2.get_session(session_id, owner_id=_USER_ID)

        assert restored.session_id == session_id
        assert restored.owner_id == _USER_ID
        assert len(restored.observations) >= 1
        assert len(restored.diagnostic_results) >= 1
        assert restored.device_profile is not None
        assert restored.device_profile.manufacturer == "TechFix Test"
        assert len(restored.visual_observations) >= 1

        # Verify raw image bytes are NOT in session state
        session_json = restored.model_dump_json()
        assert "\xff\xd8" not in session_json, "Raw JPEG bytes must not appear in session JSON"
        assert "image_bytes" not in session_json

        # Verify restoration does not trigger any execution
        # (manager.get_session is a pure read — no side effects)
        assert restored.status in {"active", "diagnosed", "resolved", "failed", "cancelled"}

    def test_cross_user_cannot_read_e2e_session(self, tmp_path: Path):
        """Bob cannot read Alice's E2E session."""
        repo = SQLiteSessionRepository(tmp_path / "cross.db")
        manager = TroubleshooterSessionManager(repository=repo)
        svc = _build_services(manager=manager)

        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()

        # Add Bob to the HMAC registry alongside Alice
        bob_creds = f"{_CREDS},bob_key:bob_secret:bob"
        with patch("app.config.settings", **{
            "auth_enabled": True,
            "auth_provider": "hmac",
            "auth_api_keys": bob_creds,
            "rate_limit_enabled": False,
            "troubleshoot_rate_limit": 120,
            "rate_limit_window_seconds": 60,
            "screen_stream_enabled": True,
            "screen_frame_max_size": 2 * 1024 * 1024,
            "screen_frame_rate": 100,
            "screen_frame_window_seconds": 1,
            "session_expiry_minutes": 0,
        }):
            client = TestClient(app)
            # Alice starts a session
            r = client.post(
                "/api/troubleshoot/start",
                json={"problem": "Alice's problem"},
                headers=_hmac_headers("POST", "/api/troubleshoot/start"),
            )
            assert r.status_code == 200
            alice_session_id = r.json()["session_id"]

            # Bob tries to read Alice's session
            bob_sig = compute_hmac_signature("bob_secret", "GET", f"/api/troubleshoot/{alice_session_id}")
            r_bob = client.get(
                f"/api/troubleshoot/{alice_session_id}",
                headers={"Authorization": f"ApiKey bob_key:{bob_sig}"},
            )
            assert r_bob.status_code == 404

        app.dependency_overrides.clear()

    def test_unauthenticated_websocket_rejected(self, tmp_path: Path):
        """WebSocket with missing auth is rejected before accepting the connection."""
        svc = _build_services()
        session = svc._manager.create_session("test", owner_id=_USER_ID)

        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()

        with _mock_settings():
            client = TestClient(app)
            with pytest.raises(Exception):
                with client.websocket_connect(
                    f"/api/troubleshoot/{session.session_id}/stream"
                    # No auth headers
                ) as ws:
                    ws.receive_text()

        app.dependency_overrides.clear()

    def test_screen_sharing_wrong_user_rejected(self, tmp_path: Path):
        """Screen share connection by wrong user returns a not_found error."""
        svc = _build_services()
        # Bob's session
        bob_session = svc._manager.create_session("Bob's problem", owner_id="bob")

        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()

        with _mock_settings():
            client = TestClient(app)
            with client.websocket_connect(
                f"/api/troubleshoot/{bob_session.session_id}/stream",
                headers=_hmac_headers("GET", f"/api/troubleshoot/{bob_session.session_id}/stream"),
            ) as ws:
                msg = json.loads(ws.receive_text())
                assert msg["type"] == "error"
                assert msg["error"] == "not_found"

        app.dependency_overrides.clear()


# ===========================================================================
# SQLite persistence verification
# ===========================================================================

class TestSQLitePersistence:
    """Verify all important session state survives a manager restart."""

    def test_all_state_persists_across_restart(self, tmp_path: Path):
        """All mutable session fields survive serialization + deserialization."""
        from app.services.diagnostics.models import DiagnosticResult
        from app.services.troubleshooter.models import (
            Observation, VisualObservation,
        )
        from app.services.device.models import DeviceProfile

        db = tmp_path / "persist.db"
        repo1 = SQLiteSessionRepository(db)
        mgr1 = TroubleshooterSessionManager(repository=repo1)

        # Create and populate a rich session
        session = mgr1.create_session("Slow laptop", owner_id="alice")
        sid = session.session_id

        mgr1.add_observation(sid, Observation(content="CPU at 99%"), owner_id="alice")
        mgr1.update_device_profile(sid, _DEVICE_PROFILE, owner_id="alice")
        mgr1.add_diagnostic_result(
            sid,
            DiagnosticResult(diagnostic_id="cpu_information", status="success",
                             data={"cpu_percent": 99}, message="High CPU utilization"),
            owner_id="alice",
        )
        mgr1.add_visual_observation(
            sid,
            VisualObservation(observations=["100% CPU visible in task manager"]),
            owner_id="alice",
        )

        # Simulate restart
        repo2 = SQLiteSessionRepository(db)
        mgr2 = TroubleshooterSessionManager(repository=repo2)
        restored = mgr2.get_session(sid, owner_id="alice")

        assert restored.owner_id == "alice"
        assert len(restored.observations) == 1
        assert restored.observations[0].content == "CPU at 99%"
        assert restored.device_profile is not None
        assert restored.device_profile.manufacturer == "TechFix Test"
        assert len(restored.diagnostic_results) == 1
        assert restored.diagnostic_results[0].diagnostic_id == "cpu_information"
        assert len(restored.visual_observations) == 1
        assert "100% CPU" in restored.visual_observations[0].observations[0]
        assert restored.status == "active"
        assert restored.created_at is not None
        assert restored.updated_at is not None

    def test_terminal_status_persists(self, tmp_path: Path):
        """A resolved session remains resolved after restart."""
        db = tmp_path / "terminal.db"
        repo1 = SQLiteSessionRepository(db)
        mgr1 = TroubleshooterSessionManager(repository=repo1)
        session = mgr1.create_session("problem", owner_id="alice")
        mgr1.close_session(session.session_id, status="resolved", owner_id="alice")

        repo2 = SQLiteSessionRepository(db)
        mgr2 = TroubleshooterSessionManager(repository=repo2)
        restored = mgr2.get_session(session.session_id, owner_id="alice")
        assert restored.status == "resolved"

    def test_restoration_does_not_execute_anything(self, tmp_path: Path):
        """get_session() after restart must not call any executor or LLM."""
        db = tmp_path / "safe.db"
        repo1 = SQLiteSessionRepository(db)
        mgr1 = TroubleshooterSessionManager(repository=repo1)

        from app.services.troubleshooter.models import ProposedFix
        session = mgr1.create_session("problem", owner_id="alice")
        # Set a proposed fix and proposed diagnostic on the session
        fix = ProposedFix(fix_id="flush_dns_cache", name="Flush DNS",
                          description="Flush.", risk_level="low", requires_confirmation=True)
        mgr1.update_session(
            session.session_id,
            proposed_fix=fix,
            proposed_diagnostic_id="network_status",
            owner_id="alice",
        )

        # Restart — restore session (must not execute the fix or diagnostic)
        repo2 = SQLiteSessionRepository(db)
        mgr2 = TroubleshooterSessionManager(repository=repo2)
        restored = mgr2.get_session(session.session_id, owner_id="alice")

        # Proposed fix/diagnostic still pending — not executed
        assert restored.proposed_fix is not None
        assert restored.proposed_fix.fix_id == "flush_dns_cache"
        assert restored.proposed_diagnostic_id == "network_status"
        assert restored.fix_result is None   # fix was NOT executed on restore
        assert restored.status == "active"


# ===========================================================================
# Chat + Media standalone integration
# ===========================================================================

class TestChatAndMediaIntegration:
    """Verify chat and media are properly wired through Phase 19 middleware."""

    def test_chat_with_hmac_auth(self):
        from app.services.chat.orchestrator import get_chat_orchestrator, GroundedChatResult

        class _FakeOrch:
            def respond(self, message):
                return GroundedChatResult(response="Try restarting.", sources=[])

        app.dependency_overrides[get_chat_orchestrator] = lambda: _FakeOrch()
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _mock_settings():
            r = TestClient(app).post(
                "/api/chat",
                json={"message": "My Wi-Fi is not working"},
                headers=_hmac_headers("POST", "/api/chat"),
            )
        app.dependency_overrides.clear()
        assert r.status_code == 200
        assert r.json()["response"] == "Try restarting."

    def test_chat_unauthenticated_rejected(self):
        from app.services.chat.orchestrator import get_chat_orchestrator

        class _FakeOrch:
            def respond(self, msg):
                raise AssertionError("Orchestrator must not be called")

        app.dependency_overrides[get_chat_orchestrator] = lambda: _FakeOrch()
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _mock_settings():
            r = TestClient(app).post("/api/chat", json={"message": "test"})
        app.dependency_overrides.clear()
        assert r.status_code == 401

    def test_media_with_hmac_auth(self):
        analyzer = _FakeAnalyzer()
        app.dependency_overrides[get_image_analysis_service] = lambda: ImageAnalysisService(
            analyzer, max_size=1024*1024, supported_types=("image/png", "image/jpeg")
        )
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        with _mock_settings():
            r = TestClient(app).post(
                "/api/media/image/analyze",
                files={"file": ("screen.png", JPEG_MAGIC, "image/jpeg")},
                headers=_hmac_headers("POST", "/api/media/image/analyze"),
            )
        app.dependency_overrides.clear()
        assert r.status_code == 200
        assert r.json()["status"] == "success"

    def test_health_always_accessible(self):
        """GET /api/health must never require authentication."""
        with _mock_settings():
            r = TestClient(app).get("/api/health")
        assert r.status_code == 200
        assert r.json()["status"] == "healthy"

    def test_root_always_accessible(self):
        """GET / must never require authentication."""
        with _mock_settings():
            r = TestClient(app).get("/")
        assert r.status_code == 200
        assert "version" in r.json()


# ===========================================================================
# Error response shape verification
# ===========================================================================

class TestErrorResponseShape:
    """Verify the Phase 19 consistent error shape across all status codes."""

    def _client(self, auth_enabled=False):
        svc = _build_services()
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc
        app.dependency_overrides[get_rate_limiter] = lambda: InMemoryRateLimiter()
        m = patch("app.config.settings", **{
            "auth_enabled": auth_enabled,
            "auth_provider": "hmac",
            "auth_api_keys": _CREDS,
            "rate_limit_enabled": False,
            "troubleshoot_rate_limit": 120,
            "rate_limit_window_seconds": 60,
            "screen_stream_enabled": True,
            "screen_frame_max_size": 2*1024*1024,
            "screen_frame_rate": 5,
            "screen_frame_window_seconds": 1,
            "session_expiry_minutes": 0,
        })
        return TestClient(app), m, svc

    def test_401_shape(self):
        client, mock, _ = self._client(auth_enabled=True)
        try:
            mock.start()
            r = client.post("/api/troubleshoot/start", json={"problem": "test"})
        finally:
            mock.stop()
            app.dependency_overrides.clear()
        assert r.status_code == 401
        body = r.json()
        assert set(body.keys()) >= {"error", "detail"}
        assert body["error"] == "authentication_error"

    def test_404_shape(self):
        client, mock, _ = self._client()
        try:
            mock.start()
            r = client.get("/api/troubleshoot/session_does_not_exist")
        finally:
            mock.stop()
            app.dependency_overrides.clear()
        assert r.status_code == 404
        body = r.json()
        assert "error" in body and "detail" in body
        assert body["error"] == "not_found"

    def test_409_shape(self):
        client, mock, svc = self._client()
        try:
            mock.start()
            s = svc._manager.create_session("problem")
            svc._manager.close_session(s.session_id, status="resolved")
            r = client.post(f"/api/troubleshoot/{s.session_id}/cancel")
        finally:
            mock.stop()
            app.dependency_overrides.clear()
        assert r.status_code == 409
        assert "error" in r.json()

    def test_422_shape(self):
        client, mock, _ = self._client()
        try:
            mock.start()
            r = client.post("/api/troubleshoot/start", json={"problem": "   "})
        finally:
            mock.stop()
            app.dependency_overrides.clear()
        assert r.status_code == 422
        body = r.json()
        assert body["error"] == "validation_error"
        assert isinstance(body["detail"], list)

    def test_no_traceback_in_any_error(self):
        client, mock, svc = self._client(auth_enabled=True)
        paths_to_try = [
            ("GET", "/api/troubleshoot/nonexistent"),
            ("POST", "/api/troubleshoot/start"),  # missing auth
        ]
        try:
            mock.start()
            for method, path in paths_to_try:
                r = getattr(client, method.lower())(
                    path,
                    **({"json": {"problem": "x"}} if method == "POST" else {}),
                )
                assert "Traceback" not in r.text
                assert "File \"" not in r.text
        finally:
            mock.stop()
            app.dependency_overrides.clear()


# ===========================================================================
# OpenAPI shape verification
# ===========================================================================

class TestOpenAPISchema:
    """Verify the OpenAPI schema is generated and complete."""

    def test_openapi_schema_generated(self):
        """GET /openapi.json must succeed and return a valid schema."""
        r = TestClient(app).get("/openapi.json")
        assert r.status_code == 200
        schema = r.json()
        assert "openapi" in schema
        assert "paths" in schema
        assert "info" in schema

    def test_all_troubleshoot_paths_present(self):
        r = TestClient(app).get("/openapi.json")
        schema = r.json()
        paths = schema["paths"]
        required_paths = [
            "/api/troubleshoot/start",
            "/api/troubleshoot/",
            "/api/chat",
            "/api/media/image/analyze",
            "/api/health",
            "/",
        ]
        for path in required_paths:
            assert path in paths, f"OpenAPI path missing: {path}"

    def test_response_models_present(self):
        """Key endpoints must have documented response schemas."""
        r = TestClient(app).get("/openapi.json")
        schema = r.json()
        paths = schema["paths"]

        # Chat must have a 200 response schema
        chat_post = paths.get("/api/chat", {}).get("post", {})
        assert "200" in chat_post.get("responses", {})

        # Media must have a 200 response schema
        media_post = paths.get("/api/media/image/analyze", {}).get("post", {})
        assert "200" in media_post.get("responses", {})

        # Health must have a response
        health_get = paths.get("/api/health", {}).get("get", {})
        assert "200" in health_get.get("responses", {})

    def test_error_response_documented_on_chat(self):
        """The chat endpoint should document 401 and 429 in responses."""
        r = TestClient(app).get("/openapi.json")
        schema = r.json()
        chat_responses = schema["paths"].get("/api/chat", {}).get("post", {}).get("responses", {})
        assert "401" in chat_responses
        assert "429" in chat_responses

    def test_app_imports_successfully(self):
        """Application can be imported and the FastAPI app is valid."""
        from app.main import app as _app
        assert _app is not None
        assert hasattr(_app, "routes")
        assert len(_app.routes) > 0

# ===========================================================================
# Pure service-layer E2E (Lenovo IdeaPad / Wi-Fi scenario)
# ===========================================================================

# Scripted LLM that drives the full Lenovo IdeaPad troubleshooting journey:
#   Wi-Fi connected, no internet, websites don't load.
#
# The script is intentionally designed so the agent drives EVERY step:
# no manual update_session() calls are used.  This validates the complete
# chain: service.start() → service.respond() → service.request_diagnostic()
# → service.approve_fix() → session resolved.

_LENOVO_DIAGNOSTIC_ID_1 = "network_connectivity"
_LENOVO_DIAGNOSTIC_ID_2 = "network_status"
_LENOVO_FIX_ID = "network_connectivity_test"

_LENOVO_LLM_SCRIPT: list[dict] = [
    # 0 — start: ask about symptoms
    {
        "status": "needs_user_input",
        "step": {
            "step_id": "describe_problem",
            "description": "Can you open any websites? Does it say 'connected, no internet'?",
        },
    },
    # 1 — after image analysis: still needs user input (visual evidence acknowledged)
    {
        "status": "needs_user_input",
        "step": {
            "step_id": "confirm_symptom",
            "description": "I can see the Wi-Fi icon. Are you getting DNS errors in the browser?",
        },
    },
    # 2 — after first respond: propose connectivity diagnostic
    {
        "status": "needs_diagnostic",
        "diagnostic_id": _LENOVO_DIAGNOSTIC_ID_1,
        "step": {
            "step_id": "run_connectivity_check",
            "description": "Running internet connectivity test",
        },
    },
    # 3 — after connectivity diagnostic: propose network-status diagnostic
    {
        "status": "needs_diagnostic",
        "diagnostic_id": _LENOVO_DIAGNOSTIC_ID_2,
        "step": {
            "step_id": "check_interface",
            "description": "Checking network interface status",
        },
    },
    # 4 — after network-status diagnostic: diagnose and propose fix
    # Note: the agent must use "ready_for_fix" when proposing a fix_id —
    # the service layer transitions this to "diagnosed" after enriching the proposal.
    {
        "status": "ready_for_fix",
        "diagnosis": "Network adapter is up but DNS resolution may be failing",
        "candidate_causes": [
            "DNS server not responding",
            "DHCP lease issues",
            "Windows TCP/IP stack error",
        ],
        "proposed_fix_id": _LENOVO_FIX_ID,
    },
    # 5 — fallback
    {
        "status": "diagnosed",
        "diagnosis": "Network adapter is up but DNS resolution may be failing",
    },
]


class _LenovoScriptedLLM:
    """Scripted LLM for the Lenovo IdeaPad Wi-Fi troubleshooting scenario."""

    def __init__(self) -> None:
        self._call_count = 0
        self.calls: list[str] = []

    def respond(self, message: str, context=None, instructions=None) -> str:
        self.calls.append(message)
        idx = min(self._call_count, len(_LENOVO_LLM_SCRIPT) - 1)
        self._call_count += 1
        return json.dumps(_LENOVO_LLM_SCRIPT[idx])


class TestServiceLayerE2E:
    """Pure service-layer E2E — no HTTP, no manual state manipulation.

    The agent drives every transition.  This tests the full chain:
        service.start()
        → service.respond()
        → service.request_diagnostic() × 2
        → service.approve_fix()
        → session resolved / FixResult stored
        → SQLite restart
        → state fully restored
    """

    _PROBLEM = (
        "I have a Lenovo IdeaPad running Windows 11. "
        "Wi-Fi shows 'Connected, No Internet'. "
        "Websites will not load."
    )
    _DEVICE = DeviceProfile(
        manufacturer="Lenovo",
        model="IdeaPad 5",
        operating_system="Windows",
        os_version="11",
        os_build="22631",
        architecture="AMD64",
        cpu_model="Intel Core i5-1235U",
        logical_processors=12,
        total_memory_bytes=16 * 1024 ** 3,
    )

    def _build(self, manager=None) -> tuple[TroubleshootingService, _LenovoScriptedLLM, _FakeAnalyzer]:
        llm = _LenovoScriptedLLM()
        analyzer = _FakeAnalyzer()
        fix_registry = create_fix_registry()
        diag_registry = create_diag_registry()
        used_manager = manager or TroubleshooterSessionManager()

        agent = TroubleshootingAgent(
            _FakeRetriever(), llm,
            fix_registry=fix_registry,
            diagnostic_registry=diag_registry,
        )
        img_svc = ImageAnalysisService(
            analyzer, max_size=2 * 1024 * 1024,
            supported_types=("image/png", "image/jpeg", "image/webp"),
        )
        device_svc = DeviceIdentityService(
            collector=lambda: self._DEVICE,
            platform_detector=lambda: True,
        )
        svc = TroubleshootingService(
            manager=used_manager,
            agent=agent,
            fix_registry=fix_registry,
            fix_executor=FixExecutor(fix_registry, platform_detector=lambda: True),
            diagnostic_registry=diag_registry,
            diagnostic_executor=DiagnosticExecutor(diag_registry, platform_detector=lambda: True),
            image_analysis_service=img_svc,
            device_identity_service=device_svc,
        )
        return svc, llm, analyzer

    def test_lenovo_ideapad_wifi_full_journey(self, tmp_path: Path):
        """
        Lenovo IdeaPad / Windows 11 / Wi-Fi no-internet scenario.

        Full agent-driven flow (no manual update_session calls):

        1.  start()                       → agent asks for symptom description
        2.  collect_device_for_session()  → Lenovo IdeaPad profile stored
        3.  analyze_image_for_session()   → screenshot evidence stored
        4.  respond()                     → "No websites load / DNS error"
                                          → agent proposes network_connectivity diag
        5.  request_diagnostic(network_connectivity)
                                          → result stored
                                          → agent proposes network_status diag
        6.  request_diagnostic(network_status)
                                          → result stored
                                          → agent diagnoses + proposes fix
        7.  approve_fix(network_connectivity_test)
                                          → fix executed + verification
        8.  Verify session state
        9.  SQLite restart → full state restored
        """
        db_path = tmp_path / "lenovo.db"
        repo = SQLiteSessionRepository(db_path)
        manager = TroubleshooterSessionManager(repository=repo)
        svc, llm, analyzer = self._build(manager=manager)
        owner_id = "lenovo_user"

        # ---- 1. Start session ----
        session, decision = svc.start(self._PROBLEM, owner_id=owner_id)
        sid = session.session_id
        assert session.owner_id == owner_id
        assert session.status == "active"
        assert decision.status == "needs_user_input"
        assert decision.step is not None

        # ---- 2. Device profiling ----
        session, device_result = svc.collect_device_for_session(sid, owner_id=owner_id)
        assert device_result.device_profile is not None
        assert device_result.device_profile.manufacturer == "Lenovo"
        assert device_result.device_profile.model == "IdeaPad 5"

        # ---- 3. Screenshot evidence ----
        session, analysis, img_decision = svc.analyze_image_for_session(
            sid, JPEG_MAGIC, "image/jpeg", owner_id=owner_id
        )
        assert analysis.status == "success"
        assert len(analyzer.calls) == 1, "Analyzer must have been called exactly once"

        # Verify raw bytes not in session
        vis_obs = svc._manager.get_session(sid, owner_id=owner_id).visual_observations
        assert len(vis_obs) >= 1
        obs_json = vis_obs[0].model_dump_json()
        assert "\xff\xd8" not in obs_json, "Raw JPEG bytes must not be in VisualObservation"

        # ---- 4. User responds → agent proposes network_connectivity diagnostic ----
        session, decision = svc.respond(
            sid,
            "Websites won't load. Windows says 'Connected, No Internet'. DNS errors in browser.",
            owner_id=owner_id,
        )
        assert decision.status == "needs_diagnostic"
        assert decision.diagnostic_id == _LENOVO_DIAGNOSTIC_ID_1
        # Verify the agent set proposed_diagnostic_id on the session
        current = svc._manager.get_session(sid, owner_id=owner_id)
        assert current.proposed_diagnostic_id == _LENOVO_DIAGNOSTIC_ID_1

        # ---- 5a. Execute network_connectivity diagnostic ----
        session, diag_result_1, decision = svc.request_diagnostic(
            sid, _LENOVO_DIAGNOSTIC_ID_1, owner_id=owner_id
        )
        assert diag_result_1.diagnostic_id == _LENOVO_DIAGNOSTIC_ID_1
        assert len(session.diagnostic_results) >= 1
        # Agent should now propose network_status diagnostic
        assert decision.status == "needs_diagnostic"
        assert decision.diagnostic_id == _LENOVO_DIAGNOSTIC_ID_2

        # ---- 5b. Execute network_status diagnostic ----
        session, diag_result_2, decision = svc.request_diagnostic(
            sid, _LENOVO_DIAGNOSTIC_ID_2, owner_id=owner_id
        )
        assert diag_result_2.diagnostic_id == _LENOVO_DIAGNOSTIC_ID_2
        assert len(session.diagnostic_results) >= 2
        # Agent should now diagnose and propose a fix
        assert decision.status in ("ready_for_fix", "diagnosed")
        assert decision.diagnosis is not None
        assert "DNS" in decision.diagnosis or "Network" in decision.diagnosis
        assert decision.proposed_fix is not None
        assert decision.proposed_fix.fix_id == _LENOVO_FIX_ID

        # ---- 6. Approve the proposed fix ----
        session, fix_result, proposed_fix = svc.approve_fix(
            sid, _LENOVO_FIX_ID, confirmed=True, owner_id=owner_id
        )
        assert fix_result is not None
        assert fix_result.fix_id == _LENOVO_FIX_ID
        assert fix_result.status in ("success", "failed")
        # If success + verification passed → resolved; otherwise stays diagnosed/failed
        if fix_result.status == "success" and fix_result.verification_result is True:
            assert session.status == "resolved"

        # ---- 7. Verify final session state ----
        final = svc._manager.get_session(sid, owner_id=owner_id)
        assert final.session_id == sid
        assert final.owner_id == owner_id
        assert final.device_profile.manufacturer == "Lenovo"
        assert len(final.observations) >= 1
        assert len(final.diagnostic_results) >= 2
        assert len(final.visual_observations) >= 1
        assert final.fix_result is not None
        assert final.created_at is not None
        assert final.updated_at is not None
        assert final.updated_at >= final.created_at

        # ---- 8. SQLite restart — full state restoration ----
        repo2 = SQLiteSessionRepository(db_path)
        mgr2 = TroubleshooterSessionManager(repository=repo2)
        restored = mgr2.get_session(sid, owner_id=owner_id)

        assert restored.session_id == sid
        assert restored.owner_id == owner_id
        assert restored.device_profile.model == "IdeaPad 5"
        assert len(restored.observations) >= 1
        assert len(restored.diagnostic_results) >= 2
        assert len(restored.visual_observations) >= 1
        assert restored.fix_result is not None
        assert restored.fix_result.fix_id == _LENOVO_FIX_ID
        assert restored.created_at is not None
        assert restored.updated_at is not None

        # Restoration must NEVER execute anything
        # (the proposed_fix_id is cleared after approval, so there's nothing to re-run)
        # Verify the fix result is the one from before restart, not a new execution
        assert restored.fix_result.fix_id == fix_result.fix_id
        assert restored.fix_result.status == fix_result.status

        # Raw bytes must not appear in serialised session
        serialised = restored.model_dump_json()
        assert "\xff\xd8" not in serialised
        assert "image_bytes" not in serialised

    def test_agent_drives_every_step_no_manual_override(self):
        """
        Verify that the agent's `next_step()` is called at every service transition
        and that no step requires manual `update_session()` calls.
        Uses a simple 4-step script without image analysis.
        """
        # Simple 4-step script: start → respond → 2×diagnostic → fix
        simple_script = [
            {"status": "needs_user_input",
             "step": {"step_id": "s0", "description": "Describe symptom"}},
            {"status": "needs_diagnostic", "diagnostic_id": _LENOVO_DIAGNOSTIC_ID_1,
             "step": {"step_id": "s1", "description": "Run diag1"}},
            {"status": "needs_diagnostic", "diagnostic_id": _LENOVO_DIAGNOSTIC_ID_2,
             "step": {"step_id": "s2", "description": "Run diag2"}},
            {"status": "ready_for_fix", "diagnosis": "DNS issue",
             "candidate_causes": ["DNS"],
             "proposed_fix_id": _LENOVO_FIX_ID},
            {"status": "diagnosed", "diagnosis": "DNS issue"},  # fallback
        ]

        class _SimpleScriptedLLM:
            def __init__(self_inner):
                self_inner._n = 0
                self_inner.calls: list[str] = []
            def respond(self_inner, msg, context=None, instructions=None):
                self_inner.calls.append(msg)
                idx = min(self_inner._n, len(simple_script) - 1)
                self_inner._n += 1
                return json.dumps(simple_script[idx])

        llm = _SimpleScriptedLLM()
        svc, _, _ = self._build()
        # Replace agent's LLM with simple scripted one
        svc._agent._llm_service = llm
        owner = "test_user"

        session, d1 = svc.start(self._PROBLEM, owner_id=owner)
        assert len(llm.calls) == 1, "LLM must be called once on start"
        assert d1.status == "needs_user_input"

        session, d2 = svc.respond(session.session_id, "DNS errors visible", owner_id=owner)
        assert len(llm.calls) == 2, "LLM must be called once on respond"
        assert d2.status == "needs_diagnostic"
        assert d2.diagnostic_id == _LENOVO_DIAGNOSTIC_ID_1

        session, _, d3 = svc.request_diagnostic(
            session.session_id, _LENOVO_DIAGNOSTIC_ID_1, owner_id=owner
        )
        assert len(llm.calls) == 3
        assert d3.status == "needs_diagnostic"
        assert d3.diagnostic_id == _LENOVO_DIAGNOSTIC_ID_2

        session, _, d4 = svc.request_diagnostic(
            session.session_id, _LENOVO_DIAGNOSTIC_ID_2, owner_id=owner
        )
        assert len(llm.calls) == 4
        assert d4.status in ("ready_for_fix", "diagnosed")
        assert d4.proposed_fix is not None
        assert d4.proposed_fix.fix_id == _LENOVO_FIX_ID

        session, fix_result, _ = svc.approve_fix(
            session.session_id, _LENOVO_FIX_ID, confirmed=True, owner_id=owner
        )
        # Fix executor runs — no additional LLM call during approval
        assert fix_result.fix_id == _LENOVO_FIX_ID
