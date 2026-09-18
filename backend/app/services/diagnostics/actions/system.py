"""Read-only system information diagnostic."""

import platform

from app.services.diagnostics.types import DiagnosticOutcome


def collect_system_information() -> DiagnosticOutcome:
    """Collect non-sensitive OS and device metadata."""
    system = platform.system()
    return DiagnosticOutcome(
        message="System information collected.",
        data={
            "os_name": system,
            "os_version": platform.version(),
            "os_release": platform.release(),
            "device_model": platform.machine() or None,
            "manufacturer": None,
        },
    )
