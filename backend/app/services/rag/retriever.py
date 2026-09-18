"""Index documents and perform deterministic hybrid knowledge retrieval."""

import re
from dataclasses import replace

from app.services.rag.chunker import TextChunker
from app.services.rag.embeddings import EmbeddingProvider
from app.services.rag.models import Document, MetadataValue, RetrievedChunk, RetrievalConfidence, RetrievalContext, RetrievalResult, RetrievalWeights
from app.services.rag.vector_store import LocalVectorStore


class Retriever:
    """Coordinates chunking, embedding, indexing, and similarity search."""

    def __init__(
        self,
        embedding_provider: EmbeddingProvider,
        vector_store: LocalVectorStore,
        chunker: TextChunker | None = None,
        weights: RetrievalWeights | None = None,
        minimum_relevance: float = 0.12,
    ) -> None:
        self._embedding_provider = embedding_provider
        self._vector_store = vector_store
        self._chunker = chunker or TextChunker()
        self._weights = weights or RetrievalWeights()
        self._minimum_relevance = minimum_relevance

    def index(self, documents: list[Document]) -> int:
        """Chunk and persist documents, returning the number of indexed chunks."""
        chunks = self._chunker.split_documents(documents)
        if not chunks:
            raise ValueError("No indexable content was found in the knowledge base.")
        embeddings = self._embedding_provider.embed([_embedding_text(chunk.text, chunk.metadata) for chunk in chunks])
        self._vector_store.replace(chunks, embeddings)
        return len(chunks)

    def retrieve(self, query: str, limit: int = 3, context: RetrievalContext | None = None) -> list[RetrievedChunk]:
        """Retrieve, metadata-rerank, threshold, and deduplicate knowledge chunks.

        Final relevance is vector similarity plus bounded context boosts. A chunk still
        needs a lexical or vector relevance signal, preventing metadata alone from
        promoting unrelated content.
        """
        return self.retrieve_with_confidence(query, limit=limit, context=context).chunks

    def retrieve_with_confidence(self, query: str, limit: int = 3, context: RetrievalContext | None = None) -> RetrievalResult:
        """Return ranked chunks and deterministic relevance confidence."""
        if not query.strip():
            raise ValueError("query must not be empty")
        query_embedding = self._embedding_provider.embed([query])[0]
        candidates = self._vector_store.search(query_embedding, limit=None)
        query_tokens = _tokens(query)
        ranked: list[RetrievedChunk] = []
        for candidate in candidates:
            candidate_tokens = _tokens(candidate.text)
            lexical = _overlap(query_tokens, candidate_tokens)
            strong_overlap = _overlap(_strong_tokens(query_tokens), _strong_tokens(candidate_tokens))
            context_score = _context_score(candidate.metadata, context, query_tokens, self._weights)
            if strong_overlap == 0 and lexical <= 1 and context_score <= 0:
                continue
            score = candidate.score + strong_overlap * 0.35 + context_score
            if score >= self._minimum_relevance:
                ranked.append(replace(candidate, score=score))
        ranked.sort(key=lambda result: result.score, reverse=True)
        unique: list[RetrievedChunk] = []
        seen_sources: set[str] = set()
        for result in ranked:
            source = _metadata_text(result.metadata.get("source")) or _metadata_text(result.metadata.get("document_name"))
            if source in seen_sources:
                continue
            seen_sources.add(source)
            unique.append(result)
            if len(unique) >= limit:
                break
        return RetrievalResult(chunks=unique, confidence=classify_confidence(unique))


def classify_confidence(chunks: list[RetrievedChunk]) -> RetrievalConfidence:
    """Classify the strongest retained retrieval score without diagnosing a device."""
    if not chunks:
        return RetrievalConfidence(level="none", score=0.0)
    score = chunks[0].score
    if score >= 0.35:
        return RetrievalConfidence(level="high", score=score)
    if score >= 0.20:
        return RetrievalConfidence(level="medium", score=score)
    return RetrievalConfidence(level="low", score=score)


def _context_score(metadata: dict[str, MetadataValue], context: RetrievalContext | None, query_tokens: set[str], weights: RetrievalWeights) -> float:
    if context is None:
        return 0.0
    score = 0.0
    score += weights.platform if _matches(context.platform, metadata.get("platform")) else 0.0
    score += weights.category if _matches(context.category, metadata.get("category")) else 0.0
    score += weights.subcategory if _matches(context.subcategory, metadata.get("subcategory")) else 0.0
    score += weights.os_version if _matches(context.os_version, metadata.get("os_versions")) else 0.0
    score += weights.device_type if _matches(context.device_type, metadata.get("device_types")) else 0.0
    score += weights.manufacturer if _matches(context.manufacturer, metadata.get("manufacturer")) else 0.0
    score += weights.model if _matches(context.model, metadata.get("model")) else 0.0
    symptom_tokens = _tokens(" ".join(context.symptoms or []))
    document_symptoms = _tokens(" ".join(_metadata_values(metadata.get("symptoms"))))
    if symptom_tokens and document_symptoms and symptom_tokens & document_symptoms:
        score += weights.symptom * min(1.0, len(symptom_tokens & document_symptoms) / 2)
    return score


def _matches(value: str | None, metadata: MetadataValue | None) -> bool:
    if not value or metadata is None:
        return False
    needle = " ".join(_tokens(value))
    return any(needle == " ".join(_tokens(item)) or needle in " ".join(_tokens(item)) for item in _metadata_values(metadata))


def _metadata_values(value: MetadataValue | None) -> list[str]:
    return value if isinstance(value, list) else [value] if value else []


def _metadata_text(value: MetadataValue | None) -> str:
    return value if isinstance(value, str) else ""


def _embedding_text(text: str, metadata: dict[str, MetadataValue]) -> str:
    """Add searchable document metadata without changing returned chunk content."""
    searchable = ("title", "category", "subcategory", "topic", "os_versions", "device_types", "manufacturer", "model", "symptoms")
    metadata_text = " ".join(" ".join(_metadata_values(metadata.get(key))) for key in searchable)
    return f"{text}\n{metadata_text}"


_STOPWORDS = {"a", "an", "and", "are", "but", "do", "for", "how", "i", "is", "me", "my", "of", "on", "the", "to", "what", "with"}
_WEAK_TOKENS = {"high", "usage", "issue", "problem", "slow", "laptop", "windows", "device", "screen", "working", "connected", "system", "app", "apps", "computer", "performance", "network", "match"}


def _tokens(value: str) -> set[str]:
    """Normalize meaningful tokens; generic stop words do not prove relevance."""
    return {token for token in re.findall(r"[a-z0-9]+", value.lower()) if token not in _STOPWORDS}


def _strong_tokens(value: set[str] | str) -> set[str]:
    tokens = value if isinstance(value, set) else _tokens(value)
    return {token for token in tokens if token not in _WEAK_TOKENS}


def _overlap(left: set[str], right: set[str]) -> int:
    return len(left & right)
