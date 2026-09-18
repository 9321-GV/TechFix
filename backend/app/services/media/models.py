from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

class ImageAnalysisResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["success", "failed"]
    findings: list[str] = Field(default_factory=list)
    visible_text: list[str] = Field(default_factory=list)
    ui_elements: list[str] = Field(default_factory=list)
    error_messages: list[str] = Field(default_factory=list)
    device_clues: list[str] = Field(default_factory=list)
    observations: list[str] = Field(default_factory=list)
    source_type: Literal["image"] = "image"
