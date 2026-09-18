"""Platform detection for controlled fixes."""

import platform


def is_windows() -> bool:
    """Return whether the current backend process is running on Windows."""
    return platform.system().lower() == "windows"
