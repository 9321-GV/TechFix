# TechFix Backend — Production Dockerfile
#
# Usage:
#   docker build -t techfix-backend .
#   docker run -p 8000:8000 \
#     -e AUTH_ENABLED=true \
#     -e AUTH_PROVIDER=hmac \
#     -e AUTH_API_KEYS=keyA:secretA:alice \
#     -e OLLAMA_BASE_URL=http://host.docker.internal:11434 \
#     -e OLLAMA_MODEL=qwen3-vl:4b-instruct \
#     -v $(pwd)/data:/app/data \
#     techfix-backend
#
# Important production notes:
#   - Mount a persistent volume at /app/data for the SQLite database.
#   - Supply all secrets via environment variables, NEVER in the image.
#   - For multi-worker deployments: replace SQLite with a shared database
#     and InMemoryRateLimiter with a distributed rate limiter (e.g. Redis).
#   - Place a TLS-terminating reverse proxy (nginx, Caddy) in front of this
#     container — do not expose plain HTTP publicly.
#   - Set SCREEN_STREAM_ENABLED=false if WebSocket screen sharing is not needed.
#   - Ollama runs as a separate process/host.  For local development, use
#     OLLAMA_BASE_URL=http://host.docker.internal:11434 to reach Ollama on
#     the host machine from inside the container.

FROM python:3.11-slim

# Non-root user for security
RUN addgroup --system techfix && adduser --system --ingroup techfix techfix

WORKDIR /app

# Install dependencies first (layer cache: only rebuilds when requirements change)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY app/ ./app/
COPY knowledge_base/ ./knowledge_base/
# Package the deterministic local RAG index.  The runtime SQLite session DB
# is intentionally not copied; it is created in the mounted data volume.
COPY data/rag_index.json ./data/rag_index.json

# Create the data directory (SQLite database location)
RUN mkdir -p /app/data && chown techfix:techfix /app/data

USER techfix

# Expose the API port
EXPOSE 8000

# Health check (uses the unauthenticated /api/health endpoint)
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/health')"

# Start the server
# Use a single worker by default; scale behind a load balancer with a shared
# session store for production multi-worker deployments.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
