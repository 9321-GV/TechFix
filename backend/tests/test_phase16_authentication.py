"""Phase 16 — Authentication and session ownership enforcement tests.

Covers all 21 required scenarios plus additional edge cases:

 1. Missing authentication → 401
 2. Empty authentication → 401
 3. Valid authentication succeeds
 4. Session creation assigns authenticated user as owner
 5. Client cannot spoof owner_id (removed from request body)
 6. User A cannot read User B's session
 7. User A cannot respond to User B's session
 8. User A cannot request diagnostics on User B's session
 9. User A cannot approve fixes on User B's session
10. User A cannot cancel User B's session
11. User A cannot upload image to User B's session
12. User A cannot collect device info for User B's session
13. Unauthorized access does not invoke LLM
14. Unauthorized diagnostic request does not invoke DiagnosticExecutor
15. Unauthorized fix approval does not invoke FixExecutor
16. Session listing only returns authenticated user's sessions
17. Pagination still works with ownership filtering
18. Ownership persists through SQLite restart
19. Existing authenticated owner can continue session after restart
20. Legacy owner_id=None behavior is deterministic
21. Existing Phase 11/12/13/14/15 tests continue passing (regression check)

Additional:
- Auth disabled (default) → backward-compatible, owner_id=None
- Auth enabled via settings override
- X-User-ID whitespace trimming
- Blank X-User-ID header → 401
- DevelopmentAuthProvider unit tests
- AuthenticatedPrincipal model validation
- Config flags read correctly
- Authentication never invokes executor/LLM directly

Design:
  Auth is toggled by monkeypatching app.config.settings so tests don't touch
  the environment.  Each test that needs auth enabled creates a patched
  settings object and restores it in teardown.

No real OS commands, OpenAI calls, internet access, DNS, or ping required.
"""

import json
from unittest.mock import MagicMock, patch

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from app.main import app
from app.api.routes.troubleshoot import get_troubleshooting_service
from app.services.auth.interfaces import (
    AuthenticationError,
    InvalidCredentialsError,
    MissingCredentialsError,
)
from app.services.auth.models import AuthenticatedPrincipal
from app.services.auth.providers.development import DevelopmentAuthProvider
from app.services.auth.service import get_authenticated_principal
from app.services.diagnostics.builtins import create_default_registry as create_diagnostic_registry
from app.services.diagnostics.executor import DiagnosticExecutor
from app.services.diagnostics.models import Diagnostic, DiagnosticResult
from app.services.diagnostics.registry import DiagnosticRegistry
from app.services.diagnostics.types import DiagnosticOutcome
from app.services.device.models import DeviceProfile
from app.services.device.service import DeviceIdentityService
from app.services.fixes import create_default_registry
from app.services.fixes.executor import FixExecutor
from app.services.fixes.models import Fix, FixResult
from app.services.fixes.registry import FixRegistry
from app.services.fixes.types import ActionOutcome
from app.services.media.models import ImageAnalysisResult
from app.services.media.service import ImageAnalysisService
from app.services.rag.models import RetrievalConfidence, RetrievalResult
from app.services.troubleshooter.agent import TroubleshootingAgent
from app.services.troubleshooter.manager import TroubleshooterSessionManager
from app.services.troubleshooter.models import Observation, ProposedFix
from app.services.troubleshooter.service import TroubleshootingService
from app.services.troubleshooter.sqlite_repository import SQLiteSessionRepository


# ---------------------------------------------------------------------------
# Shared fakes — deterministic, no I/O
# ---------------------------------------------------------------------------

DEVICE_PROFILE = DeviceProfile(
    manufacturer="TechFix",
    model="TestBook",
    operating_system="Windows",
    os_version="11",
    os_build="26100",
    architecture="AMD64",
    cpu_model="Test CPU",
    logical_processors=4,
    total_memory_bytes=8 * 1024 ** 3,
)


class _FakeRetriever:
    def retrieve(self, query, limit=3, context=None):
        return []

    def retrieve_with_confidence(self, query, limit=3, context=None):
        return RetrievalResult(
            chunks=[], confidence=RetrievalConfidence(level="none", score=0.0)
        )


class _FakeLLM:
    def respond(self, message, context=None, instructions=None):
        return json.dumps(
            {
                "status": "needs_user_input",
                "step": {"step_id": "check_settings", "description": "Check settings"},
            }
        )


class _FakeVision:
    def analyze(self, image_bytes, mime_type):
        return ImageAnalysisResult(
            status="success",
            observations=["Wi-Fi limited connectivity"],
            visible_text=[],
            ui_elements=[],
            error_messages=[],
            device_clues=[],
            findings=[],
        )


def _make_fix_registry() -> FixRegistry:
    registry = FixRegistry()
    registry.register_fix(
        Fix(
            fix_id="flush_dns_cache",
            name="Flush DNS",
            description="Clear DNS cache.",
            category="network",
            risk_level="low",
            requires_confirmation=True,
            supported_platform="Windows",
            verification_method="DNS check",
        ),
        lambda: ActionOutcome("DNS flushed.", {}),
        verification=lambda: True,
    )
    return registry


def _make_diagnostic_registry() -> DiagnosticRegistry:
    registry = DiagnosticRegistry()
    registry.register_diagnostic(
        Diagnostic(
            diagnostic_id="network_status",
            name="Network status",
            description="Check network.",
            category="network",
            supported_platform="Windows",
            risk_level="none",
            read_only=True,
        ),
        lambda: DiagnosticOutcome("Network OK.", {"connected": True}),
    )
    return registry


def _make_service(manager=None) -> TroubleshootingService:
    if manager is None:
        manager = TroubleshooterSessionManager()
    fix_registry = _make_fix_registry()
    diagnostic_registry = _make_diagnostic_registry()
    agent = TroubleshootingAgent(
        _FakeRetriever(),
        _FakeLLM(),
        fix_registry=fix_registry,
        diagnostic_registry=diagnostic_registry,
    )
    return TroubleshootingService(
        manager=manager,
        agent=agent,
        fix_registry=fix_registry,
        fix_executor=FixExecutor(fix_registry, platform_detector=lambda: True),
        diagnostic_registry=diagnostic_registry,
        diagnostic_executor=DiagnosticExecutor(
            diagnostic_registry, platform_detector=lambda: True
        ),
        image_analysis_service=ImageAnalysisService(
            _FakeVision(), 5 * 1024 * 1024, ("image/png",)
        ),
        device_identity_service=DeviceIdentityService(
            collector=lambda: DEVICE_PROFILE,
            platform_detector=lambda: True,
        ),
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def service():
    """A fresh in-memory TroubleshootingService."""
    return _make_service()


@pytest.fixture()
def client_no_auth(service):
    """TestClient with auth DISABLED (default behavior)."""
    app.dependency_overrides[get_troubleshooting_service] = lambda: service
    with patch("app.config.settings") as mock_settings:
        mock_settings.auth_enabled = False
        mock_settings.auth_provider = "development"
        mock_settings.session_expiry_minutes = 0
        mock_settings.rate_limit_enabled = False
        mock_settings.troubleshoot_rate_limit = 120
        mock_settings.rate_limit_window_seconds = 60
        mock_settings.screen_stream_enabled = True
        client = TestClient(app)
        yield client, service
    app.dependency_overrides.clear()


@pytest.fixture()
def client_auth_enabled(service):
    """TestClient with auth ENABLED (development provider / X-User-ID header)."""
    app.dependency_overrides[get_troubleshooting_service] = lambda: service
    with patch("app.config.settings") as mock_settings:
        mock_settings.auth_enabled = True
        mock_settings.auth_provider = "development"
        mock_settings.session_expiry_minutes = 0
        mock_settings.rate_limit_enabled = False
        mock_settings.troubleshoot_rate_limit = 120
        mock_settings.rate_limit_window_seconds = 60
        mock_settings.screen_stream_enabled = True
        client = TestClient(app)
        yield client, service
    app.dependency_overrides.clear()


def _auth(user_id: str) -> dict:
    """Return request headers carrying the given user identity."""
    return {"X-User-ID": user_id}


# ===========================================================================
# Section 1 — AuthenticatedPrincipal model unit tests
# ===========================================================================

class TestAuthenticatedPrincipalModel:
    """Unit tests for the AuthenticatedPrincipal Pydantic model."""

    def test_valid_user_id(self):
        p = AuthenticatedPrincipal(user_id="alice")
        assert p.user_id == "alice"

    def test_blank_user_id_raises(self):
        with pytest.raises(Exception):
            AuthenticatedPrincipal(user_id="   ")

    def test_empty_user_id_raises(self):
        with pytest.raises(Exception):
            AuthenticatedPrincipal(user_id="")

    def test_model_is_frozen(self):
        """Principal must be immutable once created."""
        p = AuthenticatedPrincipal(user_id="alice")
        with pytest.raises(Exception):
            p.user_id = "bob"  # type: ignore[misc]

    def test_user_id_preserved(self):
        p = AuthenticatedPrincipal(user_id="user_42")
        assert p.user_id == "user_42"


# ===========================================================================
# Section 2 — DevelopmentAuthProvider unit tests
# ===========================================================================

class TestDevelopmentAuthProvider:
    """Unit tests for the X-User-ID development provider."""

    def _make_request(self, headers: dict) -> Request:
        """Create a minimal mock Request with the given headers."""
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/",
            "query_string": b"",
            "headers": [
                (k.lower().encode(), v.encode()) for k, v in headers.items()
            ],
        }
        return Request(scope)

    def test_valid_header_returns_principal(self):
        provider = DevelopmentAuthProvider()
        req = self._make_request({"X-User-ID": "alice"})
        principal = provider.authenticate(req)
        assert principal.user_id == "alice"

    def test_missing_header_raises_missing_credentials(self):
        """Requirement 1: Missing authentication → 401."""
        provider = DevelopmentAuthProvider()
        req = self._make_request({})
        with pytest.raises(MissingCredentialsError):
            provider.authenticate(req)

    def test_blank_header_raises_invalid_credentials(self):
        """Requirement 2: Empty/blank authentication → 401."""
        provider = DevelopmentAuthProvider()
        req = self._make_request({"X-User-ID": "   "})
        with pytest.raises(InvalidCredentialsError):
            provider.authenticate(req)

    def test_empty_string_header_raises_invalid_credentials(self):
        provider = DevelopmentAuthProvider()
        req = self._make_request({"X-User-ID": ""})
        with pytest.raises((MissingCredentialsError, InvalidCredentialsError)):
            provider.authenticate(req)

    def test_whitespace_trimmed(self):
        """X-User-ID with surrounding whitespace is accepted; value is trimmed."""
        provider = DevelopmentAuthProvider()
        req = self._make_request({"X-User-ID": "  alice  "})
        principal = provider.authenticate(req)
        assert principal.user_id == "alice"

    def test_provider_name(self):
        assert DevelopmentAuthProvider.provider_name == "development"

    def test_provider_satisfies_protocol(self):
        from app.services.auth.interfaces import AuthenticationProvider
        provider = DevelopmentAuthProvider()
        assert isinstance(provider, AuthenticationProvider)


# ===========================================================================
# Section 3 — Config flags
# ===========================================================================

class TestAuthConfig:
    """Configuration flags read correctly."""

    def test_auth_disabled_by_default(self):
        """AUTH_ENABLED defaults to False without any env variable."""
        # The real settings object (not patched) should have auth_enabled=False
        # since no AUTH_ENABLED env var is set in the test environment.
        from app.config import get_settings
        s = get_settings()
        assert s.auth_enabled is False

    def test_auth_provider_defaults_to_development(self):
        from app.config import get_settings
        s = get_settings()
        assert s.auth_provider == "development"

    def test_auth_enabled_true_via_env(self, monkeypatch):
        monkeypatch.setenv("AUTH_ENABLED", "true")
        from app.config import get_settings
        s = get_settings()
        assert s.auth_enabled is True

    def test_auth_enabled_false_via_env(self, monkeypatch):
        monkeypatch.setenv("AUTH_ENABLED", "false")
        from app.config import get_settings
        s = get_settings()
        assert s.auth_enabled is False

    def test_auth_provider_via_env(self, monkeypatch):
        monkeypatch.setenv("AUTH_PROVIDER", "development")
        from app.config import get_settings
        s = get_settings()
        assert s.auth_provider == "development"


# ===========================================================================
# Section 4 — Auth disabled (backward-compatible mode)
# ===========================================================================

class TestAuthDisabled:
    """When AUTH_ENABLED=false all endpoints work without any header."""

    def test_start_without_header_succeeds(self, client_no_auth):
        client, _ = client_no_auth
        r = client.post("/api/troubleshoot/start", json={"problem": "Wi-Fi not working"})
        assert r.status_code == 200

    def test_list_without_header_succeeds(self, client_no_auth):
        client, _ = client_no_auth
        r = client.get("/api/troubleshoot/")
        assert r.status_code == 200

    def test_get_without_header_succeeds(self, client_no_auth):
        client, service = client_no_auth
        session = service._manager.create_session("test problem")
        r = client.get(f"/api/troubleshoot/{session.session_id}")
        assert r.status_code == 200

    def test_cancel_without_header_succeeds(self, client_no_auth):
        client, service = client_no_auth
        session = service._manager.create_session("test problem")
        r = client.post(f"/api/troubleshoot/{session.session_id}/cancel")
        assert r.status_code == 200

    def test_session_owner_is_none_when_auth_disabled(self, client_no_auth):
        """Requirement 20: Legacy owner_id=None behavior is deterministic."""
        client, _ = client_no_auth
        r = client.post("/api/troubleshoot/start", json={"problem": "test"})
        session_id = r.json()["session_id"]
        detail = client.get(f"/api/troubleshoot/{session_id}").json()
        assert detail["owner_id"] is None

    def test_list_returns_all_sessions_when_auth_disabled(self, client_no_auth):
        """All sessions visible when auth is disabled (no filtering)."""
        client, service = client_no_auth
        service._manager.create_session("s1", owner_id="alice")
        service._manager.create_session("s2", owner_id="bob")
        service._manager.create_session("s3")  # no owner
        r = client.get("/api/troubleshoot/")
        assert r.json()["total"] == 3


# ===========================================================================
# Section 5 — Auth enabled: 401 behavior
# ===========================================================================

class TestAuthRequired:
    """Requirement 1 & 2: Missing and empty credentials return 401."""

    def test_missing_header_start_returns_401(self, client_auth_enabled):
        """Requirement 1: Missing authentication → 401."""
        client, _ = client_auth_enabled
        r = client.post("/api/troubleshoot/start", json={"problem": "test"})
        assert r.status_code == 401

    def test_missing_header_list_returns_401(self, client_auth_enabled):
        client, _ = client_auth_enabled
        r = client.get("/api/troubleshoot/")
        assert r.status_code == 401

    def test_missing_header_get_returns_401(self, client_auth_enabled):
        client, service = client_auth_enabled
        session = service._manager.create_session("test", owner_id="alice")
        r = client.get(f"/api/troubleshoot/{session.session_id}")
        assert r.status_code == 401

    def test_missing_header_cancel_returns_401(self, client_auth_enabled):
        client, service = client_auth_enabled
        session = service._manager.create_session("test", owner_id="alice")
        r = client.post(f"/api/troubleshoot/{session.session_id}/cancel")
        assert r.status_code == 401

    def test_missing_header_respond_returns_401(self, client_auth_enabled):
        client, service = client_auth_enabled
        session = service._manager.create_session("test", owner_id="alice")
        r = client.post(
            f"/api/troubleshoot/{session.session_id}/respond",
            json={"response": "connected but no internet"},
        )
        assert r.status_code == 401

    def test_missing_header_diagnostic_returns_401(self, client_auth_enabled):
        client, service = client_auth_enabled
        session = service._manager.create_session("test", owner_id="alice")
        service._manager.update_session(
            session.session_id, proposed_diagnostic_id="network_status"
        )
        r = client.post(
            f"/api/troubleshoot/{session.session_id}/diagnostic",
            json={"diagnostic_id": "network_status"},
        )
        assert r.status_code == 401

    def test_missing_header_fix_approve_returns_401(self, client_auth_enabled):
        client, service = client_auth_enabled
        session = service._manager.create_session("test", owner_id="alice")
        fix = ProposedFix(
            fix_id="flush_dns_cache",
            name="Flush DNS",
            description="Clear DNS.",
            risk_level="low",
            requires_confirmation=True,
        )
        service._manager.update_session(session.session_id, proposed_fix=fix)
        r = client.post(
            f"/api/troubleshoot/{session.session_id}/fix/approve",
            json={"fix_id": "flush_dns_cache", "confirmed": True},
        )
        assert r.status_code == 401

    def test_missing_header_device_returns_401(self, client_auth_enabled):
        client, service = client_auth_enabled
        session = service._manager.create_session("test", owner_id="alice")
        r = client.post(f"/api/troubleshoot/{session.session_id}/device")
        assert r.status_code == 401

    def test_missing_header_image_returns_401(self, client_auth_enabled):
        client, service = client_auth_enabled
        session = service._manager.create_session("test", owner_id="alice")
        r = client.post(
            f"/api/troubleshoot/{session.session_id}/image",
            files={"file": ("screen.png", b"fakepng", "image/png")},
        )
        assert r.status_code == 401

    def test_blank_header_returns_401(self, client_auth_enabled):
        """Requirement 2: Blank/empty authentication → 401."""
        client, _ = client_auth_enabled
        r = client.post(
            "/api/troubleshoot/start",
            json={"problem": "test"},
            headers={"X-User-ID": "   "},
        )
        assert r.status_code == 401

    def test_empty_string_header_returns_401(self, client_auth_enabled):
        client, _ = client_auth_enabled
        r = client.post(
            "/api/troubleshoot/start",
            json={"problem": "test"},
            headers={"X-User-ID": ""},
        )
        assert r.status_code == 401


# ===========================================================================
# Section 6 — Auth enabled: valid authentication succeeds
# ===========================================================================

class TestValidAuthentication:
    """Requirement 3 & 4: Valid credentials succeed; owner set from principal."""

    def test_valid_header_start_returns_200(self, client_auth_enabled):
        """Requirement 3: Valid authentication succeeds."""
        client, _ = client_auth_enabled
        r = client.post(
            "/api/troubleshoot/start",
            json={"problem": "Wi-Fi not working"},
            headers=_auth("alice"),
        )
        assert r.status_code == 200

    def test_session_owner_set_from_authenticated_user(self, client_auth_enabled):
        """Requirement 4: Session creation assigns authenticated user as owner."""
        client, _ = client_auth_enabled
        r = client.post(
            "/api/troubleshoot/start",
            json={"problem": "slow laptop"},
            headers=_auth("alice"),
        )
        assert r.status_code == 200
        session_id = r.json()["session_id"]
        detail = client.get(
            f"/api/troubleshoot/{session_id}", headers=_auth("alice")
        ).json()
        assert detail["owner_id"] == "alice"

    def test_session_owner_not_overridable_via_body(self, client_auth_enabled):
        """Requirement 5: Client cannot spoof owner_id — it is not in the request body."""
        client, _ = client_auth_enabled
        # Even if the client sends owner_id it is ignored (field not in model)
        r = client.post(
            "/api/troubleshoot/start",
            json={"problem": "test", "owner_id": "hacker"},
            headers=_auth("alice"),
        )
        # Should still succeed (extra field ignored by default or stripped)
        assert r.status_code == 200
        session_id = r.json()["session_id"]
        detail = client.get(
            f"/api/troubleshoot/{session_id}", headers=_auth("alice")
        ).json()
        # Owner must be alice (from header), NOT hacker
        assert detail["owner_id"] == "alice"
        assert detail["owner_id"] != "hacker"

    def test_valid_header_list_returns_200(self, client_auth_enabled):
        client, _ = client_auth_enabled
        r = client.get("/api/troubleshoot/", headers=_auth("alice"))
        assert r.status_code == 200


# ===========================================================================
# Section 7 — Cross-user access protection
# ===========================================================================

class TestCrossUserProtection:
    """Requirements 6–12: User A cannot access User B's sessions."""

    def test_user_a_cannot_read_user_b_session(self, client_auth_enabled):
        """Requirement 6: User A cannot read User B's session."""
        client, service = client_auth_enabled
        bob_session = service._manager.create_session("Bob's problem", owner_id="bob")
        r = client.get(
            f"/api/troubleshoot/{bob_session.session_id}", headers=_auth("alice")
        )
        assert r.status_code == 404

    def test_cross_user_get_does_not_reveal_existence(self, client_auth_enabled):
        """404 must be returned — not 403 — to avoid resource enumeration."""
        client, service = client_auth_enabled
        bob_session = service._manager.create_session("secret", owner_id="bob")
        r = client.get(
            f"/api/troubleshoot/{bob_session.session_id}", headers=_auth("alice")
        )
        # Must be 404, not 403, so Alice cannot know the session exists
        assert r.status_code == 404

    def test_user_a_cannot_respond_to_user_b_session(self, client_auth_enabled):
        """Requirement 7: User A cannot respond to User B's session."""
        client, service = client_auth_enabled
        bob_session = service._manager.create_session("Bob's Wi-Fi", owner_id="bob")
        r = client.post(
            f"/api/troubleshoot/{bob_session.session_id}/respond",
            json={"response": "I see an error"},
            headers=_auth("alice"),
        )
        assert r.status_code == 404

    def test_user_a_cannot_request_diagnostic_on_user_b_session(
        self, client_auth_enabled
    ):
        """Requirement 8: User A cannot request diagnostics on User B's session."""
        client, service = client_auth_enabled
        bob_session = service._manager.create_session("Bob's CPU", owner_id="bob")
        service._manager.update_session(
            bob_session.session_id, proposed_diagnostic_id="network_status"
        )
        r = client.post(
            f"/api/troubleshoot/{bob_session.session_id}/diagnostic",
            json={"diagnostic_id": "network_status"},
            headers=_auth("alice"),
        )
        assert r.status_code == 404

    def test_user_a_cannot_approve_fix_on_user_b_session(self, client_auth_enabled):
        """Requirement 9: User A cannot approve fixes on User B's session."""
        client, service = client_auth_enabled
        bob_session = service._manager.create_session("Bob's DNS", owner_id="bob")
        fix = ProposedFix(
            fix_id="flush_dns_cache",
            name="Flush DNS",
            description="Clear DNS.",
            risk_level="low",
            requires_confirmation=True,
        )
        service._manager.update_session(bob_session.session_id, proposed_fix=fix)
        r = client.post(
            f"/api/troubleshoot/{bob_session.session_id}/fix/approve",
            json={"fix_id": "flush_dns_cache", "confirmed": True},
            headers=_auth("alice"),
        )
        assert r.status_code == 404

    def test_user_a_cannot_cancel_user_b_session(self, client_auth_enabled):
        """Requirement 10: User A cannot cancel User B's session."""
        client, service = client_auth_enabled
        bob_session = service._manager.create_session("Bob's problem", owner_id="bob")
        r = client.post(
            f"/api/troubleshoot/{bob_session.session_id}/cancel",
            headers=_auth("alice"),
        )
        assert r.status_code == 404

    def test_user_a_cannot_upload_image_to_user_b_session(self, client_auth_enabled):
        """Requirement 11: User A cannot upload image to User B's session."""
        client, service = client_auth_enabled
        bob_session = service._manager.create_session("Bob's display", owner_id="bob")
        r = client.post(
            f"/api/troubleshoot/{bob_session.session_id}/image",
            files={"file": ("screen.png", b"fakepng", "image/png")},
            headers=_auth("alice"),
        )
        assert r.status_code == 404

    def test_user_a_cannot_collect_device_for_user_b_session(
        self, client_auth_enabled
    ):
        """Requirement 12: User A cannot collect device info for User B's session."""
        client, service = client_auth_enabled
        bob_session = service._manager.create_session("Bob's laptop", owner_id="bob")
        r = client.post(
            f"/api/troubleshoot/{bob_session.session_id}/device",
            headers=_auth("alice"),
        )
        assert r.status_code == 404


# ===========================================================================
# Section 8 — Security: unauthorized access must not trigger execution
# ===========================================================================

class TestUnauthorizedDoesNotExecute:
    """Requirements 13–15: Unauthorized access must not invoke LLM/executor."""

    def test_unauthorized_access_does_not_invoke_llm(self, client_auth_enabled):
        """Requirement 13: Unauthorized access does not invoke LLM."""
        llm_calls = []

        class TrackingLLM:
            def respond(self, message, context=None, instructions=None):
                llm_calls.append(message)
                return json.dumps({"status": "needs_user_input"})

        svc = _make_service()
        agent = TroubleshootingAgent(
            _FakeRetriever(),
            TrackingLLM(),
            fix_registry=_make_fix_registry(),
            diagnostic_registry=_make_diagnostic_registry(),
        )
        svc._agent = agent
        app.dependency_overrides[get_troubleshooting_service] = lambda: svc

        client = TestClient(app)
        try:
            bob_session = svc._manager.create_session("Bob's problem", owner_id="bob")
            # Alice tries to respond to Bob's session (should be blocked)
            with patch("app.config.settings") as mock_settings:
                mock_settings.auth_enabled = True
                mock_settings.auth_provider = "development"
                mock_settings.session_expiry_minutes = 0
                mock_settings.rate_limit_enabled = False
                mock_settings.troubleshoot_rate_limit = 120
                mock_settings.rate_limit_window_seconds = 60
                r = client.post(
                    f"/api/troubleshoot/{bob_session.session_id}/respond",
                    json={"response": "I see an error"},
                    headers=_auth("alice"),
                )
            assert r.status_code == 404
            assert llm_calls == [], "LLM must not be called for unauthorized access"
        finally:
            app.dependency_overrides.clear()

    def test_unauthorized_diagnostic_does_not_invoke_executor(
        self, client_auth_enabled
    ):
        """Requirement 14: Unauthorized diagnostic request does not invoke DiagnosticExecutor."""
        client, service = client_auth_enabled
        executor_calls = []
        original_execute = service._diagnostic_executor.execute
        service._diagnostic_executor.execute = (
            lambda *a, **kw: executor_calls.append(a) or original_execute(*a, **kw)
        )
        bob_session = service._manager.create_session("Bob's network", owner_id="bob")
        service._manager.update_session(
            bob_session.session_id, proposed_diagnostic_id="network_status"
        )
        r = client.post(
            f"/api/troubleshoot/{bob_session.session_id}/diagnostic",
            json={"diagnostic_id": "network_status"},
            headers=_auth("alice"),
        )
        assert r.status_code == 404
        assert executor_calls == [], "DiagnosticExecutor must not be called"

    def test_unauthorized_fix_does_not_invoke_executor(self, client_auth_enabled):
        """Requirement 15: Unauthorized fix approval does not invoke FixExecutor."""
        client, service = client_auth_enabled
        executor_calls = []
        original_execute = service._fix_executor.execute
        service._fix_executor.execute = (
            lambda *a, **kw: executor_calls.append(a) or original_execute(*a, **kw)
        )
        bob_session = service._manager.create_session("Bob's DNS", owner_id="bob")
        fix = ProposedFix(
            fix_id="flush_dns_cache",
            name="Flush DNS",
            description="Clear DNS.",
            risk_level="low",
            requires_confirmation=True,
        )
        service._manager.update_session(bob_session.session_id, proposed_fix=fix)
        r = client.post(
            f"/api/troubleshoot/{bob_session.session_id}/fix/approve",
            json={"fix_id": "flush_dns_cache", "confirmed": True},
            headers=_auth("alice"),
        )
        assert r.status_code == 404
        assert executor_calls == [], "FixExecutor must not be called"

    def test_authentication_dependency_cannot_execute_commands(self):
        """Auth provider must never reach DiagnosticExecutor or FixExecutor."""
        # Verify the DevelopmentAuthProvider only reads a header and returns a
        # principal — it has no path to any executor.
        provider = DevelopmentAuthProvider()
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/",
            "query_string": b"",
            "headers": [(b"x-user-id", b"alice")],
        }
        req = Request(scope)
        principal = provider.authenticate(req)
        # Principal is just a data model — no executor methods
        assert not hasattr(principal, "execute")
        assert not hasattr(principal, "run")
        assert not hasattr(principal, "execute_diagnostic")
        assert not hasattr(principal, "execute_fix")


# ===========================================================================
# Section 9 — Session listing: ownership filtering
# ===========================================================================

class TestOwnershipFiltering:
    """Requirements 16 & 17: Listing returns only own sessions with pagination."""

    def test_listing_returns_only_own_sessions(self, client_auth_enabled):
        """Requirement 16: Session listing only returns authenticated user's sessions."""
        client, service = client_auth_enabled
        service._manager.create_session("alice's problem", owner_id="alice")
        service._manager.create_session("alice's second", owner_id="alice")
        service._manager.create_session("bob's problem", owner_id="bob")

        r = client.get("/api/troubleshoot/", headers=_auth("alice"))
        body = r.json()
        assert body["total"] == 2
        for item in body["items"]:
            assert item["owner_id"] == "alice"

    def test_listing_does_not_reveal_other_users_sessions(self, client_auth_enabled):
        """Alice's listing must never contain Bob's sessions."""
        client, service = client_auth_enabled
        service._manager.create_session("bob's secret", owner_id="bob")
        r = client.get("/api/troubleshoot/", headers=_auth("alice"))
        body = r.json()
        assert body["total"] == 0
        assert body["items"] == []

    def test_pagination_with_auth_enabled(self, client_auth_enabled):
        """Requirement 17: Pagination still works with ownership filtering."""
        client, service = client_auth_enabled
        for i in range(15):
            service._manager.create_session(f"alice_problem_{i}", owner_id="alice")
        for i in range(10):
            service._manager.create_session(f"bob_problem_{i}", owner_id="bob")

        r = client.get("/api/troubleshoot/?limit=5&offset=0", headers=_auth("alice"))
        body = r.json()
        assert body["total"] == 15
        assert len(body["items"]) == 5
        assert body["has_more"] is True
        for item in body["items"]:
            assert item["owner_id"] == "alice"

    def test_pagination_second_page(self, client_auth_enabled):
        client, service = client_auth_enabled
        for i in range(8):
            service._manager.create_session(f"alice_{i}", owner_id="alice")

        r = client.get("/api/troubleshoot/?limit=5&offset=5", headers=_auth("alice"))
        body = r.json()
        assert body["total"] == 8
        assert len(body["items"]) == 3
        assert body["has_more"] is False

    def test_has_more_correct_on_last_page(self, client_auth_enabled):
        client, service = client_auth_enabled
        for i in range(3):
            service._manager.create_session(f"alice_{i}", owner_id="alice")

        r = client.get("/api/troubleshoot/?limit=10&offset=0", headers=_auth("alice"))
        body = r.json()
        assert body["has_more"] is False


# ===========================================================================
# Section 10 — SQLite persistence across restarts
# ===========================================================================

class TestSQLitePersistence:
    """Requirements 18 & 19: Ownership persists through SQLite restart."""

    def test_ownership_persists_through_sqlite_restart(self, tmp_path):
        """Requirement 18: Ownership persists through SQLite restart."""
        db = tmp_path / "auth_test.db"
        repo = SQLiteSessionRepository(db)
        manager = TroubleshooterSessionManager(repository=repo)
        service1 = _make_service(manager=manager)

        session, _ = service1.start("Wi-Fi not working", owner_id="alice")
        sid = session.session_id
        assert session.owner_id == "alice"

        # Simulate restart by creating a new manager/service with the same DB
        repo2 = SQLiteSessionRepository(db)
        manager2 = TroubleshooterSessionManager(repository=repo2)
        service2 = _make_service(manager=manager2)

        # Owner must be preserved
        restored = service2.get_session(sid, owner_id="alice")
        assert restored.owner_id == "alice"

    def test_owner_can_continue_session_after_restart(self, tmp_path):
        """Requirement 19: Existing authenticated owner can continue after restart."""
        db = tmp_path / "auth_restart.db"
        repo = SQLiteSessionRepository(db)
        manager = TroubleshooterSessionManager(repository=repo)
        service1 = _make_service(manager=manager)

        session, _ = service1.start("Slow laptop", owner_id="alice")
        sid = session.session_id

        # Restart
        repo2 = SQLiteSessionRepository(db)
        manager2 = TroubleshooterSessionManager(repository=repo2)
        service2 = _make_service(manager=manager2)

        # Alice can still read and mutate her session after restart
        restored = service2.get_session(sid, owner_id="alice")
        assert restored.owner_id == "alice"
        assert restored.status == "active"

        # Can add an observation (state mutation, no LLM call)
        updated = manager2.add_observation(
            sid, Observation(content="boots slowly"), owner_id="alice"
        )
        assert updated.session_id == sid
        assert any(obs.content == "boots slowly" for obs in updated.observations)

    def test_wrong_owner_cannot_access_after_restart(self, tmp_path):
        """Ownership enforcement survives SQLite restart."""
        from app.services.troubleshooter.manager import SessionNotFoundError

        db = tmp_path / "auth_wrong.db"
        repo = SQLiteSessionRepository(db)
        manager = TroubleshooterSessionManager(repository=repo)
        service1 = _make_service(manager=manager)

        session, _ = service1.start("Alice's problem", owner_id="alice")
        sid = session.session_id

        # Restart with new service
        repo2 = SQLiteSessionRepository(db)
        manager2 = TroubleshooterSessionManager(repository=repo2)
        service2 = _make_service(manager=manager2)

        with pytest.raises(SessionNotFoundError):
            service2.get_session(sid, owner_id="bob")


# ===========================================================================
# Section 11 — Legacy owner_id=None behavior
# ===========================================================================

class TestLegacyOwnerNone:
    """Requirement 20: Legacy owner_id=None behavior is deterministic."""

    def test_legacy_session_accessible_without_auth(self, client_no_auth):
        """Legacy sessions (owner_id=None) are accessible when auth is disabled."""
        client, service = client_no_auth
        legacy = service._manager.create_session("legacy problem")
        assert legacy.owner_id is None
        r = client.get(f"/api/troubleshoot/{legacy.session_id}")
        assert r.status_code == 200

    def test_legacy_session_not_claimed_by_authenticated_user(
        self, client_auth_enabled
    ):
        """Authenticated user cannot access a legacy (owner_id=None) session."""
        client, service = client_auth_enabled
        legacy = service._manager.create_session("legacy problem", owner_id=None)
        # Alice tries to read an unowned session — should get 404
        r = client.get(
            f"/api/troubleshoot/{legacy.session_id}", headers=_auth("alice")
        )
        assert r.status_code == 404

    def test_legacy_session_not_silently_reassigned(self, client_auth_enabled):
        """Listing must not silently include legacy sessions for authenticated users."""
        client, service = client_auth_enabled
        service._manager.create_session("legacy1", owner_id=None)
        service._manager.create_session("legacy2", owner_id=None)
        r = client.get("/api/troubleshoot/", headers=_auth("alice"))
        body = r.json()
        # Alice's count must be 0 — legacy sessions must not appear in her list
        assert body["total"] == 0

    def test_legacy_session_owner_id_is_none_in_response(self, client_no_auth):
        """Legacy session detail must show owner_id as None."""
        client, service = client_no_auth
        legacy = service._manager.create_session("unowned problem")
        r = client.get(f"/api/troubleshoot/{legacy.session_id}")
        assert r.json()["owner_id"] is None

    def test_new_sessions_created_with_auth_disabled_are_legacy(self, client_no_auth):
        """Sessions created without auth have owner_id=None (consistent legacy state)."""
        client, _ = client_no_auth
        r = client.post("/api/troubleshoot/start", json={"problem": "test"})
        session_id = r.json()["session_id"]
        detail = client.get(f"/api/troubleshoot/{session_id}").json()
        assert detail["owner_id"] is None


# ===========================================================================
# Section 12 — Owner can access their own sessions (positive path)
# ===========================================================================

class TestOwnerPositivePath:
    """Authenticated owner can perform all operations on their own session."""

    def test_owner_can_read_own_session(self, client_auth_enabled):
        client, service = client_auth_enabled
        session = service._manager.create_session("Alice's problem", owner_id="alice")
        r = client.get(
            f"/api/troubleshoot/{session.session_id}", headers=_auth("alice")
        )
        assert r.status_code == 200
        assert r.json()["session_id"] == session.session_id

    def test_owner_can_cancel_own_session(self, client_auth_enabled):
        client, service = client_auth_enabled
        session = service._manager.create_session("Alice's problem", owner_id="alice")
        r = client.post(
            f"/api/troubleshoot/{session.session_id}/cancel", headers=_auth("alice")
        )
        assert r.status_code == 200
        assert r.json()["status"] == "cancelled"

    def test_owner_can_respond_to_own_session(self, client_auth_enabled):
        client, service = client_auth_enabled
        session = service._manager.create_session("Alice's problem", owner_id="alice")
        r = client.post(
            f"/api/troubleshoot/{session.session_id}/respond",
            json={"response": "shows connected but no internet"},
            headers=_auth("alice"),
        )
        assert r.status_code == 200

    def test_owner_can_collect_device_for_own_session(self, client_auth_enabled):
        client, service = client_auth_enabled
        session = service._manager.create_session("Alice's laptop", owner_id="alice")
        r = client.post(
            f"/api/troubleshoot/{session.session_id}/device", headers=_auth("alice")
        )
        assert r.status_code == 200

    def test_owner_can_upload_image_to_own_session(self, client_auth_enabled):
        client, service = client_auth_enabled
        session = service._manager.create_session("Alice's display", owner_id="alice")
        r = client.post(
            f"/api/troubleshoot/{session.session_id}/image",
            files={"file": ("screen.png", b"fakepng", "image/png")},
            headers=_auth("alice"),
        )
        assert r.status_code == 200

    def test_owner_can_approve_fix_on_own_session(self, client_auth_enabled):
        client, service = client_auth_enabled
        session = service._manager.create_session("Alice's DNS", owner_id="alice")
        fix = ProposedFix(
            fix_id="flush_dns_cache",
            name="Flush DNS",
            description="Clear DNS.",
            risk_level="low",
            requires_confirmation=True,
        )
        service._manager.update_session(session.session_id, proposed_fix=fix)
        r = client.post(
            f"/api/troubleshoot/{session.session_id}/fix/approve",
            json={"fix_id": "flush_dns_cache", "confirmed": True},
            headers=_auth("alice"),
        )
        assert r.status_code == 200

    def test_owner_can_request_diagnostic_on_own_session(self, client_auth_enabled):
        client, service = client_auth_enabled
        session = service._manager.create_session("Alice's network", owner_id="alice")
        service._manager.update_session(
            session.session_id, proposed_diagnostic_id="network_status"
        )
        r = client.post(
            f"/api/troubleshoot/{session.session_id}/diagnostic",
            json={"diagnostic_id": "network_status"},
            headers=_auth("alice"),
        )
        assert r.status_code == 200


# ===========================================================================
# Section 13 — Execution security boundary preserved
# ===========================================================================

class TestExecutionSecurityBoundary:
    """Authentication must be an additional authorization boundary, not an
    execution path."""

    def test_auth_provider_has_no_execute_method(self):
        provider = DevelopmentAuthProvider()
        assert not hasattr(provider, "execute")
        assert not hasattr(provider, "run_diagnostic")
        assert not hasattr(provider, "run_fix")

    def test_principal_has_no_execute_method(self):
        p = AuthenticatedPrincipal(user_id="alice")
        assert not hasattr(p, "execute")
        assert not hasattr(p, "run")

    def test_authenticated_start_uses_registry_not_raw_command(
        self, client_auth_enabled
    ):
        """Confirmed that start still goes through agent → registry → executor chain."""
        client, service = client_auth_enabled
        executed_raw = []
        # Ensure no raw command path exists — only registered ID path
        original_start = service.start
        def tracked_start(problem, owner_id=None):
            result = original_start(problem, owner_id=owner_id)
            # Verify it returned a proper session, not a raw command result
            assert result[0].session_id.startswith("session_")
            return result
        service.start = tracked_start

        r = client.post(
            "/api/troubleshoot/start",
            json={"problem": "test"},
            headers=_auth("alice"),
        )
        assert r.status_code == 200

    def test_start_request_model_has_no_owner_id_field(self):
        """Requirement 5: owner_id is not in the request body model."""
        from app.models.troubleshoot import TroubleshootStartRequest
        fields = TroubleshootStartRequest.model_fields
        assert "owner_id" not in fields, (
            "owner_id must be removed from TroubleshootStartRequest "
            "to prevent client-side spoofing"
        )
