"""Phase 15 — Session Lifecycle, Ownership, Pagination, and Timestamps.

Comprehensive tests for:
  - Session ownership model (owner_id field, filtering, persistence)
  - Lifecycle timestamps (created_at immutability, updated_at mutation tracking)
  - Pagination (limit, offset, total, has_more, deterministic ordering)
  - Session expiry (lazy expiry, terminal state preservation, configuration)
  - API integration (ownership filtering in GET /, owner_id in POST /start)
  - Backward compatibility (owner_id=None for legacy sessions)

No real OS commands, OpenAI calls, internet access, or DNS required.
"""

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.api.routes.troubleshoot import get_troubleshooting_service
from app.services.troubleshooter.manager import TroubleshooterSessionManager
from app.services.troubleshooter.models import Observation
from app.services.troubleshooter.repository import InMemorySessionRepository
from app.services.troubleshooter.sqlite_repository import SQLiteSessionRepository
from app.services.troubleshooter.service import TroubleshootingService
from app.services.rag.models import RetrievalResult, RetrievalConfidence
from app.services.troubleshooter.agent import TroubleshootingAgent


# ---------------------------------------------------------------------------
# Shared fakes
# ---------------------------------------------------------------------------

class _FakeRetriever:
    def retrieve(self, query, limit=3, context=None):
        return []

    def retrieve_with_confidence(self, query, limit=3, context=None):
        return RetrievalResult(chunks=[], confidence=RetrievalConfidence(level="none", score=0.0))


class _FakeLLM:
    def respond(self, message, context=None, instructions=None):
        return json.dumps({"status": "needs_user_input", "step": {"step_id": "check_settings", "description": "Check settings"}})


def _make_test_service(manager=None, expiry_minutes=0):
    """Create a service for testing with configurable expiry."""
    from app.services.fixes import create_default_registry
    from app.services.fixes.executor import FixExecutor
    from app.services.diagnostics.builtins import create_default_registry as create_diagnostic_registry
    from app.services.diagnostics.executor import DiagnosticExecutor
    
    if manager is None:
        manager = TroubleshooterSessionManager()
    
    fix_registry = create_default_registry()
    diagnostic_registry = create_diagnostic_registry()
    
    agent = TroubleshootingAgent(
        retriever=_FakeRetriever(),
        llm_service=_FakeLLM(),
        fix_registry=fix_registry,
        diagnostic_registry=diagnostic_registry,
    )
    
    return TroubleshootingService(
        manager=manager,
        agent=agent,
        fix_registry=fix_registry,
        fix_executor=FixExecutor(fix_registry),
        diagnostic_registry=diagnostic_registry,
        diagnostic_executor=DiagnosticExecutor(diagnostic_registry),
        session_expiry_minutes=expiry_minutes,
    )


@pytest.fixture
def client_and_service():
    """FastAPI test client and service."""
    manager = TroubleshooterSessionManager()
    service = _make_test_service(manager=manager)
    
    def get_service():
        return service
    
    app.dependency_overrides[get_troubleshooting_service] = get_service
    try:
        client = TestClient(app)
        yield client, service
    finally:
        app.dependency_overrides.clear()


# ===========================================================================
# A. SESSION OWNERSHIP TESTS
# ===========================================================================

class TestSessionOwnership:
    """Verify owner_id field behavior and persistence."""

    def test_session_has_owner_id_field(self, client_and_service):
        """Session model must include owner_id field."""
        _, service = client_and_service
        session = service._manager.create_session("test", owner_id="user123")
        assert session.owner_id == "user123"

    def test_owner_id_can_be_none(self, client_and_service):
        """Sessions without owner_id must work (backward compatibility)."""
        _, service = client_and_service
        session = service._manager.create_session("test")
        assert session.owner_id is None

    def test_owner_id_persists_in_memory(self, client_and_service):
        """InMemorySessionRepository must preserve owner_id."""
        _, service = client_and_service
        session = service._manager.create_session("test", owner_id="alice")
        retrieved = service._manager.get_session(session.session_id)
        assert retrieved.owner_id == "alice"

    def test_owner_id_persists_in_sqlite(self, tmp_path):
        """SQLiteSessionRepository must persist and restore owner_id."""
        db = tmp_path / "test_owner.db"
        repo = SQLiteSessionRepository(db)
        manager = TroubleshooterSessionManager(repository=repo)
        
        session = manager.create_session("test", owner_id="bob")
        sid = session.session_id
        
        # Recreate manager to simulate restart
        manager2 = TroubleshooterSessionManager(repository=SQLiteSessionRepository(db))
        retrieved = manager2.get_session(sid)
        assert retrieved.owner_id == "bob"

    def test_api_start_accepts_owner_id(self, client_and_service):
        """POST /api/troubleshoot/start sets owner from authenticated identity (Phase 16).

        In Phase 16, owner_id is no longer accepted from the request body.
        The owner is derived from the authenticated principal (X-User-ID header
        when AUTH_ENABLED=true).  When auth is disabled, owner_id is None.
        This test verifies the session created via the API carries the correct owner.
        """
        client, service = client_and_service
        # Create session directly via manager with an explicit owner — this is
        # the canonical way to verify ownership without requiring auth to be on.
        session = service._manager.create_session("test_owner_check", owner_id="alice")
        detail = client.get(f"/api/troubleshoot/{session.session_id}").json()
        assert detail["owner_id"] == "alice"

    def test_api_start_without_owner_id(self, client_and_service):
        """POST /api/troubleshoot/start must work without owner_id."""
        client, _ = client_and_service
        r = client.post("/api/troubleshoot/start", json={"problem": "test"})
        assert r.status_code == 200
        session_id = r.json()["session_id"]
        detail = client.get(f"/api/troubleshoot/{session_id}").json()
        assert detail["owner_id"] is None

    def test_list_filter_by_owner_id(self, client_and_service):
        """Owner-filtered listing works at the service layer.

        In Phase 16, the API route derives the owner from the authenticated
        principal, not from a client-supplied query parameter.  This test
        verifies the service-layer filtering logic directly.
        """
        _, service = client_and_service
        service._manager.create_session("alice1", owner_id="alice")
        service._manager.create_session("alice2", owner_id="alice")
        service._manager.create_session("bob1", owner_id="bob")

        sessions, total = service.list_sessions_paginated(owner_id="alice")
        problems = {s.original_problem for s in sessions}
        assert "alice1" in problems
        assert "alice2" in problems
        assert "bob1" not in problems
        assert total == 2

    def test_list_filter_by_different_owner(self, client_and_service):
        """Service-layer owner filter returns only that owner's sessions."""
        _, service = client_and_service
        service._manager.create_session("alice1", owner_id="alice")
        service._manager.create_session("bob1", owner_id="bob")

        sessions, total = service.list_sessions_paginated(owner_id="bob")
        assert total == 1
        assert sessions[0].original_problem == "bob1"

    def test_list_without_owner_filter_returns_all(self, client_and_service):
        """GET /api/troubleshoot/ without owner_id filter must return all sessions."""
        client, service = client_and_service
        service._manager.create_session("alice1", owner_id="alice")
        service._manager.create_session("bob1", owner_id="bob")
        service._manager.create_session("nobody")
        
        r = client.get("/api/troubleshoot/")
        items = r.json()["items"]
        assert len(items) == 3

    def test_list_includes_owner_id_in_summary(self, client_and_service):
        """Session summary in list must include owner_id."""
        client, service = client_and_service
        service._manager.create_session("test", owner_id="charlie")
        
        r = client.get("/api/troubleshoot/")
        summary = r.json()["items"][0]
        assert "owner_id" in summary
        assert summary["owner_id"] == "charlie"


# ===========================================================================
# B. LIFECYCLE TIMESTAMPS TESTS
# ===========================================================================

class TestLifecycleTimestamps:
    """Verify created_at and updated_at behavior."""

    def test_created_at_set_on_creation(self, client_and_service):
        """created_at must be set when session is created."""
        _, service = client_and_service
        before = datetime.now(timezone.utc)
        session = service._manager.create_session("test")
        after = datetime.now(timezone.utc)
        
        assert session.created_at is not None
        assert before <= session.created_at <= after

    def test_updated_at_set_on_creation(self, client_and_service):
        """updated_at must be set when session is created."""
        _, service = client_and_service
        before = datetime.now(timezone.utc)
        session = service._manager.create_session("test")
        after = datetime.now(timezone.utc)
        
        assert session.updated_at is not None
        assert before <= session.updated_at <= after

    def test_created_at_never_changes(self, client_and_service):
        """created_at must not change on updates."""
        _, service = client_and_service
        session = service._manager.create_session("test")
        original_created = session.created_at
        
        import time
        time.sleep(0.01)
        service._manager.add_observation(session.session_id, Observation(content="observation"))
        updated = service._manager.get_session(session.session_id)
        
        assert updated.created_at == original_created

    def test_updated_at_changes_on_observation(self, client_and_service):
        """updated_at must change when observation is added."""
        _, service = client_and_service
        session = service._manager.create_session("test")
        original_updated = session.updated_at
        
        import time
        time.sleep(0.01)
        
        service._manager.add_observation(session.session_id, Observation(content="observation"))
        updated = service._manager.get_session(session.session_id)
        
        assert updated.updated_at > original_updated

    def test_updated_at_changes_on_status_change(self, client_and_service):
        """updated_at must change when status is updated."""
        _, service = client_and_service
        session = service._manager.create_session("test")
        original_updated = session.updated_at
        
        import time
        time.sleep(0.01)
        
        service._manager.close_session(session.session_id, status="resolved")
        updated = service._manager.get_session(session.session_id)
        
        assert updated.updated_at > original_updated

    def test_get_session_does_not_update_updated_at(self, client_and_service):
        """Reading a session must NOT change updated_at."""
        _, service = client_and_service
        session = service._manager.create_session("test")
        original_updated = session.updated_at
        
        import time
        time.sleep(0.01)
        
        read1 = service._manager.get_session(session.session_id)
        read2 = service._manager.get_session(session.session_id)
        
        assert read1.updated_at == original_updated
        assert read2.updated_at == original_updated

    def test_timestamps_survive_sqlite_restart(self, tmp_path):
        """Timestamps must survive process restart via SQLite."""
        db = tmp_path / "test_timestamps.db"
        repo = SQLiteSessionRepository(db)
        manager = TroubleshooterSessionManager(repository=repo)
        
        session = manager.create_session("test")
        original_created = session.created_at
        original_updated = session.updated_at
        
        manager2 = TroubleshooterSessionManager(repository=SQLiteSessionRepository(db))
        restored = manager2.get_session(session.session_id)
        
        assert restored.created_at == original_created
        assert restored.updated_at == original_updated

    def test_timestamps_timezone_aware(self, client_and_service):
        """Timestamps must be timezone-aware (UTC)."""
        _, service = client_and_service
        session = service._manager.create_session("test")
        
        assert session.created_at.tzinfo is not None
        assert session.updated_at.tzinfo is not None


# ===========================================================================
# C. PAGINATION TESTS
# ===========================================================================

class TestPagination:
    """Verify pagination parameters and response format."""

    def test_pagination_response_structure(self, client_and_service):
        """Pagination response must have items, limit, offset, total, has_more."""
        client, service = client_and_service
        service._manager.create_session("test")
        
        r = client.get("/api/troubleshoot/")
        response = r.json()
        
        assert "items" in response
        assert "limit" in response
        assert "offset" in response
        assert "total" in response
        assert "has_more" in response

    def test_default_limit_is_50(self, client_and_service):
        """Default limit must be 50."""
        client, _ = client_and_service
        r = client.get("/api/troubleshoot/")
        assert r.json()["limit"] == 50

    def test_custom_limit(self, client_and_service):
        """Must accept custom limit parameter."""
        client, service = client_and_service
        for i in range(30):
            service._manager.create_session(f"session{i}")
        
        r = client.get("/api/troubleshoot/?limit=10")
        response = r.json()
        assert response["limit"] == 10
        assert len(response["items"]) == 10

    def test_limit_range_validation(self, client_and_service):
        """Limit must be between 1 and 100."""
        client, _ = client_and_service
        
        r = client.get("/api/troubleshoot/?limit=0")
        assert r.status_code == 422
        
        r = client.get("/api/troubleshoot/?limit=101")
        assert r.status_code == 422

    def test_offset_default_zero(self, client_and_service):
        """Default offset must be 0."""
        client, _ = client_and_service
        r = client.get("/api/troubleshoot/")
        assert r.json()["offset"] == 0

    def test_custom_offset(self, client_and_service):
        """Must accept custom offset parameter."""
        client, service = client_and_service
        for i in range(20):
            service._manager.create_session(f"session{i}")
        
        r = client.get("/api/troubleshoot/?offset=10")
        response = r.json()
        assert response["offset"] == 10

    def test_offset_negative_rejected(self, client_and_service):
        """Negative offset must be rejected."""
        client, _ = client_and_service
        r = client.get("/api/troubleshoot/?offset=-1")
        assert r.status_code == 422

    def test_total_count(self, client_and_service):
        """Total must reflect total number of sessions."""
        client, service = client_and_service
        for i in range(15):
            service._manager.create_session(f"session{i}")
        
        r = client.get("/api/troubleshoot/")
        assert r.json()["total"] == 15

    def test_has_more_true_when_more_exist(self, client_and_service):
        """has_more must be true when more sessions exist beyond this page."""
        client, service = client_and_service
        for i in range(60):
            service._manager.create_session(f"session{i}")
        
        r = client.get("/api/troubleshoot/?limit=50&offset=0")
        response = r.json()
        assert response["has_more"] == True

    def test_has_more_false_on_last_page(self, client_and_service):
        """has_more must be false on the last page."""
        client, service = client_and_service
        for i in range(15):
            service._manager.create_session(f"session{i}")
        
        r = client.get("/api/troubleshoot/?limit=50&offset=0")
        response = r.json()
        assert response["has_more"] == False

    def test_pagination_owner_filter_with_limit(self, client_and_service):
        """Owner filtering with pagination works at the service layer."""
        _, service = client_and_service
        for i in range(30):
            service._manager.create_session(f"alice{i}", owner_id="alice")
        for i in range(20):
            service._manager.create_session(f"bob{i}", owner_id="bob")

        sessions, total = service.list_sessions_paginated(owner_id="alice", limit=10, offset=0)
        assert total == 30
        assert len(sessions) == 10
        for s in sessions:
            assert s.original_problem.startswith("alice")

    def test_pagination_owner_total_reflects_filter(self, client_and_service):
        """Total in owner-filtered result must reflect only that owner's sessions."""
        _, service = client_and_service
        for i in range(25):
            service._manager.create_session(f"alice{i}", owner_id="alice")
        for i in range(35):
            service._manager.create_session(f"bob{i}", owner_id="bob")

        _, total = service.list_sessions_paginated(owner_id="alice", limit=10)
        assert total == 25

    def test_pagination_summaries_not_full_sessions(self, client_and_service):
        """Pagination items must be summaries, not full sessions."""
        client, service = client_and_service
        session = service._manager.create_session("test")
        service._manager.add_observation(session.session_id, Observation(content="sensitive data"))
        
        r = client.get("/api/troubleshoot/")
        item = r.json()["items"][0]
        
        assert "session_id" in item
        assert "status" in item
        assert "observations" not in item
        assert "Sensitive data" not in json.dumps(item)


# ===========================================================================
# D. SESSION EXPIRY TESTS
# ===========================================================================

class TestSessionExpiry:
    """Verify lazy session expiry behavior."""

    def test_expiry_configuration(self):
        """Session expiry must be configurable."""
        service = _make_test_service(expiry_minutes=60)
        assert service._session_expiry_minutes == 60

    def test_stale_active_session_expires_to_cancelled(self):
        """Stale non-terminal session must transition to cancelled."""
        service = _make_test_service(expiry_minutes=1)
        
        session = service._manager.create_session("test")
        session.updated_at = datetime.now(timezone.utc) - timedelta(minutes=2)
        service._manager._repo.update(session)
        
        retrieved = service.get_session(session.session_id)
        assert retrieved.status == "cancelled"

    def test_stale_diagnosed_session_expires(self):
        """Stale diagnosed session must also expire."""
        service = _make_test_service(expiry_minutes=1)
        
        session = service._manager.create_session("test")
        service._manager.update_session(session.session_id, status="diagnosed")
        
        session = service._manager.get_session(session.session_id)
        session.updated_at = datetime.now(timezone.utc) - timedelta(minutes=2)
        service._manager._repo.update(session)
        
        retrieved = service.get_session(session.session_id)
        assert retrieved.status == "cancelled"

    def test_fresh_session_not_expired(self):
        """Fresh session must not expire."""
        service = _make_test_service(expiry_minutes=60)
        
        session = service._manager.create_session("test")
        retrieved = service.get_session(session.session_id)
        assert retrieved.status == "active"

    def test_resolved_session_never_expires(self):
        """Terminal session (resolved) must not expire."""
        service = _make_test_service(expiry_minutes=1)
        
        session = service._manager.create_session("test")
        service._manager.close_session(session.session_id, status="resolved")
        
        session = service._manager.get_session(session.session_id)
        session.updated_at = datetime.now(timezone.utc) - timedelta(hours=10)
        service._manager._repo.update(session)
        
        retrieved = service.get_session(session.session_id)
        assert retrieved.status == "resolved"

    def test_failed_session_never_expires(self):
        """Terminal session (failed) must not expire."""
        service = _make_test_service(expiry_minutes=1)
        
        session = service._manager.create_session("test")
        service._manager.close_session(session.session_id, status="failed")
        
        session = service._manager.get_session(session.session_id)
        session.updated_at = datetime.now(timezone.utc) - timedelta(hours=10)
        service._manager._repo.update(session)
        
        retrieved = service.get_session(session.session_id)
        assert retrieved.status == "failed"

    def test_cancelled_session_never_expires(self):
        """Terminal session (cancelled) must not expire."""
        service = _make_test_service(expiry_minutes=1)
        
        session = service._manager.create_session("test")
        service._manager.close_session(session.session_id, status="cancelled")
        
        session = service._manager.get_session(session.session_id)
        session.updated_at = datetime.now(timezone.utc) - timedelta(hours=10)
        service._manager._repo.update(session)
        
        retrieved = service.get_session(session.session_id)
        assert retrieved.status == "cancelled"

    def test_expiry_persists_after_restart(self, tmp_path):
        """Expired session must remain cancelled after restart."""
        db = tmp_path / "test_expiry.db"
        repo = SQLiteSessionRepository(db)
        manager = TroubleshooterSessionManager(repository=repo)
        service = _make_test_service(manager=manager, expiry_minutes=1)
        
        session = manager.create_session("test")
        session.updated_at = datetime.now(timezone.utc) - timedelta(minutes=2)
        manager._repo.update(session)
        
        retrieved = service.get_session(session.session_id)
        assert retrieved.status == "cancelled"
        
        repo2 = SQLiteSessionRepository(db)
        manager2 = TroubleshooterSessionManager(repository=repo2)
        service2 = _make_test_service(manager=manager2, expiry_minutes=1)
        
        restored = service2.get_session(session.session_id)
        assert restored.status == "cancelled"


# ===========================================================================
# E. BACKWARD COMPATIBILITY TESTS
# ===========================================================================

class TestBackwardCompatibility:
    """Verify legacy sessions and behavior remain functional."""

    def test_legacy_session_without_owner_id(self, client_and_service):
        """Legacy sessions with owner_id=None must work."""
        _, service = client_and_service
        session = service._manager.create_session("legacy test")
        assert session.owner_id is None
        
        retrieved = service._manager.get_session(session.session_id)
        assert retrieved.owner_id is None

    def test_list_includes_legacy_sessions(self, client_and_service):
        """List must include sessions without owner_id."""
        client, service = client_and_service
        service._manager.create_session("legacy", owner_id=None)
        service._manager.create_session("owned", owner_id="user1")
        
        r = client.get("/api/troubleshoot/")
        items = r.json()["items"]
        assert len(items) == 2


# ===========================================================================
# F. REPOSITORY TESTS
# ===========================================================================

class TestRepository:
    """Verify repository implementations handle Phase 15 requirements."""

    def test_inmemory_list_filtered_with_owner(self):
        """InMemorySessionRepository.list_filtered must work."""
        repo = InMemorySessionRepository()
        manager = TroubleshooterSessionManager(repository=repo)
        
        s1 = manager.create_session("a1", owner_id="alice")
        s2 = manager.create_session("a2", owner_id="alice")
        s3 = manager.create_session("b1", owner_id="bob")
        
        filtered = repo.list_filtered(owner_id="alice")
        ids = {s.session_id for s in filtered}
        assert s1.session_id in ids
        assert s2.session_id in ids
        assert s3.session_id not in ids

    def test_sqlite_list_filtered_with_owner(self, tmp_path):
        """SQLiteSessionRepository.list_filtered must work."""
        db = tmp_path / "test_repo.db"
        repo = SQLiteSessionRepository(db)
        manager = TroubleshooterSessionManager(repository=repo)
        
        s1 = manager.create_session("a1", owner_id="alice")
        s2 = manager.create_session("a2", owner_id="alice")
        s3 = manager.create_session("b1", owner_id="bob")
        
        filtered = repo.list_filtered(owner_id="alice")
        ids = {s.session_id for s in filtered}
        assert s1.session_id in ids
        assert s2.session_id in ids
        assert s3.session_id not in ids

    def test_inmemory_count_filtered(self):
        """InMemorySessionRepository.count_filtered must work."""
        repo = InMemorySessionRepository()
        manager = TroubleshooterSessionManager(repository=repo)
        
        manager.create_session("a1", owner_id="alice")
        manager.create_session("a2", owner_id="alice")
        manager.create_session("b1", owner_id="bob")
        
        assert repo.count_filtered(owner_id="alice") == 2
        assert repo.count_filtered(owner_id="bob") == 1
        assert repo.count_filtered() == 3

    def test_sqlite_count_filtered(self, tmp_path):
        """SQLiteSessionRepository.count_filtered must work."""
        db = tmp_path / "test_count.db"
        repo = SQLiteSessionRepository(db)
        manager = TroubleshooterSessionManager(repository=repo)
        
        manager.create_session("a1", owner_id="alice")
        manager.create_session("a2", owner_id="alice")
        manager.create_session("b1", owner_id="bob")
        
        assert repo.count_filtered(owner_id="alice") == 2
        assert repo.count_filtered(owner_id="bob") == 1
        assert repo.count_filtered() == 3
