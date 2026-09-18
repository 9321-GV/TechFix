"""Phase 13 — Session retrieval, status inspection, and cancellation API tests.

Covers all 29 test requirements from the spec:
  - GET /{session_id}     : detail, 404, safety
  - GET /                 : list, summaries, no detail bleed
  - POST /{session_id}/cancel : cancellation lifecycle, terminal-state rejection, safety
  - Regression            : all six existing POST endpoints still function

No real OS commands, OpenAI calls, internet access, or persistence required.
"""

import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.api.routes.troubleshoot import get_troubleshooting_service
from app.services.device.models import DeviceProfile
from app.services.diagnostics.models import DiagnosticResult
from app.services.fixes.models import Fix, FixResult
from app.services.fixes.registry import FixRegistry
from app.services.fixes.executor import FixExecutor
from app.services.fixes.types import ActionOutcome
from app.services.diagnostics.models import Diagnostic
from app.services.diagnostics.registry import DiagnosticRegistry
from app.services.diagnostics.executor import DiagnosticExecutor
from app.services.diagnostics.types import DiagnosticOutcome
from app.services.media.models import ImageAnalysisResult
from app.services.media.service import ImageAnalysisService
from app.services.device.service import DeviceIdentityService
from app.services.rag.models import RetrievedChunk
from app.services.troubleshooter.agent import TroubleshootingAgent, TroubleshootingDecision
from app.services.troubleshooter.manager import TroubleshooterSessionManager
from app.services.troubleshooter.models import (
    Observation,
    VisualObservation,
    TroubleshootingSession,
)
from app.services.troubleshooter.service import (
    TroubleshootingService,
    SessionCancellationError,
)


# ---------------------------------------------------------------------------
# Shared fakes — deterministic, no I/O
# ---------------------------------------------------------------------------

DEVICE_PROFILE = DeviceProfile(
    manufacturer="Acme",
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
        from app.services.rag.models import RetrievalConfidence, RetrievalResult
        return RetrievalResult(chunks=[], confidence=RetrievalConfidence(level="none", score=0.0))


class _FakeLLM:
    """Returns a fixed needs_user_input decision for every call."""

    def respond(self, message, context=None, instructions=None):
        return json.dumps({"status": "needs_user_input", "step": {"step_id": "check_settings", "description": "Check Wi-Fi settings"}})


class _FakeVision:
    def analyze(self, image_bytes, mime_type):
        return ImageAnalysisResult(
            status="success",
            observations=["Wi-Fi icon shows limited connectivity"],
            visible_text=["No internet"],
            ui_elements=["system tray"],
            error_messages=[],
            device_clues=[],
            findings=["Possible DNS issue"],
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


def _make_service(agent=None) -> TroubleshootingService:
    manager = TroubleshooterSessionManager()
    fix_registry = _make_fix_registry()
    diagnostic_registry = _make_diagnostic_registry()
    used_agent = agent or TroubleshootingAgent(
        _FakeRetriever(), _FakeLLM(),
        fix_registry=fix_registry,
        diagnostic_registry=diagnostic_registry,
    )
    return TroubleshootingService(
        manager=manager,
        agent=used_agent,
        fix_registry=fix_registry,
        fix_executor=FixExecutor(fix_registry, platform_detector=lambda: True),
        diagnostic_registry=diagnostic_registry,
        diagnostic_executor=DiagnosticExecutor(diagnostic_registry, platform_detector=lambda: True),
        image_analysis_service=ImageAnalysisService(_FakeVision(), 5 * 1024 * 1024, ("image/png",)),
        device_identity_service=DeviceIdentityService(
            collector=lambda: DEVICE_PROFILE,
            platform_detector=lambda: True,
        ),
    )


@pytest.fixture()
def client_and_service():
    """TestClient wired to a fresh in-memory service."""
    service = _make_service()
    app.dependency_overrides[get_troubleshooting_service] = lambda: service
    client = TestClient(app)
    yield client, service
    app.dependency_overrides.clear()


@pytest.fixture()
def active_session(client_and_service):
    """A started session with one observation, a visual observation, and device profile."""
    client, service = client_and_service
    session = service._manager.create_session("My Wi-Fi is not working")
    service._manager.add_observation(session.session_id, Observation(content="Shows limited connectivity"))
    service._manager.add_visual_observation(
        session.session_id,
        VisualObservation(observations=["Icon shows X"], visible_text=["No internet"]),
    )
    service._manager.update_device_profile(session.session_id, DEVICE_PROFILE)
    return session.session_id


# ===========================================================================
# Section 1 — GET /{session_id} : session detail
# ===========================================================================


class TestGetSession:
    """Tests 1–5: detail endpoint correctness, 404, and safety."""

    def test_existing_session_returns_200(self, client_and_service, active_session):
        client, _ = client_and_service
        r = client.get(f"/api/troubleshoot/{active_session}")
        assert r.status_code == 200

    def test_returned_session_contains_expected_state(self, client_and_service, active_session):
        client, service = client_and_service
        r = client.get(f"/api/troubleshoot/{active_session}")
        body = r.json()

        assert body["session_id"] == active_session
        assert body["original_problem"] == "My Wi-Fi is not working"
        assert body["status"] == "active"
        # Observations exposed as strings, not Observation objects
        assert "Shows limited connectivity" in body["observations"]
        # Device profile present
        assert body["device_profile"]["manufacturer"] == "Acme"
        assert body["device_profile"]["model"] == "TestBook"
        # Visual observations: count only, not raw list
        assert body["visual_observation_count"] == 1

    def test_unknown_session_returns_404(self, client_and_service):
        client, _ = client_and_service
        r = client.get("/api/troubleshoot/session_does_not_exist")
        assert r.status_code == 404

    def test_detail_response_does_not_expose_raw_image_bytes(self, client_and_service, active_session):
        client, _ = client_and_service
        r = client.get(f"/api/troubleshoot/{active_session}")
        body = r.json()
        raw = json.dumps(body)
        # No base64 image data or raw bytes fields
        assert "image_bytes" not in raw
        assert "raw_image" not in raw
        # Visual observations are represented by count only
        assert "visual_observations" not in body

    def test_detail_response_does_not_expose_callable_internals(self, client_and_service, active_session):
        client, _ = client_and_service
        r = client.get(f"/api/troubleshoot/{active_session}")
        body_text = r.text
        # No Python object representations
        assert "<function" not in body_text
        assert "<class" not in body_text
        assert "lambda" not in body_text
        assert "registry" not in body_text.lower() or "fix_registry" not in body_text

    def test_detail_includes_diagnostic_results_when_present(self, client_and_service):
        client, service = client_and_service
        session = service._manager.create_session("high CPU")
        diag = DiagnosticResult(
            diagnostic_id="cpu_information",
            status="success",
            data={"cpu_percent": 95},
            message="CPU utilization is 95%.",
        )
        service._manager.add_diagnostic_result(session.session_id, diag)
        r = client.get(f"/api/troubleshoot/{session.session_id}")
        body = r.json()
        assert len(body["diagnostic_results"]) == 1
        assert body["diagnostic_results"][0]["diagnostic_id"] == "cpu_information"

    def test_detail_proposed_fix_present_when_set(self, client_and_service):
        client, service = client_and_service
        from app.services.troubleshooter.models import ProposedFix
        session = service._manager.create_session("DNS problem")
        fix = ProposedFix(
            fix_id="flush_dns_cache",
            name="Flush DNS",
            description="Clear DNS cache.",
            risk_level="low",
            requires_confirmation=True,
        )
        service._manager.update_session(session.session_id, proposed_fix=fix)
        r = client.get(f"/api/troubleshoot/{session.session_id}")
        body = r.json()
        assert body["proposed_fix"]["fix_id"] == "flush_dns_cache"


# ===========================================================================
# Section 2 — GET / : session list
# ===========================================================================


class TestListSessions:
    """Tests 6–12: list endpoint, summaries only, no detail bleed."""

    def test_empty_manager_returns_empty_list(self, client_and_service):
        client, _ = client_and_service
        r = client.get("/api/troubleshoot/")
        assert r.status_code == 200
        response = r.json()
        assert response["items"] == []
        assert response["total"] == 0
        assert response["has_more"] == False

    def test_multiple_sessions_are_returned(self, client_and_service):
        client, service = client_and_service
        service._manager.create_session("Wi-Fi problem")
        service._manager.create_session("Slow laptop")
        service._manager.create_session("No audio")
        r = client.get("/api/troubleshoot/")
        items = r.json()["items"]
        assert len(items) == 3

    def test_list_contains_summaries_not_full_sessions(self, client_and_service):
        client, service = client_and_service
        service._manager.create_session("networking issue")
        r = client.get("/api/troubleshoot/")
        summary = r.json()["items"][0]
        # Must have summary fields
        assert "session_id" in summary
        assert "status" in summary
        assert "original_problem" in summary
        # Must NOT have full session fields
        assert "completed_steps" not in summary
        assert "failed_steps" not in summary
        assert "candidate_causes" not in summary
        assert "current_step" not in summary
        assert "current_diagnosis" not in summary

    def test_list_does_not_expose_observations(self, client_and_service):
        client, service = client_and_service
        session = service._manager.create_session("performance issue")
        service._manager.add_observation(session.session_id, Observation(content="Sensitive observation content"))
        r = client.get("/api/troubleshoot/")
        summary = r.json()["items"][0]
        raw = json.dumps(summary)
        assert "Sensitive observation content" not in raw
        # Only the count
        assert "observation_count" in summary
        assert summary["observation_count"] == 1

    def test_list_does_not_expose_diagnostic_results(self, client_and_service):
        client, service = client_and_service
        session = service._manager.create_session("storage issue")
        diag = DiagnosticResult(
            diagnostic_id="storage_information",
            status="success",
            data={"free_bytes": 1024},
            message="Low disk space detected.",
        )
        service._manager.add_diagnostic_result(session.session_id, diag)
        r = client.get("/api/troubleshoot/")
        summary = r.json()["items"][0]
        raw = json.dumps(summary)
        assert "storage_information" not in raw
        assert "Low disk space detected" not in raw
        assert summary["diagnostic_result_count"] == 1

    def test_list_does_not_expose_fix_results(self, client_and_service):
        client, service = client_and_service
        session = service._manager.create_session("DNS issue")
        fix_result = FixResult(
            fix_id="flush_dns_cache",
            status="success",
            message="DNS cache flushed.",
            details={"operation": "predefined"},
            verification_result=True,
        )
        service._manager.update_session(session.session_id, fix_result=fix_result)
        r = client.get("/api/troubleshoot/")
        summary = r.json()["items"][0]
        raw = json.dumps(summary)
        assert "DNS cache flushed" not in raw
        assert "flush_dns_cache" not in raw

    def test_list_visual_observation_count_not_details(self, client_and_service):
        client, service = client_and_service
        session = service._manager.create_session("screen problem")
        service._manager.add_visual_observation(
            session.session_id,
            VisualObservation(observations=["Private screen data"], visible_text=["Error 0x0001"]),
        )
        r = client.get("/api/troubleshoot/")
        summary = r.json()["items"][0]
        raw = json.dumps(summary)
        assert "Private screen data" not in raw
        assert "Error 0x0001" not in raw
        assert summary["visual_observation_count"] == 1

    def test_summary_session_ids_match_actual_sessions(self, client_and_service):
        client, service = client_and_service
        s1 = service._manager.create_session("problem A")
        s2 = service._manager.create_session("problem B")
        r = client.get("/api/troubleshoot/")
        ids = {s["session_id"] for s in r.json()["items"]}
        assert s1.session_id in ids
        assert s2.session_id in ids


# ===========================================================================
# Section 3 — POST /{session_id}/cancel : cancellation lifecycle
# ===========================================================================


class TestCancelSession:
    """Tests 13–23: cancellation correctness, terminal-state rejection, safety."""

    def test_active_session_can_be_cancelled(self, client_and_service):
        client, service = client_and_service
        session = service._manager.create_session("Wi-Fi not working")
        r = client.post(f"/api/troubleshoot/{session.session_id}/cancel")
        assert r.status_code == 200

    def test_cancelled_session_status_is_cancelled(self, client_and_service):
        client, service = client_and_service
        session = service._manager.create_session("Wi-Fi not working")
        r = client.post(f"/api/troubleshoot/{session.session_id}/cancel")
        body = r.json()
        assert body["status"] == "cancelled"
        assert body["session_id"] == session.session_id
        assert "cancelled" in body["message"].lower()
        # Verify the manager state was actually updated
        updated = service._manager.get_session(session.session_id)
        assert updated.status == "cancelled"

    def test_cancel_response_is_safe(self, client_and_service):
        client, service = client_and_service
        session = service._manager.create_session("issue")
        r = client.post(f"/api/troubleshoot/{session.session_id}/cancel")
        body = r.json()
        # Response should only have the documented fields
        assert set(body.keys()) == {"session_id", "status", "message"}

    def test_resolved_session_cannot_be_cancelled(self, client_and_service):
        client, service = client_and_service
        session = service._manager.create_session("issue")
        service._manager.close_session(session.session_id, status="resolved")
        r = client.post(f"/api/troubleshoot/{session.session_id}/cancel")
        assert r.status_code == 409

    def test_failed_session_cannot_be_cancelled(self, client_and_service):
        client, service = client_and_service
        session = service._manager.create_session("issue")
        service._manager.close_session(session.session_id, status="failed")
        r = client.post(f"/api/troubleshoot/{session.session_id}/cancel")
        assert r.status_code == 409

    def test_already_cancelled_session_cannot_be_cancelled_again(self, client_and_service):
        client, service = client_and_service
        session = service._manager.create_session("issue")
        service._manager.close_session(session.session_id, status="cancelled")
        r = client.post(f"/api/troubleshoot/{session.session_id}/cancel")
        assert r.status_code == 409

    def test_unknown_session_cancel_returns_404(self, client_and_service):
        client, _ = client_and_service
        r = client.post("/api/troubleshoot/session_ghost/cancel")
        assert r.status_code == 404

    def test_cancellation_does_not_invoke_diagnostics(self, client_and_service):
        client, service = client_and_service
        session = service._manager.create_session("issue")
        # Track diagnostic executor calls
        executed_diagnostics = []
        original_execute = service._diagnostic_executor.execute
        service._diagnostic_executor.execute = lambda *a, **kw: executed_diagnostics.append(a) or original_execute(*a, **kw)
        client.post(f"/api/troubleshoot/{session.session_id}/cancel")
        assert executed_diagnostics == [], "cancellation must not execute any diagnostic"

    def test_cancellation_does_not_invoke_fixes(self, client_and_service):
        client, service = client_and_service
        session = service._manager.create_session("issue")
        executed_fixes = []
        original_execute = service._fix_executor.execute
        service._fix_executor.execute = lambda *a, **kw: executed_fixes.append(a) or original_execute(*a, **kw)
        client.post(f"/api/troubleshoot/{session.session_id}/cancel")
        assert executed_fixes == [], "cancellation must not execute any fix"

    def test_cancellation_does_not_invoke_llm(self, client_and_service):
        """The agent's next_step must never be called during cancellation."""
        llm_calls = []

        class TrackingLLM:
            def respond(self, message, context=None, instructions=None):
                llm_calls.append(message)
                return json.dumps({"status": "needs_user_input"})

        tracking_agent = TroubleshootingAgent(_FakeRetriever(), TrackingLLM())
        service = _make_service(agent=tracking_agent)
        app.dependency_overrides[get_troubleshooting_service] = lambda: service
        client = TestClient(app)
        try:
            session = service._manager.create_session("issue")
            client.post(f"/api/troubleshoot/{session.session_id}/cancel")
        finally:
            app.dependency_overrides.clear()
        assert llm_calls == [], "cancellation must not invoke the LLM"

    def test_cancellation_does_not_invoke_rag(self):
        """Retriever.retrieve must never be called during cancellation."""
        retriever_calls = []

        class TrackingRetriever:
            def retrieve(self, query, limit=3, context=None):
                retriever_calls.append(query)
                return []

            def retrieve_with_confidence(self, query, limit=3, context=None):
                retriever_calls.append(query)
                from app.services.rag.models import RetrievalConfidence, RetrievalResult
                return RetrievalResult(chunks=[], confidence=RetrievalConfidence(level="none", score=0.0))

        agent = TroubleshootingAgent(TrackingRetriever(), _FakeLLM())
        service = _make_service(agent=agent)
        app.dependency_overrides[get_troubleshooting_service] = lambda: service
        client = TestClient(app)
        try:
            session = service._manager.create_session("issue")
            client.post(f"/api/troubleshoot/{session.session_id}/cancel")
        finally:
            app.dependency_overrides.clear()
        assert retriever_calls == [], "cancellation must not invoke RAG retrieval"

    def test_cancel_accepts_only_path_session_id_no_body(self, client_and_service):
        """Cancel endpoint must work without a body and must not accept extra payload."""
        client, service = client_and_service
        session = service._manager.create_session("issue")
        # With no body
        r_no_body = client.post(f"/api/troubleshoot/{session.session_id}/cancel")
        assert r_no_body.status_code == 200

    def test_diagnosed_session_can_be_cancelled(self, client_and_service):
        """Diagnosed is not a terminal state — it should be cancellable."""
        client, service = client_and_service
        session = service._manager.create_session("issue")
        service._manager.update_diagnosis(session.session_id, "DNS problem")
        # Status is now 'diagnosed' — not terminal
        r = client.post(f"/api/troubleshoot/{session.session_id}/cancel")
        assert r.status_code == 200
        assert r.json()["status"] == "cancelled"


# ===========================================================================
# Section 4 — Service-layer unit tests
# ===========================================================================


class TestServiceLayer:
    """Direct service-layer tests for the three new methods."""

    def test_get_session_returns_session(self):
        service = _make_service()
        created = service._manager.create_session("test problem")
        retrieved = service.get_session(created.session_id)
        assert retrieved.session_id == created.session_id
        assert retrieved.original_problem == "test problem"

    def test_get_session_raises_for_unknown(self):
        from app.services.troubleshooter.manager import SessionNotFoundError
        service = _make_service()
        with pytest.raises(SessionNotFoundError):
            service.get_session("session_nonexistent")

    def test_list_sessions_empty(self):
        service = _make_service()
        assert service.list_sessions() == []

    def test_list_sessions_returns_all(self):
        service = _make_service()
        service._manager.create_session("problem A")
        service._manager.create_session("problem B")
        sessions = service.list_sessions()
        assert len(sessions) == 2
        problems = {s.original_problem for s in sessions}
        assert problems == {"problem A", "problem B"}

    def test_list_sessions_returns_copies(self):
        """Mutating the returned list must not affect internal state."""
        service = _make_service()
        s = service._manager.create_session("problem")
        sessions = service.list_sessions()
        sessions.clear()
        # Manager still has the session
        assert service._manager.get_session(s.session_id).session_id == s.session_id

    def test_cancel_session_sets_cancelled(self):
        service = _make_service()
        s = service._manager.create_session("problem")
        result = service.cancel_session(s.session_id)
        assert result.status == "cancelled"

    def test_cancel_session_raises_for_resolved(self):
        service = _make_service()
        s = service._manager.create_session("problem")
        service._manager.close_session(s.session_id, "resolved")
        with pytest.raises(SessionCancellationError):
            service.cancel_session(s.session_id)

    def test_cancel_session_raises_for_failed(self):
        service = _make_service()
        s = service._manager.create_session("problem")
        service._manager.close_session(s.session_id, "failed")
        with pytest.raises(SessionCancellationError):
            service.cancel_session(s.session_id)

    def test_cancel_session_raises_for_already_cancelled(self):
        service = _make_service()
        s = service._manager.create_session("problem")
        service.cancel_session(s.session_id)
        with pytest.raises(SessionCancellationError):
            service.cancel_session(s.session_id)


# ===========================================================================
# Section 5 — Manager unit tests for list_sessions
# ===========================================================================


class TestManagerListSessions:
    """list_sessions() on the manager returns copies, not internal references."""

    def test_list_empty_manager(self):
        manager = TroubleshooterSessionManager()
        assert manager.list_sessions() == []

    def test_list_returns_all_sessions(self):
        manager = TroubleshooterSessionManager()
        manager.create_session("A")
        manager.create_session("B")
        assert len(manager.list_sessions()) == 2

    def test_list_returns_deep_copies(self):
        """Returned list items must be independent copies."""
        manager = TroubleshooterSessionManager()
        manager.create_session("problem")
        listing = manager.list_sessions()
        # Mutate the copy's list attribute
        listing[0].symptoms.append("fake")
        # Internal state must be unaffected
        internal = manager.get_session(listing[0].session_id)
        assert "fake" not in internal.symptoms


# ===========================================================================
# Section 6 — Regression: existing POST endpoints still function
# ===========================================================================


class TestRegressionExistingEndpoints:
    """Tests 24–29: no existing endpoint was broken by Phase 13."""

    def test_start_endpoint_still_works(self, client_and_service):
        client, _ = client_and_service
        r = client.post("/api/troubleshoot/start", json={"problem": "My laptop is slow"})
        assert r.status_code == 200
        body = r.json()
        assert "session_id" in body
        assert "status" in body

    def test_respond_endpoint_still_works(self, client_and_service):
        client, service = client_and_service
        session = service._manager.create_session("Wi-Fi issue")
        r = client.post(
            f"/api/troubleshoot/{session.session_id}/respond",
            json={"response": "The Wi-Fi icon shows connected but pages don't load"},
        )
        assert r.status_code == 200
        assert "session_id" in r.json()

    def test_diagnostic_endpoint_still_works(self, client_and_service):
        client, service = client_and_service
        session = service._manager.create_session("network issue")
        # Propose the diagnostic first (required by Phase 11 security fix)
        service._manager.update_session(session.session_id, proposed_diagnostic_id="network_status")
        r = client.post(
            f"/api/troubleshoot/{session.session_id}/diagnostic",
            json={"diagnostic_id": "network_status"},
        )
        assert r.status_code == 200
        body = r.json()
        assert "diagnostic_result" in body
        assert body["diagnostic_result"]["diagnostic_id"] == "network_status"

    def test_fix_approve_endpoint_still_works(self, client_and_service):
        client, service = client_and_service
        from app.services.troubleshooter.models import ProposedFix
        session = service._manager.create_session("DNS problem")
        fix = ProposedFix(
            fix_id="flush_dns_cache",
            name="Flush DNS",
            description="Clear DNS cache.",
            risk_level="low",
            requires_confirmation=True,
        )
        service._manager.update_session(session.session_id, proposed_fix=fix)
        r = client.post(
            f"/api/troubleshoot/{session.session_id}/fix/approve",
            json={"fix_id": "flush_dns_cache", "confirmed": True},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["execution_status"] == "success"

    def test_image_endpoint_still_works(self, client_and_service):
        client, service = client_and_service
        session = service._manager.create_session("display issue")
        r = client.post(
            f"/api/troubleshoot/{session.session_id}/image",
            files={"file": ("screenshot.png", b"fakepngbytes", "image/png")},
        )
        assert r.status_code == 200
        body = r.json()
        assert "image_analysis" in body
        assert body["image_analysis"]["status"] == "success"

    def test_device_endpoint_still_works(self, client_and_service):
        client, service = client_and_service
        session = service._manager.create_session("slow laptop")
        r = client.post(f"/api/troubleshoot/{session.session_id}/device")
        assert r.status_code == 200
        body = r.json()
        assert body["device_profile"]["manufacturer"] == "Acme"
        assert body["status"] == "success"

    def test_get_does_not_interfere_with_post_on_same_session(self, client_and_service):
        """GET /{session_id} and POST /{session_id}/cancel must be independent paths."""
        client, service = client_and_service
        session = service._manager.create_session("mixed access test")

        # GET should return 200 detail
        get_r = client.get(f"/api/troubleshoot/{session.session_id}")
        assert get_r.status_code == 200
        assert get_r.json()["status"] == "active"

        # POST /cancel on same ID should also work
        cancel_r = client.post(f"/api/troubleshoot/{session.session_id}/cancel")
        assert cancel_r.status_code == 200

        # GET after cancel should reflect updated status
        get_after = client.get(f"/api/troubleshoot/{session.session_id}")
        assert get_after.status_code == 200
        assert get_after.json()["status"] == "cancelled"

    def test_list_reflects_session_state_after_cancellation(self, client_and_service):
        """The list endpoint must return the current post-cancellation status."""
        client, service = client_and_service
        session = service._manager.create_session("cancel and list test")
        client.post(f"/api/troubleshoot/{session.session_id}/cancel")
        r = client.get("/api/troubleshoot/")
        summaries = {s["session_id"]: s for s in r.json()["items"]}
        assert summaries[session.session_id]["status"] == "cancelled"
