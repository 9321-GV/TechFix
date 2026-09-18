"""Provider-neutral session repository abstraction and in-memory implementation.

The repository is a pure storage boundary.  All session lifecycle rules
(terminal-state guards, validation, step deduplication, expiry logic, etc.)
remain in TroubleshooterSessionManager.  The repository only stores,
retrieves, filters, paginates, and lists TroubleshootingSession objects —
it never enforces business rules.

Phase 15 additions
------------------
* list_filtered(owner_id, limit, offset) — filtered, paginated, deterministically ordered
* count_filtered(owner_id)               — total count for the same filter
* list_all() is preserved for backward compatibility (used internally by the manager)
"""

from typing import Protocol, runtime_checkable

from app.services.troubleshooter.models import TroubleshootingSession

_NON_TERMINAL = {"active", "diagnosed"}


class DuplicateSessionError(Exception):
    """Raised when a session ID already exists in the repository."""


@runtime_checkable
class SessionRepository(Protocol):
    """Storage contract for troubleshooting sessions.

    Implementations must not contain session lifecycle business logic.
    Callers are responsible for providing valid session objects.
    """

    def save(self, session: TroubleshootingSession) -> None:
        """Persist a new session. Raise DuplicateSessionError if the ID exists."""
        ...

    def get(self, session_id: str) -> TroubleshootingSession | None:
        """Return a session by ID, or None if it does not exist."""
        ...

    def update(self, session: TroubleshootingSession) -> None:
        """Replace an existing session's stored state."""
        ...

    def list_all(self) -> list[TroubleshootingSession]:
        """Return all stored sessions as independent copies (ordered by created_at asc)."""
        ...

    def list_filtered(
        self,
        owner_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[TroubleshootingSession]:
        """Return a filtered, paginated page of sessions.

        Ordering: updated_at DESC, session_id DESC (deterministic secondary key).
        ``owner_id=None`` returns sessions from all owners.
        """
        ...

    def count_filtered(self, owner_id: str | None = None) -> int:
        """Return the total number of sessions matching the optional owner filter."""
        ...

    def delete(self, session_id: str) -> None:
        """Remove a session by ID. Silent no-op if not found."""
        ...


class InMemorySessionRepository:
    """In-memory repository for development, testing, and single-process deployments.

    Returns deep copies from all read operations so callers cannot accidentally
    mutate stored state through a returned reference.
    """

    def __init__(self) -> None:
        self._store: dict[str, TroubleshootingSession] = {}

    def save(self, session: TroubleshootingSession) -> None:
        """Persist a new session; raises DuplicateSessionError on collision."""
        if session.session_id in self._store:
            raise DuplicateSessionError(
                f"session already exists: {session.session_id}"
            )
        self._store[session.session_id] = session.model_copy(deep=True)

    def get(self, session_id: str) -> TroubleshootingSession | None:
        """Return a deep copy of the session, or None."""
        session = self._store.get(session_id)
        return session.model_copy(deep=True) if session is not None else None

    def update(self, session: TroubleshootingSession) -> None:
        """Replace stored session state with a deep copy of the supplied session."""
        self._store[session.session_id] = session.model_copy(deep=True)

    def list_all(self) -> list[TroubleshootingSession]:
        """Return a list of deep copies ordered by created_at ascending."""
        ordered = sorted(self._store.values(), key=lambda s: (s.created_at, s.session_id))
        return [s.model_copy(deep=True) for s in ordered]

    def list_filtered(
        self,
        owner_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[TroubleshootingSession]:
        """Return a filtered, paginated page ordered by updated_at DESC, session_id DESC."""
        candidates = [
            s for s in self._store.values()
            if owner_id is None or s.owner_id == owner_id
        ]
        candidates.sort(key=lambda s: (s.updated_at, s.session_id), reverse=True)
        page = candidates[offset: offset + limit]
        return [s.model_copy(deep=True) for s in page]

    def count_filtered(self, owner_id: str | None = None) -> int:
        """Return the total number of sessions matching the optional owner filter."""
        if owner_id is None:
            return len(self._store)
        return sum(1 for s in self._store.values() if s.owner_id == owner_id)

    def delete(self, session_id: str) -> None:
        """Remove a session; silent if not present."""
        self._store.pop(session_id, None)
