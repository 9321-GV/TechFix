from pathlib import Path

from app.services.device.models import DeviceProfile
from app.services.rag.chunker import TextChunker
from app.services.rag.embeddings import HashingEmbeddingProvider
from app.services.rag.models import Document, RetrievalContext
from app.services.rag.retriever import Retriever
from app.services.rag.vector_store import LocalVectorStore
from app.services.troubleshooter.agent import _retrieval_context
from app.services.troubleshooter.agent import TroubleshootingAgent
from app.services.troubleshooter.manager import TroubleshooterSessionManager


def _document(name: str, content: str, **metadata) -> Document:
    return Document(content, {"source": f"windows/{name}.md", "document_name": f"{name}.md", "platform": "windows", **metadata})


def test_hybrid_retrieval_boosts_wifi_metadata_and_preserves_result_metadata(tmp_path: Path):
    documents = [
        _document("wifi", "Windows Wi-Fi connected but no internet and websites do not load.", category="networking", subcategory="wifi", topic="connectivity", symptoms=["connected but no internet", "websites do not load"], os_versions=["Windows 10", "Windows 11"], device_types=["laptop"]),
        _document("audio", "Windows speakers have no sound or audio output.", category="audio", subcategory="output", topic="sound", symptoms=["no audio"]),
    ]
    retriever = Retriever(HashingEmbeddingProvider(), LocalVectorStore(tmp_path / "index.json"))
    retriever.index(documents)
    context = RetrievalContext(platform="windows", os_version="Windows 11", device_type="laptop", category="networking", subcategory="wifi", symptoms=["connected but no internet", "websites do not load"])
    results = retriever.retrieve("My Wi-Fi is connected but I cannot access websites", limit=2, context=context)
    assert results[0].metadata["document_name"] == "wifi.md"
    assert results[0].metadata["category"] == "networking"
    assert results[0].metadata["subcategory"] == "wifi"
    assert results[0].metadata["topic"] == "connectivity"
    assert results[0].score > 0


def test_device_and_os_metadata_boost_only_matching_documents(tmp_path: Path):
    documents = [
        _document("generic", "Wi-Fi connected but no internet on Windows laptop.", category="networking", subcategory="wifi", os_versions=["Windows 10", "Windows 11"], device_types=["laptop"]),
        _document("lenovo", "Wi-Fi connected but no internet on Lenovo IdeaPad 5 laptop.", category="networking", subcategory="wifi", os_versions=["Windows 11"], device_types=["laptop"], manufacturer="Lenovo", model="IdeaPad 5"),
        _document("other-os", "Wi-Fi connected but no internet on a different operating system.", category="networking", subcategory="wifi", os_versions=["Windows 10"], manufacturer="Other"),
    ]
    retriever = Retriever(HashingEmbeddingProvider(), LocalVectorStore(tmp_path / "index.json"))
    retriever.index(documents)
    context = RetrievalContext(platform="windows", os_version="Windows 11", device_type="laptop", manufacturer="Lenovo", model="IdeaPad 5", category="networking", subcategory="wifi")
    results = retriever.retrieve("Wi-Fi connected but no internet", limit=3, context=context)
    assert results[0].metadata["document_name"] == "lenovo.md"
    assert any(result.metadata["document_name"] == "generic.md" for result in results)


def test_threshold_and_source_deduplication(tmp_path: Path):
    document = _document("wifi", "Wi-Fi internet unavailable " * 60, category="networking", subcategory="wifi")
    retriever = Retriever(HashingEmbeddingProvider(), LocalVectorStore(tmp_path / "index.json"), chunker=TextChunker(chunk_size=10, chunk_overlap=2))
    retriever.index([document])
    results = retriever.retrieve("Wi-Fi internet unavailable", limit=5, context=RetrievalContext(category="networking", subcategory="wifi"))
    assert len(results) == 1

    empty = Retriever(HashingEmbeddingProvider(), LocalVectorStore(tmp_path / "empty.json"), minimum_relevance=0.99)
    empty.index([_document("audio", "audio speakers sound output", category="audio")])
    assert empty.retrieve("unrelated quantum telescope", limit=3) == []


def test_agent_evidence_builds_structured_retrieval_context():
    manager = TroubleshooterSessionManager()
    session = manager.create_session("My Lenovo laptop Wi-Fi is connected but websites do not load")
    profile = DeviceProfile(manufacturer="Lenovo", model="IdeaPad 5", operating_system="Windows", os_version="11")
    manager.update_device_profile(session.session_id, profile)
    context = _retrieval_context(manager.get_session(session.session_id))
    assert context.platform == "windows"
    assert context.os_version == "Windows 11"
    assert context.category == "networking" and context.subcategory == "wifi"
    assert context.manufacturer == "Lenovo" and context.model == "IdeaPad 5"


def test_agent_passes_device_and_observation_context_to_retriever():
    class CaptureRetriever:
        def __init__(self): self.context = None
        def retrieve(self, query, limit, context=None): self.context = context; return []
    class LLM:
        def respond(self, *args, **kwargs): return '{"status":"insufficient_information"}'
    manager = TroubleshooterSessionManager()
    session = manager.create_session("Laptop Wi-Fi is connected but websites do not load")
    manager.update_device_profile(session.session_id, DeviceProfile(manufacturer="Lenovo", model="IdeaPad 5", operating_system="Windows", os_version="11"))
    retriever = CaptureRetriever()
    TroubleshootingAgent(retriever, LLM()).next_step(manager.get_session(session.session_id))
    assert retriever.context is not None
    assert retriever.context.category == "networking"
    assert retriever.context.manufacturer == "Lenovo"
