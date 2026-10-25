"""API schemas for troubleshooting sessions."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.services.troubleshooter.agent import AgentStatus, TroubleshootingSource
from app.services.fixes.models import FixResult, FixStatus
from app.services.troubleshooter.models import DeviceInfo, DiagnosticStep, ProposedFix, SessionStatus
from app.services.diagnostics.models import DiagnosticResult
from app.services.media.models import ImageAnalysisResult
from app.services.device.models import DeviceCollectionResult, DeviceProfile


class TroubleshootStartRequest(BaseModel):
    """Request body for POST /api/troubleshoot/start.

    ``owner_id`` is intentionally absent.  Phase 16 derives the owner from
    the authenticated principal so the client cannot spoof another user's
    identity by supplying ``owner_id`` in the request body.
    """

    problem: str

    @field_validator("problem")
    @classmethod
    def problem_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("problem must not be empty")
        return value


class TroubleshootRespondRequest(BaseModel):
    response: str

    @field_validator("response")
    @classmethod
    def response_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("response must not be empty")
        return value


class TroubleshootResponse(BaseModel):
    session_id: str
    status: AgentStatus
    diagnosis: str | None = None
    step: DiagnosticStep | None = None
    proposed_diagnostic_id: str | None = None
    sources: list[TroubleshootingSource] = Field(default_factory=list)
    proposed_fix: ProposedFix | None = None


class TroubleshootDemoResponse(BaseModel):
    session_id: str
    status: SessionStatus
    demo_mode: Literal[True] = True


class TroubleshootDiagnosticRequest(BaseModel):
    model_config = {"extra": "forbid"}
    diagnostic_id: str

    @field_validator("diagnostic_id")
    @classmethod
    def diagnostic_id_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("diagnostic_id must not be empty")
        return value

class TroubleshootDiagnosticResponse(TroubleshootResponse):
    diagnostic_result: DiagnosticResult

class TroubleshootImageResponse(TroubleshootResponse):
    image_analysis: ImageAnalysisResult

from app.services.troubleshooter.component_scanner import ComponentCheck

class TroubleshootDeviceResponse(BaseModel):
    session_id: str
    device_profile: DeviceProfile | None = None
    status: str
    decision_status: AgentStatus | None = None
    proposed_diagnostic_id: str | None = None
    error: str | None = None
    problem_category: str | None = None
    component_checks: list[ComponentCheck] = Field(default_factory=list)
    summary: str | None = None
    recommended_next_step: str | None = None
    step: DiagnosticStep | None = None
    proposed_fix: ProposedFix | None = None


class TroubleshootFixApprovalRequest(BaseModel):
    """Explicit approval for the currently proposed registered fix."""

    model_config = {"extra": "forbid"}

    fix_id: str
    confirmed: bool
    demo_mode: bool = False

    @field_validator("fix_id")
    @classmethod
    def fix_id_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("fix_id must not be empty")
        return value


class VerificationResponse(BaseModel):
    passed: bool | None


class TroubleshootFixApprovalResponse(BaseModel):
    session_id: str
    status: SessionStatus
    message: str
    fix: ProposedFix
    execution_status: FixStatus
    verification: VerificationResponse
    details: dict[str, object] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Phase 13 — Session retrieval, listing and cancellation
# ---------------------------------------------------------------------------

class TroubleshootSessionDetailResponse(BaseModel):
    """Full safe session state for a single-session GET response."""

    session_id: str
    status: SessionStatus
    original_problem: str
    owner_id: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    device_info: "DeviceInfo | None" = None
    device_profile: DeviceProfile | None = None
    symptoms: list[str] = Field(default_factory=list)
    observations: list[str] = Field(default_factory=list)
    completed_steps: list[DiagnosticStep] = Field(default_factory=list)
    failed_steps: list[DiagnosticStep] = Field(default_factory=list)
    current_step: DiagnosticStep | None = None
    current_diagnosis: str | None = None
    candidate_causes: list[str] = Field(default_factory=list)
    diagnostic_results: list[DiagnosticResult] = Field(default_factory=list)
    proposed_fix: ProposedFix | None = None
    fix_result: "FixResult | None" = None
    visual_observation_count: int = 0
    # Raw image bytes are never stored in sessions and therefore never exposed.


class TroubleshootSessionSummary(BaseModel):
    """High-level session summary for list responses — no diagnostic detail.

    Includes owner_id and lifecycle timestamps (Phase 15) so clients can
    render ownership information and sort/display by recency.
    """

    session_id: str
    status: SessionStatus
    original_problem: str
    owner_id: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    observation_count: int = 0
    diagnostic_result_count: int = 0
    visual_observation_count: int = 0


class TroubleshootSessionListResponse(BaseModel):
    """Paginated collection of session summaries (Phase 15).

    Ordering: updated_at DESC, session_id DESC (deterministic).

    ``owner_id`` is an application-level ownership boundary, not an
    authentication mechanism.  A future authentication layer can derive it
    from the authenticated principal.
    """

    items: list[TroubleshootSessionSummary] = Field(default_factory=list)
    limit: int
    offset: int
    total: int
    has_more: bool


class TroubleshootCancelResponse(BaseModel):
    """Confirmation that a session has been cancelled."""

    session_id: str
    status: SessionStatus
    message: str


class TroubleshootUnresolvedResponse(BaseModel):
    session_id: str
    status: SessionStatus
    message: str
