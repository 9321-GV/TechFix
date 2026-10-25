"""Comprehensive tests for the first 5 safe automatic fixes and troubleshooting flows."""

import json
import pytest

from app.services.fixes.builtins import create_default_registry
from app.services.fixes.executor import FixExecutor
from app.services.fixes.models import FixResult
from app.services.fixes.types import ActionOutcome
from app.services.fixes.actions import (
    audio as audio_actions,
    memory as memory_actions,
    wifi as wifi_actions,
    windows_update as wu_actions,
)
from app.services.troubleshooter.agent import TroubleshootingAgent
from app.services.troubleshooter.manager import TroubleshooterSessionManager
from app.services.troubleshooter.models import ProposedFix
from app.services.troubleshooter.service import TroubleshootingService, InvalidFixApprovalError
from app.services.troubleshooter.component_scanner import scan_problem_components, classify_problem_category


class FakeRetriever:
    def retrieve(self, query: str, limit: int, context=None):
        return []


class FakeLLM:
    def __init__(self, response: dict) -> None:
        self.response = response

    def respond(self, message: str, context=None, instructions=None) -> str:
        return json.dumps(self.response)

    def respond_structured(self, message: str, context=None, instructions=None, json_schema=None) -> str:
        return json.dumps(self.response)


def build_agent(response: dict, registry=None) -> TroubleshootingAgent:
    return TroubleshootingAgent(FakeRetriever(), FakeLLM(response), fix_registry=registry)


# ===========================================================================
# 1. REGISTRATION & LOOKUP TESTS
# ===========================================================================

def test_default_registry_contains_all_safe_fixes() -> None:
    registry = create_default_registry()

    expected_fix_ids = {
        "network_connectivity_test",
        "ping_test",
        "dns_lookup_test",
        "flush_dns_cache",
        "wifi_adapter_restart",
        "audio_service_restart",
        "windows_update_services_restart",
        "memory_selected_app_close",
    }

    registered_ids = {fix.fix_id for fix in registry.list_fixes()}
    assert expected_fix_ids <= registered_ids

    # Verify overheating has NO registered automatic fix
    assert not registry.has_fix("overheating_fix")
    assert not registry.has_fix("automatic_cooling")


def test_fix_metadata_properties() -> None:
    registry = create_default_registry()

    wifi_fix = registry.get_fix("wifi_adapter_restart").metadata
    assert wifi_fix.category == "network"
    assert wifi_fix.requires_confirmation is True
    assert wifi_fix.risk_level == "medium"
    assert wifi_fix.supported_platform.lower() == "windows"

    audio_fix = registry.get_fix("audio_service_restart").metadata
    assert audio_fix.category == "audio"
    assert audio_fix.requires_confirmation is True
    assert audio_fix.risk_level == "medium"

    wu_fix = registry.get_fix("windows_update_services_restart").metadata
    assert wu_fix.category == "system"
    assert wu_fix.requires_confirmation is True
    assert wu_fix.risk_level == "medium"

    mem_fix = registry.get_fix("memory_selected_app_close").metadata
    assert mem_fix.category == "performance"
    assert mem_fix.requires_confirmation is True
    assert mem_fix.risk_level == "medium"


# ===========================================================================
# 2. CONFIRMATION & PLATFORM GATING
# ===========================================================================

@pytest.mark.parametrize("fix_id", [
    "wifi_adapter_restart",
    "audio_service_restart",
    "windows_update_services_restart",
    "memory_selected_app_close",
])
def test_all_new_fixes_require_confirmation(fix_id: str) -> None:
    registry = create_default_registry()
    executor = FixExecutor(registry, platform_detector=lambda: True)

    # Denied without explicit confirmation
    denied = executor.execute(fix_id, confirmed=False)
    assert denied.status == "denied"
    assert "confirmation is required" in denied.message.lower()


@pytest.mark.parametrize("fix_id", [
    "wifi_adapter_restart",
    "audio_service_restart",
    "windows_update_services_restart",
    "memory_selected_app_close",
])
def test_all_new_fixes_rejected_on_non_windows(fix_id: str) -> None:
    registry = create_default_registry()
    executor = FixExecutor(registry, platform_detector=lambda: False)

    unsupported = executor.execute(fix_id, confirmed=True)
    assert unsupported.status == "not_supported"


# ===========================================================================
# 3. ACTION & VERIFICATION UNIT TESTS
# ===========================================================================

def test_wifi_adapter_restart_and_verification(monkeypatch) -> None:
    calls = []

    class MockProcess:
        returncode = 0
        stdout = "Wi-Fi\n"
        stderr = ""

    def mock_run(cmd, **kwargs):
        calls.append(cmd)
        return MockProcess()

    monkeypatch.setattr(wifi_actions, "_find_wifi_adapter_name", lambda: "Wi-Fi")
    monkeypatch.setattr(wifi_actions.subprocess, "run", mock_run)
    monkeypatch.setattr(
        wifi_actions.psutil,
        "net_if_stats",
        lambda: {"Wi-Fi": type("InterfaceStats", (), {"isup": True})()},
    )

    outcome = wifi_actions.restart_wifi_adapter()
    assert "restarted" in outcome.message
    assert outcome.details["adapter_name"] == "Wi-Fi"

    verified = wifi_actions.verify_wifi_adapter()
    assert verified is True
    assert "-ErrorAction Stop" in calls[0][-1]
    assert "exit 1" in calls[0][-1]
    assert calls[0][-1].find("Restart-NetAdapter") >= 0
    assert len(calls) == 1


def test_wifi_adapter_restart_failure_handled(monkeypatch) -> None:
    class MockFail:
        returncode = 1
        stdout = ""
        stderr = "PermissionDenied: Access is denied"

    monkeypatch.setattr(wifi_actions, "_find_wifi_adapter_name", lambda: "Wi-Fi")
    monkeypatch.setattr(wifi_actions.subprocess, "run", lambda *a, **kw: MockFail())

    with pytest.raises(RuntimeError) as exc_info:
        wifi_actions.restart_wifi_adapter()
    assert "Administrator" in str(exc_info.value)


def test_wifi_adapter_restart_escapes_adapter_name_and_sets_timeout(monkeypatch) -> None:
    calls = []

    class MockProcess:
        returncode = 0
        stdout = ""
        stderr = ""

    monkeypatch.setattr(wifi_actions, "_find_wifi_adapter_name", lambda: "Wi-Fi' adapter")
    monkeypatch.setattr(
        wifi_actions.subprocess,
        "run",
        lambda command, **kwargs: calls.append((command, kwargs)) or MockProcess(),
    )

    wifi_actions.restart_wifi_adapter()

    assert "'Wi-Fi'' adapter'" in calls[0][0][-1]
    assert calls[0][1]["timeout"] == 30


def test_wifi_adapter_verification_waits_for_the_wifi_interface(monkeypatch) -> None:
    states = iter([False, True])
    monkeypatch.setattr(wifi_actions, "_find_wifi_adapter_name", lambda: "Wi-Fi")
    monkeypatch.setattr(
        wifi_actions.psutil,
        "net_if_stats",
        lambda: {"Wi-Fi": type("InterfaceStats", (), {"isup": next(states)})()},
    )
    monkeypatch.setattr(wifi_actions.time, "sleep", lambda _: None)

    assert wifi_actions.verify_wifi_adapter() is True


def test_wifi_adapter_verification_does_not_accept_other_interface(monkeypatch) -> None:
    monkeypatch.setattr(wifi_actions, "_find_wifi_adapter_name", lambda: "Wi-Fi")
    monkeypatch.setattr(
        wifi_actions.psutil,
        "net_if_stats",
        lambda: {
            "Ethernet": type("InterfaceStats", (), {"isup": True})(),
            "Wi-Fi": type("InterfaceStats", (), {"isup": False})(),
        },
    )
    monkeypatch.setattr(wifi_actions.time, "sleep", lambda _: None)

    assert wifi_actions.verify_wifi_adapter() is False


def test_audio_services_restart_and_verification(monkeypatch) -> None:
    class MockProcess:
        returncode = 0
        stdout = ""
        stderr = ""

    class MockService:
        def status(self):
            return "running"

    monkeypatch.setattr(audio_actions.subprocess, "run", lambda *a, **kw: MockProcess())
    monkeypatch.setattr(audio_actions.psutil, "win_service_get", lambda name: MockService())

    outcome = audio_actions.restart_audio_services()
    assert "AudioSrv" in outcome.details["services"]

    verified = audio_actions.verify_audio_services()
    assert verified is True


def test_windows_update_services_restart_and_verification(monkeypatch) -> None:
    class MockProcess:
        returncode = 0
        stdout = ""
        stderr = ""

    class MockService:
        def status(self):
            return "running"

    monkeypatch.setattr(wu_actions.subprocess, "run", lambda *a, **kw: MockProcess())
    monkeypatch.setattr(wu_actions.psutil, "win_service_get", lambda name: MockService())

    outcome = wu_actions.restart_windows_update_services()
    assert "wuauserv" in outcome.details["services"]

    verified = wu_actions.verify_windows_update_services()
    assert verified is True


def test_memory_close_user_process_and_verification(monkeypatch) -> None:
    fake_candidates = [
        {"pid": 9999, "name": "user_browser.exe", "memory_mb": 450.0, "username": "user"}
    ]

    class FakeProc:
        def __init__(self, pid):
            self.pid = pid

        def name(self):
            return "user_browser.exe"

        def terminate(self):
            pass

        def wait(self, timeout=3):
            pass

    monkeypatch.setattr(memory_actions, "get_candidate_user_processes", lambda min_memory_mb=50.0: fake_candidates)
    monkeypatch.setattr(memory_actions.psutil, "Process", lambda pid: FakeProc(pid))
    monkeypatch.setattr(memory_actions.psutil, "pid_exists", lambda pid: False)

    outcome = memory_actions.close_high_memory_user_process()
    assert "user_browser.exe" in outcome.message
    assert outcome.details["pid"] == 9999

    verified = memory_actions.verify_memory_relief()
    assert verified is True


def test_memory_close_never_terminates_protected_processes(monkeypatch) -> None:
    class FakeSystemProc:
        def name(self):
            return "svchost.exe"

    monkeypatch.setattr(
        memory_actions,
        "get_candidate_user_processes",
        lambda min_memory_mb=50.0: [{"pid": 100, "name": "svchost.exe", "memory_mb": 500.0}],
    )
    monkeypatch.setattr(memory_actions.psutil, "Process", lambda pid: FakeSystemProc())

    with pytest.raises(RuntimeError) as exc_info:
        memory_actions.close_high_memory_user_process()
    assert "protected" in str(exc_info.value).lower()


# ===========================================================================
# 4. PROBLEM CATEGORY CLASSIFICATION & SCANNER
# ===========================================================================

def test_problem_category_classification() -> None:
    assert classify_problem_category("Wi-Fi drops frequently") == "networking"
    assert classify_problem_category("Laptop overheating & loud fan") == "overheating"
    assert classify_problem_category("Audio not working") == "audio"
    assert classify_problem_category("High RAM / Slow performance") == "performance"
    assert classify_problem_category("Windows update stuck") == "windows_update"


def test_scenario_a_wifi_problem_scan() -> None:
    result = scan_problem_components("Wi-Fi drops frequently", executor=None)
    assert result.problem_category == "networking"
    assert len(result.component_checks) > 0


def test_scenario_b_audio_problem_scan_with_stopped_service(monkeypatch) -> None:
    from app.services.troubleshooter import component_scanner
    monkeypatch.setattr(component_scanner, "_check_windows_service_status", lambda name: "stopped")

    result = scan_problem_components("Audio not working", executor=None)
    assert result.problem_category == "audio"
    assert any(c.component == "Windows Audio Service" and c.status == "issue" for c in result.component_checks)
    assert result.matching_fix_id == "audio_service_restart"


def test_scenario_c_high_ram_scan_with_issue(monkeypatch) -> None:
    from app.services.diagnostics.models import DiagnosticResult
    from app.services.diagnostics.executor import DiagnosticExecutor

    class MockExecutor:
        def execute(self, diag_id):
            if diag_id == "memory_information":
                return DiagnosticResult(
                    diagnostic_id="memory_information",
                    status="success",
                    data={"total_bytes": 16 * 1024**3, "available_bytes": 1 * 1024**3, "utilization_percent": 93.5},
                    message="High memory",
                )
            return DiagnosticResult(diagnostic_id=diag_id, status="success", data={}, message="ok")

    result = scan_problem_components("High RAM / Slow performance", executor=MockExecutor())
    assert result.problem_category == "performance"
    assert any(c.component == "Memory" and c.status == "issue" for c in result.component_checks)
    assert result.matching_fix_id == "memory_selected_app_close"


def test_scenario_d_windows_update_scan_with_stopped_service(monkeypatch) -> None:
    from app.services.troubleshooter import component_scanner
    monkeypatch.setattr(component_scanner, "_check_windows_service_status", lambda name: "stopped")

    result = scan_problem_components("Windows update stuck", executor=None)
    assert result.problem_category == "windows_update"
    assert any(c.component == "Windows Update Service" and c.status == "issue" for c in result.component_checks)
    assert result.matching_fix_id == "windows_update_services_restart"


def test_scenario_e_overheating_has_no_automatic_fix() -> None:
    result = scan_problem_components("Laptop overheating & loud fan", executor=None)
    assert result.problem_category == "overheating"
    assert result.matching_fix_id is None
    assert "cleaning vents" in result.recommended_next_step.lower() or "airflow" in result.summary.lower()


# ===========================================================================
# 5. END-TO-END TROUBLESHOOTING SERVICE INTEGRATION
# ===========================================================================

def test_service_proposes_and_executes_audio_fix(monkeypatch) -> None:
    from app.services.troubleshooter import component_scanner
    monkeypatch.setattr(component_scanner, "_check_windows_service_status", lambda name: "stopped")

    registry = create_default_registry()
    # Mock audio fix actions
    registry._fixes["audio_service_restart"] = registry._fixes["audio_service_restart"].__class__(
        metadata=registry._fixes["audio_service_restart"].metadata,
        action=lambda: ActionOutcome("Windows Audio restarted", {"services": ["AudioSrv"]}),
        verification=lambda: True,
    )

    manager = TroubleshooterSessionManager()
    agent = build_agent({"status": "insufficient_information", "step": None}, registry)
    executor = FixExecutor(registry, platform_detector=lambda: True)
    service = TroubleshootingService(
        manager=manager,
        agent=agent,
        fix_registry=registry,
        fix_executor=executor,
    )

    session, _ = service.start("Audio not working")
    session, _, scan_result, _ = service.scan_device_and_components(session.session_id)

    # Verify proposed fix was automatically linked
    assert session.proposed_fix is not None
    assert session.proposed_fix.fix_id == "audio_service_restart"
    assert session.proposed_fix.requires_confirmation is True

    # Approve without confirmation -> Denied
    session, denied_result, _ = service.approve_fix(session.session_id, "audio_service_restart", confirmed=False)
    assert denied_result.status == "denied"

    # Approve with confirmation -> Executed and verified
    session, success_result, _ = service.approve_fix(session.session_id, "audio_service_restart", confirmed=True)
    assert success_result.status == "success"
    assert success_result.verification_result is True
    assert session.status == "resolved"


def test_service_overheating_does_not_propose_fix() -> None:
    registry = create_default_registry()
    manager = TroubleshooterSessionManager()
    agent = build_agent({"status": "insufficient_information", "step": None}, registry)
    executor = FixExecutor(registry, platform_detector=lambda: True)
    service = TroubleshootingService(
        manager=manager,
        agent=agent,
        fix_registry=registry,
        fix_executor=executor,
    )

    session, _ = service.start("Laptop overheating & loud fan")
    session, _, scan_result, _ = service.scan_device_and_components(session.session_id)

    assert session.proposed_fix is None
    assert scan_result.matching_fix_id is None
