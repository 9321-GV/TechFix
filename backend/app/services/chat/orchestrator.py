"""Coordinate retrieval-augmented chat without putting RAG logic in routes."""

from dataclasses import dataclass
from fastapi import Request

from app.config import get_settings
from app.services.llm.service import ChatService, get_chat_service
from app.services.rag.embeddings import HashingEmbeddingProvider
from app.services.rag.models import RetrievedChunk
from app.services.rag.retriever import Retriever
from app.services.rag.vector_store import LocalVectorStore


@dataclass(frozen=True)
class GroundedChatResult:
    """The generated response and source records for an API response."""

    response: str
    sources: list[dict[str, str]]


class ChatOrchestrator:
    """Retrieve context before asking the LLM for a conversational response."""

    def __init__(self, retriever: Retriever, llm_service: ChatService, top_k: int = 3) -> None:
        self._retriever = retriever
        self._llm_service = llm_service
        self._top_k = top_k

    def respond(self, message: str) -> GroundedChatResult:
        """Retrieve chunks, pass formatted context to the LLM, and return sources."""
        chunks = self._retriever.retrieve(message, limit=self._top_k)
        context = _format_context(chunks)
        response = self._llm_service.respond(message, context=context or None)
        return GroundedChatResult(response=response, sources=_source_records(chunks))


def get_chat_orchestrator(request: Request) -> ChatOrchestrator:
    """Return the application-scoped orchestrator.

    The import is local to avoid a module cycle between the service layer and
    the application container.
    """
    from app.container import get_container
    return get_container(request).chat


def _format_context(chunks: list[RetrievedChunk]) -> str:
    return "\n\n".join(
        f"[Source: {chunk.metadata.get('document_name', 'unknown')}]\n{chunk.text}"
        for chunk in chunks
    )


def _source_records(chunks: list[RetrievedChunk]) -> list[dict[str, str]]:
    sources: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for chunk in chunks:
        source = chunk.metadata.get("source", "")
        document_name = chunk.metadata.get("document_name", source or "unknown")
        key = (document_name, source)
        if key not in seen:
            sources.append({"document_name": document_name, "source": source})
            seen.add(key)
    return sources
