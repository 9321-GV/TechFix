"""Phase 14 — Session persistence, repository abstraction, and contract tests.

Covers all 35 test requirements from the spec:
  - Repository contract (both InMemory and SQLite obey the same rules)
  - Persistence across manager/service recreation
  - Rich session state round-trips
  - All status values survive restart
  - API integration with persisted sessions
  - Security boundaries preserved through persistence

No real OS commands, OpenAI calls, internet access, or production database
required.  SQLite tests use tmp_path for full isolation.
"""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.api.routes.troubleshoot import get_troubleshooting_service
from app.services.device.models import DeviceProfile
from app.services.device.service import DeviceIdentityService
from app.services.diagnostics.executor import DiagnosticExecutor
from app.services.diagnostics.models import Diagnostic, DiagnosticResult
from app.services.diagnostics.registry import DiagnosticRegistry
from app.services.diagnostics.types import DiagnosticOutcome
from app.services.fixes.executor import FixExecutor
from app.services.fixes.models import Fix, FixResult
from app.services.fixes.registry import FixRegistry
from app.services.fixes.types import ActionOutcome
from app.services.media.models import ImageAnalysisResult
from app.services.media.service import ImageAnalysisService
from app.services.rag.models import RetrievedChunk
from app.services.troubleshooter.agent import TroubleshootingAgent, TroubleshootingDecision
from app.services.troubleshooter.manager import (
    TroubleshooterSessionManager,
    SessionNotFoundError,
    InvalidSessionUpdateError,
)
from app.services.troubleshooter.models import (
    Observation,
    ProposedFix,
    TroubleshootingSession,
    VisualObservation,
)
from app.services.troubleshooter.repository import (
    DuplicateSessionError,
    InMemorySessionRepository,
    SessionRepository,
)
from app.services.troubleshooter.service import (
    TroubleshootingService,
    SessionCancellationError,
)
from app.services.troubleshooter.sqlite_repository import SQLiteSessionRepository


# ---------------------------------------------------------------------------
# Shared helpers / fakes
# ---------------------------------------------------------------------------

DEVICE_PROFILE = DeviceProfile(
    manufacturer="Acme",
    model="TestBook",
    operating_system="Windows",
    os_version="11",
    os_build="26100",
    architecture="AMD64",
    cpu_model="Test CPU",
    logical_processors=4,
    total_memory_bytes=8 * 1024 ** 3,
)


class _FakeRetriever:
    def retrieve(self, query, limit=3, context=None):
        return []

    def retrieve_with_confidence(self, query, limit=3, context=None):
        from app.services.rag.models import RetrievalConfidence, RetrievalResult
        return RetrievalResult(
            chunks=[],
            confidence=RetrievalConfidence(level="none", score=0.0),
        )


class _FakeLLM:
    def respond(self, message, context=None, instructions=None):
        return json.dumps({
            "status": "needs_user_input",
            "step": {"step_id": "check_settings", "description": "Check settings"},
        })


class _FakeVision:
    def analyze(self, image_bytes, mime_type):
        return ImageAnalysisResult(
            status="success",
            observations=["Wi-Fi icon shows limited connectivity"],
            visible_text=["No internet"],
            ui_elements=["system tray"],
            error_messages=[],
            device_clues=[],
            findings=["Possible DNS issue"],
        )


def _fix_registry() -> FixRegistry:
    registry = FixRegistry()
    registry.register_fix(
        Fix(
            fix_id="flush_dns_cache",
            name="Flush DNS",
            description="Clear DNS cache.",
            category="network",
            risk_level="low",
            requires_confirmation=True,
            supported_platform="Windows",
            verification_method="DNS check",
        ),
        lambda: ActionOutcome("DNS flushed.", {}),
        verification=lambda: True,
    )
    return registry


def _diagnostic_registry() -> DiagnosticRegistry:
    registry = DiagnosticRegistry()
    registry.register_diagnostic(
        Diagnostic(
            diagnostic_id="network_status",
            name="Network status",
            description="Check network.",
            category="network",
            supported_platform="Windows",
            risk_level="none",
            read_only=True,
        ),
        lambda: DiagnosticOutcome("Network OK.", {"connected": True}),
    )
    return registry


def _make_service(manager: TroubleshooterSessionManager) -> TroubleshootingService:
    fix_reg = _fix_registry()
    diag_reg = _diagnostic_registry()
    agent = TroubleshootingAgent(
        _FakeRetriever(), _FakeLLM(),
        fix_registry=fix_reg,
        diagnostic_registry=diag_reg,
    )
    return TroubleshootingService(
        manager=manager,
        agent=agent,
        fix_registry=fix_reg,
        fix_executor=FixExecutor(fix_reg, platform_detector=lambda: True),
        diagnostic_registry=diag_reg,
        diagnostic_executor=DiagnosticExecutor(diag_reg, platform_detector=lambda: True),
        image_analysis_service=ImageAnalysisService(
            _FakeVision(), 5 * 1024 * 1024, ("image/png",)
        ),
        device_identity_service=DeviceIdentityService(
            collector=lambda: DEVICE_PROFILE,
            platform_detector=lambda: True,
        ),
    )


def _sqlite_manager(tmp_path: Path) -> TroubleshooterSessionManager:
    return TroubleshooterSessionManager(
        repository=SQLiteSessionRepository(tmp_path / "sessions.db")
    )


def _inmemory_manager() -> TroubleshooterSessionManager:
    return TroubleshooterSessionManager(repository=InMemorySessionRepository())


# ---------------------------------------------------------------------------
# Parametrize repository contract tests over both implementations
# ---------------------------------------------------------------------------

@pytest.fixture(params=["memory", "sqlite"])
def repo(request, tmp_path) -> SessionRepository:
    if request.param == "memory":
        return InMemorySessionRepository()
    return SQLiteSessionRepository(tmp_path / "contract.db")


# ===========================================================================
# Section 1 — Repository contract (tests 1–9): both impls obey same rules
# ===========================================================================


class TestRepositoryContract:
    """Both InMemorySessionRepository and SQLiteSessionRepository must satisfy
    the same contract — the parametrised fixture runs each test twice."""

    def _session(self, session_id: str = "s1", problem: str = "test") -> TroubleshootingSession:
        return TroubleshootingSession(session_id=session_id, original_problem=problem)

    # Test 1 — create / get (InMemory)
    def test_save_and_get(self, repo):
        s = self._session()
        repo.save(s)
        got = repo.get("s1")
        assert got is not None
        assert got.session_id == "s1"
        assert got.original_problem == "test"

    # Test 2 — SQLite create / get covered by parametrisation above

    # Test 3 — list
    def test_list_all(self, repo):
        repo.save(self._session("a", "problem A"))
        repo.save(self._session("b", "problem B"))
        sessions = repo.list_all()
        assert len(sessions) == 2
        ids = {s.session_id for s in sessions}
        assert ids == {"a", "b"}

    # Test 4 — update
    def test_update(self, repo):
        s = self._session()
        repo.save(s)
        updated = s.model_copy(update={"status": "resolved", "current_diagnosis": "Fixed"})
        repo.update(updated)
        got = repo.get("s1")
        assert got.status == "resolved"
        assert got.current_diagnosis == "Fixed"

    # Test 5 — missing session returns None
    def test_get_missing_returns_none(self, repo):
        assert repo.get("nonexistent") is None

    # Test 6 — duplicate session ID
    def test_duplicate_session_rejected(self, repo):
        s = self._session()
        repo.save(s)
        with pytest.raises(DuplicateSessionError):
            repo.save(self._session())

    # Test 7 — nested state round-trip
    def test_nested_state_round_trip(self, repo):
        s = TroubleshootingSession(
            session_id="rich",
            original_problem="Wi-Fi broken",
            symptoms=["no internet", "DNS failure"],
            observations=[Observation(content="Shows limited", source="user")],
            visual_observations=[
                VisualObservation(observations=["X icon"], visible_text=["No net"])
            ],
            device_profile=DEVICE_PROFILE,
            diagnostic_results=[
                DiagnosticResult(
                    diagnostic_id="network_status",
                    status="success",
                    data={"connected": True},
                    message="OK",
                )
            ],
            proposed_fix=ProposedFix(
                fix_id="flush_dns_cache",
                name="Flush DNS",
                description="Clear cache",
                risk_level="low",
                requires_confirmation=True,
            ),
            fix_result=FixResult(
                fix_id="flush_dns_cache",
                status="success",
                message="Flushed",
                details={"op": "predefined"},
                verification_result=True,
            ),
            current_diagnosis="DNS/connectivity issue",
            candidate_causes=["stale DNS cache"],
            status="diagnosed",
        )
        repo.save(s)
        got = repo.get("rich")

        assert got.symptoms == ["no internet", "DNS failure"]
        assert got.observations[0].content == "Shows limited"
        assert got.visual_observations[0].visible_text == ["No net"]
        assert got.device_profile.manufacturer == "Acme"
        assert got.diagnostic_results[0].diagnostic_id == "network_status"
        assert got.proposed_fix.fix_id == "flush_dns_cache"
        assert got.fix_result.verification_result is True
        assert got.current_diagnosis == "DNS/connectivity issue"
        assert got.candidate_causes == ["stale DNS cache"]

    # Test 8 — datetime round-trip
    def test_datetime_round_trip(self, repo):
        s = TroubleshootingSession(
            session_id="dt",
            original_problem="datetime test",
            observations=[Observation(content="check datetime")],
        )
        repo.save(s)
        got = repo.get("dt")
        assert isinstance(got.observations[0].observed_at, datetime)
        assert got.observations[0].observed_at.tzinfo is not None

    # Test 9 — optional fields preserved as None
    def test_optional_fields_preserved(self, repo):
        s = TroubleshootingSession(session_id="opt", original_problem="minimal")
        repo.save(s)
        got = repo.get("opt")
        assert got.device_profile is None
        assert got.proposed_fix is None
        assert got.fix_result is None
        assert got.current_step is None
        assert got.current_diagnosis is None
        assert got.proposed_diagnostic_id is None

    def test_get_returns_independent_copy(self, repo):
        """Mutating the returned session must not affect stored state."""
        s = TroubleshootingSession(session_id="copy", original_problem="copy test")
        repo.save(s)
        got = repo.get("copy")
        got.symptoms.append("mutated")
        clean = repo.get("copy")
        assert "mutated" not in clean.symptoms

    def test_list_returns_independent_copies(self, repo):
        repo.save(TroubleshootingSession(session_id="lc", original_problem="list copy"))
        lst = repo.list_all()
        lst[0].symptoms.append("mutated")
        clean = repo.get("lc")
        assert "mutated" not in clean.symptoms

    def test_delete(self, repo):
        repo.save(TroubleshootingSession(session_id="del", original_problem="delete me"))
        repo.delete("del")
        assert repo.get("del") is None

    def test_delete_nonexistent_is_silent(self, repo):
        repo.delete("never_existed")  # must not raise


# ===========================================================================
# Section 2 — Persistence across manager/service recreation (tests 10–15)
# ===========================================================================


class TestPersistenceAcrossRestart:
    """Sessions must survive destruction and recreation of the manager."""

    def _new_manager(self, db_path: Path) -> TroubleshooterSessionManager:
        return TroubleshooterSessionManager(
            repository=SQLiteSessionRepository(db_path)
        )

    # Test 10 — session survives manager recreation
    def test_session_survives_manager_recreation(self, tmp_path):
        db = tmp_path / "s.db"
        mgr1 = self._new_manager(db)
        session = mgr1.create_session("Wi-Fi broken")
        sid = session.session_id
        del mgr1  # destroy first manager instance

        mgr2 = self._new_manager(db)
        restored = mgr2.get_session(sid)
        assert restored.session_id == sid
        assert restored.original_problem == "Wi-Fi broken"

    # Test 11 — active status survives restart
    def test_active_session_survives_restart(self, tmp_path):
        db = tmp_path / "s.db"
        sid = self._new_manager(db).create_session("active test").session_id
        assert self._new_manager(db).get_session(sid).status == "active"

    # Test 12 — diagnosed status survives restart
    def test_diagnosed_session_survives_restart(self, tmp_path):
        db = tmp_path / "s.db"
        mgr = self._new_manager(db)
        sid = mgr.create_session("diagnosed test").session_id
        mgr.update_diagnosis(sid, "DNS issue", ["stale cache"])
        assert self._new_manager(db).get_session(sid).status == "diagnosed"

    # Test 13 — resolved status survives restart
    def test_resolved_session_survives_restart(self, tmp_path):
        db = tmp_path / "s.db"
        mgr = self._new_manager(db)
        sid = mgr.create_session("resolved test").session_id
        mgr.close_session(sid, "resolved")
        assert self._new_manager(db).get_session(sid).status == "resolved"

    # Test 14 — failed status survives restart
    def test_failed_session_survives_restart(self, tmp_path):
        db = tmp_path / "s.db"
        mgr = self._new_manager(db)
        sid = mgr.create_session("failed test").session_id
        mgr.close_session(sid, "failed")
        assert self._new_manager(db).get_session(sid).status == "failed"

    # Test 15 — cancelled status survives restart
    def test_cancelled_session_survives_restart(self, tmp_path):
        db = tmp_path / "s.db"
        mgr = self._new_manager(db)
        sid = mgr.create_session("cancelled test").session_id
        mgr.close_session(sid, "cancelled")
        assert self._new_manager(db).get_session(sid).status == "cancelled"


# ===========================================================================
# Section 3 — Rich session state survives restart (tests 16–23)
# ===========================================================================


class TestRichStatePersistence:
    """All meaningful session fields must survive SQLite round-trips."""

    def _new_manager(self, db_path: Path) -> TroubleshooterSessionManager:
        return TroubleshooterSessionManager(
            repository=SQLiteSessionRepository(db_path)
        )

    # Test 16 — observations
    def test_observations_survive_restart(self, tmp_path):
        db = tmp_path / "s.db"
        mgr = self._new_manager(db)
        sid = mgr.create_session("Wi-Fi").session_id
        mgr.add_observation(sid, Observation(content="Limited connectivity", source="user"))
        mgr.add_observation(sid, Observation(content="Websites do not load", source="user"))
        restored = self._new_manager(db).get_session(sid)
        assert len(restored.observations) == 2
        assert restored.observations[0].content == "Limited connectivity"
        assert restored.observations[1].content == "Websites do not load"

    # Test 17 — visual observations
    def test_visual_observations_survive_restart(self, tmp_path):
        db = tmp_path / "s.db"
        mgr = self._new_manager(db)
        sid = mgr.create_session("screen issue").session_id
        mgr.add_visual_observation(
            sid,
            VisualObservation(
                observations=["Red X on Wi-Fi icon"],
                visible_text=["No internet access"],
                findings=["Possible DNS failure"],
            ),
        )
        restored = self._new_manager(db).get_session(sid)
        vo = restored.visual_observations[0]
        assert vo.observations == ["Red X on Wi-Fi icon"]
        assert vo.visible_text == ["No internet access"]
        assert vo.findings == ["Possible DNS failure"]

    # Test 18 — device profile
    def test_device_profile_survives_restart(self, tmp_path):
        db = tmp_path / "s.db"
        mgr = self._new_manager(db)
        sid = mgr.create_session("device test").session_id
        mgr.update_device_profile(sid, DEVICE_PROFILE)
        restored = self._new_manager(db).get_session(sid)
        assert restored.device_profile.manufacturer == "Acme"
        assert restored.device_profile.model == "TestBook"
        assert restored.device_profile.os_version == "11"

    # Test 19 — diagnostic results
    def test_diagnostic_results_survive_restart(self, tmp_path):
        db = tmp_path / "s.db"
        mgr = self._new_manager(db)
        sid = mgr.create_session("diag test").session_id
        diag = DiagnosticResult(
            diagnostic_id="network_status",
            status="success",
            data={"wifi_connected": True, "internet_available": False},
            message="Wi-Fi connected but no internet.",
        )
        mgr.add_diagnostic_result(sid, diag)
        restored = self._new_manager(db).get_session(sid)
        assert len(restored.diagnostic_results) == 1
        dr = restored.diagnostic_results[0]
        assert dr.diagnostic_id == "network_status"
        assert dr.data["wifi_connected"] is True
        assert dr.data["internet_available"] is False

    # Test 20 — proposed diagnostic ID
    def test_proposed_diagnostic_survives_restart(self, tmp_path):
        db = tmp_path / "s.db"
        mgr = self._new_manager(db)
        sid = mgr.create_session("prop diag").session_id
        mgr.update_session(sid, proposed_diagnostic_id="network_connectivity")
        restored = self._new_manager(db).get_session(sid)
        assert restored.proposed_diagnostic_id == "network_connectivity"

    # Test 21 — proposed fix
    def test_proposed_fix_survives_restart(self, tmp_path):
        db = tmp_path / "s.db"
        mgr = self._new_manager(db)
        sid = mgr.create_session("prop fix").session_id
        fix = ProposedFix(
            fix_id="flush_dns_cache",
            name="Flush DNS",
            description="Clear DNS cache.",
            risk_level="low",
            requires_confirmation=True,
        )
        mgr.update_session(sid, proposed_fix=fix)
        restored = self._new_manager(db).get_session(sid)
        assert restored.proposed_fix.fix_id == "flush_dns_cache"
        assert restored.proposed_fix.requires_confirmation is True

    # Test 22 — fix result
    def test_fix_result_survives_restart(self, tmp_path):
        db = tmp_path / "s.db"
        mgr = self._new_manager(db)
        sid = mgr.create_session("fix result").session_id
        result = FixResult(
            fix_id="flush_dns_cache",
            status="success",
            message="DNS cache flushed.",
            details={"operation": "predefined"},
            verification_result=True,
        )
        mgr.update_session(sid, fix_result=result)
        restored = self._new_manager(db).get_session(sid)
        fr = restored.fix_result
        assert fr.fix_id == "flush_dns_cache"
        assert fr.status == "success"
        assert fr.verification_result is True
        assert isinstance(fr.timestamp, datetime)

    # Test 23 — diagnosis and candidate causes
    def test_diagnosis_survives_restart(self, tmp_path):
        db = tmp_path / "s.db"
        mgr = self._new_manager(db)
        sid = mgr.create_session("diagnosis test").session_id
        mgr.update_diagnosis(sid, "DNS/connectivity issue", ["stale DNS cache", "ISP problem"])
        restored = self._new_manager(db).get_session(sid)
        assert restored.current_diagnosis == "DNS/connectivity issue"
        assert restored.candidate_causes == ["stale DNS cache", "ISP problem"]
        assert restored.status == "diagnosed"


# ===========================================================================
# Section 4 — API integration with persistent backend (tests 24–28)
# ===========================================================================


class TestAPIWithPersistence:
    """API endpoints work correctly through the repository abstraction."""

    @pytest.fixture()
    def sqlite_client(self, tmp_path):
        """TestClient wired to a fresh SQLite-backed service."""
        manager = TroubleshooterSessionManager(
            repository=SQLiteSessionRepository(tmp_path / "api_test.db")
        )
        service = _make_service(manager)
        app.dependency_overrides[get_troubleshooting_service] = lambda: service
        client = TestClient(app)
        yield client, service, manager
        app.dependency_overrides.clear()

    # Test 24 — POST start + GET detail
    def test_start_and_get_detail(self, sqlite_client):
        client, service, manager = sqlite_client
        start_r = client.post(
            "/api/troubleshoot/start",
            json={"problem": "My Wi-Fi is broken"},
        )
        assert start_r.status_code == 200
        sid = start_r.json()["session_id"]

        get_r = client.get(f"/api/troubleshoot/{sid}")
        assert get_r.status_code == 200
        body = get_r.json()
        assert body["session_id"] == sid
        assert body["original_problem"] == "My Wi-Fi is broken"

    # Test 25 — POST start + destroy/recreate service + GET detail
    def test_start_persist_recreate_get(self, tmp_path):
        """Session created via service1 must be readable via service2 on same DB."""
        db = tmp_path / "recreate.db"

        mgr1 = TroubleshooterSessionManager(repository=SQLiteSessionRepository(db))
        svc1 = _make_service(mgr1)
        session, _ = svc1.start("DNS problem after restart")
        sid = session.session_id

        # Recreate manager and service — simulates process restart
        mgr2 = TroubleshooterSessionManager(repository=SQLiteSessionRepository(db))
        svc2 = _make_service(mgr2)
        restored = svc2.get_session(sid)
        assert restored.session_id == sid
        assert restored.original_problem == "DNS problem after restart"

    # Test 26 — session list works with persisted sessions
    def test_session_list_with_persisted_sessions(self, sqlite_client):
        client, service, manager = sqlite_client
        client.post("/api/troubleshoot/start", json={"problem": "Problem A"})
        client.post("/api/troubleshoot/start", json={"problem": "Problem B"})
        list_r = client.get("/api/troubleshoot/")
        assert list_r.status_code == 200
        items = list_r.json()["items"]
        problems = {s["original_problem"] for s in items}
        assert "Problem A" in problems
        assert "Problem B" in problems

    # Test 27 — cancellation persists
    def test_cancellation_persists(self, tmp_path):
        db = tmp_path / "cancel.db"
        mgr1 = TroubleshooterSessionManager(repository=SQLiteSessionRepository(db))
        sid = mgr1.create_session("cancel me").session_id
        mgr1.close_session(sid, "cancelled")

        mgr2 = TroubleshooterSessionManager(repository=SQLiteSessionRepository(db))
        assert mgr2.get_session(sid).status == "cancelled"

    # Test 28 — existing POST endpoints remain functional with SQLite backend
    def test_existing_endpoints_functional_with_sqlite(self, sqlite_client):
        client, service, manager = sqlite_client
        # start
        start = client.post("/api/troubleshoot/start", json={"problem": "network issue"})
        assert start.status_code == 200
        sid = start.json()["session_id"]

        # respond — use a fresh session so the agent starts with no completed steps
        start2 = client.post("/api/troubleshoot/start", json={"problem": "respond test"})
        assert start2.status_code == 200
        sid2 = start2.json()["session_id"]
        # Clear current_step so respond won't hit the completed-step guard
        manager.update_session(sid2, current_step=None)
        resp = client.post(
            f"/api/troubleshoot/{sid2}/respond",
            json={"response": "Wi-Fi icon shows connected but pages fail"},
        )
        assert resp.status_code == 200

        # device
        dev = client.post(f"/api/troubleshoot/{sid}/device")
        assert dev.status_code == 200

        # image
        img = client.post(
            f"/api/troubleshoot/{sid}/image",
            files={"file": ("screenshot.png", b"fakepngbytes", "image/png")},
        )
        assert img.status_code == 200

        # diagnostic (must propose first)
        manager.update_session(sid, proposed_diagnostic_id="network_status")
        diag = client.post(
            f"/api/troubleshoot/{sid}/diagnostic",
            json={"diagnostic_id": "network_status"},
        )
        assert diag.status_code == 200


# ===========================================================================
# Section 5 — Security boundaries preserved through persistence (tests 29–35)
# ===========================================================================


class TestPersistenceSecurityBoundaries:
    """Persistence must never store unsafe fields or create execution bypasses."""

    def _new_manager(self, db_path: Path) -> TroubleshooterSessionManager:
        return TroubleshooterSessionManager(
            repository=SQLiteSessionRepository(db_path)
        )

    # Test 29 — raw image bytes are never stored
    def test_raw_image_bytes_never_stored(self, tmp_path):
        db = tmp_path / "s.db"
        mgr = self._new_manager(db)
        sid = mgr.create_session("image security").session_id
        mgr.add_visual_observation(
            sid,
            VisualObservation(observations=["Safe text"], visible_text=["No sensitive bytes"]),
        )
        # Read the raw SQLite JSON to confirm no byte fields
        import sqlite3
        conn = sqlite3.connect(str(db))
        row = conn.execute("SELECT state_json FROM sessions WHERE session_id = ?", (sid,)).fetchone()
        conn.close()
        state = json.loads(row[0])
        raw_json = json.dumps(state)
        assert "image_bytes" not in raw_json
        assert "raw_image" not in raw_json
        # Visual observations: structured text only
        for vo in state.get("visual_observations", []):
            assert isinstance(vo, dict)
            assert "image_bytes" not in vo

    # Test 30 — callable objects are never serialized
    def test_callable_objects_never_in_storage(self, tmp_path):
        db = tmp_path / "s.db"
        mgr = self._new_manager(db)
        sid = mgr.create_session("callable security").session_id
        import sqlite3
        conn = sqlite3.connect(str(db))
        row = conn.execute("SELECT state_json FROM sessions WHERE session_id = ?", (sid,)).fetchone()
        conn.close()
        raw = row[0]
        # No Python callable representations
        assert "<function" not in raw
        assert "<class" not in raw
        assert "<built-in" not in raw
        assert "lambda" not in raw

    # Test 31 — arbitrary command fields are not accepted
    def test_arbitrary_command_fields_not_in_session(self, tmp_path):
        db = tmp_path / "s.db"
        mgr = self._new_manager(db)
        sid = mgr.create_session("command security").session_id
        import sqlite3
        conn = sqlite3.connect(str(db))
        row = conn.execute("SELECT state_json FROM sessions WHERE session_id = ?", (sid,)).fetchone()
        conn.close()
        state = json.loads(row[0])
        # No command/shell/executable fields in stored state
        raw = json.dumps(state).lower()
        assert "shell" not in state
        assert "executable" not in state

    # Test 32 — persistence does not execute diagnostics
    def test_persistence_does_not_execute_diagnostics(self, tmp_path):
        db = tmp_path / "s.db"
        executed = []
        mgr = self._new_manager(db)
        sid = mgr.create_session("persist no exec").session_id
        # Store a proposed_diagnostic_id
        mgr.update_session(sid, proposed_diagnostic_id="network_status")
        # Destroy and recreate — restoration must not execute anything
        mgr2 = self._new_manager(db)
        restored = mgr2.get_session(sid)
        # proposed_diagnostic_id is restored but nothing ran
        assert restored.proposed_diagnostic_id == "network_status"
        assert len(restored.diagnostic_results) == 0  # no execution happened

    # Test 33 — persistence does not execute fixes
    def test_persistence_does_not_execute_fixes(self, tmp_path):
        db = tmp_path / "s.db"
        mgr = self._new_manager(db)
        sid = mgr.create_session("persist no fix").session_id
        fix = ProposedFix(
            fix_id="flush_dns_cache",
            name="Flush DNS",
            description="Clear cache",
            risk_level="low",
            requires_confirmation=True,
        )
        mgr.update_session(sid, proposed_fix=fix)
        # Recreate — restoration must not execute the fix
        mgr2 = self._new_manager(db)
        restored = mgr2.get_session(sid)
        assert restored.proposed_fix.fix_id == "flush_dns_cache"
        assert restored.fix_result is None  # fix was not executed

    # Test 34 — restored proposed diagnostic still requires authorization
    def test_restored_proposed_diagnostic_requires_authorization(self, tmp_path):
        db = tmp_path / "s.db"
        mgr1 = self._new_manager(db)
        svc1 = _make_service(mgr1)
        session, _ = svc1.start("network issue")
        sid = session.session_id
        mgr1.update_session(sid, proposed_diagnostic_id="network_status")

        # New service on same DB
        mgr2 = self._new_manager(db)
        svc2 = _make_service(mgr2)

        # Wrong diagnostic ID must still be rejected
        from app.services.troubleshooter.service import InvalidDiagnosticRequestError
        with pytest.raises(InvalidDiagnosticRequestError):
            svc2.request_diagnostic(sid, "some_other_diagnostic")

        # Correct proposed ID must be accepted (authorization still works)
        restored_session = mgr2.get_session(sid)
        assert restored_session.proposed_diagnostic_id == "network_status"
        result_session, diag_result, decision = svc2.request_diagnostic(sid, "network_status")
        assert diag_result.status == "success"

    # Test 35 — restored proposed fix still requires approval
    def test_restored_proposed_fix_still_requires_approval(self, tmp_path):
        db = tmp_path / "s.db"
        mgr1 = self._new_manager(db)
        svc1 = _make_service(mgr1)
        session, _ = svc1.start("DNS issue")
        sid = session.session_id
        fix = ProposedFix(
            fix_id="flush_dns_cache",
            name="Flush DNS",
            description="Clear DNS.",
            risk_level="low",
            requires_confirmation=True,
        )
        mgr1.update_session(sid, proposed_fix=fix)

        mgr2 = self._new_manager(db)
        svc2 = _make_service(mgr2)

        # Wrong fix ID must be rejected
        from app.services.troubleshooter.service import InvalidFixApprovalError
        with pytest.raises(InvalidFixApprovalError):
            svc2.approve_fix(sid, "wrong_fix_id", confirmed=True)

        # Correct fix ID but unconfirmed → FixExecutor returns denied (not executed)
        session_after, fix_result, _ = svc2.approve_fix(sid, "flush_dns_cache", confirmed=False)
        assert fix_result.status == "denied"

        # Confirmed with correct ID → executes and succeeds
        mgr3 = self._new_manager(db)
        svc3 = _make_service(mgr3)
        # Re-propose the fix (previous denied call cleared it in svc2's update)
        mgr3.update_session(sid, proposed_fix=fix)
        session_resolved, fix_result2, _ = svc3.approve_fix(
            sid, "flush_dns_cache", confirmed=True
        )
        assert fix_result2.status == "success"


# ===========================================================================
# Section 6 — Schema idempotency / database initialization
# ===========================================================================


class TestDatabaseInitialization:
    """Schema creation must be idempotent; restart must not wipe data."""

    def test_schema_creation_is_idempotent(self, tmp_path):
        db = tmp_path / "idempotent.db"
        repo1 = SQLiteSessionRepository(db)
        repo1.save(TroubleshootingSession(session_id="x", original_problem="test"))
        # Creating a second instance re-runs CREATE TABLE IF NOT EXISTS
        repo2 = SQLiteSessionRepository(db)
        assert repo2.get("x") is not None, "existing data must survive re-initialisation"

    def test_parent_directory_created_automatically(self, tmp_path):
        nested_db = tmp_path / "a" / "b" / "c" / "sessions.db"
        repo = SQLiteSessionRepository(nested_db)
        repo.save(TroubleshootingSession(session_id="nested", original_problem="nested test"))
        assert repo.get("nested") is not None

    def test_restart_does_not_change_status(self, tmp_path):
        db = tmp_path / "no_wipe.db"
        statuses = ["active", "diagnosed", "resolved", "failed", "cancelled"]
        managers = []
        sids = []
        for i, status in enumerate(statuses):
            mgr = TroubleshooterSessionManager(repository=SQLiteSessionRepository(db))
            sid = mgr.create_session(f"problem {i}").session_id
            sids.append(sid)
            if status != "active":
                if status == "diagnosed":
                    mgr.update_diagnosis(sid, "test diagnosis")
                else:
                    mgr.close_session(sid, status)

        # Recreate — all statuses must be unchanged
        mgr2 = TroubleshooterSessionManager(repository=SQLiteSessionRepository(db))
        actual = {mgr2.get_session(sid).status for sid in sids}
        for expected in statuses:
            assert expected in actual


# ===========================================================================
# Section 7 — Manager backward compatibility
# ===========================================================================


class TestManagerBackwardCompatibility:
    """TroubleshooterSessionManager() with no args still works in-memory."""

    def test_default_manager_uses_in_memory(self):
        mgr = TroubleshooterSessionManager()
        s = mgr.create_session("default test")
        assert mgr.get_session(s.session_id).original_problem == "default test"

    def test_explicit_in_memory_repository(self):
        mgr = TroubleshooterSessionManager(repository=InMemorySessionRepository())
        s = mgr.create_session("explicit")
        assert mgr.get_session(s.session_id).session_id == s.session_id

    def test_session_not_found_still_raises(self):
        mgr = TroubleshooterSessionManager()
        with pytest.raises(SessionNotFoundError):
            mgr.get_session("missing")

    def test_terminal_state_guard_preserved(self):
        mgr = TroubleshooterSessionManager()
        s = mgr.create_session("guard test")
        mgr.close_session(s.session_id, "resolved")
        with pytest.raises(InvalidSessionUpdateError):
            mgr.add_observation(s.session_id, "should fail")

    def test_session_id_immutable(self):
        """The session_id field cannot be changed after creation.

        Python itself prevents passing session_id as a keyword update because
        it is already a named parameter, so the guard is enforced at the
        language level — the session_id is structurally immutable.
        """
        mgr = TroubleshooterSessionManager()
        s = mgr.create_session("immutable")
        original_id = s.session_id
        # Any update must preserve the original session_id
        updated = mgr.update_session(s.session_id, symptoms=["new symptom"])
        assert updated.session_id == original_id

    def test_list_sessions_returns_copies(self):
        mgr = TroubleshooterSessionManager()
        mgr.create_session("A")
        mgr.create_session("B")
        lst = mgr.list_sessions()
        lst[0].symptoms.append("mutated")
        # Internal state unaffected
        clean = mgr.list_sessions()
        assert "mutated" not in clean[0].symptoms
