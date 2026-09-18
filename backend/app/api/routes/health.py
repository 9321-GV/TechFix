"""Health check endpoint — checks both the backend and Ollama availability."""

from enum import Enum

from fastapi import APIRouter
from pydantic import BaseModel

from app.config import settings


router = APIRouter(tags=["health"])


class OllamaStatus(str, Enum):
    CONNECTED = "connected"
    OFFLINE = "offline"


class HealthResponse(BaseModel):
    status: str
    service: str


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Health check",
    description=(
        "Returns the current availability of the TechFix backend and Ollama. "
        "This endpoint is intentionally unauthenticated so load balancers "
        "and monitoring systems can probe it without credentials."
    ),
    responses={200: {"description": "Service is healthy"}},
)
def health_check() -> HealthResponse:
    """Report whether the backend and Ollama are available."""
    ollama_status, ollama_model = _check_ollama()
    return HealthResponse(
        status="healthy",
        service=settings.app_name,
        ollama=ollama_status,
        model=ollama_model,
    )


def _check_ollama() -> tuple[OllamaStatus, str | None]:
    """Ping Ollama's /api/tags endpoint to check availability and model info."""
    import httpx

    try:
        client = httpx.Client(timeout=5.0)
        resp = client.get(f"{settings.ollama_base_url}/api/tags")
        client.close()
        if resp.status_code == 200:
            try:
                data = resp.json()
                models = data.get("models", [])
                model_name = settings.ollama_model if settings.ollama_model else None
                # Confirm the configured model is actually available
                available = [m.get("name", "") for m in models]
                if model_name and any(model_name in m for m in available):
                    return OllamaStatus.CONNECTED, model_name
                elif models:
                    return OllamaStatus.CONNECTED, models[0].get("name")
                return OllamaStatus.CONNECTED, None
            except Exception:
                return OllamaStatus.CONNECTED, None
        return OllamaStatus.OFFLINE, None
    except Exception:
        return OllamaStatus.OFFLINE, None
