"""Обработчики команд бота, интерактивных callback-виджетов, закладок читателей (/bookmarks) и медиа."""

import html
import logging
import re
from typing import Any

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo

from config import ANSWER_CALLBACK_MAX_CHARS, Settings
from database import Database
from emoji_service import EmojiService
from exceptions import AppError
from telegram_publisher import TelegramPublisher

logger = logging.getLogger(__name__)
_DEEP_BM_RE = re.compile(r"^bm_([0-9a-f]{32})$")
_DEEP_CT_RE = re.compile(r"^ct_([0-9a-f]{32})_([A-Za-z0-9_-]{1,16})$")


def _open_studio_keyboard(webapp_url: str, label: str = "Открыть редактор статей") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=label, web_app=WebAppInfo(url=webapp_url))]])


def _find_widget_block(article: dict[str, Any], widget_id: str) -> dict[str, Any] | None:
    for idx, block in enumerate(article.get("blocks", []), start=1):
        if not isinstance(block, dict):
            continue
        if block.get("type") == "widget":
            bid = str(block.get("widget_id") or f"w{idx}")
            if bid == widget_id:
                return block
    return None


def _clip_alert(text: str) -> str:
    cleaned = text.strip()
    if len(cleaned) <= ANSWER_CALLBACK_MAX_CHARS:
        return cleaned
    return cleaned[: ANSWER_CALLBACK_MAX_CHARS - 1] + "…"


def create_bot_router(
    settings: Settings, db: Database, publisher: TelegramPublisher, emoji_service: EmojiService
) -> Router:
    """Создаёт и настраивает роутер бота (редактор + публичные интерактивные виджеты читателей)."""
    router = Router(name="article_studio")

    def _is_author_allowed(user_id: int) -> bool:
        allowed = settings.allowed_user_id_set
        return not allowed or user_id in allowed

    def _can_reader_access_article(article: dict[str, Any] | None, reader_id: int) -> bool:
        if article is None:
            return False
        # Автор может тестировать в превью до публикации; остальные читатели — только опубликованные статьи
        return bool(article.get("is_published")) or int(article["user_id"]) == reader_id

    async def _handle_deep_link(message: Message, payload: str) -> bool:
        if not message.from_user:
            return False
        reader_id = message.from_user.id

        bm_match = _DEEP_BM_RE.match(payload)
        if bm_match:
            article_id = bm_match.group(1)
            article = await db.get_public_article(article_id)
            if not _can_reader_access_article(article, reader_id):
                await message.answer("Эта статья больше недоступна.")
                return True
            await db.add_bookmark(reader_id, article_id)
            try:
                await publisher.send_bookmarked_article(reader_id, article)
                await message.answer("Статья сохранена в закладки (/bookmarks).")
            except TelegramAPIError as exc:
                logger.warning("Ошибка отправки закладки по deep-link: %s", exc)
                await message.answer("Не удалось доставить статью — попробуйте позже.")
            return True

        ct_match = _DEEP_CT_RE.match(payload)
        if ct_match:
            article_id, widget_id = ct_match.group(1), ct_match.group(2)
            article = await db.get_public_article(article_id)
            widget = _find_widget_block(article, widget_id) if _can_reader_access_article(article, reader_id) else None
            if not widget or widget.get("widget_kind") != "cta":
                await message.answer("Материал по этой кнопке больше недоступен.")
                return True
            dm_text = str(widget.get("dm_text") or widget.get("reply_text") or "").strip()
            if dm_text:
                await message.answer(html.escape(dm_text))
            else:
                await message.answer("Готово!")
            return True

        return False

    @router.message(CommandStart())
    async def cmd_start(message: Message, command: CommandObject) -> None:
        if not message.from_user:
            return
        deep_arg = (command.args or "").strip()
        if deep_arg and await _handle_deep_link(message, deep_arg):
            return

        if not _is_author_allowed(message.from_user.id):
            await message.answer(
                "Этот бот сохраняет статьи из каналов и отвечает на интерактивные кнопки в постах.\n"
                "Посмотреть сохранённые материалы: /bookmarks"
            )
            return

        await message.answer(
            "<b>Articler</b> — редактор статей для Telegram\n\n"
            "Редактор лонгридов до 32 768 символов без Premium.\n"
            "Заголовки, таблицы, формулы, чек-листы, медиа и кнопки внутри текста.\n\n"
            "01 — Подключение\n"
            "Отправьте /connect @username или перешлите сюда любой пост из канала.\n\n"
            "02 — Медиатека\n"
            "Скиньте фото, видео, GIF, аудио или документ — файлы сразу появятся в редакторе.\n\n"
            "03 — Сборка\n"
            "Откройте приложение, сверстайте материал или импортируйте готовую разметку → публикуйте в канал.\n",
            reply_markup=_open_studio_keyboard(settings.webapp_url),
        )

    @router.message(Command("bookmarks"))
    async def cmd_bookmarks(message: Message) -> None:
        if not message.from_user:
            return
        items = await db.list_user_bookmarks(message.from_user.id, limit=15)
        if not items:
            await message.answer("У вас пока нет сохранённых статей. Нажмите «Сохранить в закладки» под любой статьёй канала.")
            return
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=item["title"][:60], callback_data=f"bm_open:{item['article_id']}")]
                for item in items
            ]
        )
        await message.answer("<b>Ваши сохранённые статьи:</b>", reply_markup=kb)

    @router.callback_query(F.data.startswith("bm_open:"))
    async def cb_open_bookmark(callback: CallbackQuery) -> None:
        article_id = (callback.data or "").split(":", 1)[1]
        article = await db.get_public_article(article_id)
        if not _can_reader_access_article(article, callback.from_user.id):
            await callback.answer("Эта статья была удалена автором.", show_alert=True)
            return
        try:
            await publisher.send_bookmarked_article(callback.from_user.id, article)
            await callback.answer("Отправлено в чат")
        except TelegramAPIError:
            await callback.answer("Не удалось отправить статью", show_alert=True)

    @router.callback_query(F.data.startswith(("bm:", "qz:", "ct:")))
    async def cb_interactive_widget(callback: CallbackQuery) -> None:
        raw = callback.data or ""
        parts = raw.split(":")
        kind = parts[0]
        if len(parts) < 3:
            await callback.answer("Некорректные данные кнопки")
            return

        article_id, widget_id = parts[1], parts[2]
        reader_id = callback.from_user.id
        article = await db.get_public_article(article_id)
        if not _can_reader_access_article(article, reader_id):
            await callback.answer("Эта статья больше недоступна.", show_alert=True)
            return

        widget = _find_widget_block(article, widget_id)
        if widget is None:
            await callback.answer("Кнопка устарела (автор обновил статью).", show_alert=True)
            return

        # 1. Кнопка «В закладки»
        if kind == "bm":
            await db.record_button_event(article_id=article_id, widget_id=widget_id, kind="bookmark", voter_user_id=reader_id)
            await db.add_bookmark(reader_id, article_id)
            try:
                await publisher.send_bookmarked_article(reader_id, article)
                toast_msg = str(widget.get("reply_text") or "Статья сохранена в личный чат с ботом!")
                await callback.answer(_clip_alert(toast_msg), show_alert=False)
            except (TelegramForbiddenError, TelegramBadRequest):
                me = await callback.bot.me()
                await callback.answer(url=f"https://t.me/{me.username}?start=bm_{article_id}")
            except TelegramAPIError:
                await callback.answer("Не удалось доставить статью в ЛС.", show_alert=True)
            return

        # 2. Мини-квиз / Опрос внутри статьи
        if kind == "qz":
            if len(parts) != 4 or not parts[3].isdigit():
                await callback.answer("Некорректный вариант")
                return
            opt_idx = int(parts[3])
            options = widget.get("options", [])
            if not isinstance(options, list) or opt_idx < 0 or opt_idx >= len(options):
                await callback.answer("Вариант больше не актуален.", show_alert=True)
                return

            vote_counts = await db.record_quiz_vote(
                article_id=article_id, widget_id=widget_id, voter_user_id=reader_id, option_index=opt_idx
            )
            total_votes = sum(vote_counts.values())
            opt_votes = vote_counts.get(opt_idx, 0)
            pct = round((opt_votes / total_votes) * 100) if total_votes > 0 else 0

            chosen = options[opt_idx]
            opt_text = str(chosen.get("text") if isinstance(chosen, dict) else chosen).strip()
            opt_reply = str(chosen.get("reply_text") if isinstance(chosen, dict) else "").strip()
            stats_line = f"«{opt_text}» — {pct}% ({opt_votes} из {total_votes})"
            full_alert = f"{opt_reply}\n\n{stats_line}" if opt_reply else f"Голос учтён!\n{stats_line}"
            await callback.answer(_clip_alert(full_alert), show_alert=True)
            return

        # 3. Лид-кнопка / Счётчик / Выдача материала
        if kind == "ct":
            total_clicks = await db.record_button_event(
                article_id=article_id, widget_id=widget_id, kind="cta", voter_user_id=reader_id
            )
            dm_text = str(widget.get("dm_text") or "").strip()
            reply_text = str(widget.get("reply_text") or "").strip()
            if dm_text:
                try:
                    await callback.bot.send_message(chat_id=reader_id, text=html.escape(dm_text))
                    await callback.answer(_clip_alert(reply_text or "Отправлено вам в личный чат!"), show_alert=False)
                except (TelegramForbiddenError, TelegramBadRequest):
                    me = await callback.bot.me()
                    await callback.answer(url=f"https://t.me/{me.username}?start=ct_{article_id}_{widget_id}")
                except TelegramAPIError:
                    await callback.answer("Не удалось отправить сообщение в ЛС.", show_alert=True)
                return

            default_msg = f"Готово! Всего нажатий: {total_clicks}"
            await callback.answer(_clip_alert(reply_text or default_msg), show_alert=True)

    @router.callback_query()
    async def cb_fallback(callback: CallbackQuery) -> None:
        await callback.answer("Принято")

    @router.message(Command("new"))
    async def cmd_new(message: Message) -> None:
        if message.from_user and _is_author_allowed(message.from_user.id):
            await message.answer("Создайте новую статью в Mini App:", reply_markup=_open_studio_keyboard(settings.webapp_url, "Новая статья"))

    @router.message(Command("addemoji"))
    async def cmd_add_emoji(message: Message, command: CommandObject) -> None:
        if not message.from_user or not _is_author_allowed(message.from_user.id):
            return
        raw_arg = (command.args or "").strip()
        if not raw_arg:
            await message.answer("Отправьте ссылку на набор кастомных эмодзи:\n<code>/addemoji https://t.me/addemoji/имя_пака</code>")
            return
        try:
            pack = await emoji_service.add_pack(message.from_user.id, raw_arg)
        except AppError as exc:
            await message.answer(exc.message)
            return
        await message.answer(
            f"Пак <b>{pack['title']}</b> добавлен ({pack['count']} эмодзи).\nОткройте редактор и нажмите кнопку «Эмодзи».",
            reply_markup=_open_studio_keyboard(settings.webapp_url),
        )

    @router.message(Command("emojis"))
    async def cmd_emojis(message: Message) -> None:
        if not message.from_user or not _is_author_allowed(message.from_user.id):
            return
        packs = await emoji_service.list_packs(message.from_user.id)
        if not packs:
            await message.answer("Паки кастомных эмодзи пока не добавлены.\n\n<code>/addemoji https://t.me/addemoji/имя_пака</code>")
            return
        lines = ["<b>Подключённые паки эмодзи:</b>"] + [f"• {p['title']} — <code>{p['short_name']}</code> ({len(p['items'])} шт.)" for p in packs]
        lines.append("\nУдалить пак: <code>/delemoji имя_пака</code>")
        await message.answer("\n".join(lines), reply_markup=_open_studio_keyboard(settings.webapp_url))

    @router.message(Command("delemoji"))
    async def cmd_del_emoji(message: Message, command: CommandObject) -> None:
        if not message.from_user or not _is_author_allowed(message.from_user.id):
            return
        raw_arg = (command.args or "").strip()
        if not raw_arg:
            await message.answer("Использование: <code>/delemoji имя_пака</code>")
            return
        try:
            removed = await emoji_service.delete_pack(message.from_user.id, raw_arg)
        except AppError as exc:
            await message.answer(exc.message)
            return
        await message.answer(f"Пак <code>{removed}</code> удалён.")

    @router.message(Command("channels"))
    async def cmd_channels(message: Message) -> None:
        if not message.from_user or not _is_author_allowed(message.from_user.id):
            return
        channels = await db.list_channels(message.from_user.id)
        if not channels:
            await message.answer("Каналы пока не подключены.\n\nДобавьте бота администратором и отправьте:\n<code>/connect @your_channel</code>\nили перешлите пост из канала.")
            return
        lines = ["<b>Подключённые каналы:</b>"] + [f"• {c['title']}{' (@' + c['username'] + ')' if c['username'] else ''} — <code>{c['chat_id']}</code>" for c in channels]
        await message.answer("\n".join(lines), reply_markup=_open_studio_keyboard(settings.webapp_url))

    @router.message(Command("connect"))
    async def cmd_connect(message: Message, command: CommandObject) -> None:
        if not message.from_user or not _is_author_allowed(message.from_user.id):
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
        await message.answer(f"Канал <b>{title}</b> подключён.", reply_markup=_open_studio_keyboard(settings.webapp_url))

    @router.message(F.forward_origin.type == "channel")
    async def on_forwarded_channel_post(message: Message) -> None:
        if not message.from_user or not _is_author_allowed(message.from_user.id):
            return
        channel_chat = getattr(message.forward_origin, "chat", None)
        if channel_chat is None:
            return
        try:
            title, username = await publisher.verify_channel_access(message.from_user.id, channel_chat.id)
            await db.upsert_channel(message.from_user.id, channel_chat.id, title, username)
        except AppError as exc:
            await message.answer(f"Не удалось подключить канал: {exc.message}")
            return
        await message.answer(f"Канал <b>{title}</b> успешно привязан.", reply_markup=_open_studio_keyboard(settings.webapp_url))

    @router.message(Command("help"))
    async def cmd_help(message: Message) -> None:
        if not message.from_user:
            return
        if not _is_author_allowed(message.from_user.id):
            await message.answer("Команды читателя:\n/bookmarks — ваши сохранённые статьи")
            return
        await message.answer(
            "<b>Команды:</b>\n"
            "/start — открыть редактор\n"
            "/new — создать новую статью\n"
            "/bookmarks — ваши сохранённые статьи\n"
            "/channels — список подключённых каналов\n"
            "/connect @channel — подключить канал\n"
            "/addemoji ссылка — добавить пак кастомных эмодзи\n"
            "/emojis — список паков эмодзи\n"
            "/delemoji имя — удалить пак эмодзи\n\n"
            "Отправьте фото, видео, GIF, аудио или документ, чтобы сохранить файл в медиатеку."
        )

    @router.message(F.photo & (F.chat.type == "private"))
    async def on_photo(message: Message) -> None:
        if not message.from_user or not _is_author_allowed(message.from_user.id) or not message.photo:
            return
        best = message.photo[-1]
        asset = await db.create_media(user_id=message.from_user.id, media_kind="photo", title=(message.caption or "Фото").strip()[:80], mime_type="image/jpeg", telegram_file_id=best.file_id, file_size=best.file_size or 0)
        await message.answer(f"Фото добавлено в медиатеку: <code>{asset['id']}</code>", reply_markup=_open_studio_keyboard(settings.webapp_url))

    @router.message(F.animation & (F.chat.type == "private"))
    async def on_animation(message: Message) -> None:
        if not message.from_user or not _is_author_allowed(message.from_user.id) or not message.animation:
            return
        asset = await db.create_media(user_id=message.from_user.id, media_kind="animation", title=(message.animation.file_name or message.caption or "GIF-анимация")[:80], mime_type=message.animation.mime_type or "video/mp4", telegram_file_id=message.animation.file_id, file_size=message.animation.file_size or 0)
        await message.answer(f"GIF добавлен в медиатеку: <code>{asset['id']}</code>", reply_markup=_open_studio_keyboard(settings.webapp_url))

    @router.message(F.video & (F.chat.type == "private"))
    async def on_video(message: Message) -> None:
        if not message.from_user or not _is_author_allowed(message.from_user.id) or not message.video:
            return
        asset = await db.create_media(user_id=message.from_user.id, media_kind="video", title=(message.video.file_name or message.caption or "Видео")[:80], mime_type=message.video.mime_type or "video/mp4", telegram_file_id=message.video.file_id, file_size=message.video.file_size or 0)
        await message.answer(f"Видео добавлено в медиатеку: <code>{asset['id']}</code>", reply_markup=_open_studio_keyboard(settings.webapp_url))

    @router.message(F.audio & (F.chat.type == "private"))
    async def on_audio(message: Message) -> None:
        if not message.from_user or not _is_author_allowed(message.from_user.id) or not message.audio:
            return
        asset = await db.create_media(user_id=message.from_user.id, media_kind="audio", title=(message.audio.title or message.audio.file_name or "Аудио")[:80], mime_type=message.audio.mime_type or "audio/mpeg", telegram_file_id=message.audio.file_id, file_size=message.audio.file_size or 0)
        await message.answer(f"Аудио добавлено в медиатеку: <code>{asset['id']}</code>", reply_markup=_open_studio_keyboard(settings.webapp_url))

    @router.message(F.document & (F.chat.type == "private"))
    async def on_document(message: Message) -> None:
        if not message.from_user or not _is_author_allowed(message.from_user.id) or not message.document:
            return
        asset = await db.create_media(user_id=message.from_user.id, media_kind="document", title=(message.document.file_name or message.caption or "Документ")[:80], mime_type=message.document.mime_type or "application/octet-stream", telegram_file_id=message.document.file_id, file_size=message.document.file_size or 0)
        await message.answer(f"Документ добавлен в медиатеку: <code>{asset['id']}</code>", reply_markup=_open_studio_keyboard(settings.webapp_url))

    return router