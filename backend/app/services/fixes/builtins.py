"""Registration of the initial approved Windows fix library."""

from functools import partial

from app.config import get_settings
from app.services.fixes.actions import check_network_connectivity, dns_lookup_test, flush_dns_cache, ping_test
from app.services.fixes.models import Fix
from app.services.fixes.registry import FixRegistry


def create_default_registry() -> FixRegistry:
    """Build a registry containing only the initial safe, predefined actions."""
    settings = get_settings()
    registry = FixRegistry()
    registry.register_fix(
        Fix(
            fix_id="network_connectivity_test",
            name="Network connectivity test",
            description="Check basic internet connectivity.",
            category="network",
            risk_level="none",
            requires_confirmation=False,
            supported_platform="Windows",
            verification_method="Fixed connectivity endpoint response",
        ),
        check_network_connectivity,
    )
    registry.register_fix(
        Fix(
            fix_id="ping_test",
            name="Ping test",
            description="Test reachability of the configured safe target.",
            category="network",
            risk_level="none",
            requires_confirmation=False,
            supported_platform="Windows",
            verification_method="Ping process exit status",
        ),
        partial(ping_test, settings.fix_ping_target),
    )
    registry.register_fix(
        Fix(
            fix_id="dns_lookup_test",
            name="DNS lookup test",
            description="Check DNS resolution for a safe predefined host.",
            category="network",
            risk_level="none",
            requires_confirmation=False,
            supported_platform="Windows",
            verification_method="DNS address resolution",
        ),
        dns_lookup_test,
    )
    registry.register_fix(
        Fix(
            fix_id="flush_dns_cache",
            name="Flush DNS cache",
            description="Clear the Windows DNS resolver cache.",
            category="network",
            risk_level="low",
            requires_confirmation=True,
            supported_platform="Windows",
            verification_method="Run predefined DNS lookup after flush",
        ),
        flush_dns_cache,
        verification=dns_lookup_test,
    )
    return registry
