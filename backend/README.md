# TechFix Backend

Backend foundation for TechFix, an AI-powered troubleshooting assistant for Windows laptop users. It provides FastAPI routing, CORS, health checks, and a local Ollama-backed chat API.

## Prerequisites

- Python 3.11 or later
- `pip`
- [Ollama](https://ollama.com/) installed and running locally for Live Mode
- Ollama model pulled: `qwen3-vl:4b-instruct` (or adjust `OLLAMA_MODEL`) for Live Mode

## Setup

From the `backend` directory, create and activate a virtual environment:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Install dependencies:

```powershell
pip install -r requirements.txt
```

Copy `.env.example` to `.env`. The defaults assume Ollama is running at `http://127.0.0.1:11434` with the `qwen3-vl:4b-instruct` model. Adjust `OLLAMA_BASE_URL` and `OLLAMA_MODEL` if your setup differs. Adjust `CORS_ORIGINS` for the future frontend; origins are comma-separated. Local React development origins (`http://localhost:3000` and `http://localhost:5173`) are allowed by default.

```powershell
Copy-Item .env.example .env
```

## Run the server

```powershell
uvicorn app.main:app --reload --env-file .env
```

The API will be available at `http://127.0.0.1:8000`.

for frontend
go to frontend directory
runn this cmd
python -m http.server 3000
then search for http://localhost:3000/ in browser

## Run the deterministic Wi-Fi demo

The chat page has a Live Mode / Demo Mode selector. Demo Mode does not call
Ollama, run device diagnostics, execute fixes, request location, or query repair
shop providers. The backend must still be running to create an owner-bound demo
session and mark it unresolved; Ollama does not need to be running.

From the repository root, start the backend in one PowerShell terminal:

```powershell
Set-Location backend
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --reload --env-file .env
```

Start the frontend in a second PowerShell terminal:

```powershell
Set-Location frontend
py -m http.server 3000
```

Open `http://localhost:3000/chat.html`, select **Demo Mode**, and enter a
Wi-Fi problem. Choose either simulated diagnostic response, confirm the
simulated fix, and then select **Mark issue unresolved and open repair-shop
fallback**. The fallback explains that provider search is disabled in Demo
Mode; no real or simulated business listings are displayed. Use **Restart
Demo** to start the scenario again.

## Test the health endpoint

With the server running:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/health
```

Expected response:

```json
{
  "status": "healthy",
  "service": "TechFix Backend"
}
```

Run the automated test with:

```powershell
pytest
```

The root endpoint is also available at `GET /` and returns API welcome and version information.

## Test the chat endpoint

With the server running and Ollama available:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/chat `
  -ContentType "application/json" `
  -Body '{"message":"My laptop is running slowly."}'
```

The response shape is:

```json
{
  "response": "string",
  "sources": [
    {
      "document_name": "sample-wifi-troubleshooting.md",
      "source": "windows/networking/sample-wifi-troubleshooting.md"
    }
  ]
}
```

Chat now follows `user message → RAG retrieval → LLM with retrieved context → grounded response`. The LLM is instructed to use retrieved context for technical answers, avoid unsupported device-specific claims, say when more information is needed, and not claim an unverified fix. The `sources` array exposes document names and paths for future frontend citations. Configure the number of retrieved chunks with `RAG_TOP_K`.

## RAG knowledge base (development foundation)

The RAG indexing pipeline loads local Markdown or plain-text files, splits them into overlapping chunks, creates local development embeddings, and stores the vectors in `data/rag_index.json`. Retrieval is used by `/api/chat` and the adaptive troubleshooting agent.

Sample documents in `knowledge_base/` are clearly labeled development/testing content; they are not official troubleshooting documentation. To add a document, place a `.md` or `.txt` file under a platform/topic directory such as `knowledge_base/windows/networking/`. Markdown files can include simple metadata front matter:

```markdown
---
platform: Windows
device: laptop
topic: networking
---
```

Build or rebuild the local index from the `backend` directory:

```powershell
python -m app.services.rag.indexer
```

The generated index persists at `data/rag_index.json` and is ignored by Git. Override the document or store location only when needed with `RAG_KNOWLEDGE_BASE_PATH` and `RAG_STORE_PATH`.

## Controlled fix approval (Phase 6B)

When the troubleshooting agent has enough evidence, it may propose only a registered `fix_id`. The backend enriches and validates that proposal against the FixRegistry. It never accepts a command string from the LLM or user. The user must explicitly approve the proposed ID before the existing FixExecutor can run its predefined action. The executor's verification result is authoritative: only a successful verification can resolve a session.

Approve the currently proposed fix:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/troubleshoot/<session_id>/fix/approve `
  -ContentType "application/json" -Body '{"fix_id":"flush_dns_cache","confirmed":true}'
```

The response contains the session status, safe fix metadata, execution status, verification result, and user-safe message. A denied, unknown, mismatched, unsupported, or failed fix never executes an unregistered action and does not falsely resolve the session. Internal execution and verification exceptions are logged with their traceback in the backend process; the API response exposes only a safe error type. Failed sessions are terminal, so a later approval request returns HTTP 409 and does not rerun the action.

The `wifi_adapter_restart` action requires explicit user confirmation and may require the backend process to run with Windows Administrator permissions. It waits up to 30 seconds for the identified Wi-Fi interface to return to the up state; it does not treat connectivity on an unrelated network interface as proof that the Wi-Fi restart succeeded.

## Adaptive troubleshooting sessions

The troubleshooting agent builds on the `TroubleshooterSessionManager`. Each request retrieves relevant RAG context, inspects the session's observations and completed/failed steps, then chooses the next safe action. For a user-performed check, it gives 2–4 short actions at most and asks the user to report the result; the frontend submits that result to the existing respond endpoint before another decision is made. Registered diagnostics remain separately authorized and identified in the API response. The agent decides what to inspect but never executes operating-system commands or automatic fixes.

Start a session:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/troubleshoot/start `
  -ContentType "application/json" -Body '{"problem":"My WiFi is not working"}'
```

Respond to the current step:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/troubleshoot/<session_id>/respond `
  -ContentType "application/json" -Body '{"response":"It says connected but no internet"}'



```

Test retrieval, including indexing and persistence, with:

```powershell
pytest tests/test_rag.py
```

## Controlled Fix Library (Phase 6A)

`app/services/fixes/` contains an explicit registry of developer-defined actions. The LLM and users never provide shell commands: a caller can request only a registered `fix_id`, and each ID is bound to its own implementation function. Fixes that require confirmation return `denied` until explicit user permission is supplied. Every result includes a timestamp, status, details, and (where applicable) a verification result.

The initial library contains four Windows-only actions:

- `network_connectivity_test` — fixed-endpoint connectivity check
- `ping_test` — one ping to the configured safe `FIX_PING_TARGET`
- `dns_lookup_test` — safe DNS resolution check
- `flush_dns_cache` — predefined `ipconfig /flushdns`, requiring confirmation and followed by DNS verification

On non-Windows systems, these Windows-only fixes return `not_supported` without attempting execution. The Phase 6B troubleshooting workflow now validates proposals and approvals through this library; there is still no generic fix API or arbitrary command execution.

## Troubleshooting session state

The framework-independent `TroubleshooterSessionManager` in `app/services/troubleshooter/` maintains an in-memory session model for the adaptive agent. A session tracks the original problem, optional device information, symptoms, observations, diagnostic steps, diagnosis, candidate causes, proposed fixes, fix results, and lifecycle status (`active`, `diagnosed`, `resolved`, `failed`, or `cancelled`). The manager remains usable by REST, WebSocket, or AI-agent flows; persistence is still in-memory.

## Read-only Windows diagnostics (Phase 7)

`app/services/diagnostics/` follows the same controlled pattern as the Fix Library. `DiagnosticRegistry` contains only developer-defined diagnostic callables, and `DiagnosticExecutor` accepts only a registered `diagnostic_id`; there is no command string or executable-path input. Every diagnostic is marked read-only and returns sanitized structured data in a `DiagnosticResult`. No diagnostic modifies system state or collects passwords, personal files, browser history, tokens, command lines, or network credentials.

The current Windows-only diagnostics are:

- `system_information` — OS version and non-sensitive device metadata
- `cpu_information` — CPU model, logical processors, utilization
- `memory_information` — total/available RAM and utilization
- `storage_information` — system-drive total/free space and used percentage
- `network_status` — interface state, type, and safe IP information
- `network_connectivity` — fixed-target internet availability and latency

On non-Windows systems, registered Windows diagnostics return `not_supported` without invoking their action. The internal `DiagnosticService.execute(diagnostic_id)` method is ready for a later controlled agent integration; no diagnostics endpoint is exposed in this phase.

## Evidence-based diagnostics (Phase 8)

Troubleshooting sessions retain sanitized `diagnostic_results` evidence. The agent can request exactly one registered
diagnostic at a time through `POST /api/troubleshoot/{session_id}/diagnostic`. The request is validated and executed
only by `DiagnosticExecutor`; commands, executable paths, and arbitrary parameters are not accepted. Results are fed
back into the next agent decision, while failed, unavailable, or unsupported checks are stored without being treated as
successful evidence.

`User problem → Agent requests diagnostic → Registered diagnostic executes → Evidence stored → Agent reasons over evidence → Diagnosis → Fix proposal`

## Image analysis (Phase 9A)

`POST /api/media/image/analyze` accepts an in-memory PNG, JPEG, or WebP upload (5 MiB by default). A provider-neutral
`MediaAnalyzer` returns structured visible evidence such as text, UI elements, error messages, and observations. The
default implementation uses the configured Ollama model; provider failures are sanitized for clients. Images are not
persisted and this phase does not connect image analysis to troubleshooting sessions.

## Image evidence in troubleshooting sessions (Phase 9B)

`POST /api/troubleshoot/{session_id}/image` reuses the media analyzer, stores only a sanitized `VisualObservation`,
and passes the updated session to the Troubleshooting Agent. Original image bytes are never placed in session state or
logs. The flow is:

`User problem → Image upload → Vision analysis → Structured visual evidence → Troubleshooting Agent → Next step / Diagnosis / Fix`

## Device identity (Phase 10)

`POST /api/troubleshoot/{session_id}/device` collects a sanitized `DeviceProfile` for an active session. The
provider-neutral `DeviceIdentityCollector` interface is implemented by the Windows collector using read-only
`platform`, `psutil`, and (when available) Windows BIOS registry metadata for manufacturer/model. The profile may
include manufacturer, model, Windows version/build, architecture, CPU model, logical processor count, and total RAM.
It never collects serial numbers, product keys, MAC addresses, credentials, personal files, browser data, or tracking
identifiers, and it never executes commands. Non-Windows hosts return `not_supported`. When present, device context is
included selectively in the troubleshooting agent's RAG query and structured session prompt; the agent must use only
values actually collected or supplied as evidence.

## Knowledge base structure (Phase 12A)

Knowledge lives under `knowledge_base/windows/` by troubleshooting category and is indexed with
`python -m app.services.rag.indexer`. Documents use Markdown frontmatter for `platform`, `category`, `subcategory`,
`topic`, `os_versions`, `device_types`, `symptoms`, and `severity`; optional `manufacturer` and `model` metadata is
used only when a document explicitly supports it. The loader preserves scalar values and simple YAML-style metadata
lists through chunking, indexing, and retrieval. Each document separates symptoms, possible causes, diagnostic
indicators, diagnostic steps, recommended fixes, verification, and escalation. References use only registered
`diagnostic_id` and `fix_id` values; unsupported actions are marked `manual_action` or escalation rather than made
executable.

## Metadata-aware retrieval (Phase 12B)

The local `Retriever` now performs deterministic hybrid ranking: vector similarity plus bounded matches for platform
(`0.08`), category (`0.10`), subcategory (`0.08`), OS version (`0.05`), device type (`0.04`), manufacturer (`0.06`),
model (`0.07`), and symptom overlap (up to `0.12`). A chunk must still have lexical or vector relevance, so metadata
alone cannot promote unrelated knowledge. The default minimum relevance threshold is `0.12`; weak results return an
empty list, and only one chunk per source is returned. `RetrievalContext` is optional. The Troubleshooting Agent
derives it from collected device profile and user/visual evidence when supported, then passes it to the retriever.
Rebuild the local index with `python -m app.services.rag.indexer` after changing knowledge documents.

## Retrieval confidence & evaluation (Phase 12C)

### Retrieval confidence

`retrieve_with_confidence()` returns a `RetrievalResult` containing the ranked chunks and a deterministic
`RetrievalConfidence` with a `level` (`high`, `medium`, `low`, `none`) and the `score` of the strongest retained
result. Confidence is based on actual retrieval relevance — a single strong result may be `high` while multiple weak
results remain `low`. The original `retrieve()` method delegates to `retrieve_with_confidence()` for full backward
compatibility.

### Relevance guard

Out-of-domain queries (e.g. "How do I bake a cake?") are rejected by meaningful lexical overlap, not a keyword
blacklist. A candidate chunk must share at least one non-stop-word token with the query to be considered. This
prevents unrelated knowledge from surfacing without enumerating forbidden topics.

### Metadata-aware embedding

The embedding representation includes safe document metadata (title, category, subcategory, topic, OS versions,
device types, manufacturer, model, symptoms) to improve vector proximity for queries that mention these fields.
Sensitive or executable information is never included. The returned chunk text is always the original document
content — metadata augmentation affects only the embedding vector, not the retrieval output.

### Confidence-aware TroubleshootingAgent

The agent receives retrieval confidence in the structured session prompt and follows deterministic behavior:

| Confidence | Agent behavior                                                                   |
| ---------- | -------------------------------------------------------------------------------- |
| **high**   | RAG used normally as troubleshooting reference                                   |
| **medium** | RAG can guide reasoning; additional evidence may be requested                    |
| **low**    | Do not rely on RAG as strong evidence; prefer collecting evidence                |
| **none**   | Do not invent knowledge from RAG; request information or use a safe generic step |

The agent distinguishes five evidence types: `RAG_REFERENCE_EVIDENCE`, `USER_OBSERVATION`,
`VISUAL_OBSERVATION`, `DIAGNOSTIC_RESULT`, and `DEVICE_PROFILE`. RAG provides reference knowledge only and does
not constitute proof of the user's current system state. Actual system evidence comes from user observations,
visual observations, registered diagnostics, and device profile.

### RAG evaluation suite

`tests/test_phase12c_rag_evaluation.py` contains deterministic checks for:

- **Top-1 / Top-K accuracy** across 10 troubleshooting domains (networking, performance, storage, update, audio,
  display)
- **Expected source retrieval** for each domain query
- **Confidence classification** (high/medium/low/none based on top-score, not chunk count)
- **Metadata ranking** (context boosts, manufacturer/model, category/subcategory, symptom overlap)
- **Source deduplication** (one chunk per unique source)
- **Minimum relevance threshold** (below-threshold results are empty)
- **Out-of-domain rejection** (cake, France, joke, football — no blacklist)
- **Metadata-aware embedding** (embedding includes metadata; retrieved text stays original)
- **Agent integration** (confidence reaches prompt, evidence types separated, diagnostics authoritative)
- **Backward compatibility** (`retrieve()` returns `list[RetrievedChunk]`, `.score` preserved)

Run the evaluation with:

```powershell
pytest tests/test_phase12c_rag_evaluation.py -v
```

## Session retrieval, inspection and cancellation (Phase 13)

Three read-only or lifecycle-only endpoints expose existing in-memory session state without adding any new execution path.

### List all sessions

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/troubleshoot/
```

Returns a summary of every in-memory session. Each summary contains only safe high-level fields:

```json
{
  "sessions": [
    {
      "session_id": "session_...",
      "status": "active",
      "original_problem": "My Wi-Fi is not working",
      "observation_count": 2,
      "diagnostic_result_count": 1,
      "visual_observation_count": 1
    }
  ]
}
```

The list response never exposes individual observations, diagnostic data, fix results, visual observation details, device credentials, or image bytes. Full evidence is only available through the detail endpoint below.

### Get session detail

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/troubleshoot/<session_id>
```

Returns the current safe state of one session, including observations (as plain strings), completed and failed steps, diagnostic results, proposed fix, fix result, device profile, current diagnosis, and candidate causes. Visual observations are represented by a count only — raw image bytes are never stored in session state and are therefore never exposed.

Returns `404 Not Found` for an unknown session ID.

### Cancel a session

```powershell
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/troubleshoot/<session_id>/cancel
```

Transitions an active or diagnosed session to `cancelled`. No request body is required or accepted. Cancellation never invokes the LLM, RAG retrieval, a diagnostic executor, or a fix executor — it is a pure session-state transition.

```json
{
  "session_id": "session_...",
  "status": "cancelled",
  "message": "Troubleshooting session cancelled."
}
```

Terminal sessions (`resolved`, `failed`, `cancelled`) cannot be cancelled and return `409 Conflict`. An unknown session returns `404 Not Found`.

### Terminal-state reference

| Status      | Terminal | Cancellable |
| ----------- | -------- | ----------- |
| `active`    | No       | Yes         |
| `diagnosed` | No       | Yes         |
| `resolved`  | Yes      | No (409)    |
| `failed`    | Yes      | No (409)    |
| `cancelled` | Yes      | No (409)    |

### Known limitation

Sessions remain **in-memory** and are not durable across process restarts or shared across multiple workers. The list and detail endpoints reflect only the sessions present in the current running process.

## Persistent sessions & repository abstraction (Phase 14)

### Architecture

Session storage is now behind a provider-neutral `SessionRepository` abstraction. The `TroubleshootingSessionManager` delegates all persistence to a repository and retains only lifecycle business rules (terminal-state guards, step deduplication, validation, etc.). API routes and the troubleshooting agent remain completely unaware of how sessions are stored.

```
FastAPI
  ↓
TroubleshootingService
  ↓
TroubleshootingSessionManager
  ↓
SessionRepository
  ├── InMemorySessionRepository   (development / testing)
  └── SQLiteSessionRepository     (default at runtime)
        ↓
    data/techfix_sessions.db
```

### In-memory repository

`InMemorySessionRepository` is a dict-backed implementation used by default in tests and anywhere an `InMemorySessionRepository` instance is injected explicitly. All reads return deep copies so callers cannot accidentally mutate stored state through a returned reference.

### SQLite repository

`SQLiteSessionRepository` is the default at runtime. It uses Python's standard-library `sqlite3` — no ORM or new external dependency.

Full `TroubleshootingSession` state is serialised via Pydantic's `model_dump(mode="json")` and stored as a JSON column alongside denormalised `status`, `original_problem`, `created_at`, and `updated_at` columns for fast queries. Deserialisation uses `model_validate`, which correctly restores nested models, datetimes, optional fields, and list order.

Persisted fields include: observations, visual observations (structured text only — never raw image bytes), device profile, diagnostic results, proposed diagnostic ID, proposed fix, fix result, diagnosis, candidate causes, completed/failed steps, and status.

### Database location and configuration

The database is stored at `data/techfix_sessions.db` by default. The `data/` directory is already gitignored so the database is never committed. Override the path with:

```
SESSION_DATABASE_PATH=data/techfix_sessions.db
```

in your `.env` file or environment. The database file and its parent directory are created automatically on first use. Schema initialisation is idempotent (`CREATE TABLE IF NOT EXISTS`) so restarting the application never wipes existing sessions.

### Persistence across application restarts

Sessions created in one process are available after a restart:

```
POST /api/troubleshoot/start          → session created, persisted to SQLite
uvicorn process restarts
GET  /api/troubleshoot/{session_id}   → session restored from SQLite, state intact
```

All status values (`active`, `diagnosed`, `resolved`, `failed`, `cancelled`) are preserved exactly. A resolved session never becomes active again after a restart.

### Test injection

Tests inject their own `TroubleshooterSessionManager` via FastAPI's dependency override system. The manager defaults to `InMemorySessionRepository` when no repository argument is supplied, so existing tests continue to work without any changes. SQLite-specific tests use `pytest`'s `tmp_path` fixture for full isolation — the production `data/techfix_sessions.db` is never touched during the test suite.

```python
# In tests — in-memory, isolated
manager = TroubleshooterSessionManager()                               # InMemory default
manager = TroubleshooterSessionManager(InMemorySessionRepository())   # explicit

# In tests — SQLite with isolation
manager = TroubleshooterSessionManager(SQLiteSessionRepository(tmp_path / "test.db"))
```

### Security boundary

Persistence is passive storage only. Restoring a session never triggers an LLM call, RAG retrieval, diagnostic execution, fix execution, or OS command. The existing authorization flow is fully preserved:

- A restored `proposed_diagnostic_id` still requires the client to supply the matching ID before `DiagnosticExecutor` runs.
- A restored `proposed_fix` still requires explicit user confirmation before `FixExecutor` runs.
- Raw image bytes, callable objects, API keys, shell commands, and executable paths are never present in `TroubleshootingSession` and therefore cannot appear in stored JSON.

Run the persistence tests with:

```powershell
pytest tests/test_phase14_session_persistence.py -v
```

### Known limitations

SQLite is a **local, single-file persistence layer** suitable for development and single-process deployments. It is not yet a distributed production session store. Specifically:

- Sessions are not shared across multiple Uvicorn workers (multi-worker deployments require an external store such as Redis or a shared database).
- Session ownership was not enforced by authentication — Phase 16 adds an authentication boundary.
- No automatic session expiry or cleanup is implemented.
- SQLite WAL mode is enabled for improved single-host concurrency but provides no distributed locking.

## Session lifecycle, ownership & pagination (Phase 15)

Phase 15 adds session ownership, lifecycle timestamps, deterministic pagination, and lazy session expiry. Together, these enable multi-tenant troubleshooting workflows and safe session reaping without sacrificing local debugging simplicity.

### Session ownership

Each `TroubleshootingSession` has an optional `owner_id: str | None` field. When provided, it persists through SQLite and enables ownership-based access control.

**Creating a session with owner:**

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/troubleshoot/start `
  -ContentType "application/json" `
  -Body '{"problem":"My WiFi is not working","owner_id":"user_123"}'
```

**Creating a legacy session (backward compatibility):**

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/troubleshoot/start `
  -ContentType "application/json" `
  -Body '{"problem":"My WiFi is not working"}'
```

Sessions with `owner_id=None` remain fully compatible. The manager enforces ownership at the business-logic layer: if a session has an explicit owner, only that owner may read or mutate it. Unknown or unowned sessions still return `404 Not Found`.

Ownership is **not** cryptographic authentication — it is a logical partition key for the troubleshooting agent and API.

### Lifecycle timestamps

Each session tracks two immutable lifecycle dates:

- **`created_at`** — set once when the session is created, never modified.
- **`updated_at`** — changes whenever the session is mutated (observations, diagnostics, fixes, status transitions), but not when read.

```json
{
  "session_id": "session_...",
  "owner_id": "user_123",
  "created_at": "2025-01-15T14:30:00Z",
  "updated_at": "2025-01-15T14:35:42Z",
  "status": "active",
  ...
}
```

These timestamps enable session sorting, expiry, and audit trails. Reading a session detail or listing sessions does not modify `updated_at`.

### Deterministic pagination

`GET /api/troubleshoot/` now supports structured pagination:

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/troubleshoot/?owner_id=user_123&limit=10&offset=0"
```

**Query parameters:**

- `owner_id` (optional) — filter to sessions owned by this user; if omitted, all sessions are listed.
- `limit` (optional, default `50`, range `1–100`) — number of sessions per page.
- `offset` (optional, default `0`, range `≥ 0`) — number of sessions to skip.

**Response:**

```json
{
  "items": [
    {
      "session_id": "session_...",
      "status": "active",
      "original_problem": "My Wi-Fi is not working",
      "owner_id": "user_123",
      "created_at": "2025-01-15T14:30:00Z",
      "updated_at": "2025-01-15T14:35:42Z",
      "observation_count": 2,
      "diagnostic_result_count": 1,
      "visual_observation_count": 1
    }
  ],
  "limit": 10,
  "offset": 0,
  "total": 47,
  "has_more": true
}
```

**Deterministic ordering:**

Results are ordered by `updated_at` (descending), then `session_id` (descending) for tie-breaking. This ensures consistent pagination across queries.

**Range validation:**

- If `limit` < 1 or > 100, it is clamped to the valid range.
- If `offset` < 0, it is treated as `0`.
- If `offset` >= `total`, `items` is an empty list and `has_more` is `false`.

**Backward compatibility:**

Existing code that calls `GET /api/troubleshoot/` without pagination parameters receives the first 50 sessions in deterministic order. The old `{"sessions": [...]}` response format has been replaced with `{"items": [...], "limit": ..., "offset": ..., "total": ..., "has_more": ...}`. Legacy consumers must update their parsing.

### Session expiry (lazy, opt-in)

By default, sessions are **not** expired automatically. To enable lazy expiry, set `SESSION_EXPIRY_MINUTES` in your `.env`:

```
SESSION_EXPIRY_MINUTES=60
```

With expiry enabled, sessions older than this duration transition to `failed` status on the next access. Expiry is **lazy** — there is no background job; checking only happens when a client attempts to read or mutate a session.

**Expiry rules:**

- Only `active` and `diagnosed` sessions can expire. Terminal sessions (`resolved`, `failed`, `cancelled`) never expire.
- When a session expires, its status changes to `failed` and `updated_at` is updated.
- Expiry is checked transparently — the client receives a `409 Conflict` or `410 Gone` response with a descriptive message.
- To disable expiry entirely, set `SESSION_EXPIRY_MINUTES=0` or omit it.

**Example:**

```powershell
# Create a session
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/troubleshoot/start `
  -ContentType "application/json" -Body '{"problem":"My laptop is slow"}'

# Wait longer than SESSION_EXPIRY_MINUTES...

# Next access: session has expired
Invoke-RestMethod http://127.0.0.1:8000/api/troubleshoot/<session_id>
# Returns 410 with: {"error": "Session expired", "message": "..."}
```

Expiry is suitable for public-facing or multi-user deployments where long-idle sessions should not accumulate indefinitely. Development environments can disable it (the default).

### Design decisions

**Why optional ownership?**

Existing in-memory and SQLite sessions often represent debug workflows with single or implicit users. Ownership is optional to preserve this simplicity. Sessions without an owner are treated as public and visible to all code paths — a model familiar to development and localhost testing.

**Why lazy expiry?**

Background job frameworks add complexity. Lazy expiry checks only happen on actual access, keeping the implementation simple and stateless. It scales gracefully: idle sessions consume no CPU or I/O until someone tries to touch them.

**Why deterministic pagination?**

Deterministic ordering (`updated_at DESC, session_id DESC`) ensures that repeated pagination queries return consistent results even as sessions are created or updated. This prevents skipped items or duplicates when iterating through large session lists.

**Why immutable `created_at`?**

`created_at` is a stable anchor point for session age, billing, SLA calculations, and forensics. Allowing mutations would obscure the actual creation time.

### SQLite implications

Phase 14 already persists sessions to SQLite. Phase 15 adds:

- `owner_id TEXT` column (nullable, for legacy sessions).
- `created_at TEXT` and `updated_at TEXT` columns (ISO 8601, indexed for fast pagination queries).
- Deterministic pagination query on `updated_at DESC, session_id DESC`.

All new columns are created automatically by the schema initialisation (`CREATE TABLE IF NOT EXISTS`). Existing databases are upgraded lazily as sessions are modified.

### Testing

Run the Phase 15 test suite:

```powershell
pytest tests/test_phase15_session_lifecycle.py -v
```

This suite contains 45+ deterministic tests covering:

- Ownership enforcement and filtering.
- Owner persistence through SQLite.
- Legacy `owner_id=None` backward compatibility.
- Pagination with limit, offset, total, `has_more`.
- Deterministic ordering.
- Timestamp immutability and mutation behavior.
- Session expiry (active → failed, terminal sessions preserved, disabled mode).
- API integration (start with `owner_id`, list with `owner_id`/`limit`/`offset`).

Run the entire suite (including all phases) to verify 0 regressions:

```powershell
pytest --tb=short -q
```

### Known limitations

Session ownership remains a **logical partition**, not cryptographic authentication. Clients are responsible for validating that callers may access a given owner. No built-in role-based access control or API authentication is implemented in Phase 15.

Multi-process deployments (multiple Uvicorn workers) do not share ownership or expiry logic. Each worker operates independently, and only SQLite's WAL mode provides limited cross-worker visibility. Distributed session stores (Redis, Memcached, or dedicated session services) are outside Phase 15's scope.

Session ownership and expiry apply only to the troubleshooting domain. Chat sessions, media analysis sessions, or other future session types are not part of Phase 15.

## Authentication and session ownership enforcement (Phase 16)

> ⚠️ **Development authentication is NOT production authentication.**
> The `development` provider trusts a plain HTTP header and is suitable only
> for local workflows and automated tests. Replace it with a real provider
> before any public deployment.

Phase 16 closes the Phase 15 gap: session ownership is now enforced by an
authenticated caller identity, not by a client-supplied `owner_id` value.

### Architecture

```
Request
  ↓
get_authenticated_principal (FastAPI dependency)
  ↓
AuthenticationProvider.authenticate(request)
  ↓
AuthenticatedPrincipal(user_id)
  ↓
_owner(principal) → owner_id
  ↓
TroubleshootingService (owner_id on every call)
  ↓
TroubleshooterSessionManager (_require_owned / _require_open_owned)
  ↓
SessionRepository
```

The auth layer lives entirely at the API/service boundary. The manager and
repository are unchanged — ownership enforcement already existed there from
Phase 15. Phase 16 ensures the `owner_id` reaching the service is derived
from a verified identity, not client-provided data.

### Authentication module

```
app/services/auth/
├── __init__.py
├── models.py        — AuthenticatedPrincipal(user_id: str)
├── interfaces.py    — AuthenticationProvider protocol, error hierarchy
├── service.py       — get_authenticated_principal FastAPI dependency
└── providers/
    └── development.py — X-User-ID header provider (dev/test only)
```

**`AuthenticatedPrincipal`** is an immutable Pydantic model with a single
field: `user_id: str`. It is produced by a provider and passed through the
route → service chain as the authoritative owner identity.

**`AuthenticationProvider`** is a `runtime_checkable` Protocol. Any class
with an `authenticate(request) -> AuthenticatedPrincipal` method satisfies
it and can be registered as a provider.

**Error hierarchy:**

| Exception                 | Meaning                               | HTTP response |
| ------------------------- | ------------------------------------- | ------------- |
| `MissingCredentialsError` | No credentials in request             | 401           |
| `InvalidCredentialsError` | Credentials present but unacceptable  | 401           |
| `AuthenticationError`     | Base — catch-all for any auth failure | 401           |

### Configuration

Add to your `.env` file (or environment):

```
AUTH_ENABLED=true
AUTH_PROVIDER=development
```

| Variable        | Default       | Description                       |
| --------------- | ------------- | --------------------------------- |
| `AUTH_ENABLED`  | `false`       | Enable authentication enforcement |
| `AUTH_PROVIDER` | `development` | Active provider name              |

When `AUTH_ENABLED=false` (the default) all endpoints behave exactly as in
Phase 15 — no header is required and `owner_id` is `None` on all sessions.

### Development authentication provider

The `development` provider reads the `X-User-ID` request header:

```powershell
# Start a session as alice
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/troubleshoot/start `
  -ContentType "application/json" `
  -Headers @{"X-User-ID"="alice"} `
  -Body '{"problem":"My Wi-Fi is not working"}'
```

**Behavior:**

| Condition                      | Result                                     |
| ------------------------------ | ------------------------------------------ |
| `X-User-ID: alice`             | `AuthenticatedPrincipal(user_id="alice")`  |
| Header absent                  | `MissingCredentialsError` → HTTP 401       |
| Header blank / whitespace-only | `InvalidCredentialsError` → HTTP 401       |
| Surrounding whitespace         | Trimmed; `"  alice  "` → `user_id="alice"` |

The provider **never** reads `owner_id` from the request body. It **never**
executes commands, calls the LLM, or reads session state.

### Session ownership enforcement

Every troubleshooting endpoint now enforces ownership:

```
POST /api/troubleshoot/start          → owner = authenticated user_id
GET  /api/troubleshoot/               → only own sessions returned
GET  /api/troubleshoot/{id}           → 404 if session not owned by caller
POST /api/troubleshoot/{id}/respond   → 404 if not owner
POST /api/troubleshoot/{id}/cancel    → 404 if not owner
POST /api/troubleshoot/{id}/diagnostic→ 404 if not owner
POST /api/troubleshoot/{id}/fix/approve→ 404 if not owner
POST /api/troubleshoot/{id}/image     → 404 if not owner
POST /api/troubleshoot/{id}/device    → 404 if not owner
```

**`owner_id` removed from request body.** `TroubleshootStartRequest` no
longer has an `owner_id` field. The authenticated principal's `user_id` is
the sole owner — clients cannot spoof it.

### 401 vs 404 semantics

| Situation                       | Response                               |
| ------------------------------- | -------------------------------------- |
| No credentials                  | **401** — client must authenticate     |
| Blank credentials               | **401** — client must authenticate     |
| Wrong provider configured       | **500** — operator configuration error |
| Session exists, different owner | **404** — existence not disclosed      |
| Session does not exist          | **404** — same as above                |

Returning 404 (not 403) for cross-user access prevents resource enumeration:
callers cannot determine whether a session exists but belongs to another owner.

### Legacy `owner_id=None` sessions

Sessions created before Phase 16 (or while `AUTH_ENABLED=false`) have
`owner_id=None`.

| Auth state           | Behavior                                                             |
| -------------------- | -------------------------------------------------------------------- |
| `AUTH_ENABLED=false` | All sessions accessible, `owner_id` stays `None`                     |
| `AUTH_ENABLED=true`  | Authenticated users **cannot** access `owner_id=None` sessions (404) |

Legacy sessions are not silently reassigned to any authenticated user. They
remain accessible only in unauthenticated mode (development / legacy tools).
To migrate a legacy session, update its `owner_id` directly in the database
or recreate it through the authenticated API.

### Example: multi-user session isolation

```powershell
# Alice creates a session
$alice = Invoke-RestMethod -Method Post `
  -Uri http://127.0.0.1:8000/api/troubleshoot/start `
  -ContentType "application/json" `
  -Headers @{"X-User-ID"="alice"} `
  -Body '{"problem":"Slow laptop"}'

# Bob cannot read Alice's session
Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/troubleshoot/$($alice.session_id)" `
  -Headers @{"X-User-ID"="bob"}
# → 404 Not Found

# Alice can read her own session
Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/troubleshoot/$($alice.session_id)" `
  -Headers @{"X-User-ID"="alice"}
# → 200 OK with session detail

# Alice's listing shows only her sessions
Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/troubleshoot/" `
  -Headers @{"X-User-ID"="alice"}
# → { "items": [...], "total": 1, ... }
```

### Execution security chain (unchanged)

Authentication is an **additional** authorization boundary. It does not
bypass or shortcut the existing execution security chain:

```
Authenticated ownership check
  ↓
Agent proposes registered ID only
  ↓
Registry validation
  ↓
Session proposal match
  ↓
Executor
  ↓
Verification
```

The LLM still has no command execution capability. The `AuthenticatedPrincipal`
model has no `execute`, `run`, or diagnostic/fix invocation methods.

### Adding a production provider

To replace the development provider:

1. Create a class in `app/services/auth/providers/` with an
   `authenticate(request: Request) -> AuthenticatedPrincipal` method.
2. Register it in `_PROVIDER_REGISTRY` in `app/services/auth/service.py`:
   ```python
   _PROVIDER_REGISTRY["mycompany"] = MyCompanyAuthProvider()
   ```
3. Set `AUTH_PROVIDER=mycompany` in the environment.

No changes to routes, service, manager, or repository are required.

### Testing

Run the Phase 16 test suite:

```powershell
pytest tests/test_phase16_authentication.py -v
```

The suite contains **74 deterministic tests** across 13 sections:

1. `AuthenticatedPrincipal` model validation (immutability, blank rejection)
2. `DevelopmentAuthProvider` unit tests (header, missing, blank, trim)
3. Config flag reading (`AUTH_ENABLED`, `AUTH_PROVIDER`)
4. Auth disabled — backward-compatible mode (no header required)
5. Auth enabled — 401 on all 9 endpoints when header is missing/blank
6. Valid authentication succeeds (all 9 endpoints)
7. Cross-user protection — 404 for all 9 endpoints when wrong owner
8. Unauthorized access does not invoke LLM, DiagnosticExecutor, or FixExecutor
9. Session listing returns only authenticated user's sessions
10. Pagination works with ownership filtering
11. SQLite persistence — ownership survives process restart
12. Legacy `owner_id=None` — deterministic access behavior
13. Execution security boundary — provider/principal have no executor methods

Run the complete suite (all phases) to verify 0 regressions:

```powershell
pytest --tb=short -q
```

### Known limitations

**Development provider is not production-grade.** `X-User-ID` is a plain
header. Any client that knows the header name can claim any `user_id`. Use
it only for local development and automated testing.

**No role-based access control.** Phase 16 provides identity and ownership
only. All authenticated users have identical capabilities on their own
sessions. RBAC is outside this phase's scope.

**No token validation or signing.** The development provider performs no
cryptographic verification. A production provider should validate signed
tokens (JWT, HMAC, etc.) or delegate to an identity service.

**Multi-process deployments.** Each Uvicorn worker enforces ownership
independently. No cross-worker session coordination exists. A distributed
session store (Redis, dedicated service) is still outside scope.

**Chat and media endpoints are not protected.** Phase 16 authentication
applies only to troubleshooting session endpoints
(`/api/troubleshoot/*`). `/api/chat` and `/api/media` have no auth yet.

## Unified authentication across all API surfaces (Phase 17)

Phase 17 extends the Phase 16 authentication mechanism to cover every
remaining API surface. All three route groups — troubleshooting, chat, and
media — now share a single authentication dependency and a single
configuration gate.

### Protected endpoints after Phase 17

| Endpoint                                  | Auth from phase  |
| ----------------------------------------- | ---------------- |
| `POST /api/troubleshoot/start`            | Phase 16         |
| `GET  /api/troubleshoot/`                 | Phase 16         |
| `GET  /api/troubleshoot/{id}`             | Phase 16         |
| `POST /api/troubleshoot/{id}/respond`     | Phase 16         |
| `POST /api/troubleshoot/{id}/cancel`      | Phase 16         |
| `POST /api/troubleshoot/{id}/diagnostic`  | Phase 16         |
| `POST /api/troubleshoot/{id}/fix/approve` | Phase 16         |
| `POST /api/troubleshoot/{id}/image`       | Phase 16         |
| `POST /api/troubleshoot/{id}/device`      | Phase 16         |
| `POST /api/chat`                          | **Phase 17**     |
| `POST /api/media/image/analyze`           | **Phase 17**     |
| `GET  /`                                  | Public (no auth) |
| `GET  /api/health`                        | Public (no auth) |

Root and health endpoints remain intentionally public — load balancers and
monitoring tools must reach them without credentials.

### Unified authentication dependency

A single FastAPI dependency is shared by all protected routes:

```python
from app.services.auth.service import get_authenticated_principal
```

There is no separate `ChatAuthProvider` or `MediaAuthProvider`. All routes
use the same `AUTH_ENABLED` flag, the same `AUTH_PROVIDER` registry, and the
same `AuthenticatedPrincipal` model introduced in Phase 16.

### Configuration

```
AUTH_ENABLED=false        # default — all endpoints work without any header
AUTH_PROVIDER=development # active provider (development = X-User-ID header)
```

No new configuration variables were added in Phase 17.

### Chat authentication

```powershell
# Auth disabled (default) — no header required
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/chat `
  -ContentType "application/json" `
  -Body '{"message":"My Wi-Fi is not working"}'

# Auth enabled — X-User-ID required
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/chat `
  -ContentType "application/json" `
  -Headers @{"X-User-ID"="alice"} `
  -Body '{"message":"My Wi-Fi is not working"}'
```

| Condition                                         | Result                              |
| ------------------------------------------------- | ----------------------------------- |
| `AUTH_ENABLED=false`                              | Request succeeds without any header |
| `AUTH_ENABLED=true`, header present and non-blank | 200 OK                              |
| `AUTH_ENABLED=true`, header missing               | 401 Unauthorized                    |
| `AUTH_ENABLED=true`, header blank/whitespace      | 401 Unauthorized                    |

### Media authentication

```powershell
# Auth disabled (default)
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/media/image/analyze `
  -ContentType "multipart/form-data" `
  -InFile screenshot.png

# Auth enabled
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/media/image/analyze `
  -Headers @{"X-User-ID"="alice"} `
  -ContentType "multipart/form-data" `
  -InFile screenshot.png
```

Same 401 behavior as chat when `AUTH_ENABLED=true` and credentials are
missing or blank.

### Authentication happens before processing

For both chat and media, the `get_authenticated_principal` dependency is
resolved by FastAPI **before** the handler body executes. An authentication
failure returns HTTP 401 without invoking:

- `Retriever.retrieve()` or embedding generation
- `ChatService.respond()` or the LLM/Ollama provider
- `ImageAnalysisService.analyze()` or the vision/Ollama provider

This is enforced by the FastAPI dependency injection model (not by conditional
logic inside the handler) and is verified by dedicated tests.

### Chat and media have no ownership model

Chat and image analysis are **stateless** request/response operations — they
produce no persistent user-owned state. Authentication here establishes
caller identity for access control only. `AuthenticatedPrincipal.user_id`
is not forwarded to the orchestrator or analyzer and is not stored anywhere.

This is a deliberate design decision. Adding an ownership model to stateless
endpoints would create unnecessary complexity without a concrete architectural
benefit. If future phases introduce chat history or media archives, ownership
can be added at that point.

### OpenAPI improvement

`POST /api/media/image/analyze` now declares `response_model=ImageAnalysisResult`,
which was previously missing. The response shape is now correctly reflected
in the OpenAPI documentation at `GET /docs`.

### Testing

Run the Phase 17 test suite:

```powershell
pytest tests/test_phase17_chat_media_auth.py -v
```

The suite contains **38 deterministic tests** across five sections:

1. Chat — auth disabled (backward compatibility, existing validation, error codes)
2. Chat — auth enabled (401 on all credential failures, no LLM/retriever call)
3. Media — auth disabled (backward compatibility, MIME/size/empty validation)
4. Media — auth enabled (401 on all credential failures, no analyzer call)
5. Cross-surface (single dependency, no duplication, security regression)

Run the complete suite to verify 0 regressions:

```powershell
pytest --tb=short -q
```

Historical Phase 17 test count; run the complete suite for the current result.

### Known limitations

Chat and media authentication uses the same `DevelopmentAuthProvider` as
troubleshooting endpoints. The `X-User-ID` header is not production-grade —
see the Phase 16 Known limitations section. A production-ready provider is
planned for Phase 18.

Rate limiting and abuse protection (to prevent unauthenticated or
authenticated callers from triggering excessive LLM/vision API costs) are also
planned for Phase 18 and are not yet implemented.

## Production hardening (Phase 18)

Phase 18 adds two production-readiness capabilities to the authentication and API boundary:

1. **HMAC API-key authentication provider** — a production-capable alternative to the development `X-User-ID` provider.
2. **Per-principal rate limiting** — configurable abuse protection on the LLM-touching endpoints (`/api/chat` and `/api/media/image/analyze`).

Both are additive and backward-compatible. The default configuration (`AUTH_ENABLED=false`, `RATE_LIMIT_ENABLED=false`) is identical to Phase 17 behaviour.

---

### HMAC API-key authentication provider

> ⚠️ The `development` provider (`X-User-ID` header) is still available and remains the default for local development. The HMAC provider is the production-capable replacement.

#### How it works

The client supplies an `Authorization` header:

```
Authorization: ApiKey <key_id>:<hmac_hex>
```

where `<hmac_hex>` is the lowercase hex-encoded HMAC-SHA256 of the **signing message** computed with the pre-shared secret for `<key_id>`.

**Signing message format:**

```
<METHOD>:<path>:<utc_minute>
```

| Field        | Description                                                   |
| ------------ | ------------------------------------------------------------- |
| `METHOD`     | Uppercase HTTP method (e.g. `POST`)                           |
| `path`       | URL path without query string (e.g. `/api/chat`)              |
| `utc_minute` | Current UTC time truncated to the minute (`YYYY-MM-DDTHH:MM`) |

The `utc_minute` field provides a **~2-minute validity window**: the server accepts signatures from the current UTC minute or the previous minute, tolerating small clock skew between client and server.

**Python client example:**

```python
import hashlib, hmac, datetime

secret = b"your-secret-here"
minute = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M")
msg = f"POST:/api/chat:{minute}".encode()
sig = hmac.new(secret, msg, hashlib.sha256).hexdigest()

headers = {"Authorization": f"ApiKey mykey:{sig}"}
```

Or using the built-in helper (for tests and tooling):

```python
from app.services.auth.providers.hmac_provider import compute_hmac_signature

sig = compute_hmac_signature("your-secret-here", "POST", "/api/chat")
headers = {"Authorization": f"ApiKey mykey:{sig}"}
```

#### Security properties

| Property                 | Implementation                                                                  |
| ------------------------ | ------------------------------------------------------------------------------- |
| Constant-time comparison | `hmac.compare_digest` — prevents timing attacks                                 |
| Replay protection        | Signature valid for ~2 minutes only                                             |
| No secret in responses   | `AuthenticatedPrincipal` never stores secrets                                   |
| Generic error messages   | All failures return `"Invalid credentials."` — no hint about which check failed |
| Key-to-user mapping      | Each `key_id` maps to a stable `user_id` used for ownership                     |

#### Configuration

```
AUTH_ENABLED=true
AUTH_PROVIDER=hmac
AUTH_API_KEYS=keyA:secretA:alice,keyB:secretB:bob
```

| Variable             | Description                                     |
| -------------------- | ----------------------------------------------- |
| `AUTH_PROVIDER=hmac` | Select the HMAC provider                        |
| `AUTH_API_KEYS`      | Comma-separated `key_id:secret:user_id` triples |

**Never commit real secrets.** Supply `AUTH_API_KEYS` via an environment variable, secret manager, or injected secret — never in version-controlled files.

Multiple keys are supported. Each key maps to one `user_id`, which becomes the session `owner_id` for all troubleshooting operations performed by that credential.

#### Credential rotation

Add new keys to `AUTH_API_KEYS` before removing old ones. Since keys are validated at request time (not at startup), a process restart is only required when keys are added to a running instance. With environment-variable injection this can be done with a rolling restart.

#### Error behavior

| Condition                                       | HTTP response                      |
| ----------------------------------------------- | ---------------------------------- |
| `Authorization` header missing                  | 401                                |
| Wrong scheme (e.g. `Bearer`)                    | 401                                |
| Malformed token (no `:` separator)              | 401                                |
| Unknown `key_id`                                | 401                                |
| Invalid HMAC signature                          | 401                                |
| Signature for wrong method/path                 | 401                                |
| Signature older than ~2 minutes                 | 401                                |
| `AUTH_PROVIDER=hmac` with empty `AUTH_API_KEYS` | 401 (at request time, not startup) |
| Unknown `AUTH_PROVIDER` name                    | 500 (operator config error)        |

All 401 responses return a safe, generic `"Authentication required."` body — no internal details are exposed.

---

### Rate limiting

Phase 18 adds per-principal (or per-IP) rate limiting on the two LLM-touching endpoints.

> Rate limiting is **disabled by default** (`RATE_LIMIT_ENABLED=false`). Enable it when deploying publicly to prevent LLM API cost abuse.

#### Architecture

```
Request
  ↓
Authentication dependency (401 if invalid)
  ↓
Rate-limit check (429 if exceeded)
  ↓
Handler body (LLM / vision analyzer)
```

Rate limiting happens **after** authentication and **before** any expensive LLM or vision work. A 429 response is returned without invoking the orchestrator or image analyzer.

The rate limiter is a provider-neutral abstraction:

```
RateLimiter (protocol)
  └── InMemoryRateLimiter (default — single-process)
       (future: RedisRateLimiter — distributed)
```

#### Identity strategy

| Auth state           | Rate-limit key                       |
| -------------------- | ------------------------------------ |
| `AUTH_ENABLED=true`  | `user:<principal.user_id>`           |
| `AUTH_ENABLED=false` | `ip:<remote_host>` or `ip:anonymous` |

Client-supplied values are never used as rate-limit keys.

#### Configuration

```
RATE_LIMIT_ENABLED=true
CHAT_RATE_LIMIT=60
MEDIA_RATE_LIMIT=30
RATE_LIMIT_WINDOW_SECONDS=60
```

| Variable                    | Default | Description                                          |
| --------------------------- | ------- | ---------------------------------------------------- |
| `RATE_LIMIT_ENABLED`        | `false` | Enable rate limiting on chat and media endpoints     |
| `CHAT_RATE_LIMIT`           | `60`    | Max chat requests per principal per window           |
| `MEDIA_RATE_LIMIT`          | `30`    | Max image analysis requests per principal per window |
| `RATE_LIMIT_WINDOW_SECONDS` | `60`    | Window duration in seconds                           |

Set `CHAT_RATE_LIMIT=0` or `MEDIA_RATE_LIMIT=0` to disable limiting for that endpoint independently.

#### HTTP 429 behavior

When a limit is exceeded:

```http
HTTP/1.1 429 Too Many Requests
Retry-After: 42

{"detail": "Rate limit exceeded. Please wait before retrying."}
```

The `Retry-After` header gives the approximate number of seconds until the current window expires. The response body never exposes internal counter values, rate-limit keys, or user identity.

#### Current limitations

The `InMemoryRateLimiter` is process-local. It does not share state across multiple Uvicorn workers or processes. For multi-worker deployments, replace it with a `RedisRateLimiter` implementation satisfying the same `RateLimiter` protocol — no route code changes are required.

---

### Combined configuration example (production)

```
AUTH_ENABLED=true
AUTH_PROVIDER=hmac
AUTH_API_KEYS=keyA:your-secret-here:alice

RATE_LIMIT_ENABLED=true
CHAT_RATE_LIMIT=60
MEDIA_RATE_LIMIT=30
RATE_LIMIT_WINDOW_SECONDS=60
```

For local development (no changes needed from Phase 17):

```
AUTH_ENABLED=false
RATE_LIMIT_ENABLED=false
```

---

### Testing

Run the Phase 18 test suite:

```powershell
pytest tests/test_phase18_production_hardening.py -v
```

The suite contains **74 deterministic tests** across six sections:

| Section                     | Tests | Coverage                                                                                              |
| --------------------------- | ----- | ----------------------------------------------------------------------------------------------------- |
| A. HmacApiKeyProvider unit  | 22    | Valid/invalid credentials, tampered HMAC, clock skew, constant-time comparison, secret non-disclosure |
| B. Configuration            | 11    | Defaults, env overrides, provider selection, invalid provider → 500                                   |
| C. API integration (HMAC)   | 13    | 200 on valid, 401 on missing/invalid, wrong path rejection, no LLM/analyzer call on 401               |
| D. InMemoryRateLimiter unit | 12    | Below limit, at limit, exceed limit, independent keys/endpoints, reset, thread safety                 |
| E. Rate limiting API        | 13    | 200 below limit, 429 on exceed, Retry-After header, no LLM/analyzer call on 429, independent limits   |
| F. Security invariants      | 7     | Provider/limiter/principal have no execution methods, 401/429 never expose secrets                    |

Run the complete suite to verify 0 regressions:

```powershell
pytest --tb=short -q
```

Historical Phase 18 test count; run the complete suite for the current result.

---

### Known limitations

- `InMemoryRateLimiter` is process-local — does not work across multiple Uvicorn workers.
- HMAC uses a coarse minute-level signing window. For sub-minute replay protection, a nonce/jti mechanism would be needed.
- No key revocation beyond removing entries from `AUTH_API_KEYS` and restarting.
- No RBAC — all authenticated principals have identical capabilities on their own sessions.
- Rate limiting applies only to `/api/chat` and `/api/media/image/analyze`. Troubleshooting endpoints are not rate-limited yet.
- No structured request logging or observability (planned for Phase 19).

## Reliability, observability & screen sharing (Phase 19)

Phase 19 adds four operational capabilities and one major product feature:

1. **Structured request logging** — every HTTP request emits a JSON-compatible log record.
2. **Startup configuration validation** — misconfigured environments fail fast before the first request.
3. **Consistent API error responses** — all error paths return a uniform `{"error": ..., "detail": ...}` body.
4. **Rate limiting on troubleshooting endpoints** — LLM-touching operations are now subject to the same per-principal limiter as chat and media.
5. **Authenticated WebSocket screen sharing** — real-time screen frames feed directly into troubleshooting sessions as structured visual evidence.

---

### A. Structured request logging

Every HTTP request (including 4xx and 5xx) produces one log record through the `techfix.access` logger:

```json
{
  "event": "http_request",
  "request_id": "req_3f9a1b2c4d5e6f7a",
  "method": "POST",
  "path": "/api/chat",
  "status_code": 200,
  "duration_ms": 142,
  "user_id": "alice"
}
```

`user_id` is included only when the auth dependency has stored it in `request.state`; it is never read from raw request headers. `request_id` is a fresh cryptographically random `req_<16-hex>` value per request, also returned in the `X-Request-ID` response header.

**Sensitive-data policy** — the following are never logged:

- `Authorization` header values (API keys, HMAC signatures)
- `X-User-ID` header values
- Request or response bodies
- Uploaded image bytes
- LLM provider secrets or HMAC secrets
- Stack traces

---

### B. Startup configuration validation

`validate_settings()` runs during the FastAPI lifespan (before any request is served) and checks:

| Check              | Condition                                                            |
| ------------------ | -------------------------------------------------------------------- |
| Auth provider name | `AUTH_PROVIDER` must be `development` or `hmac`                      |
| HMAC keys present  | `AUTH_ENABLED=true` + `AUTH_PROVIDER=hmac` requires `AUTH_API_KEYS`  |
| Rate limits        | `CHAT_RATE_LIMIT`, `MEDIA_RATE_LIMIT`, `TROUBLESHOOT_RATE_LIMIT` ≥ 0 |
| Rate window        | `RATE_LIMIT_WINDOW_SECONDS` > 0                                      |
| Image size         | `MAX_IMAGE_UPLOAD_SIZE` > 0                                          |
| Image types        | `SUPPORTED_IMAGE_TYPES` must have at least one entry                 |
| Session DB path    | Parent directory of `SESSION_DATABASE_PATH` must exist               |
| Screen frame size  | `SCREEN_FRAME_MAX_SIZE` > 0                                          |
| Frame rate         | `SCREEN_FRAME_RATE` > 0                                              |
| Frame window       | `SCREEN_FRAME_WINDOW_SECONDS` > 0                                    |

On failure, all problems are logged at ERROR level and a `ConfigurationError` is raised — the server does not start. Error messages never contain secret values.

`OLLAMA_BASE_URL` is **not** validated at startup (checked lazily on first LLM call) so development and test environments remain usable without a running Ollama instance.

---

### C. Consistent API error responses

All TechFix error responses now share one safe shape:

```json
{
  "error": "<category>",
  "detail": "<safe human-readable message>"
}
```

| HTTP status | `error` category                                           |
| ----------- | ---------------------------------------------------------- |
| 400         | `validation_error`                                         |
| 401         | `authentication_error`                                     |
| 403         | `authorization_error`                                      |
| 404         | `not_found`                                                |
| 409         | `conflict`                                                 |
| 413         | `validation_error`                                         |
| 422         | `validation_error` with `detail` as a list of field errors |
| 429         | `rate_limit_exceeded`                                      |
| 502         | `provider_error`                                           |
| 503         | `provider_error`                                           |
| 500         | `internal_error`                                           |

No stack traces, Python exception types, API keys, HMAC values, or filesystem paths are ever included in error responses. The `Retry-After` header is preserved on 429 responses.

---

### D. Rate limiting — troubleshooting endpoints

Phase 18 already limits `/api/chat` and `/api/media/image/analyze`. Phase 19 extends rate limiting to the LLM-touching troubleshooting operations:

| Endpoint                                  | Rate-limited        |
| ----------------------------------------- | ------------------- |
| `POST /api/troubleshoot/start`            | ✅                  |
| `POST /api/troubleshoot/{id}/respond`     | ✅                  |
| `POST /api/troubleshoot/{id}/diagnostic`  | ✅                  |
| `POST /api/troubleshoot/{id}/image`       | ✅                  |
| `POST /api/troubleshoot/{id}/fix/approve` | ✅                  |
| `GET  /api/troubleshoot/`                 | ❌ (read-only)      |
| `GET  /api/troubleshoot/{id}`             | ❌ (read-only)      |
| `POST /api/troubleshoot/{id}/cancel`      | ❌ (cheap mutation) |
| `POST /api/troubleshoot/{id}/device`      | ❌ (no LLM)         |

**Configuration:**

```
TROUBLESHOOT_RATE_LIMIT=120    # requests per window per principal (0 = disabled)
RATE_LIMIT_WINDOW_SECONDS=60   # shared window duration
RATE_LIMIT_ENABLED=true        # master switch
```

Rate-limit enforcement follows the same `authentication → ownership → rate-limit → expensive operation` ordering. A 429 response is returned before the LLM, diagnostic executor, or fix executor is called.

---

### E. Enhanced screen sharing (WebSocket)

Real-time screen sharing feeds individual frames into a troubleshooting session as structured visual evidence, using the existing `ImageAnalysisService` / `MediaAnalyzer` pipeline.

#### Endpoint

```
WS /api/troubleshoot/{session_id}/stream
```

#### Protocol

**Client → Server:** binary message containing one screen frame (JPEG, PNG, or WebP).

**Server → Client:** JSON text message with one of two shapes:

Success:

```json
{
  "type": "analysis",
  "status": "success",
  "observation": {
    "observations": ["Wi-Fi icon shows limited connectivity"],
    "visible_text": ["Connected, No Internet"],
    "error_messages": [],
    "device_clues": [],
    "ui_elements": ["system tray"],
    "findings": ["Possible DNS issue"]
  },
  "next_step": null
}
```

Error (recoverable — connection stays open):

```json
{
  "type": "error",
  "error": "invalid_frame",
  "detail": "Frame exceeds maximum size of 2097152 bytes."
}
```

#### Authentication

WebSocket connections use the same `AUTH_ENABLED` / `AUTH_PROVIDER` configuration as HTTP routes. When `AUTH_ENABLED=true`, the upgrade request must carry valid credentials (`X-User-ID` for the development provider, `Authorization: ApiKey ...` for the HMAC provider). Missing or invalid credentials close the connection with WebSocket close code `1008` before the connection is accepted.

#### Ownership

The authenticated user must own the target session (`session.owner_id == principal.user_id`). Cross-user access returns an error message and closes the connection. Unknown and terminal sessions are rejected after accepting (so an error message can be sent first).

#### Frame validation and throttling

Every frame is validated before analysis:

| Check                                                            | Outcome on failure                   |
| ---------------------------------------------------------------- | ------------------------------------ |
| Magic-byte MIME detection (JPEG/PNG/WebP)                        | Error message, connection stays open |
| Frame size > `SCREEN_FRAME_MAX_SIZE`                             | Error message, connection stays open |
| Frame rate > `SCREEN_FRAME_RATE` / `SCREEN_FRAME_WINDOW_SECONDS` | Error message, connection stays open |

Client-supplied MIME types are never trusted — format is determined from magic bytes only.

**Configuration:**

```
SCREEN_STREAM_ENABLED=true         # enable/disable the endpoint entirely
SCREEN_FRAME_MAX_SIZE=2097152      # max bytes per frame (default 2 MiB)
SCREEN_FRAME_RATE=2                # max frames processed per window per principal
SCREEN_FRAME_WINDOW_SECONDS=1      # window duration for frame throttling
```

#### What is stored

Only structured `VisualObservation` objects (text fields) enter the session. Raw frame bytes are deleted immediately after analysis. No screenshots, no files, no video are ever stored.

#### Security invariants preserved

- Raw frame bytes discarded after analysis — never in session state, logs, or filesystem
- No OS commands, diagnostics, or fix execution from the stream path
- Vision analysis is evidence only — the agent is not invoked per frame
- The existing chain (agent → registry → proposal → executor → verification) remains intact
- Terminal sessions reject new connections
- `SCREEN_STREAM_ENABLED=false` disables the endpoint entirely

#### Example usage (Python client)

```python
import websockets, asyncio

async def stream_frames():
    uri = "ws://127.0.0.1:8000/api/troubleshoot/<session_id>/stream"
    headers = {"X-User-ID": "alice"}  # when AUTH_ENABLED=true
    async with websockets.connect(uri, additional_headers=headers) as ws:
        with open("screenshot.png", "rb") as f:
            frame = f.read()
        await ws.send(frame)
        result = await ws.recv()
        print(result)

asyncio.run(stream_frames())
```

---

### Configuration reference (Phase 19 additions)

| Variable                      | Default   | Description                                               |
| ----------------------------- | --------- | --------------------------------------------------------- |
| `TROUBLESHOOT_RATE_LIMIT`     | `120`     | Max troubleshooting LLM requests per principal per window |
| `SCREEN_STREAM_ENABLED`       | `true`    | Enable/disable the WebSocket screen-sharing endpoint      |
| `SCREEN_FRAME_MAX_SIZE`       | `2097152` | Maximum frame size in bytes (2 MiB)                       |
| `SCREEN_FRAME_RATE`           | `2`       | Max frames processed per principal per window             |
| `SCREEN_FRAME_WINDOW_SECONDS` | `1`       | Window duration for frame throttling (seconds)            |

---

### Testing

Run the Phase 19 test suite:

```powershell
pytest tests/test_phase19_reliability_screen_stream.py -v
```

The suite contains **78 deterministic tests** across six sections:

| Section                            | Tests | Coverage                                                                |
| ---------------------------------- | ----- | ----------------------------------------------------------------------- |
| A. Structured request logging      | 13    | Request ID, method/path/status/duration logged, secrets never logged    |
| B. Config validation               | 20    | All 10 validation checks, valid config passes, error messages safe      |
| C. Consistent error responses      | 9     | All status codes, no tracebacks, no secrets, 422 structure              |
| D. Screen sharing WebSocket        | 26    | Auth, ownership, frame formats, throttle, security, observation storage |
| E. Rate limiting (troubleshooting) | 8     | Start/respond limits, 429 before LLM, read-only not limited             |
| F. MIME detection unit             | 7     | JPEG/PNG/WebP/GIF/empty/truncated                                       |

Run the complete suite to verify 0 regressions:

```powershell
pytest --tb=short -q
```

The current regression suite is reported by pytest; historical phase counts are retained only as context.

---

### Known limitations

- Screen sharing state is process-local (no multi-worker coordination for WebSocket sessions).
- The agent is not invoked per frame — the client must call the `/respond` endpoint separately to get an agent decision based on accumulated visual evidence.
- `InMemoryRateLimiter` for frame throttling does not persist across process restarts.
- WebSocket authentication uses the same providers as HTTP; a dedicated WebSocket token mechanism is not yet implemented.
- The `RequestLoggingMiddleware` uses Starlette's `BaseHTTPMiddleware` which carries a known performance overhead for streaming responses; this is acceptable for the current usage pattern.

## Phase 20 — Final Backend Completion & Production Readiness

Phase 20 is the final phase of TechFix backend development. It adds the
full-system end-to-end test, a security regression suite, production deployment
support, and confirms the backend is feature-complete for the current project
scope.

---

### Production checklist

These items must be addressed before any public deployment:

#### Authentication & secrets

- [ ] Set `AUTH_ENABLED=true` — development mode is **not** production authentication
- [ ] Set `AUTH_PROVIDER=hmac` (or a future stronger provider)
- [ ] Generate strong random secrets for `AUTH_API_KEYS` — never reuse test credentials
- [ ] Never commit `.env` to version control — use a secrets manager or injected environment
- [ ] Rotate API keys on a defined schedule (suggested: quarterly, or on any suspected compromise)
- [ ] The development provider (`X-User-ID` header) must never be used in production

#### Transport security

- [ ] Deploy behind a TLS-terminating reverse proxy (nginx, Caddy, AWS ALB, etc.)
- [ ] Never expose plain HTTP on a public network
- [ ] Configure CORS appropriately for your frontend domain (`CORS_ORIGINS`)

#### Database

- [ ] Mount a persistent volume for the SQLite database (`data/` directory)
- [ ] Back up `data/techfix_sessions.db` regularly
- [ ] Consider migrating to PostgreSQL or another production-grade database for:
  - Multi-worker deployments
  - High availability
  - Built-in replication and backup

#### Rate limiting

- [ ] Enable `RATE_LIMIT_ENABLED=true` to protect LLM-touching endpoints from abuse
- [ ] Tune `CHAT_RATE_LIMIT`, `MEDIA_RATE_LIMIT`, `TROUBLESHOOT_RATE_LIMIT` for your usage pattern
- [ ] For multi-worker deployments: replace `InMemoryRateLimiter` with a Redis-backed limiter

#### Observability

- [ ] Configure structured log aggregation (e.g. Datadog, Loki, CloudWatch)
- [ ] Monitor `techfix.access` and `techfix.errors` loggers
- [ ] Set up alerts for sustained 401/429/5xx rates

#### Configuration

- [ ] Validate all environment variables are set before starting — `AUTH_ENABLED`, `AUTH_API_KEYS`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL`
- [ ] Set `SESSION_EXPIRY_MINUTES` to a reasonable value (default 60) to prevent session accumulation

---

### Deployment

A production `Dockerfile` is included in the `backend/` directory:

The image packages `knowledge_base/` and the generated `data/rag_index.json`
so retrieval is available immediately after a clean build. The SQLite session
database is never copied into the image; mount `/app/data` for persistent
runtime sessions.

```powershell
docker build -t techfix-backend .
docker run -p 8000:8000 \
  -e AUTH_ENABLED=true \
  -e AUTH_PROVIDER=hmac \
  -e AUTH_API_KEYS=keyA:your-secret-here:alice \
  -e OLLAMA_BASE_URL=http://host.docker.internal:11434 \
  -e OLLAMA_MODEL=qwen3-vl:4b-instruct \
  -v $(pwd)/data:/app/data \
  techfix-backend
```

The container runs a single Uvicorn worker on port 8000. For production multi-worker
deployments, use a shared session database and distributed rate limiter.

---

### Full-system E2E test

`tests/test_phase20_full_e2e.py` exercises the complete TechFix troubleshooting workflow:

```
HMAC authentication
→ Start session (owner = authenticated principal)
→ Device profile collection
→ User response / observation
→ Image upload → VisualObservation stored
→ Screen sharing frame → VisualObservation stored
→ Diagnostic proposal + execution
→ Fix proposal + explicit approval
→ Verification
→ GET final session state
→ SQLite persistence: new manager reads same session from disk
→ Restart safety: restoration never executes anything
```

The test uses deterministic fakes — no real Ollama, network, OS, or filesystem
changes beyond an isolated `tmp_path` SQLite database.

Run the E2E test:

```powershell
pytest tests/test_phase20_full_e2e.py -v
```

---

### Security regression suite

`tests/test_phase20_security_regression.py` collects all security invariants from
Phases 1–19 into one file. Run it after any significant change:

```powershell
pytest tests/test_phase20_security_regression.py -v
```

Sections covered:

| Section                | Invariants                                                                                                                                        |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| A. Authentication      | Missing/blank/wrong credentials → 401; 401 never invokes LLM                                                                                      |
| B. Session ownership   | Cross-user GET/mutate → 404; `owner_id` cannot be spoofed; listing is owner-scoped                                                                |
| C. Diagnostic security | Unknown IDs rejected; unproposed diagnostics rejected; proposal consumed after use                                                                |
| D. Fix security        | Unknown fix rejected; mismatched approval rejected; no proposed fix → 409                                                                         |
| E. Vision/media        | Malformed/oversized images rejected; raw bytes not in session; no subprocess                                                                      |
| F. Screen sharing      | Auth required; cross-user blocked; bad/oversized frames → recoverable error; throttle doesn't invoke analyzer; no raw bytes stored; no subprocess |
| G. Device collection   | No passwords/tokens/keys in device profile; no subprocess in collector                                                                            |
| H. LLM/RAG boundary    | Unknown LLM-proposed diagnostic/fix rejected; RAG is read-only; no exec/eval                                                                      |
| I. Failure safety      | Failed diagnostic/fix/vision never resolves session; failures return safe errors                                                                  |
| J. Rate limiting       | 429 before LLM; safe 429 body; Retry-After present                                                                                                |
| K. Error safety        | No tracebacks; no secrets; every error has `error` field                                                                                          |

---

### Known limitations

The following limitations remain in Phase 20 and should be addressed for
full production deployment:

**Authentication**

- `DevelopmentAuthProvider` (`X-User-ID`) is not production-grade — any client can claim any identity
- No RBAC — all authenticated principals have identical capabilities on their own sessions
- No token expiry or revocation (HMAC signatures expire after ~2 minutes)
- No built-in user registration or identity management

**Persistence & scalability**

- SQLite is suitable for development and single-process pilots, not for distributed production
- `InMemoryRateLimiter` is process-local — multi-worker deployments share no rate state
- No connection pooling for SQLite

**Screen sharing**

- Analysis is frame-by-frame (not continuous); the agent is not invoked per frame
- No WebSocket-native token mechanism; credentials must be in the HTTP upgrade headers
- `BaseHTTPMiddleware` logging has minor streaming overhead

**Observability**

- No structured distributed tracing (Phase 20 adds basic per-request logging only)
- No metrics endpoint (Prometheus/OpenTelemetry)
- No health-check details beyond "healthy" status

**Testing**

- No load/concurrency tests
- No chaos engineering scenarios

---

### Running the full test suite

```powershell
pytest --tb=short -q
```

Expected final result:

```text
The complete suite currently passes with 632 tests (verify with `pytest -q`).
```

Breakdown:

| Phase test file                     | Tests                        |
| ----------------------------------- | ---------------------------- |
| Phases 1–11 baseline                | 257                          |
| Phase 12b/12c RAG                   | 36                           |
| Phase 13 session API                | 29                           |
| Phase 14 persistence                | 15                           |
| Phase 15 lifecycle                  | 45                           |
| Phase 16 authentication             | 74                           |
| Phase 17 chat/media auth            | 38                           |
| Phase 18 production hardening       | 74                           |
| Phase 19 reliability/screen sharing | 78                           |
| Phase 20 E2E + security regression  | 66 (current collection)      |
| **Total**                           | **632 (current collection)** |

## Nearby computer repair shops

The troubleshooting workspace offers repair-shop help after a fix fails execution or verification, or after the user explicitly indicates that fixes did not resolve the issue. An ordinary diagnostic failure does not automatically mark the session unresolved. The user chooses **Find a repair shop**, then either **Use My Location** (browser permission is requested and coordinates are sent only after consent) or enters an Indian six-digit **PIN Code**.

TechFix uses public OpenStreetMap data: Nominatim resolves PIN codes to a search area and Overpass returns nearby records tagged for electronics repair or computer repair. No Google APIs, paid credentials, or additional dependencies are used. Nominatim is rate-limited to one request per second per backend process; Overpass and Nominatim are public community services and may be slow, unavailable, rate-limited, incomplete, or have no mapped repair shops. Results reflect community-maintained OSM data and are not endorsements or guaranteed current. Business name is required; address and phone are shown only when the OSM record supplies them.

Each result has an **Open in Google Maps** search link generated from that shop's name and address. The link only opens a Google Maps search; TechFix does not fetch information from Google Maps or claim the link is a verified business listing. If OSM returns no shops, the user can open a broader Google Maps search for computer/laptop repair shops near the chosen area. Provider errors are shown and also offer a manual Google Maps search.

No API keys or billing setup are required. `REPAIR_SHOPS_DEFAULT_RADIUS_METERS` optionally configures the search radius (100–20,000 m; default 5,000 m). In the UI, **Still unresolved? Find professional help** is available after a scan/diagnostic when it has no next step or proposed fix; the user explicitly marks the active session unresolved before searching. The fix-failure fallback is also available, but reaching it requires approving and running the proposed fix, so do not use that path just to test.

To verify without a real issue or any OS action, run the isolated API integration test below. It creates a test session through `POST /api/troubleshoot/start`, marks it unresolved through the existing endpoint, then searches through the existing repair-shop endpoint. Its LLM and Nominatim/Overpass HTTP responses are deterministic fakes; it also verifies that a different authenticated owner receives 404 and does not cause a provider request. No fix is approved or executed, and the test uses an in-memory session repository.

From `backend` in PowerShell, run the mocked integration/provider tests:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_repair_shops.py -q
```

Expected: all non-live tests pass and the live-provider test is skipped. The lifecycle integration test verifies the returned test shop `Laptop Repair Center`; the service unit tests cover the empty-result/manual Google Maps fallback and provider errors. For the frontend behavior tests, run from the repository root:

```powershell
node --test frontend\tests\repair-shops.test.js
```

To opt in to a real Nominatim PIN lookup and Overpass query, run the separate live test from `backend` (this makes outbound requests to public OpenStreetMap community services; provider coverage and availability vary):

```powershell
$env:TECHFIX_LIVE_REPAIR_SHOPS = "1"
$env:TECHFIX_REPAIR_SHOPS_PIN_CODE = "560001"
.\.venv\Scripts\python.exe -m pytest tests\test_repair_shops.py -k live -s -q
Remove-Item Env:TECHFIX_LIVE_REPAIR_SHOPS
Remove-Item Env:TECHFIX_REPAIR_SHOPS_PIN_CODE
```

When available, the live test prints `LIVE_PROVIDER=Nominatim+Overpass` and the count of OSM records returned; zero shops is a valid live result, not a mocked result. A public-provider 502 is reported as `LIVE_PROVIDER=unavailable` and skipped; inspect the API/provider response rather than treating that as a search result. No laptop location, device diagnostics, fix, adapter restart, or settings changes are involved in either API test. For manual UI testing, serve the `frontend` directory locally, e.g. `python -m http.server 3000` from `frontend`, and use the explicit unresolved option only when the current scan/diagnostic offers it. Test both location permission and a valid PIN code; deny permission to verify the PIN alternative. Provider availability and local OSM coverage affect live results.

Run focused backend tests from `backend` using `pytest tests\test_repair_shops.py -q`, and frontend fallback tests from the repository root using `node --test frontend\tests\repair-shops.test.js`.

`GET /api/troubleshoot/{session_id}/repair-shops` accepts either `latitude` plus `longitude`, or `pin_code`, and an optional radius in meters. It is available only for failed or explicitly unresolved sessions and preserves the existing authenticated session-ownership check. `POST /api/troubleshoot/{session_id}/unresolved` records explicit user confirmation.
