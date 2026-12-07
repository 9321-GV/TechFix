# TechFix

TechFix is a local, AI-assisted troubleshooting workspace for Windows laptops. It combines a retrieval-augmented knowledge base with user-approved diagnostics, controlled repairs, image and screen evidence, and a repair-shop fallback when an issue remains unresolved.

> **Status:** local-development project. Windows is required for system diagnostics and repairs; the chat and API can run elsewhere with reduced capabilities.

## Highlights

- **Grounded chat:** answers are generated from the local Windows troubleshooting knowledge base and include source documents.
- **Adaptive troubleshooting:** persistent sessions collect user observations, device context, visual evidence, and diagnostic results before proposing a next step.
- **Read-only diagnostics:** predefined CPU, memory, storage, network, and system-information checks return sanitized structured results.
- **Controlled repairs:** the model can propose only developer-registered repair IDs; state-changing actions require explicit approval and post-action verification.
- **Visual support:** upload screenshots or share throttled screen frames for structured evidence extraction. Raw image bytes and frames are not stored.
- **Safe escalation:** OpenStreetMap-powered repair-shop lookup is available for explicitly unresolved sessions.

## Architecture

```mermaid
flowchart TD
    User([Windows laptop user]) --> UI[Frontend<br/>Vanilla HTML, CSS, and JavaScript]

    UI -->|REST requests| API[FastAPI API]
    UI -->|WebSocket screen frames| Stream[Screen-sharing endpoint]

    API --> Guard[Authentication and rate limiting]
    Guard --> Chat[Chat endpoint]
    Guard --> Session[Session endpoints]
    Guard --> Media[Image-analysis endpoint]

    Chat --> RAG[RAG retriever]
    RAG --> KB[(Windows knowledge base)]
    RAG --> Ollama[Ollama<br/>qwen3-vl:4b-instruct]

    Session --> Agent[Troubleshooting agent]
    Agent --> RAG
    Agent --> Diag[Registered read-only diagnostics]
    Agent --> Fix[Registered repairs<br/>explicit approval required]
    Diag --> Windows[Windows telemetry]
    Fix --> Verify[Post-repair verification]

    Media --> Ollama
    Stream --> Ollama
    Media --> Evidence[Sanitized visual evidence]
    Stream --> Evidence
    Evidence --> Agent

    Session <--> Store[(SQLite session store)]
    Agent -->|Issue unresolved| Shops[Repair-shop search]
    Shops --> OSM[OpenStreetMap<br/>Nominatim and Overpass]
```

## Tech stack

| Area | Technology |
| --- | --- |
| Backend | Python, FastAPI, Uvicorn, Pydantic, SQLite, httpx, psutil |
| Frontend | Vanilla HTML, CSS, and ES modules |
| AI | Ollama with `qwen3-vl:4b-instruct`; deterministic local RAG embeddings |
| Realtime | WebSocket screen-frame streaming and browser screen capture |
| Maps | OpenStreetMap Nominatim and Overpass (no API key required) |
| Testing | pytest and the Node.js test runner |

## Quick start

### Prerequisites

- Python 3.11 or newer
- [Ollama](https://ollama.com/) for Live Mode
- Windows for diagnostics and repairs
- Optional: Node.js 18+ to run the frontend tests

Pull the default local model before using Live Mode:

```powershell
ollama pull qwen3-vl:4b-instruct
```

### Start the backend

```powershell
cd backend
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python -m app.services.rag.indexer
uvicorn app.main:app --reload --env-file .env
```

The API is served at `http://127.0.0.1:8000`. Interactive API documentation is available at `http://127.0.0.1:8000/docs`.

### Start the frontend

In a second terminal at the repository root:

```powershell
cd frontend
py -m http.server 3000
```

Open [http://localhost:3000](http://localhost:3000), then choose the chat workspace. Confirm the backend is healthy with:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/health
```

## Demo mode

Demo Mode walks through a deterministic Wi-Fi scenario without calling Ollama, changing the system, collecting diagnostics, or querying repair-shop providers. Start both servers, open `http://localhost:3000/chat.html`, select **Demo Mode**, and describe a Wi-Fi issue.

## Core API

When `AUTH_ENABLED=true`, protected endpoints require the configured development or HMAC credentials.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Service health check |
| `POST` | `/api/chat` | RAG-grounded chat response |
| `POST` | `/api/troubleshoot/start` | Start a persistent troubleshooting session |
| `POST` | `/api/troubleshoot/{id}/respond` | Add user observations and get the next step |
| `POST` | `/api/troubleshoot/{id}/diagnostic` | Run the currently proposed registered diagnostic |
| `POST` | `/api/troubleshoot/{id}/device` | Collect a sanitized Windows device profile |
| `POST` | `/api/troubleshoot/{id}/image` | Add screenshot evidence to a session |
| `POST` | `/api/troubleshoot/{id}/fix/approve` | Confirm and run the currently proposed repair |
| `POST` | `/api/troubleshoot/{id}/unresolved` | Mark a session unresolved |
| `GET` | `/api/troubleshoot/{id}/repair-shops` | Find nearby repair shops by coordinates or PIN code |
| `WS` | `/api/troubleshoot/{id}/stream` | Send live screen frames for analysis |

See the OpenAPI documentation at `/docs` for request and response schemas.

## Configuration

Copy `backend/.env.example` to `backend/.env`; all settings can also be supplied as environment variables.

| Variable | Default | Description |
| --- | --- | --- |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Local Ollama server URL |
| `OLLAMA_MODEL` | `qwen3-vl:4b-instruct` | Text-and-vision model |
| `CORS_ORIGINS` | local port 3000 and 5173 origins | Comma-separated allowed frontend origins |
| `RAG_TOP_K` | `3` | Number of retrieved knowledge chunks |
| `SESSION_DATABASE_PATH` | `data/techfix_sessions.db` | SQLite database location |
| `SESSION_EXPIRY_MINUTES` | `60` | Lazy expiration for non-terminal sessions (`0` disables it) |
| `AUTH_ENABLED` | `false` | Enforce authentication |
| `AUTH_PROVIDER` | `development` | `development` (`X-User-ID`) or `hmac` |
| `AUTH_API_KEYS` | empty | Comma-separated `key_id:secret:user_id` triples for HMAC |
| `RATE_LIMIT_ENABLED` | `false` | Enable in-memory request limits |
| `SCREEN_STREAM_ENABLED` | `true` | Enable the screen-sharing WebSocket |

Never commit `.env` files or real HMAC secrets.

## Safety model

TechFix is designed so an LLM cannot run arbitrary commands:

```text
LLM proposes a registered ID
        -> registry validates it
        -> user explicitly approves any state-changing repair
        -> predefined executor runs it
        -> verifier confirms the result
```

- Diagnostics are predefined and read-only.
- Repairs are developer-defined; command strings from users or the model are never executed.
- Sensitive system data, raw images, and screen frames are not persisted in sessions.
- Session access is owner-scoped when authentication is enabled.
- HMAC authentication and rate limiting are available for production-oriented deployments.

Some repairs, such as restarting a Wi-Fi adapter, may require the backend to run as Administrator on Windows.

## Knowledge base

Windows troubleshooting articles live in `backend/knowledge_base/windows/`. Add or update Markdown documents there, then rebuild the local index:

```powershell
cd backend
python -m app.services.rag.indexer
```

The generated index is stored at `backend/data/rag_index.json` and is intentionally ignored by Git.

## Tests

Run backend tests from `backend/`:

```powershell
pytest --tb=short -q
```

Run frontend tests from the repository root:

```powershell
node --test frontend/tests/repair-shops.test.js frontend/tests/scan-repair-fallback.test.js frontend/tests/demo-mode.test.js frontend/tests/markdown-rendering.test.js
```

Focused test files are available for RAG, authentication, diagnostics, repairs, media, screen sharing, repair shops, and end-to-end flows under `backend/tests/`.

## Docker

Build the backend image from the repository root:

```powershell
docker build -t techfix-backend ./backend
```

For a deployment, mount `/app/data` to persist SQLite sessions, provide secrets through the environment, place the API behind TLS, and use `AUTH_ENABLED=true` with the `hmac` provider. SQLite and the in-memory rate limiter are appropriate for a single-process deployment; use shared services such as PostgreSQL and Redis for multi-worker production deployments.

## Project layout

```text
TechFix/
├── backend/
│   ├── app/                 # FastAPI routes, services, models, and middleware
│   ├── knowledge_base/      # Source troubleshooting articles
│   ├── tests/               # pytest suite
│   ├── .env.example         # Configuration reference
│   └── Dockerfile
├── frontend/
│   ├── css/                 # Landing page and workspace styles
│   ├── js/                  # API, chat, media, scan, and repair-shop modules
│   └── tests/               # Node-based frontend tests
└── README.md
```

## Limitations

- Diagnostics and repairs are Windows-specific.
- Ollama is a local dependency for Live Mode.
- SQLite sessions and in-memory rate limits are single-process components.
- OpenStreetMap coverage and availability determine repair-shop results.
- This project does not yet include RBAC, user registration, distributed tracing, or metrics.

## License

No license has been declared for this project.
