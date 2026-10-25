import httpx
import pytest

from app.config import get_settings
from app.services.llm.exceptions import LLMProviderError
from app.services.llm.provider import OllamaProvider


class FakeResponse:
    status_code = 200

    def __init__(self, content: str, done_reason: str) -> None:
        self.content = content
        self.done_reason = done_reason

    def json(self):
        return {
            "message": {"content": self.content},
            "done": True,
            "done_reason": self.done_reason,
        }


class FakeClient:
    def __init__(self, responses: list[FakeResponse]) -> None:
        self.responses = list(responses)
        self.calls = []

    def post(self, url, json):
        self.calls.append((url, json))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def _provider(responses):
    provider = OllamaProvider("http://ollama.test", "test-model")
    client = FakeClient(responses)
    provider._client = client
    provider._llm_options = lambda: {"num_predict": 500, "temperature": 0.2, "top_p": 0.9}
    return provider, client


def test_length_truncated_response_continues_once_without_repeating_boundary():
    provider, client = _provider([
        FakeResponse("Try these steps. First check the status and", "length"),
        FakeResponse("the status and report what you see.", "stop"),
    ])

    response = provider.generate_response("My connection is unstable.")

    assert response == "Try these steps. First check the status and report what you see."
    assert len(client.calls) == 2
    continuation_messages = client.calls[1][1]["messages"]
    assert continuation_messages[-2] == {
        "role": "assistant",
        "content": "Try these steps. First check the status and",
    }
    assert "Do not repeat or summarize" in continuation_messages[-1]["content"]
    assert client.calls[0][1]["options"]["num_predict"] == 500


def test_response_stopped_normally_is_not_retried():
    provider, client = _provider([FakeResponse("Complete answer.", "stop")])

    response = provider.generate_response("A question")

    assert response == "Complete answer."
    assert len(client.calls) == 1


def test_still_truncated_continuation_ends_with_clear_next_action():
    provider, client = _provider([
        FakeResponse("Check the connection. Next,", "length"),
        FakeResponse("restart the router and verify the result", "length"),
    ])

    response = provider.generate_response("My connection is unstable.")

    assert response.startswith("Check the connection. Next, restart the router")
    assert "**Response limit reached.**" in response
    assert "Tell me the last complete step you reached" in response
    assert len(client.calls) == 2


def test_failed_continuation_returns_partial_text_with_explicit_notice():
    provider, client = _provider([
        FakeResponse("**Check the status.** Next,", "length"),
        httpx.ConnectError("provider unavailable"),
    ])

    response = provider.generate_response("Help me troubleshoot.")

    assert response.startswith("**Check the status.** Next,")
    assert "**Response interrupted.**" in response
    assert "Tell me the last complete step you reached" in response
    assert len(client.calls) == 2


def test_incomplete_code_fence_is_closed_before_the_recovery_notice():
    provider, _ = _provider([
        FakeResponse("Use this command:\n```powershell\nGet-Help", "length"),
        FakeResponse("Get-Command", "length"),
    ])

    response = provider.generate_response("What should I check?")

    assert "Get-Help Get-Command" in response
    assert "\n```\n\n**Response limit reached.**" in response


def test_structured_generation_uses_its_configured_limit_and_rejects_truncation():
    provider, client = _provider([FakeResponse('{"status":', "length")])

    with pytest.raises(LLMProviderError, match="truncated a structured response"):
        provider.generate_structured_response(
            "Choose a next step",
            None,
            "Return JSON",
            {"type": "object"},
        )

    assert client.calls[0][1]["options"]["num_predict"] == (
        get_settings().llm_num_predict_structured
    )
