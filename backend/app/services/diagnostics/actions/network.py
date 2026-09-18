"""Read-only network interface and connectivity diagnostics."""

import socket
import time
from urllib.request import urlopen

import psutil

from app.services.diagnostics.types import DiagnosticOutcome


CONNECTIVITY_TARGET = "https://www.msftconnecttest.com/connecttest.txt"


def collect_network_status() -> DiagnosticOutcome:
    """Collect interface state and IP addresses, excluding MACs and credentials."""
    addresses = psutil.net_if_addrs()
    stats = psutil.net_if_stats()
    interfaces: list[dict[str, object]] = []
    for name in sorted(set(addresses) | set(stats)):
        status = stats.get(name)
        ip_addresses = [
            item.address
            for item in addresses.get(name, [])
            if item.family in {socket.AF_INET, socket.AF_INET6}
        ]
        interfaces.append(
            {
                "name": name,
                "is_up": status.isup if status else None,
                "speed_mbps": status.speed if status and status.speed > 0 else None,
                "connection_type": _connection_type(name),
                "ip_addresses": ip_addresses,
            }
        )
    return DiagnosticOutcome(
        message="Network interface status collected.",
        data={"interfaces": interfaces},
    )


def check_network_connectivity() -> DiagnosticOutcome:
    """Check internet access and latency using one fixed safe endpoint."""
    started = time.perf_counter()
    with urlopen(CONNECTIVITY_TARGET, timeout=5) as response:
        status_code = response.status
    latency_ms = round((time.perf_counter() - started) * 1000, 2)
    if not 200 <= status_code < 400:
        raise RuntimeError("connectivity target returned an unsuccessful status")
    return DiagnosticOutcome(
        message="Internet connectivity appears available.",
        data={
            "available": True,
            "target": CONNECTIVITY_TARGET,
            "latency_ms": latency_ms,
            "status_code": status_code,
        },
    )


def _connection_type(interface_name: str) -> str:
    lowered = interface_name.lower()
    if any(token in lowered for token in ("wi-fi", "wifi", "wireless", "wlan")):
        return "wifi"
    if any(token in lowered for token in ("ethernet", "eth", "lan")):
        return "ethernet"
    return "unknown"
