import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.services.media.models import ImageAnalysisResult
from app.services.media.service import ImageAnalysisService
from app.services.llm.exceptions import LLMProviderError
from app.services.media.service import get_image_analysis_service

class FakeAnalyzer:
    def __init__(self, result=None, error=None): self.result, self.error = result, error
    def analyze(self, image_bytes, mime_type):
        if self.error: raise self.error
        return self.result

def make_service(result=None, error=None, max_size=100):
    return ImageAnalysisService(FakeAnalyzer(result, error), max_size, ("image/png",))

def test_valid_image_upload_returns_structured_analysis():
    result = ImageAnalysisResult(status="success", visible_text=["Connected, No Internet"], observations=["Wi-Fi appears enabled"])
    app.dependency_overrides[get_image_analysis_service] = lambda: make_service(result)
    try:
        response = TestClient(app).post("/api/media/image/analyze", files={"file": ("screen.png", b"png", "image/png")})
    finally: app.dependency_overrides.clear()
    assert response.status_code == 200
    assert response.json()["visible_text"] == ["Connected, No Internet"]

@pytest.mark.parametrize("filename,mime,body,code", [("x.txt", "text/plain", b"x", 400), ("x.png", "image/png", b"", 400), ("x.png", "image/png", b"12345", 413)])
def test_image_validation(filename, mime, body, code):
    app.dependency_overrides[get_image_analysis_service] = lambda: make_service(max_size=4)
    try:
        response = TestClient(app).post("/api/media/image/analyze", files={"file": (filename, body, mime)})
    finally: app.dependency_overrides.clear()
    assert response.status_code == code

def test_provider_failure_is_safe():
    app.dependency_overrides[get_image_analysis_service] = lambda: make_service(error=LLMProviderError("secret"))
    try:
        response = TestClient(app).post("/api/media/image/analyze", files={"file": ("x.png", b"png", "image/png")})
    finally: app.dependency_overrides.clear()
    assert response.status_code == 502
    assert response.json()["detail"] != "secret"

def test_malformed_analyzer_response_rejected():
    with pytest.raises(Exception):
        ImageAnalysisResult.model_validate({"status": "success", "unexpected": True})
