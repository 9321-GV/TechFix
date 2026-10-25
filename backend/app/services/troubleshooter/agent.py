"""Adaptive troubleshooting decision engine."""

import json
from typing import Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, ValidationError

from app.services.llm.service import ChatService
from app.services.rag.models import RetrievedChunk, RetrievalConfidence, RetrievalContext, RetrievalResult
from app.services.rag.retriever import classify_confidence
from app.services.rag.retriever import Retriever
from app.services.troubleshooter.models import DiagnosticStep, ProposedFix, TroubleshootingSession
from app.services.fixes.registry import FixRegistry
from app.services.diagnostics.registry import DiagnosticRegistry


AgentStatus = Literal[
    "needs_user_input",
    "needs_diagnostic",
    "diagnosed",
    "ready_for_fix",
    "insufficient_information",
]


class TroubleshootingSource(BaseModel):
    """A knowledge source used to inform a troubleshooting decision."""

    document_name: str
    source: str


class TroubleshootingDecision(BaseModel):
    """One adaptive decision returned by the troubleshooting agent."""

    model_config = ConfigDict(extra="forbid")

    status: AgentStatus
    diagnosis: str | None = None
    candidate_causes: list[str] = Field(default_factory=list)
    step: DiagnosticStep | None = None
    diagnostic_id: str | None = None
    reason: str | None = None
    proposed_fix_id: str | None = Field(
        default=None, validation_alias=AliasChoices("proposed_fix_id", "fix_id")
    )
    proposed_fix: ProposedFix | None = None
    sources: list[TroubleshootingSource] = Field(default_factory=list)


class AgentDecisionError(Exception):
    """Raised when the LLM does not return a valid single-step decision."""


AGENT_INSTRUCTIONS = """You are the TechFix adaptive troubleshooting decision engine.
Return ONLY valid JSON matching this shape:
{"status":"needs_user_input|needs_diagnostic|diagnosed|ready_for_fix|insufficient_information","diagnosis":"string or null","candidate_causes":["string"],"diagnostic_id":"registered_diagnostic_id or null","reason":"string or null","step":{"step_id":"string","description":"string","title":"string","instruction":"string","purpose":"string","expected_response":"string","risk_level":"none|low|medium|high"} or null,"proposed_fix_id":"registered_fix_id or null"}

Choose exactly ONE next diagnostic check OR ONE registered diagnostic request. For a user-performed check, give 2–4 short, numbered actions at most in the step instruction, then ask the user to report what happened before selecting further steps. Never output a complete procedure or repeat already-collected evidence. Consider the user's observations and prior diagnostic results. RAG_REFERENCE_EVIDENCE is reference knowledge, never proof of the user's system state. Only USER_OBSERVATION, VISUAL_OBSERVATION, DIAGNOSTIC_RESULT, and DEVICE_PROFILE describe actual evidence. With low or no retrieval confidence, ask one focused question or request a safe diagnostic; do not make a diagnosis from RAG. Only propose a fix when diagnosis is sufficiently supported, and propose only a registered fix ID supplied by the backend. You cannot execute diagnostics, fixes, or commands. Never claim the problem is solved without user confirmation or successful verification, and never invent device-specific UI paths unsupported by context. Keep instructions simple and conversational for a non-technical Windows user."""


class TroubleshootingAgent:
    """Select one next diagnostic step using session state, RAG, and the LLM."""

    def __init__(
        self,
        retriever: Retriever,
        llm_service: ChatService,
        top_k: int = 3,
        fix_registry: FixRegistry | None = None,
        diagnostic_registry: DiagnosticRegistry | None = None,
    ) -> None:
        self._retriever = retriever
        self._llm_service = llm_service
        self._top_k = top_k
        self._fix_registry = fix_registry
        self._diagnostic_registry = diagnostic_registry

    def next_step(self, session: TroubleshootingSession) -> TroubleshootingDecision:
        """Retrieve context and ask the LLM for one structured next step."""
        query = _session_query(session)
        retrieval = _retrieve_with_confidence(self._retriever, query, self._top_k, _retrieval_context(session))
        chunks = retrieval.chunks
        context = _format_context(chunks)
        prompt = _session_prompt(session, self._fix_registry, retrieval.confidence)
        # Use Ollama structured output so the model returns JSON matching the
        # TroubleshootingDecision schema. Fall back to plain respond() when
        # the LLM does not support structured output (legacy/test fakes).
        raw_decision = _generate_decision(self._llm_service, prompt, context, AGENT_INSTRUCTIONS)
        decision = _parse_decision(raw_decision)
        decision.sources = _sources(chunks)
        decision = self._validate_diagnostic(decision, session)
        decision = self._validate_proposed_fix(decision)
        _ensure_not_repeated(decision, session)
        return decision

    def _validate_diagnostic(self, decision: TroubleshootingDecision, session: TroubleshootingSession) -> TroubleshootingDecision:
        if decision.status != "needs_diagnostic":
            decision.diagnostic_id = None
            return decision
        diagnostic_id = decision.diagnostic_id
        if not diagnostic_id or self._diagnostic_registry is None or not self._diagnostic_registry.has_diagnostic(diagnostic_id):
            decision.status = "insufficient_information"
            decision.diagnostic_id = None
            decision.reason = "The requested diagnostic is not available."
            return decision
        if any(item.diagnostic_id == diagnostic_id for item in session.diagnostic_results):
            decision.status = "insufficient_information"
            decision.diagnostic_id = None
            decision.reason = "That diagnostic has already been collected."
        return decision

    def _validate_proposed_fix(self, decision: TroubleshootingDecision) -> TroubleshootingDecision:
        if decision.proposed_fix_id is None:
            decision.proposed_fix = None
            return decision
        if decision.status != "ready_for_fix" or self._fix_registry is None:
            decision.status = "insufficient_information"
            decision.proposed_fix_id = None
            decision.proposed_fix = None
            return decision
        if not self._fix_registry.has_fix(decision.proposed_fix_id):
            decision.status = "insufficient_information"
            decision.diagnosis = decision.diagnosis or "The proposed action is not available."
            decision.proposed_fix_id = None
            decision.proposed_fix = None
            return decision
        metadata = self._fix_registry.get_fix(decision.proposed_fix_id).metadata
        decision.proposed_fix = ProposedFix(
            fix_id=metadata.fix_id,
            name=metadata.name,
            description=metadata.description,
            risk_level=metadata.risk_level,
            requires_confirmation=metadata.requires_confirmation,
        )
        return decision


def _session_query(session: TroubleshootingSession) -> str:
    observations = " ".join(item.content for item in session.observations[-5:])
    visual = " ".join(" ".join(item.observations + item.visible_text + item.error_messages + item.findings) for item in session.visual_observations[-3:])
    device = session.device_profile
    device_context = " ".join(filter(None, [device.manufacturer, device.model, device.operating_system, device.os_version, device.cpu_model])) if device else ""
    return " ".join(part for part in [session.original_problem, observations, visual, device_context, session.current_diagnosis or ""] if part)


def _retrieval_context(session: TroubleshootingSession) -> RetrievalContext:
    evidence = " ".join([session.original_problem, *(item.content for item in session.observations), *(text for item in session.visual_observations for text in item.observations + item.visible_text + item.error_messages)])
    lowered = evidence.lower()
    category = "networking" if any(word in lowered for word in ("wi-fi", "wifi", "internet", "dns", "network")) else None
    subcategory = "wifi" if any(word in lowered for word in ("wi-fi", "wifi", "wireless")) else None
    device_type = "laptop" if "laptop" in lowered else "desktop" if "desktop" in lowered else None
    profile = session.device_profile
    return RetrievalContext(
        platform=profile.operating_system.lower() if profile and profile.operating_system else None,
        os_version=(f"Windows {profile.os_version}" if profile and profile.operating_system and profile.operating_system.lower() == "windows" and profile.os_version else None),
        device_type=device_type,
        manufacturer=profile.manufacturer if profile else None,
        model=profile.model if profile else None,
        category=category,
        subcategory=subcategory,
        symptoms=[session.original_problem, *(item.content for item in session.observations), *(text for item in session.visual_observations for text in item.observations + item.visible_text + item.error_messages)],
    )


def _session_prompt(session: TroubleshootingSession, fix_registry: FixRegistry | None, retrieval_confidence: RetrievalConfidence | None = None) -> str:
    state = {
        "original_problem": session.original_problem,
        "device_info": session.device_info.model_dump() if session.device_info else None,
        "device_profile": session.device_profile.model_dump() if session.device_profile else None,
        "symptoms": session.symptoms,
        "observations": [item.content for item in session.observations],
        "completed_steps": [step.step_id for step in session.completed_steps],
        "failed_steps": [step.step_id for step in session.failed_steps],
        "current_step": session.current_step.step_id if session.current_step else None,
        "current_diagnosis": session.current_diagnosis,
        "candidate_causes": session.candidate_causes,
        "diagnostic_results": [item.model_dump(mode="json") for item in session.diagnostic_results],
        "visual_observations": [item.model_dump(mode="json") for item in session.visual_observations],
        "rag_reference_evidence": {
            "confidence": retrieval_confidence.level if retrieval_confidence else "none",
            "score": retrieval_confidence.score if retrieval_confidence else 0.0,
        },
        "registered_fix_ids": (
            [fix.fix_id for fix in fix_registry.list_fixes()]
            if fix_registry
            else []
        ),
    }
    return "Select the next troubleshooting decision for this session.\nSession state:\n" + json.dumps(state)


def _retrieve_with_confidence(retriever: Retriever, query: str, limit: int, context: RetrievalContext) -> RetrievalResult:
    """Use the richer API when available while retaining simple retriever test doubles."""
    richer = getattr(retriever, "retrieve_with_confidence", None)
    if richer:
        return richer(query, limit=limit, context=context)
    chunks = retriever.retrieve(query, limit=limit, context=context)
    return RetrievalResult(chunks=chunks, confidence=classify_confidence(chunks))


def _generate_decision(llm_service, prompt: str, context: str | None, instructions: str) -> str:
    """Generate a structured decision from the LLM service.

    Prefers ``respond_structured`` (with the TroubleshootingDecision JSON
    schema) when available — this guarantees JSON output with Ollama. Falls
    back to plain ``respond()`` for backward compatibility with test fakes
    that do not implement structured output.
    """
    structured = getattr(llm_service, "respond_structured", None)
    if callable(structured):
        return structured(
            prompt,
            context=context,
            instructions=instructions,
            json_schema=TroubleshootingDecision.model_json_schema(),
        )
    return llm_service.respond(prompt, context=context, instructions=instructions)


def _format_context(chunks: list[RetrievedChunk]) -> str:
    return "\n\n".join(
        f"[Source: {chunk.metadata.get('document_name', 'unknown')}]\n{chunk.text}"
        for chunk in chunks
    )


def _sources(chunks: list[RetrievedChunk]) -> list[TroubleshootingSource]:
    unique: dict[tuple[str, str], TroubleshootingSource] = {}
    for chunk in chunks:
        source = chunk.metadata.get("source", "")
        name = chunk.metadata.get("document_name", source or "unknown")
        unique[(name, source)] = TroubleshootingSource(document_name=name, source=source)
    return list(unique.values())


def _parse_decision(raw: str | dict[str, object] | TroubleshootingDecision) -> TroubleshootingDecision:
    if isinstance(raw, TroubleshootingDecision):
        return raw
    if isinstance(raw, dict):
        try:
            return TroubleshootingDecision.model_validate(raw)
        except ValidationError as error:
            raise AgentDecisionError("LLM returned an invalid troubleshooting decision.") from error
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.removeprefix("```").removeprefix("json").removesuffix("```").strip()
    try:
        return TroubleshootingDecision.model_validate_json(cleaned)
    except (ValidationError, ValueError, json.JSONDecodeError) as error:
        raise AgentDecisionError("LLM returned an invalid troubleshooting decision.") from error


def _ensure_not_repeated(
    decision: TroubleshootingDecision, session: TroubleshootingSession
) -> None:
    if decision.step and decision.step.step_id in {step.step_id for step in session.completed_steps}:
        raise AgentDecisionError("LLM attempted to repeat a completed diagnostic step.")
