"""Final Phase 20 completion checks for wiring and deployment artifacts."""
import os
from pathlib import Path

from app.config import get_settings
from app.main import app
from app.services.config_validator import validate_settings


def test_openapi_documents_troubleshooting_errors_and_models():
    schema = app.openapi()
    for path in (
        "/api/troubleshoot/start",
        "/api/troubleshoot/{session_id}/respond",
        "/api/troubleshoot/{session_id}/diagnostic",
        "/api/troubleshoot/{session_id}/fix/approve",
    ):
        operation = schema["paths"][path]["post"]
        assert operation.get("description")
        assert "200" in operation["responses"]
        assert "404" in operation["responses"] or path.endswith("/start")


def test_malformed_integer_environment_is_reported(monkeypatch):
    monkeypatch.setenv("MAX_IMAGE_UPLOAD_SIZE", "not-an-int")
    settings = get_settings()
    assert any("MAX_IMAGE_UPLOAD_SIZE" in error for error in settings.config_errors)
    assert any("MAX_IMAGE_UPLOAD_SIZE" in error for error in validate_settings(settings))


def test_docker_packages_rag_but_not_runtime_database():
    dockerfile = Path(__file__).parents[1] / "Dockerfile"
    ignore = Path(__file__).parents[1] / ".dockerignore"
    text = dockerfile.read_text(encoding="utf-8")
    ignored = ignore.read_text(encoding="utf-8")
    assert "COPY data/rag_index.json" in text
    assert "data/techfix_sessions.db" in ignored
    assert ".env" in ignored

