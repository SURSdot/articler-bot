"""Сервис управления паками кастомных эмодзи и ленивого кэширования их миниатюр."""

import io
import logging
import re
from typing import Any, Final

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from config import MAX_EMOJI_ITEMS_PER_PACK, MAX_EMOJI_PACKS_PER_USER, Settings
from database import Database
from exceptions import NotFoundError, TelegramPublishError, ValidationError
from storage import MediaStorage

logger = logging.getLogger(__name__)

_ADDEMOJI_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:https?://)?(?:www\.)?t\.me/addemoji/([A-Za-z0-9_]{1,64})(?:[/?#].*)?$",
    re.IGNORECASE,
)
_TG_ADDEMOJI_RE: Final[re.Pattern[str]] = re.compile(
    r"^tg://addemoji\?set=([A-Za-z0-9_]{1,64})(?:&.*)?$",
    re.IGNORECASE,
)
_PACK_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_CUSTOM_EMOJI_ID_RE: Final[re.Pattern[str]] = re.compile(r"^\d{1,25}$")

_EXT_MIME_MAP: Final[dict[str, str]] = {
    ".webp": "image/webp",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


def extract_emoji_pack_name(raw_input: str) -> str:
    """Извлекает короткое имя пака из ссылки t.me/addemoji/... или обычной строки."""
    cleaned = raw_input.strip()
    if not cleaned:
        raise ValidationError("Укажите ссылку вида https://t.me/addemoji/имя_пака")

    url_match = _ADDEMOJI_URL_RE.match(cleaned)
    if url_match:
        return url_match.group(1)

    tg_match = _TG_ADDEMOJI_RE.match(cleaned)
    if tg_match:
        return tg_match.group(1)

    if _PACK_NAME_RE.match(cleaned):
        return cleaned

    raise ValidationError(
        "Некорректная ссылка на пак. Пример: https://t.me/addemoji/имя_пака"
    )


def _guess_mime_from_file_path(file_path: str) -> tuple[str, str]:
    lower = file_path.lower()
    for ext, mime in _EXT_MIME_MAP.items():
        if lower.endswith(ext):
            return ext, mime
    return ".webp", "image/webp"


class EmojiService:
    """Загружает наборы custom emoji через Bot API и кэширует их миниатюры в MediaStorage."""

    def __init__(self, bot: Bot, db: Database, storage: MediaStorage, settings: Settings) -> None:
        self._bot = bot
        self._db = db
        self._storage = storage
        self._settings = settings

    async def add_pack(self, user_id: int, raw_link_or_name: str) -> dict[str, Any]:
        short_name = extract_emoji_pack_name(raw_link_or_name)

        existing_packs = await self._db.list_emoji_packs_meta(user_id)
        already_added = any(p["short_name"].lower() == short_name.lower() for p in existing_packs)
        if not already_added and len(existing_packs) >= MAX_EMOJI_PACKS_PER_USER:
            raise ValidationError(f"Можно подключить не более {MAX_EMOJI_PACKS_PER_USER} паков эмодзи")

        try:
            sticker_set = await self._bot.get_sticker_set(short_name)
        except TelegramAPIError as exc:
            logger.warning("get_sticker_set(%s) failed: %s", short_name, exc)
            raise TelegramPublishError(
                f"Не удалось получить пак «{short_name}»: проверьте ссылку"
            ) from exc

        if sticker_set.sticker_type != "custom_emoji":
            raise ValidationError("Эта ссылка ведёт на стикеры, а не на набор кастомных эмодзи (t.me/addemoji/...)")

        items: list[dict[str, Any]] = []
        for pos, sticker in enumerate(sticker_set.stickers[:MAX_EMOJI_ITEMS_PER_PACK]):
            cid = getattr(sticker, "custom_emoji_id", None)
            if not cid or not _CUSTOM_EMOJI_ID_RE.match(str(cid)):
                continue
            thumb = getattr(sticker, "thumbnail", None)
            items.append(
                {
                    "custom_emoji_id": str(cid),
                    "emoji": str(sticker.emoji or "🙂"),
                    "position": pos,
                    "thumbnail_file_id": thumb.file_id if thumb else None,
                    "sticker_file_id": sticker.file_id,
                    "is_animated": bool(sticker.is_animated),
                    "is_video": bool(sticker.is_video),
                }
            )

        if not items:
            raise ValidationError("В этом наборе не найдено ни одного кастомного эмодзи")

        canonical_name = sticker_set.name
        title = (sticker_set.title or canonical_name)[:120]
        await self._db.upsert_emoji_pack(
            user_id=user_id,
            short_name=canonical_name,
            title=title,
            items=items,
        )
        return {
            "short_name": canonical_name,
            "title": title,
            "count": len(items),
        }

    async def list_packs(self, user_id: int) -> list[dict[str, Any]]:
        return await self._db.list_emoji_packs_with_items(user_id)

    async def delete_pack(self, user_id: int, raw_link_or_name: str) -> str:
        short_name = extract_emoji_pack_name(raw_link_or_name)
        orphaned_keys = await self._db.delete_emoji_pack(user_id, short_name)
        for key in orphaned_keys:
            try:
                await self._storage.delete(key)
            except Exception as exc:
                logger.warning("Не удалось удалить миниатюру эмодзи %s: %s", key, exc)
        return short_name

    async def get_thumbnail(self, custom_emoji_id: str) -> tuple[bytes, str]:
        """Возвращает (bytes, mime_type) миниатюры с кэшированием в MediaStorage."""
        if not _CUSTOM_EMOJI_ID_RE.match(custom_emoji_id):
            raise ValidationError("Некорректный custom_emoji_id")

        item = await self._db.get_emoji_item_by_id(custom_emoji_id)
        if item is None:
            raise NotFoundError("Кастомный эмодзи не найден")

        cached_key = item.get("thumb_storage_key")
        cached_mime = item.get("thumb_mime_type") or "image/webp"
        if cached_key:
            try:
                return await self._storage.download(str(cached_key)), str(cached_mime)
            except NotFoundError:
                pass

        # Выбираем статичный источник миниатюры (tgs/webm без thumbnail не отдаём как <img>)
        file_id_to_fetch = item.get("thumbnail_file_id")
        if not file_id_to_fetch and not item.get("is_animated") and not item.get("is_video"):
            file_id_to_fetch = item.get("sticker_file_id")
        if not file_id_to_fetch:
            raise NotFoundError("У этого эмодзи нет статичной миниатюры")

        try:
            tg_file = await self._bot.get_file(str(file_id_to_fetch))
            if not tg_file.file_path:
                raise NotFoundError("Telegram не вернул путь файла")
            buffer = io.BytesIO()
            await self._bot.download_file(tg_file.file_path, destination=buffer)
            data = buffer.getvalue()
        except TelegramAPIError as exc:
            logger.warning("Не удалось скачать миниатюру эмодзи %s: %s", custom_emoji_id, exc)
            raise TelegramPublishError("Не удалось загрузить миниатюру эмодзи") from exc

        if not data:
            raise NotFoundError("Пустой файл миниатюры")

        ext, mime_type = _guess_mime_from_file_path(tg_file.file_path)
        storage_key = f"emoji_thumbs/{custom_emoji_id}{ext}"
        await self._storage.upload(storage_key, data, mime_type)
        await self._db.update_emoji_thumb_cache(custom_emoji_id, storage_key, mime_type)
        return data, mime_type