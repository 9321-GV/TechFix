"""Chat API endpoint.

Phase 17 authentication
-----------------------
``get_authenticated_principal`` is injected before the handler body; auth
failure (HTTP 401) is returned without invoking the retriever or LLM.

Phase 18 rate limiting
-----------------------
``get_rate_limiter`` provides the app-scoped limiter.  When
``RATE_LIMIT_ENABLED=true`` and the per-principal (or per-IP) request count
exceeds ``CHAT_RATE_LIMIT`` within ``RATE_LIMIT_WINDOW_SECONDS``, the handler
returns HTTP 429 with a ``Retry-After`` header before the orchestrator is
called.

Stateless design
-----------------
Chat has no persistent user-owned state.  ``user_id`` is used only for
rate-limit identity and is not forwarded to the orchestrator.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.models.chat import ChatRequest, ChatResponse
from app.models.errors import ApiError
from app.services.auth.models import AuthenticatedPrincipal
from app.services.auth.service import get_authenticated_principal
from app.services.chat.orchestrator import ChatOrchestrator, get_chat_orchestrator
from app.services.llm.exceptions import LLMConfigurationError, LLMProviderError
from app.services.ratelimit.interfaces import RateLimiter
from app.services.ratelimit.service import enforce_rate_limit, get_rate_limiter

router = APIRouter(tags=["chat"])

_AUTH_RESPONSES: dict = {
    401: {"model": ApiError, "description": "Missing or invalid credentials."},
    429: {"model": ApiError, "description": "Rate limit exceeded."},
}


@router.post(
    "/chat",
    response_model=ChatResponse,
    summary="RAG-grounded chat",
    description=(
        "Submit a user message and receive an AI-generated response grounded "
        "in the TechFix knowledge base.  The response includes the source "
        "documents used for context.  Requires authentication when "
        "``AUTH_ENABLED=true``."
    ),
    responses={
        200: {"description": "Successful response with sources."},
        401: _AUTH_RESPONSES[401],
        429: _AUTH_RESPONSES[429],
        502: {"model": ApiError, "description": "LLM provider error."},
        503: {"model": ApiError, "description": "LLM provider not configured."},
    },
)
def chat(
    request: Request,
    body: ChatRequest,
    orchestrator: Annotated[ChatOrchestrator, Depends(get_chat_orchestrator)],
    principal: Annotated[AuthenticatedPrincipal | None, Depends(get_authenticated_principal)],
    limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> ChatResponse:
    """Generate a retrieval-augmented response through the chat orchestrator.

    Requires authentication when ``AUTH_ENABLED=true``.
    Subject to rate limiting when ``RATE_LIMIT_ENABLED=true``.
    """
    # Rate limiting — enforced before any LLM/RAG work
    from app.config import settings
    if settings.rate_limit_enabled:
        enforce_rate_limit(
            request=request,
            principal=principal,
            endpoint="chat",
            limiter=limiter,
            limit=settings.chat_rate_limit,
            window_seconds=settings.rate_limit_window_seconds,
        )

    try:
        result = orchestrator.respond(body.message)
        return ChatResponse(response=result.response, sources=result.sources)
    except LLMConfigurationError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="LLM provider is not configured.",
        ) from error
    except LLMProviderError as error:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="LLM provider could not generate a response.",
        ) from error
