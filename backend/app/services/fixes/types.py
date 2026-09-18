"""Internal types shared by controlled fix implementations."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ActionOutcome:
    """Non-sensitive details returned by a predefined action."""

    message: str
    details: dict[str, object] = field(default_factory=dict)
