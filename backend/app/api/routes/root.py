"""Root API endpoint."""

from fastapi import APIRouter
from pydantic import BaseModel

from app.config import settings


router = APIRouter(tags=["root"])


class RootResponse(BaseModel):
    message: str
    version: str


@router.get(
    "/",
    response_model=RootResponse,
    summary="API information",
    description="Returns the API name and version. Unauthenticated.",
)
def root() -> RootResponse:
    """Welcome callers to the TechFix API."""
    return RootResponse(message="Welcome to TechFix API", version=settings.app_version)
