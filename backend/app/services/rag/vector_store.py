"""A small persistent local vector store backed by JSON."""

import json
from pathlib import Path

from app.services.rag.models import Chunk, RetrievedChunk


class LocalVectorStore:
    """Persist chunk embeddings locally and retrieve them by cosine similarity."""

    def __init__(self, storage_path: Path) -> None:
        self._storage_path = storage_path
        self._records = self._load()

    def replace(self, chunks: list[Chunk], embeddings: list[list[float]]) -> None:
        """Replace the stored index with the supplied chunks and embeddings."""
        if len(chunks) != len(embeddings):
            raise ValueError("chunks and embeddings must have matching lengths")
        self._records = [
            {"text": chunk.text, "metadata": chunk.metadata, "embedding": embedding}
            for chunk, embedding in zip(chunks, embeddings, strict=True)
        ]
        self._storage_path.parent.mkdir(parents=True, exist_ok=True)
        self._storage_path.write_text(json.dumps(self._records), encoding="utf-8")

    def search(self, query_embedding: list[float], limit: int | None = 3) -> list[RetrievedChunk]:
        """Return the highest-scoring chunks for a query embedding."""
        if limit is not None and limit <= 0:
            return []
        scored = [
            RetrievedChunk(
                text=record["text"],
                metadata=record["metadata"],
                score=_dot_product(query_embedding, record["embedding"]),
            )
            for record in self._records
        ]
        results = [
            result
            for result in sorted(scored, key=lambda result: result.score, reverse=True)
            if result.score > 0
        ]
        return results if limit is None else results[:limit]

    def _load(self) -> list[dict[str, object]]:
        if not self._storage_path.exists():
            return []
        return json.loads(self._storage_path.read_text(encoding="utf-8"))


def _dot_product(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        raise ValueError("embedding dimensions must match")
    return sum(left_value * right_value for left_value, right_value in zip(left, right, strict=True))
