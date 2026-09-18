"""Individually implemented, read-only diagnostic actions."""

from app.services.diagnostics.actions.cpu import collect_cpu_information
from app.services.diagnostics.actions.memory import collect_memory_information
from app.services.diagnostics.actions.network import check_network_connectivity, collect_network_status
from app.services.diagnostics.actions.storage import collect_storage_information
from app.services.diagnostics.actions.system import collect_system_information

__all__ = [
    "check_network_connectivity",
    "collect_cpu_information",
    "collect_memory_information",
    "collect_network_status",
    "collect_storage_information",
    "collect_system_information",
]
