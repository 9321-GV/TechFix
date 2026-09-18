from app.services.diagnostics.models import Diagnostic, DiagnosticResult
from app.services.diagnostics.registry import DiagnosticRegistry
from app.services.troubleshooter.agent import TroubleshootingDecision
from app.services.troubleshooter.manager import SessionNotFoundError, TroubleshooterSessionManager
from app.services.troubleshooter.service import InvalidDiagnosticRequestError, TroubleshootingService


class FakeAgent:
    def next_step(self, session):
        return TroubleshootingDecision(status="diagnosed", diagnosis="Evidence reviewed")


class FakeExecutor:
    def __init__(self): self.calls = []
    def execute(self, diagnostic_id):
        self.calls.append(diagnostic_id)
        return DiagnosticResult(diagnostic_id=diagnostic_id, status="success", message="collected", data={"safe": True})


def registry():
    r = DiagnosticRegistry()
    r.register_diagnostic(Diagnostic(diagnostic_id="memory_information", name="Memory", description="safe", category="system", supported_platform="Windows", risk_level="none", read_only=True), lambda: None)
    return r


def test_diagnostic_request_stores_evidence_and_executes_registered_only():
    manager, executor, reg = TroubleshooterSessionManager(), FakeExecutor(), registry()
    service = TroubleshootingService(manager, FakeAgent(), diagnostic_registry=reg, diagnostic_executor=executor)
    session = manager.create_session("slow laptop")
    manager.update_session(session.session_id, proposed_diagnostic_id="memory_information")
    updated, result, _ = service.request_diagnostic(session.session_id, "memory_information")
    assert result.status == "success"
    assert updated.diagnostic_results[0].diagnostic_id == "memory_information"
    assert executor.calls == ["memory_information"]


def test_unknown_or_missing_session_is_rejected_without_execution():
    manager, executor, reg = TroubleshooterSessionManager(), FakeExecutor(), registry()
    service = TroubleshootingService(manager, FakeAgent(), diagnostic_registry=reg, diagnostic_executor=executor)
    try:
        service.request_diagnostic("missing", "memory_information")
    except SessionNotFoundError:
        pass
    else:
        raise AssertionError("missing session accepted")
    session = manager.create_session("issue")
    try:
        service.request_diagnostic(session.session_id, "unknown")
    except InvalidDiagnosticRequestError:
        pass
    else:
        raise AssertionError("unknown diagnostic accepted")
    assert executor.calls == []
