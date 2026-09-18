"""Controlled, read-only diagnostics library."""

from app.services.diagnostics.builtins import create_default_registry
from app.services.diagnostics.executor import DiagnosticExecutor
from app.services.diagnostics.models import Diagnostic, DiagnosticResult
from app.services.diagnostics.registry import (
    DiagnosticAlreadyRegisteredError,
    DiagnosticNotFoundError,
    DiagnosticRegistry,
)
from app.services.diagnostics.service import DiagnosticService, get_diagnostic_service

__all__ = [
    "Diagnostic",
    "DiagnosticAlreadyRegisteredError",
    "DiagnosticExecutor",
    "DiagnosticNotFoundError",
    "DiagnosticRegistry",
    "DiagnosticResult",
    "DiagnosticService",
    "create_default_registry",
    "get_diagnostic_service",
]
