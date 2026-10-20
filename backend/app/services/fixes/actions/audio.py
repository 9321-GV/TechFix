"""Predefined, safe Windows Audio service restart action and verification."""

import subprocess
import time
import psutil

from app.services.fixes.types import ActionOutcome


def restart_audio_services() -> ActionOutcome:
    """Safely restart Windows Audio services (AudioEndpointBuilder and AudioSrv)."""
    completed = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "Restart-Service -Name AudioEndpointBuilder, AudioSrv -Force",
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if completed.returncode != 0:
        err = completed.stderr.strip() or completed.stdout.strip()
        if "PermissionDenied" in err or "Access is denied" in err:
            raise RuntimeError(
                "Restarting Windows Audio services requires Windows Administrator permissions."
            )
        raise RuntimeError(f"Failed to restart Windows Audio services: {err or 'Unknown error'}")

    return ActionOutcome(
        message="Windows Audio services (AudioSrv, AudioEndpointBuilder) were restarted.",
        details={"services": ["AudioEndpointBuilder", "AudioSrv"], "operation": "Restart-Service"},
    )


def verify_audio_services() -> bool:
    """Verify that Windows Audio service (AudioSrv) is running."""
    time.sleep(0.5)
    try:
        if hasattr(psutil, "win_service_get"):
            audio_srv = psutil.win_service_get("AudioSrv")
            if audio_srv.status() == "running":
                return True
    except Exception:
        pass

    # Fallback to querying sc.exe
    try:
        completed = subprocess.run(
            ["sc.exe", "query", "AudioSrv"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if completed.returncode == 0 and "STATE" in completed.stdout and "RUNNING" in completed.stdout:
            return True
    except Exception:
        pass

    return False
