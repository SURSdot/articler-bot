"""Обработчики команд бота, привязки каналов, кастомных эмодзи и приёма медиа."""

import logging

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo

from config import Settings
from database import Database
from emoji_service import EmojiService
from exceptions import AppError
from telegram_publisher import TelegramPublisher

logger = logging.getLogger(__name__)


def _open_studio_keyboard(webapp_url: str, label: str = "Открыть редактор статей") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=label, web_app=WebAppInfo(url=webapp_url))],
        ]
    )


def create_bot_router(
    settings: Settings,
    db: Database,
    publisher: TelegramPublisher,
    emoji_service: EmojiService,
) -> Router:
    """Создаёт и настраивает роутер бота."""
    router = Router(name="article_studio")

    def _is_user_allowed(user_id: int) -> bool:
        allowed = settings.allowed_user_id_set
        return not allowed or user_id in allowed

    @router.message(CommandStart())
    async def cmd_start(message: Message) -> None:
        if not message.from_user or not _is_user_allowed(message.from_user.id):
            await message.answer("Доступ к редактору ограничен.")
            return
        await message.answer(
            "<b>Articler</b> — редактор статей для Telegram\n\n"
            "Редактор лонгридов до 32 768 символов без Premium.\n"
            "Заголовки, таблицы, формулы, чек-листы, медиа и кнопки внутри текста.\n\n"
            "01 — Подключение\n"
            "Отправьте /connect @username или перешлите сюда любой пост из канала.\n\n"
            "02 — Медиатека\n"
            "Скиньте фото, видео, аудио или документ — файлы сразу появятся в редакторе.\n\n"
            "03 — Сборка\n"
            "Откройте приложение, сверстайте материал или импортируйте готовую разметку → публикуйте в канал.\n",
            reply_markup=_open_studio_keyboard(settings.webapp_url),
        )

    @router.message(Command("new"))
    async def cmd_new(message: Message) -> None:
        if not message.from_user or not _is_user_allowed(message.from_user.id):
            return
        await message.answer(
            "Создайте новую статью в Mini App:",
            reply_markup=_open_studio_keyboard(settings.webapp_url, "Новая статья"),
        )

    @router.message(Command("addemoji"))
    async def cmd_add_emoji(message: Message, command: CommandObject) -> None:
        if not message.from_user or not _is_user_allowed(message.from_user.id):
            return
        raw_arg = (command.args or "").strip()
        if not raw_arg:
            await message.answer(
                "Отправьте ссылку на набор кастомных эмодзи:\n"
                "<code>/addemoji https://t.me/addemoji/имя_пака</code>"
            )
            return
        try:
            pack = await emoji_service.add_pack(message.from_user.id, raw_arg)
        except AppError as exc:
            await message.answer(exc.message)
            return
        await message.answer(
            f"Пак <b>{pack['title']}</b> добавлен ({pack['count']} эмодзи).\n"
            f"Откройте редактор и нажмите кнопку «Эмодзи» внутри текста.",
            reply_markup=_open_studio_keyboard(settings.webapp_url),
        )

    @router.message(Command("emojis"))
    async def cmd_emojis(message: Message) -> None:
        if not message.from_user or not _is_user_allowed(message.from_user.id):
            return
        packs = await emoji_service.list_packs(message.from_user.id)
        if not packs:
            await message.answer(
                "Паки кастомных эмодзи пока не добавлены.\n\n"
                "Используйте:\n<code>/addemoji https://t.me/addemoji/имя_пака</code>"
            )
            return
        lines = ["<b>Подключённые паки эмодзи:</b>"]
        for pack in packs:
            lines.append(
                f"• {pack['title']} — <code>{pack['short_name']}</code> ({len(pack['items'])} шт.)"
            )
        lines.append("\nУдалить пак: <code>/delemoji имя_пака</code>")
        await message.answer("\n".join(lines), reply_markup=_open_studio_keyboard(settings.webapp_url))

    @router.message(Command("delemoji"))
    async def cmd_del_emoji(message: Message, command: CommandObject) -> None:
        if not message.from_user or not _is_user_allowed(message.from_user.id):
            return
        raw_arg = (command.args or "").strip()
        if not raw_arg:
            await message.answer("Использование: <code>/delemoji имя_пака</code>")
            return
        try:
            removed_name = await emoji_service.delete_pack(message.from_user.id, raw_arg)
        except AppError as exc:
            await message.answer(exc.message)
            return
        await message.answer(f"Пак <code>{removed_name}</code> удалён.")

    @router.message(Command("channels"))
    async def cmd_channels(message: Message) -> None:
        if not message.from_user or not _is_user_allowed(message.from_user.id):
            return
        channels = await db.list_channels(message.from_user.id)
        if not channels:
            await message.answer(
                "Каналы пока не подключены.\n\n"
                "Добавьте бота администратором канала с правом публикации и отправьте:\n"
                "<code>/connect @your_channel</code>\n"
                "или перешлите любой пост из канала в этот чат."
            )
            return
        lines = ["<b>Подключённые каналы:</b>"]
        for ch in channels:
            uname = f" (@{ch['username']})" if ch["username"] else ""
            lines.append(f"• {ch['title']}{uname} — <code>{ch['chat_id']}</code>")
        await message.answer("\n".join(lines), reply_markup=_open_studio_keyboard(settings.webapp_url))

    @router.message(Command("connect"))
    async def cmd_connect(message: Message, command: CommandObject) -> None:
        if not message.from_user or not _is_user_allowed(message.from_user.id):
            return
        target = (command.args or "").strip()
        if not target:
            await message.answer("Использование: <code>/connect @username</code> или <code>/connect -1001234567890</code>")
            return
        try:
            chat = await message.bot.get_chat(int(target) if target.lstrip("-").isdigit() else target)
            title, username = await publisher.verify_channel_access(message.from_user.id, chat.id)
            await db.upsert_channel(message.from_user.id, chat.id, title, username)
        except AppError as exc:
            await message.answer(f"Не удалось подключить канал: {exc.message}")
            return
        except Exception as exc:
            logger.warning("Ошибка /connect (%s): %s", target, exc)
            await message.answer("Не удалось найти канал. Проверьте @username и права бота.")
            return
        await message.answer(
            f"Канал <b>{title}</b> подключён. Теперь можно публиковать в него прямо из Mini App.",
            reply_markup=_open_studio_keyboard(settings.webapp_url),
        )

    @router.message(F.forward_origin.type == "channel")
    async def on_forwarded_channel_post(message: Message) -> None:
        if not message.from_user or not _is_user_allowed(message.from_user.id):
            return
        origin = message.forward_origin
        channel_chat = getattr(origin, "chat", None)
        if channel_chat is None:
            return
        try:
            title, username = await publisher.verify_channel_access(message.from_user.id, channel_chat.id)
            await db.upsert_channel(message.from_user.id, channel_chat.id, title, username)
        except AppError as exc:
            await message.answer(f"Не удалось подключить канал: {exc.message}")
            return
        await message.answer(
            f"Канал <b>{title}</b> успешно привязан к вашему аккаунту.",
            reply_markup=_open_studio_keyboard(settings.webapp_url),
        )

    @router.message(Command("help"))
    async def cmd_help(message: Message) -> None:
        if not message.from_user or not _is_user_allowed(message.from_user.id):
            return
        await message.answer(
            "<b>Команды:</b>\n"
            "/start — открыть редактор\n"
            "/new — создать новую статью\n"
            "/channels — список подключённых каналов\n"
            "/connect @channel — подключить канал\n"
            "/addemoji ссылка — добавить пак кастомных эмодзи\n"
            "/emojis — список паков эмодзи\n"
            "/delemoji имя — удалить пак эмодзи\n\n"
            "Отправьте боту фото, видео, аудио или файл, чтобы сохранить его в медиатеку и вставить в статью."
        )

    @router.message(F.photo & (F.chat.type == "private"))
    async def on_photo(message: Message) -> None:
        if not message.from_user or not _is_user_allowed(message.from_user.id) or not message.photo:
            return
        best = message.photo[-1]
        caption_title = (message.caption or "Фото").strip()[:80]
        asset = await db.create_media(
            user_id=message.from_user.id,
            media_kind="photo",
            title=caption_title,
            mime_type="image/jpeg",
            telegram_file_id=best.file_id,
            file_size=best.file_size or 0,
        )
        await message.answer(
            f"Фото добавлено в медиатеку: <code>{asset['id']}</code>",
            reply_markup=_open_studio_keyboard(settings.webapp_url),
        )

    @router.message(F.video & (F.chat.type == "private"))
    async def on_video(message: Message) -> None:
        if not message.from_user or not _is_user_allowed(message.from_user.id) or not message.video:
            return
        asset = await db.create_media(
            user_id=message.from_user.id,
            media_kind="video",
            title=(message.video.file_name or message.caption or "Видео")[:80],
            mime_type=message.video.mime_type or "video/mp4",
            telegram_file_id=message.video.file_id,
            file_size=message.video.file_size or 0,
        )
        await message.answer(
            f"Видео добавлено в медиатеку: <code>{asset['id']}</code>",
            reply_markup=_open_studio_keyboard(settings.webapp_url),
        )

    @router.message(F.audio & (F.chat.type == "private"))
    async def on_audio(message: Message) -> None:
        if not message.from_user or not _is_user_allowed(message.from_user.id) or not message.audio:
            return
        asset = await db.create_media(
            user_id=message.from_user.id,
            media_kind="audio",
            title=(message.audio.title or message.audio.file_name or "Аудио")[:80],
            mime_type=message.audio.mime_type or "audio/mpeg",
            telegram_file_id=message.audio.file_id,
            file_size=message.audio.file_size or 0,
        )
        await message.answer(
            f"Аудио добавлено в медиатеку: <code>{asset['id']}</code>",
            reply_markup=_open_studio_keyboard(settings.webapp_url),
        )

    @router.message(F.document & (F.chat.type == "private"))
    async def on_document(message: Message) -> None:
        if not message.from_user or not _is_user_allowed(message.from_user.id) or not message.document:
            return
        asset = await db.create_media(
            user_id=message.from_user.id,
            media_kind="document",
            title=(message.document.file_name or message.caption or "Документ")[:80],
            mime_type=message.document.mime_type or "application/octet-stream",
            telegram_file_id=message.document.file_id,
            file_size=message.document.file_size or 0,
        )
        await message.answer(
            f"Документ добавлен в медиатеку: <code>{asset['id']}</code>",
            reply_markup=_open_studio_keyboard(settings.webapp_url),
        )

    return router