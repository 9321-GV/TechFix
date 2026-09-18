"""Read-only storage information diagnostic."""

from pathlib import Path

import psutil

from app.services.diagnostics.types import DiagnosticOutcome


def collect_storage_information() -> DiagnosticOutcome:
    """Collect aggregate capacity for the system drive only."""
    system_drive = Path.home().anchor or "/"
    usage = psutil.disk_usage(system_drive)
    return DiagnosticOutcome(
        message="Storage information collected.",
        data={
            "drive": system_drive,
            "total_bytes": usage.total,
            "free_bytes": usage.free,
            "used_percent": usage.percent,
        },
    )
