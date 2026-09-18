import inspect
import socket

import pytest

from app.services.diagnostics import Diagnostic, DiagnosticExecutor, DiagnosticRegistry
from app.services.diagnostics.actions import cpu, memory, network, storage, system
from app.services.diagnostics.models import DiagnosticResult
from app.services.diagnostics.registry import DiagnosticAlreadyRegisteredError, DiagnosticNotFoundError
from app.services.diagnostics.types import DiagnosticOutcome


def make_diagnostic(diagnostic_id: str = "test_diagnostic") -> Diagnostic:
    return Diagnostic(
        diagnostic_id=diagnostic_id,
        name="Test diagnostic",
        description="Read-only test diagnostic.",
        category="test",
        supported_platform="Windows",
        risk_level="none",
        read_only=True,
    )


def test_registry_registration_duplicate_retrieval_listing_and_unknown() -> None:
    registry = DiagnosticRegistry()
    action = lambda: DiagnosticOutcome("ok")
    registry.register_diagnostic(make_diagnostic(), action)

    assert registry.has_diagnostic("test_diagnostic")
    assert registry.get_diagnostic("test_diagnostic").metadata.name == "Test diagnostic"
    assert [item.diagnostic_id for item in registry.list_diagnostics()] == ["test_diagnostic"]
    with pytest.raises(DiagnosticAlreadyRegisteredError):
        registry.register_diagnostic(make_diagnostic(), action)
    with pytest.raises(DiagnosticNotFoundError):
        registry.get_diagnostic("missing")


def test_executor_valid_failure_unsupported_and_no_arbitrary_command() -> None:
    registry = DiagnosticRegistry()
    calls: list[str] = []
    registry.register_diagnostic(
        make_diagnostic(), lambda: calls.append("ran") or DiagnosticOutcome("done", {"safe": True})
    )
    executor = DiagnosticExecutor(registry, platform_detector=lambda: True)
    success = executor.execute("test_diagnostic")
    assert isinstance(success, DiagnosticResult)
    assert success.status == "success"
    assert success.data == {"safe": True}
    assert calls == ["ran"]

    failing_registry = DiagnosticRegistry()
    failing_registry.register_diagnostic(make_diagnostic(), lambda: (_ for _ in ()).throw(RuntimeError()))
    failure = DiagnosticExecutor(failing_registry, platform_detector=lambda: True).execute("test_diagnostic")
    assert failure.status == "failed"
    assert failure.error == "RuntimeError"

    unsupported = DiagnosticExecutor(registry, platform_detector=lambda: False).execute("test_diagnostic")
    assert unsupported.status == "not_supported"
    assert calls == ["ran"]
    assert "command" not in inspect.signature(DiagnosticExecutor.execute).parameters
    assert "executable" not in inspect.signature(DiagnosticExecutor.execute).parameters


def test_system_information_structure(monkeypatch) -> None:
    monkeypatch.setattr(system.platform, "system", lambda: "Windows")
    monkeypatch.setattr(system.platform, "version", lambda: "10.0")
    monkeypatch.setattr(system.platform, "release", lambda: "11")
    monkeypatch.setattr(system.platform, "machine", lambda: "x64")
    result = system.collect_system_information()
    assert {"os_name", "os_version", "os_release", "device_model", "manufacturer"} <= result.data.keys()


def test_cpu_memory_storage_structures(monkeypatch) -> None:
    monkeypatch.setattr(cpu.platform, "processor", lambda: "Test CPU")
    monkeypatch.setattr(cpu.psutil, "cpu_count", lambda logical=True: 8)
    monkeypatch.setattr(cpu.psutil, "cpu_percent", lambda interval=0.1: 21.5)
    cpu_result = cpu.collect_cpu_information()
    assert cpu_result.data == {"cpu_model": "Test CPU", "logical_processors": 8, "utilization_percent": 21.5}

    class Memory:
        total = 16
        available = 6
        percent = 62.5

    monkeypatch.setattr(memory.psutil, "virtual_memory", lambda: Memory())
    memory_result = memory.collect_memory_information()
    assert memory_result.data["total_bytes"] == 16
    assert memory_result.data["utilization_percent"] == 62.5

    class Usage:
        total = 100
        free = 25
        percent = 75.0

    monkeypatch.setattr(storage.psutil, "disk_usage", lambda _: Usage())
    storage_result = storage.collect_storage_information()
    assert storage_result.data["free_bytes"] == 25
    assert storage_result.data["used_percent"] == 75.0


def test_network_and_connectivity_structures(monkeypatch) -> None:
    class Address:
        def __init__(self, family, address):
            self.family = family
            self.address = address

    class Stats:
        isup = True
        speed = 100

    monkeypatch.setattr(network.psutil, "net_if_addrs", lambda: {"Wi-Fi": [Address(socket.AF_INET, "192.0.2.1")]})
    monkeypatch.setattr(network.psutil, "net_if_stats", lambda: {"Wi-Fi": Stats()})
    status = network.collect_network_status()
    interface = status.data["interfaces"][0]
    assert interface["is_up"] is True
    assert interface["connection_type"] == "wifi"
    assert interface["ip_addresses"] == ["192.0.2.1"]

    class Response:
        status = 204

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(network, "urlopen", lambda *args, **kwargs: Response())
    monkeypatch.setattr(network.time, "perf_counter", lambda: 1.0)
    connectivity = network.check_network_connectivity()
    assert connectivity.data["available"] is True
    assert connectivity.data["target"] == network.CONNECTIVITY_TARGET


def test_sensitive_or_arbitrary_inputs_are_not_exposed() -> None:
    parameters = inspect.signature(network.collect_network_status).parameters
    assert not parameters
    assert "password" not in network.collect_network_status.__doc__.lower()
