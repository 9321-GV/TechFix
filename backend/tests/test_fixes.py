import inspect
import logging

from app.services.fixes import Fix, FixExecutor, FixRegistry
from app.services.fixes.actions import dns as dns_actions
from app.services.fixes.models import FixResult
from app.services.fixes.registry import FixNotFoundError
from app.services.fixes.types import ActionOutcome


def make_fix(fix_id: str = "safe_test", confirmation: bool = False) -> Fix:
    return Fix(
        fix_id=fix_id,
        name="Safe test fix",
        description="A test-only developer-defined action.",
        category="test",
        risk_level="none",
        requires_confirmation=confirmation,
        supported_platform="Windows",
        verification_method="Mock verification",
    )


def test_registry_registers_retrieves_lists_and_checks_fixes() -> None:
    registry = FixRegistry()
    registry.register_fix(make_fix(), lambda: ActionOutcome("done"))

    assert registry.has_fix("safe_test")
    assert registry.get_fix("safe_test").metadata.name == "Safe test fix"
    assert [fix.fix_id for fix in registry.list_fixes()] == ["safe_test"]


def test_unknown_fix_is_rejected_by_registry_and_unavailable_in_executor() -> None:
    registry = FixRegistry()
    try:
        registry.get_fix("missing")
    except FixNotFoundError:
        pass
    else:
        raise AssertionError("unknown fix should be rejected")

    result = FixExecutor(registry, platform_detector=lambda: True).execute("missing")
    assert result.status == "unavailable"


def test_confirmation_is_required_and_denial_does_not_execute() -> None:
    calls: list[str] = []
    registry = FixRegistry()
    registry.register_fix(make_fix(confirmation=True), lambda: calls.append("ran") or ActionOutcome("done"))

    result = FixExecutor(registry, platform_detector=lambda: True).execute("safe_test")

    assert result.status == "denied"
    assert calls == []


def test_confirmed_execution_returns_structured_success() -> None:
    registry = FixRegistry()
    registry.register_fix(make_fix(), lambda: ActionOutcome("completed", {"checked": True}))

    result = FixExecutor(registry, platform_detector=lambda: True).execute("safe_test")

    assert isinstance(result, FixResult)
    assert result.status == "success"
    assert result.details == {"checked": True}
    assert result.timestamp is not None


def test_execution_failure_is_safe_and_structured() -> None:
    registry = FixRegistry()

    def failing_action() -> ActionOutcome:
        raise RuntimeError("simulated failure")

    registry.register_fix(make_fix(), failing_action)
    result = FixExecutor(registry, platform_detector=lambda: True).execute("safe_test")

    assert result.status == "failed"
    assert result.details == {"error_type": "RuntimeError"}


def test_execution_failure_logs_traceback_but_keeps_response_safe(caplog) -> None:
    registry = FixRegistry()

    def failing_action() -> ActionOutcome:
        raise RuntimeError("private system diagnostic")

    registry.register_fix(make_fix(), failing_action)
    with caplog.at_level(logging.ERROR, logger="techfix.fixes"):
        result = FixExecutor(registry, platform_detector=lambda: True).execute("safe_test")

    assert "Traceback (most recent call last)" in caplog.text
    assert "private system diagnostic" in caplog.text
    assert result.details == {"error_type": "RuntimeError"}
    assert "private system diagnostic" not in result.model_dump_json()


def test_windows_fix_is_not_supported_off_windows() -> None:
    calls: list[str] = []
    registry = FixRegistry()
    registry.register_fix(make_fix(), lambda: calls.append("ran") or ActionOutcome("done"))

    result = FixExecutor(registry, platform_detector=lambda: False).execute("safe_test")

    assert result.status == "not_supported"
    assert calls == []


def test_dns_flush_uses_predefined_operation_and_verifies(monkeypatch) -> None:
    calls: list[list[str]] = []

    class Completed:
        returncode = 0

    def fake_run(command, **kwargs):
        calls.append(command)
        return Completed()

    monkeypatch.setattr(dns_actions.subprocess, "run", fake_run)
    registry = FixRegistry()
    registry.register_fix(
        make_fix("flush_dns", confirmation=True),
        dns_actions.flush_dns_cache,
        verification=lambda: True,
    )

    result = FixExecutor(registry, platform_detector=lambda: True).execute("flush_dns", confirmed=True)

    assert result.status == "success"
    assert result.verification_result is True
    assert calls == [["ipconfig", "/flushdns"]]


def test_verification_failure_is_reported() -> None:
    registry = FixRegistry()
    registry.register_fix(
        make_fix(), lambda: ActionOutcome("ran"), verification=lambda: False
    )

    result = FixExecutor(registry, platform_detector=lambda: True).execute("safe_test")

    assert result.status == "failed"
    assert result.verification_result is False


def test_executor_has_no_arbitrary_command_interface() -> None:
    parameters = inspect.signature(FixExecutor.execute).parameters

    assert "command" not in parameters
    assert "shell" not in parameters
