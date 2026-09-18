from typing import Protocol
from app.services.device.models import DeviceProfile

class DeviceIdentityCollector(Protocol):
    def collect(self) -> DeviceProfile:
        """Collect sanitized troubleshooting-relevant device metadata."""
