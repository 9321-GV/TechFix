"""End-to-end verification of the Phase 6B controlled-fix workflow."""

import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.fixes import Fix, FixRegistry
from app.services.fixes.models import FixResult
from app.services.fixes.types import ActionOutcome
from app.services.rag.models import RetrievedChunk
from app.services.troubleshooter.agent import TroubleshootingAgent
from app.services.troubleshooter.manager import TroubleshooterSessionManager
from app.services.troubleshooter.service import TroubleshootingService, get_troubleshooting_service


class E2ERetriever:
    """Deterministic RAG fake that records every retrieval query."""

    def __init__(self) -> None:
        self.queries: list[tuple[str, int]] = []

    def retrieve(self, query: str, limit: int, context=None) -> list[RetrievedChunk]:
        self.queries.append((query, limit))
        return [
            RetrievedChunk(
                text="A DNS cache flush can be considered after connectivity checks.",
                metadata={"document_name": "sample-dns.md", "source": "sample-dns.md"},
                score=0.9,
            )
        ]


class E2ELLM:
    """Return a fixed sequence of diagnostic and fix-proposal decisions."""

    def __init__(self, decisions: list[dict]) -> None:
        self._decisions = decisions
        self.calls: list[tuple[str, str | None, str | None]] = []

    def respond(self, message: str, context=None, instructions=None) -> str:
        self.calls.append((message, context, instructions))
        return json.dumps(self._decisions.pop(0))


class E2EExecutor:
    """Mock FixExecutor: records calls and never invokes an OS action."""

    def __init__(self, result: FixResult) -> None:
        self.result = result
        self.calls: list[tuple[str, bool]] = []
        self.os_action_calls = 0

    def execute(self, fix_id: str, confirmed: bool = False) -> FixResult:
        self.calls.append((fix_id, confirmed))
        if self.result.status == "success":
            self.os_action_calls += 1
        return self.result


def _fix() -> Fix:
    return Fix(
        fix_id="flush_dns_cache",
        name="Flush DNS cache",
        description="Clear the Windows DNS resolver cache.",
        category="network",
        risk_level="low",
        requires_confirmation=True,
        supported_platform="Windows",
        verification_method="DNS lookup",
    )


def _step(step_id: str, title: str) -> dict[str, object]:
    return {
        "step_id": step_id,
        "description": title,
        "title": title,
        "instruction": f"Please {title.lower()}.",
        "purpose": "Collect the next useful observation.",
        "expected_response": "Tell me what you observe.",
        "risk_level": "none",
    }


def _result(status: str, verification: bool | None, message: str) -> FixResult:
    return FixResult(
        fix_id="flush_dns_cache",
        status=status,
        message=message,
        verification_result=verification,
        timestamp=datetime.now(timezone.utc),
    )


def _build_service(executor: E2EExecutor):
    registry = FixRegistry()
    registry.register_fix(_fix(), lambda: ActionOutcome("never called in E2E"))
    retriever = E2ERetriever()
    llm = E2ELLM(
        [
            {
                "status": "needs_user_input",
                "diagnosis": "Connectivity state is unclear",
                "step": _step("check_connection", "Check connection status"),
            },
            {
                "status": "diagnosed",
                "diagnosis": "Likely DNS/connectivity issue",
                "step": _step("check_dns", "Check DNS resolution"),
            },
            {
                "status": "ready_for_fix",
                "diagnosis": "DNS cache may be stale",
                "proposed_fix_id": "flush_dns_cache",
                "step": None,
            },
        ]
    )
    agent = TroubleshootingAgent(retriever, llm, top_k=2, fix_registry=registry)
    manager = TroubleshooterSessionManager()
    return TroubleshootingService(manager, agent, registry, executor), manager, retriever, llm


def _start_and_reach_proposal(service: TroubleshootingService) -> str:
    client = TestClient(app)
    start = client.post(
        "/api/troubleshoot/start",
        json={"problem": "My WiFi is connected but internet isn't working."},
    )
    assert start.status_code == 200
    session_id = start.json()["session_id"]
    assert start.json()["step"]["step_id"] == "check_connection"

    first_response = client.post(
        f"/api/troubleshoot/{session_id}/respond",
        json={"response": "It says connected but no internet."},
    )
    assert first_response.status_code == 200
    assert first_response.json()["step"]["step_id"] == "check_dns"

    second_response = client.post(
        f"/api/troubleshoot/{session_id}/respond",
        json={"response": "DNS lookup is failing."},
    )
    assert second_response.status_code == 200
    assert second_response.json()["status"] == "ready_for_fix"
    assert second_response.json()["proposed_fix"]["fix_id"] == "flush_dns_cache"
    return session_id


def test_phase6b_complete_api_workflow_resolves_after_verified_fix() -> None:
    executor = E2EExecutor(_result("success", True, "DNS cache cleared and verified."))
    service, manager, retriever, llm = _build_service(executor)
    app.dependency_overrides[get_troubleshooting_service] = lambda: service
    try:
        session_id = _start_and_reach_proposal(service)
        proposed = manager.get_session(session_id).proposed_fix
        assert proposed and proposed.fix_id == "flush_dns_cache"

        approved = TestClient(app).post(
            f"/api/troubleshoot/{session_id}/fix/approve",
            json={"fix_id": "flush_dns_cache", "confirmed": True},
        )
    finally:
        app.dependency_overrides.clear()

    stored = manager.get_session(session_id)
    assert approved.status_code == 200
    assert executor.calls == [("flush_dns_cache", True)]
    assert executor.os_action_calls == 1
    assert approved.json()["execution_status"] == "success"
    assert approved.json()["verification"] == {"passed": True}
    assert stored.fix_result and stored.fix_result.verification_result is True
    assert stored.status == "resolved"
    assert len(retriever.queries) == 3
    assert all(call[1] == 2 for call in retriever.queries)
    assert all(call[2] for call in llm.calls)


@pytest.mark.parametrize(
    ("result", "expected_status"),
    [
        (_result("failed", None, "Execution failed."), "failed"),
        (_result("failed", False, "Verification failed."), "failed"),
    ],
)
def test_phase6b_failed_execution_or_verification_never_resolves(result, expected_status) -> None:
    executor = E2EExecutor(result)
    service, manager, _, _ = _build_service(executor)
    app.dependency_overrides[get_troubleshooting_service] = lambda: service
    try:
        session_id = _start_and_reach_proposal(service)
        approved = TestClient(app).post(
            f"/api/troubleshoot/{session_id}/fix/approve",
            json={"fix_id": "flush_dns_cache", "confirmed": True},
        )
    finally:
        app.dependency_overrides.clear()

    stored = manager.get_session(session_id)
    assert approved.status_code == 200
    assert approved.json()["execution_status"] == "failed"
    assert stored.status == expected_status != "resolved"
    assert executor.calls == [("flush_dns_cache", True)]


def test_phase6b_denial_does_not_execute_or_resolve() -> None:
    executor = E2EExecutor(_result("denied", None, "Confirmation required."))
    service, manager, _, _ = _build_service(executor)
    app.dependency_overrides[get_troubleshooting_service] = lambda: service
    try:
        session_id = _start_and_reach_proposal(service)
        denied = TestClient(app).post(
            f"/api/troubleshoot/{session_id}/fix/approve",
            json={"fix_id": "flush_dns_cache", "confirmed": False},
        )
    finally:
        app.dependency_overrides.clear()

    assert denied.status_code == 200
    assert denied.json()["execution_status"] == "denied"
    assert manager.get_session(session_id).status != "resolved"
    assert executor.calls == [("flush_dns_cache", False)]
    assert executor.os_action_calls == 0


def test_phase6b_wrong_fix_id_does_not_execute() -> None:
    executor = E2EExecutor(_result("success", True, "Should not run."))
    service, manager, _, _ = _build_service(executor)
    app.dependency_overrides[get_troubleshooting_service] = lambda: service
    try:
        session_id = _start_and_reach_proposal(service)
        wrong = TestClient(app).post(
            f"/api/troubleshoot/{session_id}/fix/approve",
            json={"fix_id": "unknown_fix", "confirmed": True},
        )
    finally:
        app.dependency_overrides.clear()

    assert wrong.status_code == 409
    assert executor.calls == []
    assert manager.get_session(session_id).status != "resolved"
