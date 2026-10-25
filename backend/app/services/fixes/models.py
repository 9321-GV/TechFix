"""Models for the controlled fix library."""

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


RiskLevel = Literal["none", "low", "medium", "high"]
FixStatus = Literal["success", "failed", "denied", "unavailable", "not_supported", "simulated"]


class Fix(BaseModel):
    """Metadata for one explicitly approved, developer-defined action."""

    model_config = ConfigDict(extra="forbid")

    fix_id: str
    name: str
    description: str
    category: str
    risk_level: RiskLevel
    requires_confirmation: bool
    supported_platform: str
    verification_method: str

    @field_validator(
        "fix_id", "name", "description", "category", "supported_platform", "verification_method"
    )
    @classmethod
    def text_fields_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("fix metadata fields must not be blank")
        return value


class FixResult(BaseModel):
    """Auditable outcome of an attempted registered fix."""

    model_config = ConfigDict(extra="forbid")

    fix_id: str
    status: FixStatus
    message: str
    details: dict[str, object] = Field(default_factory=dict)
    verification_result: bool | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
