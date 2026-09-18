from pathlib import Path

from app.services.rag.embeddings import HashingEmbeddingProvider
from app.services.rag.loader import load_documents
from app.services.rag.retriever import Retriever
from app.services.rag.vector_store import LocalVectorStore


def test_retriever_indexes_and_returns_relevant_persisted_chunks(tmp_path: Path) -> None:
    knowledge_base_path = Path(__file__).resolve().parents[1] / "knowledge_base"
    store_path = tmp_path / "rag_index.json"
    provider = HashingEmbeddingProvider()
    retriever = Retriever(provider, LocalVectorStore(store_path))

    indexed_chunks = retriever.index(load_documents(knowledge_base_path))
    results = retriever.retrieve("My Windows laptop cannot connect to Wi-Fi", limit=1)

    assert indexed_chunks >= 12
    assert store_path.exists()
    assert results[0].metadata["category"] == "networking"
    assert results[0].metadata["platform"].lower() == "windows"
    assert "Wi-Fi" in results[0].text

    reloaded_retriever = Retriever(provider, LocalVectorStore(store_path))
    persisted_results = reloaded_retriever.retrieve("wireless network password", limit=1)
    assert persisted_results[0].metadata["category"] == "networking"
