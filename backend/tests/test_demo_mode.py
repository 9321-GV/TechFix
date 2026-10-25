from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.services.fixes.models import Fix, FixResult
from app.services.fixes.registry import FixRegistry
from app.services.troubleshooter.agent import TroubleshootingDecision
from app.services.troubleshooter.manager import (
    SessionNotFoundError,
    TroubleshooterSessionManager,
)
from app.services.troubleshooter.service import (
    InvalidDiagnosticRequestError,
    InvalidFixApprovalError,
    TroubleshootingService,
    get_troubleshooting_service,
)


class NoAgent:
    def next_step(self, _session):
        pytest.fail("Demo Mode must not invoke the troubleshooting agent.")


class ScriptedAgent:
    def __init__(self):
        self.calls = 0

    def next_step(self, _session):
        self.calls += 1
        return TroubleshootingDecision(
            status="needs_user_input",
            diagnosis="Live-mode scripted test decision.",
        )


class RecordingFixExecutor:
    def __init__(self):
        self.calls = []

    def execute(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return FixResult(
            fix_id="test-fix",
            status="success",
            message="test only",
        )


def _service(agent=None):
    manager = TroubleshooterSessionManager()
    registry = FixRegistry()
    registry.register_fix(
        Fix(
            fix_id="wifi_adapter_restart",
            name="Restart Wi-Fi network adapter",
            description="Restart the Wi-Fi network adapter.",
            category="network",
            risk_level="medium",
            requires_confirmation=True,
            supported_platform="Windows",
            verification_method="Check adapter state",
        ),
        lambda: pytest.fail("Demo Mode must not call a real fix action."),
        verification=lambda: pytest.fail("Demo Mode must not call a real verifier."),
    )
    executor = RecordingFixExecutor()
    service = TroubleshootingService(
        manager=manager,
        agent=agent or NoAgent(),
        fix_registry=registry,
        fix_executor=executor,
    )
    return service, executor


def test_demo_session_is_owner_bound_without_invoking_agent_or_live_actions(monkeypatch):
    service, fix_executor = _service()
    test_settings = replace(
        settings,
        auth_enabled=True,
        auth_provider="development",
        rate_limit_enabled=False,
    )
    monkeypatch.setattr("app.config.settings", test_settings)
    monkeypatch.setattr("app.api.routes.repair_shops.settings", test_settings)
    monkeypatch.setitem(
        app.dependency_overrides, get_troubleshooting_service, lambda: service
    )
    monkeypatch.setattr(
        "app.api.routes.repair_shops.RepairShopService",
        lambda: pytest.fail("Demo sessions must not call live repair providers."),
    )

    with TestClient(app) as client:
        headers = {"X-User-ID": "demo-owner"}
        started = client.post("/api/troubleshoot/demo/start", headers=headers)
        assert started.status_code == 200
        payload = started.json()
        assert payload["demo_mode"] is True
        assert payload["status"] == "active"
        session_id = payload["session_id"]
        session = service.get_session(session_id, owner_id="demo-owner")
        assert session.demo_mode is True
        assert session.original_problem == (
            "Wi-Fi is connected but the internet is not working."
        )

        assert client.get(
            f"/api/troubleshoot/{session_id}",
            headers={"X-User-ID": "different-user"},
        ).status_code == 404

        assert client.post(
            f"/api/troubleshoot/{session_id}/device", headers=headers
        ).status_code == 409
        assert client.post(
            f"/api/troubleshoot/{session_id}/diagnostic",
            json={"diagnostic_id": "network_status"},
            headers=headers,
        ).status_code == 409
        assert client.post(
            f"/api/troubleshoot/{session_id}/respond",
            json={"response": "simulated response"},
            headers=headers,
        ).status_code == 409
        wrong_owner_approval = client.post(
            f"/api/troubleshoot/{session_id}/fix/approve",
            json={"fix_id": "wifi_adapter_restart", "confirmed": True},
            headers={"X-User-ID": "different-user"},
        )
        assert wrong_owner_approval.status_code == 404

        simulated_approval = client.post(
            f"/api/troubleshoot/{session_id}/fix/approve",
            json={"fix_id": "wifi_adapter_restart", "confirmed": True},
            headers=headers,
        )
        assert simulated_approval.status_code == 200
        assert simulated_approval.json()["execution_status"] == "simulated"
        assert "SIMULATED ONLY" in simulated_approval.json()["message"]
        assert simulated_approval.json()["verification"] == {"passed": None}
        assert simulated_approval.json()["status"] == "active"
        assert fix_executor.calls == []

        unresolved = client.post(
            f"/api/troubleshoot/{session_id}/unresolved", headers=headers
        )
        assert unresolved.status_code == 200
        assert unresolved.json()["status"] == "unresolved"

        repair_search = client.get(
            f"/api/troubleshoot/{session_id}/repair-shops",
            params={"pin_code": "560001"},
            headers=headers,
        )
        assert repair_search.status_code == 409
        assert "disabled for demo sessions" in repair_search.json()["detail"]


def test_live_session_start_still_invokes_agent_and_is_not_demo():
    agent = ScriptedAgent()
    service, _ = _service(agent)

    session, decision = service.start("Live mode Wi-Fi issue", owner_id="live-owner")

    assert agent.calls == 1
    assert session.demo_mode is False
    assert decision.diagnosis == "Live-mode scripted test decision."


def test_demo_live_action_guards_preserve_session_ownership():
    service, fix_executor = _service()
    session = service.start_demo_session(owner_id="owner-a")

    with pytest.raises(SessionNotFoundError):
        service.get_session(session.session_id, owner_id="owner-b")
    with pytest.raises(InvalidDiagnosticRequestError):
        service.collect_device_for_session(session.session_id, owner_id="owner-a")
    with pytest.raises(InvalidDiagnosticRequestError):
        service.request_diagnostic(session.session_id, "network_status", owner_id="owner-a")
    with pytest.raises(InvalidFixApprovalError):
        service.approve_fix(
            session.session_id,
            "flush_dns_cache",
            confirmed=True,
            owner_id="owner-a",
        )
    assert fix_executor.calls == []
