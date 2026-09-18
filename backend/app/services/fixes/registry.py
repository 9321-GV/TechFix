"""Registry for explicitly approved fixes and their bound implementations."""

from collections.abc import Callable
from dataclasses import dataclass

from app.services.fixes.models import Fix
from app.services.fixes.types import ActionOutcome


Action = Callable[[], ActionOutcome]
Verification = Callable[[], bool]


@dataclass(frozen=True)
class RegisteredFix:
    metadata: Fix
    action: Action
    verification: Verification | None = None


class FixNotFoundError(KeyError):
    """Raised when a fix ID is not registered."""


class FixAlreadyRegisteredError(ValueError):
    """Raised when a fix ID is registered more than once."""


class FixRegistry:
    """Store only developer-provided action callables keyed by approved metadata."""

    def __init__(self) -> None:
        self._fixes: dict[str, RegisteredFix] = {}

    def register_fix(
        self,
        fix: Fix,
        action: Action,
        verification: Verification | None = None,
    ) -> None:
        """Register one approved fix implementation; duplicate IDs are rejected."""
        if fix.fix_id in self._fixes:
            raise FixAlreadyRegisteredError(f"fix already registered: {fix.fix_id}")
        self._fixes[fix.fix_id] = RegisteredFix(
            metadata=fix, action=action, verification=verification
        )

    def get_fix(self, fix_id: str) -> RegisteredFix:
        """Retrieve a registered fix and its bound implementation."""
        try:
            return self._fixes[fix_id]
        except KeyError as error:
            raise FixNotFoundError(f"fix not found: {fix_id}") from error

    def list_fixes(self) -> list[Fix]:
        """List registered fix metadata without exposing implementation callables."""
        return [registered.metadata for registered in self._fixes.values()]

    def has_fix(self, fix_id: str) -> bool:
        """Return whether an approved fix ID is registered."""
        return fix_id in self._fixes
