"""SQLite-backed persistent session repository.

Uses Python's standard-library ``sqlite3`` — no ORM or external dependency.

Schema (Phase 14 baseline + Phase 15 additions)
-------
sessions
    session_id       TEXT PRIMARY KEY
    status           TEXT NOT NULL
    original_problem TEXT NOT NULL
    owner_id         TEXT             -- NULL for ownerless/legacy sessions (Phase 15)
    created_at       TEXT NOT NULL    -- ISO-8601 UTC, set on INSERT, never changed
    updated_at       TEXT NOT NULL    -- ISO-8601 UTC, refreshed on every UPDATE
    state_json       TEXT NOT NULL    -- complete TroubleshootingSession JSON

``state_json`` is the authoritative source of truth.  ``status``,
``original_problem``, ``owner_id``, and the timestamp columns are
denormalised for fast queries / ordering.

Phase 15 changes
----------------
* owner_id column added via idempotent ALTER TABLE (safe for existing databases)
* list_filtered(owner_id, limit, offset) with WHERE + ORDER BY + LIMIT + OFFSET
* count_filtered(owner_id) for pagination totals
* list_all() ordering changed to created_at ASC, session_id ASC (deterministic)
* UPDATE statement now propagates owner_id changes

Concurrency notes
-----------------
Each public method opens a fresh connection, performs its work inside an
explicit transaction (``with conn``), then closes the connection.  SQLite
WAL mode allows concurrent readers alongside a single writer.  This is
suitable for development / single-server deployments.  A distributed
production deployment should use a server-grade session store.

Serialisation
-------------
TroubleshootingSession  ──model_dump(mode="json")──▶  dict  ──json.dumps──▶  TEXT
TEXT  ──json.loads──▶  dict  ──TroubleshootingSession.model_validate──▶  session

All datetime values survive the round-trip because Pydantic serialises them
as ISO-8601 strings in mode="json" and restores timezone-aware datetimes on
model_validate.
"""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.services.troubleshooter.models import TroubleshootingSession
from app.services.troubleshooter.repository import DuplicateSessionError


# ---------------------------------------------------------------------------
# DDL
# ---------------------------------------------------------------------------

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id       TEXT PRIMARY KEY,
    status           TEXT NOT NULL,
    original_problem TEXT NOT NULL,
    owner_id         TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    state_json       TEXT NOT NULL
)
"""

# Idempotent migration: add owner_id to databases created before Phase 15.
# SQLite does not support "ADD COLUMN IF NOT EXISTS" directly, so we catch
# the OperationalError that fires when the column already exists.
_ADD_OWNER_ID_COLUMN = "ALTER TABLE sessions ADD COLUMN owner_id TEXT"

# Indexes for efficient filtering and ordering
_CREATE_IDX_OWNER    = "CREATE INDEX IF NOT EXISTS idx_sessions_owner_id ON sessions (owner_id)"
_CREATE_IDX_UPDATED  = "CREATE INDEX IF NOT EXISTS idx_sessions_updated_at ON sessions (updated_at DESC)"

# ---------------------------------------------------------------------------
# DML
# ---------------------------------------------------------------------------

_INSERT = """
INSERT INTO sessions
    (session_id, status, original_problem, owner_id, created_at, updated_at, state_json)
VALUES (?, ?, ?, ?, ?, ?, ?)
"""

_UPDATE = """
UPDATE sessions
SET    status = ?, original_problem = ?, owner_id = ?, updated_at = ?, state_json = ?
WHERE  session_id = ?
"""

_SELECT_ONE = "SELECT state_json FROM sessions WHERE session_id = ?"

_SELECT_ALL = """
SELECT state_json FROM sessions
ORDER BY created_at ASC, session_id ASC
"""

_SELECT_FILTERED_ALL_OWNERS = """
SELECT state_json FROM sessions
ORDER BY updated_at DESC, session_id DESC
LIMIT ? OFFSET ?
"""

_SELECT_FILTERED_BY_OWNER = """
SELECT state_json FROM sessions
WHERE owner_id = ?
ORDER BY updated_at DESC, session_id DESC
LIMIT ? OFFSET ?
"""

_COUNT_ALL = "SELECT COUNT(*) FROM sessions"
_COUNT_BY_OWNER = "SELECT COUNT(*) FROM sessions WHERE owner_id = ?"

_DELETE = "DELETE FROM sessions WHERE session_id = ?"


class SQLiteSessionRepository:
    """Persistent session repository backed by a local SQLite database.

    Each public method opens, uses, and closes its own connection so the
    repository is safe to call from multiple threads and across ASGI worker
    lifecycles without sharing a connection handle.

    The database file and its parent directory are created automatically on
    first use.  Schema initialisation is idempotent (CREATE TABLE IF NOT
    EXISTS + safe ALTER TABLE migration) so existing data is never wiped on
    restart.
    """

    def __init__(self, db_path: Path) -> None:
        self._db_path = Path(db_path)
        self._initialise()

    # ------------------------------------------------------------------
    # Public interface (matches SessionRepository protocol)
    # ------------------------------------------------------------------

    def save(self, session: TroubleshootingSession) -> None:
        """Insert a new session row.  Raises DuplicateSessionError on collision."""
        now = _col_ts(session.created_at)
        state = _serialise(session)
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    _INSERT,
                    (
                        session.session_id,
                        session.status,
                        session.original_problem,
                        session.owner_id,
                        now,
                        now,          # updated_at = created_at on first save
                        state,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise DuplicateSessionError(
                f"session already exists: {session.session_id}"
            ) from exc
        finally:
            conn.close()

    def get(self, session_id: str) -> TroubleshootingSession | None:
        """Return the session or None if it does not exist."""
        conn = self._connect()
        try:
            row = conn.execute(_SELECT_ONE, (session_id,)).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return _deserialise(row[0])

    def update(self, session: TroubleshootingSession) -> None:
        """Replace the stored state for an existing session.

        The ``updated_at`` column is set to the session's own ``updated_at``
        value so that the manager — which stamps the field before calling
        update — controls the timestamp precisely.
        """
        now = _col_ts(session.updated_at)
        state = _serialise(session)
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    _UPDATE,
                    (
                        session.status,
                        session.original_problem,
                        session.owner_id,
                        now,
                        state,
                        session.session_id,
                    ),
                )
        finally:
            conn.close()

    def list_all(self) -> list[TroubleshootingSession]:
        """Return all sessions ordered by created_at ASC (backward-compatible)."""
        conn = self._connect()
        try:
            rows = conn.execute(_SELECT_ALL).fetchall()
        finally:
            conn.close()
        return [_deserialise(row[0]) for row in rows]

    def list_filtered(
        self,
        owner_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[TroubleshootingSession]:
        """Return a filtered, paginated page of sessions.

        Ordering: updated_at DESC, session_id DESC (deterministic).
        ``owner_id=None`` returns sessions from all owners.
        """
        conn = self._connect()
        try:
            if owner_id is None:
                rows = conn.execute(
                    _SELECT_FILTERED_ALL_OWNERS, (limit, offset)
                ).fetchall()
            else:
                rows = conn.execute(
                    _SELECT_FILTERED_BY_OWNER, (owner_id, limit, offset)
                ).fetchall()
        finally:
            conn.close()
        return [_deserialise(row[0]) for row in rows]

    def count_filtered(self, owner_id: str | None = None) -> int:
        """Return the total number of sessions matching the optional owner filter."""
        conn = self._connect()
        try:
            if owner_id is None:
                row = conn.execute(_COUNT_ALL).fetchone()
            else:
                row = conn.execute(_COUNT_BY_OWNER, (owner_id,)).fetchone()
        finally:
            conn.close()
        return row[0] if row else 0

    def delete(self, session_id: str) -> None:
        """Delete a session row; silent no-op if not found."""
        conn = self._connect()
        try:
            with conn:
                conn.execute(_DELETE, (session_id,))
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _initialise(self) -> None:
        """Create the database file, parent directory, and schema if needed."""
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
            with conn:
                conn.execute(_CREATE_TABLE)
                # Idempotent migration for pre-Phase-15 databases that lack owner_id.
                try:
                    conn.execute(_ADD_OWNER_ID_COLUMN)
                except sqlite3.OperationalError:
                    pass  # column already exists — safe to ignore
                conn.execute(_CREATE_IDX_OWNER)
                conn.execute(_CREATE_IDX_UPDATED)
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        """Open a new connection with WAL journal mode and row-factory set."""
        conn = sqlite3.connect(str(self._db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn


# ---------------------------------------------------------------------------
# Serialisation helpers — no business logic, no callables, no bytes
# ---------------------------------------------------------------------------

def _serialise(session: TroubleshootingSession) -> str:
    """Convert TroubleshootingSession → JSON string via Pydantic mode='json'."""
    return json.dumps(session.model_dump(mode="json"))


def _deserialise(state_json: str) -> TroubleshootingSession:
    """Convert JSON string → TroubleshootingSession via Pydantic model_validate."""
    return TroubleshootingSession.model_validate(json.loads(state_json))


def _col_ts(dt: datetime) -> str:
    """Convert a datetime to an ISO-8601 string for a SQLite column.

    If the datetime is naive (no tzinfo), it is treated as UTC.
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _utcnow() -> str:
    """Current UTC time as an ISO-8601 string (kept for any internal callers)."""
    return datetime.now(timezone.utc).isoformat()
