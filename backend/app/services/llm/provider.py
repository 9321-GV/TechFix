"""Provider interface and Ollama implementation for text generation."""

import time
import logging
import httpx
from typing import Protocol, Optional, Any

from app.services.llm.exceptions import LLMConfigurationError, LLMProviderError
from app.config import get_settings

_logger = logging.getLogger("techfix.llm")


OLLAMA_DEFAULT_URL = "http://127.0.0.1:11434"
OLLAMA_DEFAULT_MODEL = "qwen3-vl:4b-instruct"


# Per-request timing instrumentation (used by service.py to log timings)
_LAST_TIMING_MS: dict[str, float] = {}


def get_last_inference_timing_ms() -> float:
    """Return the elapsed milliseconds for the most recent Ollama call."""
    return _LAST_TIMING_MS.get("last", 0.0)


class LLMProvider(Protocol):
    """Contract implemented by any text-generation provider."""

    def generate_response(
        self,
        message: str,
        context: str | None = None,
        instructions: str | None = None,
    ) -> str:
        """Generate a text response using an optional retrieved context."""

    def generate_structured_response(
        self,
        message: str,
        context: str | None,
        instructions: str,
        json_schema: dict,
    ) -> str:
        """Generate a response constrained to a JSON schema.

        Used when the caller needs structured output (e.g. troubleshooting
        decisions).  The response is guaranteed to match ``json_schema``.
        """

    def generate_image_response(
        self, image_data: str, mime_type: str, instructions: str, json_schema: dict | None = None
    ) -> str:
        """Generate text from an image using the provider's vision capability.

        If ``json_schema`` is provided, the response is constrained to that
        schema (Ollama ``format`` parameter).  Otherwise natural language is
        returned.
        """


class OllamaProvider:
    """Ollama REST API implementation of ``LLMProvider``."""

    def __init__(
        self,
        base_url: str,
        model: str,
        timeout: float | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model

        if timeout is None:
            timeout = get_settings().llm_timeout_seconds

        self._timeout = timeout
        self._client = httpx.Client(timeout=timeout)

    def _llm_options(self) -> dict:
        """Build Ollama request options from configured limits."""
        settings = get_settings()
        return {
            "num_predict": settings.llm_num_predict_chat,
            "temperature": settings.llm_temperature,
            "top_p": settings.llm_top_p,
        }

    def generate_response(
        self,
        message: str,
        context: str | None = None,
        instructions: str | None = None,
    ) -> str:
        """Generate text through Ollama without exposing SDK details upstream."""
        prompt = []
        if instructions:
            prompt.append({"role": "system", "content": instructions})
        else:
            prompt.append({
                "role": "system",
                "content": (
                    "You are TechFix, a friendly troubleshooting assistant for non-technical "
                    "Windows laptop users. Use retrieved context when answering technical "
                    "questions. Do not invent device-specific facts that are not supported by "
                    "the retrieved context. If the context is insufficient, clearly say that "
                    "more information is needed. Do not claim a problem is solved unless it has "
                    "actually been verified. Keep instructions simple and conversational."
                ),
            })
        prompt.append({"role": "user", "content": _build_input(message, context)})

        full_prompt = "\n".join(
            c["content"] for c in prompt
        )
        options = self._llm_options()
        num_predict = options["num_predict"]

        response_text, done_reason = self._request_text_completion(
            prompt, options, message, full_prompt, num_predict
        )
        if done_reason == "length" and response_text.strip():
            continuation_prompt = [
                *prompt,
                {"role": "assistant", "content": response_text},
                {
                    "role": "user",
                    "content": (
                        "Continue from the exact end of your previous message. Do not repeat "
                        "or summarize any part already written. Finish the current thought, "
                        "then give the requested next action."
                    ),
                },
            ]
            try:
                continuation_text, continuation_reason = self._request_text_completion(
                    continuation_prompt,
                    options,
                    message,
                    full_prompt,
                    num_predict,
                )
            except LLMProviderError:
                return _add_incomplete_response_notice(
                    response_text,
                    "**Response interrupted.** I couldn’t finish this answer. Tell me the "
                    "last complete step you reached, and I’ll continue from there.",
                )
            response_text = _join_continuation(response_text, continuation_text)
            if continuation_reason == "length":
                response_text = _add_incomplete_response_notice(
                    response_text,
                    "**Response limit reached.** This answer may be incomplete. Tell me the "
                    "last complete step you reached, and I’ll continue from there.",
                )
        return response_text

    def _request_text_completion(
        self,
        messages: list[dict[str, str]],
        options: dict[str, Any],
        user_message: str,
        full_prompt: str,
        num_predict: int,
    ) -> tuple[str, str | None]:
        started_at = time.monotonic()
        try:
            result = self._client.post(
                f"{self._base_url}/api/chat",
                json={
                    "model": self._model,
                    "messages": messages,
                    "stream": False,
                    "options": options,
                },
            )
        except httpx.ConnectError as error:
            _log_llm(started_at, user_message, full_prompt, num_predict, 0, "failed")
            raise LLMProviderError("Ollama service is not available.") from error
        except httpx.TimeoutException as error:
            _log_llm(started_at, user_message, full_prompt, num_predict, 0, "timeout")
            raise LLMProviderError("Ollama request timed out.") from error
        except Exception as error:
            _log_llm(started_at, user_message, full_prompt, num_predict, 0, "failed")
            raise LLMProviderError(f"Ollama chat request failed: {error}") from error

        elapsed_ms = (time.monotonic() - started_at) * 1000
        if result.status_code == 404:
            _log_llm(started_at, user_message, full_prompt, num_predict, elapsed_ms, "model_not_found")
            raise LLMProviderError("Ollama model not found. Ensure the model is pulled.")
        if result.status_code != 200:
            _log_llm(started_at, user_message, full_prompt, num_predict, elapsed_ms, f"http_{result.status_code}")
            raise LLMProviderError(f"Ollama returned HTTP {result.status_code}.")

        try:
            response_data = result.json()
        except Exception as error:
            _log_llm(started_at, user_message, full_prompt, num_predict, elapsed_ms, "invalid_json")
            raise LLMProviderError("Ollama returned invalid JSON response.") from error

        if not isinstance(response_data, dict):
            _log_llm(started_at, user_message, full_prompt, num_predict, elapsed_ms, "invalid_json")
            raise LLMProviderError("Ollama returned an invalid chat response.")
        response_message = response_data.get("message")
        if not isinstance(response_message, dict) or not isinstance(
            response_message.get("content"), str
        ):
            _log_llm(started_at, user_message, full_prompt, num_predict, elapsed_ms, "no_output")
            raise LLMProviderError("Ollama returned no text output.")

        response_text = response_message["content"]
        done_reason = response_data.get("done_reason")
        status = "length_limit" if done_reason == "length" else "success"
        _log_llm(
            started_at,
            user_message,
            full_prompt,
            num_predict,
            elapsed_ms,
            status,
            response_text,
        )
        return response_text, done_reason if isinstance(done_reason, str) else None

    def generate_structured_response(
        self,
        message: str,
        context: str | None,
        instructions: str,
        json_schema: dict,
    ) -> str:
        """Generate a response constrained to a JSON schema via Ollama structured output."""
        settings = get_settings()
        prompt = [{"role": "system", "content": instructions}]
        prompt.append({"role": "user", "content": _build_input(message, context)})

        full_prompt = "\n".join(c["content"] for c in prompt)
        options = self._llm_options()
        options["num_predict"] = settings.llm_num_predict_structured
        num_predict = options["num_predict"]

        started_at = time.monotonic()
        try:
            result = self._client.post(
                f"{self._base_url}/api/chat",
                json={
                    "model": self._model,
                    "messages": prompt,
                    "stream": False,
                    "format": json_schema,
                    "options": options,
                },
            )
        except httpx.ConnectError as error:
            elapsed_ms = (time.monotonic() - started_at) * 1000
            _log_llm(started_at, message, full_prompt, num_predict, elapsed_ms, "failed")
            raise LLMProviderError("Ollama service is not available.") from error
        except httpx.TimeoutException as error:
            elapsed_ms = (time.monotonic() - started_at) * 1000
            _log_llm(started_at, message, full_prompt, num_predict, elapsed_ms, "timeout")
            raise LLMProviderError("Ollama request timed out.") from error
        except Exception as error:
            elapsed_ms = (time.monotonic() - started_at) * 1000
            _log_llm(started_at, message, full_prompt, num_predict, elapsed_ms, "failed")
            raise LLMProviderError(f"Ollama structured request failed: {error}") from error

        elapsed_ms = (time.monotonic() - started_at) * 1000
        _LAST_TIMING_MS["last"] = elapsed_ms

        if result.status_code == 404:
            _log_llm(started_at, message, full_prompt, num_predict, elapsed_ms, "model_not_found")
            raise LLMProviderError("Ollama model not found. Ensure the model is pulled.")
        if result.status_code != 200:
            _log_llm(started_at, message, full_prompt, num_predict, elapsed_ms, f"http_{result.status_code}")
            raise LLMProviderError(f"Ollama returned HTTP {result.status_code}.")

        try:
            response_data = result.json()
        except Exception as error:
            _log_llm(started_at, message, full_prompt, num_predict, elapsed_ms, "invalid_json")
            raise LLMProviderError("Ollama returned invalid structured JSON response.") from error

        if not isinstance(response_data, dict):
            _log_llm(started_at, message, full_prompt, num_predict, elapsed_ms, "invalid_json")
            raise LLMProviderError("Ollama returned an invalid structured response.")
        response_message = response_data.get("message")
        if not isinstance(response_message, dict) or not isinstance(
            response_message.get("content"), str
        ):
            _log_llm(started_at, message, full_prompt, num_predict, elapsed_ms, "no_output")
            raise LLMProviderError("Ollama returned no structured output.")

        response_text = response_message["content"]
        done_reason = response_data.get("done_reason")
        if done_reason == "length":
            _log_llm(started_at, message, full_prompt, num_predict, elapsed_ms, "length_limit", response_text)
            raise LLMProviderError("Ollama truncated a structured response at the output limit.")
        _log_llm(started_at, message, full_prompt, num_predict, elapsed_ms, "success", response_text)
        return response_text

    def generate_image_response(
        self,
        image_data: str,
        mime_type: str,
        instructions: str,
        json_schema: dict | None = None,
    ) -> str:
        """Generate text from an image using Ollama vision capability.

        When ``json_schema`` is provided, Ollama's ``format`` parameter is set
        so the response is constrained to the supplied JSON schema.
        """
        settings = get_settings()
        # Image data is already base64 encoded, Ollama expects it directly in messages
        prompt = [
            {"role": "system", "content": instructions},
            {
                "role": "user",
                "content": "Identify visible troubleshooting evidence.",
                "images": [image_data],
            },
        ]

        full_prompt = "\n".join(c["content"] for c in prompt)
        num_predict = settings.llm_num_predict_structured
        options = {
            **self._llm_options(),
            "num_predict": num_predict,
        }

        payload: dict = {
            "model": self._model,
            "messages": prompt,
            "stream": False,
            "options": options,
        }
        if json_schema is not None:
            payload["format"] = json_schema

        started_at = time.monotonic()
        try:
            result = self._client.post(
                f"{self._base_url}/api/chat",
                json=payload,
            )
        except httpx.ConnectError as error:
            elapsed_ms = (time.monotonic() - started_at) * 1000
            _log_llm(started_at, "[image]", full_prompt, num_predict, elapsed_ms, "failed")
            raise LLMProviderError("Ollama service is not available.") from error
        except httpx.TimeoutException as error:
            elapsed_ms = (time.monotonic() - started_at) * 1000
            _log_llm(started_at, "[image]", full_prompt, num_predict, elapsed_ms, "timeout")
            raise LLMProviderError("Ollama image request timed out.") from error
        except Exception as error:
            elapsed_ms = (time.monotonic() - started_at) * 1000
            _log_llm(started_at, "[image]", full_prompt, num_predict, elapsed_ms, "failed")
            raise LLMProviderError("Ollama image request failed.") from error

        elapsed_ms = (time.monotonic() - started_at) * 1000

        if result.status_code == 404:
            _log_llm(started_at, "[image]", full_prompt, num_predict, elapsed_ms, "model_not_found")
            raise LLMProviderError("Ollama model not found. Ensure the model is pulled.")
        if result.status_code != 200:
            _log_llm(started_at, "[image]", full_prompt, num_predict, elapsed_ms, f"http_{result.status_code}")
            raise LLMProviderError(f"Ollama returned HTTP {result.status_code}.")

        try:
            response_data = result.json()
        except Exception as error:
            _log_llm(started_at, "[image]", full_prompt, num_predict, elapsed_ms, "invalid_json")
            raise LLMProviderError("Ollama returned invalid JSON response for image analysis.") from error

        if "message" not in response_data or "content" not in response_data["message"]:
            _log_llm(started_at, "[image]", full_prompt, num_predict, elapsed_ms, "no_output")
            raise LLMProviderError("Ollama returned no image analysis text.")

        response_text = response_data["message"]["content"]
        _log_llm(started_at, "[image]", full_prompt, num_predict, elapsed_ms, "success", response_text)
        return response_text


def _join_continuation(response: str, continuation: str) -> str:
    """Append continuation text while removing a repeated boundary overlap."""
    max_overlap = min(len(response), len(continuation), 2048)
    for overlap_size in range(max_overlap, 7, -1):
        repeated_phrase = response[-overlap_size:]
        search_end = min(len(continuation), 96 + overlap_size)
        repeated_at = continuation.find(repeated_phrase, 0, search_end)
        if repeated_at >= 0:
            continuation = continuation[repeated_at + overlap_size:]
            break
    if not continuation:
        return response
    if response and not response[-1].isspace() and not continuation[0].isspace():
        return f"{response} {continuation}"
    return response + continuation


def _add_incomplete_response_notice(response: str, notice: str) -> str:
    """Keep cut-off prose visible while clearly marking it incomplete."""
    completed = response.rstrip()
    if sum(line.lstrip().startswith("```") for line in completed.splitlines()) % 2:
        completed += "\n```"
    return f"{completed}\n\n{notice}"


def _log_llm(
    started_at: float,
    message: str,
    prompt: str,
    num_predict: int,
    duration_ms: float,
    status: str,
    response_text: str | None = None,
) -> None:
    """Emit a structured LLM performance log record."""
    _logger.info(
        "[TechFix LLM] model=%s prompt_chars=%d num_predict=%d duration_ms=%.1f status=%s response_chars=%d",
        get_settings().ollama_model,
        len(prompt),
        num_predict,
        duration_ms,
        status,
        len(response_text) if response_text else 0,
    )


def _build_input(message: str, context: str | None) -> str:
    """Keep retrieved context distinct from the user's message in provider input."""
    if not context:
        return message
    return f"Retrieved context:\n{context}\n\nUser message:\n{message}"