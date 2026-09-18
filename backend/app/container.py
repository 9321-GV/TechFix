"""Application-scoped service construction.

The container keeps expensive, immutable wiring (RAG stores, registries,
executors, and agents) alive for the lifetime of one FastAPI process while
remaining replaceable through FastAPI dependency overrides in tests.
"""
from dataclasses import dataclass
from fastapi import Request

from app.config import get_settings
from app.services.chat.orchestrator import ChatOrchestrator
from app.services.device.service import DeviceIdentityService, get_device_identity_service
from app.services.diagnostics.builtins import create_default_registry as create_diagnostic_registry
from app.services.diagnostics.executor import DiagnosticExecutor
from app.services.fixes import create_default_registry as create_fix_registry
from app.services.fixes.executor import FixExecutor
from app.services.llm.service import get_chat_service
from app.services.media.service import get_image_analysis_service
from app.services.rag.embeddings import HashingEmbeddingProvider
from app.services.rag.retriever import Retriever
from app.services.rag.vector_store import LocalVectorStore
from app.services.ratelimit.service import get_rate_limiter
from app.services.troubleshooter.agent import TroubleshootingAgent
from app.services.troubleshooter.manager import TroubleshooterSessionManager
from app.services.troubleshooter.service import TroubleshootingService
from app.services.troubleshooter.sqlite_repository import SQLiteSessionRepository


@dataclass
class AppContainer:
    chat: ChatOrchestrator
    troubleshooting: TroubleshootingService
    image_analysis: object
    rate_limiter: object


def build_container() -> AppContainer:
    settings = get_settings()
    embedding = HashingEmbeddingProvider()
    store = LocalVectorStore(settings.rag_store_path)
    retriever = Retriever(embedding_provider=embedding, vector_store=store)
    fix_registry = create_fix_registry()
    diagnostic_registry = create_diagnostic_registry()
    llm = get_chat_service()
    chat = ChatOrchestrator(retriever, llm, settings.rag_top_k)
    agent = TroubleshootingAgent(
        retriever, llm, settings.rag_top_k,
        fix_registry=fix_registry, diagnostic_registry=diagnostic_registry,
    )
    manager = TroubleshooterSessionManager(
        repository=SQLiteSessionRepository(settings.session_db_path)
    )
    image_analysis = get_image_analysis_service()
    troubleshooting = TroubleshootingService(
        manager,
        agent,
        fix_registry=fix_registry,
        fix_executor=FixExecutor(fix_registry),
        diagnostic_registry=diagnostic_registry,
        diagnostic_executor=DiagnosticExecutor(diagnostic_registry),
        image_analysis_service=image_analysis,
        device_identity_service=get_device_identity_service(),
        session_expiry_minutes=settings.session_expiry_minutes,
    )
    return AppContainer(chat, troubleshooting, image_analysis, get_rate_limiter())


def get_container(request: Request) -> AppContainer:
    container = getattr(request.app.state, "techfix_container", None)
    if container is None:
        container = build_container()
        request.app.state.techfix_container = container
    return container

