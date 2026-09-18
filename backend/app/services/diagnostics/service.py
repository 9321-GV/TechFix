"""Internal service facade for executing registered diagnostics."""

from app.services.diagnostics.builtins import create_default_registry
from app.services.diagnostics.executor import DiagnosticExecutor
from app.services.diagnostics.models import DiagnosticResult
from app.services.diagnostics.registry import DiagnosticRegistry


class DiagnosticService:
    """Expose diagnostic execution without coupling callers to registry internals."""

    def __init__(self, executor: DiagnosticExecutor) -> None:
        self._executor = executor

    def execute(self, diagnostic_id: str) -> DiagnosticResult:
        """Execute one registered diagnostic by ID."""
        return self._executor.execute(diagnostic_id)


def get_diagnostic_service() -> DiagnosticService:
    """Create the default diagnostic service."""
    registry = create_default_registry()
    return DiagnosticService(DiagnosticExecutor(registry))
