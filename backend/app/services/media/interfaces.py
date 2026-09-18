from typing import Protocol
from app.services.media.models import ImageAnalysisResult

class MediaAnalyzer(Protocol):
    def analyze(self, image_bytes: bytes, mime_type: str) -> ImageAnalysisResult:
        """Analyze image bytes and return structured, visible evidence."""
