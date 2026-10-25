"""Framework-independent troubleshooting session manager.

All session lifecycle business rules live here.  Persistence is delegated to
the injected ``SessionRepository`` so the manager is storage-agnostic.

Business rules owned by this class
------------------------------------
* session ID generation
* owner_id association and ownership validation
* terminal-state guards (closed sessions cannot be updated)
* updated_at stamping on every meaningful mutation
* lazy stale-session expiry (pure state transition, no execution)
* step deduplication
* visual-observation deduplication
* diagnosis validation
* observation validation

The repository owns only: save, get, update, list, delete.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from app.services.diagnostics.models import DiagnosticResult
from app.services.troubleshooter.models import (
    DeviceInfo,
    DeviceProfile,
    DiagnosticStep,
    Observation,
    TerminalStatus,
    TroubleshootingSession,
    VisualObservation,
)
from app.services.troubleshooter.repository import (
    InMemorySessionRepository,
    SessionRepository,
)

# Statuses that can still be expired (not yet at a terminal state)
_NON_TERMINAL: frozenset[str] = frozenset({"active", "diagnosed"})


class SessionError(Exception):
    """Base error for invalid troubleshooting session operations."""


class SessionNotFoundError(SessionError):
    """Raised when a session ID is not present in the repository, or the
    requesting owner does not match the session owner."""


class InvalidSessionUpdateError(SessionError):
    """Raised when an update is invalid for the current session state."""


class TroubleshooterSessionManager:
    """Manage session state independently of FastAPI or any persistence layer.

    Pass a ``SessionRepository`` implementation to switch between in-memory
    and persistent (e.g. SQLite) storage without changing any business logic.
    """

    def __init__(
        self,
        repository: SessionRepository | None = None,
    ) -> None:
        # Default to in-memory so existing call-sites that pass no argument
        # continue to work without modification.
        self._repo: SessionRepository = (
            repository if repository is not None else InMemorySessionRepository()
        )

    # ------------------------------------------------------------------
    # Session lifecycle
    # ------------------------------------------------------------------

    def create_session(
        self,
        original_problem: str,
        device_info: DeviceInfo | None = None,
        symptoms: Sequence[str] | None = None,
        owner_id: str | None = None,
        demo_mode: bool = False,
    ) -> TroubleshootingSession:
        """Create and persist an active session with a collision-safe ID."""
        now = _utcnow()
        session_id = f"session_{uuid4().hex}"
        session = TroubleshootingSession(
            session_id=session_id,
            original_problem=original_problem,
            device_info=device_info,
            symptoms=list(symptoms or []),
            owner_id=owner_id,
            demo_mode=demo_mode,
            created_at=now,
            updated_at=now,
        )
        self._repo.save(session)
        return self._copy(session)

    def get_session(
        self,
        session_id: str,
        owner_id: str | None = None,
    ) -> TroubleshootingSession:
        """Retrieve a session.

        If ``owner_id`` is provided and does not match the stored session,
        raises ``SessionNotFoundError`` — the same error as for a genuinely
        missing session, so callers cannot determine whether the session
        exists but belongs to another owner.
        """
        session = self._require_owned(session_id, owner_id)
        return self._copy(session)

    def update_session(
        self,
        session_id: str,
        owner_id: str | None = None,
        **updates: Any,
    ) -> TroubleshootingSession:
        """Apply validated field updates while preserving the session ID.

        ``updated_at`` is always refreshed to the current UTC time.
        ``owner_id`` (the keyword arg) is the *requesting* owner; it is used
        for authorisation only and is NOT written into the session unless
        ``owner_id`` appears explicitly in ``updates``.
        """
        session = self._require_open_owned(session_id, owner_id)
        if "session_id" in updates:
            raise InvalidSessionUpdateError("session_id cannot be updated")
        try:
            updated = TroubleshootingSession(
                **{
                    **session.model_dump(),
                    **updates,
                    "session_id": session.session_id,
                    # Always preserve the original created_at; always refresh updated_at
                    "created_at": session.created_at,
                    "updated_at": _utcnow(),
                }
            )
        except ValidationError as error:
            raise InvalidSessionUpdateError("invalid session update") from error
        self._repo.update(updated)
        return self._copy(updated)

    def add_observation(
        self,
        session_id: str,
        observation: Observation | str,
        owner_id: str | None = None,
    ) -> TroubleshootingSession:
        """Append an observation to an open session."""
        session = self._require_open_owned(session_id, owner_id)
        validated = (
            Observation(content=observation) if isinstance(observation, str) else observation
        )
        if not isinstance(validated, Observation):
            raise InvalidSessionUpdateError(
                "observation must be an Observation or non-empty string"
            )
        return self.update_session(
            session_id,
            owner_id=owner_id,
            observations=[*session.observations, validated],
        )

    def update_device_profile(
        self,
        session_id: str,
        profile: DeviceProfile,
        owner_id: str | None = None,
    ) -> TroubleshootingSession:
        return self.update_session(session_id, owner_id=owner_id, device_profile=profile)

    def complete_step(
        self,
        session_id: str,
        step: DiagnosticStep | None = None,
        owner_id: str | None = None,
    ) -> TroubleshootingSession:
        """Record a diagnostic step as completed and clear the current step."""
        session = self._require_open_owned(session_id, owner_id)
        completed = step or session.current_step
        if completed is None:
            raise InvalidSessionUpdateError("no current diagnostic step to complete")
        if completed in session.completed_steps:
            raise InvalidSessionUpdateError("diagnostic step is already completed")
        return self.update_session(
            session_id,
            owner_id=owner_id,
            completed_steps=[*session.completed_steps, completed],
            current_step=None,
        )

    def add_diagnostic_result(
        self,
        session_id: str,
        result: DiagnosticResult,
        owner_id: str | None = None,
    ) -> TroubleshootingSession:
        """Store one sanitized diagnostic result as session evidence."""
        session = self._require_open_owned(session_id, owner_id)
        return self.update_session(
            session_id,
            owner_id=owner_id,
            diagnostic_results=[*session.diagnostic_results, result],
        )

    def add_visual_observation(
        self,
        session_id: str,
        observation: VisualObservation,
        owner_id: str | None = None,
    ) -> TroubleshootingSession:
        session = self._require_open_owned(session_id, owner_id)
        signature = observation.model_copy(update={"timestamp": None})
        if any(
            item.model_copy(update={"timestamp": None}) == signature
            for item in session.visual_observations
        ):
            return self._copy(session)
        return self.update_session(
            session_id,
            owner_id=owner_id,
            visual_observations=[*session.visual_observations, observation],
        )

    def fail_step(
        self,
        session_id: str,
        step: DiagnosticStep | None = None,
        owner_id: str | None = None,
    ) -> TroubleshootingSession:
        """Record a diagnostic step as failed and clear the current step."""
        session = self._require_open_owned(session_id, owner_id)
        failed = step or session.current_step
        if failed is None:
            raise InvalidSessionUpdateError("no current diagnostic step to fail")
        if failed in session.failed_steps:
            raise InvalidSessionUpdateError("diagnostic step is already failed")
        return self.update_session(
            session_id,
            owner_id=owner_id,
            failed_steps=[*session.failed_steps, failed],
            current_step=None,
        )

    def update_diagnosis(
        self,
        session_id: str,
        diagnosis: str,
        candidate_causes: Sequence[str] | None = None,
        owner_id: str | None = None,
    ) -> TroubleshootingSession:
        """Set the current diagnosis and candidate causes."""
        if not diagnosis.strip():
            raise InvalidSessionUpdateError("diagnosis must not be blank")
        return self.update_session(
            session_id,
            owner_id=owner_id,
            current_diagnosis=diagnosis,
            candidate_causes=list(candidate_causes or []),
            status="diagnosed",
        )

    def list_sessions(self) -> list[TroubleshootingSession]:
        """Return a safe copy of all sessions (backward-compatible, unfiltered)."""
        return [self._copy(s) for s in self._repo.list_all()]

    def list_sessions_filtered(
        self,
        owner_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[TroubleshootingSession], int]:
        """Return (page, total) for the given filter/pagination parameters.

        ``total`` is the count of ALL sessions matching ``owner_id`` (ignoring
        limit/offset) so callers can compute ``has_more``.
        """
        page = [self._copy(s) for s in self._repo.list_filtered(owner_id=owner_id, limit=limit, offset=offset)]
        total = self._repo.count_filtered(owner_id=owner_id)
        return page, total

    def close_session(
        self,
        session_id: str,
        status: TerminalStatus = "resolved",
        owner_id: str | None = None,
    ) -> TroubleshootingSession:
        """Close a session with a terminal status."""
        if status not in {"resolved", "failed", "unresolved", "cancelled"}:
            raise InvalidSessionUpdateError(
                "close status must be resolved, failed, unresolved, or cancelled"
            )
        return self.update_session(
            session_id,
            owner_id=owner_id,
            status=status,
            current_step=None,
        )

    # ------------------------------------------------------------------
    # Expiry (lazy, pure state transition — no execution)
    # ------------------------------------------------------------------

    def expire_if_stale(
        self,
        session_id: str,
        expiry_minutes: int,
    ) -> TroubleshootingSession:
        """Check whether a non-terminal session has exceeded its idle threshold.

        If the session is stale (updated_at older than expiry_minutes) and
        non-terminal, it is transitioned to ``cancelled`` and persisted.
        No LLM, RAG, diagnostic, fix, or OS action is invoked.

        Returns the (potentially updated) session state.
        ``expiry_minutes <= 0`` disables expiry and always returns unchanged.
        """
        session = self._require(session_id)
        if expiry_minutes <= 0:
            return self._copy(session)
        if session.status not in _NON_TERMINAL:
            return self._copy(session)
        threshold = _utcnow() - timedelta(minutes=expiry_minutes)
        # Make updated_at timezone-aware for comparison
        updated_at = session.updated_at
        if updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=timezone.utc)
        if updated_at <= threshold:
            # Pure state transition — no execution path
            return self.update_session(
                session_id,
                status="cancelled",
                current_step=None,
            )
        return self._copy(session)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _require(self, session_id: str) -> TroubleshootingSession:
        session = self._repo.get(session_id)
        if session is None:
            raise SessionNotFoundError(f"session not found: {session_id}")
        return session

    def _require_owned(
        self,
        session_id: str,
        owner_id: str | None,
    ) -> TroubleshootingSession:
        """Return the session if it exists and the owner matches.

        When owner_id is None, ownership checking is skipped (anonymous /
        backward-compatible access).  When owner_id is provided but does not
        match the stored session's owner, raises ``SessionNotFoundError`` —
        the same error as for a genuinely missing session.  This prevents
        callers from distinguishing 'not found' from 'exists but owned by
        another owner'.
        """
        session = self._repo.get(session_id)
        if session is None:
            raise SessionNotFoundError(f"session not found: {session_id}")
        if owner_id is not None and session.owner_id != owner_id:
            # Behave as if the session does not exist for this owner
            raise SessionNotFoundError(f"session not found: {session_id}")
        return session

    def _require_open_owned(
        self,
        session_id: str,
        owner_id: str | None,
    ) -> TroubleshootingSession:
        session = self._require_owned(session_id, owner_id)
        if session.status in {"resolved", "failed", "unresolved", "cancelled"}:
            raise InvalidSessionUpdateError("closed sessions cannot be updated")
        return session

    @staticmethod
    def _copy(session: TroubleshootingSession) -> TroubleshootingSession:
        return session.model_copy(deep=True)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _utcnow() -> datetime:
    """Current UTC time as a timezone-aware datetime."""
    return datetime.now(timezone.utc)
