"""Errors raised by the LLM integration layer."""


class LLMConfigurationError(Exception):
    """Raised when the LLM integration is not configured."""


class LLMProviderError(Exception):
    """Raised when an LLM provider cannot generate a response."""
