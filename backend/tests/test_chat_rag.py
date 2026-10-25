from app.services.chat.orchestrator import ChatOrchestrator
from app.services.rag.models import RetrievedChunk


class RecordingRetriever:
    def __init__(self, events: list[tuple[str, object]], chunks: list[RetrievedChunk]) -> None:
        self.events = events
        self.chunks = chunks

    def retrieve(self, query: str, limit: int) -> list[RetrievedChunk]:
        self.events.append(("retrieve", (query, limit)))
        return self.chunks


class RecordingLLM:
    def __init__(self, events: list[tuple[str, object]]) -> None:
        self.events = events

    def respond(
        self,
        message: str,
        context: str | None = None,
        instructions: str | None = None,
    ) -> str:
        self.events.append(("llm", (message, context, instructions)))
        return "Grounded test response"


def test_retrieval_happens_before_llm_and_context_is_passed() -> None:
    events: list[tuple[str, object]] = []
    chunks = [
        RetrievedChunk(
            text="Restart the router.",
            metadata={
                "document_name": "sample-network.md",
                "source": "windows/networking/sample-network.md",
            },
            score=0.9,
        )
    ]
    result = ChatOrchestrator(RecordingRetriever(events, chunks), RecordingLLM(events), top_k=2).respond(
        "Wi-Fi is not working"
    )

    assert [event[0] for event in events] == ["retrieve", "llm"]
    assert events[0][1] == ("Wi-Fi is not working", 2)
    assert "Restart the router." in events[1][1][1]
    assert "2–4 short, numbered" in events[1][1][2]
    assert "report what happened" in events[1][1][2]
    assert result.response == "Grounded test response"
    assert result.sources == [
        {
            "document_name": "sample-network.md",
            "source": "windows/networking/sample-network.md",
        }
    ]


def test_no_result_retrieval_sends_no_context_and_no_sources() -> None:
    events: list[tuple[str, object]] = []
    result = ChatOrchestrator(RecordingRetriever(events, []), RecordingLLM(events)).respond(
        "What is a general computer?"
    )

    assert events[1][1][0:2] == ("What is a general computer?", None)
    assert result.sources == []
