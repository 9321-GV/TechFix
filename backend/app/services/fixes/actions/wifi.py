"""Predefined, safe Wi-Fi adapter restart action and verification."""

import subprocess
import time
import psutil

from app.services.fixes.actions.network import check_network_connectivity
from app.services.fixes.types import ActionOutcome


def _find_wifi_adapter_name() -> str | None:
    """Safely detect the Wi-Fi adapter name on Windows."""
    try:
        completed = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                (
                    "Get-NetAdapter | Where-Object { "
                    "$_.InterfaceDescription -match 'Wi-Fi|Wireless|802\\.11' "
                    "-or $_.Name -match 'Wi-Fi|Wireless' "
                    "} | Select-Object -First 1 -ExpandProperty Name"
                ),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if completed.returncode == 0 and completed.stdout.strip():
            return completed.stdout.strip()
    except Exception:
        pass

    # Fallback to inspecting psutil network interface names
    try:
        addrs = psutil.net_if_addrs()
        for name in addrs:
            if "wi-fi" in name.lower() or "wireless" in name.lower():
                return name
    except Exception:
        pass

    return None


def restart_wifi_adapter() -> ActionOutcome:
    """Safely restart only the identified Wi-Fi network adapter."""
    adapter_name = _find_wifi_adapter_name()
    if not adapter_name:
        raise RuntimeError("No Wi-Fi network adapter was detected on this system.")

    completed = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            f"Restart-NetAdapter -Name '{adapter_name}' -Confirm:$false",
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
                f"Restarting Wi-Fi adapter '{adapter_name}' requires Windows Administrator permissions."
            )
        raise RuntimeError(f"Failed to restart Wi-Fi adapter '{adapter_name}': {err or 'Unknown error'}")

    return ActionOutcome(
        message=f"Wi-Fi adapter '{adapter_name}' was restarted.",
        details={"adapter_name": adapter_name, "operation": "Restart-NetAdapter"},
    )


def verify_wifi_adapter() -> bool:
    """Verify that the Wi-Fi adapter is up and operational after restart."""
    # Allow a brief moment for adapter re-initialization
    time.sleep(1.0)

    # 1. Test basic network connectivity
    try:
        outcome = check_network_connectivity()
        if outcome and "status_code" in outcome.details:
            return True
    except Exception:
        pass

    # 2. Check if the Wi-Fi interface is UP in net_if_stats
    try:
        stats = psutil.net_if_stats()
        for name, stat in stats.items():
            if ("wi-fi" in name.lower() or "wireless" in name.lower()) and stat.isup:
                return True
    except Exception:
        pass

    return False
