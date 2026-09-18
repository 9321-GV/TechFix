"""Media analysis endpoint.

Phase 17 authentication / Phase 18 rate limiting — see chat.py for pattern.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status

from app.models.errors import ApiError
from app.services.auth.models import AuthenticatedPrincipal
from app.services.auth.service import get_authenticated_principal
from app.services.llm.exceptions import LLMConfigurationError, LLMProviderError
from app.services.media.models import ImageAnalysisResult
from app.services.media.service import (
    ImageAnalysisService,
    MediaValidationError,
    get_image_analysis_service,
)
from app.services.ratelimit.interfaces import RateLimiter
from app.services.ratelimit.service import enforce_rate_limit, get_rate_limiter

router = APIRouter(prefix="/media", tags=["media"])


@router.post(
    "/image/analyze",
    response_model=ImageAnalysisResult,
    summary="Analyse a screenshot or image",
    description=(
        "Upload a PNG, JPEG, or WebP image (up to ``MAX_IMAGE_UPLOAD_SIZE`` bytes). "
        "Returns structured visual observations. The image is never stored — "
        "only the structured result is returned. Requires authentication when "
        "``AUTH_ENABLED=true``."
    ),
    responses={
        200: {"description": "Structured image analysis result."},
        400: {"model": ApiError, "description": "Missing filename or unsupported image type."},
        401: {"model": ApiError, "description": "Missing or invalid credentials."},
        413: {"model": ApiError, "description": "Image exceeds the maximum upload size."},
        429: {"model": ApiError, "description": "Rate limit exceeded."},
        502: {"model": ApiError, "description": "Vision provider error."},
        503: {"model": ApiError, "description": "LLM provider not configured."},
    },
)
async def analyze_image(
    request: Request,
    file: Annotated[UploadFile, File(...)],
    service: Annotated[ImageAnalysisService, Depends(get_image_analysis_service)],
    principal: Annotated[AuthenticatedPrincipal | None, Depends(get_authenticated_principal)],
    limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> ImageAnalysisResult:
    """Analyse an uploaded image and return structured visual observations.

    Requires authentication when ``AUTH_ENABLED=true``.
    Subject to rate limiting when ``RATE_LIMIT_ENABLED=true``.
    """
    # Rate limiting — enforced before reading the file or calling the analyzer
    from app.config import settings
    if settings.rate_limit_enabled:
        enforce_rate_limit(
            request=request,
            principal=principal,
            endpoint="media",
            limiter=limiter,
            limit=settings.media_rate_limit,
            window_seconds=settings.rate_limit_window_seconds,
        )

    if not file.filename:
        raise HTTPException(status_code=400, detail="An image file is required.")
    try:
        data = await file.read(service.max_size + 1)
        return service.analyze(data, file.content_type or "")
    except MediaValidationError as error:
        code = status.HTTP_413_CONTENT_TOO_LARGE if "maximum" in str(error) else status.HTTP_400_BAD_REQUEST
        raise HTTPException(status_code=code, detail=str(error)) from error
    except LLMConfigurationError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="LLM provider is not configured.",
        ) from error
    except LLMProviderError as error:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Image analysis provider could not process the image.",
        ) from error
