"""Troubleshooting session endpoints.

Phase 16 authentication
-----------------------
Every endpoint injects ``get_authenticated_principal`` via FastAPI Depends.

Phase 18 rate limiting (chat/media) and Phase 19 rate limiting (troubleshooting)
---------------------------------------------------------------------------------
Expensive troubleshooting operations (start, respond, diagnostic, image,
fix/approve) are rate-limited via ``enforce_rate_limit()`` when
``RATE_LIMIT_ENABLED=true``.  Read-only endpoints (GET /, GET /{id}) and cheap
mutations (cancel, device) are not rate-limited.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status, File, UploadFile

from app.models.troubleshoot import (
    TroubleshootFixApprovalRequest,
    TroubleshootFixApprovalResponse,
    TroubleshootRespondRequest,
    TroubleshootResponse,
    TroubleshootStartRequest,
    TroubleshootDiagnosticRequest,
    TroubleshootDiagnosticResponse,
    TroubleshootImageResponse,
    TroubleshootDeviceResponse,
    TroubleshootSessionDetailResponse,
    TroubleshootSessionSummary,
    TroubleshootSessionListResponse,
    TroubleshootCancelResponse,
    TroubleshootDemoResponse,
)
from app.models.errors import ApiError
from app.services.auth.models import AuthenticatedPrincipal
from app.services.auth.service import get_authenticated_principal
from app.services.troubleshooter.agent import AgentDecisionError
from app.services.llm.exceptions import LLMConfigurationError, LLMProviderError
from app.services.troubleshooter.manager import (
    InvalidSessionUpdateError,
    SessionNotFoundError,
)
from app.services.troubleshooter.service import (
    InvalidFixApprovalError,
    InvalidDiagnosticRequestError,
    SessionCancellationError,
    TroubleshootingService,
    get_troubleshooting_service,
)
from app.services.media.service import MediaValidationError
from app.services.ratelimit.interfaces import RateLimiter
from app.services.ratelimit.service import enforce_rate_limit, get_rate_limiter

_COMMON_RESPONSES = {
    404: {"model": ApiError, "description": "Session was not found."},
    409: {"model": ApiError, "description": "The requested state transition is invalid."},
    502: {"model": ApiError, "description": "An upstream provider failed."},
    503: {"model": ApiError, "description": "A required provider is not configured."},
}

router = APIRouter(prefix="/troubleshoot", tags=["troubleshooting"], responses=_COMMON_RESPONSES)


def _owner(principal: AuthenticatedPrincipal | None) -> str | None:
    return principal.user_id if principal is not None else None


def _apply_troubleshoot_rate_limit(
    request: Request,
    principal: AuthenticatedPrincipal | None,
    limiter: RateLimiter,
) -> None:
    """Apply the per-principal troubleshooting rate limit when enabled."""
    from app.config import settings
    if settings.rate_limit_enabled:
        enforce_rate_limit(
            request=request,
            principal=principal,
            endpoint="troubleshoot",
            limiter=limiter,
            limit=settings.troubleshoot_rate_limit,
            window_seconds=settings.rate_limit_window_seconds,
        )


# ---------------------------------------------------------------------------
# Phase 13/15 — Session listing, retrieval, and cancellation
# NOTE: GET "/" must be declared before GET "/{session_id}" so FastAPI does not
# try to match the empty collection path as a session-ID path parameter.
# ---------------------------------------------------------------------------

@router.get("/", response_model=TroubleshootSessionListResponse)
def list_sessions(
    service: Annotated[TroubleshootingService, Depends(get_troubleshooting_service)],
    principal: Annotated[AuthenticatedPrincipal | None, Depends(get_authenticated_principal)],
    limit: Annotated[int, Query(ge=1, le=100, description="Page size (1–100, default 50).")] = 50,
    offset: Annotated[int, Query(ge=0, description="Zero-based page offset.")] = 0,
) -> TroubleshootSessionListResponse:
    """Return a paginated summary of the authenticated user's sessions.

    When auth is enabled, only sessions owned by the authenticated principal
    are returned — the ``owner_id`` query parameter is no longer accepted from
    clients to prevent enumeration of other users' sessions.

    When auth is disabled, all sessions are returned (backward-compatible).

    Ordering: updated_at DESC, session_id DESC (deterministic).
    """
    owner_id = _owner(principal)
    sessions, total = service.list_sessions_paginated(
        owner_id=owner_id, limit=limit, offset=offset
    )
    items = [
        TroubleshootSessionSummary(
            session_id=s.session_id,
            status=s.status,
            original_problem=s.original_problem,
            owner_id=s.owner_id,
            created_at=s.created_at,
            updated_at=s.updated_at,
            observation_count=len(s.observations),
            diagnostic_result_count=len(s.diagnostic_results),
            visual_observation_count=len(s.visual_observations),
        )
        for s in sessions
    ]
    return TroubleshootSessionListResponse(
        items=items,
        limit=limit,
        offset=offset,
        total=total,
        has_more=(offset + limit) < total,
    )


@router.get("/{session_id}", response_model=TroubleshootSessionDetailResponse)
def get_session(
    session_id: str,
    service: Annotated[TroubleshootingService, Depends(get_troubleshooting_service)],
    principal: Annotated[AuthenticatedPrincipal | None, Depends(get_authenticated_principal)],
) -> TroubleshootSessionDetailResponse:
    """Return the full safe state of one troubleshooting session.

    Returns 404 when the session does not exist *or* when it belongs to a
    different owner — the caller cannot distinguish the two cases.
    """
    try:
        session = service.get_session(session_id, owner_id=_owner(principal))
    except SessionNotFoundError as error:
        raise HTTPException(status_code=404, detail="Troubleshooting session not found.") from error
    return TroubleshootSessionDetailResponse(
        session_id=session.session_id,
        status=session.status,
        original_problem=session.original_problem,
        owner_id=session.owner_id,
        created_at=session.created_at,
        updated_at=session.updated_at,
        device_info=session.device_info,
        device_profile=session.device_profile,
        symptoms=session.symptoms,
        observations=[obs.content for obs in session.observations],
        completed_steps=session.completed_steps,
        failed_steps=session.failed_steps,
        current_step=session.current_step,
        current_diagnosis=session.current_diagnosis,
        candidate_causes=session.candidate_causes,
        diagnostic_results=session.diagnostic_results,
        proposed_fix=session.proposed_fix,
        fix_result=session.fix_result,
        visual_observation_count=len(session.visual_observations),
    )


@router.post("/{session_id}/cancel", response_model=TroubleshootCancelResponse)
def cancel_session(
    session_id: str,
    service: Annotated[TroubleshootingService, Depends(get_troubleshooting_service)],
    principal: Annotated[AuthenticatedPrincipal | None, Depends(get_authenticated_principal)],
) -> TroubleshootCancelResponse:
    """Cancel an active troubleshooting session; no diagnostic or fix is executed."""
    try:
        session = service.cancel_session(session_id, owner_id=_owner(principal))
    except SessionCancellationError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except SessionNotFoundError as error:
        raise HTTPException(status_code=404, detail="Troubleshooting session not found.") from error
    return TroubleshootCancelResponse(
        session_id=session.session_id,
        status=session.status,
        message="Troubleshooting session cancelled.",
    )


@router.post("/{session_id}/device", response_model=TroubleshootDeviceResponse,
             summary="Collect device profile and component health",
             description="Collect sanitized, read-only Windows device information and problem-focused component health analysis.")
def collect_device(
    session_id: str,
    service: Annotated[TroubleshootingService, Depends(get_troubleshooting_service)],
    principal: Annotated[AuthenticatedPrincipal | None, Depends(get_authenticated_principal)],
) -> TroubleshootDeviceResponse:
    try:
        if hasattr(service, "scan_device_and_components"):
            session, result, scan_result, decision = service.scan_device_and_components(
                session_id, owner_id=_owner(principal)
            )
            return TroubleshootDeviceResponse(
                session_id=session.session_id,
                device_profile=result.device_profile,
                status=result.status,
                error=result.error,
                problem_category=scan_result.problem_category,
                component_checks=scan_result.component_checks,
                summary=scan_result.summary,
                recommended_next_step=scan_result.recommended_next_step,
                decision_status=decision.status if decision else None,
                proposed_diagnostic_id=(
                    decision.diagnostic_id
                    if decision and decision.status == "needs_diagnostic"
                    else None
                ),
                step=decision.step if decision else None,
                proposed_fix=decision.proposed_fix if (decision and decision.proposed_fix) else session.proposed_fix,
            )

        session, result = service.collect_device_for_session(session_id, owner_id=_owner(principal))
        return TroubleshootDeviceResponse(
            session_id=session.session_id,
            device_profile=result.device_profile,
            status=result.status,
            error=result.error,
        )
    except SessionNotFoundError as error:
        raise HTTPException(status_code=404, detail="Troubleshooting session not found.") from error
    except InvalidDiagnosticRequestError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/{session_id}/image", response_model=TroubleshootImageResponse,
             summary="Analyze session image",
             description="Analyze an uploaded screenshot in memory and store only structured visual evidence.")
async def analyze_session_image(
    session_id: str,
    request: Request,
    file: Annotated[UploadFile, File(...)],
    service: Annotated[TroubleshootingService, Depends(get_troubleshooting_service)],
    principal: Annotated[AuthenticatedPrincipal | None, Depends(get_authenticated_principal)],
    limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> TroubleshootImageResponse:
    _apply_troubleshoot_rate_limit(request, principal, limiter)
    if not file.filename:
        raise HTTPException(status_code=400, detail="An image file is required.")
    try:
        data = await file.read(service.image_max_size + 1)
        session, analysis, decision = service.analyze_image_for_session(
            session_id, data, file.content_type or "", owner_id=_owner(principal)
        )
    except SessionNotFoundError as error:
        raise HTTPException(status_code=404, detail="Troubleshooting session not found.") from error
    except InvalidDiagnosticRequestError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except MediaValidationError as error:
        raise HTTPException(
            status_code=413 if "maximum" in str(error) else 400, detail=str(error)
        ) from error
    except LLMConfigurationError as error:
        raise HTTPException(status_code=503, detail="LLM provider is not configured.") from error
    except LLMProviderError as error:
        raise HTTPException(
            status_code=502, detail="Image analysis provider could not process the image."
        ) from error
    return TroubleshootImageResponse(
        session_id=session.session_id,
        status=decision.status,
        diagnosis=decision.diagnosis,
        step=decision.step,
        proposed_diagnostic_id=(
            decision.diagnostic_id if decision.status == "needs_diagnostic" else None
        ),
        sources=decision.sources,
        proposed_fix=decision.proposed_fix,
        image_analysis=analysis,
    )


@router.post("/{session_id}/diagnostic", response_model=TroubleshootDiagnosticResponse,
             summary="Run proposed diagnostic",
             description="Execute only the registered diagnostic currently authorized by the agent for this session.")
def request_diagnostic(
    session_id: str,
    request: Request,
    body: TroubleshootDiagnosticRequest,
    service: Annotated[TroubleshootingService, Depends(get_troubleshooting_service)],
    principal: Annotated[AuthenticatedPrincipal | None, Depends(get_authenticated_principal)],
    limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> TroubleshootDiagnosticResponse:
    _apply_troubleshoot_rate_limit(request, principal, limiter)
    try:
        session, result, decision = service.request_diagnostic(
            session_id, body.diagnostic_id, owner_id=_owner(principal)
        )
    except SessionNotFoundError as error:
        raise HTTPException(status_code=404, detail="Troubleshooting session not found.") from error
    except InvalidDiagnosticRequestError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return TroubleshootDiagnosticResponse(
        session_id=session.session_id,
        status=decision.status,
        diagnosis=decision.diagnosis,
        step=decision.step,
        proposed_diagnostic_id=(
            decision.diagnostic_id if decision.status == "needs_diagnostic" else None
        ),
        sources=decision.sources,
        proposed_fix=decision.proposed_fix,
        diagnostic_result=result,
    )


@router.post("/start", response_model=TroubleshootResponse)
def start(
    request: Request,
    body: TroubleshootStartRequest,
    service: Annotated[TroubleshootingService, Depends(get_troubleshooting_service)],
    principal: Annotated[AuthenticatedPrincipal | None, Depends(get_authenticated_principal)],
    limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> TroubleshootResponse:
    """Create a session and choose its first diagnostic step."""
    _apply_troubleshoot_rate_limit(request, principal, limiter)
    try:
        session, decision = service.start(body.problem, owner_id=_owner(principal))
    except AgentDecisionError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    except LLMConfigurationError as error:
        raise HTTPException(status_code=503, detail="LLM provider is not configured.") from error
    except LLMProviderError as error:
        raise HTTPException(
            status_code=502, detail="LLM provider could not generate a response."
        ) from error
    return TroubleshootResponse(
        session_id=session.session_id,
        status=decision.status,
        diagnosis=decision.diagnosis,
        step=decision.step,
        proposed_diagnostic_id=(
            decision.diagnostic_id if decision.status == "needs_diagnostic" else None
        ),
        sources=decision.sources,
        proposed_fix=decision.proposed_fix,
    )


@router.post("/demo/start", response_model=TroubleshootDemoResponse)
def start_demo(
    request: Request,
    service: Annotated[TroubleshootingService, Depends(get_troubleshooting_service)],
    principal: Annotated[AuthenticatedPrincipal | None, Depends(get_authenticated_principal)],
    limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> TroubleshootDemoResponse:
    """Create an owner-bound deterministic session without calling an LLM."""
    _apply_troubleshoot_rate_limit(request, principal, limiter)
    session = service.start_demo_session(owner_id=_owner(principal))
    return TroubleshootDemoResponse(
        session_id=session.session_id,
        status=session.status,
    )


@router.post("/{session_id}/respond", response_model=TroubleshootResponse)
def respond(
    session_id: str,
    request: Request,
    body: TroubleshootRespondRequest,
    service: Annotated[TroubleshootingService, Depends(get_troubleshooting_service)],
    principal: Annotated[AuthenticatedPrincipal | None, Depends(get_authenticated_principal)],
    limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> TroubleshootResponse:
    """Record a user response and choose the next adaptive step."""
    _apply_troubleshoot_rate_limit(request, principal, limiter)
    try:
        session, decision = service.respond(
            session_id, body.response, owner_id=_owner(principal)
        )
    except SessionNotFoundError as error:
        raise HTTPException(status_code=404, detail="Troubleshooting session not found.") from error
    except InvalidSessionUpdateError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except InvalidDiagnosticRequestError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except AgentDecisionError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    except LLMConfigurationError as error:
        raise HTTPException(status_code=503, detail="LLM provider is not configured.") from error
    except LLMProviderError as error:
        raise HTTPException(
            status_code=502, detail="LLM provider could not generate a response."
        ) from error
    return TroubleshootResponse(
        session_id=session.session_id,
        status=decision.status,
        diagnosis=decision.diagnosis,
        step=decision.step,
        proposed_diagnostic_id=(
            decision.diagnostic_id if decision.status == "needs_diagnostic" else None
        ),
        sources=decision.sources,
        proposed_fix=decision.proposed_fix,
    )


@router.post("/{session_id}/fix/approve", response_model=TroubleshootFixApprovalResponse)
def approve_fix(
    session_id: str,
    request: Request,
    body: TroubleshootFixApprovalRequest,
    service: Annotated[TroubleshootingService, Depends(get_troubleshooting_service)],
    principal: Annotated[AuthenticatedPrincipal | None, Depends(get_authenticated_principal)],
    limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> TroubleshootFixApprovalResponse:
    """Approve and execute only the currently proposed registered fix."""
    _apply_troubleshoot_rate_limit(request, principal, limiter)
    try:
        session, result, fix = service.approve_fix(
            session_id,
            body.fix_id,
            body.confirmed,
            owner_id=_owner(principal),
            demo_mode=body.demo_mode,
        )
    except SessionNotFoundError as error:
        raise HTTPException(status_code=404, detail="Troubleshooting session not found.") from error
    except InvalidFixApprovalError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return TroubleshootFixApprovalResponse(
        session_id=session.session_id,
        status=session.status,
        message=result.message,
        fix=fix,
        execution_status=result.status,
        verification={"passed": result.verification_result},
        details=result.details,
    )
