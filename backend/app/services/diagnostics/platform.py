"""Platform detection used by the diagnostic executor."""

import platform


def is_windows() -> bool:
    """Return whether the process is running on Windows."""
    return platform.system().lower() == "windows"
