from fastapi.testclient import TestClient
from app.main import app
from app.api.routes.troubleshoot import get_troubleshooting_service
from app.services.media.models import ImageAnalysisResult
from app.services.media.service import ImageAnalysisService
from app.services.troubleshooter.agent import TroubleshootingDecision
from app.services.troubleshooter.manager import TroubleshooterSessionManager
from app.services.troubleshooter.service import TroubleshootingService

class Analyzer:
    def __init__(self, result): self.result, self.calls = result, 0
    def analyze(self, data, mime): self.calls += 1; return self.result

class Agent:
    def next_step(self, session):
        return TroubleshootingDecision(status="diagnosed", diagnosis="Visible Wi-Fi state reviewed")

def make_service(result):
    manager = TroubleshooterSessionManager()
    analyzer = Analyzer(result)
    media = ImageAnalysisService(analyzer, 100, ("image/png",))
    return TroubleshootingService(manager, Agent(), image_analysis_service=media), manager, analyzer

def test_image_evidence_is_structured_and_raw_bytes_not_stored():
    result = ImageAnalysisResult(status="success", visible_text=["Connected, No Internet"], observations=["Wi-Fi enabled"])
    service, manager, _ = make_service(result)
    session = manager.create_session("internet unavailable")
    updated, _, decision = service.analyze_image_for_session(session.session_id, b"raw-image", "image/png")
    assert decision.status == "diagnosed"
    assert updated.visual_observations[0].visible_text == ["Connected, No Internet"]
    assert "raw-image" not in str(updated.model_dump())

def test_multiple_images_and_session_errors():
    result = ImageAnalysisResult(status="success", observations=["same view"])
    service, manager, analyzer = make_service(result)
    session = manager.create_session("issue")
    service.analyze_image_for_session(session.session_id, b"one", "image/png")
    service.analyze_image_for_session(session.session_id, b"two", "image/png")
    assert len(manager.get_session(session.session_id).visual_observations) == 1
    assert analyzer.calls == 2
    manager.close_session(session.session_id, "cancelled")
    try:
        service.analyze_image_for_session(session.session_id, b"x", "image/png")
    except Exception as error:
        assert "active" in str(error)
    else:
        raise AssertionError("inactive session accepted")

def test_session_image_api_uses_mocked_analysis():
    result = ImageAnalysisResult(status="success", observations=["Visible evidence"])
    service, _, _ = make_service(result)
    app.dependency_overrides[get_troubleshooting_service] = lambda: service
    client = TestClient(app)
    try:
        start = client.post("/api/troubleshoot/start", json={"problem": "Wi-Fi issue"})
        session_id = start.json()["session_id"]
        response = client.post(f"/api/troubleshoot/{session_id}/image", files={"file": ("screen.png", b"png", "image/png")})
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    assert response.json()["image_analysis"]["observations"] == ["Visible evidence"]
