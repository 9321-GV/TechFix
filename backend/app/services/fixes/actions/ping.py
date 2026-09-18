"""Predefined ping action with no shell-command input."""

import platform
import subprocess

from app.services.fixes.types import ActionOutcome


DEFAULT_PING_TARGET = "1.1.1.1"


def ping_test(target: str = DEFAULT_PING_TARGET) -> ActionOutcome:
    """Ping a configured safe target using a fixed argument list."""
    command = ["ping", "-n" if platform.system().lower() == "windows" else "-c", "1", target]
    completed = subprocess.run(command, capture_output=True, text=True, timeout=10, check=False)
    return ActionOutcome(
        message="Ping test completed." if completed.returncode == 0 else "Ping test failed.",
        details={"target": target, "reachable": completed.returncode == 0},
    )
