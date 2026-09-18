"""Read-only memory information diagnostic."""

import psutil

from app.services.diagnostics.types import DiagnosticOutcome


def collect_memory_information() -> DiagnosticOutcome:
    """Collect aggregate RAM capacity and utilization only."""
    memory = psutil.virtual_memory()
    return DiagnosticOutcome(
        message="Memory information collected.",
        data={
            "total_bytes": memory.total,
            "available_bytes": memory.available,
            "utilization_percent": memory.percent,
        },
    )
