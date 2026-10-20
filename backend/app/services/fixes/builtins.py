"""Registration of the initial approved Windows fix library."""

from functools import partial

from app.config import get_settings
from app.services.fixes.actions import (
    check_network_connectivity,
    close_high_memory_user_process,
    dns_lookup_test,
    flush_dns_cache,
    ping_test,
    restart_audio_services,
    restart_wifi_adapter,
    restart_windows_update_services,
    verify_audio_services,
    verify_memory_relief,
    verify_wifi_adapter,
    verify_windows_update_services,
)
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
    registry.register_fix(
        Fix(
            fix_id="wifi_adapter_restart",
            name="Restart Wi-Fi network adapter",
            description="Restart the Wi-Fi network adapter to reinitialize wireless connectivity.",
            category="network",
            risk_level="medium",
            requires_confirmation=True,
            supported_platform="Windows",
            verification_method="Verify Wi-Fi network adapter operational and connectivity restored",
        ),
        restart_wifi_adapter,
        verification=verify_wifi_adapter,
    )
    registry.register_fix(
        Fix(
            fix_id="audio_service_restart",
            name="Restart Windows Audio services",
            description="Restart Windows Audio (AudioSrv) and Audio Endpoint Builder services to restore sound.",
            category="audio",
            risk_level="medium",
            requires_confirmation=True,
            supported_platform="Windows",
            verification_method="Verify Windows Audio services are running",
        ),
        restart_audio_services,
        verification=verify_audio_services,
    )
    registry.register_fix(
        Fix(
            fix_id="windows_update_services_restart",
            name="Restart Windows Update services",
            description="Restart Windows Update (wuauserv) and Background Intelligent Transfer (BITS) services to clear stuck updates.",
            category="system",
            risk_level="medium",
            requires_confirmation=True,
            supported_platform="Windows",
            verification_method="Verify Windows Update services are running",
        ),
        restart_windows_update_services,
        verification=verify_windows_update_services,
    )
    registry.register_fix(
        Fix(
            fix_id="memory_selected_app_close",
            name="Close high-memory user application",
            description="Close high-memory user-space background application to free up system RAM.",
            category="performance",
            risk_level="medium",
            requires_confirmation=True,
            supported_platform="Windows",
            verification_method="Verify high-memory application closed",
        ),
        close_high_memory_user_process,
        verification=verify_memory_relief,
    )
    return registry
