"""Read-only network interface and connectivity diagnostics."""

import socket
import time
from urllib.request import urlopen

import psutil

from app.services.diagnostics.types import DiagnosticOutcome


CONNECTIVITY_TARGET = "http://www.msftconnecttest.com/connecttest.txt"
FALLBACK_TARGETS = [
    "http://connectivitycheck.gstatic.com/generate_204",
    "https://www.google.com",
]


def check_raw_ip_reachability(timeout: float = 2.0) -> bool:
    """Test TCP socket connection directly to reliable public IPs without DNS."""
    for ip, port in (("8.8.8.8", 53), ("1.1.1.1", 53), ("8.8.4.4", 53)):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(timeout)
                if sock.connect_ex((ip, port)) == 0:
                    return True
        except Exception:
            continue
    return False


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
    """Check internet access and latency using reliable endpoints with fallbacks."""
    targets = [CONNECTIVITY_TARGET] + [t for t in FALLBACK_TARGETS if t != CONNECTIVITY_TARGET]
    last_error: Exception | None = None
    targets_tried: list[str] = []

    for target in targets:
        targets_tried.append(target)
        started = time.perf_counter()
        try:
            with urlopen(target, timeout=3.5) as response:
                status_code = response.status
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            if 200 <= status_code < 400:
                return DiagnosticOutcome(
                    message="Internet connectivity appears available.",
                    data={
                        "available": True,
                        "target": target,
                        "latency_ms": latency_ms,
                        "status_code": status_code,
                        "targets_tried": targets_tried,
                    },
                )
        except Exception as err:
            last_error = err
            continue

    # If all HTTP targets failed, test raw IP reachability without DNS
    if check_raw_ip_reachability(timeout=2.0):
        return DiagnosticOutcome(
            message="Raw IP connectivity reachable, but web test targets failed.",
            data={
                "available": True,
                "target": "raw_ip",
                "raw_ip_only": True,
                "targets_tried": targets_tried,
                "error": str(last_error),
            },
        )

    raise RuntimeError(f"All connectivity targets failed: {last_error}")


def _connection_type(interface_name: str) -> str:
    lowered = interface_name.lower()
    if any(token in lowered for token in ("wi-fi", "wifi", "wireless", "wlan")):
        return "wifi"
    if any(token in lowered for token in ("ethernet", "eth", "lan")):
        return "ethernet"
    return "unknown"
