from pathlib import Path

from app.services.rag.embeddings import HashingEmbeddingProvider
from app.services.rag.loader import load_documents
from app.services.rag.retriever import Retriever
from app.services.rag.vector_store import LocalVectorStore


def test_wifi_connected_no_internet_retrieval_preserves_structured_metadata(tmp_path: Path) -> None:
    base = Path(__file__).resolve().parents[1] / "knowledge_base"
    documents = load_documents(base)
    wifi = next(document for document in documents if document.metadata["title"] == "Windows Wi-Fi Connected but No Internet")
    assert wifi.metadata["symptoms"] == ["connected to Wi-Fi but websites do not load", "connected no internet"]
    assert wifi.metadata["os_versions"] == ["Windows 10", "Windows 11"]

    retriever = Retriever(HashingEmbeddingProvider(), LocalVectorStore(tmp_path / "index.json"))
    retriever.index(documents)
    results = retriever.retrieve("Windows laptop connected to Wi-Fi but no internet", limit=5)

    matching = [result for result in results if result.metadata["source"] == "windows/networking/wifi/connected-no-internet.md"]
    assert matching
    assert matching[0].metadata["category"] == "networking"
    assert matching[0].metadata["subcategory"] == "wifi"
    assert matching[0].metadata["document_name"] == "connected-no-internet.md"
    assert results[0].metadata["category"] == "networking"


def test_knowledge_documents_reference_only_registered_ids() -> None:
    base = Path(__file__).resolve().parents[1] / "knowledge_base"
    content = "\n".join(path.read_text(encoding="utf-8") for path in base.rglob("*.md"))
    valid_diagnostics = {"system_information", "cpu_information", "memory_information", "storage_information", "network_status", "network_connectivity"}
    valid_fixes = {"network_connectivity_test", "ping_test", "dns_lookup_test", "flush_dns_cache"}
    import re
    assert set(re.findall(r"diagnostic_id: ([a-z_]+)", content)) <= valid_diagnostics
    assert set(re.findall(r"fix_id: ([a-z_]+)", content)) <= valid_fixes
