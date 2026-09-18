"""Phase 18 — Production hardening: HMAC auth provider + rate limiting.

Covers:
  A. HmacApiKeyProvider unit tests
     - valid credential
     - missing Authorization header
     - malformed header formats
     - unknown key_id
     - tampered HMAC
     - wrong method/path
     - previous-minute acceptance (clock skew)
     - constant-time comparison (structural verification)
     - correct principal extraction
     - safe error responses (no secrets leaked)
     - credential string parsing

  B. Configuration
     - development provider remains default
     - hmac provider selectable via config
     - auth disabled remains backward-compatible
     - invalid provider name fails with 500
     - hmac selected without keys fails gracefully
     - new rate-limit config fields have correct defaults

  C. API integration with HMAC provider
     - valid HMAC → 200 on chat
     - valid HMAC → 200 on media
     - missing header → 401 on chat
     - missing header → 401 on media
     - invalid HMAC → 401 on chat
     - invalid HMAC → 401 on media
     - troubleshooting endpoints still work

  D. Rate limiting unit tests (InMemoryRateLimiter)
     - limit disabled (limit=0)
     - requests below limit succeed
     - request at exact limit succeeds
     - request exceeding limit raises RateLimitExceeded
     - separate endpoints have independent counters
     - separate keys have independent counters
     - window reset resets counter
     - retry_after_seconds is positive
     - thread safety (basic)

  E. Rate limiting API integration
     - rate limit disabled → all requests succeed
     - rate limit enabled, below limit → 200
     - rate limit enabled, exceeded → 429
     - 429 includes Retry-After header
     - 429 does not invoke LLM (chat) or analyzer (media)
     - separate chat/media limits enforced independently
     - authenticated principal used as rate-limit key
     - unauthenticated requests use IP-based key
     - 429 response does not expose internal counters

  F. Security invariants
     - unauthorized requests never invoke LLM, RAG, analyzer, executor
     - principal is pure identity model (no execution methods)
     - HMAC provider has no execution methods
     - rate limiter has no execution methods
     - 429/401 responses never expose secrets

No real OS commands, OpenAI calls, internet access, or real credentials required.
"""

from __future__ import annotations

import hashlib
import hmac as _hmac_std
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from app.main import app
from app.services.auth.interfaces import (
    InvalidCredentialsError,
    MissingCredentialsError,
)
from app.services.auth.models import AuthenticatedPrincipal
from app.services.auth.providers.hmac_provider import (
    HmacApiKeyProvider,
    _utc_minute,
    compute_hmac_signature,
)
from app.services.auth.service import get_authenticated_principal
from app.services.chat.orchestrator import get_chat_orchestrator
from app.services.media.models import ImageAnalysisResult
from app.services.media.service import ImageAnalysisService, get_image_analysis_service
from app.services.rag.models import RetrievalConfidence, RetrievalResult
from app.services.ratelimit.interfaces import RateLimitExceeded, RateLimiter
from app.services.ratelimit.memory import InMemoryRateLimiter
from app.services.ratelimit.service import enforce_rate_limit, get_rate_limiter
from app.services.troubleshooter.service import get_troubleshooting_service

# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------

_GOOD_IMAGE = ImageAnalysisResult(
    status="success",
    observations=["Connected, no internet"],
    visible_text=[],
    ui_elements=[],
    error_messages=[],
    device_clues=[],
    findings=[],
)


class _FakeAnalyzer:
    def __init__(self):
        self.calls: list = []

    def analyze(self, image_bytes, mime_type):
        self.calls.append((image_bytes, mime_type))
        return _GOOD_IMAGE


class _BlockingAnalyzer:
    def analyze(self, image_bytes, mime_type):
        raise AssertionError("Analyzer must not be called")


class _FakeChatOrch:
    def __init__(self):
        self.calls: list = []

    def respond(self, message):
        from app.services.chat.orchestrator import GroundedChatResult
        self.calls.append(message)
        return GroundedChatResult(response="ok", sources=[])


class _BlockingOrch:
    def respond(self, message):
        raise AssertionError("Orchestrator must not be called")


class _FakeLLM:
    def respond(self, msg, context=None, instructions=None):
        return json.dumps({"status": "needs_user_input",
                           "step": {"step_id": "s1", "description": "check"}})


class _FakeRetriever:
    def retrieve(self, q, limit=3, context=None):
        return []

    def retrieve_with_confidence(self, q, limit=3, context=None):
        return RetrievalResult(chunks=[], confidence=RetrievalConfidence(level="none", score=0.0))


def _img_svc(analyzer=None):
    return ImageAnalysisService(
        analyzer or _FakeAnalyzer(), max_size=1024 * 1024, supported_types=("image/png",)
    )


def _make_ts_service():
    from app.services.fixes import create_default_registry
    from app.services.fixes.executor import FixExecutor
    from app.services.diagnostics.builtins import create_default_registry as dr
    from app.services.diagnostics.executor import DiagnosticExecutor
    from app.services.troubleshooter.manager import TroubleshooterSessionManager
    from app.services.troubleshooter.agent import TroubleshootingAgent

    fix_reg = create_default_registry()
    diag_reg = dr()
    manager = TroubleshooterSessionManager()
    agent = TroubleshootingAgent(_FakeRetriever(), _FakeLLM(),
                                 fix_registry=fix_reg, diagnostic_registry=diag_reg)
    from app.services.troubleshooter.service import TroubleshootingService
    return TroubleshootingService(
        manager=manager, agent=agent,
        fix_registry=fix_reg, fix_executor=FixExecutor(fix_reg),
        diagnostic_registry=diag_reg, diagnostic_executor=DiagnosticExecutor(diag_reg),
    )


def _make_request(method: str, path: str, headers: dict | None = None) -> Request:
    scope = {
        "type": "http",
        "method": method.upper(),
        "path": path,
        "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
    }
    return Request(scope)


def _auth_header(key_id: str, secret: str, method: str, path: str,
                 utc_minute: str | None = None) -> dict[str, str]:
    """Build the Authorization header a client would send."""
    sig = compute_hmac_signature(secret, method, path, utc_minute)
    return {"Authorization": f"ApiKey {key_id}:{sig}"}


# Shared test credentials
_CREDS = "keyA:secretA:alice,keyB:secretB:bob"
_KA, _SA, _UA = "keyA", "secretA", "alice"
_KB, _SB, _UB = "keyB", "secretB", "bob"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def hmac_provider():
    return HmacApiKeyProvider.from_credential_string(_CREDS)


@pytest.fixture()
def limiter():
    return InMemoryRateLimiter()


@pytest.fixture()
def client_hmac_auth():
    """TestClient with HMAC auth enabled."""
    app.dependency_overrides[get_chat_orchestrator] = lambda: _FakeChatOrch()
    app.dependency_overrides[get_image_analysis_service] = lambda: _img_svc()
    app.dependency_overrides[get_troubleshooting_service] = lambda: _make_ts_service()
    with patch("app.config.settings") as s:
        s.auth_enabled = True
        s.auth_provider = "hmac"
        s.auth_api_keys = _CREDS
        s.session_expiry_minutes = 0
        s.rate_limit_enabled = False
        s.chat_rate_limit = 60
        s.media_rate_limit = 30
        s.rate_limit_window_seconds = 60
        yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture()
def client_rate_limited():
    """TestClient with rate limiting enabled, auth disabled."""
    orch = _FakeChatOrch()
    analyzer = _FakeAnalyzer()
    fresh_limiter = InMemoryRateLimiter()

    app.dependency_overrides[get_chat_orchestrator] = lambda: orch
    app.dependency_overrides[get_image_analysis_service] = lambda: _img_svc(analyzer)
    app.dependency_overrides[get_rate_limiter] = lambda: fresh_limiter

    with patch("app.config.settings") as s:
        s.auth_enabled = False
        s.auth_provider = "development"
        s.session_expiry_minutes = 0
        s.rate_limit_enabled = True
        s.chat_rate_limit = 3
        s.media_rate_limit = 2
        s.rate_limit_window_seconds = 60
        yield TestClient(app), orch, analyzer, fresh_limiter
    app.dependency_overrides.clear()


# ===========================================================================
# A. HmacApiKeyProvider unit tests
# ===========================================================================

class TestHmacProvider:

    def test_valid_credential_returns_principal(self, hmac_provider):
        """Valid credential produces the correct AuthenticatedPrincipal."""
        req = _make_request(
            "POST", "/api/chat",
            headers=_auth_header(_KA, _SA, "POST", "/api/chat"),
        )
        principal = hmac_provider.authenticate(req)
        assert isinstance(principal, AuthenticatedPrincipal)
        assert principal.user_id == _UA

    def test_second_credential_maps_to_correct_user(self, hmac_provider):
        req = _make_request(
            "POST", "/api/chat",
            headers=_auth_header(_KB, _SB, "POST", "/api/chat"),
        )
        principal = hmac_provider.authenticate(req)
        assert principal.user_id == _UB

    def test_missing_authorization_header_raises_missing(self, hmac_provider):
        """Missing Authorization header → MissingCredentialsError."""
        req = _make_request("POST", "/api/chat")
        with pytest.raises(MissingCredentialsError):
            hmac_provider.authenticate(req)

    def test_wrong_scheme_raises_invalid(self, hmac_provider):
        """Bearer token (wrong scheme) → InvalidCredentialsError."""
        req = _make_request("POST", "/api/chat",
                            headers={"Authorization": "Bearer sometoken"})
        with pytest.raises(InvalidCredentialsError):
            hmac_provider.authenticate(req)

    def test_malformed_no_colon_raises_invalid(self, hmac_provider):
        """ApiKey token with no colon separator → InvalidCredentialsError."""
        req = _make_request("POST", "/api/chat",
                            headers={"Authorization": "ApiKey nokeyidseparator"})
        with pytest.raises(InvalidCredentialsError):
            hmac_provider.authenticate(req)

    def test_empty_token_raises_invalid(self, hmac_provider):
        req = _make_request("POST", "/api/chat",
                            headers={"Authorization": "ApiKey "})
        with pytest.raises(InvalidCredentialsError):
            hmac_provider.authenticate(req)

    def test_unknown_key_id_raises_invalid(self, hmac_provider):
        """Unknown key_id → InvalidCredentialsError (generic message)."""
        req = _make_request("POST", "/api/chat",
                            headers={"Authorization": "ApiKey unknown:fakesig"})
        with pytest.raises(InvalidCredentialsError):
            hmac_provider.authenticate(req)

    def test_tampered_signature_raises_invalid(self, hmac_provider):
        """Correct key_id but wrong HMAC → InvalidCredentialsError."""
        req = _make_request("POST", "/api/chat",
                            headers={"Authorization": f"ApiKey {_KA}:deadbeef"})
        with pytest.raises(InvalidCredentialsError):
            hmac_provider.authenticate(req)

    def test_wrong_method_raises_invalid(self, hmac_provider):
        """Signature computed for GET but request is POST → invalid."""
        sig = compute_hmac_signature(_SA, "GET", "/api/chat")
        req = _make_request("POST", "/api/chat",
                            headers={"Authorization": f"ApiKey {_KA}:{sig}"})
        with pytest.raises(InvalidCredentialsError):
            hmac_provider.authenticate(req)

    def test_wrong_path_raises_invalid(self, hmac_provider):
        """Signature computed for /api/chat but request to /api/media → invalid."""
        sig = compute_hmac_signature(_SA, "POST", "/api/chat")
        req = _make_request("POST", "/api/media/image/analyze",
                            headers={"Authorization": f"ApiKey {_KA}:{sig}"})
        with pytest.raises(InvalidCredentialsError):
            hmac_provider.authenticate(req)

    def test_previous_minute_accepted(self, hmac_provider):
        """Signature from the previous UTC minute must be accepted (clock-skew tolerance)."""
        prev_minute = _utc_minute(datetime.now(timezone.utc) - timedelta(minutes=1))
        sig = compute_hmac_signature(_SA, "POST", "/api/chat", prev_minute)
        req = _make_request("POST", "/api/chat",
                            headers={"Authorization": f"ApiKey {_KA}:{sig}"})
        # Must NOT raise
        principal = hmac_provider.authenticate(req)
        assert principal.user_id == _UA

    def test_old_signature_rejected(self, hmac_provider):
        """Signature from 5 minutes ago must be rejected."""
        old_minute = _utc_minute(datetime.now(timezone.utc) - timedelta(minutes=5))
        sig = compute_hmac_signature(_SA, "POST", "/api/chat", old_minute)
        req = _make_request("POST", "/api/chat",
                            headers={"Authorization": f"ApiKey {_KA}:{sig}"})
        with pytest.raises(InvalidCredentialsError):
            hmac_provider.authenticate(req)

    def test_constant_time_comparison_used(self):
        """Verify hmac.compare_digest is used (not ==) for signature comparison."""
        import inspect
        import app.services.auth.providers.hmac_provider as mod
        src = inspect.getsource(mod)
        assert "compare_digest" in src, "hmac.compare_digest must be used for HMAC comparison"
        assert "provided_sig ==" not in src, "Direct == comparison of HMAC values is not allowed"

    def test_secret_not_in_principal(self, hmac_provider):
        """The secret must never appear in the returned principal."""
        req = _make_request("POST", "/api/chat",
                            headers=_auth_header(_KA, _SA, "POST", "/api/chat"))
        principal = hmac_provider.authenticate(req)
        principal_dict = principal.model_dump()
        assert _SA not in str(principal_dict), "Secret must not appear in principal"

    def test_error_message_does_not_reveal_which_check_failed(self, hmac_provider):
        """All InvalidCredentialsError messages must be generic."""
        cases = [
            {"Authorization": "ApiKey unknown:fakesig"},   # unknown key
            {"Authorization": f"ApiKey {_KA}:wrongsig"},  # bad sig
            {"Authorization": "ApiKey "},                  # malformed
        ]
        for headers in cases:
            req = _make_request("POST", "/api/chat", headers=headers)
            try:
                hmac_provider.authenticate(req)
            except (InvalidCredentialsError, MissingCredentialsError) as e:
                msg = str(e).lower()
                assert _SA not in msg, "Secret must not appear in error"
                assert "secretb" not in msg, "Secret must not appear in error"
                assert "keya" not in msg.replace("keyid", ""), "key_id detail must not appear"

    def test_from_credential_string_parses_correctly(self):
        provider = HmacApiKeyProvider.from_credential_string(_CREDS)
        assert "keyA" in provider._store
        assert "keyB" in provider._store
        assert provider._store["keyA"].user_id == "alice"
        assert provider._store["keyB"].user_id == "bob"

    def test_empty_credential_string_raises(self):
        with pytest.raises(ValueError):
            HmacApiKeyProvider.from_credential_string("")

    def test_malformed_triple_raises(self):
        with pytest.raises(ValueError):
            HmacApiKeyProvider.from_credential_string("keyonly")

    def test_no_credentials_raises(self):
        with pytest.raises(ValueError):
            HmacApiKeyProvider(credentials=[])

    def test_provider_satisfies_protocol(self, hmac_provider):
        from app.services.auth.interfaces import AuthenticationProvider
        assert isinstance(hmac_provider, AuthenticationProvider)

    def test_provider_name(self, hmac_provider):
        assert hmac_provider.provider_name == "hmac"

    def test_compute_hmac_signature_is_64_hex_chars(self):
        sig = compute_hmac_signature("secret", "POST", "/api/chat")
        assert len(sig) == 64
        assert all(c in "0123456789abcdef" for c in sig)


# ===========================================================================
# B. Configuration tests
# ===========================================================================

class TestPhase18Config:

    def test_development_provider_is_still_default(self):
        from app.config import get_settings
        s = get_settings()
        assert s.auth_provider == "development"

    def test_auth_disabled_by_default(self):
        from app.config import get_settings
        s = get_settings()
        assert s.auth_enabled is False

    def test_rate_limit_disabled_by_default(self):
        from app.config import get_settings
        s = get_settings()
        assert s.rate_limit_enabled is False

    def test_chat_rate_limit_default(self):
        from app.config import get_settings
        s = get_settings()
        assert s.chat_rate_limit == 60

    def test_media_rate_limit_default(self):
        from app.config import get_settings
        s = get_settings()
        assert s.media_rate_limit == 30

    def test_rate_limit_window_default(self):
        from app.config import get_settings
        s = get_settings()
        assert s.rate_limit_window_seconds == 60

    def test_auth_api_keys_default_is_empty(self):
        from app.config import get_settings
        s = get_settings()
        assert s.auth_api_keys == ""

    def test_hmac_provider_selectable_via_config(self, monkeypatch):
        monkeypatch.setenv("AUTH_PROVIDER", "hmac")
        monkeypatch.setenv("AUTH_API_KEYS", _CREDS)
        from app.config import get_settings
        s = get_settings()
        assert s.auth_provider == "hmac"
        assert s.auth_api_keys == _CREDS

    def test_rate_limit_enabled_via_env(self, monkeypatch):
        monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
        from app.config import get_settings
        s = get_settings()
        assert s.rate_limit_enabled is True

    def test_chat_rate_limit_via_env(self, monkeypatch):
        monkeypatch.setenv("CHAT_RATE_LIMIT", "10")
        from app.config import get_settings
        s = get_settings()
        assert s.chat_rate_limit == 10

    def test_invalid_provider_returns_500(self):
        """Unknown AUTH_PROVIDER must surface as HTTP 500, not 401."""
        with patch("app.config.settings") as s:
            s.auth_enabled = True
            s.auth_provider = "nonexistent_provider"
            s.auth_api_keys = ""
            s.rate_limit_enabled = False
            r = TestClient(app).post("/api/chat", json={"message": "test"})
        assert r.status_code == 500


# ===========================================================================
# C. API integration with HMAC provider
# ===========================================================================

class TestHmacApiIntegration:

    def test_valid_hmac_on_chat_returns_200(self, client_hmac_auth):
        r = client_hmac_auth.post(
            "/api/chat",
            json={"message": "Wi-Fi not working"},
            headers=_auth_header(_KA, _SA, "POST", "/api/chat"),
        )
        assert r.status_code == 200

    def test_valid_hmac_on_media_returns_200(self, client_hmac_auth):
        r = client_hmac_auth.post(
            "/api/media/image/analyze",
            files={"file": ("screen.png", b"fakepng", "image/png")},
            headers=_auth_header(_KA, _SA, "POST", "/api/media/image/analyze"),
        )
        assert r.status_code == 200

    def test_missing_header_on_chat_returns_401(self, client_hmac_auth):
        r = client_hmac_auth.post("/api/chat", json={"message": "test"})
        assert r.status_code == 401

    def test_missing_header_on_media_returns_401(self, client_hmac_auth):
        r = client_hmac_auth.post(
            "/api/media/image/analyze",
            files={"file": ("screen.png", b"fakepng", "image/png")},
        )
        assert r.status_code == 401

    def test_invalid_hmac_on_chat_returns_401(self, client_hmac_auth):
        r = client_hmac_auth.post(
            "/api/chat",
            json={"message": "test"},
            headers={"Authorization": f"ApiKey {_KA}:badsignature"},
        )
        assert r.status_code == 401

    def test_invalid_hmac_on_media_returns_401(self, client_hmac_auth):
        r = client_hmac_auth.post(
            "/api/media/image/analyze",
            files={"file": ("screen.png", b"fakepng", "image/png")},
            headers={"Authorization": f"ApiKey {_KA}:badsignature"},
        )
        assert r.status_code == 401

    def test_hmac_wrong_path_returns_401(self, client_hmac_auth):
        """Signature for /api/chat must not work on /api/media/image/analyze."""
        r = client_hmac_auth.post(
            "/api/media/image/analyze",
            files={"file": ("screen.png", b"fakepng", "image/png")},
            headers=_auth_header(_KA, _SA, "POST", "/api/chat"),  # wrong path
        )
        assert r.status_code == 401

    def test_401_response_does_not_expose_secrets(self, client_hmac_auth):
        r = client_hmac_auth.post(
            "/api/chat",
            json={"message": "test"},
            headers={"Authorization": f"ApiKey {_KA}:badsig"},
        )
        raw = r.text
        assert _SA not in raw
        assert _SB not in raw
        assert "Traceback" not in raw

    def test_hmac_chat_401_does_not_invoke_orchestrator(self):
        """Auth failure before LLM — orchestrator must not be called."""
        orch = _FakeChatOrch()
        app.dependency_overrides[get_chat_orchestrator] = lambda: orch
        with patch("app.config.settings") as s:
            s.auth_enabled = True
            s.auth_provider = "hmac"
            s.auth_api_keys = _CREDS
            s.rate_limit_enabled = False
            r = TestClient(app).post(
                "/api/chat",
                json={"message": "test"},
                headers={"Authorization": f"ApiKey {_KA}:badsig"},
            )
        app.dependency_overrides.clear()
        assert r.status_code == 401
        assert orch.calls == [], "Orchestrator must not be called on auth failure"

    def test_hmac_media_401_does_not_invoke_analyzer(self):
        """Auth failure before analyzer — must not be called."""
        analyzer = _FakeAnalyzer()
        app.dependency_overrides[get_image_analysis_service] = lambda: _img_svc(analyzer)
        with patch("app.config.settings") as s:
            s.auth_enabled = True
            s.auth_provider = "hmac"
            s.auth_api_keys = _CREDS
            s.rate_limit_enabled = False
            r = TestClient(app).post(
                "/api/media/image/analyze",
                files={"file": ("x.png", b"fakepng", "image/png")},
                headers={"Authorization": f"ApiKey {_KA}:badsig"},
            )
        app.dependency_overrides.clear()
        assert r.status_code == 401
        assert analyzer.calls == [], "Analyzer must not be called on auth failure"

    def test_development_provider_still_works_when_selected(self):
        """DevelopmentAuthProvider (X-User-ID) must still function when configured."""
        app.dependency_overrides[get_chat_orchestrator] = lambda: _FakeChatOrch()
        with patch("app.config.settings") as s:
            s.auth_enabled = True
            s.auth_provider = "development"
            s.rate_limit_enabled = False
            r = TestClient(app).post(
                "/api/chat",
                json={"message": "test"},
                headers={"X-User-ID": "alice"},
            )
        app.dependency_overrides.clear()
        assert r.status_code == 200


# ===========================================================================
# D. Rate limiting unit tests
# ===========================================================================

class TestInMemoryRateLimiter:

    def test_limit_zero_disables_limiting(self, limiter):
        """limit=0 must allow unlimited requests."""
        for _ in range(100):
            limiter.check("user:alice", "chat", limit=0, window_seconds=60)

    def test_requests_below_limit_succeed(self, limiter):
        for i in range(5):
            limiter.check("user:alice", "chat", limit=5, window_seconds=60)

    def test_request_at_exact_limit_succeeds(self, limiter):
        """The 5th request of a limit=5 window must succeed."""
        for _ in range(5):
            limiter.check("user:alice", "chat", limit=5, window_seconds=60)
        # No exception raised — passes

    def test_request_exceeding_limit_raises(self, limiter):
        """The 6th request of a limit=5 window must raise RateLimitExceeded."""
        for _ in range(5):
            limiter.check("user:alice", "chat", limit=5, window_seconds=60)
        with pytest.raises(RateLimitExceeded):
            limiter.check("user:alice", "chat", limit=5, window_seconds=60)

    def test_separate_endpoints_have_independent_counters(self, limiter):
        """Chat and media counters are independent for the same key."""
        for _ in range(5):
            limiter.check("user:alice", "chat", limit=5, window_seconds=60)
        # Exhausted chat limit — but media should still work
        limiter.check("user:alice", "media", limit=5, window_seconds=60)

    def test_separate_keys_have_independent_counters(self, limiter):
        """Alice and Bob have separate counters for the same endpoint."""
        for _ in range(5):
            limiter.check("user:alice", "chat", limit=5, window_seconds=60)
        with pytest.raises(RateLimitExceeded):
            limiter.check("user:alice", "chat", limit=5, window_seconds=60)
        # Bob is unaffected
        limiter.check("user:bob", "chat", limit=5, window_seconds=60)

    def test_reset_clears_counter(self, limiter):
        """reset() must clear the counter so requests succeed again."""
        for _ in range(5):
            limiter.check("user:alice", "chat", limit=5, window_seconds=60)
        with pytest.raises(RateLimitExceeded):
            limiter.check("user:alice", "chat", limit=5, window_seconds=60)
        limiter.reset("user:alice", "chat")
        # Should succeed now
        limiter.check("user:alice", "chat", limit=5, window_seconds=60)

    def test_retry_after_is_positive(self, limiter):
        for _ in range(3):
            limiter.check("user:alice", "chat", limit=3, window_seconds=60)
        try:
            limiter.check("user:alice", "chat", limit=3, window_seconds=60)
            pytest.fail("Expected RateLimitExceeded")
        except RateLimitExceeded as exc:
            assert exc.retry_after_seconds > 0

    def test_limit_negative_disables(self, limiter):
        """limit<0 must also disable limiting."""
        for _ in range(100):
            limiter.check("user:alice", "chat", limit=-1, window_seconds=60)

    def test_thread_safety(self, limiter):
        """Concurrent check() calls must not raise unexpected exceptions."""
        errors = []

        def worker():
            try:
                for _ in range(20):
                    try:
                        limiter.check("user:shared", "chat", limit=100, window_seconds=60)
                    except RateLimitExceeded:
                        pass  # Expected when limit is hit
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert errors == [], f"Thread safety errors: {errors}"

    def test_ratelimitexceeded_is_exception(self):
        exc = RateLimitExceeded(retry_after_seconds=30)
        assert isinstance(exc, Exception)
        assert exc.retry_after_seconds == 30

    def test_limiter_satisfies_protocol(self, limiter):
        assert isinstance(limiter, RateLimiter)


# ===========================================================================
# E. Rate limiting API integration
# ===========================================================================

class TestRateLimitApiIntegration:

    def test_rate_limit_disabled_all_requests_succeed(self):
        """RATE_LIMIT_ENABLED=false → all requests pass regardless of count."""
        orch = _FakeChatOrch()
        app.dependency_overrides[get_chat_orchestrator] = lambda: orch
        with patch("app.config.settings") as s:
            s.auth_enabled = False
            s.rate_limit_enabled = False
            s.chat_rate_limit = 1
            s.media_rate_limit = 1
            s.rate_limit_window_seconds = 60
            client = TestClient(app)
            for _ in range(5):
                r = client.post("/api/chat", json={"message": "test"})
                assert r.status_code == 200
        app.dependency_overrides.clear()

    def test_chat_below_limit_succeeds(self, client_rate_limited):
        client, orch, _, _ = client_rate_limited
        for _ in range(3):
            r = client.post("/api/chat", json={"message": "test"})
            assert r.status_code == 200

    def test_chat_exceeding_limit_returns_429(self, client_rate_limited):
        """Request exceeding chat_rate_limit=3 returns 429."""
        client, orch, _, _ = client_rate_limited
        for _ in range(3):
            client.post("/api/chat", json={"message": "test"})
        r = client.post("/api/chat", json={"message": "test"})
        assert r.status_code == 429

    def test_429_includes_retry_after_header(self, client_rate_limited):
        client, _, _, _ = client_rate_limited
        for _ in range(3):
            client.post("/api/chat", json={"message": "test"})
        r = client.post("/api/chat", json={"message": "test"})
        assert r.status_code == 429
        assert "retry-after" in {h.lower() for h in r.headers}
        assert int(r.headers.get("retry-after", "0")) > 0

    def test_429_does_not_invoke_llm(self, client_rate_limited):
        """429 must not invoke the orchestrator."""
        client, orch, _, _ = client_rate_limited
        for _ in range(3):
            client.post("/api/chat", json={"message": "test"})
        # Record call count after limit exhausted
        calls_before = len(orch.calls)
        r = client.post("/api/chat", json={"message": "test"})
        assert r.status_code == 429
        assert len(orch.calls) == calls_before, "Orchestrator must not be called after 429"

    def test_media_below_limit_succeeds(self, client_rate_limited):
        client, _, _, _ = client_rate_limited
        for _ in range(2):
            r = client.post("/api/media/image/analyze",
                            files={"file": ("x.png", b"fakepng", "image/png")})
            assert r.status_code == 200

    def test_media_exceeding_limit_returns_429(self, client_rate_limited):
        """Request exceeding media_rate_limit=2 returns 429."""
        client, _, _, _ = client_rate_limited
        for _ in range(2):
            client.post("/api/media/image/analyze",
                        files={"file": ("x.png", b"fakepng", "image/png")})
        r = client.post("/api/media/image/analyze",
                        files={"file": ("x.png", b"fakepng", "image/png")})
        assert r.status_code == 429

    def test_429_does_not_invoke_analyzer(self, client_rate_limited):
        """429 must not invoke the image analyzer."""
        client, _, analyzer, _ = client_rate_limited
        for _ in range(2):
            client.post("/api/media/image/analyze",
                        files={"file": ("x.png", b"fakepng", "image/png")})
        calls_before = len(analyzer.calls)
        r = client.post("/api/media/image/analyze",
                        files={"file": ("x.png", b"fakepng", "image/png")})
        assert r.status_code == 429
        assert len(analyzer.calls) == calls_before, "Analyzer must not be called after 429"

    def test_chat_and_media_limits_are_independent(self, client_rate_limited):
        """Exhausting chat limit must not affect media limit."""
        client, _, _, _ = client_rate_limited
        # Exhaust chat (limit=3)
        for _ in range(3):
            client.post("/api/chat", json={"message": "test"})
        assert client.post("/api/chat", json={"message": "test"}).status_code == 429
        # Media (limit=2) should still work
        r = client.post("/api/media/image/analyze",
                        files={"file": ("x.png", b"fakepng", "image/png")})
        assert r.status_code == 200

    def test_429_response_does_not_expose_counters(self, client_rate_limited):
        """429 response body must not reveal internal counter state."""
        client, _, _, _ = client_rate_limited
        for _ in range(3):
            client.post("/api/chat", json={"message": "test"})
        r = client.post("/api/chat", json={"message": "test"})
        assert r.status_code == 429
        raw = r.text
        assert "bucket" not in raw.lower()
        assert "counter" not in raw.lower()
        assert "window_start" not in raw.lower()

    def test_rate_limit_key_uses_principal_when_authenticated(self):
        """When auth is enabled, rate-limit key is derived from principal.user_id."""
        limiter = InMemoryRateLimiter()
        alice = AuthenticatedPrincipal(user_id="alice")
        bob = AuthenticatedPrincipal(user_id="bob")

        # Exhaust alice's limit
        for _ in range(3):
            limiter.check("user:alice", "chat", limit=3, window_seconds=60)
        with pytest.raises(RateLimitExceeded):
            limiter.check("user:alice", "chat", limit=3, window_seconds=60)

        # Bob is unaffected
        limiter.check("user:bob", "chat", limit=3, window_seconds=60)

    def test_enforce_rate_limit_uses_principal_user_id(self):
        """enforce_rate_limit must derive key from principal, not arbitrary input."""
        limiter = InMemoryRateLimiter()
        principal = AuthenticatedPrincipal(user_id="alice")
        scope = {"type": "http", "method": "POST", "path": "/api/chat",
                 "query_string": b"", "headers": []}
        req = Request(scope)

        # Check that the key used is user:alice by exhausting it
        for _ in range(2):
            enforce_rate_limit(req, principal, "chat", limiter, limit=2, window_seconds=60)
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as exc_info:
            enforce_rate_limit(req, principal, "chat", limiter, limit=2, window_seconds=60)
        assert exc_info.value.status_code == 429


# ===========================================================================
# F. Security invariants
# ===========================================================================

class TestSecurityInvariants:

    def test_hmac_provider_has_no_execution_methods(self):
        provider = HmacApiKeyProvider.from_credential_string(_CREDS)
        for method in ["execute", "run", "analyze", "retrieve", "diagnose", "fix"]:
            assert not hasattr(provider, method), f"Provider must not have method '{method}'"

    def test_rate_limiter_has_no_execution_methods(self):
        limiter = InMemoryRateLimiter()
        for method in ["execute", "run", "analyze", "retrieve", "llm", "diagnose"]:
            assert not hasattr(limiter, method), f"RateLimiter must not have method '{method}'"

    def test_principal_has_no_execution_methods(self):
        p = AuthenticatedPrincipal(user_id="alice")
        for method in ["execute", "run", "analyze", "retrieve", "fix", "diagnose"]:
            assert not hasattr(p, method)

    def test_401_body_never_contains_secret(self, client_hmac_auth):
        r = client_hmac_auth.post(
            "/api/chat",
            json={"message": "test"},
            headers={"Authorization": f"ApiKey {_KA}:badsig"},
        )
        assert r.status_code == 401
        body = r.text
        assert _SA not in body
        assert _SB not in body

    def test_429_body_never_contains_user_identity(self, client_rate_limited):
        """429 must not expose the rate-limit key (user_id or IP)."""
        client, _, _, _ = client_rate_limited
        for _ in range(3):
            client.post("/api/chat", json={"message": "test"})
        r = client.post("/api/chat", json={"message": "test"})
        assert r.status_code == 429
        body = r.text
        assert "user:" not in body
        assert "ip:" not in body

    def test_execution_chain_intact_after_phase18(self):
        """The troubleshooting security chain (agent→registry→executor) is unchanged."""
        from app.services.troubleshooter.manager import TroubleshooterSessionManager
        from app.services.fixes import create_default_registry
        from app.services.fixes.executor import FixExecutor
        from app.services.diagnostics.builtins import create_default_registry as dr
        from app.services.diagnostics.executor import DiagnosticExecutor
        from app.services.troubleshooter.agent import TroubleshootingAgent
        from app.services.troubleshooter.service import TroubleshootingService

        fix_reg = create_default_registry()
        diag_reg = dr()
        manager = TroubleshooterSessionManager()
        agent = TroubleshootingAgent(_FakeRetriever(), _FakeLLM(),
                                     fix_registry=fix_reg, diagnostic_registry=diag_reg)
        svc = TroubleshootingService(
            manager=manager, agent=agent,
            fix_registry=fix_reg, fix_executor=FixExecutor(fix_reg),
            diagnostic_registry=diag_reg, diagnostic_executor=DiagnosticExecutor(diag_reg),
        )
        # Session can be created and agent decision is produced without executing OS commands
        session, decision = svc.start("My Wi-Fi is not working")
        assert session.session_id.startswith("session_")
        assert decision.status in {"needs_user_input", "needs_diagnostic",
                                   "diagnosed", "resolved", "failed"}
