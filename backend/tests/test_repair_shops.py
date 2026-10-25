import json
import os
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.api.routes.repair_shops import get_troubleshooting_service
from app.main import app
from app.models.repair_shops import RepairShopSearchResponse
from app.services.diagnostics.builtins import create_default_registry as create_diagnostic_registry
from app.services.fixes import create_default_registry as create_fix_registry
from app.services.repair_shops import (
    RepairShopLocationError,
    RepairShopProviderError,
    RepairShopService,
    google_maps_search_url,
)
from app.services.rag.models import RetrievalConfidence, RetrievalResult
from app.services.troubleshooter.agent import TroubleshootingAgent
from app.services.troubleshooter.manager import TroubleshooterSessionManager
from app.services.troubleshooter.service import (
    InvalidDiagnosticRequestError,
    TroubleshootingService,
)


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self.data


class FakeClient:
    def __init__(self, responses=None, error=None):
        self.responses = list(responses or [])
        self.error = error
        self.calls = []
        self.closed = False

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return self._response()

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return self._response()

    def _response(self):
        if self.error:
            raise self.error
        return FakeResponse(self.responses.pop(0))

    def close(self):
        self.closed = True


class FakeSessionService:
    def __init__(self, status="active"):
        self.manager = TroubleshooterSessionManager()
        self.session = self.manager.create_session("Laptop repair needed")
        self.manager.update_session(self.session.session_id, status=status)

    def get_session(self, session_id, owner_id=None):
        return self.manager.get_session(session_id, owner_id=owner_id)

    def mark_unresolved(self, session_id, owner_id=None):
        session = self.manager.get_session(session_id, owner_id=owner_id)
        if session.status == "unresolved":
            return session
        if session.status in {"failed", "resolved", "cancelled"}:
            raise InvalidDiagnosticRequestError("closed sessions cannot be marked unresolved")
        return self.manager.close_session(session_id, status="unresolved", owner_id=owner_id)


class LifecycleFakeRetriever:
    def retrieve(self, query, limit=3, context=None):
        return []

    def retrieve_with_confidence(self, query, limit=3, context=None):
        return RetrievalResult(
            chunks=[],
            confidence=RetrievalConfidence(level="none", score=0.0),
        )


class LifecycleFakeLLM:
    def respond(self, message, context=None, instructions=None):
        return json.dumps({
            "status": "needs_user_input",
            "step": {"step_id": "describe_problem", "description": "Describe the problem"},
        })


def _lifecycle_service():
    fix_registry = create_fix_registry()
    diagnostic_registry = create_diagnostic_registry()
    agent = TroubleshootingAgent(
        LifecycleFakeRetriever(),
        LifecycleFakeLLM(),
        fix_registry=fix_registry,
        diagnostic_registry=diagnostic_registry,
    )
    return TroubleshootingService(
        manager=TroubleshooterSessionManager(),
        agent=agent,
        fix_registry=fix_registry,
        diagnostic_registry=diagnostic_registry,
    )


def _patch_test_settings(monkeypatch, **updates):
    test_settings = replace(settings, **updates)
    monkeypatch.setattr("app.config.settings", test_settings)
    monkeypatch.setattr("app.api.routes.repair_shops.settings", test_settings)


def _overpass_element(**overrides):
    return {
        "type": "node",
        "id": 123,
        "lat": 12.97,
        "lon": 77.59,
        "tags": {
            "name": "Laptop Repair Center",
            "addr:housenumber": "12",
            "addr:street": "Main Road",
            "addr:city": "Bengaluru",
            "phone": "+91 9876543210",
        },
        **overrides,
    }


def test_pin_geocoding_and_overpass_return_recorded_shop_fields():
    client = FakeClient([
        [{"lat": "12.97", "lon": "77.59"}],
        {"elements": [_overpass_element()]},
    ])

    response = RepairShopService(client).search("session-1", pin_code="560001")

    shop = response.shops[0]
    assert shop.name == "Laptop Repair Center"
    assert shop.address == "12 Main Road, Bengaluru"
    assert shop.phone_number == "+91 9876543210"
    assert shop.coordinates.latitude == pytest.approx(12.97)
    assert response.search_center.longitude == pytest.approx(77.59)
    assert client.calls[0][2]["params"]["postalcode"] == "560001"
    assert client.calls[0][2]["params"]["country"] == "India"
    assert "around:5000,12.97,77.59" in client.calls[1][2]["data"]["data"]


def test_shop_without_phone_is_returned_without_inventing_one():
    client = FakeClient([{"elements": [_overpass_element(tags={"name": "Repair Hub"})]}])

    result = RepairShopService(client).search(
        "session-1", latitude=12.97, longitude=77.59
    )

    assert len(result.shops) == 1
    assert result.shops[0].name == "Repair Hub"
    assert result.shops[0].phone_number is None
    assert result.shops[0].address is None


@pytest.mark.parametrize("pin", ["", "12345", "012345", "１２３４５６", "12a456"])
def test_pin_validation_rejects_invalid_pin_codes_without_network(pin):
    client = FakeClient()
    with pytest.raises(RepairShopLocationError):
        RepairShopService(client).search("session-1", pin_code=pin)
    assert client.calls == []


def test_google_maps_search_link_queries_specific_shop_and_address():
    url = google_maps_search_url("Laptop Repair Center, 12 Main Road, Bengaluru")
    assert url == (
        "https://www.google.com/maps/search/"
        "?api=1&query=Laptop+Repair+Center%2C+12+Main+Road%2C+Bengaluru"
    )


def test_empty_nominatim_results_are_invalid_pin_area():
    client = FakeClient([[]])
    with pytest.raises(RepairShopLocationError, match="could not be found"):
        RepairShopService(client).search("session-1", pin_code="560001")


def test_empty_overpass_results_include_google_maps_search_fallback():
    client = FakeClient([{"elements": []}])
    response = RepairShopService(client).search(
        "session-1", latitude=12.97, longitude=77.59
    )
    assert response.shops == []
    assert "google.com/maps/search" in response.fallback_search_url
    assert "computer" in response.fallback_search_url


@pytest.mark.parametrize("error", [
    httpx.TimeoutException("timeout"),
    httpx.HTTPStatusError("rate limited", request=None, response=None),
])
def test_provider_timeout_and_rate_limit_are_safely_reported(error):
    client = FakeClient(error=error)
    with pytest.raises(RepairShopProviderError):
        RepairShopService(client).search(
            "session-1", latitude=12.97, longitude=77.59
        )


def test_missing_shop_names_are_not_returned():
    client = FakeClient([{"elements": [_overpass_element(tags={"phone": "123"})]}])
    result = RepairShopService(client).search(
        "session-1", latitude=12.97, longitude=77.59
    )
    assert result.shops == []


def test_repair_search_route_preserves_failed_or_unresolved_eligibility(monkeypatch):
    service = FakeSessionService(status="active")
    monkeypatch.setattr(
        "app.api.routes.repair_shops.RepairShopService",
        lambda: pytest.fail("provider should not be called for active sessions"),
    )
    app.dependency_overrides[get_troubleshooting_service] = lambda: service
    try:
        with TestClient(app) as client:
            response = client.get(
                f"/api/troubleshoot/{service.session.session_id}/repair-shops",
                params={"latitude": 12.97, "longitude": 77.59},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 409


def test_repair_search_route_returns_results_for_failed_session(monkeypatch):
    service = FakeSessionService(status="failed")

    class SuccessfulSearch:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def search(self, **kwargs):
            assert kwargs["pin_code"] == "560001"
            return RepairShopSearchResponse(
                session_id=kwargs["session_id"],
                radius_meters=5000,
                shops=[],
                fallback_search_url="https://www.google.com/maps/search/?api=1&query=repair",
            )

    monkeypatch.setattr("app.api.routes.repair_shops.RepairShopService", SuccessfulSearch)
    app.dependency_overrides[get_troubleshooting_service] = lambda: service
    try:
        with TestClient(app) as client:
            response = client.get(
                f"/api/troubleshoot/{service.session.session_id}/repair-shops",
                params={"pin_code": "560001"},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["shops"] == []


def test_repair_search_route_rejects_missing_location():
    service = FakeSessionService(status="unresolved")
    app.dependency_overrides[get_troubleshooting_service] = lambda: service
    try:
        with TestClient(app) as client:
            response = client.get(
                f"/api/troubleshoot/{service.session.session_id}/repair-shops"
            )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 400


def test_repair_search_route_rejects_cancelled_session():
    service = FakeSessionService(status="cancelled")
    app.dependency_overrides[get_troubleshooting_service] = lambda: service
    try:
        with TestClient(app) as client:
            response = client.get(
                f"/api/troubleshoot/{service.session.session_id}/repair-shops",
                params={"pin_code": "560001"},
            )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 409


def test_repair_search_route_returns_manual_fallback_message_when_provider_fails(monkeypatch):
    service = FakeSessionService(status="unresolved")

    class UnavailableSearch:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def search(self, **kwargs):
            raise RepairShopProviderError

    monkeypatch.setattr(
        "app.api.routes.repair_shops.RepairShopService",
        UnavailableSearch,
    )
    app.dependency_overrides[get_troubleshooting_service] = lambda: service
    try:
        with TestClient(app) as client:
            response = client.get(
                f"/api/troubleshoot/{service.session.session_id}/repair-shops",
                params={"pin_code": "560001"},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 502
    assert response.json()["detail"] == (
        "OpenStreetMap search is temporarily unavailable. Please try again later."
    )


def test_api_lifecycle_reaches_mocked_repair_search_without_running_a_fix(monkeypatch):
    service = _lifecycle_service()
    owner_headers = {"X-User-ID": "repair-test-owner"}
    _patch_test_settings(
        monkeypatch,
        auth_enabled=True,
        auth_provider="development",
        rate_limit_enabled=False,
    )

    provider_client = FakeClient([
        [{"lat": "12.97", "lon": "77.59"}],
        {"elements": [_overpass_element()]},
    ])
    monkeypatch.setattr(
        "app.api.routes.repair_shops.RepairShopService",
        lambda: RepairShopService(provider_client),
    )
    monkeypatch.setitem(
        app.dependency_overrides,
        get_troubleshooting_service,
        lambda: service,
    )

    with TestClient(app) as client:
        started = client.post(
            "/api/troubleshoot/start",
            json={"problem": "Test-only repair shop fallback check"},
            headers=owner_headers,
        )
        assert started.status_code == 200
        session_id = started.json()["session_id"]
        assert started.json()["step"]["step_id"] == "describe_problem"

        unresolved = client.post(
            f"/api/troubleshoot/{session_id}/unresolved",
            headers=owner_headers,
        )
        assert unresolved.status_code == 200
        assert unresolved.json()["status"] == "unresolved"

        forbidden = client.get(
            f"/api/troubleshoot/{session_id}/repair-shops",
            params={"pin_code": "560001"},
            headers={"X-User-ID": "different-test-owner"},
        )
        assert forbidden.status_code == 404
        assert provider_client.calls == []

        searched = client.get(
            f"/api/troubleshoot/{session_id}/repair-shops",
            params={"pin_code": "560001"},
            headers=owner_headers,
        )

    assert searched.status_code == 200
    assert searched.json()["session_id"] == session_id
    assert searched.json()["shops"][0]["name"] == "Laptop Repair Center"
    assert [call[0] for call in provider_client.calls] == ["GET", "POST"]
    assert service.get_session(session_id, owner_id="repair-test-owner").status == "unresolved"
    assert service.get_session(session_id, owner_id="repair-test-owner").fix_result is None


@pytest.mark.skipif(
    os.getenv("TECHFIX_LIVE_REPAIR_SHOPS") != "1",
    reason="set TECHFIX_LIVE_REPAIR_SHOPS=1 to call public Nominatim and Overpass services",
)
def test_live_repair_search_through_api_lifecycle(monkeypatch):
    service = _lifecycle_service()
    _patch_test_settings(
        monkeypatch,
        auth_enabled=False,
        rate_limit_enabled=False,
    )
    monkeypatch.setitem(
        app.dependency_overrides,
        get_troubleshooting_service,
        lambda: service,
    )
    pin_code = os.getenv("TECHFIX_REPAIR_SHOPS_PIN_CODE", "560001")

    with TestClient(app) as client:
        started = client.post(
            "/api/troubleshoot/start",
            json={"problem": "Test-only live repair shop lookup"},
        )
        assert started.status_code == 200
        session_id = started.json()["session_id"]
        unresolved = client.post(f"/api/troubleshoot/{session_id}/unresolved")
        assert unresolved.status_code == 200
        response = client.get(
            f"/api/troubleshoot/{session_id}/repair-shops",
            params={"pin_code": pin_code},
        )

    if response.status_code == 502:
        print("LIVE_PROVIDER=unavailable status=502 (Nominatim/Overpass upstream error)")
        pytest.skip("Public OpenStreetMap provider is temporarily unavailable.")
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["session_id"] == session_id
    assert isinstance(result["shops"], list)
    print(
        "LIVE_PROVIDER=Nominatim+Overpass "
        f"PIN={pin_code} shops={len(result['shops'])}"
    )
