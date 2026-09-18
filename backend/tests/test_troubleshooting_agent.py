import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.rag.models import RetrievedChunk
from app.services.troubleshooter.agent import (
    AgentDecisionError,
    TroubleshootingAgent,
    TroubleshootingDecision,
    TroubleshootingSource,
)
from app.services.troubleshooter.manager import SessionNotFoundError, TroubleshooterSessionManager
from app.services.troubleshooter.service import TroubleshootingService
from app.services.troubleshooter.models import DiagnosticStep
from app.services.troubleshooter.service import get_troubleshooting_service


class FakeRetriever:
    def __init__(self, chunks: list[RetrievedChunk]) -> None:
        self.chunks = chunks
        self.calls: list[tuple[str, int]] = []

    def retrieve(self, query: str, limit: int, context=None) -> list[RetrievedChunk]:
        self.calls.append((query, limit))
        return self.chunks


class FakeLLM:
    def __init__(self, decisions: list[dict]) -> None:
        self.decisions = decisions
        self.calls: list[tuple[str, str | None, str | None]] = []

    def respond(
        self,
        message: str,
        context: str | None = None,
        instructions: str | None = None,
    ) -> str:
        self.calls.append((message, context, instructions))
        return json.dumps(self.decisions.pop(0))

    def respond_structured(
        self,
        message: str,
        context: str | None = None,
        instructions: str | None = None,
        json_schema: dict | None = None,
    ) -> str:
        self.calls.append((message, context, instructions))
        return json.dumps(self.decisions.pop(0))


def _step(step_id: str, title: str) -> dict:
    return {
        "step_id": step_id,
        "description": title,
        "title": title,
        "instruction": f"Please {title.lower()}.",
        "purpose": "Collect one useful diagnostic observation.",
        "expected_response": "Tell me what you observe.",
        "risk_level": "none",
    }


def _service(decisions: list[dict], chunks: list[RetrievedChunk] | None = None):
    retriever = FakeRetriever(chunks or [])
    llm = FakeLLM(decisions)
    agent = TroubleshootingAgent(retriever, llm, top_k=2)
    manager = TroubleshooterSessionManager()
    return TroubleshootingService(manager, agent), manager, retriever, llm


def test_first_step_uses_rag_and_returns_sources() -> None:
    chunk = RetrievedChunk(
        text="Check whether Wi-Fi is enabled.",
        metadata={"document_name": "sample-wifi.md", "source": "windows/sample-wifi.md"},
        score=0.8,
    )
    service, manager, retriever, llm = _service(
        [{"status": "needs_user_input", "diagnosis": "Connectivity is unclear", "step": _step("check_wifi", "Check Wi-Fi" )}],
        [chunk],
    )

    session, decision = service.start("My WiFi is not working")

    assert retriever.calls[0][1] == 2
    assert llm.calls[0][1] and "Check whether Wi-Fi is enabled." in llm.calls[0][1]
    assert decision.step and decision.step.step_id == "check_wifi"
    assert decision.sources == [TroubleshootingSource(document_name="sample-wifi.md", source="windows/sample-wifi.md")]
    assert manager.get_session(session.session_id).current_step.step_id == "check_wifi"


def test_user_response_is_stored_and_next_step_changes() -> None:
    service, manager, _, _ = _service(
        [
            {"status": "needs_user_input", "diagnosis": "Connectivity is unclear", "step": _step("check_wifi", "Check Wi-Fi")},
            {"status": "diagnosed", "diagnosis": "Internet path issue", "step": _step("check_dns", "Check DNS")},
        ]
    )

    session, first = service.start("WiFi is not working")
    updated, second = service.respond(session.session_id, "Connected but no internet")

    stored = manager.get_session(session.session_id)
    assert first.step.step_id == "check_wifi"
    assert second.step.step_id == "check_dns"
    assert stored.observations[0].content == "Connected but no internet"
    assert stored.completed_steps[0].step_id == "check_wifi"
    assert updated.current_step.step_id == "check_dns"


def test_completed_step_is_rejected_if_llm_repeats_it() -> None:
    service, _, _, _ = _service(
        [
            {"status": "needs_user_input", "step": _step("check_wifi", "Check Wi-Fi")},
            {"status": "needs_user_input", "step": _step("check_wifi", "Check Wi-Fi again")},
        ]
    )
    session, _ = service.start("WiFi issue")

    with pytest.raises(AgentDecisionError):
        service.respond(session.session_id, "It is connected")


def test_failed_steps_are_included_in_agent_state() -> None:
    chunk = RetrievedChunk(text="Check DNS.", metadata={"document_name": "dns.md", "source": "dns.md"}, score=0.5)
    service, manager, _, llm = _service(
        [{"status": "needs_user_input", "step": _step("check_router", "Check router")},
         {"status": "needs_user_input", "step": _step("check_dns", "Check DNS")}], [chunk]
    )
    session, _ = service.start("Internet issue")
    manager.fail_step(session.session_id)
    current = manager.get_session(session.session_id)
    agent = service._agent
    decision = agent.next_step(current)

    assert decision.step.step_id == "check_dns"
    assert "check_router" in llm.calls[-1][0]


def test_insufficient_information_has_no_step_or_sources() -> None:
    service, _, retriever, _ = _service([{"status": "insufficient_information", "diagnosis": None, "step": None}])

    session, decision = service.start("Something is wrong")

    assert session.current_step is None
    assert decision.status == "insufficient_information"
    assert decision.step is None
    assert decision.sources == []
    assert retriever.calls


def test_troubleshoot_api_start_and_respond_return_structured_steps() -> None:
    service, _, _, _ = _service(
        [
            {"status": "needs_user_input", "diagnosis": "Unknown", "step": _step("one", "First step")},
            {"status": "needs_user_input", "diagnosis": "Narrowed", "step": _step("two", "Second step")},
        ]
    )
    app.dependency_overrides[get_troubleshooting_service] = lambda: service
    client = TestClient(app)
    try:
        start = client.post("/api/troubleshoot/start", json={"problem": "WiFi issue"})
        session_id = start.json()["session_id"]
        respond = client.post(
            f"/api/troubleshoot/{session_id}/respond", json={"response": "Not connected"}
        )
    finally:
        app.dependency_overrides.clear()

    assert start.status_code == 200
    assert start.json()["step"]["step_id"] == "one"
    assert respond.status_code == 200
    assert respond.json()["step"]["step_id"] == "two"


def test_invalid_and_nonexistent_troubleshooting_requests() -> None:
    service, _, _, _ = _service([])
    app.dependency_overrides[get_troubleshooting_service] = lambda: service
    client = TestClient(app)
    try:
        empty = client.post("/api/troubleshoot/start", json={"problem": " "})
        missing = client.post(
            "/api/troubleshoot/session_missing/respond", json={"response": "hello"}
        )
    finally:
        app.dependency_overrides.clear()

    assert empty.status_code == 422
    assert missing.status_code == 404
