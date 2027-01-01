"""Публикация, отправка закладок, поддержка командных статей (media_owner_id), переменные и защита от 429."""

import asyncio
import hashlib
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any, TypeVar
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from aiogram.types import (
    BufferedInputFile,
    InputMediaAnimation,
    InputMediaAudio,
    InputMediaDocument,
    InputMediaPhoto,
    InputMediaVideo,
    InputRichMessage,
    InputRichMessageMedia,
    InlineKeyboardMarkup,
    Message,
)

from config import TELEGRAM_RETRY_MAX_ATTEMPTS, UPDATE_ALL_THROTTLE_SECONDS, Settings
from database import Database
from exceptions import AppError, ForbiddenError, TelegramPublishError, ValidationError
from rich_html import CompiledArticle, collect_media_ids, compile_article_to_rich_html
from storage import MediaStorage

logger = logging.getLogger(__name__)
T = TypeVar("T")


def compute_content_hash(
    compiled: CompiledArticle,
    media_lookup: dict[str, dict[str, Any]],
    article_settings: dict[str, Any],
) -> str:
    """Детерминированный SHA-256 хэш скомпилированной статьи."""
    media_fp = [
        {
            "id": ref.id,
            "kind": ref.media_kind,
            "file_id": media_lookup[ref.id].get("telegram_file_id"),
            "storage_key": media_lookup[ref.id].get("storage_key"),
        }
        for ref in compiled.media_refs
    ]
    payload = json.dumps(
        {
            "html": compiled.html,
            "media": media_fp,
            "is_rtl": bool(article_settings.get("is_rtl", False)),
            "skip_entity_detection": bool(article_settings.get("skip_entity_detection", False)),
        },
        ensure_ascii=False,
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


async def _call_with_retry_after(coro_factory: Callable[[], Awaitable[T]]) -> T:
    for attempt in range(1, TELEGRAM_RETRY_MAX_ATTEMPTS + 1):
        try:
            return await coro_factory()
        except TelegramRetryAfter as exc:
            if attempt >= TELEGRAM_RETRY_MAX_ATTEMPTS:
                raise
            wait_seconds = max(0.5, float(exc.retry_after) + 0.5)
            logger.warning("Telegram 429 retry_after=%s с (попытка %s/%s)", exc.retry_after, attempt, TELEGRAM_RETRY_MAX_ATTEMPTS)
            await asyncio.sleep(wait_seconds)
    raise RuntimeError("Недостижимая ветка _call_with_retry_after")


def _build_resolved_variables(
    *,
    user_settings: dict[str, Any],
    article_title: str,
    channel_title: str = "",
    channel_username: str = "",
) -> dict[str, str]:
    tz_name = str(user_settings.get("timezone") or "UTC")
    try:
        tz = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        tz = timezone.utc

    local_now = datetime.now(tz)
    custom_vars = {str(k): str(v) for k, v in (user_settings.get("variables") or {}).items()}
    dynamic_vars = {
        "date": local_now.strftime("%d.%m.%Y"),
        "year": str(local_now.year),
        "article_title": article_title,
        "channel_title": channel_title or "Канал",
        "channel_link": f"https://t.me/{channel_username}" if channel_username else "",
    }
    return {**custom_vars, **dynamic_vars}


class TelegramPublisher:
    """Управляет компиляцией, превью, публикацией, закладками читателей и уведомлениями команды."""

    def __init__(self, bot: Bot, db: Database, storage: MediaStorage, settings: Settings) -> None:
        self._bot = bot
        self._db = db
        self._storage = storage
        self._settings = settings

    async def _build_media_item(self, media_id: str, asset: dict[str, Any]) -> InputRichMessageMedia:
        kind = str(asset["media_kind"])
        file_id = asset.get("telegram_file_id")
        storage_key = asset.get("storage_key")

        if file_id:
            source: str | BufferedInputFile = str(file_id)
        elif storage_key:
            data = await self._storage.download(str(storage_key))
            source = BufferedInputFile(data, filename=str(asset.get("title") or storage_key))
        else:
            raise ValidationError(f"У медиа '{media_id}' отсутствует источник файла")

        if kind == "photo":
            input_media = InputMediaPhoto(media=source)
        elif kind == "video":
            input_media = InputMediaVideo(media=source)
        elif kind == "animation":
            input_media = InputMediaAnimation(media=source)
        elif kind == "audio":
            input_media = InputMediaAudio(media=source)
        elif kind == "document":
            input_media = InputMediaDocument(media=source)
        else:
            raise ValidationError(f"Неподдерживаемый тип медиа: {kind}")

        return InputRichMessageMedia(id=media_id, media=input_media)

    async def compile_for_user(
        self,
        owner_user_id: int,
        article: dict[str, Any],
        *,
        target: str,
        channel_title: str = "",
        channel_username: str = "",
    ) -> tuple[CompiledArticle, dict[str, dict[str, Any]]]:
        blocks = article.get("blocks", [])
        media_lookup = await self._db.get_media_by_ids(collect_media_ids(blocks), owner_user_id)
        user_settings = await self._db.get_user_settings(owner_user_id)
        variables = _build_resolved_variables(
            user_settings=user_settings,
            article_title=str(article.get("title") or ""),
            channel_title=channel_title,
            channel_username=channel_username,
        )
        compiled = compile_article_to_rich_html(
            blocks,
            media_lookup,
            target=target,
            variables=variables,
            article_id=str(article.get("id") or ""),
        )
        return compiled, media_lookup

    async def _to_input_rich_message(
        self, compiled: CompiledArticle, media_lookup: dict[str, dict[str, Any]], article_settings: dict[str, Any]
    ) -> InputRichMessage:
        media_items = [await self._build_media_item(ref.id, media_lookup[ref.id]) for ref in compiled.media_refs]
        return InputRichMessage(
            html=compiled.html,
            media=media_items or None,
            is_rtl=bool(article_settings.get("is_rtl", False)),
            skip_entity_detection=bool(article_settings.get("skip_entity_detection", False)),
        )

    async def verify_channel_access(self, user_id: int, channel_id: int, *, require_edit: bool = False) -> tuple[str, str]:
        try:
            chat = await self._bot.get_chat(channel_id)
        except TelegramAPIError as exc:
            raise TelegramPublishError(f"Канал недоступен: {exc.message}") from exc
        if chat.type != "channel":
            raise ValidationError("Подключать можно только Telegram-каналы")
        try:
            user_member = await self._bot.get_chat_member(channel_id, user_id)
            me = await self._bot.me()
            bot_member = await self._bot.get_chat_member(channel_id, me.id)
        except TelegramAPIError as exc:
            raise TelegramPublishError(f"Не удалось проверить права администратора: {exc.message}") from exc

        if user_member.status not in {"creator", "administrator"}:
            raise ForbiddenError("Вы должны быть владельцем или администратором этого канала")
        if user_member.status == "administrator":
            if not require_edit and not getattr(user_member, "can_post_messages", True):
                raise ForbiddenError("У вас нет права публиковать сообщения в этом канале")
            if require_edit and not getattr(user_member, "can_edit_messages", True):
                raise ForbiddenError("У вас нет права редактировать сообщения в этом канале")
        if bot_member.status != "administrator":
            raise ForbiddenError("Добавьте бота в администраторы канала")
        if not require_edit and not getattr(bot_member, "can_post_messages", False):
            raise ForbiddenError("Выдайте боту право «Публикация сообщений» в канале")
        if require_edit and not getattr(bot_member, "can_edit_messages", False):
            raise ForbiddenError("Выдайте боту право «Редактирование сообщений» в канале")
        return chat.title or str(channel_id), chat.username or ""

    async def send_preview(self, recipient_user_id: int, article: dict[str, Any]) -> Message:
        owner_id = int(article["user_id"])
        compiled, media_lookup = await self.compile_for_user(owner_id, article, target="private")
        rich_msg = await self._to_input_rich_message(compiled, media_lookup, article.get("settings", {}))
        try:
            return await _call_with_retry_after(
                lambda: self._bot.send_rich_message(chat_id=recipient_user_id, rich_message=rich_msg, disable_notification=False)
            )
        except TelegramAPIError as exc:
            raise TelegramPublishError(f"Telegram отклонил превью: {exc.message}") from exc

    async def send_bookmarked_article(self, reader_user_id: int, article: dict[str, Any]) -> Message:
        """Отправляет статью в личный чат читателя, компилируя медиа и переменные от имени автора."""
        author_id = int(article["user_id"])
        compiled, media_lookup = await self.compile_for_user(author_id, article, target="private")
        rich_msg = await self._to_input_rich_message(compiled, media_lookup, article.get("settings", {}))
        return await _call_with_retry_after(
            lambda: self._bot.send_rich_message(
                chat_id=reader_user_id,
                rich_message=rich_msg,
                disable_notification=False,
            )
        )

    async def publish_to_channel(
        self, actor_user_id: int, article: dict[str, Any], channel_id: int, *,
        disable_notification: bool = False, protect_content: bool = False,
        delivery_mode: str = "direct", save_revision: bool = True,
    ) -> dict[str, Any]:
        if delivery_mode not in {"direct", "forward"}:
            raise ValidationError("Недопустимый режим доставки")
        channel_title, channel_username = await self.verify_channel_access(actor_user_id, channel_id)
        owner_id = int(article["user_id"])
        compiled, media_lookup = await self.compile_for_user(
            owner_id,
            article,
            target=("private" if delivery_mode == "forward" else "channel"),
            channel_title=channel_title,
            channel_username=channel_username,
        )
        article_settings = article.get("settings", {})
        rich_msg = await self._to_input_rich_message(compiled, media_lookup, article_settings)
        content_hash = compute_content_hash(compiled, media_lookup, article_settings)

        try:
            if delivery_mode == "forward":
                preview_msg = await _call_with_retry_after(
                    lambda: self._bot.send_rich_message(chat_id=actor_user_id, rich_message=rich_msg, disable_notification=True)
                )
                sent = await _call_with_retry_after(
                    lambda: self._bot.forward_message(
                        chat_id=channel_id, from_chat_id=actor_user_id, message_id=preview_msg.message_id,
                        disable_notification=disable_notification, protect_content=protect_content,
                    )
                )
            else:
                sent = await _call_with_retry_after(
                    lambda: self._bot.send_rich_message(
                        chat_id=channel_id, rich_message=rich_msg,
                        disable_notification=disable_notification, protect_content=protect_content,
                    )
                )
        except TelegramAPIError as exc:
            raise TelegramPublishError(f"Telegram отклонил публикацию: {exc.message}") from exc

        if save_revision:
            await self._db.create_revision(
                article_id=article["id"], user_id=owner_id, title=article["title"],
                blocks=article.get("blocks", []), settings=article_settings, reason="publish",
            )
        publication = await self._db.record_publication(
            article_id=article["id"], user_id=owner_id, channel_id=channel_id, message_id=sent.message_id,
            channel_title=channel_title, channel_username=channel_username,
            delivery_mode=delivery_mode, content_hash=content_hash,
        )
        return {"status": "published", "message_id": sent.message_id, "publication": publication}

    async def update_publication(
        self, actor_user_id: int, article: dict[str, Any], publication: dict[str, Any], *, save_revision: bool = True
    ) -> dict[str, Any]:
        if publication.get("delivery_mode") == "forward":
            raise ValidationError("Пересланный пост нельзя отредактировать в канале — опубликуйте новую версию.")
        channel_id, message_id = int(publication["channel_id"]), int(publication["message_id"])
        channel_title, channel_username = await self.verify_channel_access(actor_user_id, channel_id, require_edit=True)

        owner_id = int(article["user_id"])
        compiled, media_lookup = await self.compile_for_user(
            owner_id, article, target="channel", channel_title=channel_title, channel_username=channel_username,
        )
        article_settings = article.get("settings", {})
        new_hash = compute_content_hash(compiled, media_lookup, article_settings)
        if publication.get("content_hash") == new_hash and publication.get("status") == "active":
            return {"status": "unchanged", "message_id": message_id, "publication": publication}

        rich_msg = await self._to_input_rich_message(compiled, media_lookup, article_settings)
        try:
            await _call_with_retry_after(
                lambda: self._bot.edit_message_text(chat_id=channel_id, message_id=message_id, rich_message=rich_msg)
            )
        except TelegramBadRequest as exc:
            lower = exc.message.lower()
            if "message is not modified" in lower:
                return {"status": "unchanged", "message_id": message_id, "publication": await self._db.mark_publication_edited(publication["id"], actor_user_id, new_hash)}
            if "message to edit not found" in lower or "message_id_invalid" in lower:
                await self._db.mark_publication_status(publication["id"], actor_user_id, "deleted_remote")
                raise TelegramPublishError("Пост удалён в канале. Отвяжите публикацию или отправьте статью заново.") from exc
            raise TelegramPublishError(f"Не удалось обновить пост: {exc.message}") from exc
        except TelegramAPIError as exc:
            raise TelegramPublishError(f"Не удалось обновить пост: {exc.message}") from exc

        if save_revision:
            await self._db.create_revision(
                article_id=article["id"], user_id=owner_id, title=article["title"],
                blocks=article.get("blocks", []), settings=article_settings, reason="update",
            )
        return {"status": "updated", "message_id": message_id, "publication": await self._db.mark_publication_edited(publication["id"], actor_user_id, new_hash)}

    async def update_many_publications(
        self, actor_user_id: int, article: dict[str, Any], publications: list[dict[str, Any]], *, send_report: bool = False
    ) -> tuple[dict[str, int], list[str]]:
        outcomes = {"updated": 0, "unchanged": 0, "failed": 0}
        errors: list[str] = []
        for idx, pub in enumerate(publications):
            try:
                res = await self.update_publication(actor_user_id, article, pub, save_revision=(idx == 0))
                outcomes[res["status"]] = outcomes.get(res["status"], 0) + 1
            except AppError as exc:
                outcomes["failed"] += 1
                errors.append(f"{pub.get('channel_title') or pub['channel_id']}: {exc.message}")
            except Exception as exc:
                logger.exception("Ошибка обновления публикации %s: %s", pub.get("id"), exc)
                outcomes["failed"] += 1
                errors.append(f"{pub.get('channel_title') or pub['channel_id']}: {exc}")
            if idx + 1 < len(publications):
                await asyncio.sleep(UPDATE_ALL_THROTTLE_SECONDS)

        if send_report:
            lines = [
                f"<b>Массовое обновление «{article['title']}» завершено</b>",
                f"Обновлено: {outcomes['updated']} | Без изменений: {outcomes['unchanged']} | Ошибок: {outcomes['failed']}",
            ]
            if errors:
                lines.append("\n" + "\n".join(f"• {e}" for e in errors[:10]))
            await self.notify_user(actor_user_id, "\n".join(lines))
        return outcomes, errors

    async def notify_user(
        self,
        user_id: int,
        text: str,
        *,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> None:
        try:
            await _call_with_retry_after(
                lambda: self._bot.send_message(chat_id=user_id, text=text, reply_markup=reply_markup)
            )
        except TelegramAPIError as exc:
            logger.warning("Не удалось уведомить пользователя %s: %s", user_id, exc)