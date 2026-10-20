"""Unit tests for problem-focused device scan and component health analysis."""

import pytest
from app.services.device.models import DeviceProfile
from app.services.diagnostics import Diagnostic, DiagnosticExecutor, DiagnosticRegistry
from app.services.diagnostics.models import DiagnosticResult
from app.services.diagnostics.types import DiagnosticOutcome
from app.services.troubleshooter.component_scanner import (
    classify_problem_category,
    scan_problem_components,
)


def _make_dummy_executor(outcomes: dict[str, DiagnosticOutcome]) -> DiagnosticExecutor:
    registry = DiagnosticRegistry()
    for diag_id, outcome in outcomes.items():
        registry.register_diagnostic(
            Diagnostic(
                diagnostic_id=diag_id,
                name=diag_id,
                description="test",
                category="test",
                supported_platform="Windows",
                risk_level="none",
                read_only=True,
            ),
            lambda o=outcome: o,
        )
    return DiagnosticExecutor(registry, platform_detector=lambda: True)


def test_classify_problem_categories():
    assert classify_problem_category("My Wi-Fi is not working") == "networking"
    assert classify_problem_category("I have no internet connection") == "networking"
    assert classify_problem_category("My laptop is very slow and lagging") == "performance"
    assert classify_problem_category("High CPU and memory usage") == "performance"
    assert classify_problem_category("My GPU is not working properly") == "gpu"
    assert classify_problem_category("NVIDIA GeForce graphics issues") == "gpu"
    assert classify_problem_category("My Bluetooth is not working") == "bluetooth"
    assert classify_problem_category("Cannot pair wireless headphones") == "bluetooth"
    assert classify_problem_category("C drive is completely full, out of space") == "storage"
    assert classify_problem_category("Speakers have no audio or sound") == "audio"
    assert classify_problem_category("I dropped my laptop and the screen is cracked") == "hardware_damage"
    assert classify_problem_category("Spilled water on the keyboard") == "hardware_damage"
    assert classify_problem_category("Something is wrong with my computer") == "general"


def test_wifi_problem_scan_flow():
    executor = _make_dummy_executor(
        {
            "network_status": DiagnosticOutcome(
                "Interfaces collected",
                {
                    "interfaces": [
                        {
                            "name": "Wi-Fi",
                            "is_up": True,
                            "speed_mbps": 300,
                            "connection_type": "wifi",
                            "ip_addresses": ["192.168.1.50"],
                        }
                    ]
                },
            ),
            "network_connectivity": DiagnosticOutcome(
                "Target reached",
                {"available": True, "target": "https://example.com", "latency_ms": 28.5},
            ),
        }
    )

    result = scan_problem_components("My Wi-Fi is slow", executor)
    assert result.problem_category == "networking"
    comp_names = [c.component for c in result.component_checks]
    assert "Wi-Fi Adapter" in comp_names
    assert "Network Connection" in comp_names
    assert "IP Configuration" in comp_names
    assert "Internet Connectivity" in comp_names
    assert "DNS" in comp_names

    # Assert no unrelated components like CPU/GPU are present
    assert "CPU Usage" not in comp_names
    assert "GPU" not in comp_names

    wifi_check = next(c for c in result.component_checks if c.component == "Wi-Fi Adapter")
    assert wifi_check.status == "normal"
    assert "Detected and enabled" in wifi_check.message


def test_wifi_disconnected_scan_flow(monkeypatch):
    monkeypatch.setattr("app.services.troubleshooter.component_scanner._check_local_gateway_reachability", lambda: (None, False))
    executor = _make_dummy_executor(
        {
            "network_status": DiagnosticOutcome(
                "Interfaces collected",
                {
                    "interfaces": [
                        {
                            "name": "Wi-Fi",
                            "is_up": True,
                            "speed_mbps": 300,
                            "connection_type": "wifi",
                            "ip_addresses": ["192.168.1.50"],
                        }
                    ]
                },
            ),
            "network_connectivity": DiagnosticOutcome(
                "Failed",
                {"available": False},
            ),
        }
    )

    result = scan_problem_components("My Wi-Fi is not connecting to the internet", executor)
    conn_check = next(c for c in result.component_checks if c.component == "Internet Connectivity")
    assert conn_check.status == "issue"
    assert "Wi-Fi adapter is detected and enabled" in result.summary
    assert "cannot establish internet connectivity" in result.summary


def test_performance_slow_laptop_scan_flow():
    executor = _make_dummy_executor(
        {
            "cpu_information": DiagnosticOutcome(
                "CPU collected",
                {"cpu_model": "Intel i5", "logical_processors": 8, "utilization_percent": 15.2},
            ),
            "memory_information": DiagnosticOutcome(
                "Memory collected",
                {"total_bytes": 17179869184, "available_bytes": 1500000000, "utilization_percent": 91.2},
            ),
            "storage_information": DiagnosticOutcome(
                "Storage collected",
                {"drive": "C:", "total_bytes": 500000000000, "free_bytes": 50000000000, "used_percent": 75.0},
            ),
        }
    )

    result = scan_problem_components("My laptop is very slow", executor)
    assert result.problem_category == "performance"
    comp_names = [c.component for c in result.component_checks]
    assert "CPU Usage" in comp_names
    assert "Memory" in comp_names
    assert "Storage" in comp_names
    assert "Disk Activity" in comp_names

    # Memory utilization is 91.2% -> should trigger issue
    mem_check = next(c for c in result.component_checks if c.component == "Memory")
    assert mem_check.status == "issue"
    assert "Memory usage is currently high" in result.summary


def test_gpu_problem_scan_flow():
    profile = DeviceProfile(
        manufacturer="ASUS",
        model="TUF Gaming",
        operating_system="Windows 11",
        os_version="24H2",
        os_build="26100",
        architecture="AMD64",
        cpu_model="Intel Core i5",
        logical_processors=12,
        total_memory_bytes=17179869184,
        gpu_model="NVIDIA GeForce RTX 2050",
    )

    result = scan_problem_components("My GPU is not working", None, device_profile=profile)
    assert result.problem_category == "gpu"
    comp_names = [c.component for c in result.component_checks]
    assert "GPU" in comp_names
    assert "GPU Driver" in comp_names
    assert "GPU Availability" in comp_names

    gpu_check = next(c for c in result.component_checks if c.component == "GPU")
    assert gpu_check.status == "normal"
    assert "NVIDIA GeForce RTX 2050" in gpu_check.detail

    driver_check = next(c for c in result.component_checks if c.component == "GPU Driver")
    assert driver_check.status == "not_checked"
    assert "No GPU driver diagnostic is currently available" in driver_check.message


def test_bluetooth_problem_scan_flow():
    result = scan_problem_components("My Bluetooth is not working", None)
    assert result.problem_category == "bluetooth"
    comp_names = [c.component for c in result.component_checks]
    assert "Bluetooth Adapter" in comp_names
    assert "Bluetooth Service" in comp_names
    assert "Bluetooth Device State" in comp_names

    # All uninstrumented bluetooth checks must report not_checked
    for c in result.component_checks:
        assert c.status == "not_checked"

    # Must NOT show unrelated CPU/Storage/GPU checks
    assert "CPU Usage" not in comp_names
    assert "GPU" not in comp_names
    assert "Storage" not in comp_names


def test_hardware_damage_scan_flow():
    result = scan_problem_components("I cracked my laptop screen", None)
    assert result.problem_category == "hardware_damage"
    hw_check = result.component_checks[0]
    assert hw_check.status == "not_checked"
    assert "Physical hardware damage cannot be verified" in hw_check.message
    assert "repair" in result.recommended_next_step.lower()


def test_diagnostic_failure_shows_unable_to_check():
    registry = DiagnosticRegistry()
    registry.register_diagnostic(
        Diagnostic(
            diagnostic_id="storage_information",
            name="Storage",
            description="test",
            category="storage",
            supported_platform="Windows",
            risk_level="none",
            read_only=True,
        ),
        lambda: (_ for _ in ()).throw(RuntimeError("Disk failure")),
    )
    executor = DiagnosticExecutor(registry, platform_detector=lambda: True)

    result = scan_problem_components("C drive full", executor)
    sto_check = next(c for c in result.component_checks if c.component == "Storage Space")
    assert sto_check.status == "unable_to_check"
    assert "could not be completed" in sto_check.message


# ===========================================================================
# REGRESSION TESTS FOR NETWORK DIAGNOSTIC CORRECTNESS
# ===========================================================================

def test_regression_fully_working_internet(monkeypatch):
    """Scenario 1: Fully working internet -> Internet Connectivity = normal."""
    executor = _make_dummy_executor(
        {
            "network_status": DiagnosticOutcome(
                "Interfaces collected",
                {
                    "interfaces": [
                        {
                            "name": "Wi-Fi",
                            "is_up": True,
                            "speed_mbps": 866,
                            "connection_type": "wifi",
                            "ip_addresses": ["192.168.1.100"],
                        }
                    ]
                },
            ),
            "network_connectivity": DiagnosticOutcome(
                "Target reached",
                {"available": True, "target": "http://www.msftconnecttest.com/connecttest.txt", "latency_ms": 32.1},
            ),
        }
    )
    monkeypatch.setattr("app.services.troubleshooter.component_scanner._check_dns_safe", lambda: (True, "DNS OK"))
    monkeypatch.setattr("app.services.troubleshooter.component_scanner._check_local_gateway_reachability", lambda: ("192.168.1.1", True))

    result = scan_problem_components("My Wi-Fi is slow", executor)

    checks_by_name = {c.component: c for c in result.component_checks}
    assert checks_by_name["Wi-Fi Adapter"].status == "normal"
    assert checks_by_name["Network Connection"].status == "normal"
    assert checks_by_name["IP Configuration"].status == "normal"
    assert checks_by_name["Internet Connectivity"].status == "normal"
    assert checks_by_name["Internet Connectivity"].message == "Internet connectivity verified"
    assert checks_by_name["DNS"].status == "normal"
    assert "operating normally" in result.summary


def test_regression_gateway_reachable_external_target_fails(monkeypatch):
    """Scenario 2: Gateway reachable but external test target fails -> Do not report definite 'No internet'."""
    executor = _make_dummy_executor(
        {
            "network_status": DiagnosticOutcome(
                "Interfaces collected",
                {
                    "interfaces": [
                        {
                            "name": "Wi-Fi",
                            "is_up": True,
                            "speed_mbps": 300,
                            "connection_type": "wifi",
                            "ip_addresses": ["192.168.1.100"],
                        }
                    ]
                },
            ),
            "network_connectivity": DiagnosticOutcome(
                "Connection failed",
                {"available": False},
            ),
        }
    )
    # Gateway is reachable, but external check failed
    monkeypatch.setattr("app.services.troubleshooter.component_scanner._check_local_gateway_reachability", lambda: ("192.168.1.1", True))
    monkeypatch.setattr("app.services.troubleshooter.component_scanner._check_dns_safe", lambda: (True, "DNS OK"))

    result = scan_problem_components("Internet issue", executor)

    checks_by_name = {c.component: c for c in result.component_checks}
    assert checks_by_name["Network Connection"].status == "normal"
    # Must NOT report "issue" or definite "No internet"
    conn_check = checks_by_name["Internet Connectivity"]
    assert conn_check.status != "issue"
    assert "inconclusive" in conn_check.message.lower()


def test_regression_no_internet_connectivity(monkeypatch):
    """Scenario 3: No internet connectivity and gateway unreachable -> Issue detected."""
    executor = _make_dummy_executor(
        {
            "network_status": DiagnosticOutcome(
                "Interfaces collected",
                {
                    "interfaces": [
                        {
                            "name": "Wi-Fi",
                            "is_up": True,
                            "speed_mbps": 300,
                            "connection_type": "wifi",
                            "ip_addresses": ["192.168.1.100"],
                        }
                    ]
                },
            ),
            "network_connectivity": DiagnosticOutcome(
                "Failed",
                {"available": False},
            ),
        }
    )
    # Gateway is unreachable
    monkeypatch.setattr("app.services.troubleshooter.component_scanner._check_local_gateway_reachability", lambda: (None, False))
    monkeypatch.setattr("app.services.troubleshooter.component_scanner._check_dns_safe", lambda: (False, "DNS lookup failed"))

    result = scan_problem_components("I have no internet", executor)

    checks_by_name = {c.component: c for c in result.component_checks}
    conn_check = checks_by_name["Internet Connectivity"]
    assert conn_check.status == "issue"
    assert "No internet connectivity detected" in conn_check.message
    assert "cannot establish internet connectivity" in result.summary


def test_regression_internet_works_but_dns_fails(monkeypatch):
    """Scenario 4: Internet works but DNS resolution fails -> DNS warning/issue, internet connectivity remains normal."""
    executor = _make_dummy_executor(
        {
            "network_status": DiagnosticOutcome(
                "Interfaces collected",
                {
                    "interfaces": [
                        {
                            "name": "Wi-Fi",
                            "is_up": True,
                            "speed_mbps": 300,
                            "connection_type": "wifi",
                            "ip_addresses": ["192.168.1.100"],
                        }
                    ]
                },
            ),
            "network_connectivity": DiagnosticOutcome(
                "Target reached",
                {"available": True, "target": "http://www.msftconnecttest.com/connecttest.txt", "latency_ms": 25.0},
            ),
        }
    )
    # Internet connectivity succeeds, but DNS resolution fails
    monkeypatch.setattr("app.services.troubleshooter.component_scanner._check_dns_safe", lambda: (False, "All DNS lookups failed"))
    monkeypatch.setattr("app.services.troubleshooter.component_scanner._check_local_gateway_reachability", lambda: ("192.168.1.1", True))

    result = scan_problem_components("Cannot open websites", executor)

    checks_by_name = {c.component: c for c in result.component_checks}
    # Internet Connectivity MUST remain normal
    assert checks_by_name["Internet Connectivity"].status == "normal"
    # DNS must report warning/problem detected
    assert checks_by_name["DNS"].status in ("warning", "issue")
    assert "DNS resolution problem detected" in checks_by_name["DNS"].message
    # Must NOT report "no internet" in summary
    assert "connected to the internet, but domain name resolution (DNS) is failing" in result.summary


def test_regression_wifi_adapter_disabled(monkeypatch):
    """Scenario 5: Wi-Fi adapter disabled/disconnected -> Wi-Fi Adapter issue."""
    executor = _make_dummy_executor(
        {
            "network_status": DiagnosticOutcome(
                "Interfaces collected",
                {
                    "interfaces": [
                        {
                            "name": "Wi-Fi",
                            "is_up": False,  # Disabled
                            "speed_mbps": 0,
                            "connection_type": "wifi",
                            "ip_addresses": [],
                        }
                    ]
                },
            ),
            "network_connectivity": DiagnosticOutcome(
                "Failed",
                {"available": False},
            ),
        }
    )
    monkeypatch.setattr("app.services.troubleshooter.component_scanner._check_local_gateway_reachability", lambda: (None, False))

    result = scan_problem_components("Wi-Fi not working", executor)

    checks_by_name = {c.component: c for c in result.component_checks}
    wifi_check = checks_by_name["Wi-Fi Adapter"]
    assert wifi_check.status == "issue"
    assert "disabled or disconnected" in wifi_check.message.lower()
    assert "Wi-Fi adapter is currently disabled" in result.summary

