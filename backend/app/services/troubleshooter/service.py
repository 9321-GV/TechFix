"""Application service for troubleshooting session lifecycle and decisions."""

import logging
import time
from fastapi import Request
from app.config import get_settings
from app.services.llm.service import get_chat_service
from app.services.fixes import create_default_registry
from app.services.fixes.executor import FixExecutor
from app.services.fixes.models import FixResult
from app.services.fixes.registry import FixNotFoundError, FixRegistry
from app.services.diagnostics.builtins import create_default_registry as create_diagnostic_registry
from app.services.diagnostics.executor import DiagnosticExecutor
from app.services.diagnostics.models import DiagnosticResult
from app.services.diagnostics.registry import DiagnosticRegistry
from app.services.rag.embeddings import HashingEmbeddingProvider
from app.services.rag.retriever import Retriever
from app.services.rag.vector_store import LocalVectorStore
from app.services.troubleshooter.agent import TroubleshootingAgent, TroubleshootingDecision
from app.services.troubleshooter.manager import TroubleshooterSessionManager
from app.services.troubleshooter.models import Observation, ProposedFix, TroubleshootingSession
from app.services.troubleshooter.models import VisualObservation
from app.services.troubleshooter.sqlite_repository import SQLiteSessionRepository
from app.services.media.models import ImageAnalysisResult
from app.services.media.service import ImageAnalysisService, get_image_analysis_service
from app.services.device.models import DeviceCollectionResult
from app.services.device.service import DeviceIdentityService, get_device_identity_service
from app.services.troubleshooter.component_scanner import ComponentScanResult, scan_problem_components

_logger = logging.getLogger("techfix.troubleshoot")


class InvalidFixApprovalError(Exception):
    """Raised when a proposed fix cannot be approved for a session."""

class InvalidDiagnosticRequestError(Exception):
    """Raised when a diagnostic cannot be requested for a session."""

class SessionCancellationError(Exception):
    """Raised when a session cannot be cancelled."""


class TroubleshootingService:
    """Coordinate manager state transitions and adaptive agent decisions."""

    def __init__(
        self,
        manager: TroubleshooterSessionManager,
        agent: TroubleshootingAgent,
        fix_registry: FixRegistry | None = None,
        fix_executor: FixExecutor | None = None,
        diagnostic_registry: DiagnosticRegistry | None = None,
        diagnostic_executor: DiagnosticExecutor | None = None,
        image_analysis_service: ImageAnalysisService | None = None,
        device_identity_service: DeviceIdentityService | None = None,
        session_expiry_minutes: int = 0,
    ) -> None:
        self._manager = manager
        self._agent = agent
        self._fix_registry = fix_registry or FixRegistry()
        self._fix_executor = fix_executor or FixExecutor(self._fix_registry)
        self._diagnostic_registry = diagnostic_registry or create_diagnostic_registry()
        self._diagnostic_executor = diagnostic_executor or DiagnosticExecutor(self._diagnostic_registry)
        self._image_analysis_service = image_analysis_service
        self._device_identity_service = device_identity_service
        self._session_expiry_minutes = session_expiry_minutes

    def _check_expiry(self, session_id: str) -> None:
        """Lazily expire a stale non-terminal session (pure state transition)."""
        if self._session_expiry_minutes > 0:
            self._manager.expire_if_stale(session_id, self._session_expiry_minutes)

    @staticmethod
    def _ensure_live_session(session: TroubleshootingSession) -> None:
        if session.demo_mode:
            raise InvalidDiagnosticRequestError(
                "Live diagnostics and actions are disabled for demo sessions."
            )

    def get_session(
        self,
        session_id: str,
        owner_id: str | None = None,
    ) -> TroubleshootingSession:
        """Return the current state of one session by ID."""
        self._check_expiry(session_id)
        return self._manager.get_session(session_id, owner_id=owner_id)

    def list_sessions(self) -> list[TroubleshootingSession]:
        """Return safe copies of all sessions (unfiltered, backward-compatible)."""
        return self._manager.list_sessions()

    def list_sessions_paginated(
        self,
        owner_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[TroubleshootingSession], int]:
        """Return (page, total) for the given owner/pagination parameters."""
        return self._manager.list_sessions_filtered(
            owner_id=owner_id, limit=limit, offset=offset
        )

    def cancel_session(
        self,
        session_id: str,
        owner_id: str | None = None,
    ) -> TroubleshootingSession:
        """Transition an active session to cancelled without executing anything."""
        self._check_expiry(session_id)
        session = self._manager.get_session(session_id, owner_id=owner_id)
        if session.status in {"resolved", "failed", "unresolved", "cancelled"}:
            raise SessionCancellationError(
                f"session cannot be cancelled because it is already {session.status}"
            )
        return self._manager.close_session(session_id, status="cancelled", owner_id=owner_id)

    def collect_device_for_session(
        self,
        session_id: str,
        owner_id: str | None = None,
    ) -> tuple[TroubleshootingSession, DeviceCollectionResult]:
        self._check_expiry(session_id)
        session = self._manager.get_session(session_id, owner_id=owner_id)
        self._ensure_live_session(session)
        if session.status in {"resolved", "failed", "unresolved", "cancelled"}:
            raise InvalidDiagnosticRequestError("session is not active")
        result = (self._device_identity_service or get_device_identity_service()).collect()
        if result.device_profile is not None:
            session = self._manager.update_device_profile(session_id, result.device_profile, owner_id=owner_id)
        return session, result

    def scan_device_and_components(
        self,
        session_id: str,
        owner_id: str | None = None,
    ) -> tuple[TroubleshootingSession, DeviceCollectionResult, ComponentScanResult, TroubleshootingDecision | None]:
        """Perform a problem-focused device and component health scan."""
        session, device_result = self.collect_device_for_session(session_id, owner_id=owner_id)

        # Build problem context from original problem and recent observations
        problem_parts = [session.original_problem]
        if session.observations:
            problem_parts.extend(o.content for o in session.observations[-3:])
        problem_context = " ".join(problem_parts).strip()

        # Run problem-focused component health analysis
        scan_result = scan_problem_components(
            problem_text=problem_context,
            executor=self._diagnostic_executor,
            device_profile=session.device_profile,
        )

        # Record diagnostic evidence in session
        for diag_res in scan_result.diagnostic_results:
            session = self._manager.add_diagnostic_result(session_id, diag_res, owner_id=owner_id)

        # Record scan summary observation
        scan_obs = Observation(
            content=f"Device scan completed ({scan_result.problem_category}): {scan_result.summary}",
            source="system",
        )
        session = self._manager.add_observation(session_id, scan_obs, owner_id=owner_id)

        # Ask agent for next adaptive step based on collected evidence
        decision = None
        try:
            decision = self._agent.next_step(session)
            session = self._apply_decision(session_id, decision, owner_id=owner_id)
        except Exception as err:
            _logger.warning("Could not compute next adaptive step after device scan: %s", err)

        # Connect confirmed diagnostic issue to proposed fix if agent didn't propose one
        if (
            (decision is None or decision.proposed_fix is None)
            and session.proposed_fix is None
            and scan_result.matching_fix_id
            and self._fix_registry.has_fix(scan_result.matching_fix_id)
        ):
            meta = self._fix_registry.get_fix(scan_result.matching_fix_id).metadata
            auto_proposed = ProposedFix(
                fix_id=meta.fix_id,
                name=meta.name,
                description=meta.description,
                risk_level=meta.risk_level,
                requires_confirmation=meta.requires_confirmation,
            )
            session = self._manager.update_session(
                session_id, owner_id=owner_id, proposed_fix=auto_proposed
            )

        return session, device_result, scan_result, decision


    def analyze_image_for_session(
        self,
        session_id: str,
        image_bytes: bytes,
        mime_type: str,
        owner_id: str | None = None,
    ) -> tuple[TroubleshootingSession, ImageAnalysisResult, TroubleshootingDecision]:
        self._check_expiry(session_id)
        session = self._manager.get_session(session_id, owner_id=owner_id)
        self._ensure_live_session(session)
        if session.status in {"resolved", "failed", "unresolved", "cancelled"}:
            raise InvalidDiagnosticRequestError("session is not active")
        analysis = (self._image_analysis_service or get_image_analysis_service()).analyze(image_bytes, mime_type)
        if analysis.status != "success":
            return session, analysis, TroubleshootingDecision(status="insufficient_information", reason="Image analysis did not produce usable evidence.")
        updated = self._manager.add_visual_observation(session_id, VisualObservation.from_analysis(analysis), owner_id=owner_id)
        decision = self._agent.next_step(updated)
        return self._apply_decision(session_id, decision, owner_id=owner_id), analysis, decision

    @property
    def image_max_size(self) -> int:
        return (self._image_analysis_service or get_image_analysis_service()).max_size

    def request_diagnostic(
        self,
        session_id: str,
        diagnostic_id: str,
        owner_id: str | None = None,
    ) -> tuple[TroubleshootingSession, DiagnosticResult, TroubleshootingDecision]:
        self._check_expiry(session_id)
        session = self._manager.get_session(session_id, owner_id=owner_id)
        self._ensure_live_session(session)
        if session.status in {"resolved", "failed", "unresolved", "cancelled"}:
            raise InvalidDiagnosticRequestError("session is not active")
        if session.proposed_diagnostic_id != diagnostic_id:
            raise InvalidDiagnosticRequestError("diagnostic was not proposed for this session")
        if not self._diagnostic_registry.has_diagnostic(diagnostic_id):
            raise InvalidDiagnosticRequestError("diagnostic is not available")
        result = self._diagnostic_executor.execute(diagnostic_id)
        self._manager.update_session(session_id, owner_id=owner_id, proposed_diagnostic_id=None)
        updated = self._manager.add_diagnostic_result(session_id, result, owner_id=owner_id)
        decision = self._agent.next_step(updated)
        return self._apply_decision(session_id, decision, owner_id=owner_id), result, decision

    def start(
        self,
        problem: str,
        owner_id: str | None = None,
    ) -> tuple[TroubleshootingSession, TroubleshootingDecision]:
        overall_start = time.monotonic()
        session = self._manager.create_session(problem, owner_id=owner_id)
        llm_start = time.monotonic()
        decision = self._agent.next_step(session)
        llm_ms = (time.monotonic() - llm_start) * 1000
        session = self._apply_decision(session.session_id, decision, owner_id=owner_id)
        total_ms = (time.monotonic() - overall_start) * 1000
        if _logger.isEnabledFor(logging.DEBUG):
            _logger.debug({
                "event": "troubleshoot_start",
                "session_id": session.session_id,
                "agent_llm_ms": round(llm_ms, 1),
                "total_ms": round(total_ms, 1),
                "status": decision.status,
            })
        return session, decision

    def start_demo_session(self, owner_id: str | None = None) -> TroubleshootingSession:
        """Create an owner-bound Wi-Fi demo session without invoking the agent."""
        session = self._manager.create_session(
            "Wi-Fi is connected but the internet is not working.",
            symptoms=["Wi-Fi connected", "Internet unavailable"],
            owner_id=owner_id,
            demo_mode=True,
        )
        if self._fix_registry.has_fix("wifi_adapter_restart"):
            fix = self._fix_registry.get_fix("wifi_adapter_restart").metadata
            session = self._manager.update_session(
                session.session_id,
                owner_id=owner_id,
                proposed_fix=ProposedFix(
                    fix_id=fix.fix_id,
                    name=fix.name,
                    description=fix.description,
                    risk_level=fix.risk_level,
                    requires_confirmation=fix.requires_confirmation,
                ),
            )
        return session

    def request_fix(
        self,
        session_id: str,
        owner_id: str | None = None,
    ) -> ProposedFix:
        """Return the currently proposed registered fix without executing it."""
        self._check_expiry(session_id)
        session = self._manager.get_session(session_id, owner_id=owner_id)
        if session.demo_mode:
            raise InvalidFixApprovalError(
                "Live fixes are disabled for demo sessions."
            )
        if session.status in {"resolved", "failed", "unresolved", "cancelled"}:
            raise InvalidFixApprovalError("closed sessions cannot request a fix")
        if session.proposed_fix is None:
            raise InvalidFixApprovalError("no fix has been proposed for this session")
        return session.proposed_fix

    def approve_fix(
        self,
        session_id: str,
        fix_id: str,
        confirmed: bool,
        owner_id: str | None = None,
        demo_mode: bool = False,
    ) -> tuple[TroubleshootingSession, FixResult, ProposedFix]:
        """Validate approval and simulate demo fixes or execute live fixes."""
        self._check_expiry(session_id)
        session = self._manager.get_session(session_id, owner_id=owner_id)
        if session.status in {"resolved", "failed", "unresolved", "cancelled"}:
            raise InvalidFixApprovalError("session is not active")
        if session.proposed_fix is None:
            raise InvalidFixApprovalError("no fix has been proposed for this session")
        if fix_id != session.proposed_fix.fix_id:
            raise InvalidFixApprovalError("requested fix does not match the proposed fix")
        try:
            registered = self._fix_registry.get_fix(fix_id)
        except FixNotFoundError as error:
            raise InvalidFixApprovalError("the proposed fix is no longer available") from error

        if session.demo_mode or demo_mode:
            if registered.metadata.requires_confirmation and not confirmed:
                result = FixResult(
                    fix_id=fix_id,
                    status="denied",
                    message="Explicit user confirmation is required for this fix.",
                )
            else:
                result = FixResult(
                    fix_id=fix_id,
                    status="simulated",
                    message=(
                        f"SIMULATED ONLY: {registered.metadata.name} was not executed, "
                        "and no verification was performed."
                    ),
                    details={
                        "simulated": True,
                        "action_executed": False,
                        "verification_performed": False,
                    },
                )
        else:
            result = self._fix_executor.execute(
                registered.metadata.fix_id, confirmed=confirmed
            )
        next_status = session.status
        if result.status == "success" and result.verification_result is True:
            next_status = "resolved"
        elif result.status == "failed" or result.verification_result is False:
            next_status = "failed"
        updated = self._manager.update_session(
            session_id, owner_id=owner_id, fix_result=result, status=next_status
        )
        return updated, result, session.proposed_fix

    def mark_unresolved(
        self,
        session_id: str,
        owner_id: str | None = None,
    ) -> TroubleshootingSession:
        """Record the user's explicit confirmation that the issue remains."""
        self._check_expiry(session_id)
        session = self._manager.get_session(session_id, owner_id=owner_id)
        if session.status in {"failed", "unresolved"}:
            return session
        if session.status == "resolved" or session.status == "cancelled":
            raise InvalidDiagnosticRequestError("closed sessions cannot be marked unresolved")
        return self._manager.close_session(
            session_id, status="unresolved", owner_id=owner_id
        )

    def respond(
        self,
        session_id: str,
        response: str,
        owner_id: str | None = None,
    ) -> tuple[TroubleshootingSession, TroubleshootingDecision]:
        overall_start = time.monotonic()
        self._check_expiry(session_id)
        session = self._manager.get_session(session_id, owner_id=owner_id)
        self._ensure_live_session(session)
        if session.current_step:
            self._manager.complete_step(session_id, owner_id=owner_id)
        self._manager.add_observation(session_id, Observation(content=response, source="user"), owner_id=owner_id)
        updated = self._manager.get_session(session_id, owner_id=owner_id)
        llm_start = time.monotonic()
        decision = self._agent.next_step(updated)
        llm_ms = (time.monotonic() - llm_start) * 1000
        applied = self._apply_decision(session_id, decision, owner_id=owner_id)
        total_ms = (time.monotonic() - overall_start) * 1000
        if _logger.isEnabledFor(logging.DEBUG):
            _logger.debug({
                "event": "troubleshoot_respond",
                "session_id": session_id,
                "agent_llm_ms": round(llm_ms, 1),
                "total_ms": round(total_ms, 1),
                "status": decision.status,
            })
        return applied, decision

    def _apply_decision(
        self,
        session_id: str,
        decision: TroubleshootingDecision,
        owner_id: str | None = None,
    ) -> TroubleshootingSession:
        session = self._manager.get_session(session_id, owner_id=owner_id)
        if decision.diagnosis:
            session = self._manager.update_diagnosis(
                session_id, decision.diagnosis, decision.candidate_causes, owner_id=owner_id
            )
        session = self._manager.update_session(
            session_id,
            owner_id=owner_id,
            proposed_fix=decision.proposed_fix,
            proposed_diagnostic_id=(decision.diagnostic_id if decision.status == "needs_diagnostic" else None),
            fix_result=None,
        )
        if decision.step:
            session = self._manager.update_session(session_id, owner_id=owner_id, current_step=decision.step)
        elif session.current_step:
            session = self._manager.update_session(session_id, owner_id=owner_id, current_step=None)
        return session


_session_manager: TroubleshooterSessionManager | None = None


def _get_session_manager() -> TroubleshooterSessionManager:
    """Return the application-scoped session manager backed by SQLite.

    The manager (and its underlying SQLiteSessionRepository) is created once
    per process and reused across requests so sessions survive between calls.
    Tests override ``get_troubleshooting_service`` via FastAPI dependency
    injection and supply their own manager, so this singleton is never used
    during the test suite.
    """
    global _session_manager
    if _session_manager is None:
        settings = get_settings()
        _session_manager = TroubleshooterSessionManager(
            repository=SQLiteSessionRepository(settings.session_db_path)
        )
    return _session_manager


def get_troubleshooting_service(request: Request) -> TroubleshootingService:
    """Return the application-scoped troubleshooting service."""
    from app.container import get_container
    return get_container(request).troubleshooting
