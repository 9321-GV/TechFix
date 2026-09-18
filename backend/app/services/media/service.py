from app.config import get_settings
from app.services.media.interfaces import MediaAnalyzer
from app.services.media.models import ImageAnalysisResult
from app.services.media.image.analyzer import OllamaImageAnalyzer

class MediaValidationError(ValueError):
    pass

class ImageAnalysisService:
    def __init__(self, analyzer: MediaAnalyzer, max_size: int, supported_types: tuple[str, ...]) -> None:
        self._analyzer, self._max_size, self._supported_types = analyzer, max_size, supported_types

    @property
    def max_size(self) -> int:
        return self._max_size

    def analyze(self, image_bytes: bytes, mime_type: str) -> ImageAnalysisResult:
        if not image_bytes:
            raise MediaValidationError("image upload is empty")
        if mime_type.lower() not in self._supported_types:
            raise MediaValidationError("unsupported image type")
        if len(image_bytes) > self._max_size:
            raise MediaValidationError("image exceeds the maximum allowed size")
        return self._analyzer.analyze(image_bytes, mime_type.lower())

def get_image_analysis_service() -> ImageAnalysisService:
    settings = get_settings()
    return ImageAnalysisService(OllamaImageAnalyzer(settings.ollama_base_url, settings.ollama_model), settings.max_image_upload_size, settings.supported_image_types)
