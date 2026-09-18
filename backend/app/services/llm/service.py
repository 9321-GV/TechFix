"""Provider-neutral chat service."""

from app.config import get_settings
from app.services.llm.provider import LLMProvider, OllamaProvider


class ChatService:
    """Coordinates chat requests through an injected LLM provider."""

    def __init__(self, provider: LLMProvider) -> None:
        self._provider = provider

    def respond(
        self,
        message: str,
        context: str | None = None,
        instructions: str | None = None,
    ) -> str:
        """Generate a response to a validated user message and optional context."""
        return self._provider.generate_response(
            message, context=context, instructions=instructions
        )

    def respond_structured(
        self,
        message: str,
        context: str | None,
        instructions: str,
        json_schema: dict,
    ) -> str:
        """Generate a structured JSON response constrained to ``json_schema``."""
        return self._provider.generate_structured_response(
            message, context=context, instructions=instructions, json_schema=json_schema
        )


def get_chat_service() -> ChatService:
    """Create the configured chat service for an API request."""
    current_settings = get_settings()
    provider = OllamaProvider(
        base_url=current_settings.ollama_base_url,
        model=current_settings.ollama_model,
    )
    return ChatService(provider)