"""Models for registered, read-only diagnostics."""

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


RiskLevel = Literal["none", "low", "medium", "high"]
DiagnosticStatus = Literal["success", "failed", "not_supported", "unavailable"]


class Diagnostic(BaseModel):
    """Metadata for one developer-defined read-only diagnostic."""

    model_config = ConfigDict(extra="forbid")

    diagnostic_id: str
    name: str
    description: str
    category: str
    supported_platform: str
    risk_level: RiskLevel
    read_only: bool

    @field_validator("diagnostic_id", "name", "description", "category", "supported_platform")
    @classmethod
    def text_fields_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("diagnostic metadata fields must not be blank")
        return value

    @field_validator("read_only")
    @classmethod
    def diagnostic_must_be_read_only(cls, value: bool) -> bool:
        if not value:
            raise ValueError("diagnostics must be read-only")
        return value


class DiagnosticResult(BaseModel):
    """Sanitized, auditable result from one diagnostic execution."""

    model_config = ConfigDict(extra="forbid")

    diagnostic_id: str
    status: DiagnosticStatus
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    data: dict[str, object] = Field(default_factory=dict)
    message: str
    error: str | None = None
