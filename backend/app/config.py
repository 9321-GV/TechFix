"""Application configuration loaded from environment variables."""
from dotenv import load_dotenv
load_dotenv()

from dataclasses import dataclass
import os
from pathlib import Path


BACKEND_DIR = Path(__file__).resolve().parent.parent
DEFAULT_KNOWLEDGE_BASE_PATH = BACKEND_DIR / "knowledge_base"
DEFAULT_RAG_STORE_PATH = BACKEND_DIR / "data" / "rag_index.json"
DEFAULT_SESSION_DB_PATH = BACKEND_DIR / "data" / "techfix_sessions.db"


@dataclass(frozen=True)
class Settings:
    """Runtime settings for the API."""

    app_name: str = "TechFix Backend"
    app_version: str = "0.1.0"
    cors_origins: tuple[str, ...] = ("http://localhost:3000", "http://localhost:5173")
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen3-vl:4b-instruct"

    # ------------------------------------------------------------------
    # Phase — LLM generation limits (performance guardrails)
    # ------------------------------------------------------------------
    # These caps prevent runaway token generation on the local RTX 2050
    # (4 GB VRAM). They are enforced via Ollama's ``options.num_predict``.
    llm_num_predict_chat: int = 500
    """Max output tokens per conversational chat completion.
    A response stopped by this limit is continued once, without repeating its
    prior text; a second limit hit is clearly marked for the user."""

    llm_num_predict_structured: int = 1024
    """Max output tokens for structured JSON responses (troubleshooting
    decisions, image analysis).  Large enough to accommodate the full
    TroubleshootingDecision / ImageAnalysisResult schema while still
    preventing multi-hundred-second runaway generation."""

    llm_timeout_seconds: float = 120.0
    """HTTP request timeout (seconds) for Ollama inference calls.

    120 s comfortably covers the worst case (structured image analysis on
    the local RTX 2050) while still bounding how long a single request can
    hang.  Override via the LLM_TIMEOUT_SECONDS environment variable."""

    llm_temperature: float = 0.7
    """Sampling temperature passed to Ollama via options.temperature."""

    llm_top_p: float = 0.9
    """Top-p sampling parameter passed to Ollama via options.top_p."""

    rag_knowledge_base_path: Path = DEFAULT_KNOWLEDGE_BASE_PATH
    rag_store_path: Path = DEFAULT_RAG_STORE_PATH
    rag_top_k: int = 3
    fix_ping_target: str = "1.1.1.1"
    repair_shops_default_radius_meters: int = 5000
    max_image_upload_size: int = 5 * 1024 * 1024
    supported_image_types: tuple[str, ...] = ("image/png", "image/jpeg", "image/webp")
    session_db_path: Path = DEFAULT_SESSION_DB_PATH
    session_expiry_minutes: int = 60
    """Non-terminal sessions older than this many minutes are lazily expired.
    Set to 0 to disable automatic expiry."""

    # ------------------------------------------------------------------
    # Phase 16 — Authentication
    # ------------------------------------------------------------------
    auth_enabled: bool = False
    """When True the active auth provider is invoked on every request.
    Set to False (default) for backward-compatible development use."""

    auth_provider: str = "development"
    """Name of the authentication provider to use when auth_enabled=True.
    Supported: 'development' (X-User-ID header), 'hmac' (HMAC API-key).
    Replace with 'hmac' (or a future provider) before deploying publicly."""

    # ------------------------------------------------------------------
    # Phase 18 — HMAC production authentication
    # ------------------------------------------------------------------
    auth_api_keys: str = ""
    """Comma-separated list of key_id:secret:user_id triples used by the
    HMAC provider.  Example: 'keyA:secretA:alice,keyB:secretB:bob'.
    Never commit real secrets — supply via environment variable only.
    Required when AUTH_PROVIDER=hmac and AUTH_ENABLED=true."""

    # ------------------------------------------------------------------
    # Phase 18 — Rate limiting
    # ------------------------------------------------------------------
    rate_limit_enabled: bool = False
    """When True, per-principal (or per-IP when auth disabled) rate limiting
    is enforced on chat and media endpoints.  Defaults to False so existing
    development workflows are unaffected."""

    chat_rate_limit: int = 60
    """Maximum number of chat requests allowed per principal per window.
    Set to 0 to disable chat rate limiting independently."""

    media_rate_limit: int = 30
    """Maximum number of media/image-analysis requests allowed per principal
    per window.  Set to 0 to disable media rate limiting independently."""

    rate_limit_window_seconds: int = 60
    """Duration of the sliding rate-limit window in seconds."""

    # ------------------------------------------------------------------
    # Phase 19 — Troubleshooting rate limiting
    # ------------------------------------------------------------------
    troubleshoot_rate_limit: int = 120
    """Maximum expensive troubleshooting requests (start/respond/diagnostic/
    image/fix) per principal per window.  Set to 0 to disable."""

    # ------------------------------------------------------------------
    # Phase 19 — Screen sharing
    # ------------------------------------------------------------------
    screen_stream_enabled: bool = True
    """Enable/disable the WebSocket screen-sharing endpoint entirely."""

    screen_frame_max_size: int = 2 * 1024 * 1024
    """Maximum size in bytes for a single screen frame (default 2 MiB)."""

    screen_frame_rate: int = 2
    """Maximum screen frames processed per principal per window."""

    screen_frame_window_seconds: int = 1
    config_errors: tuple[str, ...] = ()
    """Window duration in seconds for frame-rate throttling."""


def get_settings() -> Settings:
    """Build settings from environment variables with safe local defaults."""
    configured_origins = os.getenv("CORS_ORIGINS")
    origins = (
        tuple(origin.strip() for origin in configured_origins.split(",") if origin.strip())
        if configured_origins
        else Settings.cors_origins
    )
    configured_top_k = os.getenv("RAG_TOP_K")
    try:
        rag_top_k = max(1, int(configured_top_k)) if configured_top_k else Settings.rag_top_k
    except ValueError:
        rag_top_k = Settings.rag_top_k

    parse_errors: list[str] = []
    def env_int(name: str, default: int) -> int:
        raw = os.getenv(name)
        if raw is None or not raw.strip():
            return default
        try:
            return int(raw)
        except ValueError:
            parse_errors.append(f"{name} must be an integer.")
            return default

    def env_float(name: str, default: float) -> float:
        raw = os.getenv(name)
        if raw is None or not raw.strip():
            return default
        try:
            return float(raw)
        except ValueError:
            parse_errors.append(f"{name} must be a float.")
            return default

    return Settings(
        cors_origins=origins,
        ollama_base_url=os.getenv("OLLAMA_BASE_URL", Settings.ollama_base_url),
        ollama_model=os.getenv("OLLAMA_MODEL", Settings.ollama_model),
        llm_num_predict_chat=env_int(
            "LLM_NUM_PREDICT_CHAT", Settings.llm_num_predict_chat
        ),
        llm_num_predict_structured=env_int(
            "LLM_NUM_PREDICT_STRUCTURED", Settings.llm_num_predict_structured
        ),
        llm_timeout_seconds=env_float(
            "LLM_TIMEOUT_SECONDS", Settings.llm_timeout_seconds
        ),
        llm_temperature=env_float(
            "LLM_TEMPERATURE", Settings.llm_temperature
        ),
        llm_top_p=env_float(
            "LLM_TOP_P", Settings.llm_top_p
        ),
        rag_knowledge_base_path=Path(
            os.getenv("RAG_KNOWLEDGE_BASE_PATH", DEFAULT_KNOWLEDGE_BASE_PATH)
        ),
        rag_store_path=Path(os.getenv("RAG_STORE_PATH", DEFAULT_RAG_STORE_PATH)),
        rag_top_k=rag_top_k,
        fix_ping_target=os.getenv("FIX_PING_TARGET", Settings.fix_ping_target),
        repair_shops_default_radius_meters=env_int(
            "REPAIR_SHOPS_DEFAULT_RADIUS_METERS",
            Settings.repair_shops_default_radius_meters,
        ),
        max_image_upload_size=env_int("MAX_IMAGE_UPLOAD_SIZE", Settings.max_image_upload_size),
        supported_image_types=tuple(os.getenv("SUPPORTED_IMAGE_TYPES", ",".join(Settings.supported_image_types)).split(",")),
        session_db_path=Path(os.getenv("SESSION_DATABASE_PATH", DEFAULT_SESSION_DB_PATH)),
        session_expiry_minutes=env_int("SESSION_EXPIRY_MINUTES", Settings.session_expiry_minutes),
        auth_enabled=os.getenv("AUTH_ENABLED", "false").strip().lower() in {"1", "true", "yes"},
        auth_provider=os.getenv("AUTH_PROVIDER", Settings.auth_provider).strip(),
        auth_api_keys=os.getenv("AUTH_API_KEYS", "").strip(),
        rate_limit_enabled=os.getenv("RATE_LIMIT_ENABLED", "false").strip().lower() in {"1", "true", "yes"},
        chat_rate_limit=env_int("CHAT_RATE_LIMIT", Settings.chat_rate_limit),
        media_rate_limit=env_int("MEDIA_RATE_LIMIT", Settings.media_rate_limit),
        rate_limit_window_seconds=env_int("RATE_LIMIT_WINDOW_SECONDS", Settings.rate_limit_window_seconds),
        troubleshoot_rate_limit=env_int("TROUBLESHOOT_RATE_LIMIT", Settings.troubleshoot_rate_limit),
        screen_stream_enabled=os.getenv("SCREEN_STREAM_ENABLED", "true").strip().lower() in {"1", "true", "yes"},
        screen_frame_max_size=env_int("SCREEN_FRAME_MAX_SIZE", Settings.screen_frame_max_size),
        screen_frame_rate=env_int("SCREEN_FRAME_RATE", Settings.screen_frame_rate),
        screen_frame_window_seconds=env_int("SCREEN_FRAME_WINDOW_SECONDS", Settings.screen_frame_window_seconds),
        config_errors=tuple(parse_errors),
    )


settings = get_settings()
