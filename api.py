"""FastAPI REST API: статьи, корзина, версии, мульти-публикации, расписание, медиа, эмодзи и импорт."""

import hmac
import logging
import mimetypes
import re
import uuid
from datetime import datetime, timezone
from typing import Any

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
    RICH_MESSAGE_MAX_BLOCKS,
    RICH_MESSAGE_MAX_CHARS,
    RICH_MESSAGE_MAX_MEDIA,
    TRASH_RETENTION_DAYS,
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


class ArticleSettingsPayload(BaseModel):
    is_rtl: bool = False
    skip_entity_detection: bool = False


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


def _safe_disposition_name(raw_name: str) -> str:
    cleaned = SAFE_FILENAME_PATTERN.sub("_", raw_name).strip("._")
    return cleaned[:80] or "file"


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
    """Собирает FastAPI-приложение с API и статикой Mini App на одном origin."""
    app = FastAPI(title="Articler API", version="2.0.0", lifespan=lifespan)

    @app.middleware("http")
    async def proxy_auth_middleware(request: Request, call_next: Any) -> Any:
        if (
            settings.proxy_shared_secret
            and request.method != "OPTIONS"
            and request.url.path != PUBLIC_HEALTH_PATH
        ):
            presented = request.headers.get(HEADER_PROXY_SECRET, "")
            if not hmac.compare_digest(presented, settings.proxy_shared_secret):
                return JSONResponse(
                    status_code=403,
                    content={
                        "ok": False,
                        "error": "proxy_secret_required",
                        "message": "Прямой доступ запрещён: используйте Render-прокси",
                    },
                )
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
        return JSONResponse(
            status_code=exc.status_code,
            content={"ok": False, "error": exc.error_code, "message": exc.message},
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "ok": False,
                "error": "request_validation_error",
                "message": "Некорректные данные запроса",
                "details": exc.errors(),
            },
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Необработанная ошибка API: %s", exc)
        return JSONResponse(
            status_code=500,
            content={"ok": False, "error": "internal_error", "message": "Внутренняя ошибка сервера"},
        )

    async def current_user(
        init_data: str = Header(default="", alias=HEADER_INIT_DATA),
    ) -> TelegramUser:
        validated = validate_init_data(
            init_data,
            settings.bot_token,
            ttl_seconds=settings.init_data_ttl_seconds,
            allowed_user_ids=settings.allowed_user_id_set,
        )
        return validated.user

    def _serialize_media_item(item: dict[str, Any], user_id: int) -> dict[str, Any]:
        preview_url = None
        if item.get("storage_key"):
            token = create_media_access_token(
                item["id"],
                user_id,
                settings.bot_token,
                ttl_seconds=settings.media_token_ttl_seconds,
            )
            preview_url = f"/api/media/{item['id']}/file?token={token}"
        return {
            "id": item["id"],
            "media_kind": item["media_kind"],
            "title": item["title"],
            "mime_type": item["mime_type"],
            "file_size": item["file_size"],
            "has_telegram_file_id": bool(item.get("telegram_file_id")),
            "preview_url": preview_url,
            "created_at": item["created_at"],
        }

    def _serialize_emoji_packs(packs: list[dict[str, Any]], user_id: int) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for pack in packs:
            serialized_items: list[dict[str, Any]] = []
            for item in pack["items"]:
                eid = item["custom_emoji_id"]
                thumb_url = None
                if item.get("has_preview"):
                    token = create_media_access_token(
                        f"emoji_{eid}",
                        user_id,
                        settings.bot_token,
                        ttl_seconds=EMOJI_THUMB_CACHE_TTL_SECONDS,
                    )
                    thumb_url = f"/api/emoji/thumb/{eid}?token={token}"
                serialized_items.append(
                    {
                        "custom_emoji_id": eid,
                        "emoji": item["emoji"],
                        "is_animated": item["is_animated"],
                        "is_video": item["is_video"],
                        "needs_repainting": bool(item.get("needs_repainting", False)),
                        "thumb_url": thumb_url,
                    }
                )
            result.append(
                {
                    "short_name": pack["short_name"],
                    "title": pack["title"],
                    "created_at": pack["created_at"],
                    "items": serialized_items,
                }
            )
        return result

    # --- Системные эндпоинты ---

    @app.get(PUBLIC_HEALTH_PATH)
    async def health() -> dict[str, Any]:
        return {"ok": True, "status": "healthy"}

    @app.get("/api/me")
    async def get_me(user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        return {
            "ok": True,
            "user": {
                "id": user.id,
                "first_name": user.first_name,
                "last_name": user.last_name,
                "username": user.username,
            },
            "limits": {
                "max_chars": RICH_MESSAGE_MAX_CHARS,
                "max_blocks": RICH_MESSAGE_MAX_BLOCKS,
                "max_media": RICH_MESSAGE_MAX_MEDIA,
                "max_upload_size_mb": settings.max_upload_size_mb,
                "max_import_chars": MAX_IMPORT_RAW_CHARS,
                "trash_retention_days": TRASH_RETENTION_DAYS,
            },
        }

    # --- Статьи, поиск, фильтры, корзина ---

    @app.get("/api/articles")
    async def list_articles(
        limit: int = Query(default=settings.default_page_size, ge=1, le=settings.max_page_size),
        offset: int = Query(default=0, ge=0),
        status: str = Query(default="all", pattern="^(all|draft|published|scheduled|trash)$"),
        search: str = Query(default="", max_length=160),
        user: TelegramUser = Depends(current_user),
    ) -> dict[str, Any]:
        items, total = await db.list_articles(
            user.id,
            limit=limit,
            offset=offset,
            status_filter=status,
            search=search,
        )
        return {"ok": True, "items": items, "total": total, "limit": limit, "offset": offset}

    @app.post("/api/articles")
    async def create_article(
        payload: ArticleCreatePayload,
        user: TelegramUser = Depends(current_user),
    ) -> dict[str, Any]:
        blocks = payload.blocks or [{"type": "heading", "level": 1, "text": payload.title, "anchor": ""}]
        article = await db.create_article(
            user_id=user.id,
            title=payload.title.strip(),
            blocks=blocks,
            settings=payload.settings.model_dump(),
        )
        return {"ok": True, "article": article}

    @app.post("/api/articles/import")
    async def import_new_article(
        payload: ArticleImportNewPayload,
        user: TelegramUser = Depends(current_user),
    ) -> dict[str, Any]:
        result = parse_markup_to_blocks(payload.text, fmt=payload.format)
        final_title = payload.title.strip() or result.suggested_title
        article = await db.create_article(
            user_id=user.id,
            title=final_title,
            blocks=result.blocks,
            settings={"is_rtl": False, "skip_entity_detection": False},
        )
        return {
            "ok": True,
            "article": article,
            "detected_format": result.detected_format,
            "imported_count": len(result.blocks),
            "warnings": result.warnings,
        }

    @app.get("/api/articles/{article_id}")
    async def get_article(article_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        article = await db.get_article(article_id, user.id, include_relations=True)
        return {"ok": True, "article": article}

    @app.put("/api/articles/{article_id}")
    async def update_article(
        article_id: str,
        payload: ArticleUpdatePayload,
        user: TelegramUser = Depends(current_user),
    ) -> dict[str, Any]:
        article = await db.update_article(
            article_id=article_id,
            user_id=user.id,
            title=payload.title.strip(),
            blocks=payload.blocks,
            settings=payload.settings.model_dump(),
        )
        return {"ok": True, "article": article}

    @app.post("/api/articles/{article_id}/import")
    async def import_into_article(
        article_id: str,
        payload: ArticleImportIntoPayload,
        user: TelegramUser = Depends(current_user),
    ) -> dict[str, Any]:
        article = await db.get_article(article_id, user.id)
        if payload.mode == "replace":
            # Автоматически сохраняем снимок перед полной заменой содержимого
            await db.create_revision(
                article_id=article_id,
                user_id=user.id,
                title=article["title"],
                blocks=article.get("blocks", []),
                settings=article.get("settings", {}),
                reason="before_import_replace",
            )
        result = parse_markup_to_blocks(payload.text, fmt=payload.format)
        existing_blocks = article.get("blocks", [])
        merged_blocks = result.blocks if payload.mode == "replace" else [*existing_blocks, *result.blocks]
        updated = await db.update_article(
            article_id=article_id,
            user_id=user.id,
            title=article["title"],
            blocks=merged_blocks,
            settings=article.get("settings", {}),
        )
        return {
            "ok": True,
            "article": updated,
            "detected_format": result.detected_format,
            "imported_count": len(result.blocks),
            "warnings": result.warnings,
        }

    @app.delete("/api/articles/{article_id}")
    async def delete_article(article_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        await db.soft_delete_article(article_id, user.id)
        return {"ok": True, "retention_days": TRASH_RETENTION_DAYS}

    @app.post("/api/articles/{article_id}/restore")
    async def restore_article(article_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        article = await db.restore_article(article_id, user.id)
        return {"ok": True, "article": article}

    @app.delete("/api/articles/{article_id}/permanent")
    async def delete_article_permanent(article_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        await db.delete_article_permanent(article_id, user.id)
        return {"ok": True}

    @app.post("/api/articles/{article_id}/duplicate")
    async def duplicate_article(article_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        article = await db.duplicate_article(article_id, user.id)
        return {"ok": True, "article": article}

    # --- Версии (снимки) статьи ---

    @app.get("/api/articles/{article_id}/revisions")
    async def list_revisions(article_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        await db.get_article(article_id, user.id)
        items = await db.list_revisions(article_id, user.id)
        return {"ok": True, "items": items}

    @app.post("/api/articles/{article_id}/revisions")
    async def create_revision(
        article_id: str,
        payload: RevisionCreatePayload,
        user: TelegramUser = Depends(current_user),
    ) -> dict[str, Any]:
        article = await db.get_article(article_id, user.id)
        rev = await db.create_revision(
            article_id=article_id,
            user_id=user.id,
            title=article["title"],
            blocks=article.get("blocks", []),
            settings=article.get("settings", {}),
            reason=payload.reason.strip() or "manual",
        )
        return {"ok": True, "revision": rev}

    @app.post("/api/articles/{article_id}/revisions/{revision_id}/restore")
    async def restore_revision(
        article_id: str,
        revision_id: str,
        user: TelegramUser = Depends(current_user),
    ) -> dict[str, Any]:
        current = await db.get_article(article_id, user.id)
        rev = await db.get_revision(revision_id, article_id, user.id)
        await db.create_revision(
            article_id=article_id,
            user_id=user.id,
            title=current["title"],
            blocks=current.get("blocks", []),
            settings=current.get("settings", {}),
            reason="before_restore",
        )
        updated = await db.update_article(
            article_id=article_id,
            user_id=user.id,
            title=rev["title"],
            blocks=rev["blocks"],
            settings=rev["settings"],
        )
        return {"ok": True, "article": updated}

    # --- Компиляция, превью и мульти-публикации ---

    @app.post("/api/articles/{article_id}/compile")
    async def compile_article(
        article_id: str,
        payload: CompilePayload,
        user: TelegramUser = Depends(current_user),
    ) -> dict[str, Any]:
        article = await db.get_article(article_id, user.id)
        compiled, _ = await publisher.compile_for_user(user.id, article, target=payload.target)
        return {
            "ok": True,
            "html": compiled.html,
            "plain_text_len": compiled.plain_text_len,
            "block_count": compiled.block_count,
            "media_count": len(compiled.media_refs),
            "warnings": compiled.warnings,
        }

    @app.post("/api/articles/{article_id}/preview")
    async def preview_article(article_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        article = await db.get_article(article_id, user.id)
        sent = await publisher.send_preview(user.id, article)
        return {"ok": True, "message_id": sent.message_id}

    @app.post("/api/articles/{article_id}/publish")
    async def publish_article(
        article_id: str,
        payload: PublishPayload,
        user: TelegramUser = Depends(current_user),
    ) -> dict[str, Any]:
        article = await db.get_article(article_id, user.id, include_relations=True)

        if payload.mode == "new":
            if not payload.channel_id:
                raise ValidationError("Выберите канал для публикации")
            result = await publisher.publish_to_channel(
                user.id,
                article,
                payload.channel_id,
                disable_notification=payload.disable_notification,
                protect_content=payload.protect_content,
                delivery_mode=payload.delivery_mode,
            )
            updated = await db.get_article(article_id, user.id, include_relations=True)
            return {"ok": True, "status": result["status"], "message_id": result["message_id"], "article": updated}

        if payload.mode == "update":
            if payload.publication_id:
                pub = await db.get_publication(payload.publication_id, user.id)
            else:
                direct_pubs = [
                    p
                    for p in article.get("publications", [])
                    if p["status"] == "active" and p["delivery_mode"] == "direct"
                ]
                if not direct_pubs:
                    raise ValidationError("Нет активных редактируемых публикаций для этой статьи")
                pub = direct_pubs[0]
            result = await publisher.update_publication(user.id, article, pub)
            updated = await db.get_article(article_id, user.id, include_relations=True)
            return {"ok": True, "status": result["status"], "message_id": result["message_id"], "article": updated}

        # update_all
        editable_pubs = [
            p
            for p in article.get("publications", [])
            if p["status"] == "active" and p["delivery_mode"] == "direct"
        ]
        if not editable_pubs:
            raise ValidationError("Нет активных редактируемых публикаций")

        outcomes = {"updated": 0, "unchanged": 0, "failed": 0}
        errors: list[str] = []
        for idx, pub in enumerate(editable_pubs):
            try:
                res = await publisher.update_publication(user.id, article, pub, save_revision=(idx == 0))
                outcomes[res["status"]] = outcomes.get(res["status"], 0) + 1
            except AppError as exc:
                outcomes["failed"] += 1
                errors.append(f"{pub.get('channel_title') or pub['channel_id']}: {exc.message}")

        updated = await db.get_article(article_id, user.id, include_relations=True)
        return {
            "ok": True,
            "status": "updated_all",
            "summary": outcomes,
            "errors": errors,
            "article": updated,
        }

    @app.delete("/api/publications/{publication_id}")
    async def unlink_publication(publication_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        await db.delete_publication(publication_id, user.id)
        return {"ok": True}

    # --- Отложенный постинг ---

    @app.get("/api/scheduled")
    async def list_scheduled(
        article_id: str | None = Query(default=None),
        user: TelegramUser = Depends(current_user),
    ) -> dict[str, Any]:
        items = await db.list_scheduled_posts(user.id, article_id=article_id)
        return {"ok": True, "items": items}

    @app.post("/api/articles/{article_id}/schedule")
    async def schedule_article(
        article_id: str,
        payload: ScheduleCreatePayload,
        user: TelegramUser = Depends(current_user),
    ) -> dict[str, Any]:
        article = await db.get_article(article_id, user.id)
        scheduled_dt = payload.scheduled_for
        if scheduled_dt.tzinfo is None:
            scheduled_dt = scheduled_dt.replace(tzinfo=timezone.utc)
        scheduled_utc = scheduled_dt.astimezone(timezone.utc)
        if scheduled_utc <= datetime.now(timezone.utc):
            raise ValidationError("Выберите время публикации в будущем")

        channel_title, _ = await publisher.verify_channel_access(user.id, payload.channel_id)
        # Предварительно валидируем статью, чтобы ошибка проявилась сразу, а не в момент отправки
        compile_target = "private" if payload.delivery_mode == "forward" else "channel"
        await publisher.compile_for_user(user.id, article, target=compile_target)

        scheduled = await db.create_scheduled_post(
            article_id=article_id,
            user_id=user.id,
            channel_id=payload.channel_id,
            channel_title=channel_title,
            scheduled_for=scheduled_utc,
            disable_notification=payload.disable_notification,
            protect_content=payload.protect_content,
            delivery_mode=payload.delivery_mode,
        )
        updated = await db.get_article(article_id, user.id, include_relations=True)
        return {"ok": True, "scheduled": scheduled, "article": updated}

    @app.delete("/api/scheduled/{schedule_id}")
    async def cancel_scheduled(schedule_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        await db.cancel_scheduled_post(schedule_id, user.id)
        return {"ok": True}

    # --- Каналы ---

    @app.get("/api/channels")
    async def list_channels(user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        channels = await db.list_channels(user.id)
        return {"ok": True, "items": channels}

    @app.post("/api/channels")
    async def connect_channel(
        payload: ChannelConnectPayload,
        user: TelegramUser = Depends(current_user),
    ) -> dict[str, Any]:
        ident = payload.identifier.strip()
        chat_ref: int | str = int(ident) if ident.lstrip("-").isdigit() else ident
        chat = await bot.get_chat(chat_ref)
        title, username = await publisher.verify_channel_access(user.id, chat.id)
        channel = await db.upsert_channel(user.id, chat.id, title, username)
        return {"ok": True, "channel": channel}

    @app.delete("/api/channels/{chat_id}")
    async def delete_channel(chat_id: int, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        await db.delete_channel(user.id, chat_id)
        return {"ok": True}

    # --- Медиатека ---

    @app.get("/api/media")
    async def list_media(
        limit: int = Query(default=settings.default_page_size, ge=1, le=settings.max_page_size),
        offset: int = Query(default=0, ge=0),
        user: TelegramUser = Depends(current_user),
    ) -> dict[str, Any]:
        items, total = await db.list_media(user.id, limit=limit, offset=offset)
        return {
            "ok": True,
            "items": [_serialize_media_item(item, user.id) for item in items],
            "total": total,
        }

    @app.post("/api/media/upload")
    async def upload_media(
        file: UploadFile = File(...),
        title: str = Form(default=""),
        user: TelegramUser = Depends(current_user),
    ) -> dict[str, Any]:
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

        safe_title = (title.strip() or file.filename or f"{media_kind}{ext}")[:100]
        try:
            asset = await db.create_media(
                user_id=user.id,
                media_kind=media_kind,
                title=safe_title,
                mime_type=mime_type,
                storage_key=storage_key,
                file_size=len(content),
            )
        except Exception:
            await storage.delete(storage_key)
            raise

        return {"ok": True, "item": _serialize_media_item(asset, user.id)}

    @app.get("/api/media/{media_id}/file")
    async def serve_media_file(media_id: str, token: str = Query(default="")) -> Response:
        owner_id = verify_media_access_token(token, media_id, settings.bot_token)
        asset = await db.get_media(media_id, owner_id)
        storage_key = asset.get("storage_key")
        if not storage_key:
            raise HTTPException(status_code=404, detail="У медиафайла нет загруженной копии")
        content = await storage.download(str(storage_key))
        disposition_name = _safe_disposition_name(asset["title"])
        return Response(
            content=content,
            media_type=asset["mime_type"],
            headers={
                "Content-Disposition": f'inline; filename="{disposition_name}"',
                "Cache-Control": f"private, max-age={settings.media_token_ttl_seconds}",
            },
        )

    @app.delete("/api/media/{media_id}")
    async def delete_media(media_id: str, user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        deleted = await db.delete_media(media_id, user.id)
        storage_key = deleted.get("storage_key")
        if storage_key:
            await storage.delete(str(storage_key))
        return {"ok": True}

    # --- Кастомные эмодзи-паки ---

    @app.get("/api/emoji/packs")
    async def list_emoji_packs(user: TelegramUser = Depends(current_user)) -> dict[str, Any]:
        packs = await emoji_service.list_packs(user.id)
        return {"ok": True, "items": _serialize_emoji_packs(packs, user.id)}

    @app.post("/api/emoji/packs")
    async def add_emoji_pack(
        payload: EmojiPackAddPayload,
        user: TelegramUser = Depends(current_user),
    ) -> dict[str, Any]:
        added = await emoji_service.add_pack(user.id, payload.url)
        packs = await emoji_service.list_packs(user.id)
        return {"ok": True, "added": added, "items": _serialize_emoji_packs(packs, user.id)}

    @app.delete("/api/emoji/packs/{short_name}")
    async def delete_emoji_pack(
        short_name: str,
        user: TelegramUser = Depends(current_user),
    ) -> dict[str, Any]:
        await emoji_service.delete_pack(user.id, short_name)
        return {"ok": True}

    @app.get("/api/emoji/thumb/{custom_emoji_id}")
    async def serve_emoji_thumb(custom_emoji_id: str, token: str = Query(default="")) -> Response:
        verify_media_access_token(token, f"emoji_{custom_emoji_id}", settings.bot_token)
        content, mime_type = await emoji_service.get_thumbnail(custom_emoji_id)
        return Response(
            content=content,
            media_type=mime_type,
            headers={"Cache-Control": f"private, max-age={EMOJI_THUMB_CACHE_TTL_SECONDS}"},
        )

    # --- Webhook ---

    if settings.bot_mode == "webhook":
        @app.post(settings.webhook_path)
        async def telegram_webhook(
            request: Request,
            secret_header: str = Header(default="", alias=HEADER_WEBHOOK_SECRET),
        ) -> dict[str, bool]:
            if not settings.webhook_secret or not hmac.compare_digest(secret_header, settings.webhook_secret):
                raise AuthenticationError("Неверный секрет webhook")
            raw_update = await request.json()
            update = Update.model_validate(raw_update, context={"bot": bot})
            await dp.feed_update(bot, update)
            return {"ok": True}

    if WEBAPP_DIR.is_dir():
        app.mount("/", StaticFiles(directory=str(WEBAPP_DIR), html=True), name="webapp")

    return app