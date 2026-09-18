"""Predefined DNS lookup and DNS cache flush actions."""

import socket
import subprocess

from app.services.fixes.types import ActionOutcome


DNS_LOOKUP_HOST = "example.com"


def dns_lookup_test(host: str = DNS_LOOKUP_HOST) -> ActionOutcome:
    """Check DNS resolution for a fixed or developer-configured host."""
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    unique_addresses = sorted({result[4][0] for result in addresses})
    return ActionOutcome(
        message="DNS resolution is working.",
        details={"host": host, "addresses_found": len(unique_addresses)},
    )


def flush_dns_cache() -> ActionOutcome:
    """Flush the Windows DNS cache using the one predefined operation."""
    completed = subprocess.run(
        ["ipconfig", "/flushdns"], capture_output=True, text=True, timeout=10, check=False
    )
    if completed.returncode != 0:
        raise RuntimeError("ipconfig /flushdns failed")
    return ActionOutcome(
        message="The Windows DNS cache was flushed.",
        details={"operation": "ipconfig /flushdns"},
    )
