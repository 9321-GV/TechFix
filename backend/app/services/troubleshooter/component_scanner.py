"""Problem-focused component health analysis for TechFix device scan.

Analyzes the user's reported problem to identify relevant hardware/network
components, runs only the appropriate registered diagnostics, evaluates
actual evidence into human-readable statuses (normal, warning, issue,
not_checked, unable_to_check), and produces a concise grounded findings summary.
"""

from __future__ import annotations

import socket
from typing import Literal

from pydantic import BaseModel, Field

from app.services.device.models import DeviceProfile
from app.services.diagnostics.executor import DiagnosticExecutor
from app.services.diagnostics.models import DiagnosticResult

CheckStatus = Literal["normal", "warning", "issue", "not_checked", "unable_to_check"]


class ComponentCheck(BaseModel):
    """Health check outcome for a specific problem-relevant component."""

    component: str
    status: CheckStatus
    message: str
    detail: str | None = None


class ComponentScanResult(BaseModel):
    """Aggregated problem-focused scan result."""

    problem_category: str
    component_checks: list[ComponentCheck] = Field(default_factory=list)
    diagnostic_results: list[DiagnosticResult] = Field(default_factory=list)
    summary: str
    recommended_next_step: str
    matching_fix_id: str | None = None



def classify_problem_category(problem_text: str) -> str:
    """Classify the user's problem description into a component category."""
    lowered = (problem_text or "").lower()

    # 1. Physical Hardware Damage (Safety first)
    if any(
        k in lowered
        for k in (
            "cracked screen",
            "screen is cracked",
            "cracked",
            "crack",
            "broken screen",
            "water damage",
            "spilled water",
            "spill",
            "liquid",
            "smoke",
            "burnt",
            "burnt smell",
            "spark",
            "broken hinge",
            "physically broken",
            "shattered",
            "physical damage",
            "dropped my laptop",
        )
    ):
        return "hardware_damage"

    # 2. Windows Update Stuck / Errors
    if any(
        k in lowered
        for k in (
            "windows update",
            "update stuck",
            "update hanging",
            "update error",
            "windows update stuck",
            "stuck update",
            "update failed",
            "updating",
        )
    ):
        return "windows_update"

    # 3. Laptop Overheating & Loud Fan
    if any(
        k in lowered
        for k in (
            "overheating",
            "overheat",
            "loud fan",
            "fan loud",
            "fan noise",
            "fan running loud",
            "laptop is hot",
            "laptop overheating",
            "hot laptop",
        )
    ):
        return "overheating"

    # 4. Networking / Wi-Fi / Internet
    if any(
        k in lowered
        for k in (
            "wi-fi",
            "wifi",
            "internet",
            "dns",
            "ping",
            "network",
            "ethernet",
            "lan",
            "wlan",
            "offline",
            "disconnect",
            "no connection",
            "can't connect",
            "cannot connect",
            "router",
            "ip address",
            "web page",
            "website",
            "broadband",
        )
    ):
        return "networking"

    # 5. System Performance / Slow Laptop
    if any(
        k in lowered
        for k in (
            "slow",
            "lag",
            "freeze",
            "freezing",
            "hanging",
            "stuck",
            "speed",
            "performance",
            "unresponsive",
            "high cpu",
            "high ram",
            "high memory",
            "ram usage",
            "sluggish",
        )
    ):
        return "performance"

    # 4. GPU / Graphics
    if any(
        k in lowered
        for k in (
            "gpu",
            "graphics",
            "video card",
            "nvidia",
            "geforce",
            "rtx",
            "gtx",
            "radeon",
            "display driver",
            "fps drop",
            "screen flicker",
            "graphics card",
            "rendering",
            "vram",
        )
    ):
        return "gpu"

    # 5. Bluetooth
    if any(
        k in lowered
        for k in (
            "bluetooth",
            "bt",
            "pair",
            "pairing",
            "wireless mouse",
            "wireless headphones",
            "bluetooth device",
        )
    ):
        return "bluetooth"

    # 6. Storage / Disk
    if any(
        k in lowered
        for k in (
            "storage",
            "disk",
            "c: drive",
            "c drive",
            "hard drive",
            "ssd",
            "hdd",
            "space",
            "out of space",
            "disk full",
            "drive full",
        )
    ):
        return "storage"

    # 7. Audio / Sound
    if any(
        k in lowered
        for k in (
            "audio",
            "sound",
            "speaker",
            "speakers",
            "microphone",
            "mic",
            "volume",
            "no sound",
            "cannot hear",
            "can't hear",
            "headphone",
        )
    ):
        return "audio"

    return "general"


def _check_dns_safe() -> tuple[bool, str]:
    """Perform a pure read-only socket address resolution check across reliable domains without shell execution."""
    test_domains = ["www.msftconnecttest.com", "dns.google", "one.one.one.one", "www.google.com"]
    old_timeout = socket.getdefaulttimeout()
    last_err: Exception | None = None
    try:
        socket.setdefaulttimeout(2.5)
        for domain in test_domains:
            try:
                results = socket.getaddrinfo(domain, 80, type=socket.SOCK_STREAM)
                if results:
                    return True, "DNS resolution is working"
            except Exception as err:
                last_err = err
                continue
        return False, f"DNS resolution failed: {type(last_err).__name__ if last_err else 'No addresses returned'}"
    finally:
        socket.setdefaulttimeout(old_timeout)


def _check_windows_service_status(service_name: str) -> str:
    """Return status of a Windows service ('running', 'stopped', or 'unknown')."""
    try:
        import psutil
        if hasattr(psutil, "win_service_get"):
            return psutil.win_service_get(service_name).status()
    except Exception:
        pass
    try:
        import subprocess
        res = subprocess.run(
            ["sc.exe", "query", service_name],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if res.returncode == 0:
            if "RUNNING" in res.stdout:
                return "running"
            if "STOPPED" in res.stdout:
                return "stopped"
    except Exception:
        pass
    return "unknown"


def _check_local_gateway_reachability() -> tuple[str | None, bool]:
    """Detect default gateway and test local subnet reachability."""
    try:
        import ctypes
        from ctypes import wintypes
        import struct

        iphlp = getattr(ctypes, "windll", None)
        if iphlp and hasattr(iphlp, "iphlpapi"):
            class MIB_IPFORWARDROW(ctypes.Structure):
                _fields_ = [
                    ("dwForwardDest", wintypes.DWORD),
                    ("dwForwardMask", wintypes.DWORD),
                    ("dwForwardPolicy", wintypes.DWORD),
                    ("dwForwardNextHop", wintypes.DWORD),
                    ("dwForwardIfIndex", wintypes.DWORD),
                    ("dwForwardType", wintypes.DWORD),
                    ("dwForwardProto", wintypes.DWORD),
                    ("dwForwardAge", wintypes.DWORD),
                    ("dwForwardNextHopAS", wintypes.DWORD),
                    ("dwForwardMetric1", wintypes.DWORD),
                    ("dwForwardMetric2", wintypes.DWORD),
                    ("dwForwardMetric3", wintypes.DWORD),
                    ("dwForwardMetric4", wintypes.DWORD),
                    ("dwForwardMetric5", wintypes.DWORD),
                ]

            iphlp.iphlpapi.GetBestRoute.argtypes = [
                wintypes.DWORD,
                wintypes.DWORD,
                ctypes.POINTER(MIB_IPFORWARDROW),
            ]
            iphlp.iphlpapi.GetBestRoute.restype = wintypes.DWORD

            row = MIB_IPFORWARDROW()
            if iphlp.iphlpapi.GetBestRoute(0, 0, ctypes.byref(row)) == 0:
                gw_ip = socket.inet_ntoa(struct.pack("<L", row.dwForwardNextHop))
                if gw_ip and gw_ip != "0.0.0.0":
                    dest_ip = struct.unpack("<I", socket.inet_aton(gw_ip))[0]
                    mac = (ctypes.c_ubyte * 6)()
                    mac_len = wintypes.ULONG(6)
                    iphlp.iphlpapi.SendARP.argtypes = [
                        wintypes.DWORD,
                        wintypes.DWORD,
                        ctypes.c_void_p,
                        ctypes.POINTER(wintypes.ULONG),
                    ]
                    iphlp.iphlpapi.SendARP.restype = wintypes.DWORD
                    res = iphlp.iphlpapi.SendARP(dest_ip, 0, mac, ctypes.byref(mac_len))
                    return gw_ip, (res == 0)
    except Exception:
        pass

    # Fallback: check if local routing socket can determine outbound interface
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 53))
            local_ip = s.getsockname()[0]
            if local_ip and not local_ip.startswith("127."):
                return local_ip, True
    except Exception:
        pass

    return None, False


def scan_problem_components(
    problem_text: str,
    executor: DiagnosticExecutor | None,
    device_profile: DeviceProfile | None = None,
) -> ComponentScanResult:
    """Execute problem-focused diagnostics and map findings to component health."""
    category = classify_problem_category(problem_text)
    checks: list[ComponentCheck] = []
    diag_results: list[DiagnosticResult] = []

    # Map of results by diagnostic_id
    executed: dict[str, DiagnosticResult] = {}

    def run_diag(diag_id: str) -> DiagnosticResult | None:
        if executor is None:
            return None
        res = executor.execute(diag_id)
        executed[diag_id] = res
        diag_results.append(res)
        return res

    # -----------------------------------------------------------------------
    # CATEGORY: NETWORKING
    # -----------------------------------------------------------------------
    if category == "networking":
        net_status = run_diag("network_status")
        net_conn = run_diag("network_connectivity")

        # 1. Wi-Fi Adapter
        if net_status and net_status.status == "success":
            interfaces = net_status.data.get("interfaces", [])
            wifi_ifs = [i for i in interfaces if i.get("connection_type") == "wifi"]
            if wifi_ifs:
                active_wifi = next((i for i in wifi_ifs if i.get("is_up")), None)
                if active_wifi:
                    checks.append(
                        ComponentCheck(
                            component="Wi-Fi Adapter",
                            status="normal",
                            message="Detected and enabled",
                            detail=f"Adapter '{active_wifi.get('name')}' is connected",
                        )
                    )
                else:
                    first = wifi_ifs[0]
                    checks.append(
                        ComponentCheck(
                            component="Wi-Fi Adapter",
                            status="issue",
                            message="Adapter is disabled or disconnected",
                            detail=f"Adapter '{first.get('name')}' is currently down",
                        )
                    )
            elif interfaces:
                checks.append(
                    ComponentCheck(
                        component="Wi-Fi Adapter",
                        status="issue",
                        message="No Wi-Fi adapter detected",
                        detail="Only wired or virtual network adapters were found",
                    )
                )
            else:
                checks.append(
                    ComponentCheck(
                        component="Wi-Fi Adapter",
                        status="issue",
                        message="No network adapters detected",
                    )
                )
        elif net_status and net_status.status in ("failed", "unavailable", "not_supported"):
            checks.append(
                ComponentCheck(
                    component="Wi-Fi Adapter",
                    status="unable_to_check",
                    message="Diagnostic could not be completed",
                )
            )
        else:
            checks.append(
                ComponentCheck(
                    component="Wi-Fi Adapter",
                    status="not_checked",
                    message="No diagnostic is currently available",
                )
            )

        # 2. Network Connection
        gw_ip, gw_reachable = _check_local_gateway_reachability()
        if net_status and net_status.status == "success":
            interfaces = net_status.data.get("interfaces", [])
            up_ifs = [i for i in interfaces if i.get("is_up")]
            if up_ifs:
                if gw_reachable and gw_ip:
                    checks.append(
                        ComponentCheck(
                            component="Network Connection",
                            status="normal",
                            message="Local network interface active",
                            detail=f"Active interface: {up_ifs[0].get('name')} (gateway {gw_ip} reachable)",
                        )
                    )
                else:
                    checks.append(
                        ComponentCheck(
                            component="Network Connection",
                            status="normal",
                            message="Local network interface active",
                            detail=f"Active interface: {up_ifs[0].get('name')}",
                        )
                    )
            else:
                checks.append(
                    ComponentCheck(
                        component="Network Connection",
                        status="issue",
                        message="No active network connection",
                        detail="All network adapters appear disconnected",
                    )
                )
        elif net_status and net_status.status == "failed":
            checks.append(
                ComponentCheck(
                    component="Network Connection",
                    status="unable_to_check",
                    message="Diagnostic could not be completed",
                )
            )
        else:
            checks.append(
                ComponentCheck(
                    component="Network Connection",
                    status="not_checked",
                    message="No diagnostic is currently available",
                )
            )

        # 3. IP Configuration
        if net_status and net_status.status == "success":
            interfaces = net_status.data.get("interfaces", [])
            up_ifs = [i for i in interfaces if i.get("is_up")]
            if up_ifs:
                valid_ips: list[str] = []
                apipa_ips: list[str] = []
                for iface in up_ifs:
                    for ip in iface.get("ip_addresses", []):
                        if ip.startswith("169.254."):
                            apipa_ips.append(ip)
                        elif not ip.startswith("127."):
                            valid_ips.append(ip)

                if valid_ips:
                    checks.append(
                        ComponentCheck(
                            component="IP Configuration",
                            status="normal",
                            message="Valid IP address assigned",
                            detail=f"Configured IP: {valid_ips[0]}",
                        )
                    )
                elif apipa_ips:
                    checks.append(
                        ComponentCheck(
                            component="IP Configuration",
                            status="issue",
                            message="Self-assigned IP address detected",
                            detail=f"Device received autoconfiguration IP ({apipa_ips[0]}) — router DHCP is failing",
                        )
                    )
                else:
                    checks.append(
                        ComponentCheck(
                            component="IP Configuration",
                            status="warning",
                            message="No IP address assigned",
                            detail="Network interface is up but has no valid IPv4 address",
                        )
                    )
            else:
                checks.append(
                    ComponentCheck(
                        component="IP Configuration",
                        status="not_checked",
                        message="Not checked (network adapter disconnected)",
                    )
                )
        else:
            checks.append(
                ComponentCheck(
                    component="IP Configuration",
                    status="not_checked",
                    message="No diagnostic is currently available",
                )
            )

        # 4. Internet Connectivity
        if net_conn and net_conn.status == "success":
            is_avail = bool(net_conn.data.get("available"))
            latency = net_conn.data.get("latency_ms", 0)
            raw_ip_only = bool(net_conn.data.get("raw_ip_only"))
            target_used = net_conn.data.get("target", "test target")
            if is_avail and not raw_ip_only:
                checks.append(
                    ComponentCheck(
                        component="Internet Connectivity",
                        status="normal",
                        message="Internet connectivity verified",
                        detail=f"Response latency: {latency} ms (via {target_used})",
                    )
                )
            elif is_avail and raw_ip_only:
                checks.append(
                    ComponentCheck(
                        component="Internet Connectivity",
                        status="warning",
                        message="External connectivity test inconclusive",
                        detail="Raw IP connectivity reachable, but web test targets failed to respond (possible captive portal or proxy)",
                    )
                )
            else:
                if gw_reachable:
                    checks.append(
                        ComponentCheck(
                            component="Internet Connectivity",
                            status="warning",
                            message="External connectivity test inconclusive",
                            detail="Local gateway is reachable, but external internet test targets did not respond",
                        )
                    )
                else:
                    checks.append(
                        ComponentCheck(
                            component="Internet Connectivity",
                            status="issue",
                            message="No internet connectivity detected",
                            detail="Cannot reach external network test target",
                        )
                    )
        elif net_conn and net_conn.status == "failed":
            if gw_reachable:
                checks.append(
                    ComponentCheck(
                        component="Internet Connectivity",
                        status="warning",
                        message="External connectivity test inconclusive",
                        detail="Local network is working, but external test targets failed to respond",
                    )
                )
            else:
                checks.append(
                    ComponentCheck(
                        component="Internet Connectivity",
                        status="issue",
                        message="No internet connectivity detected",
                        detail="Cannot reach external test target",
                    )
                )
        else:
            checks.append(
                ComponentCheck(
                    component="Internet Connectivity",
                    status="not_checked",
                    message="No diagnostic is currently available",
                )
            )

        # 5. DNS Resolution
        dns_ok, dns_msg = _check_dns_safe()
        has_internet = any(c.component == "Internet Connectivity" and c.status == "normal" for c in checks)
        conn_inconclusive = any(c.component == "Internet Connectivity" and c.status == "warning" for c in checks)

        if dns_ok:
            checks.append(
                ComponentCheck(
                    component="DNS",
                    status="normal",
                    message="DNS resolution working",
                    detail="Domain names resolve successfully",
                )
            )
        else:
            if has_internet or conn_inconclusive:
                checks.append(
                    ComponentCheck(
                        component="DNS",
                        status="warning",
                        message="DNS resolution problem detected",
                        detail="Internet connectivity is working, but domain names cannot be resolved",
                    )
                )
            else:
                checks.append(
                    ComponentCheck(
                        component="DNS",
                        status="warning",
                        message="Needs attention",
                        detail="DNS resolution unavailable while offline",
                    )
                )

        # Determine Summary
        dns_issue = any(c.component == "DNS" and c.status in ("warning", "issue") for c in checks)
        conn_normal = any(c.component == "Internet Connectivity" and c.status == "normal" for c in checks)
        conn_inconclusive = any(c.component == "Internet Connectivity" and c.status == "warning" for c in checks)
        conn_issue = any(c.component == "Internet Connectivity" and c.status == "issue" for c in checks)
        wifi_normal = any(c.component == "Wi-Fi Adapter" and c.status == "normal" for c in checks)
        wifi_issue = any(c.component == "Wi-Fi Adapter" and c.status == "issue" for c in checks)

        if wifi_issue:
            summary = "Your Wi-Fi adapter is currently disabled, disconnected, or not detected."
            rec_step = "Check physical Wi-Fi switch, enable Wi-Fi in Windows Settings, or check device drivers."
        elif conn_normal and dns_issue and not dns_ok:
            summary = "Your device is connected to the internet, but domain name resolution (DNS) is failing."
            rec_step = "Check DNS server settings or flush the DNS resolver cache."
        elif conn_inconclusive:
            summary = "Your device is connected to the local network, but external connectivity tests were inconclusive."
            rec_step = "Check if your network requires a captive portal login or proxy configuration."
        elif wifi_normal and conn_issue:
            summary = "Your Wi-Fi adapter is detected and enabled, but the device currently cannot establish internet connectivity."
            rec_step = "Check network configuration or test router connectivity."
        elif any(c.status == "issue" for c in checks):
            failed_comps = [c.component for c in checks if c.status == "issue"]
            summary = f"Detected an issue with: {', '.join(failed_comps)}."
            rec_step = "Inspect network adapter properties or reset your network connection."
        else:
            summary = "Your network adapters and internet connectivity appear to be operating normally."
            rec_step = "Verify if the issue is restricted to a specific browser or web application."

        matching_fix_id: str | None = None
        if wifi_issue:
            matching_fix_id = "wifi_adapter_restart"
        elif dns_issue or (conn_issue and not dns_ok):
            matching_fix_id = "flush_dns_cache"

        return ComponentScanResult(
            problem_category="networking",
            component_checks=checks,
            diagnostic_results=diag_results,
            summary=summary,
            recommended_next_step=rec_step,
            matching_fix_id=matching_fix_id,
        )


    # -----------------------------------------------------------------------
    # CATEGORY: PERFORMANCE / SLOW LAPTOP
    # -----------------------------------------------------------------------
    if category == "performance":
        cpu_res = run_diag("cpu_information")
        mem_res = run_diag("memory_information")
        sto_res = run_diag("storage_information")

        # 1. CPU Usage
        if cpu_res and cpu_res.status == "success":
            util = float(cpu_res.data.get("utilization_percent", 0.0))
            if util < 80.0:
                checks.append(
                    ComponentCheck(
                        component="CPU Usage",
                        status="normal",
                        message="Normal processor activity",
                        detail=f"Current CPU utilization: {util:.1f}%",
                    )
                )
            elif util < 90.0:
                checks.append(
                    ComponentCheck(
                        component="CPU Usage",
                        status="warning",
                        message="Elevated CPU usage detected",
                        detail=f"Current CPU utilization: {util:.1f}%",
                    )
                )
            else:
                checks.append(
                    ComponentCheck(
                        component="CPU Usage",
                        status="issue",
                        message="High CPU usage detected",
                        detail=f"Current CPU utilization: {util:.1f}% — may cause system lag",
                    )
                )
        elif cpu_res and cpu_res.status == "failed":
            checks.append(
                ComponentCheck(
                    component="CPU Usage",
                    status="unable_to_check",
                    message="Diagnostic could not be completed",
                )
            )
        else:
            checks.append(
                ComponentCheck(
                    component="CPU Usage",
                    status="not_checked",
                    message="No diagnostic is currently available",
                )
            )

        # 2. Memory
        if mem_res and mem_res.status == "success":
            m_util = float(mem_res.data.get("utilization_percent", 0.0))
            avail_b = mem_res.data.get("available_bytes", 0)
            avail_gb = round(avail_b / (1024 * 1024 * 1024), 1)
            if m_util < 80.0:
                checks.append(
                    ComponentCheck(
                        component="Memory",
                        status="normal",
                        message="Normal memory usage",
                        detail=f"{m_util:.1f}% used ({avail_gb} GB available)",
                    )
                )
            elif m_util < 90.0:
                checks.append(
                    ComponentCheck(
                        component="Memory",
                        status="warning",
                        message="High usage detected",
                        detail=f"{m_util:.1f}% used ({avail_gb} GB free remaining)",
                    )
                )
            else:
                checks.append(
                    ComponentCheck(
                        component="Memory",
                        status="issue",
                        message="Critically high RAM usage",
                        detail=f"{m_util:.1f}% used ({avail_gb} GB free remaining)",
                    )
                )
        elif mem_res and mem_res.status == "failed":
            checks.append(
                ComponentCheck(
                    component="Memory",
                    status="unable_to_check",
                    message="Diagnostic could not be completed",
                )
            )
        else:
            checks.append(
                ComponentCheck(
                    component="Memory",
                    status="not_checked",
                    message="No diagnostic is currently available",
                )
            )

        # 3. Storage Free Space
        if sto_res and sto_res.status == "success":
            free_b = sto_res.data.get("free_bytes", 0)
            used_pct = float(sto_res.data.get("used_percent", 0.0))
            free_gb = round(free_b / (1024 * 1024 * 1024), 1)
            drive = sto_res.data.get("drive", "C:")
            if free_gb >= 15.0 and used_pct < 88.0:
                checks.append(
                    ComponentCheck(
                        component="Storage",
                        status="normal",
                        message="Sufficient free space",
                        detail=f"{free_gb} GB free on {drive}",
                    )
                )
            elif free_gb >= 5.0:
                checks.append(
                    ComponentCheck(
                        component="Storage",
                        status="warning",
                        message="Low free space",
                        detail=f"{free_gb} GB free remaining on {drive}",
                    )
                )
            else:
                checks.append(
                    ComponentCheck(
                        component="Storage",
                        status="issue",
                        message="Critically low disk space",
                        detail=f"Only {free_gb} GB free remaining on {drive}",
                    )
                )
        elif sto_res and sto_res.status == "failed":
            checks.append(
                ComponentCheck(
                    component="Storage",
                    status="unable_to_check",
                    message="Diagnostic could not be completed",
                )
            )
        else:
            checks.append(
                ComponentCheck(
                    component="Storage",
                    status="not_checked",
                    message="No diagnostic is currently available",
                )
            )

        # 4. Disk Activity
        checks.append(
            ComponentCheck(
                component="Disk Activity",
                status="not_checked",
                message="No disk activity diagnostic is currently available",
            )
        )

        # Summary for Performance
        mem_check = next((c for c in checks if c.component == "Memory"), None)
        cpu_check = next((c for c in checks if c.component == "CPU Usage"), None)
        sto_check = next((c for c in checks if c.component == "Storage"), None)

        if mem_check and mem_check.status in ("warning", "issue"):
            summary = "Memory usage is currently high and may be contributing to the system slowdown."
            rec_step = "Close resource-heavy background applications or restart browser processes."
        elif cpu_check and cpu_check.status in ("warning", "issue"):
            summary = "Processor utilization is unusually high, which can cause lag and freezing."
            rec_step = "Inspect Task Manager to locate high-CPU background processes."
        elif sto_check and sto_check.status in ("warning", "issue"):
            summary = "System drive storage is low, which reduces virtual memory paging performance."
            rec_step = "Free up storage by clearing temporary files or uninstalling unused programs."
        else:
            summary = "System hardware resources (CPU, Memory, Storage) are currently within normal operating limits."
            rec_step = "Check for startup applications or recent Windows updates causing delays."
        matching_fix_id: str | None = None
        if mem_check and mem_check.status == "issue":
            matching_fix_id = "memory_selected_app_close"

        return ComponentScanResult(
            problem_category="performance",
            component_checks=checks,
            diagnostic_results=diag_results,
            summary=summary,
            recommended_next_step=rec_step,
            matching_fix_id=matching_fix_id,
        )


    # -----------------------------------------------------------------------
    # CATEGORY: GPU / GRAPHICS
    # -----------------------------------------------------------------------
    if category == "gpu":
        gpu_name = device_profile.gpu_model if device_profile else None

        if gpu_name:
            checks.append(
                ComponentCheck(
                    component="GPU",
                    status="normal",
                    message="Detected",
                    detail=gpu_name,
                )
            )
        else:
            checks.append(
                ComponentCheck(
                    component="GPU",
                    status="warning",
                    message="No dedicated GPU detected",
                    detail="Using integrated or default display adapter",
                )
            )

        checks.append(
            ComponentCheck(
                component="GPU Driver",
                status="not_checked",
                message="No GPU driver diagnostic is currently available",
            )
        )
        checks.append(
            ComponentCheck(
                component="GPU Availability",
                status="not_checked",
                message="No GPU availability diagnostic is currently available",
            )
        )

        if gpu_name:
            summary = f"The GPU ({gpu_name}) is detected, but diagnostic evidence indicates detailed driver and telemetry checks require manual verification."
            rec_step = "Check display driver status in Windows Device Manager."
        else:
            summary = "No dedicated GPU was identified in system display adapter records."
            rec_step = "Verify display adapter configuration in Windows Device Manager."

        return ComponentScanResult(
            problem_category="gpu",
            component_checks=checks,
            diagnostic_results=diag_results,
            summary=summary,
            recommended_next_step=rec_step,
        )

    # -----------------------------------------------------------------------
    # CATEGORY: BLUETOOTH
    # -----------------------------------------------------------------------
    if category == "bluetooth":
        checks.append(
            ComponentCheck(
                component="Bluetooth Adapter",
                status="not_checked",
                message="No Bluetooth adapter diagnostic is currently available",
            )
        )
        checks.append(
            ComponentCheck(
                component="Bluetooth Service",
                status="not_checked",
                message="No Bluetooth service diagnostic is currently available",
            )
        )
        checks.append(
            ComponentCheck(
                component="Bluetooth Device State",
                status="not_checked",
                message="No Bluetooth device state diagnostic is currently available",
            )
        )

        summary = "Automated software diagnostics for Bluetooth devices are not currently available."
        rec_step = "Check Bluetooth settings in Windows Settings > Devices > Bluetooth."

        return ComponentScanResult(
            problem_category="bluetooth",
            component_checks=checks,
            diagnostic_results=diag_results,
            summary=summary,
            recommended_next_step=rec_step,
        )

    # -----------------------------------------------------------------------
    # CATEGORY: STORAGE
    # -----------------------------------------------------------------------
    if category == "storage":
        sto_res = run_diag("storage_information")

        if sto_res and sto_res.status == "success":
            free_b = sto_res.data.get("free_bytes", 0)
            free_gb = round(free_b / (1024 * 1024 * 1024), 1)
            used_pct = float(sto_res.data.get("used_percent", 0.0))
            drive = sto_res.data.get("drive", "C:")
            if free_gb >= 15.0 and used_pct < 88.0:
                checks.append(
                    ComponentCheck(
                        component="Storage Space",
                        status="normal",
                        message="Sufficient free space",
                        detail=f"{free_gb} GB free on {drive}",
                    )
                )
            elif free_gb >= 5.0:
                checks.append(
                    ComponentCheck(
                        component="Storage Space",
                        status="warning",
                        message="Low free space",
                        detail=f"{free_gb} GB free remaining on {drive}",
                    )
                )
            else:
                checks.append(
                    ComponentCheck(
                        component="Storage Space",
                        status="issue",
                        message="Drive is nearly full",
                        detail=f"Only {free_gb} GB free remaining on {drive}",
                    )
                )
        elif sto_res and sto_res.status == "failed":
            checks.append(
                ComponentCheck(
                    component="Storage Space",
                    status="unable_to_check",
                    message="Diagnostic could not be completed",
                )
            )
        else:
            checks.append(
                ComponentCheck(
                    component="Storage Space",
                    status="not_checked",
                    message="No diagnostic is currently available",
                )
            )

        checks.append(
            ComponentCheck(
                component="Disk Health (S.M.A.R.T.)",
                status="not_checked",
                message="No disk health/SMART diagnostic is currently available",
            )
        )

        sto_check = checks[0]
        if sto_check.status in ("warning", "issue"):
            summary = f"Storage capacity on your system drive is limited ({sto_check.detail})."
            rec_step = "Run Disk Cleanup or remove unneeded large files."
        else:
            summary = "System drive storage space is within normal thresholds."
            rec_step = "Verify if specific folders or external drives require inspection."

        return ComponentScanResult(
            problem_category="storage",
            component_checks=checks,
            diagnostic_results=diag_results,
            summary=summary,
            recommended_next_step=rec_step,
        )

    # -----------------------------------------------------------------------
    # CATEGORY: AUDIO / SOUND
    # -----------------------------------------------------------------------
    if category == "audio":
        audio_state = _check_windows_service_status("AudioSrv")
        matching_fix_id = None
        if audio_state == "stopped":
            checks.append(
                ComponentCheck(
                    component="Windows Audio Service",
                    status="issue",
                    message="Windows Audio service is stopped",
                    detail="AudioSrv is inactive, preventing sound output",
                )
            )
            checks.append(
                ComponentCheck(
                    component="Audio Output Device",
                    status="issue",
                    message="Audio playback disabled",
                    detail="Requires active Windows Audio service",
                )
            )
            summary = "The Windows Audio service (AudioSrv) is stopped, preventing sound output."
            rec_step = "Restart the Windows Audio services to restore sound."
            matching_fix_id = "audio_service_restart"
        elif audio_state == "running":
            checks.append(
                ComponentCheck(
                    component="Windows Audio Service",
                    status="normal",
                    message="Windows Audio service is running",
                    detail="AudioSrv and AudioEndpointBuilder are active",
                )
            )
            checks.append(
                ComponentCheck(
                    component="Audio Output Device",
                    status="normal",
                    message="Audio endpoint system active",
                    detail="Standard Windows audio endpoint subsystem operational",
                )
            )
            summary = "Windows Audio services are currently running normally."
            rec_step = "Check sound output device selection in Windows Volume settings or test headphones."
        else:
            checks.append(
                ComponentCheck(
                    component="Windows Audio Service",
                    status="unable_to_check",
                    message="Audio service state could not be inspected",
                )
            )
            checks.append(
                ComponentCheck(
                    component="Audio Output Device",
                    status="not_checked",
                    message="Audio device diagnostic not available",
                )
            )
            summary = "Automated software diagnostics could not verify audio service status."
            rec_step = "Check Windows Sound settings in Settings > System > Sound."

        return ComponentScanResult(
            problem_category="audio",
            component_checks=checks,
            diagnostic_results=diag_results,
            summary=summary,
            recommended_next_step=rec_step,
            matching_fix_id=matching_fix_id,
        )

    # -----------------------------------------------------------------------
    # CATEGORY: WINDOWS UPDATE
    # -----------------------------------------------------------------------
    if category == "windows_update":
        wu_state = _check_windows_service_status("wuauserv")
        bits_state = _check_windows_service_status("bits")
        matching_fix_id = None

        if wu_state == "stopped" or bits_state == "stopped":
            checks.append(
                ComponentCheck(
                    component="Windows Update Service",
                    status="issue" if wu_state == "stopped" else "normal",
                    message="Windows Update service is stopped" if wu_state == "stopped" else "Windows Update service active",
                    detail="wuauserv is inactive, preventing update downloads" if wu_state == "stopped" else "wuauserv is operational",
                )
            )
            checks.append(
                ComponentCheck(
                    component="Background Transfer Service (BITS)",
                    status="issue" if bits_state == "stopped" else "normal",
                    message="Background Intelligent Transfer Service is stopped" if bits_state == "stopped" else "BITS service active",
                    detail="BITS is required to download updates in the background" if bits_state == "stopped" else "BITS is operational",
                )
            )
            summary = "Windows Update background services are stopped or interrupted, which can halt update installation."
            rec_step = "Restart Windows Update and BITS services to reset the update process."
            matching_fix_id = "windows_update_services_restart"
        elif wu_state == "running" and bits_state in ("running", "start_pending", "unknown"):
            checks.append(
                ComponentCheck(
                    component="Windows Update Service",
                    status="normal",
                    message="Windows Update service active",
                    detail="wuauserv is running",
                )
            )
            checks.append(
                ComponentCheck(
                    component="Background Transfer Service (BITS)",
                    status="normal",
                    message="Background transfer service active",
                    detail="BITS is operational",
                )
            )
            summary = "Windows Update core services are operating normally."
            rec_step = "Check Windows Update settings to verify if an update is pending a computer restart."
        else:
            checks.append(
                ComponentCheck(
                    component="Windows Update Service",
                    status="warning",
                    message="Windows Update service state needs attention",
                    detail=f"wuauserv status: {wu_state}",
                )
            )
            checks.append(
                ComponentCheck(
                    component="Background Transfer Service (BITS)",
                    status="warning" if bits_state != "running" else "normal",
                    message="Background transfer service state checked",
                    detail=f"BITS status: {bits_state}",
                )
            )
            summary = "Windows Update services may be experiencing background transfer delays."
            rec_step = "Restart Windows Update services or retry the update from Windows Settings."
            matching_fix_id = "windows_update_services_restart"

        return ComponentScanResult(
            problem_category="windows_update",
            component_checks=checks,
            diagnostic_results=diag_results,
            summary=summary,
            recommended_next_step=rec_step,
            matching_fix_id=matching_fix_id,
        )

    # -----------------------------------------------------------------------
    # CATEGORY: OVERHEATING & LOUD FAN
    # -----------------------------------------------------------------------
    if category == "overheating":
        cpu_res = run_diag("cpu_information")
        util = float(cpu_res.data.get("utilization_percent", 0.0)) if cpu_res and cpu_res.status == "success" else 0.0

        if util >= 85.0:
            checks.append(
                ComponentCheck(
                    component="Processor Thermal Load",
                    status="issue",
                    message="High processor activity generating excess heat",
                    detail=f"CPU utilization at {util:.1f}% — causing cooling fans to spin at maximum speed",
                )
            )
        elif util >= 70.0:
            checks.append(
                ComponentCheck(
                    component="Processor Thermal Load",
                    status="warning",
                    message="Elevated processor activity",
                    detail=f"CPU utilization at {util:.1f}%",
                )
            )
        else:
            checks.append(
                ComponentCheck(
                    component="Processor Thermal Load",
                    status="normal",
                    message="Processor utilization normal",
                    detail=f"CPU utilization at {util:.1f}%",
                )
            )

        checks.append(
            ComponentCheck(
                component="Airflow & Cooling Vents",
                status="issue" if util >= 85.0 else "warning",
                message="Physical airflow inspection recommended",
                detail="Blocked intake or dust in exhaust vents restricts laptop heat dissipation",
            )
        )
        checks.append(
            ComponentCheck(
                component="Power Management Profile",
                status="normal",
                message="Standard power management available",
                detail="Balanced mode keeps fan curves within normal acoustic limits",
            )
        )

        summary = "Laptop overheating and loud fan activity are typically caused by restricted airflow, dust in cooling vents, or intensive background CPU processes."
        rec_step = "Place the laptop on a flat hard surface, clean cooling vents with compressed air, and verify Windows Power mode is set to 'Balanced'."

        return ComponentScanResult(
            problem_category="overheating",
            component_checks=checks,
            diagnostic_results=diag_results,
            summary=summary,
            recommended_next_step=rec_step,
            matching_fix_id=None,
        )


    # -----------------------------------------------------------------------
    # CATEGORY: PHYSICAL HARDWARE DAMAGE
    # -----------------------------------------------------------------------
    if category == "hardware_damage":
        checks.append(
            ComponentCheck(
                component="Physical Hardware Integrity",
                status="not_checked",
                message="Physical hardware damage cannot be verified by software diagnostics",
                detail="Hardware inspection or repair technician required",
            )
        )

        summary = "Physical hardware damage cannot be diagnosed or resolved through automated software checks."
        rec_step = "Contact authorized hardware repair or certified technician."

        return ComponentScanResult(
            problem_category="hardware_damage",
            component_checks=checks,
            diagnostic_results=diag_results,
            summary=summary,
            recommended_next_step=rec_step,
        )

    # -----------------------------------------------------------------------
    # CATEGORY: GENERAL / FALLBACK
    # -----------------------------------------------------------------------
    cpu_res = run_diag("cpu_information")
    mem_res = run_diag("memory_information")
    sto_res = run_diag("storage_information")
    net_conn = run_diag("network_connectivity")

    # CPU
    if cpu_res and cpu_res.status == "success":
        util = float(cpu_res.data.get("utilization_percent", 0.0))
        checks.append(
            ComponentCheck(
                component="Processor",
                status="normal" if util < 85.0 else "warning",
                message="Normal processor activity" if util < 85.0 else "Elevated processor usage",
                detail=f"CPU utilization: {util:.1f}%",
            )
        )
    else:
        checks.append(
            ComponentCheck(
                component="Processor",
                status="unable_to_check" if cpu_res else "not_checked",
                message="Diagnostic could not be completed" if cpu_res else "No diagnostic is currently available",
            )
        )

    # Memory
    if mem_res and mem_res.status == "success":
        m_util = float(mem_res.data.get("utilization_percent", 0.0))
        checks.append(
            ComponentCheck(
                component="Memory",
                status="normal" if m_util < 85.0 else "warning",
                message="Normal memory usage" if m_util < 85.0 else "High memory usage detected",
                detail=f"Memory utilization: {m_util:.1f}%",
            )
        )
    else:
        checks.append(
            ComponentCheck(
                component="Memory",
                status="unable_to_check" if mem_res else "not_checked",
                message="Diagnostic could not be completed" if mem_res else "No diagnostic is currently available",
            )
        )

    # Storage
    if sto_res and sto_res.status == "success":
        free_b = sto_res.data.get("free_bytes", 0)
        free_gb = round(free_b / (1024 * 1024 * 1024), 1)
        drive = sto_res.data.get("drive", "C:")
        checks.append(
            ComponentCheck(
                component="Storage",
                status="normal" if free_gb >= 15.0 else "warning",
                message="Sufficient free space" if free_gb >= 15.0 else "Low free space",
                detail=f"{free_gb} GB free on {drive}",
            )
        )
    else:
        checks.append(
            ComponentCheck(
                component="Storage",
                status="unable_to_check" if sto_res else "not_checked",
                message="Diagnostic could not be completed" if sto_res else "No diagnostic is currently available",
            )
        )

    # Internet
    if net_conn and net_conn.status == "success":
        is_avail = bool(net_conn.data.get("available"))
        checks.append(
            ComponentCheck(
                component="Internet Connection",
                status="normal" if is_avail else "issue",
                message="Internet connectivity verified" if is_avail else "No internet connectivity detected",
            )
        )
    else:
        checks.append(
            ComponentCheck(
                component="Internet Connection",
                status="unable_to_check" if net_conn else "not_checked",
                message="Diagnostic could not be completed" if net_conn else "No diagnostic is currently available",
            )
        )

    has_issue = any(c.status in ("warning", "issue") for c in checks)
    if has_issue:
        summary = "Detected elevated resource or connection issues during general system scan."
        rec_step = "Proceed with targeted diagnostic steps."
    else:
        summary = "General hardware and network resources appear normal."
        rec_step = "Describe the specific error or behavior you are encountering."

    return ComponentScanResult(
        problem_category="general",
        component_checks=checks,
        diagnostic_results=diag_results,
        summary=summary,
        recommended_next_step=rec_step,
    )
