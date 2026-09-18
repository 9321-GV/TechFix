"""Command-line entry point for building the local RAG index."""

from app.config import get_settings
from app.services.rag.embeddings import HashingEmbeddingProvider
from app.services.rag.loader import load_documents
from app.services.rag.retriever import Retriever
from app.services.rag.vector_store import LocalVectorStore


def build_index() -> int:
    """Load the configured knowledge base and write its local vector index."""
    settings = get_settings()
    documents = load_documents(settings.rag_knowledge_base_path)
    retriever = Retriever(
        embedding_provider=HashingEmbeddingProvider(),
        vector_store=LocalVectorStore(settings.rag_store_path),
    )
    return retriever.index(documents)


if __name__ == "__main__":
    print(f"Indexed {build_index()} chunks.")
