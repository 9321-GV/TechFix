"""Phase 12C — RAG evaluation, confidence classification, and reliability tests.

Covers corpus retrieval, confidence levels, out-of-domain rejection,
evaluation metrics, agent integration, and Phase 12B regression.
"""

import json
from pathlib import Path

import pytest

from app.services.rag.chunker import TextChunker
from app.services.rag.embeddings import HashingEmbeddingProvider
from app.services.rag.loader import load_documents
from app.services.rag.models import (
    Document,
    RetrievalConfidence,
    RetrievalContext,
    RetrievalResult,
    RetrievedChunk,
)
from app.services.rag.retriever import Retriever, classify_confidence
from app.services.rag.vector_store import LocalVectorStore
from app.services.troubleshooter.agent import (
    AGENT_INSTRUCTIONS,
    TroubleshootingAgent,
    TroubleshootingDecision,
    _retrieve_with_confidence,
    _session_prompt,
)
from app.services.troubleshooter.manager import TroubleshooterSessionManager
from app.services.troubleshooter.models import (
    DiagnosticStep,
    Observation,
    TroubleshootingSession,
)
from app.services.device.models import DeviceProfile
from app.services.diagnostics.models import DiagnosticResult


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

KNOWLEDGE_BASE = Path(__file__).resolve().parents[1] / "knowledge_base"


@pytest.fixture()
def corpus_retriever(tmp_path: Path) -> Retriever:
    """Index the real knowledge base into a temporary store."""
    retriever = Retriever(
        HashingEmbeddingProvider(),
        LocalVectorStore(tmp_path / "rag_index.json"),
    )
    retriever.index(load_documents(KNOWLEDGE_BASE))
    return retriever


def _document(name: str, content: str, **metadata) -> Document:
    return Document(
        content,
        {"source": f"windows/{name}.md", "document_name": f"{name}.md", "platform": "windows", **metadata},
    )


# ===========================================================================
# Section 1 — Corpus retrieval: expected source in top-K
# ===========================================================================


class TestCorpusRetrieval:
    """Each troubleshooting domain must surface the correct source."""

    def test_wifi_connected_no_internet(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "Wi-Fi connected but no internet", limit=3
        )
        sources = {c.metadata["source"] for c in result.chunks}
        assert "windows/networking/wifi/connected-no-internet.md" in sources
        assert result.confidence.level in ("high", "medium")

    def test_wifi_cannot_connect(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "Wi-Fi cannot connect", limit=3
        )
        sources = {c.metadata["source"] for c in result.chunks}
        assert "windows/networking/wifi/cannot-connect.md" in sources

    def test_bluetooth_not_connecting(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "Bluetooth not connecting", limit=3
        )
        sources = {c.metadata["source"] for c in result.chunks}
        assert "windows/networking/bluetooth/bluetooth-not-connecting.md" in sources

    def test_slow_windows_laptop(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "Slow Windows laptop", limit=3
        )
        sources = {c.metadata["source"] for c in result.chunks}
        assert any("slow" in s or "performance" in s for s in sources)

    def test_high_cpu_usage(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "High CPU usage", limit=3
        )
        sources = {c.metadata["source"] for c in result.chunks}
        assert "windows/performance/cpu/high-cpu-usage.md" in sources

    def test_high_memory_usage(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "High memory usage", limit=3
        )
        sources = {c.metadata["source"] for c in result.chunks}
        assert "windows/performance/memory/high-memory-usage.md" in sources

    def test_low_disk_space(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "Low disk space on my computer", limit=3
        )
        sources = {c.metadata["source"] for c in result.chunks}
        assert "windows/storage/disk-space-low.md" in sources

    def test_update_failure(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "Windows Update failed", limit=3
        )
        assert result.chunks[0].metadata["source"] == "windows/windows_update/update-failure.md"

    def test_no_audio(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "No audio or sound", limit=3
        )
        assert result.chunks[0].metadata["source"] == "windows/audio/no-audio.md"

    def test_brightness_display(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "Screen brightness problem", limit=3
        )
        sources = {c.metadata["source"] for c in result.chunks}
        assert "windows/display/brightness-display-problem.md" in sources


# ===========================================================================
# Section 2 — Confidence classification
# ===========================================================================


class TestConfidenceClassification:
    """Deterministic confidence levels based on top-score, not chunk count."""

    def test_high_confidence_from_strong_match(self) -> None:
        conf = classify_confidence([
            RetrievedChunk(text="a", metadata={}, score=0.50),
        ])
        assert conf.level == "high"
        assert conf.score == 0.50

    def test_single_strong_result_is_high(self) -> None:
        """A single strong result should be high, not penalized for being alone."""
        conf = classify_confidence([
            RetrievedChunk(text="a", metadata={}, score=0.40),
        ])
        assert conf.level == "high"

    def test_multiple_weak_results_not_high(self) -> None:
        """Multiple weak results must NOT become high confidence."""
        conf = classify_confidence([
            RetrievedChunk(text="a", metadata={}, score=0.18),
            RetrievedChunk(text="b", metadata={}, score=0.16),
            RetrievedChunk(text="c", metadata={}, score=0.14),
        ])
        assert conf.level == "low"

    def test_medium_confidence_range(self) -> None:
        conf = classify_confidence([
            RetrievedChunk(text="a", metadata={}, score=0.25),
        ])
        assert conf.level == "medium"

    def test_low_confidence_range(self) -> None:
        conf = classify_confidence([
            RetrievedChunk(text="a", metadata={}, score=0.15),
        ])
        assert conf.level == "low"

    def test_none_confidence_for_empty(self) -> None:
        conf = classify_confidence([])
        assert conf.level == "none"
        assert conf.score == 0.0

    def test_confidence_based_on_top_score_only(self) -> None:
        """Confidence must reflect the strongest signal, not the average."""
        high_first = classify_confidence([
            RetrievedChunk(text="a", metadata={}, score=0.50),
            RetrievedChunk(text="b", metadata={}, score=0.10),
        ])
        assert high_first.level == "high"
        assert high_first.score == 0.50

    def test_corpus_wifi_confidence_is_high(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "Wi-Fi connected but no internet", limit=3
        )
        assert result.confidence.level == "high"
        assert result.confidence.score >= 0.35

    def test_corpus_bluetooth_confidence_is_high(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "Bluetooth not connecting", limit=3
        )
        assert result.confidence.level == "high"

    def test_corpus_out_of_domain_is_none(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "How do I bake a cake?", limit=3
        )
        assert result.confidence.level == "none"


# ===========================================================================
# Section 3 — Top-1 and Top-K accuracy
# ===========================================================================


class TestTopKAccuracy:
    """Verify the expected source is at rank 1 or within top-K."""

    def test_top1_wifi_connected_no_internet(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "Wi-Fi connected but no internet", limit=3
        )
        assert result.chunks[0].metadata["source"] == "windows/networking/wifi/connected-no-internet.md"

    def test_top1_wifi_cannot_connect(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "Wi-Fi cannot connect", limit=3
        )
        assert result.chunks[0].metadata["source"] == "windows/networking/wifi/cannot-connect.md"

    def test_top1_bluetooth(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "Bluetooth not connecting", limit=3
        )
        assert result.chunks[0].metadata["source"] == "windows/networking/bluetooth/bluetooth-not-connecting.md"

    def test_top1_high_cpu(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "High CPU usage", limit=3
        )
        assert result.chunks[0].metadata["source"] == "windows/performance/cpu/high-cpu-usage.md"

    def test_top1_high_memory(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "High memory usage", limit=3
        )
        assert result.chunks[0].metadata["source"] == "windows/performance/memory/high-memory-usage.md"

    def test_top1_update_failure(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "Windows Update failed", limit=3
        )
        assert result.chunks[0].metadata["source"] == "windows/windows_update/update-failure.md"

    def test_top1_no_audio(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "No audio or sound", limit=3
        )
        assert result.chunks[0].metadata["source"] == "windows/audio/no-audio.md"

    def test_top1_display_brightness(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "Screen brightness problem", limit=3
        )
        assert result.chunks[0].metadata["source"] == "windows/display/brightness-display-problem.md"

    def test_topk_low_disk_space(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "Low disk space on my computer", limit=3
        )
        sources = {c.metadata["source"] for c in result.chunks}
        assert "windows/storage/disk-space-low.md" in sources


# ===========================================================================
# Section 4 — Metadata ranking boost
# ===========================================================================


class TestMetadataRanking:
    """Context boosts must promote matching documents without fabricating relevance."""

    def test_storage_context_boosts_disk_space(self, corpus_retriever: Retriever) -> None:
        ctx = RetrievalContext(
            platform="windows",
            category="storage",
            symptoms=["C drive is almost full", "low disk space"],
        )
        result = corpus_retriever.retrieve_with_confidence(
            "C drive is almost full", limit=3, context=ctx
        )
        sources = {c.metadata["source"] for c in result.chunks}
        assert "windows/storage/disk-space-low.md" in sources
        assert result.confidence.level in ("high", "medium")

    def test_windows_11_boost_promotes_matching_document(self, tmp_path: Path) -> None:
        documents = [
            _document("win10", "Wi-Fi problem wireless", os_versions=["Windows 10"]),
            _document("win11", "Wi-Fi problem wireless", os_versions=["Windows 11"]),
        ]
        retriever = Retriever(HashingEmbeddingProvider(), LocalVectorStore(tmp_path / "idx.json"))
        retriever.index(documents)
        ctx = RetrievalContext(platform="windows", os_version="Windows 11")
        result = retriever.retrieve("Wi-Fi problem wireless", limit=2, context=ctx)
        assert result[0].metadata["document_name"] == "win11.md"

    def test_manufacturer_model_boost(self, tmp_path: Path) -> None:
        """Manufacturer/model context should give a meaningful boost to matching documents."""
        documents = [
            _document("generic", "Wi-Fi problem wireless laptop network troubleshooting connectivity", category="networking"),
            _document("dell", "Wi-Fi problem wireless laptop network troubleshooting connectivity", category="networking", manufacturer="Dell", model="XPS 15"),
        ]
        retriever = Retriever(HashingEmbeddingProvider(), LocalVectorStore(tmp_path / "idx.json"))
        retriever.index(documents)
        # Without manufacturer context — both should have the same base score
        result_no_ctx = retriever.retrieve("Wi-Fi problem wireless laptop network troubleshooting connectivity", limit=2)
        # With manufacturer context — Dell doc gets manufacturer + model boost
        ctx = RetrievalContext(platform="windows", manufacturer="Dell", model="XPS 15", category="networking")
        result_with_ctx = retriever.retrieve("Wi-Fi problem wireless laptop network troubleshooting connectivity", limit=2, context=ctx)
        # Dell doc should be present and its boosted score should exceed its unboosted score
        dell_boosted = [c for c in result_with_ctx if c.metadata["document_name"] == "dell.md"]
        dell_unboosted = [c for c in result_no_ctx if c.metadata["document_name"] == "dell.md"]
        assert dell_boosted, "Dell doc should appear in boosted results"
        assert dell_unboosted, "Dell doc should appear in unboosted results"
        assert dell_boosted[0].score > dell_unboosted[0].score

    def test_category_subcategory_boost(self, tmp_path: Path) -> None:
        documents = [
            _document("audio-doc", "sound output volume", category="audio", subcategory="output"),
            _document("display-doc", "display output brightness", category="display", subcategory="brightness"),
        ]
        retriever = Retriever(HashingEmbeddingProvider(), LocalVectorStore(tmp_path / "idx.json"))
        retriever.index(documents)
        ctx = RetrievalContext(category="audio", subcategory="output")
        result = retriever.retrieve("sound output volume", limit=2, context=ctx)
        assert result[0].metadata["document_name"] == "audio-doc.md"


# ===========================================================================
# Section 5 — Source deduplication
# ===========================================================================


class TestSourceDeduplication:
    """Only one chunk per unique source should be returned."""

    def test_source_deduplication(self, tmp_path: Path) -> None:
        long_text = "Wi-Fi internet unavailable network wireless connectivity " * 60
        doc = _document("wifi", long_text, category="networking")
        retriever = Retriever(
            HashingEmbeddingProvider(),
            LocalVectorStore(tmp_path / "idx.json"),
            chunker=TextChunker(chunk_size=10, chunk_overlap=2),
        )
        retriever.index([doc])
        result = retriever.retrieve_with_confidence(
            "Wi-Fi internet unavailable", limit=5, context=RetrievalContext(category="networking")
        )
        assert len(result.chunks) == 1

    def test_different_sources_not_deduplicated(self, tmp_path: Path) -> None:
        documents = [
            _document("wifi1", "Wi-Fi connection internet wireless laptop"),
            _document("wifi2", "Wi-Fi connection internet wireless laptop backup"),
        ]
        retriever = Retriever(HashingEmbeddingProvider(), LocalVectorStore(tmp_path / "idx.json"))
        retriever.index(documents)
        result = retriever.retrieve("Wi-Fi connection internet wireless laptop", limit=5)
        assert len(result) == 2


# ===========================================================================
# Section 6 — Minimum relevance threshold
# ===========================================================================


class TestMinimumRelevanceThreshold:
    """Below-threshold results must not be returned."""

    def test_below_threshold_returns_empty(self, tmp_path: Path) -> None:
        retriever = Retriever(
            HashingEmbeddingProvider(),
            LocalVectorStore(tmp_path / "idx.json"),
            minimum_relevance=0.99,
        )
        retriever.index([_document("audio", "audio speakers sound output", category="audio")])
        assert retriever.retrieve("unrelated quantum telescope", limit=3) == []

    def test_above_threshold_returns_results(self, tmp_path: Path) -> None:
        retriever = Retriever(
            HashingEmbeddingProvider(),
            LocalVectorStore(tmp_path / "idx.json"),
            minimum_relevance=0.01,
        )
        retriever.index([_document("audio", "audio speakers sound output", category="audio")])
        result = retriever.retrieve("audio sound", limit=3)
        assert len(result) >= 1


# ===========================================================================
# Section 7 — Out-of-domain rejection (no blacklist)
# ===========================================================================


class TestOutOfDomainRejection:
    """Unrelated queries must produce no usable troubleshooting evidence.

    This is enforced by meaningful lexical overlap, not topic blacklists.
    """

    @pytest.mark.parametrize(
        "query",
        [
            "How do I bake a cake?",
            "What is the capital of France?",
            "Tell me a joke.",
            "Who won the football match?",
        ],
    )
    def test_out_of_domain_returns_none_confidence(
        self, corpus_retriever: Retriever, query: str
    ) -> None:
        result = corpus_retriever.retrieve_with_confidence(query, limit=3)
        assert result.confidence.level == "none"
        assert result.chunks == []

    @pytest.mark.parametrize(
        "query",
        [
            "How do I bake a cake?",
            "What is the capital of France?",
            "Tell me a joke.",
            "Who won the football match?",
        ],
    )
    def test_out_of_domain_retrieve_returns_empty_list(
        self, corpus_retriever: Retriever, query: str
    ) -> None:
        """Backward-compatible retrieve() must also reject these."""
        assert corpus_retriever.retrieve(query, limit=3) == []


# ===========================================================================
# Section 8 — Metadata-aware embedding
# ===========================================================================


class TestMetadataAwareEmbedding:
    """The embedding representation includes metadata but retrieved text stays original."""

    def test_retrieved_text_is_original_content(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "Wi-Fi connected but no internet", limit=1
        )
        chunk = result.chunks[0]
        # The returned text must not contain raw metadata dump
        assert "category:" not in chunk.text
        assert "subcategory:" not in chunk.text
        # But metadata is still accessible via the structured field
        assert chunk.metadata["category"] == "networking"

    def test_metadata_enriches_embedding_not_text(self, tmp_path: Path) -> None:
        """Index with metadata; the chunk.text should be the original document content."""
        original_text = "cpu usage information collected from laptop"
        doc = _document(
            "test", original_text,
            category="performance", subcategory="cpu", topic="utilization",
            symptoms=["high CPU usage"],
        )
        retriever = Retriever(HashingEmbeddingProvider(), LocalVectorStore(tmp_path / "idx.json"))
        retriever.index([doc])
        result = retriever.retrieve("cpu usage information", limit=1)
        assert result[0].text == original_text
        assert result[0].metadata["category"] == "performance"


# ===========================================================================
# Section 9 — RetrievedChunk.score backward compatibility
# ===========================================================================


class TestRetrievedChunkScoreCompat:
    """RetrievedChunk must retain its .score attribute as a float."""

    def test_score_is_float(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence("Wi-Fi connected", limit=1)
        assert isinstance(result.chunks[0].score, float)
        assert result.chunks[0].score > 0

    def test_backward_compatible_retrieve_returns_chunks_with_score(
        self, corpus_retriever: Retriever
    ) -> None:
        chunks = corpus_retriever.retrieve("Wi-Fi connected but no internet", limit=2)
        assert all(isinstance(c, RetrievedChunk) for c in chunks)
        assert all(isinstance(c.score, float) for c in chunks)


# ===========================================================================
# Section 10 — Phase 12B regression
# ===========================================================================


class TestPhase12BRegression:
    """All Phase 12B behaviors must be preserved."""

    def test_case_insensitive_platform_matching(self, tmp_path: Path) -> None:
        doc = _document("test", "Wi-Fi wireless network connectivity laptop windows")
        doc = Document(doc.content, {**doc.metadata, "platform": "Windows"})
        retriever = Retriever(HashingEmbeddingProvider(), LocalVectorStore(tmp_path / "idx.json"))
        retriever.index([doc])
        ctx = RetrievalContext(platform="windows")
        result = retriever.retrieve("Wi-Fi wireless network connectivity laptop", limit=1, context=ctx)
        assert len(result) == 1

    def test_generic_windows_documents_still_usable(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence(
            "Wi-Fi cannot connect", limit=3
        )
        sources = {c.metadata["source"] for c in result.chunks}
        # Both the specific doc and the sample doc should be available
        assert "windows/networking/wifi/cannot-connect.md" in sources

    def test_missing_manufacturer_model_is_neutral(self, tmp_path: Path) -> None:
        """A document without manufacturer/model should not be penalized."""
        doc = _document("neutral", "Wi-Fi wireless network laptop windows connectivity")
        retriever = Retriever(HashingEmbeddingProvider(), LocalVectorStore(tmp_path / "idx.json"))
        retriever.index([doc])
        ctx = RetrievalContext(platform="windows", manufacturer="Dell", model="XPS 15")
        result = retriever.retrieve("Wi-Fi wireless network laptop", limit=1, context=ctx)
        assert len(result) == 1  # should still return the doc, not penalize it

    def test_symptom_overlap_boost(self, tmp_path: Path) -> None:
        doc = _document(
            "wifi",
            "connected no internet Wi-Fi wireless network laptop",
            category="networking",
            symptoms=["connected but no internet", "websites do not load"],
        )
        retriever = Retriever(HashingEmbeddingProvider(), LocalVectorStore(tmp_path / "idx.json"))
        retriever.index([doc])
        ctx_with = RetrievalContext(symptoms=["connected but no internet"])
        ctx_without = RetrievalContext()
        result_with = retriever.retrieve("connected no internet", limit=1, context=ctx_with)
        result_without = retriever.retrieve("connected no internet", limit=1, context=ctx_without)
        assert result_with[0].score >= result_without[0].score

    def test_top_k_limits_results(self, tmp_path: Path) -> None:
        docs = [_document(f"doc{i}", f"Wi-Fi wireless network problem laptop issue {i}") for i in range(10)]
        retriever = Retriever(HashingEmbeddingProvider(), LocalVectorStore(tmp_path / "idx.json"))
        retriever.index(docs)
        result = retriever.retrieve("Wi-Fi wireless network problem laptop", limit=3)
        assert len(result) <= 3

    def test_empty_query_raises(self) -> None:
        retriever = Retriever(HashingEmbeddingProvider(), LocalVectorStore(Path("/nonexistent")))
        with pytest.raises(ValueError, match="query must not be empty"):
            retriever.retrieve("   ", limit=1)


# ===========================================================================
# Section 11 — Agent integration: confidence-aware behavior
# ===========================================================================


class _FakeLLM:
    """Deterministic LLM that returns a prescribed decision."""

    def __init__(self, decision: dict) -> None:
        self._decision = decision
        self.calls: list[tuple[str, str | None, str | None]] = []

    def respond(self, message: str, context: str | None = None, instructions: str | None = None) -> str:
        self.calls.append((message, context, instructions))
        return json.dumps(self._decision)


class _FakeRetriever:
    """Retriever with controllable result and confidence."""

    def __init__(self, chunks: list[RetrievedChunk], confidence: RetrievalConfidence) -> None:
        self._result = RetrievalResult(chunks=chunks, confidence=confidence)

    def retrieve(self, query: str, limit: int = 3, context=None) -> list[RetrievedChunk]:
        return self._result.chunks

    def retrieve_with_confidence(self, query: str, limit: int = 3, context=None) -> RetrievalResult:
        return self._result


def _make_session(**kwargs) -> TroubleshootingSession:
    defaults = {"session_id": "test-session", "original_problem": "My Wi-Fi is not working"}
    defaults.update(kwargs)
    return TroubleshootingSession(**defaults)


class TestAgentConfidenceIntegration:
    """The agent receives and correctly represents retrieval confidence."""

    def test_high_confidence_rag_reaches_agent_prompt(self) -> None:
        chunks = [RetrievedChunk(text="Check Wi-Fi settings.", metadata={"document_name": "wifi.md", "source": "wifi.md"}, score=0.50)]
        confidence = RetrievalConfidence(level="high", score=0.50)
        retriever = _FakeRetriever(chunks, confidence)
        llm = _FakeLLM({"status": "needs_user_input", "step": {"step_id": "s1", "description": "Check Wi-Fi"}})
        agent = TroubleshootingAgent(retriever, llm, top_k=3)

        session = _make_session()
        decision = agent.next_step(session)

        # Verify RAG context was sent to LLM
        assert llm.calls[0][1] is not None
        assert "Check Wi-Fi settings." in llm.calls[0][1]
        # Verify the confidence is included in the prompt
        assert '"confidence": "high"' in llm.calls[0][0]
        assert decision.step.step_id == "s1"

    def test_medium_confidence_represented_correctly(self) -> None:
        chunks = [RetrievedChunk(text="Possible fix.", metadata={"document_name": "fix.md", "source": "fix.md"}, score=0.25)]
        confidence = RetrievalConfidence(level="medium", score=0.25)
        retriever = _FakeRetriever(chunks, confidence)
        llm = _FakeLLM({"status": "needs_user_input", "step": {"step_id": "s1", "description": "Gather info"}})
        agent = TroubleshootingAgent(retriever, llm, top_k=3)

        decision = agent.next_step(_make_session())

        assert '"confidence": "medium"' in llm.calls[0][0]

    def test_low_confidence_not_strong_evidence(self) -> None:
        chunks = [RetrievedChunk(text="Weak match.", metadata={"document_name": "weak.md", "source": "weak.md"}, score=0.15)]
        confidence = RetrievalConfidence(level="low", score=0.15)
        retriever = _FakeRetriever(chunks, confidence)
        llm = _FakeLLM({"status": "needs_user_input", "step": {"step_id": "s1", "description": "Collect evidence"}})
        agent = TroubleshootingAgent(retriever, llm, top_k=3)

        decision = agent.next_step(_make_session())

        assert '"confidence": "low"' in llm.calls[0][0]

    def test_no_result_produces_none_confidence(self) -> None:
        confidence = RetrievalConfidence(level="none", score=0.0)
        retriever = _FakeRetriever([], confidence)
        llm = _FakeLLM({"status": "insufficient_information"})
        agent = TroubleshootingAgent(retriever, llm, top_k=3)

        decision = agent.next_step(_make_session())

        assert '"confidence": "none"' in llm.calls[0][0]
        assert decision.status == "insufficient_information"

    def test_rag_evidence_separate_from_diagnostic_evidence(self) -> None:
        """RAG context must be in `context`, diagnostic results in `message`."""
        chunks = [RetrievedChunk(text="KB article.", metadata={"document_name": "kb.md", "source": "kb.md"}, score=0.40)]
        confidence = RetrievalConfidence(level="high", score=0.40)
        retriever = _FakeRetriever(chunks, confidence)
        llm = _FakeLLM({"status": "needs_user_input", "step": {"step_id": "s1", "description": "Check"}})
        agent = TroubleshootingAgent(retriever, llm, top_k=3)

        session = _make_session(
            diagnostic_results=[
                DiagnosticResult(
                    diagnostic_id="cpu_information",
                    status="success",
                    data={"cpu_percent": 85},
                    message="CPU utilization is 85%.",
                )
            ]
        )
        decision = agent.next_step(session)

        # RAG context in context parameter (second arg)
        assert "KB article." in llm.calls[0][1]
        # Diagnostic results in message (first arg), not in RAG context
        assert "cpu_information" in llm.calls[0][0]

    def test_agent_does_not_invent_device_information(self) -> None:
        """Without a device profile, the prompt must not fabricate device details."""
        chunks = [RetrievedChunk(text="Info.", metadata={"document_name": "x.md", "source": "x.md"}, score=0.40)]
        confidence = RetrievalConfidence(level="high", score=0.40)
        retriever = _FakeRetriever(chunks, confidence)
        llm = _FakeLLM({"status": "needs_user_input", "step": {"step_id": "s1", "description": "Ask"}})
        agent = TroubleshootingAgent(retriever, llm, top_k=3)

        session = _make_session(device_profile=None, device_info=None)
        agent.next_step(session)

        prompt = llm.calls[0][0]
        state = json.loads(prompt.split("Session state:\n", 1)[1])
        assert state["device_profile"] is None
        assert state["device_info"] is None

    def test_collected_diagnostics_remain_authoritative(self) -> None:
        """Previously collected diagnostics must appear in the prompt as evidence."""
        diag_result = DiagnosticResult(
            diagnostic_id="memory_information",
            status="success",
            data={"total_gb": 16, "available_gb": 2, "percent": 87.5},
            message="Memory utilization is 87.5%.",
        )
        chunks = []
        confidence = RetrievalConfidence(level="none", score=0.0)
        retriever = _FakeRetriever(chunks, confidence)
        llm = _FakeLLM({"status": "needs_user_input", "step": {"step_id": "s1", "description": "Review"}})
        agent = TroubleshootingAgent(retriever, llm, top_k=3)

        session = _make_session(diagnostic_results=[diag_result])
        agent.next_step(session)

        prompt = llm.calls[0][0]
        assert "memory_information" in prompt
        assert "87.5" in prompt


# ===========================================================================
# Section 12 — Agent instructions contain evidence type directives
# ===========================================================================


class TestAgentInstructionsEvidenceTypes:
    """The agent must distinguish evidence types in its instructions."""

    def test_rag_reference_evidence_mentioned(self) -> None:
        assert "RAG_REFERENCE_EVIDENCE" in AGENT_INSTRUCTIONS or "RAG" in AGENT_INSTRUCTIONS

    def test_user_observation_mentioned(self) -> None:
        assert "USER_OBSERVATION" in AGENT_INSTRUCTIONS

    def test_visual_observation_mentioned(self) -> None:
        assert "VISUAL_OBSERVATION" in AGENT_INSTRUCTIONS

    def test_diagnostic_result_mentioned(self) -> None:
        assert "DIAGNOSTIC_RESULT" in AGENT_INSTRUCTIONS

    def test_device_profile_mentioned(self) -> None:
        assert "DEVICE_PROFILE" in AGENT_INSTRUCTIONS

    def test_rag_not_proof_of_state(self) -> None:
        lower = AGENT_INSTRUCTIONS.lower()
        assert "never proof" in lower or "not proof" in lower or "reference knowledge" in lower


# ===========================================================================
# Section 13 — RetrievalResult backward compatibility
# ===========================================================================


class TestRetrievalResultCompat:
    """retrieve() returns list[RetrievedChunk], retrieve_with_confidence() returns RetrievalResult."""

    def test_retrieve_returns_list(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve("Wi-Fi connected", limit=2)
        assert isinstance(result, list)
        assert all(isinstance(c, RetrievedChunk) for c in result)

    def test_retrieve_with_confidence_returns_result(self, corpus_retriever: Retriever) -> None:
        result = corpus_retriever.retrieve_with_confidence("Wi-Fi connected", limit=2)
        assert isinstance(result, RetrievalResult)
        assert isinstance(result.confidence, RetrievalConfidence)
        assert isinstance(result.chunks, list)

    def test_retrieve_delegates_to_retrieve_with_confidence(self, corpus_retriever: Retriever) -> None:
        """Both methods must return the same chunks for the same query."""
        chunks_direct = corpus_retriever.retrieve("Wi-Fi connected but no internet", limit=3)
        result_rich = corpus_retriever.retrieve_with_confidence("Wi-Fi connected but no internet", limit=3)
        assert [c.text for c in chunks_direct] == [c.text for c in result_rich.chunks]


# ===========================================================================
# Section 14 — _retrieve_with_confidence helper compatibility
# ===========================================================================


class TestRetrieveWithConfidenceHelper:
    """The agent helper works with both rich and simple retrievers."""

    def test_helper_with_rich_retriever(self) -> None:
        chunks = [RetrievedChunk(text="x", metadata={}, score=0.5)]
        confidence = RetrievalConfidence(level="high", score=0.5)
        retriever = _FakeRetriever(chunks, confidence)
        result = _retrieve_with_confidence(retriever, "test", 3, RetrievalContext())
        assert result.confidence.level == "high"
        assert result.chunks == chunks

    def test_helper_with_simple_retriever(self) -> None:
        """A simple retriever without retrieve_with_confidence should still work."""

        class SimpleRetriever:
            def retrieve(self, query, limit, context=None):
                return [RetrievedChunk(text="y", metadata={}, score=0.3)]

        result = _retrieve_with_confidence(SimpleRetriever(), "test", 3, RetrievalContext())
        assert result.confidence.level == "medium"
        assert len(result.chunks) == 1
