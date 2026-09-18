"""Safe executor for registered read-only diagnostics."""

from collections.abc import Callable
from datetime import datetime, timezone

from app.services.diagnostics.models import DiagnosticResult
from app.services.diagnostics.platform import is_windows
from app.services.diagnostics.registry import DiagnosticNotFoundError, DiagnosticRegistry


class DiagnosticExecutor:
    """Execute only registered diagnostic callables with no command input."""

    def __init__(
        self,
        registry: DiagnosticRegistry,
        platform_detector: Callable[[], bool] = is_windows,
    ) -> None:
        self._registry = registry
        self._platform_detector = platform_detector

    def execute(self, diagnostic_id: str) -> DiagnosticResult:
        """Run one registered diagnostic and return sanitized structured data."""
        timestamp = datetime.now(timezone.utc)
        try:
            registered = self._registry.get_diagnostic(diagnostic_id)
        except DiagnosticNotFoundError:
            return DiagnosticResult(
                diagnostic_id=diagnostic_id,
                status="unavailable",
                message="The requested diagnostic is not available.",
                timestamp=timestamp,
            )

        diagnostic = registered.metadata
        if diagnostic.supported_platform.lower() == "windows" and not self._platform_detector():
            return DiagnosticResult(
                diagnostic_id=diagnostic_id,
                status="not_supported",
                message="This diagnostic is supported only on Windows.",
                timestamp=timestamp,
            )
        try:
            outcome = registered.action()
            return DiagnosticResult(
                diagnostic_id=diagnostic_id,
                status="success",
                message=outcome.message,
                data=outcome.data,
                timestamp=timestamp,
            )
        except Exception as error:
            return DiagnosticResult(
                diagnostic_id=diagnostic_id,
                status="failed",
                message="The predefined diagnostic could not be completed.",
                error=type(error).__name__,
                timestamp=timestamp,
            )
