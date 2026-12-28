"""Сервис отправки предпросмотра, публикации и обновления нативных статей Telegram."""

import logging
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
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


class TelegramPublisher:
    """Формирует InputRichMessage (включая InputRichMessageMedia) и отправляет в Telegram."""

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

    async def verify_channel_access(self, user_id: int, channel_id: int) -> tuple[str, str]:
        """Проверяет, что и пользователь, и бот имеют права публикации в канале."""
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
        if user_member.status == "administrator" and not getattr(user_member, "can_post_messages", True):
            raise ForbiddenError("У вас нет права публиковать сообщения в этом канале")

        if bot_member.status != "administrator" or not getattr(bot_member, "can_post_messages", False):
            raise ForbiddenError("Добавьте бота в администраторы канала с правом публикации сообщений")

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
    ) -> Message:
        """Публикует статью в указанный канал через sendRichMessage."""
        await self.verify_channel_access(user_id, channel_id)
        compiled, media_lookup = await self.compile_for_user(user_id, article, target="channel")
        rich_msg = await self._to_input_rich_message(compiled, media_lookup, article.get("settings", {}))
        try:
            sent = await self._bot.send_rich_message(
                chat_id=channel_id,
                rich_message=rich_msg,
                disable_notification=disable_notification,
                protect_content=protect_content,
            )
        except TelegramAPIError as exc:
            logger.warning("Ошибка sendRichMessage (channel=%s): %s", channel_id, exc)
            raise TelegramPublishError(f"Telegram отклонил публикацию: {exc.message}") from exc

        await self._db.mark_article_published(article["id"], user_id, channel_id, sent.message_id)
        return sent

    async def update_published_post(self, user_id: int, article: dict[str, Any]) -> Message:
        """Обновляет ранее опубликованный пост через editMessageText(rich_message=...)."""
        channel_id = article.get("published_channel_id")
        message_id = article.get("published_message_id")
        if not channel_id or not message_id:
            raise ValidationError("Статья ещё не была опубликована в канал")

        await self.verify_channel_access(user_id, int(channel_id))
        compiled, media_lookup = await self.compile_for_user(user_id, article, target="channel")
        rich_msg = await self._to_input_rich_message(compiled, media_lookup, article.get("settings", {}))
        try:
            result = await self._bot.edit_message_text(
                chat_id=int(channel_id),
                message_id=int(message_id),
                rich_message=rich_msg,
            )
        except TelegramAPIError as exc:
            logger.warning("Ошибка editMessageText(rich_message): %s", exc)
            raise TelegramPublishError(f"Не удалось обновить пост: {exc.message}") from exc

        if not isinstance(result, Message):
            raise TelegramPublishError("Неожиданный ответ Telegram при обновлении поста")
        return result