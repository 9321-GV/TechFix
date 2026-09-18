"""Internal action result type for diagnostics."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class DiagnosticOutcome:
    """Structured data returned by a predefined diagnostic function."""

    message: str
    data: dict[str, object] = field(default_factory=dict)
