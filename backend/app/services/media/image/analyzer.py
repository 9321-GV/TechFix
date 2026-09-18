import base64
import json
from pydantic import ValidationError
from app.services.llm.exceptions import LLMConfigurationError, LLMProviderError
from app.services.llm.provider import OllamaProvider
from app.services.media.models import ImageAnalysisResult

VISION_INSTRUCTIONS = """Analyze this screenshot only for directly visible troubleshooting evidence. Return ONLY JSON with keys status, findings, visible_text, ui_elements, error_messages, device_clues, observations, source_type. Do not infer or invent anything not visible. Keep lists concise and set source_type to image."""

class OllamaImageAnalyzer:
    def __init__(self, base_url: str, model: str) -> None:
        self._base_url, self._model = base_url, model

    def analyze(self, image_bytes: bytes, mime_type: str) -> ImageAnalysisResult:
        base64_data = base64.b64encode(image_bytes).decode('ascii')
        # Use Ollama structured output (format=) constrained to the Pydantic schema
        # so the model returns valid JSON matching the expected shape.
        schema = ImageAnalysisResult.model_json_schema()
        try:
            raw = OllamaProvider(self._base_url, self._model).generate_image_response(
                base64_data, mime_type, VISION_INSTRUCTIONS, json_schema=schema
            )
            payload = json.loads(raw)
            return ImageAnalysisResult.model_validate(payload)
        except (ValidationError, ValueError, json.JSONDecodeError) as error:
            raise LLMProviderError("Vision provider returned malformed analysis.") from error
        except Exception as error:
            raise LLMProviderError("Vision provider request failed.") from error
