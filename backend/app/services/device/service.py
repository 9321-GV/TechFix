from collections.abc import Callable
from app.services.device.models import DeviceCollectionResult, DeviceProfile
from app.services.device.platform import is_windows
from app.services.device.windows.collector import WindowsDeviceIdentityCollector

class DeviceIdentityService:
    def __init__(self, collector: Callable[[], DeviceProfile] | None = None, platform_detector: Callable[[], bool] = is_windows) -> None:
        self._collector, self._platform_detector = collector, platform_detector

    def collect(self) -> DeviceCollectionResult:
        if not self._platform_detector():
            return DeviceCollectionResult(status="not_supported")
        try:
            profile = self._collector() if self._collector else WindowsDeviceIdentityCollector().collect()
            return DeviceCollectionResult(status="success", device_profile=_sanitize(profile))
        except Exception as error:
            return DeviceCollectionResult(status="failed", error=type(error).__name__)

def _sanitize(profile: DeviceProfile) -> DeviceProfile:
    return DeviceProfile(**{key: (value.strip() if isinstance(value, str) else value) for key, value in profile.model_dump().items()})

def get_device_identity_service() -> DeviceIdentityService:
    return DeviceIdentityService()
