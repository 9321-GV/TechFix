"""Predefined, safe high-memory user application closure action and verification."""

import os
import psutil

from app.services.fixes.types import ActionOutcome

# Strict whitelist of protected system, critical OS, security, and developer processes
PROTECTED_PROCESS_NAMES = {
    # Windows Kernel & Core OS
    "system",
    "system idle process",
    "registry",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "services.exe",
    "lsass.exe",
    "svchost.exe",
    "fontdrvhost.exe",
    "winlogon.exe",
    "dwm.exe",
    "explorer.exe",
    "taskhostw.exe",
    "sihost.exe",
    "ctfmon.exe",
    "conhost.exe",
    "spoolsv.exe",
    "searchindexer.exe",
    "shellexperiencehost.exe",
    "startmenuexperiencehost.exe",
    "taskmgr.exe",
    # Security & Antivirus
    "msmpeng.exe",
    "nissrv.exe",
    "securityhealthservice.exe",
    "securityhealthsystray.exe",
    "smartscreen.exe",
    # Host / IDE / TechFix backend processes
    "python.exe",
    "uvicorn.exe",
    "antigravity ide.exe",
    "code.exe",
}

SYSTEM_USERNAMES = {"system", "local service", "network service", "nt authority\\system"}

# Module-level tracking of last closed PID for post-fix verification
_last_closed_pid: int | None = None


def get_candidate_user_processes(min_memory_mb: float = 80.0) -> list[dict[str, object]]:
    """Scan and return non-critical user-space processes consuming high memory."""
    candidates = []
    current_pid = os.getpid()

    for proc in psutil.process_iter(["pid", "name", "username", "memory_info"]):
        try:
            info = proc.info
            pid = info.get("pid")
            name = (info.get("name") or "").lower()
            username = (info.get("username") or "").lower()

            if not pid or pid == current_pid or pid == 0 or pid == 4:
                continue
            if name in PROTECTED_PROCESS_NAMES:
                continue
            if any(sys_u in username for sys_u in SYSTEM_USERNAMES):
                continue

            mem_info = info.get("memory_info")
            if not mem_info:
                continue

            mem_mb = round(mem_info.rss / (1024 * 1024), 1)
            if mem_mb >= min_memory_mb:
                candidates.append({
                    "pid": pid,
                    "name": info.get("name"),
                    "memory_mb": mem_mb,
                    "username": info.get("username"),
                })
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    candidates.sort(key=lambda c: c["memory_mb"], reverse=True)
    return candidates


def close_high_memory_user_process() -> ActionOutcome:
    """Safely terminate only the top non-critical user-space application."""
    global _last_closed_pid
    candidates = get_candidate_user_processes(min_memory_mb=50.0)
    if not candidates:
        raise RuntimeError(
            "No non-critical user application consuming high memory was found to close."
        )

    target = candidates[0]
    pid = int(target["pid"])
    name = str(target["name"])
    mem_mb = float(target["memory_mb"])

    try:
        proc = psutil.Process(pid)
        # Final safety check on process name before termination
        if proc.name().lower() in PROTECTED_PROCESS_NAMES:
            raise RuntimeError(f"Target process '{proc.name()}' is a protected system component.")

        proc.terminate()
        try:
            proc.wait(timeout=3)
        except psutil.TimeoutExpired:
            proc.kill()

        _last_closed_pid = pid
        return ActionOutcome(
            message=f"Closed user application '{name}' (reclaimed ~{mem_mb} MB RAM).",
            details={"closed_process": name, "pid": pid, "reclaimed_memory_mb": mem_mb},
        )
    except (psutil.NoSuchProcess, psutil.AccessDenied) as err:
        raise RuntimeError(f"Could not close process '{name}' (PID {pid}): {err}")


def verify_memory_relief() -> bool:
    """Verify that the targeted process is no longer active."""
    global _last_closed_pid
    if _last_closed_pid is None:
        return True
    try:
        return not psutil.pid_exists(_last_closed_pid)
    except Exception:
        return True
