"""Shared test fixtures and fakes for the TechFix test suite.

These helpers are imported by multiple test modules.  Collecting them here
avoids the copy-paste pattern that existed across Phase 13–19 test files.

All fakes are deterministic and make no real I/O calls.
"""

from __future__ import annotations

import json

from app.services.media.models import ImageAnalysisResult
from app.services.rag.models import RetrievalConfidence, RetrievalResult


# ---------------------------------------------------------------------------
# Canonical good analysis result used as the default fake analyzer output
# ---------------------------------------------------------------------------

GOOD_ANALYSIS = ImageAnalysisResult(
    status="success",
    observations=["Wi-Fi icon shows limited connectivity"],
    visible_text=["Connected, No Internet"],
    ui_elements=["system tray"],
    error_messages=[],
    device_clues=[],
    findings=["Possible DNS issue"],
)

# ---------------------------------------------------------------------------
# Frame magic bytes
# ---------------------------------------------------------------------------

JPEG_MAGIC = b"\xff\xd8\xff\xe0" + b"\x00" * 20
PNG_MAGIC = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
WEBP_MAGIC = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 4


# ---------------------------------------------------------------------------
# Shared fake implementations
# ---------------------------------------------------------------------------

class FakeRetriever:
    """Fake RAG retriever — always returns empty results."""

    def retrieve(self, query, limit=3, context=None):
        return []

    def retrieve_with_confidence(self, query, limit=3, context=None):
        return RetrievalResult(
            chunks=[],
            confidence=RetrievalConfidence(level="none", score=0.0),
        )


class FakeLLM:
    """Fake LLM that records calls and returns a fixed needs_user_input response."""

    def __init__(self, response: dict | None = None) -> None:
        self.calls: list[str] = []
        self._response = response or {
            "status": "needs_user_input",
            "step": {"step_id": "check_settings", "description": "Check settings"},
        }

    def respond(self, message: str, context=None, instructions=None) -> str:
        self.calls.append(message)
        return json.dumps(self._response)

    def respond_structured(self, message: str, context=None, instructions=None, json_schema=None) -> str:
        self.calls.append(message)
        return json.dumps(self._response)


class FakeAnalyzer:
    """Fake image/media analyzer — records calls and returns GOOD_ANALYSIS."""

    def __init__(
        self,
        result: ImageAnalysisResult = GOOD_ANALYSIS,
        error: Exception | None = None,
    ) -> None:
        self.calls: list[tuple[int, str]] = []
        self._result = result
        self._error = error

    def analyze(self, image_bytes: bytes, mime_type: str) -> ImageAnalysisResult:
        self.calls.append((len(image_bytes), mime_type))
        if self._error:
            raise self._error
        return self._result


class BlockingAnalyzer:
    """Analyzer that raises AssertionError if called — for unauthorized-path tests."""

    def analyze(self, image_bytes: bytes, mime_type: str) -> ImageAnalysisResult:
        raise AssertionError("Analyzer must NOT be called in this code path")


class BlockingLLM:
    """LLM that raises AssertionError if called — for unauthorized-path tests."""

    def respond(self, message: str, context=None, instructions=None) -> str:
        raise AssertionError("LLM must NOT be called in this code path")


# ---------------------------------------------------------------------------
# TroubleshootingService builder
# ---------------------------------------------------------------------------

def make_troubleshooting_service(
    llm: object | None = None,
    manager=None,
    analyzer: object | None = None,
):
    """Build a full TroubleshootingService with all fake dependencies.

    Parameters
    ----------
    llm:
        LLM fake to use.  Defaults to ``FakeLLM()``.
    manager:
        ``TroubleshooterSessionManager`` instance.  If ``None``, creates a
        fresh in-memory manager.
    analyzer:
        Image analyzer fake.  Defaults to ``FakeAnalyzer()``.

    Returns
    -------
    TroubleshootingService
        Fully wired service ready for use in tests.
    """
    from app.services.diagnostics.builtins import create_default_registry as create_diag_registry
    from app.services.diagnostics.executor import DiagnosticExecutor
    from app.services.fixes import create_default_registry as create_fix_registry
    from app.services.fixes.executor import FixExecutor
    from app.services.media.service import ImageAnalysisService
    from app.services.troubleshooter.agent import TroubleshootingAgent
    from app.services.troubleshooter.manager import TroubleshooterSessionManager
    from app.services.troubleshooter.service import TroubleshootingService

    fix_registry = create_fix_registry()
    diagnostic_registry = create_diag_registry()
    used_manager = manager or TroubleshooterSessionManager()
    used_llm = llm or FakeLLM()
    used_analyzer = analyzer or FakeAnalyzer()

    agent = TroubleshootingAgent(
        FakeRetriever(),
        used_llm,
        fix_registry=fix_registry,
        diagnostic_registry=diagnostic_registry,
    )

    image_svc = ImageAnalysisService(
        used_analyzer,
        max_size=2 * 1024 * 1024,
        supported_types=("image/png", "image/jpeg", "image/webp"),
    )

    return TroubleshootingService(
        manager=used_manager,
        agent=agent,
        fix_registry=fix_registry,
        fix_executor=FixExecutor(fix_registry, platform_detector=lambda: True),
        diagnostic_registry=diagnostic_registry,
        diagnostic_executor=DiagnosticExecutor(
            diagnostic_registry, platform_detector=lambda: True
        ),
        image_analysis_service=image_svc,
    )
