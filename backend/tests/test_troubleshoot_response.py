from fastapi.testclient import TestClient

from app.api.routes.troubleshoot import get_troubleshooting_service
from app.main import app
from app.services.auth.service import get_authenticated_principal
from app.services.troubleshooter.agent import TroubleshootingDecision
from app.services.troubleshooter.models import TroubleshootingSession


class DiagnosticDecisionService:
    def start(self, problem, owner_id=None):
        session = TroubleshootingSession(
            session_id="test-session",
            original_problem=problem,
            owner_id=owner_id,
        )
        decision = TroubleshootingDecision(
            status="needs_diagnostic",
            diagnostic_id="network_status",
        )
        return session, decision


def test_start_response_exposes_the_authorized_diagnostic_id(monkeypatch):
    monkeypatch.setitem(
        app.dependency_overrides,
        get_troubleshooting_service,
        lambda: DiagnosticDecisionService(),
    )
    monkeypatch.setitem(
        app.dependency_overrides,
        get_authenticated_principal,
        lambda: None,
    )
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/troubleshoot/start",
                json={"problem": "Check Wi-Fi status"},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["status"] == "needs_diagnostic"
    assert response.json()["proposed_diagnostic_id"] == "network_status"
