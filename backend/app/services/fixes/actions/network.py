"""Predefined, non-destructive network connectivity action."""

from urllib.request import urlopen

from app.services.fixes.types import ActionOutcome


CONNECTIVITY_CHECK_URL = "https://www.msftconnecttest.com/connecttest.txt"


def check_network_connectivity() -> ActionOutcome:
    """Check basic internet connectivity using a fixed safe endpoint."""
    with urlopen(CONNECTIVITY_CHECK_URL, timeout=5) as response:
        reachable = 200 <= response.status < 400
    if not reachable:
        raise RuntimeError("connectivity endpoint returned an unsuccessful status")
    return ActionOutcome(
        message="Basic network connectivity is available.",
        details={"target": CONNECTIVITY_CHECK_URL, "status_code": response.status},
    )
