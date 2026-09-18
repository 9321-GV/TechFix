"""Deterministic full-stack orchestration tests; no real OS or provider calls."""

import inspect
import json

import pytest

from app.services.device.models import DeviceProfile
from app.services.device.service import DeviceIdentityService
from app.services.diagnostics.executor import DiagnosticExecutor
from app.services.diagnostics.models import Diagnostic
from app.services.diagnostics.registry import DiagnosticRegistry
from app.services.diagnostics.types import DiagnosticOutcome
from app.services.fixes.executor import FixExecutor
from app.services.fixes.models import Fix
from app.services.fixes.registry import FixRegistry
from app.services.fixes.types import ActionOutcome
from app.services.llm.exceptions import LLMProviderError
from app.services.media.models import ImageAnalysisResult
from app.services.media.service import ImageAnalysisService
from app.services.rag.models import RetrievedChunk
from app.services.troubleshooter.agent import TroubleshootingAgent
from app.services.troubleshooter.manager import TroubleshooterSessionManager
from app.services.troubleshooter.service import InvalidDiagnosticRequestError, TroubleshootingService


PROFILE = DeviceProfile(
    manufacturer="Lenovo", model="IdeaPad 5", operating_system="Windows",
    os_version="11", os_build="10.0.26100", architecture="AMD64",
    cpu_model="Test CPU", logical_processors=8, total_memory_bytes=17179869184,
)


class FakeRetriever:
    def __init__(self): self.queries = []
    def retrieve(self, query, limit, context=None):
        self.queries.append(query)
        return [RetrievedChunk("DNS evidence can explain connected but no internet.", {"document_name": "wifi.md", "source": "windows/wifi.md"}, .9)]


class FakeLLM:
    def __init__(self):
        self.prompts = []
        self.decisions = [
            {"status": "needs_user_input", "step": None},
            {"status": "needs_user_input", "step": None},
            {"status": "needs_diagnostic", "diagnostic_id": "network_status", "reason": "Check Wi-Fi state."},
            {"status": "needs_diagnostic", "diagnostic_id": "network_connectivity", "reason": "Check internet reachability."},
            {"status": "ready_for_fix", "diagnosis": "DNS/connectivity issue", "proposed_fix_id": "flush_dns_cache"},
        ]
    def respond(self, message, context=None, instructions=None):
        self.prompts.append((message, context, instructions))
        return json.dumps(self.decisions.pop(0))

    def respond_structured(self, message, context=None, instructions=None, json_schema=None):
        self.prompts.append((message, context, instructions))
        return json.dumps(self.decisions.pop(0))


class FakeVision:
    def __init__(self, failure=None): self.failure, self.calls = failure, 0
    def analyze(self, image_bytes, mime_type):
        self.calls += 1
        if self.failure: raise self.failure
        return ImageAnalysisResult(status="success", visible_text=["Connected, No Internet"], ui_elements=["Wi-Fi settings"], observations=["Wi-Fi is enabled", "Network reports no internet"])


def _diagnostic_registry():
    registry = DiagnosticRegistry()
    for diagnostic_id, outcome in [
        ("network_status", DiagnosticOutcome("Wi-Fi connected.", {"wifi_connected": True})),
        ("network_connectivity", DiagnosticOutcome("Internet connectivity failed.", {"internet_available": False})),
    ]:
        registry.register_diagnostic(Diagnostic(diagnostic_id=diagnostic_id, name=diagnostic_id, description="safe", category="network", supported_platform="Windows", risk_level="none", read_only=True), lambda result=outcome: result)
    return registry


def _fix_registry(fails=False, verifies=True):
    registry = FixRegistry()
    def action():
        if fails: raise RuntimeError("simulated failure")
        return ActionOutcome("DNS cache flushed.", {"operation": "predefined"})
    registry.register_fix(Fix(fix_id="flush_dns_cache", name="Flush DNS", description="predefined", category="network", risk_level="low", requires_confirmation=True, supported_platform="Windows", verification_method="predefined check"), action, verification=lambda: verifies)
    return registry


def _service(fix_fails=False, verifies=True, vision_failure=None):
    diagnostics, fixes = _diagnostic_registry(), _fix_registry(fix_fails, verifies)
    retriever, llm, manager = FakeRetriever(), FakeLLM(), TroubleshooterSessionManager()
    agent = TroubleshootingAgent(retriever, llm, fix_registry=fixes, diagnostic_registry=diagnostics)
    service = TroubleshootingService(
        manager, agent, fix_registry=fixes, fix_executor=FixExecutor(fixes, platform_detector=lambda: True),
        diagnostic_registry=diagnostics, diagnostic_executor=DiagnosticExecutor(diagnostics, platform_detector=lambda: True),
        image_analysis_service=ImageAnalysisService(FakeVision(vision_failure), 100, ("image/png",)),
        device_identity_service=DeviceIdentityService(collector=lambda: PROFILE, platform_detector=lambda: True),
    )
    return service, manager, retriever, llm


def _reach_fix_proposal(service):
    session, _ = service.start("My laptop is connected to Wi-Fi but I cannot access the internet.")
    service.collect_device_for_session(session.session_id)
    service.analyze_image_for_session(session.session_id, b"screenshot", "image/png")
    service.respond(session.session_id, "Wi-Fi is enabled. The laptop is connected to the router. Websites do not load.")
    service.request_diagnostic(session.session_id, "network_status")
    return session, service.request_diagnostic(session.session_id, "network_connectivity")


def test_full_intelligent_troubleshooting_workflow_resolves_after_verified_fix():
    service, manager, retriever, llm = _service()
    session, (updated, second_result, decision) = _reach_fix_proposal(service)

    assert second_result.data["internet_available"] is False
    assert decision.status == "ready_for_fix"
    assert updated.proposed_fix and updated.proposed_fix.fix_id == "flush_dns_cache"
    stored = manager.get_session(session.session_id)
    assert stored.device_profile == PROFILE
    assert stored.visual_observations[0].visible_text == ["Connected, No Internet"]
    assert [item.diagnostic_id for item in stored.diagnostic_results] == ["network_status", "network_connectivity"]
    with pytest.raises(InvalidDiagnosticRequestError):
        service.request_diagnostic(session.session_id, "network_connectivity")
    assert "Lenovo" in retriever.queries[-1]
    assert any("visual_observations" in prompt for prompt, _, _ in llm.prompts)

    resolved, fix_result, _ = service.approve_fix(session.session_id, "flush_dns_cache", confirmed=True)
    assert fix_result.status == "success" and fix_result.verification_result is True
    assert resolved.status == "resolved" and resolved.fix_result == fix_result


def test_failures_and_untrusted_inputs_never_resolve_session():
    service, manager, _, _ = _service(fix_fails=True)
    session, (_, _, _) = _reach_fix_proposal(service)
    failed, result, _ = service.approve_fix(session.session_id, "flush_dns_cache", True)
    assert result.status == "failed" and failed.status != "resolved"

    service, manager, _, _ = _service()
    session, _ = service.start("network issue")
    with pytest.raises(InvalidDiagnosticRequestError): service.request_diagnostic(session.session_id, "unknown; command")
    assert manager.get_session(session.session_id).diagnostic_results == []
    with pytest.raises(Exception): service.approve_fix(session.session_id, "unknown_fix", True)
    assert manager.get_session(session.session_id).status != "resolved"

    vision_service, vision_manager, _, _ = _service(vision_failure=LLMProviderError("provider down"))
    vision_session, _ = vision_service.start("network issue")
    with pytest.raises(LLMProviderError): vision_service.analyze_image_for_session(vision_session.session_id, b"x", "image/png")
    assert vision_manager.get_session(vision_session.session_id).visual_observations == []

    verification_service, _, _, _ = _service(verifies=False)
    verification_session, _ = _reach_fix_proposal(verification_service)
    after_verification, verification_result, _ = verification_service.approve_fix(verification_session.session_id, "flush_dns_cache", True)
    assert verification_result.verification_result is False
    assert after_verification.status != "resolved"


def test_security_and_architecture_boundaries_are_preserved():
    service, manager, _, _ = _service()
    session, _ = service.start("network issue")
    assert "command" not in inspect.signature(DiagnosticExecutor.execute).parameters
    assert "command" not in inspect.signature(FixExecutor.execute).parameters
    assert "image_bytes" not in manager.get_session(session.session_id).model_dump()
    assert set(PROFILE.model_dump()).isdisjoint({"serial_number", "mac_address", "credentials", "personal_files"})
    assert not hasattr(FakeVision(), "execute")

    # Unknown LLM proposals are converted into safe, non-executable decisions.
    diagnostics, fixes = _diagnostic_registry(), _fix_registry()
    fake = type("LLM", (), {"respond": lambda *_args, **_kwargs: json.dumps({"status": "ready_for_fix", "proposed_fix_id": "unknown_fix"})})()
    agent = TroubleshootingAgent(FakeRetriever(), fake, fix_registry=fixes, diagnostic_registry=diagnostics)
    decision = agent.next_step(session)
    assert decision.status == "insufficient_information" and decision.proposed_fix is None

    unknown_diagnostic_llm = type("LLM", (), {"respond": lambda *_args, **_kwargs: json.dumps({"status": "needs_diagnostic", "diagnostic_id": "unknown"})})()
    diagnostic_decision = TroubleshootingAgent(FakeRetriever(), unknown_diagnostic_llm, fix_registry=fixes, diagnostic_registry=diagnostics).next_step(session)
    assert diagnostic_decision.status == "insufficient_information" and diagnostic_decision.diagnostic_id is None
