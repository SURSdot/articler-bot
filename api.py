"""FastAPI REST API (Этап 3: аналитика кликов, закладки, настройки, календарь, шаблоны, медиа и эмодзи)."""

import asyncio
import hmac
import logging
import mimetypes
import re
import uuid
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aiogram import Bot, Dispatcher
from aiogram.types import Update
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from config import (
    ALLOWED_UPLOAD_MIME_TYPES,
    EMOJI_THUMB_CACHE_TTL_SECONDS,
    HEADER_INIT_DATA,
    HEADER_PROXY_SECRET,
    HEADER_WEBHOOK_SECRET,
    MAX_IMPORT_RAW_CHARS,
    MIME_EXTENSION_MAP,
    PUBLIC_HEALTH_PATH,
    RICH_MESSAGE_FOLD_CHARS,
    RICH_MESSAGE_MAX_BLOCKS,
    RICH_MESSAGE_MAX_CHARS,
    RICH_MESSAGE_MAX_MEDIA,
    TRASH_RETENTION_DAYS,
    UPDATE_ALL_SYNC_THRESHOLD,
    WEBAPP_DIR,
    Settings,
)
from database import Database
from emoji_service import EmojiService
from exceptions import AppError, AuthenticationError, ValidationError
from importer import parse_markup_to_blocks
from security import TelegramUser, create_media_access_token, validate_init_data, verify_media_access_token
from storage import MediaStorage
from telegram_publisher import TelegramPublisher

mimetypes.add_type("font/otf", ".otf")
mimetypes.add_type("font/woff2", ".woff2")

logger = logging.getLogger(__name__)
SAFE_FILENAME_PATTERN = re.compile(r"[^A-Za-z0-9._-]+")
VAR_KEY_PATTERN = re.compile(r"^[A-Za-z0-9_]{1,40}$")
MAX_CUSTOM_VARIABLES = 30
MAX_CUSTOM_VAR_VALUE_LEN = 500
_BACKGROUND_TASKS: set[asyncio.Task[Any]] = set()


class ArticleSettingsPayload(BaseModel):
    is_rtl: bool = False
    skip_entity_detection: bool = False


class UserSettingsUpdatePayload(BaseModel):
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    variables: dict[str, str] = Field(default_factory=dict)


class ArticleCreatePayload(BaseModel):
    title: str = Field(default="Без названия", min_length=1, max_length=160)
    blocks: list[dict[str, Any]] = Field(default_factory=list)
    settings: ArticleSettingsPayload = Field(default_factory=ArticleSettingsPayload)


class ArticleUpdatePayload(BaseModel):
    title: str = Field(..., min_length=1, max_length=160)
    blocks: list[dict[str, Any]] = Field(default_factory=list)
    settings: ArticleSettingsPayload = Field(default_factory=ArticleSettingsPayload)


class ArticleImportNewPayload(BaseModel):
    text: str = Field(..., min_length=1, max_length=MAX_IMPORT_RAW_CHARS)
    format: str = Field(default="auto", pattern="^(auto|markdown|html)$")
    title: str = Field(default="", max_length=160)


class ArticleImportIntoPayload(BaseModel):
    text: str = Field(..., min_length=1, max_length=MAX_IMPORT_RAW_CHARS)
    format: str = Field(default="auto", pattern="^(auto|markdown|html)$")
    mode: str = Field(default="append", pattern="^(append|replace)$")


class SnippetCreatePayload(BaseModel):
    kind: str = Field(default="snippet", pattern="^(template|snippet)$")
    title: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default="", max_length=240)
    blocks: list[dict[str, Any]] = Field(..., min_length=1)


class SnippetUpdatePayload(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default="", max_length=240)
    blocks: list[dict[str, Any]] = Field(..., min_length=1)
    propagate: bool = False


class CreateFromSnippetPayload(BaseModel):
    title: str = Field(default="", max_length=160)


class EmojiPackAddPayload(BaseModel):
    url: str = Field(..., min_length=1, max_length=200)


class PublishPayload(BaseModel):
    mode: str = Field(default="new", pattern="^(new|update|update_all)$")
    channel_id: int | None = None
    publication_id: str | None = None
    disable_notification: bool = False
    protect_content: bool = False
    delivery_mode: str = Field(default="direct", pattern="^(direct|forward)$")


class ScheduleCreatePayload(BaseModel):
    channel_id: int
    scheduled_for: datetime
    disable_notification: bool = False
    protect_content: bool = False
    delivery_mode: str = Field(default="direct", pattern="^(direct|forward)$")


class RevisionCreatePayload(BaseModel):
    reason: str = Field(default="manual", max_length=40)


class ChannelConnectPayload(BaseModel):
    identifier: str = Field(..., min_length=2, max_length=100)


class CompilePayload(BaseModel):
    target: str = Field(default="channel", pattern="^(private|channel)$")
    channel_id: int | None = None


def _safe_disposition_name(raw_name: str) -> str:
    return SAFE_FILENAME_PATTERN.sub("_", raw_name).strip("._")[:80] or "file"


def create_api_app(
    *,
    settings: Settings,
    db: Database,
    storage: MediaStorage,
    bot: Bot,
    dp: Dispatcher,
    publisher: TelegramPublisher,
    emoji_service: EmojiService,
    lifespan: Any = None,
) -> FastAPI:
    app = FastAPI(title="Articler API", version="3.0.0", lifespan=lifespan)

    @app.middleware("http")
    async def proxy_auth_middleware(request: Request, call_next: Any) -> Any:
        if settings.proxy_shared_secret and request.method != "OPTIONS" and request.url.path != PUBLIC_HEALTH_PATH:
            if not hmac.compare_digest(request.headers.get(HEADER_PROXY_SECRET, ""), settings.proxy_shared_secret):
                return JSONResponse(status_code=403, content={"ok": False, "error": "proxy_secret_required", "message": "Прямой доступ запрещён: используйте Render-прокси"})
        return await call_next(request)

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if not request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origin_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=[HEADER_INIT_DATA, HEADER_PROXY_SECRET, "Content-Type"],
    )

    @app.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"ok": False, "error": exc.error_code, "message": exc.message})

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"ok": False, "error": "request_validation_error", "message": "Некорректные данные запроса", "details": exc.errors()})

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Необработанная ошибка API: %s", exc)
        return JSONResponse(status_code=500, content={"ok": False, "error": "internal_error", "message": "Внутренняя ошибка сервера"})

    async def current_user(init_data: str = Header(default="", alias=HEADER_INIT_DATA)) -> TelegramUser:
        return validate_init_data(init_data, settings.bot_token, ttl_seconds=settings.init_data_ttl_seconds, allowed_user_ids=settings.allowed_user_id_set).user

    def _serialize_media_item(item: dict[str, Any], user_id: int) -> dict[str, Any]:
        preview_url = None
        if item.get("storage_key"):
            token = create_media_access_token(item["id"], user_id, settings.bot_token, ttl_seconds=settings.media_token_ttl_seconds)
            preview_url = f"/api/media/{item['id']}/file?token={token}"
        return {
            "id": item["id"], "media_kind": item["media_kind"], "title": item["title"],
            "mime_type": item["mime_type"], "file_size": item["file_size"],
            "has_telegram_file_id": bool(item.get("telegram_file_id")),
            "preview_url": preview_url, "created_at": item["created_at"],
        }

    def _serialize_emoji_packs(packs: list[dict[str, Any]], user_id: int) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for pack in packs:
            items: list[dict[str, Any]] = []
            for item in pack["items"]:
                eid = item["custom_emoji_id"]
                thumb_url = None
                if item.get("has_preview"):
                    token = create_media_access_token(f"emoji_{eid}", user_id, settings.bot_token, ttl_seconds=EMOJI_THUMB_CACHE_TTL_SECONDS)
                    thumb_url = f"/api/emoji/thumb/{eid}?token={token}"
                items.append({
                    "custom_emoji_id": eid, "emoji": item["emoji"],
                    "is_animated": item["is_animated"], "is_video": item["is_video"],
                    "needs_repainting": bool(item.get("needs_repainting", False)), "thumb_url": thumb_url,
                })
            result.append({"short_name": pack["short_name"], "title": pack["title"], "created_at": pack["created_at"], "items": items})
        return result

    @app.get(PUBLIC_HEALTH_PATH)
    async def health() -> dict[str, Any]:
        return {"ok": True, "status": "healthy"}

    @app.get("/api/me")
    async def get_me(user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        user_settings = await db.get_user_settings(user.id)
        return {
            "ok": True,
            "user": {"id": user.id, "first_name": user.first_name, "last_name": user.last_name, "username": user.username},
            "settings": user_settings,
            "limits": {
                "max_chars": RICH_MESSAGE_MAX_CHARS, "fold_chars": RICH_MESSAGE_FOLD_CHARS,
                "max_blocks": RICH_MESSAGE_MAX_BLOCKS, "max_media": RICH_MESSAGE_MAX_MEDIA,
                "max_upload_size_mb": settings.max_upload_size_mb, "max_import_chars": MAX_IMPORT_RAW_CHARS,
                "trash_retention_days": TRASH_RETENTION_DAYS,
            },
        }

    # --- Настройки и календарь ---

    @app.get("/api/settings")
    async def get_user_settings(user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        return {"ok": True, "settings": await db.get_user_settings(user.id)}

    @app.put("/api/settings")
    async def update_user_settings(payload: UserSettingsUpdatePayload, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        tz_name = payload.timezone.strip()
        try:
            ZoneInfo(tz_name)
        except ZoneInfoNotFoundError as exc:
            raise ValidationError(f"Неизвестный часовой пояс IANA: {tz_name}") from exc
        if len(payload.variables) > MAX_CUSTOM_VARIABLES:
            raise ValidationError(f"Можно сохранить не более {MAX_CUSTOM_VARIABLES} переменных")
        cleaned_vars: dict[str, str] = {}
        for raw_key, raw_val in payload.variables.items():
            key = raw_key.strip()
            if not VAR_KEY_PATTERN.match(key):
                raise ValidationError(f"Некорректное имя переменной '{key}'")
            val = str(raw_val).strip()
            if len(val) > MAX_CUSTOM_VAR_VALUE_LEN:
                raise ValidationError(f"Значение переменной '{key}' длиннее {MAX_CUSTOM_VAR_VALUE_LEN} символов")
            cleaned_vars[key] = val
        return {"ok": True, "settings": await db.upsert_user_settings(user.id, tz_name, cleaned_vars)}

    @app.get("/api/calendar")
    async def get_calendar(start: datetime = Query(...), end: datetime = Query(...), user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        start_utc = (start if start.tzinfo else start.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
        end_utc = (end if end.tzinfo else end.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
        if end_utc < start_utc or (end_utc - start_utc).days > 93:
            raise ValidationError("Некорректный диапазон календаря")
        return {"ok": True, **(await db.list_calendar_items(user.id, start_utc, end_utc))}

    @app.get("/api/bookmarks")
    async def list_bookmarks(user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        return {"ok": True, "items": await db.list_user_bookmarks(user.id)}

    # --- Статьи и аналитика ---

    @app.get("/api/articles")
    async def list_articles(
        limit: int = Query(default=settings.default_page_size, ge=1, le=settings.max_page_size),
        offset: int = Query(default=0, ge=0),
        status: str = Query(default="all", pattern="^(all|draft|published|scheduled|trash)$"),
        search: str = Query(default="", max_length=160),
        user: TelegramUser = Depends(current_user),
    ) -> dict[str, Any]:
        items, total = await db.list_articles(user.id, limit=limit, offset=offset, status_filter=status, search=search)
        return {"ok": True, "items": items, "total": total, "limit": limit, "offset": offset}

    @app.post("/api/articles")
    async def create_article(payload: ArticleCreatePayload, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        blocks = payload.blocks or [{"type": "heading", "level": 1, "text": payload.title, "anchor": ""}]
        return {"ok": True, "article": await db.create_article(user.id, payload.title.strip(), blocks, payload.settings.model_dump())}

    @app.post("/api/articles/import")
    async def import_new_article(payload: ArticleImportNewPayload, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        result = parse_markup_to_blocks(payload.text, fmt=payload.format)
        article = await db.create_article(user.id, payload.title.strip() or result.suggested_title, result.blocks, {"is_rtl": False, "skip_entity_detection": False})
        return {"ok": True, "article": article, "detected_format": result.detected_format, "imported_count": len(result.blocks), "warnings": result.warnings}

    @app.post("/api/articles/from-snippet/{snippet_id}")
    async def create_article_from_snippet(snippet_id: str, payload: CreateFromSnippetPayload, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        snippet = await db.get_snippet(snippet_id, user.id)
        return {"ok": True, "article": await db.create_article(user.id, payload.title.strip() or snippet["title"], snippet["blocks"], {"is_rtl": False, "skip_entity_detection": False})}

    @app.get("/api/articles/{article_id}")
    async def get_article(article_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        return {"ok": True, "article": await db.get_article(article_id, user.id, include_relations=True)}

    @app.get("/api/articles/{article_id}/analytics")
    async def get_article_analytics(article_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        return {"ok": True, "analytics": await db.get_article_analytics(article_id, user.id)}

    @app.put("/api/articles/{article_id}")
    async def update_article(article_id: str, payload: ArticleUpdatePayload, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        return {"ok": True, "article": await db.update_article(article_id, user.id, payload.title.strip(), payload.blocks, payload.settings.model_dump())}

    @app.post("/api/articles/{article_id}/import")
    async def import_into_article(article_id: str, payload: ArticleImportIntoPayload, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        article = await db.get_article(article_id, user.id)
        if payload.mode == "replace":
            await db.create_revision(article_id=article_id, user_id=user.id, title=article["title"], blocks=article.get("blocks", []), settings=article.get("settings", {}), reason="before_import_replace")
        result = parse_markup_to_blocks(payload.text, fmt=payload.format)
        merged = result.blocks if payload.mode == "replace" else [*article.get("blocks", []), *result.blocks]
        updated = await db.update_article(article_id, user.id, article["title"], merged, article.get("settings", {}))
        return {"ok": True, "article": updated, "detected_format": result.detected_format, "imported_count": len(result.blocks), "warnings": result.warnings}

    @app.delete("/api/articles/{article_id}")
    async def delete_article(article_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        await db.soft_delete_article(article_id, user.id)
        return {"ok": True, "retention_days": TRASH_RETENTION_DAYS}

    @app.post("/api/articles/{article_id}/restore")
    async def restore_article(article_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        return {"ok": True, "article": await db.restore_article(article_id, user.id)}

    @app.delete("/api/articles/{article_id}/permanent")
    async def delete_article_permanent(article_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        await db.delete_article_permanent(article_id, user.id)
        return {"ok": True}

    @app.post("/api/articles/{article_id}/duplicate")
    async def duplicate_article(article_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        return {"ok": True, "article": await db.duplicate_article(article_id, user.id)}

    # --- Шаблоны и сниппеты ---

    @app.get("/api/snippets")
    async def list_snippets(kind: str | None = Query(default=None, pattern="^(template|snippet)$"), user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        return {"ok": True, "items": await db.list_snippets(user.id, kind=kind)}

    @app.post("/api/snippets")
    async def create_snippet(payload: SnippetCreatePayload, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        return {"ok": True, "item": await db.create_snippet(user_id=user.id, kind=payload.kind, title=payload.title.strip(), description=payload.description.strip(), blocks=payload.blocks)}

    @app.put("/api/snippets/{snippet_id}")
    async def update_snippet(snippet_id: str, payload: SnippetUpdatePayload, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        updated = await db.update_snippet(snippet_id=snippet_id, user_id=user.id, title=payload.title.strip(), description=payload.description.strip(), blocks=payload.blocks)
        stats = {"articles": 0, "templates": 0, "total": 0}
        if payload.propagate and updated["kind"] == "snippet":
            stats = await db.propagate_snippet_to_targets(snippet_id=snippet_id, user_id=user.id, new_blocks=updated["blocks"])
        return {"ok": True, "item": updated, "propagated_count": stats["total"], "propagated_articles": stats["articles"], "propagated_templates": stats["templates"]}

    @app.delete("/api/snippets/{snippet_id}")
    async def delete_snippet(snippet_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        await db.delete_snippet(snippet_id, user.id)
        return {"ok": True}

    # --- Версии ---

    @app.get("/api/articles/{article_id}/revisions")
    async def list_revisions(article_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        await db.get_article(article_id, user.id)
        return {"ok": True, "items": await db.list_revisions(article_id, user.id)}

    @app.post("/api/articles/{article_id}/revisions")
    async def create_revision(article_id: str, payload: RevisionCreatePayload, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        article = await db.get_article(article_id, user.id)
        rev = await db.create_revision(article_id=article_id, user_id=user.id, title=article["title"], blocks=article.get("blocks", []), settings=article.get("settings", {}), reason=payload.reason.strip() or "manual")
        return {"ok": True, "revision": rev}

    @app.post("/api/articles/{article_id}/revisions/{revision_id}/restore")
    async def restore_revision(article_id: str, revision_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        current = await db.get_article(article_id, user.id)
        rev = await db.get_revision(revision_id, article_id, user.id)
        await db.create_revision(article_id=article_id, user_id=user.id, title=current["title"], blocks=current.get("blocks", []), settings=current.get("settings", {}), reason="before_restore")
        return {"ok": True, "article": await db.update_article(article_id, user.id, rev["title"], rev["blocks"], rev["settings"])}

    # --- Компиляция, превью, публикации ---

    @app.post("/api/articles/{article_id}/compile")
    async def compile_article(article_id: str, payload: CompilePayload, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        ch_title, ch_username = "", ""
        channels = await db.list_channels(user.id)
        if payload.channel_id:
            match = next((c for c in channels if c["chat_id"] == payload.channel_id), None)
            if match:
                ch_title, ch_username = match["title"], match.get("username", "")
        elif channels:
            ch_title, ch_username = channels[0]["title"], channels[0].get("username", "")

        compiled, _ = await publisher.compile_for_user(
            user.id, await db.get_article(article_id, user.id), target=payload.target, channel_title=ch_title, channel_username=ch_username,
        )
        return {"ok": True, "html": compiled.html, "plain_text_len": compiled.plain_text_len, "block_count": compiled.block_count, "media_count": len(compiled.media_refs), "warnings": compiled.warnings}

    @app.post("/api/articles/{article_id}/preview")
    async def preview_article(article_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        sent = await publisher.send_preview(user.id, await db.get_article(article_id, user.id))
        return {"ok": True, "message_id": sent.message_id}

    @app.post("/api/articles/{article_id}/publish")
    async def publish_article(article_id: str, payload: PublishPayload, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        article = await db.get_article(article_id, user.id, include_relations=True)
        if payload.mode == "new":
            if not payload.channel_id:
                raise ValidationError("Выберите канал для публикации")
            res = await publisher.publish_to_channel(user.id, article, payload.channel_id, disable_notification=payload.disable_notification, protect_content=payload.protect_content, delivery_mode=payload.delivery_mode)
            return {"ok": True, "status": res["status"], "message_id": res["message_id"], "article": await db.get_article(article_id, user.id, include_relations=True)}

        if payload.mode == "update":
            if payload.publication_id:
                pub = await db.get_publication(payload.publication_id, user.id)
            else:
                direct = [p for p in article.get("publications", []) if p["status"] == "active" and p["delivery_mode"] == "direct"]
                if not direct:
                    raise ValidationError("Нет активных редактируемых публикаций")
                pub = direct[0]
            res = await publisher.update_publication(user.id, article, pub)
            return {"ok": True, "status": res["status"], "message_id": res["message_id"], "article": await db.get_article(article_id, user.id, include_relations=True)}

        editable = [p for p in article.get("publications", []) if p["status"] == "active" and p["delivery_mode"] == "direct"]
        if not editable:
            raise ValidationError("Нет активных редактируемых публикаций")
        if len(editable) > UPDATE_ALL_SYNC_THRESHOLD:
            task = asyncio.create_task(publisher.update_many_publications(user.id, article, editable, send_report=True))
            _BACKGROUND_TASKS.add(task)
            task.add_done_callback(_BACKGROUND_TASKS.discard)
            return {"ok": True, "status": "queued", "queued_count": len(editable), "article": article}

        outcomes, errors = await publisher.update_many_publications(user.id, article, editable, send_report=False)
        return {"ok": True, "status": "updated_all", "summary": outcomes, "errors": errors, "article": await db.get_article(article_id, user.id, include_relations=True)}

    @app.delete("/api/publications/{publication_id}")
    async def unlink_publication(publication_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        await db.delete_publication(publication_id, user.id)
        return {"ok": True}

    # --- Отложенный постинг ---

    @app.get("/api/scheduled")
    async def list_scheduled(article_id: str | None = Query(default=None), user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        return {"ok": True, "items": await db.list_scheduled_posts(user.id, article_id=article_id)}

    @app.post("/api/articles/{article_id}/schedule")
    async def schedule_article(article_id: str, payload: ScheduleCreatePayload, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        article = await db.get_article(article_id, user.id)
        dt = payload.scheduled_for if payload.scheduled_for.tzinfo else payload.scheduled_for.replace(tzinfo=timezone.utc)
        scheduled_utc = dt.astimezone(timezone.utc)
        if scheduled_utc <= datetime.now(timezone.utc):
            raise ValidationError("Выберите время публикации в будущем")
        channel_title, channel_username = await publisher.verify_channel_access(user.id, payload.channel_id)
        await publisher.compile_for_user(user.id, article, target=("private" if payload.delivery_mode == "forward" else "channel"), channel_title=channel_title, channel_username=channel_username)
        scheduled = await db.create_scheduled_post(article_id=article_id, user_id=user.id, channel_id=payload.channel_id, channel_title=channel_title, scheduled_for=scheduled_utc, disable_notification=payload.disable_notification, protect_content=payload.protect_content, delivery_mode=payload.delivery_mode)
        return {"ok": True, "scheduled": scheduled, "article": await db.get_article(article_id, user.id, include_relations=True)}

    @app.delete("/api/scheduled/{schedule_id}")
    async def cancel_scheduled(schedule_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        await db.cancel_scheduled_post(schedule_id, user.id)
        return {"ok": True}

    # --- Каналы, медиа, эмодзи, webhook ---

    @app.get("/api/channels")
    async def list_channels(user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        return {"ok": True, "items": await db.list_channels(user.id)}

    @app.post("/api/channels")
    async def connect_channel(payload: ChannelConnectPayload, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        ident = payload.identifier.strip()
        chat = await bot.get_chat(int(ident) if ident.lstrip("-").isdigit() else ident)
        title, username = await publisher.verify_channel_access(user.id, chat.id)
        return {"ok": True, "channel": await db.upsert_channel(user.id, chat.id, title, username)}

    @app.delete("/api/channels/{chat_id}")
    async def delete_channel(chat_id: int, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        await db.delete_channel(user.id, chat_id)
        return {"ok": True}

    @app.get("/api/media")
    async def list_media(limit: int = Query(default=settings.default_page_size, ge=1, le=settings.max_page_size), offset: int = Query(default=0, ge=0), user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        items, total = await db.list_media(user.id, limit=limit, offset=offset)
        return {"ok": True, "items": [_serialize_media_item(i, user.id) for i in items], "total": total}

    @app.post("/api/media/upload")
    async def upload_media(file: UploadFile = File(...), title: str = Form(default=""), user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        mime_type = (file.content_type or "").split(";")[0].strip().lower()
        media_kind = ALLOWED_UPLOAD_MIME_TYPES.get(mime_type)
        if not media_kind:
            raise ValidationError(f"Неподдерживаемый тип файла: {mime_type or 'unknown'}")
        content = await file.read()
        if not content:
            raise ValidationError("Загруженный файл пуст")
        if len(content) > settings.max_upload_size_bytes:
            raise ValidationError(f"Файл превышает лимит {settings.max_upload_size_mb} МБ")
        ext = MIME_EXTENSION_MAP[mime_type]
        storage_key = f"{user.id}/{uuid.uuid4().hex}{ext}"
        await storage.upload(storage_key, content, mime_type)
        try:
            asset = await db.create_media(user_id=user.id, media_kind=media_kind, title=(title.strip() or file.filename or f"{media_kind}{ext}")[:100], mime_type=mime_type, storage_key=storage_key, file_size=len(content))
        except Exception:
            await storage.delete(storage_key)
            raise
        return {"ok": True, "item": _serialize_media_item(asset, user.id)}

    @app.get("/api/media/{media_id}/file")
    async def serve_media_file(media_id: str, token: str = Query(default="")) -> Response:
        owner_id = verify_media_access_token(token, media_id, settings.bot_token)
        asset = await db.get_media(media_id, owner_id)
        if not asset.get("storage_key"):
            raise HTTPException(status_code=404, detail="У медиафайла нет загруженной копии")
        content = await storage.download(str(asset["storage_key"]))
        return Response(content=content, media_type=asset["mime_type"], headers={"Content-Disposition": f'inline; filename="{_safe_disposition_name(asset["title"])}"', "Cache-Control": f"private, max-age={settings.media_token_ttl_seconds}"})

    @app.delete("/api/media/{media_id}")
    async def delete_media(media_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        deleted = await db.delete_media(media_id, user.id)
        if deleted.get("storage_key"):
            await storage.delete(str(deleted["storage_key"]))
        return {"ok": True}

    @app.get("/api/emoji/packs")
    async def list_emoji_packs(user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        return {"ok": True, "items": _serialize_emoji_packs(await emoji_service.list_packs(user.id), user.id)}

    @app.post("/api/emoji/packs")
    async def add_emoji_pack(payload: EmojiPackAddPayload, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        added = await emoji_service.add_pack(user.id, payload.url)
        return {"ok": True, "added": added, "items": _serialize_emoji_packs(await emoji_service.list_packs(user.id), user.id)}

    @app.delete("/api/emoji/packs/{short_name}")
    async def delete_emoji_pack(short_name: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        await emoji_service.delete_pack(user.id, short_name)
        return {"ok": True}

    @app.get("/api/emoji/thumb/{custom_emoji_id}")
    async def serve_emoji_thumb(custom_emoji_id: str, token: str = Query(default="")) -> Response:
        verify_media_access_token(token, f"emoji_{custom_emoji_id}", settings.bot_token)
        content, mime_type = await emoji_service.get_thumbnail(custom_emoji_id)
        return Response(content=content, media_type=mime_type, headers={"Cache-Control": f"private, max-age={EMOJI_THUMB_CACHE_TTL_SECONDS}"})

    if settings.bot_mode == "webhook":
        @app.post(settings.webhook_path)
        async def telegram_webhook(request: Request, secret_header: str = Header(default="", alias=HEADER_WEBHOOK_SECRET)) -> dict[str, bool]:
            if not settings.webhook_secret or not hmac.compare_digest(secret_header, settings.webhook_secret):
                raise AuthenticationError("Неверный секрет webhook")
            await dp.feed_update(bot, Update.model_validate(await request.json(), context={"bot": bot}))
            return {"ok": True}

    if WEBAPP_DIR.is_dir():
        app.mount("/", StaticFiles(directory=str(WEBAPP_DIR), html=True), name="webapp")

    return app