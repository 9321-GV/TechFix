"""Predefined, non-destructive network connectivity action."""

from urllib.request import urlopen

from app.services.fixes.types import ActionOutcome


CONNECTIVITY_CHECK_URL = "http://www.msftconnecttest.com/connecttest.txt"
FALLBACK_CHECK_URLS = [
    "http://connectivitycheck.gstatic.com/generate_204",
    "https://www.google.com",
]


def check_network_connectivity() -> ActionOutcome:
    """Check basic internet connectivity using a fixed safe endpoint with fallbacks."""
    urls = [CONNECTIVITY_CHECK_URL] + [u for u in FALLBACK_CHECK_URLS if u != CONNECTIVITY_CHECK_URL]
    last_err: Exception | None = None
    for url in urls:
        try:
            with urlopen(url, timeout=3.5) as response:
                if 200 <= response.status < 400:
                    return ActionOutcome(
                        message="Basic network connectivity is available.",
                        details={"target": url, "status_code": response.status},
                    )
        except Exception as err:
            last_err = err
            continue

    raise RuntimeError(f"connectivity endpoint returned an unsuccessful status: {last_err}")
