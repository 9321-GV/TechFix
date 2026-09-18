import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models.troubleshoot import TroubleshootFixApprovalResponse
from app.services.fixes import Fix, FixExecutor, FixRegistry
from app.services.fixes.models import FixResult
from app.services.fixes.types import ActionOutcome
from app.services.rag.models import RetrievedChunk
from app.services.troubleshooter.agent import (
    AgentDecisionError,
    TroubleshootingAgent,
)
from app.services.troubleshooter.manager import (
    InvalidSessionUpdateError,
    SessionNotFoundError,
    TroubleshooterSessionManager,
)
from app.services.troubleshooter.models import ProposedFix
from app.services.troubleshooter.service import (
    InvalidFixApprovalError,
    TroubleshootingService,
    get_troubleshooting_service,
)


def make_fix(fix_id: str = "flush_dns_cache", confirmation: bool = True) -> Fix:
    return Fix(
        fix_id=fix_id,
        name="Flush DNS cache",
        description="Clear the Windows DNS resolver cache.",
        category="network",
        risk_level="low",
        requires_confirmation=confirmation,
        supported_platform="Windows",
        verification_method="DNS lookup",
    )


class FakeRetriever:
    def retrieve(self, query: str, limit: int, context=None) -> list[RetrievedChunk]:
        return [RetrievedChunk(text="Use DNS flush.", metadata={"document_name": "dns.md", "source": "dns.md"}, score=1)]


class FakeLLM:
    def __init__(self, response: dict) -> None:
        self.response = response

    def respond(self, message: str, context=None, instructions=None) -> str:
        return json.dumps(self.response)

    def respond_structured(self, message: str, context=None, instructions=None, json_schema=None) -> str:
        return json.dumps(self.response)


def build_agent(response: dict, registry: FixRegistry | None = None) -> TroubleshootingAgent:
    return TroubleshootingAgent(FakeRetriever(), FakeLLM(response), fix_registry=registry)


def proposed(fix: Fix) -> ProposedFix:
    return ProposedFix(
        fix_id=fix.fix_id,
        name=fix.name,
        description=fix.description,
        risk_level=fix.risk_level,
        requires_confirmation=fix.requires_confirmation,
    )


def service_with_proposal(action, verification=None, platform=True):
    registry = FixRegistry()
    fix = make_fix()
    registry.register_fix(fix, action, verification=verification)
    manager = TroubleshooterSessionManager()
    session = manager.create_session("DNS problem")
    manager.update_session(session.session_id, proposed_fix=proposed(fix), status="diagnosed")
    executor = FixExecutor(registry, platform_detector=lambda: platform)
    service = TroubleshootingService(manager, build_agent({"status": "insufficient_information", "step": None}), registry, executor)
    return service, manager, session.session_id, fix


def test_agent_proposes_valid_registered_fix() -> None:
    registry = FixRegistry()
    registry.register_fix(make_fix(), lambda: ActionOutcome("done"))
    agent = build_agent(
        {"status": "ready_for_fix", "diagnosis": "DNS cache issue", "proposed_fix_id": "flush_dns_cache", "step": None},
        registry,
    )

    decision = agent.next_step(TroubleshooterSessionManager().create_session("DNS issue"))

    assert decision.status == "ready_for_fix"
    assert decision.proposed_fix and decision.proposed_fix.fix_id == "flush_dns_cache"


def test_unknown_fix_proposal_becomes_safe_insufficient_state() -> None:
    agent = build_agent(
        {"status": "ready_for_fix", "diagnosis": "Unknown", "proposed_fix_id": "not_registered", "step": None},
        FixRegistry(),
    )

    decision = agent.next_step(TroubleshooterSessionManager().create_session("Issue"))

    assert decision.status == "insufficient_information"
    assert decision.proposed_fix is None


def test_agent_rejects_command_fields_from_llm_output() -> None:
    agent = build_agent({"status": "ready_for_fix", "fix_id": "flush_dns_cache", "command": "ipconfig /flushdns"})

    with pytest.raises(AgentDecisionError):
        agent.next_step(TroubleshooterSessionManager().create_session("DNS issue"))


def test_request_fix_returns_proposal_without_execution() -> None:
    service, _, session_id, fix = service_with_proposal(lambda: ActionOutcome("done"))

    result = service.request_fix(session_id)

    assert result.fix_id == fix.fix_id


def test_denied_approval_does_not_execute() -> None:
    calls: list[str] = []
    service, manager, session_id, _ = service_with_proposal(
        lambda: calls.append("executed") or ActionOutcome("done"), verification=lambda: True
    )

    session, result, _ = service.approve_fix(session_id, "flush_dns_cache", confirmed=False)

    assert result.status == "denied"
    assert calls == []
    assert session.status == "diagnosed"
    assert manager.get_session(session_id).fix_result.status == "denied"


def test_wrong_fix_id_and_missing_session_never_execute() -> None:
    calls: list[str] = []
    service, _, session_id, _ = service_with_proposal(lambda: calls.append("executed") or ActionOutcome("done"))

    with pytest.raises(InvalidFixApprovalError):
        service.approve_fix(session_id, "other_fix", confirmed=True)
    with pytest.raises(SessionNotFoundError):
        service.approve_fix("session_missing", "flush_dns_cache", confirmed=True)
    assert calls == []


def test_successful_verified_execution_resolves_and_stores_result() -> None:
    service, manager, session_id, _ = service_with_proposal(
        lambda: ActionOutcome("DNS cache cleared"), verification=lambda: True
    )

    session, result, fix = service.approve_fix(session_id, "flush_dns_cache", confirmed=True)

    assert result.status == "success"
    assert result.verification_result is True
    assert session.status == "resolved"
    assert manager.get_session(session_id).fix_result.fix_id == fix.fix_id


def test_approval_api_returns_execution_and_verification_result() -> None:
    service, _, session_id, _ = service_with_proposal(
        lambda: ActionOutcome("DNS cache cleared"), verification=lambda: True
    )
    app.dependency_overrides[get_troubleshooting_service] = lambda: service
    client = TestClient(app)
    try:
        response = client.post(
            f"/api/troubleshoot/{session_id}/fix/approve",
            json={"fix_id": "flush_dns_cache", "confirmed": True},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["status"] == "resolved"
    assert response.json()["execution_status"] == "success"
    assert response.json()["verification"] == {"passed": True}


def test_failed_verification_does_not_resolve() -> None:
    service, _, session_id, _ = service_with_proposal(
        lambda: ActionOutcome("ran"), verification=lambda: False
    )

    session, result, _ = service.approve_fix(session_id, "flush_dns_cache", confirmed=True)

    assert result.status == "failed"
    assert result.verification_result is False
    assert session.status == "failed"


def test_unsupported_platform_does_not_execute() -> None:
    calls: list[str] = []
    service, _, session_id, _ = service_with_proposal(
        lambda: calls.append("executed") or ActionOutcome("done"), platform=False
    )

    _, result, _ = service.approve_fix(session_id, "flush_dns_cache", confirmed=True)

    assert result.status == "not_supported"
    assert calls == []


def test_approval_api_rejects_arbitrary_command_and_returns_safe_result() -> None:
    service, _, session_id, _ = service_with_proposal(lambda: ActionOutcome("done"))
    app.dependency_overrides[get_troubleshooting_service] = lambda: service
    client = TestClient(app)
    try:
        injected = client.post(
            f"/api/troubleshoot/{session_id}/fix/approve",
            json={"fix_id": "flush_dns_cache", "confirmed": True, "command": "whoami"},
        )
        wrong = client.post(
            f"/api/troubleshoot/{session_id}/fix/approve",
            json={"fix_id": "unknown", "confirmed": True},
        )
    finally:
        app.dependency_overrides.clear()

    assert injected.status_code == 422
    assert wrong.status_code == 409
