import pytest

from app.services.troubleshooter import (
    DiagnosticStep,
    InvalidSessionUpdateError,
    Observation,
    SessionNotFoundError,
    TroubleshooterSessionManager,
)


def test_session_creation_and_retrieval() -> None:
    manager = TroubleshooterSessionManager()
    created = manager.create_session("Laptop will not connect to Wi-Fi", symptoms=["no network"])

    retrieved = manager.get_session(created.session_id)
    assert created.session_id.startswith("session_")
    assert retrieved.original_problem == "Laptop will not connect to Wi-Fi"
    assert retrieved.symptoms == ["no network"]
    assert retrieved.status == "active"


def test_observation_update() -> None:
    manager = TroubleshooterSessionManager()
    session = manager.create_session("Laptop is slow")

    updated = manager.add_observation(session.session_id, Observation(content="Disk usage is high"))

    assert updated.observations[0].content == "Disk usage is high"
    assert manager.get_session(session.session_id).observations == updated.observations


def test_complete_and_fail_steps() -> None:
    manager = TroubleshooterSessionManager()
    session = manager.create_session("Laptop issue")
    completed = DiagnosticStep(step_id="restart", description="Restart the laptop")
    failed = DiagnosticStep(step_id="network", description="Reconnect to Wi-Fi")

    manager.update_session(session.session_id, current_step=completed)
    after_complete = manager.complete_step(session.session_id)
    manager.update_session(session.session_id, current_step=failed)
    after_fail = manager.fail_step(session.session_id)

    assert after_complete.completed_steps == [completed]
    assert after_complete.current_step is None
    assert after_fail.failed_steps == [failed]
    assert after_fail.current_step is None


def test_diagnosis_and_closing() -> None:
    manager = TroubleshooterSessionManager()
    session = manager.create_session("Laptop is slow")

    diagnosed = manager.update_diagnosis(
        session.session_id, "Likely startup load", ["many startup applications"]
    )
    closed = manager.close_session(session.session_id, status="resolved")

    assert diagnosed.status == "diagnosed"
    assert diagnosed.current_diagnosis == "Likely startup load"
    assert diagnosed.candidate_causes == ["many startup applications"]
    assert closed.status == "resolved"


def test_invalid_and_nonexistent_session_handling() -> None:
    manager = TroubleshooterSessionManager()

    with pytest.raises(SessionNotFoundError):
        manager.get_session("session_missing")
    session = manager.create_session("Laptop issue")
    with pytest.raises(InvalidSessionUpdateError):
        manager.update_session(session.session_id, status="not-a-status")
    with pytest.raises(InvalidSessionUpdateError):
        manager.update_session(session.session_id, unexpected_field="value")
    with pytest.raises(InvalidSessionUpdateError):
        manager.update_diagnosis(session.session_id, "   ")
    manager.close_session(session.session_id, status="cancelled")
    with pytest.raises(InvalidSessionUpdateError):
        manager.add_observation(session.session_id, "too late")
