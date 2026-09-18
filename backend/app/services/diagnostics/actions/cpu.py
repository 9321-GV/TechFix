"""Read-only CPU information diagnostic."""

import platform

import psutil

from app.services.diagnostics.types import DiagnosticOutcome


def collect_cpu_information() -> DiagnosticOutcome:
    """Collect CPU model, logical count, and current utilization."""
    return DiagnosticOutcome(
        message="CPU information collected.",
        data={
            "cpu_model": platform.processor() or platform.machine() or "unknown",
            "logical_processors": psutil.cpu_count(logical=True),
            "utilization_percent": psutil.cpu_percent(interval=0.1),
        },
    )
