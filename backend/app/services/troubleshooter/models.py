"""Pydantic models for adaptive troubleshooting session state."""

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.services.fixes.models import FixResult
from app.services.diagnostics.models import DiagnosticResult
from app.services.media.models import ImageAnalysisResult
from app.services.device.models import DeviceProfile


SessionStatus = Literal["active", "diagnosed", "resolved", "failed", "unresolved", "cancelled"]
TerminalStatus = Literal["resolved", "failed", "unresolved", "cancelled"]


class DeviceInfo(BaseModel):
    """Optional device details collected during a troubleshooting session."""

    model_config = ConfigDict(extra="forbid")

    manufacturer: str | None = None
    model: str | None = None
    operating_system: str | None = None
    os_version: str | None = None


class DiagnosticStep(BaseModel):
    """A diagnostic action that can be completed or marked as failed."""

    model_config = ConfigDict(extra="forbid")

    step_id: str
    description: str | None = None
    title: str | None = None
    instruction: str | None = None
    purpose: str | None = None
    expected_response: str | None = None
    risk_level: Literal["none", "low", "medium", "high"] = "none"

    @field_validator("step_id", "description")
    @classmethod
    def values_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("diagnostic step values must not be blank")
        return value


class Observation(BaseModel):
    """A user- or system-reported observation from a diagnostic step."""

    model_config = ConfigDict(extra="forbid")

    content: str
    source: str | None = None
    observed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("content")
    @classmethod
    def content_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("observation content must not be blank")
        return value


class ProposedFix(BaseModel):
    """A registered fix proposed for explicit user approval."""

    model_config = ConfigDict(extra="forbid")

    fix_id: str
    name: str
    description: str
    risk_level: Literal["none", "low", "medium", "high"]
    requires_confirmation: bool

    @field_validator("fix_id", "name", "description")
    @classmethod
    def fix_text_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("proposed fix text must not be blank")
        return value

class VisualObservation(BaseModel):
    """Sanitized visual evidence retained without the original image bytes."""
    model_config = ConfigDict(extra="forbid")
    source_type: Literal["image"] = "image"
    observations: list[str] = Field(default_factory=list)
    visible_text: list[str] = Field(default_factory=list)
    error_messages: list[str] = Field(default_factory=list)
    device_clues: list[str] = Field(default_factory=list)
    ui_elements: list[str] = Field(default_factory=list)
    findings: list[str] = Field(default_factory=list)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @classmethod
    def from_analysis(cls, result: ImageAnalysisResult) -> "VisualObservation":
        return cls(**result.model_dump(exclude={"status"}))


class TroubleshootingSession(BaseModel):
    """All state needed to continue one troubleshooting conversation."""

    model_config = ConfigDict(extra="forbid")

    session_id: str
    original_problem: str
    # ------------------------------------------------------------------
    # Phase 15 lifecycle fields
    # ------------------------------------------------------------------
    owner_id: str | None = None
    """Opaque application-level ownership identifier.

    Not an authentication token or credential — just an identifier that lets
    callers distinguish their own sessions.  A future authentication layer
    can derive this from the authenticated principal.
    """
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    """Set once at session creation and never mutated."""
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    """Refreshed on every meaningful state mutation."""
    # ------------------------------------------------------------------
    device_info: DeviceInfo | None = None
    device_profile: DeviceProfile | None = None
    symptoms: list[str] = Field(default_factory=list)
    observations: list[Observation] = Field(default_factory=list)
    completed_steps: list[DiagnosticStep] = Field(default_factory=list)
    failed_steps: list[DiagnosticStep] = Field(default_factory=list)
    current_step: DiagnosticStep | None = None
    current_diagnosis: str | None = None
    candidate_causes: list[str] = Field(default_factory=list)
    proposed_fix: ProposedFix | None = None
    proposed_diagnostic_id: str | None = None
    fix_result: FixResult | None = None
    diagnostic_results: list[DiagnosticResult] = Field(default_factory=list)
    visual_observations: list[VisualObservation] = Field(default_factory=list)
    demo_mode: bool = False
    status: SessionStatus = "active"

    @field_validator("session_id", "original_problem")
    @classmethod
    def required_text_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("session_id and original_problem must not be blank")
        return value
