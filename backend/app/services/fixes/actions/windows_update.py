"""Predefined, safe Windows Update services restart action and verification."""

import subprocess
import time
import psutil

from app.services.fixes.types import ActionOutcome


def restart_windows_update_services() -> ActionOutcome:
    """Safely restart Windows Update related services (wuauserv and bits)."""
    script = (
        "$services = @('bits', 'wuauserv'); "
        "foreach ($s in $services) { "
        "  try { Restart-Service -Name $s -Force -ErrorAction Stop } "
        "  catch { Start-Service -Name $s -ErrorAction SilentlyContinue } "
        "}"
    )
    completed = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            script,
        ],
        capture_output=True,
        text=True,
        timeout=25,
        check=False,
    )
    if completed.returncode != 0:
        err = completed.stderr.strip() or completed.stdout.strip()
        if "PermissionDenied" in err or "Access is denied" in err:
            raise RuntimeError(
                "Restarting Windows Update services requires Windows Administrator permissions."
            )
        raise RuntimeError(f"Failed to restart Windows Update services: {err or 'Unknown error'}")

    return ActionOutcome(
        message="Windows Update services (wuauserv, bits) were restarted.",
        details={"services": ["wuauserv", "bits"], "operation": "Restart-Service"},
    )


def verify_windows_update_services() -> bool:
    """Verify that Windows Update services are running or start-pending."""
    time.sleep(0.5)
    try:
        if hasattr(psutil, "win_service_get"):
            wuauserv = psutil.win_service_get("wuauserv")
            bits = psutil.win_service_get("bits")
            # If at least one is running or both are active/start-pending, services are operational
            valid_states = {"running", "start_pending"}
            if wuauserv.status() in valid_states or bits.status() in valid_states:
                return True
    except Exception:
        pass

    # Fallback to sc.exe query
    try:
        completed = subprocess.run(
            ["sc.exe", "query", "wuauserv"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if completed.returncode == 0 and ("RUNNING" in completed.stdout or "START_PENDING" in completed.stdout):
            return True
    except Exception:
        pass

    return False
