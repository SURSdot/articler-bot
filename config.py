"""Централизованная конфигурация Articler (Этап 3: chat ingest, voice-to-blocks, команды и share-ссылки)."""

from functools import lru_cache
from pathlib import Path
from typing import Final

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR: Final[Path] = Path(__file__).resolve().parent
WEBAPP_DIR: Final[Path] = BASE_DIR / "webapp"

# Официальные лимиты Telegram Rich Messages (Bot API 10.1–10.5)
RICH_MESSAGE_MAX_CHARS: Final[int] = 32_768
RICH_MESSAGE_FOLD_CHARS: Final[int] = 8_000
RICH_MESSAGE_MAX_BLOCKS: Final[int] = 500
RICH_MESSAGE_MAX_MEDIA: Final[int] = 50
RICH_MESSAGE_MAX_NESTING: Final[int] = 16
MEDIA_ID_MAX_LEN: Final[int] = 64
MAX_BUTTONS_PER_ROW: Final[int] = 8
MAX_TABLE_ROWS: Final[int] = 50
MAX_TABLE_COLS: Final[int] = 20
MAX_IMPORT_RAW_CHARS: Final[int] = 200_000

# Лимиты интерактивных виджетов
CALLBACK_DATA_MAX_BYTES: Final[int] = 64
ANSWER_CALLBACK_MAX_CHARS: Final[int] = 200
MAX_QUIZ_OPTIONS: Final[int] = 4
WIDGET_KINDS: Final[frozenset[str]] = frozenset({"bookmark", "quiz", "cta"})

# Импорт из чата (URL / файлы / голос)
URL_FETCH_TIMEOUT_SECONDS: Final[int] = 15
URL_FETCH_MAX_BYTES: Final[int] = 2 * 1024 * 1024
URL_FETCH_MAX_REDIRECTS: Final[int] = 4
URL_FETCH_CHUNK_BYTES: Final[int] = 32_768
MIN_TRAFILATURA_CHARS: Final[int] = 60

MARKUP_IMPORT_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {".md", ".markdown", ".txt", ".html", ".htm"}
)
MARKUP_IMPORT_MIME_MAP: Final[dict[str, str]] = {
    "text/markdown": "markdown",
    "text/x-markdown": "markdown",
    "text/html": "html",
}
MARKUP_IMPORT_MAX_BYTES: Final[int] = 2 * 1024 * 1024
VOICE_MAX_BYTES: Final[int] = 24 * 1024 * 1024
VOICE_DEFAULT_MIME_TYPE: Final[str] = "audio/ogg"
TRANSCRIPTION_TEMPERATURE: Final[float] = 0.2
TRANSCRIPTION_MAX_ERROR_CHARS: Final[int] = 200

# Команды, ревью, комментарии, внешнее согласование
TEAM_ROLES: Final[frozenset[str]] = frozenset({"owner", "editor", "author"})
REVIEW_STATUSES: Final[frozenset[str]] = frozenset({"draft", "in_review", "changes_requested", "approved"})
TEAM_INVITE_TTL_HOURS: Final[int] = 72
SHARE_LINK_DEFAULT_DAYS: Final[int] = 7
MAX_COMMENT_CHARS: Final[int] = 1000
MAX_TEAM_MEMBERS: Final[int] = 20

# Эмодзи, корзина, версии, отложенный постинг, шаблоны/сниппеты
MAX_EMOJI_PACKS_PER_USER: Final[int] = 20
MAX_EMOJI_ITEMS_PER_PACK: Final[int] = 200
EMOJI_THUMB_CACHE_TTL_SECONDS: Final[int] = 86_400

TRASH_RETENTION_DAYS: Final[int] = 30
MAX_REVISIONS_PER_ARTICLE: Final[int] = 30
MAX_SNIPPETS_PER_USER: Final[int] = 50
SCHEDULER_POLL_INTERVAL_SECONDS: Final[int] = 30
SCHEDULER_BATCH_SIZE: Final[int] = 10
SCHEDULER_LOCK_TIMEOUT_SECONDS: Final[int] = 300
SCHEDULER_MAX_ATTEMPTS: Final[int] = 3
TRASH_PURGE_INTERVAL_SECONDS: Final[int] = 3_600

TELEGRAM_RETRY_MAX_ATTEMPTS: Final[int] = 3
UPDATE_ALL_SYNC_THRESHOLD: Final[int] = 5
UPDATE_ALL_THROTTLE_SECONDS: Final[float] = 0.6

ALLOWED_URL_SCHEMES: Final[frozenset[str]] = frozenset({"https", "http", "mailto", "tel", "tg"})
ALLOWED_EXTERNAL_MEDIA_SCHEMES: Final[frozenset[str]] = frozenset({"https", "http"})
ALLOWED_BUTTON_STYLES: Final[frozenset[str]] = frozenset({"default", "primary", "success", "danger", "link"})
ALLOWED_BUTTON_ALIGNS: Final[frozenset[str]] = frozenset({"left", "center", "right"})
ALLOWED_BUTTON_TYPES: Final[frozenset[str]] = frozenset(
    {"url", "callback_data", "copy_text", "switch_inline_query", "switch_inline_query_current_chat", "web_app", "disabled"}
)
ALLOWED_LIST_TYPES: Final[frozenset[str]] = frozenset({"1", "a", "A", "i", "I"})
ALLOWED_CODE_LANGUAGES: Final[frozenset[str]] = frozenset(
    {
        "", "python", "javascript", "typescript", "json", "yaml", "toml",
        "html", "css", "sql", "bash", "sh", "go", "rust", "c", "cpp",
        "java", "kotlin", "swift", "php", "markdown", "xml",
    }
)

ALLOWED_UPLOAD_MIME_TYPES: Final[dict[str, str]] = {
    "image/jpeg": "photo", "image/png": "photo", "image/webp": "photo",
    "image/gif": "animation", "video/mp4": "video", "video/webm": "video",
    "audio/mpeg": "audio", "audio/ogg": "audio", "audio/mp4": "audio", "audio/x-wav": "audio",
    "application/pdf": "document", "application/zip": "document", "text/plain": "document",
}
MIME_EXTENSION_MAP: Final[dict[str, str]] = {
    "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp",
    "image/gif": ".gif", "video/mp4": ".mp4", "video/webm": ".webm",
    "audio/mpeg": ".mp3", "audio/ogg": ".ogg", "audio/mp4": ".m4a", "audio/x-wav": ".wav",
    "application/pdf": ".pdf", "application/zip": ".zip", "text/plain": ".txt",
}

HEADER_INIT_DATA: Final[str] = "X-Telegram-Init-Data"
HEADER_WEBHOOK_SECRET: Final[str] = "X-Telegram-Bot-Api-Secret-Token"
HEADER_PROXY_SECRET: Final[str] = "X-Proxy-Secret"
PUBLIC_HEALTH_PATH: Final[str] = "/api/health"
DEFAULT_PROXY_HEALTH_PATH: Final[str] = "/_proxy/health"
DEFAULT_STORAGE_USER_AGENT: Final[str] = "ArticleStudioServer/1.0"


class Settings(BaseSettings):
    """Параметры окружения приложения."""

    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", env_file_encoding="utf-8", extra="ignore")

    bot_token: str = Field(..., min_length=20)
    webapp_url: str = Field(..., min_length=8)

    supabase_db_url: str = Field(..., min_length=15)
    supabase_db_pool_min: int = Field(default=1, ge=1, le=20)
    supabase_db_pool_max: int = Field(default=5, ge=1, le=50)
    supabase_db_statement_cache_size: int = Field(default=0, ge=0, le=1024)
    supabase_auto_init_schema: bool = Field(default=True)

    supabase_url: str = Field(default="")
    supabase_secret_key: str = Field(default="")
    supabase_storage_bucket: str = Field(default="article-media")
    require_supabase_storage: bool = Field(default=False)
    media_storage_dir: str = Field(default="data/media")

    proxy_shared_secret: str = Field(default="")
    telegram_api_base: str = Field(default="")
    trust_proxy_headers: bool = Field(default=True)

    render_keepalive_url: str = Field(default="")
    render_keepalive_interval_seconds: int = Field(default=600, ge=0, le=3_600)
    render_keepalive_timeout_seconds: int = Field(default=15, ge=3, le=60)

    scheduler_enabled: bool = Field(default=True)

    # OpenAI-совместимый API для «Голос → структурированные блоки» (опционально: OpenAI / Groq)
    transcription_api_base: str = Field(default="https://api.openai.com/v1")
    transcription_api_key: str = Field(default="")
    transcription_model: str = Field(default="whisper-1")
    structure_model: str = Field(default="gpt-4o-mini")

    bot_mode: str = Field(default="webhook")
    webhook_secret: str = Field(default="")
    webhook_path: str = Field(default="/webhook/telegram")

    app_host: str = Field(default="0.0.0.0")
    app_port: int = Field(default=7860, ge=1, le=65535)

    init_data_ttl_seconds: int = Field(default=86_400, ge=60, le=604_800)
    max_upload_size_mb: int = Field(default=20, ge=1, le=50)
    media_token_ttl_seconds: int = Field(default=3_600, ge=60, le=86_400)
    request_timeout_seconds: int = Field(default=60, ge=5, le=180)

    allowed_origins: str = Field(default="")
    allowed_user_ids: str = Field(default="")

    default_page_size: int = Field(default=20, ge=1, le=100)
    max_page_size: int = Field(default=100, ge=10, le=500)

    @field_validator("bot_mode")
    @classmethod
    def validate_bot_mode(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"polling", "webhook"}:
            raise ValueError("BOT_MODE должен быть 'polling' или 'webhook'")
        return normalized

    @field_validator("webapp_url")
    @classmethod
    def normalize_webapp_url(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        if not cleaned.startswith("https://"):
            raise ValueError("WEBAPP_URL должен начинаться с https://")
        return cleaned

    @field_validator("supabase_db_url")
    @classmethod
    def normalize_db_url(cls, value: str) -> str:
        cleaned = value.strip()
        if cleaned.startswith("postgres://"):
            cleaned = "postgresql://" + cleaned[len("postgres://"):]
        if not cleaned.startswith("postgresql://"):
            raise ValueError("SUPABASE_DB_URL должен начинаться с postgresql:// или postgres://")
        return cleaned

    @field_validator("supabase_url", "transcription_api_base", "telegram_api_base")
    @classmethod
    def normalize_http_urls(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        if cleaned and not cleaned.startswith(("https://", "http://")):
            raise ValueError("URL должен начинаться с https:// или http://")
        return cleaned

    @property
    def resolved_keepalive_url(self) -> str:
        explicit = self.render_keepalive_url.strip().rstrip("/")
        return explicit if explicit else f"{self.webapp_url}{DEFAULT_PROXY_HEALTH_PATH}"

    @property
    def use_supabase_storage(self) -> bool:
        return bool(self.supabase_url and self.supabase_secret_key and self.supabase_storage_bucket)

    @property
    def resolved_media_dir(self) -> Path:
        raw = Path(self.media_storage_dir)
        return raw if raw.is_absolute() else (BASE_DIR / raw).resolve()

    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def allowed_user_id_set(self) -> frozenset[int]:
        if not self.allowed_user_ids.strip():
            return frozenset()
        return frozenset(int(p.strip()) for p in self.allowed_user_ids.split(",") if p.strip())

    @property
    def allowed_origin_list(self) -> list[str]:
        origins = [self.webapp_url]
        for part in self.allowed_origins.split(","):
            cleaned = part.strip().rstrip("/")
            if cleaned and cleaned not in origins:
                origins.append(cleaned)
        return origins


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()