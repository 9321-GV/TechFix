"""FastAPI application entry point."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.health import router as health_router
from app.api.routes.root import router as root_router
from app.api.routes.chat import router as chat_router
from app.api.routes.troubleshoot import router as troubleshoot_router
from app.api.routes.media import router as media_router
from app.api.routes.stream import router as stream_router
from app.api.routes.repair_shops import router as repair_shops_router
from app.config import settings
from app.errors import register_error_handlers
from app.middleware.logging import RequestLoggingMiddleware
from app.services.config_validator import validate_and_raise
from app.container import build_container


@asynccontextmanager
async def lifespan(app: FastAPI):
    """FastAPI lifespan handler.

    Performs startup configuration validation before the first request is
    served.  Raises ``ConfigurationError`` (and prevents startup) when the
    environment is misconfigured.
    """
    validate_and_raise(settings)
    # Build shared services once per application lifespan. Dependencies remain
    # overrideable in tests through FastAPI's dependency_overrides.
    app.state.techfix_container = build_container()
    yield
    app.state.techfix_container = None


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    lifespan=lifespan,
)

# ---------------------------------------------------------------------------
# Middleware (outermost first)
# ---------------------------------------------------------------------------

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(RequestLoggingMiddleware)

# ---------------------------------------------------------------------------
# Error handlers
# ---------------------------------------------------------------------------

register_error_handlers(app)

# ---------------------------------------------------------------------------
# Routers
# ---------------------------------------------------------------------------

app.include_router(root_router)
app.include_router(health_router, prefix="/api")
app.include_router(chat_router, prefix="/api")
app.include_router(troubleshoot_router, prefix="/api")
app.include_router(media_router, prefix="/api")
app.include_router(stream_router, prefix="/api")
app.include_router(repair_shops_router, prefix="/api")
