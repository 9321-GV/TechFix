from fastapi.testclient import TestClient

from app.main import app
from app.services.chat.orchestrator import GroundedChatResult
from app.services.llm.exceptions import LLMProviderError
from app.services.chat.orchestrator import get_chat_orchestrator


client = TestClient(app)


class StubChatOrchestrator:
    def __init__(
        self,
        response: str | None = None,
        error: Exception | None = None,
        sources: list[dict[str, str]] | None = None,
    ) -> None:
        self.response = response
        self.error = error
        self.sources = sources or []

    def respond(self, message: str):
        if self.error:
            raise self.error
        assert self.response is not None
        return GroundedChatResult(response=self.response, sources=self.sources)


def test_chat_returns_mocked_service_response() -> None:
    app.dependency_overrides[get_chat_orchestrator] = lambda: StubChatOrchestrator(
        response="Mocked reply",
        sources=[{"document_name": "sample.md", "source": "windows/sample.md"}],
    )
    try:
        response = client.post("/api/chat", json={"message": "My laptop is slow"})
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json() == {
        "response": "Mocked reply",
        "sources": [{"document_name": "sample.md", "source": "windows/sample.md"}],
    }


def test_chat_rejects_empty_message() -> None:
    response = client.post("/api/chat", json={"message": "   "})

    assert response.status_code == 422
    # Phase 19: consistent error response wraps detail in {"error": ..., "detail": [...]}
    body = response.json()
    assert body["error"] == "validation_error"
    assert body["detail"][0]["msg"] == "Value error, message must not be empty"


def test_chat_returns_configuration_error_without_api_key(monkeypatch) -> None:
    # Note: Ollama doesn't require an API key, so this test is removed.
    # The provider is always configured. Connection errors are handled as provider errors.
    pass


def test_chat_returns_provider_error() -> None:
    app.dependency_overrides[get_chat_orchestrator] = lambda: StubChatOrchestrator(
        error=LLMProviderError("Provider unavailable")
    )
    try:
        response = client.post("/api/chat", json={"message": "Hello"})
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 502
    # Phase 19: consistent error response
    body = response.json()
    assert body["error"] == "provider_error"
    assert body["detail"] == "LLM provider could not generate a response."
