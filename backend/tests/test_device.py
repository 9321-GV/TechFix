import json
from fastapi.testclient import TestClient
from app.main import app
from app.api.routes.troubleshoot import get_troubleshooting_service
from app.services.device.models import DeviceProfile
from app.services.device.service import DeviceIdentityService
from app.services.troubleshooter.agent import TroubleshootingDecision
from app.services.troubleshooter.manager import TroubleshooterSessionManager
from app.services.troubleshooter.service import TroubleshootingService

PROFILE = DeviceProfile(manufacturer="Acme", model="Model X", operating_system="Windows", os_version="10", os_build="11", architecture="AMD64", cpu_model="CPU", logical_processors=8, total_memory_bytes=1024)

class Agent:
    def next_step(self, session):
        assert session.device_profile is not None
        return TroubleshootingDecision(status="diagnosed", diagnosis="Device context available")

def make_service(device):
    manager = TroubleshooterSessionManager()
    return TroubleshootingService(manager, Agent(), device_identity_service=device), manager

def test_device_collection_and_session_storage():
    service, manager = make_service(DeviceIdentityService(collector=lambda: PROFILE, platform_detector=lambda: True))
    session = manager.create_session("slow laptop")
    updated, result = service.collect_device_for_session(session.session_id)
    assert result.status == "success"
    assert updated.device_profile == PROFILE

def test_non_windows_and_failure_are_safe():
    non_windows = DeviceIdentityService(collector=lambda: PROFILE, platform_detector=lambda: False).collect()
    assert non_windows.status == "not_supported" and non_windows.device_profile is None
    failed = DeviceIdentityService(collector=lambda: (_ for _ in ()).throw(RuntimeError("secret")), platform_detector=lambda: True).collect()
    assert failed.status == "failed" and failed.error == "RuntimeError"

def test_device_endpoint_and_missing_session():
    service, _ = make_service(DeviceIdentityService(collector=lambda: PROFILE, platform_detector=lambda: True))
    app.dependency_overrides[get_troubleshooting_service] = lambda: service
    client = TestClient(app)
    try:
        missing = client.post("/api/troubleshoot/missing/device")
        session = service._manager.create_session("issue")
        response = client.post(f"/api/troubleshoot/{session.session_id}/device")
    finally: app.dependency_overrides.clear()
    assert missing.status_code == 404
    assert response.status_code == 200
    assert response.json()["device_profile"]["manufacturer"] == "Acme"

def test_agent_query_contains_device_context():
    from app.services.troubleshooter.agent import _session_query
    session = TroubleshooterSessionManager().create_session("network issue")
    session.device_profile = PROFILE
    query = _session_query(session)
    assert "Acme" in query and "Model X" in query and "Windows" in query
    assert "serial" not in query.lower() and "mac" not in query.lower()
