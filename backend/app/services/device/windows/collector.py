import platform
import psutil
from app.services.device.models import DeviceProfile

class WindowsDeviceIdentityCollector:
    """Read only, sanitized Windows identity collector."""

    def collect(self) -> DeviceProfile:
        manufacturer, model = _windows_manufacturer_model()
        os_name, os_version, os_build, os_edition = _windows_product_info()
        arch = _windows_architecture()
        cpu_name = _windows_cpu_name() or platform.processor() or platform.machine() or None
        installed_mem = _windows_installed_memory_bytes()
        gpu = _windows_gpu_model()
        storage_total, storage_free = _windows_storage_info()

        return DeviceProfile(
            manufacturer=manufacturer,
            model=model,
            operating_system=os_name or platform.system() or None,
            os_version=os_version or platform.release() or None,
            os_build=os_build or platform.version() or None,
            architecture=arch or platform.machine() or None,
            cpu_model=cpu_name,
            logical_processors=psutil.cpu_count(logical=True),
            total_memory_bytes=psutil.virtual_memory().total,
            installed_memory_bytes=installed_mem,
            gpu_model=gpu,
            storage_total_bytes=storage_total,
            storage_free_bytes=storage_free,
        )


def _windows_cpu_name() -> str | None:
    """Read friendly processor marketing name from the registry."""
    try:
        import winreg
        path = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            val = winreg.QueryValueEx(key, "ProcessorNameString")[0]
            if val and str(val).strip():
                return " ".join(str(val).split())
    except (ImportError, OSError):
        pass
    return None


def _windows_installed_memory_bytes() -> int | None:
    """Read physically installed RAM in bytes via Windows kernel32."""
    try:
        import ctypes
        mem_kb = ctypes.c_ulonglong()
        if ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(mem_kb)):
            return int(mem_kb.value) * 1024
    except Exception:
        pass
    return None


def _windows_gpu_model() -> str | None:
    """Read primary display graphics adapter name from the Windows registry."""
    try:
        import winreg
        path = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as k:
            i = 0
            gpus = []
            while True:
                try:
                    sub = winreg.EnumKey(k, i)
                    i += 1
                    if sub.isdigit():
                        with winreg.OpenKey(k, sub) as sub_k:
                            try:
                                desc = winreg.QueryValueEx(sub_k, "DriverDesc")[0]
                                if desc and str(desc).strip():
                                    desc_clean = str(desc).strip()
                                    if (
                                        desc_clean not in gpus
                                        and "basic render" not in desc_clean.lower()
                                        and "basic display" not in desc_clean.lower()
                                    ):
                                        gpus.append(desc_clean)
                            except OSError:
                                pass
                except OSError:
                    break
            if gpus:
                def _gpu_priority(name: str) -> int:
                    n = name.lower()
                    if "geforce" in n or "rtx" in n or "gtx" in n or "radeon" in n or "arc" in n:
                        return 0
                    if "nvidia" in n or "amd" in n:
                        return 1
                    return 2
                gpus.sort(key=_gpu_priority)
                return gpus[0]
    except Exception:
        pass
    return None


def _windows_storage_info() -> tuple[int | None, int | None]:
    """Read total and free storage bytes for the primary system drive (C:)."""
    try:
        usage = psutil.disk_usage("C:\\")
        return usage.total, usage.free
    except Exception:
        return None, None


def _windows_manufacturer_model() -> tuple[str | None, str | None]:
    """Read manufacturer and product name from the BIOS registry."""
    try:
        import winreg
        path = r"HARDWARE\\DESCRIPTION\\SYSTEM\\BIOS"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            def read(name: str) -> str | None:
                try:
                    value = winreg.QueryValueEx(key, name)[0]
                    return str(value).strip() or None
                except OSError:
                    return None
            return read("SystemManufacturer"), read("SystemProductName")
    except (ImportError, OSError):
        return None, None


def _windows_architecture() -> str | None:
    """Read the native OS architecture from the registry.

    Falls back to PROCESSOR_ARCHITECTURE if the modern key is missing.
    """
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Environment",
        ) as key:
            try:
                arch = winreg.QueryValueEx(key, "PROCESSOR_ARCHITECTURE")[0]
                return str(arch).strip() or None
            except OSError:
                return None
    except (ImportError, OSError):
        return None


def _windows_product_info() -> tuple[str | None, str | None, str | None, str | None]:
    """Return (product_name, version, build, edition) using the most accurate source.

    Strategy: prefer the modern Windows Registry (CurrentVersion + EditionID +
    ProductName) over the kernel version returned by ``platform.release()``.
    The kernel version (e.g. 10.0.22631) does not match the marketing name
    (Windows 11) so it must be translated to a product name.
    """
    try:
        import winreg
        cv = r"SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, cv) as key:
            def read(name: str) -> str | None:
                try:
                    value = winreg.QueryValueEx(key, name)[0]
                    return str(value).strip() or None
                except OSError:
                    return None

            product_name = read("ProductName")
            display_version = read("DisplayVersion")  # e.g. "23H2"
            current_build = read("CurrentBuildNumber")
            ubr = read("UBR")  # Update Build Revision
            edition_id = read("EditionID")
            installation_type = read("InstallationType")
            build_lab = read("BuildLabEx") or read("BuildLab")

        # Build a proper version string: prefer DisplayVersion (e.g. "23H2"),
        # fall back to ReleaseId, and always append the current build.
        version = display_version
        build = current_build
        if build and ubr:
            build = f"{build}.{ubr}"
        elif build_lab and not build:
            build = build_lab

        edition = edition_id
        if installation_type and installation_type not in (None, ""):
            edition = f"{edition_id} ({installation_type})" if edition_id else installation_type

        # Resolve product name. Some Windows builds ship only with a generic
        # "Windows 10" ProductName even on Windows 11; the build number is the
        # authoritative signal.
        resolved_name = _resolve_product_name(product_name, current_build, build_lab)

        return resolved_name, version, build, edition
    except (ImportError, OSError):
        return None, None, None, None


def _resolve_product_name(
    product_name: str | None,
    current_build: str | None,
    build_lab: str | None,
) -> str | None:
    """Translate kernel-version-based ProductName into the real marketing name.

    On modern Windows, the registry's ProductName may say "Windows 10" even on
    Windows 11, depending on the install. The build number is the only
    authoritative source for the marketing name.

    Reference: https://learn.microsoft.com/lifecycle/products/windows-11
    """
    if not product_name:
        # Without any signal we cannot guess. Return what we have rather than
        # fabricating a product name.
        return None

    name = product_name
    # Strip the kernel version (e.g. "Windows 10 Pro" -> "Windows")
    # If the build says Windows 11 but product_name still says "Windows 10",
    # the install is mislabelled and we need to correct it.
    build = current_build or (build_lab.split(".")[0] if build_lab else None)
    if build and build.isdigit():
        try:
            build_int = int(build)
        except ValueError:
            return name
        # Windows 11 builds start at 22000. Anything >= 22000 is Windows 11.
        if "Windows 10" in name and build_int >= 22000:
            return name.replace("Windows 10", "Windows 11")
    return name
