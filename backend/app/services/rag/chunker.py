"""Split documents into small, overlapping text chunks."""

from app.services.rag.models import Chunk, Document


class TextChunker:
    """Create fixed-size word chunks with configurable overlap."""

    def __init__(self, chunk_size: int = 120, chunk_overlap: int = 20) -> None:
        if chunk_size <= 0 or not 0 <= chunk_overlap < chunk_size:
            raise ValueError("chunk_overlap must be non-negative and smaller than chunk_size")
        self._chunk_size = chunk_size
        self._step = chunk_size - chunk_overlap

    def split_documents(self, documents: list[Document]) -> list[Chunk]:
        """Split all documents while retaining source metadata."""
        chunks: list[Chunk] = []
        for document in documents:
            words = document.content.split()
            for start in range(0, len(words), self._step):
                text = " ".join(words[start : start + self._chunk_size])
                if not text:
                    continue
                metadata = {**document.metadata, "chunk_index": str(len(chunks))}
                chunks.append(Chunk(text=text, metadata=metadata))
                if start + self._chunk_size >= len(words):
                    break
        return chunks
