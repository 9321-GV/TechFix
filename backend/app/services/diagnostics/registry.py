"""Registry for explicitly approved read-only diagnostic functions."""

from collections.abc import Callable
from dataclasses import dataclass

from app.services.diagnostics.models import Diagnostic
from app.services.diagnostics.types import DiagnosticOutcome


Action = Callable[[], DiagnosticOutcome]


@dataclass(frozen=True)
class RegisteredDiagnostic:
    metadata: Diagnostic
    action: Action


class DiagnosticNotFoundError(KeyError):
    """Raised when a diagnostic ID is not registered."""


class DiagnosticAlreadyRegisteredError(ValueError):
    """Raised when a diagnostic ID is registered more than once."""


class DiagnosticRegistry:
    """Store only developer-defined read-only diagnostic callables."""

    def __init__(self) -> None:
        self._diagnostics: dict[str, RegisteredDiagnostic] = {}

    def register_diagnostic(self, diagnostic: Diagnostic, action: Action) -> None:
        """Register one read-only diagnostic and reject duplicate IDs."""
        if diagnostic.diagnostic_id in self._diagnostics:
            raise DiagnosticAlreadyRegisteredError(
                f"diagnostic already registered: {diagnostic.diagnostic_id}"
            )
        self._diagnostics[diagnostic.diagnostic_id] = RegisteredDiagnostic(diagnostic, action)

    def get_diagnostic(self, diagnostic_id: str) -> RegisteredDiagnostic:
        """Retrieve a registered diagnostic and its bound callable."""
        try:
            return self._diagnostics[diagnostic_id]
        except KeyError as error:
            raise DiagnosticNotFoundError(f"diagnostic not found: {diagnostic_id}") from error

    def list_diagnostics(self) -> list[Diagnostic]:
        """List diagnostic metadata without exposing action callables."""
        return [item.metadata for item in self._diagnostics.values()]

    def has_diagnostic(self, diagnostic_id: str) -> bool:
        """Return whether a diagnostic ID is registered."""
        return diagnostic_id in self._diagnostics
