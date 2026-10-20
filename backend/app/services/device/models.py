from typing import Literal
from pydantic import BaseModel, ConfigDict

class DeviceProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    manufacturer: str | None = None
    model: str | None = None
    operating_system: str | None = None
    os_version: str | None = None
    os_build: str | None = None
    architecture: str | None = None
    cpu_model: str | None = None
    logical_processors: int | None = None
    total_memory_bytes: int | None = None
    installed_memory_bytes: int | None = None
    gpu_model: str | None = None
    storage_total_bytes: int | None = None
    storage_free_bytes: int | None = None

class DeviceCollectionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["success", "not_supported", "unavailable", "failed"]
    device_profile: DeviceProfile | None = None
    error: str | None = None
