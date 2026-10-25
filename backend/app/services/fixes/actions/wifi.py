"""Predefined, safe Wi-Fi adapter restart action and verification."""

import subprocess
import time
import psutil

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

    escaped_adapter_name = adapter_name.replace("'", "''")
    restart_script = (
        "try { "
        f"Restart-NetAdapter -Name '{escaped_adapter_name}' "
        "-Confirm:$false -ErrorAction Stop "
        "} catch { "
        "[Console]::Error.WriteLine($_.Exception.Message); exit 1 "
        "}"
    )
    completed = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            restart_script,
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if completed.returncode != 0:
        err = completed.stderr.strip() or completed.stdout.strip()
        normalized_error = err.casefold()
        if any(
            marker in normalized_error
            for marker in ("permissiondenied", "access is denied", "unauthorizedaccess")
        ):
            raise RuntimeError(
                f"Restarting Wi-Fi adapter '{adapter_name}' requires Windows Administrator permissions."
            )
        raise RuntimeError(f"Failed to restart Wi-Fi adapter '{adapter_name}': {err or 'Unknown error'}")

    return ActionOutcome(
        message=f"Wi-Fi adapter '{adapter_name}' was restarted.",
        details={"adapter_name": adapter_name, "operation": "Restart-NetAdapter"},
    )


def verify_wifi_adapter() -> bool:
    """Verify the detected Wi-Fi interface returns to the up state."""
    adapter_name = _find_wifi_adapter_name()
    if not adapter_name:
        return False

    for attempt in range(30):
        stats = psutil.net_if_stats()
        adapter_stats = next(
            (
                stat
                for name, stat in stats.items()
                if name.casefold() == adapter_name.casefold()
            ),
            None,
        )
        if adapter_stats is not None and adapter_stats.isup:
            return True
        if attempt < 29:
            time.sleep(1.0)
    return False
