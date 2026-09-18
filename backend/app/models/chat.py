"""Schemas for the chat API."""

from pydantic import BaseModel, Field, field_validator


class ChatRequest(BaseModel):
    """A message submitted by a chat user."""

    message: str

    @field_validator("message")
    @classmethod
    def message_must_not_be_blank(cls, value: str) -> str:
        """Reject empty or whitespace-only messages."""
        if not value.strip():
            raise ValueError("message must not be empty")
        return value


class ChatResponse(BaseModel):
    """A generated chat response."""

    response: str
    sources: list["ChatSource"] = Field(default_factory=list)


class ChatSource(BaseModel):
    """Source metadata exposed for future frontend citations."""

    document_name: str
    source: str
