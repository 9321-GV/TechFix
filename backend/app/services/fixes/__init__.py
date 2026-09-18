"""Controlled, developer-defined fix library."""

from app.services.fixes.builtins import create_default_registry
from app.services.fixes.executor import FixExecutor
from app.services.fixes.models import Fix, FixResult
from app.services.fixes.registry import (
    FixAlreadyRegisteredError,
    FixNotFoundError,
    FixRegistry,
)

__all__ = [
    "Fix",
    "FixAlreadyRegisteredError",
    "FixExecutor",
    "FixNotFoundError",
    "FixRegistry",
    "FixResult",
    "create_default_registry",
]
