"""Central registration for the initial read-only Windows diagnostics."""

from app.services.diagnostics.actions import (
    check_network_connectivity,
    collect_cpu_information,
    collect_memory_information,
    collect_network_status,
    collect_storage_information,
    collect_system_information,
)
from app.services.diagnostics.models import Diagnostic
from app.services.diagnostics.registry import DiagnosticRegistry


def create_default_registry() -> DiagnosticRegistry:
    """Build the registry of approved diagnostics."""
    registry = DiagnosticRegistry()
    entries = [
        (
            Diagnostic(
                diagnostic_id="system_information",
                name="System information",
                description="Collect OS and non-sensitive device metadata.",
                category="system",
                supported_platform="Windows",
                risk_level="none",
                read_only=True,
            ),
            collect_system_information,
        ),
        (
            Diagnostic(
                diagnostic_id="cpu_information",
                name="CPU information",
                description="Collect CPU model, logical count, and utilization.",
                category="performance",
                supported_platform="Windows",
                risk_level="none",
                read_only=True,
            ),
            collect_cpu_information,
        ),
        (
            Diagnostic(
                diagnostic_id="memory_information",
                name="Memory information",
                description="Collect aggregate RAM capacity and utilization.",
                category="performance",
                supported_platform="Windows",
                risk_level="none",
                read_only=True,
            ),
            collect_memory_information,
        ),
        (
            Diagnostic(
                diagnostic_id="storage_information",
                name="Storage information",
                description="Collect system-drive capacity and free space.",
                category="storage",
                supported_platform="Windows",
                risk_level="none",
                read_only=True,
            ),
            collect_storage_information,
        ),
        (
            Diagnostic(
                diagnostic_id="network_status",
                name="Network status",
                description="Collect interface state and safe IP information.",
                category="network",
                supported_platform="Windows",
                risk_level="none",
                read_only=True,
            ),
            collect_network_status,
        ),
        (
            Diagnostic(
                diagnostic_id="network_connectivity",
                name="Network connectivity",
                description="Check connectivity and latency to a fixed safe target.",
                category="network",
                supported_platform="Windows",
                risk_level="none",
                read_only=True,
            ),
            check_network_connectivity,
        ),
    ]
    for diagnostic, action in entries:
        registry.register_diagnostic(diagnostic, action)
    return registry
