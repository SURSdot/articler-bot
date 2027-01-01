"""Публикация (direct / forward), мульти-канальное обновление, хэш контента и проверка прав."""

import hashlib
import json
import logging
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import (
    BufferedInputFile,
    InputMediaAudio,
    InputMediaDocument,
    InputMediaPhoto,
    InputMediaVideo,
    InputRichMessage,
    InputRichMessageMedia,
    Message,
)

from config import Settings
from database import Database
from exceptions import ForbiddenError, TelegramPublishError, ValidationError
from rich_html import CompiledArticle, collect_media_ids, compile_article_to_rich_html
from storage import MediaStorage

logger = logging.getLogger(__name__)


def compute_content_hash(
    compiled: CompiledArticle,
    media_lookup: dict[str, dict[str, Any]],
    article_settings: dict[str, Any],
) -> str:
    """Вычисляет детерминированный SHA-256 хэш статьи для защиты от лишних editMessageText."""
    media_fingerprint = [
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
            "media": media_fingerprint,
            "is_rtl": bool(article_settings.get("is_rtl", False)),
            "skip_entity_detection": bool(article_settings.get("skip_entity_detection", False)),
        },
        ensure_ascii=False,
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class TelegramPublisher:
    """Управляет компиляцией, отправкой превью, прямой/пересылочной публикацией и обновлением постов."""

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
            file_bytes = await self._storage.download(str(storage_key))
            filename = str(asset.get("title") or storage_key)
            source = BufferedInputFile(file_bytes, filename=filename)
        else:
            raise ValidationError(f"У медиа '{media_id}' отсутствует источник файла")

        if kind == "photo":
            input_media = InputMediaPhoto(media=source)
        elif kind == "video":
            input_media = InputMediaVideo(media=source)
        elif kind == "audio":
            input_media = InputMediaAudio(media=source)
        elif kind == "document":
            input_media = InputMediaDocument(media=source)
        else:
            raise ValidationError(f"Неподдерживаемый тип медиа: {kind}")

        return InputRichMessageMedia(id=media_id, media=input_media)

    async def compile_for_user(
        self,
        user_id: int,
        article: dict[str, Any],
        *,
        target: str,
    ) -> tuple[CompiledArticle, dict[str, dict[str, Any]]]:
        blocks = article.get("blocks", [])
        media_ids = collect_media_ids(blocks)
        media_lookup = await self._db.get_media_by_ids(media_ids, user_id)
        compiled = compile_article_to_rich_html(blocks, media_lookup, target=target)
        return compiled, media_lookup

    async def _to_input_rich_message(
        self,
        compiled: CompiledArticle,
        media_lookup: dict[str, dict[str, Any]],
        article_settings: dict[str, Any],
    ) -> InputRichMessage:
        media_items = [
            await self._build_media_item(ref.id, media_lookup[ref.id])
            for ref in compiled.media_refs
        ]
        return InputRichMessage(
            html=compiled.html,
            media=media_items or None,
            is_rtl=bool(article_settings.get("is_rtl", False)),
            skip_entity_detection=bool(article_settings.get("skip_entity_detection", False)),
        )

    async def verify_channel_access(
        self,
        user_id: int,
        channel_id: int,
        *,
        require_edit: bool = False,
    ) -> tuple[str, str]:
        """Проверяет права автора и бота на публикацию (и при необходимости — редактирование) в канале."""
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
            raise TelegramPublishError(
                f"Не удалось проверить права администратора: {exc.message}"
            ) from exc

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

    async def send_preview(self, user_id: int, article: dict[str, Any]) -> Message:
        """Отправляет нативное Rich-превью в личный чат автора с ботом."""
        compiled, media_lookup = await self.compile_for_user(user_id, article, target="private")
        rich_msg = await self._to_input_rich_message(compiled, media_lookup, article.get("settings", {}))
        try:
            return await self._bot.send_rich_message(
                chat_id=user_id,
                rich_message=rich_msg,
                disable_notification=False,
            )
        except TelegramAPIError as exc:
            logger.warning("Ошибка sendRichMessage (preview): %s", exc)
            raise TelegramPublishError(f"Telegram отклонил превью: {exc.message}") from exc

    async def publish_to_channel(
        self,
        user_id: int,
        article: dict[str, Any],
        channel_id: int,
        *,
        disable_notification: bool = False,
        protect_content: bool = False,
        delivery_mode: str = "direct",
        save_revision: bool = True,
    ) -> dict[str, Any]:
        """Публикует статью напрямую (direct) либо пересылкой из лички (forward, для сохранения custom emoji)."""
        if delivery_mode not in {"direct", "forward"}:
            raise ValidationError("Недопустимый режим доставки")

        channel_title, channel_username = await self.verify_channel_access(user_id, channel_id)
        compile_target = "private" if delivery_mode == "forward" else "channel"
        compiled, media_lookup = await self.compile_for_user(user_id, article, target=compile_target)
        article_settings = article.get("settings", {})
        rich_msg = await self._to_input_rich_message(compiled, media_lookup, article_settings)
        content_hash = compute_content_hash(compiled, media_lookup, article_settings)

        try:
            if delivery_mode == "forward":
                # В личке Premium-владельца Telegram сохраняет custom emoji, затем бот пересылает в канал
                preview_msg = await self._bot.send_rich_message(
                    chat_id=user_id,
                    rich_message=rich_msg,
                    disable_notification=True,
                )
                sent = await self._bot.forward_message(
                    chat_id=channel_id,
                    from_chat_id=user_id,
                    message_id=preview_msg.message_id,
                    disable_notification=disable_notification,
                    protect_content=protect_content,
                )
            else:
                sent = await self._bot.send_rich_message(
                    chat_id=channel_id,
                    rich_message=rich_msg,
                    disable_notification=disable_notification,
                    protect_content=protect_content,
                )
        except TelegramAPIError as exc:
            logger.warning("Ошибка публикации (channel=%s, mode=%s): %s", channel_id, delivery_mode, exc)
            raise TelegramPublishError(f"Telegram отклонил публикацию: {exc.message}") from exc

        if save_revision:
            await self._db.create_revision(
                article_id=article["id"],
                user_id=user_id,
                title=article["title"],
                blocks=article.get("blocks", []),
                settings=article_settings,
                reason="publish",
            )

        publication = await self._db.record_publication(
            article_id=article["id"],
            user_id=user_id,
            channel_id=channel_id,
            message_id=sent.message_id,
            channel_title=channel_title,
            channel_username=channel_username,
            delivery_mode=delivery_mode,
            content_hash=content_hash,
        )
        return {"status": "published", "message_id": sent.message_id, "publication": publication}

    async def update_publication(
        self,
        user_id: int,
        article: dict[str, Any],
        publication: dict[str, Any],
        *,
        save_revision: bool = True,
    ) -> dict[str, Any]:
        """Обновляет конкретную публикацию с защитой от message is not modified и удалённых постов."""
        if publication.get("delivery_mode") == "forward":
            raise ValidationError(
                "Пересланный пост нельзя отредактировать в канале — опубликуйте новую версию."
            )

        channel_id = int(publication["channel_id"])
        message_id = int(publication["message_id"])
        await self.verify_channel_access(user_id, channel_id, require_edit=True)

        compiled, media_lookup = await self.compile_for_user(user_id, article, target="channel")
        article_settings = article.get("settings", {})
        new_hash = compute_content_hash(compiled, media_lookup, article_settings)

        if publication.get("content_hash") == new_hash and publication.get("status") == "active":
            return {"status": "unchanged", "message_id": message_id, "publication": publication}

        rich_msg = await self._to_input_rich_message(compiled, media_lookup, article_settings)
        try:
            await self._bot.edit_message_text(
                chat_id=channel_id,
                message_id=message_id,
                rich_message=rich_msg,
            )
        except TelegramBadRequest as exc:
            msg_lower = exc.message.lower()
            if "message is not modified" in msg_lower:
                updated_pub = await self._db.mark_publication_edited(publication["id"], user_id, new_hash)
                return {"status": "unchanged", "message_id": message_id, "publication": updated_pub}
            if "message to edit not found" in msg_lower or "message_id_invalid" in msg_lower:
                await self._db.mark_publication_status(publication["id"], user_id, "deleted_remote")
                raise TelegramPublishError(
                    "Пост удалён в канале. Отвяжите публикацию или отправьте статью заново."
                ) from exc
            logger.warning("Ошибка editMessageText(rich_message): %s", exc)
            raise TelegramPublishError(f"Не удалось обновить пост: {exc.message}") from exc
        except TelegramAPIError as exc:
            logger.warning("Ошибка Telegram при обновлении поста: %s", exc)
            raise TelegramPublishError(f"Не удалось обновить пост: {exc.message}") from exc

        if save_revision:
            await self._db.create_revision(
                article_id=article["id"],
                user_id=user_id,
                title=article["title"],
                blocks=article.get("blocks", []),
                settings=article_settings,
                reason="update",
            )

        updated_pub = await self._db.mark_publication_edited(publication["id"], user_id, new_hash)
        return {"status": "updated", "message_id": message_id, "publication": updated_pub}

    async def notify_user(self, user_id: int, text: str) -> None:
        """Безопасно отправляет служебное уведомление автору (например, о выходе отложенного поста)."""
        try:
            await self._bot.send_message(chat_id=user_id, text=text)
        except TelegramAPIError as exc:
            logger.warning("Не удалось уведомить пользователя %s: %s", user_id, exc)