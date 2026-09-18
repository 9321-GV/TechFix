"""Data structures used by the RAG pipeline."""

from dataclasses import dataclass
from typing import Literal, TypeAlias

MetadataValue: TypeAlias = str | list[str]

@dataclass(frozen=True)
class RetrievalContext:
    """Optional structured evidence used to rank, not diagnose, knowledge."""
    platform: str | None = None
    os_version: str | None = None
    device_type: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    category: str | None = None
    subcategory: str | None = None
    symptoms: list[str] | None = None

@dataclass(frozen=True)
class RetrievalWeights:
    platform: float = 0.08
    category: float = 0.10
    subcategory: float = 0.08
    os_version: float = 0.05
    device_type: float = 0.04
    manufacturer: float = 0.06
    model: float = 0.07
    symptom: float = 0.12

@dataclass(frozen=True)
class RetrievalConfidence:
    """Deterministic relevance confidence for reference knowledge only."""
    level: Literal["high", "medium", "low", "none"]
    score: float

@dataclass(frozen=True)
class RetrievalResult:
    """Knowledge chunks together with retrieval relevance confidence."""
    chunks: list["RetrievedChunk"]
    confidence: RetrievalConfidence


@dataclass(frozen=True)
class Document:
    """A source document and its associated metadata."""

    content: str
    metadata: dict[str, MetadataValue]


@dataclass(frozen=True)
class Chunk:
    """A retrievable section of a source document."""

    text: str
    metadata: dict[str, MetadataValue]


@dataclass(frozen=True)
class RetrievedChunk:
    """A chunk returned from similarity search."""

    text: str
    metadata: dict[str, MetadataValue]
    score: float
