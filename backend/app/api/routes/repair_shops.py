"""Repair-shop search gated by a failed or explicitly unresolved session."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.config import settings
from app.models.repair_shops import RepairShopSearchResponse
from app.models.troubleshoot import TroubleshootUnresolvedResponse
from app.services.auth.models import AuthenticatedPrincipal
from app.services.auth.service import get_authenticated_principal
from app.services.ratelimit.interfaces import RateLimiter
from app.services.ratelimit.service import enforce_rate_limit, get_rate_limiter
from app.services.repair_shops import (
    RepairShopLocationError,
    RepairShopProviderError,
    RepairShopService,
)
from app.services.troubleshooter.manager import SessionNotFoundError
from app.services.troubleshooter.service import (
    InvalidDiagnosticRequestError,
    TroubleshootingService,
    get_troubleshooting_service,
)

router = APIRouter(tags=["repair shops"])


def _owner(principal: AuthenticatedPrincipal | None) -> str | None:
    return principal.user_id if principal is not None else None


def _rate_limit(
    request: Request,
    principal: AuthenticatedPrincipal | None,
    limiter: RateLimiter,
) -> None:
    if settings.rate_limit_enabled:
        enforce_rate_limit(
            request=request,
            principal=principal,
            endpoint="repair-shops",
            limiter=limiter,
            limit=settings.troubleshoot_rate_limit,
            window_seconds=settings.rate_limit_window_seconds,
        )


@router.post(
    "/troubleshoot/{session_id}/unresolved",
    response_model=TroubleshootUnresolvedResponse,
)
def mark_session_unresolved(
    session_id: str,
    service: Annotated[TroubleshootingService, Depends(get_troubleshooting_service)],
    principal: Annotated[AuthenticatedPrincipal | None, Depends(get_authenticated_principal)],
) -> TroubleshootUnresolvedResponse:
    """Record the user's explicit confirmation that troubleshooting did not resolve the issue."""
    try:
        session = service.mark_unresolved(session_id, owner_id=_owner(principal))
    except InvalidDiagnosticRequestError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except SessionNotFoundError as error:
        raise HTTPException(status_code=404, detail="Troubleshooting session not found.") from error
    return TroubleshootUnresolvedResponse(
        session_id=session.session_id,
        status=session.status,
        message="The issue is marked as unresolved.",
    )


@router.get("/troubleshoot/{session_id}/repair-shops", response_model=RepairShopSearchResponse)
def find_repair_shops(
    session_id: str,
    request: Request,
    principal: Annotated[AuthenticatedPrincipal | None, Depends(get_authenticated_principal)],
    limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
    service: Annotated[TroubleshootingService, Depends(get_troubleshooting_service)],
    latitude: Annotated[float | None, Query(ge=-90, le=90)] = None,
    longitude: Annotated[float | None, Query(ge=-180, le=180)] = None,
    pin_code: Annotated[str | None, Query(min_length=6, max_length=6)] = None,
    radius: Annotated[
        int,
        Query(ge=100, le=20_000, description="Search radius in meters (100-20000)."),
    ] = settings.repair_shops_default_radius_meters,
) -> RepairShopSearchResponse:
    """Search OpenStreetMap only after a fix failure or explicit unresolved confirmation."""
    _rate_limit(request, principal, limiter)
    if (latitude is None) != (longitude is None):
        raise HTTPException(status_code=400, detail="Latitude and longitude must be supplied together.")
    if (latitude is not None and pin_code is not None) or (
        latitude is None and (pin_code is None or not pin_code.strip())
    ):
        raise HTTPException(
            status_code=400,
            detail="Supply either both coordinates or a six-digit Indian PIN code.",
        )
    try:
        session = service.get_session(session_id, owner_id=_owner(principal))
    except SessionNotFoundError as error:
        raise HTTPException(status_code=404, detail="Troubleshooting session not found.") from error
    if session.demo_mode:
        raise HTTPException(
            status_code=409,
            detail="Repair-shop provider searches are disabled for demo sessions.",
        )
    if session.status not in {"failed", "unresolved"}:
        raise HTTPException(
            status_code=409,
            detail="Repair-shop search is available only for failed or unresolved sessions.",
        )
    try:
        with RepairShopService() as repair_shop_service:
            return repair_shop_service.search(
                session_id=session_id,
                latitude=latitude,
                longitude=longitude,
                pin_code=pin_code.strip() if pin_code is not None else None,
                radius_meters=radius,
            )
    except RepairShopLocationError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except RepairShopProviderError as error:
        raise HTTPException(
            status_code=502,
            detail="OpenStreetMap search is temporarily unavailable. Please try again later.",
        ) from error
