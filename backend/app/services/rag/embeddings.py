"""Replaceable local embedding providers."""

import hashlib
import math
import re
from collections import Counter
from typing import Protocol


class EmbeddingProvider(Protocol):
    """Contract for turning text into numeric vectors."""

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one embedding vector for every supplied text."""


class HashingEmbeddingProvider:
    """Deterministic local token-hashing embeddings for development only."""

    def __init__(self, dimensions: int = 1024) -> None:
        if dimensions <= 0:
            raise ValueError("dimensions must be positive")
        self._dimensions = dimensions

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Create normalized bag-of-token hash vectors without external services."""
        return [self._embed_text(text) for text in texts]

    def _embed_text(self, text: str) -> list[float]:
        vector = [0.0] * self._dimensions
        tokens = re.findall(r"[a-z0-9]+", text.lower())
        for token, count in Counter(tokens).items():
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            index = int.from_bytes(digest[:4], "big") % self._dimensions
            direction = 1.0 if digest[4] % 2 == 0 else -1.0
            vector[index] += direction * count

        magnitude = math.sqrt(sum(value * value for value in vector))
        return [value / magnitude for value in vector] if magnitude else vector
