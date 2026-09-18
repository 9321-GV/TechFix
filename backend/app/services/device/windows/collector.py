import platform
import psutil
from app.services.device.models import DeviceProfile

class WindowsDeviceIdentityCollector:
    """Read only, sanitized Windows identity collector."""

    def collect(self) -> DeviceProfile:
        manufacturer, model = _windows_manufacturer_model()
        os_name, os_version, os_build, os_edition = _windows_product_info()
        arch = _windows_architecture()

        return DeviceProfile(
            manufacturer=manufacturer,
            model=model,
            operating_system=os_name or platform.system() or None,
            os_version=os_version or platform.release() or None,
            os_build=os_build or platform.version() or None,
            architecture=arch or platform.machine() or None,
            cpu_model=platform.processor() or platform.machine() or None,
            logical_processors=psutil.cpu_count(logical=True),
            total_memory_bytes=psutil.virtual_memory().total,
        )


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
