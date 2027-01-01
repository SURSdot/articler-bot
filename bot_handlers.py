"""Обработчики команд бота, нативного Rich-FAQ, инвайтов в команду, ревью, виджетов и чат-импорта."""

import html
import io
import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputRichMessage,
    Message,
    WebAppInfo,
)

from chat_ingest import (
    decode_uploaded_text,
    extract_article_from_url,
    extract_import_url_and_title,
    transcribe_and_structure_voice,
)
from config import (
    ANSWER_CALLBACK_MAX_CHARS,
    MARKUP_IMPORT_EXTENSIONS,
    MARKUP_IMPORT_MAX_BYTES,
    MARKUP_IMPORT_MIME_MAP,
    VOICE_DEFAULT_MIME_TYPE,
    VOICE_MAX_BYTES,
    Settings,
)
from database import Database
from emoji_service import EmojiService
from exceptions import AppError, ValidationError
from faq_service import (
    build_faq_answer_keyboard,
    build_faq_category_keyboard,
    build_faq_home_keyboard,
    build_faq_search_keyboard,
    get_category,
    get_question,
    get_visible_categories,
    render_faq_answer_rich_html,
    render_faq_answer_text,
    render_faq_category_rich_html,
    render_faq_category_text,
    render_faq_full_rich_html,
    render_faq_home_rich_html,
    render_faq_home_text,
    render_faq_search_rich_html,
    render_faq_search_text,
    search_faq,
)
from importer import ImportResult, parse_markup_to_blocks
from telegram_publisher import TelegramPublisher

logger = logging.getLogger(__name__)
_DEEP_BM_RE = re.compile(r"^bm_([0-9a-f]{32})$")
_DEEP_CT_RE = re.compile(r"^ct_([0-9a-f]{32})_([A-Za-z0-9_-]{1,16})$")
_DEEP_TEAM_RE = re.compile(r"^team_([A-Za-z0-9_-]{12,64})$")
_ADDEMOJI_HINT_RE = re.compile(r"^(?:https?://)?(?:www\.)?t\.me/addemoji/[A-Za-z0-9_]+", re.IGNORECASE)
_TG_HOSTS = frozenset({"t.me", "www.t.me", "telegram.me", "www.telegram.me"})
_RAW_FILE_PREFIXES = ("/file", "/media")
_TRANSCRIBE_PREFIXES = ("/transcribe", "#transcribe")
_DEFAULT_ARTICLE_SETTINGS: dict[str, bool] = {"is_rtl": False, "skip_entity_detection": False}
_ROLE_LABELS = {"owner": "владелец", "editor": "редактор", "author": "автор"}


def _open_studio_keyboard(
    webapp_url: str,
    label: str = "Открыть редактор статей",
    *,
    article_id: str | None = None,
    include_faq_btn: bool = False,
) -> InlineKeyboardMarkup:
    target_url = f"{webapp_url}/?open={article_id}" if article_id else webapp_url
    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text=label, web_app=WebAppInfo(url=target_url))]
    ]
    if include_faq_btn:
        rows.append([InlineKeyboardButton(text="Частые вопросы (FAQ)", callback_data="fq:open")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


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


def _strip_command_prefix(caption: str, prefixes: tuple[str, ...]) -> tuple[bool, str]:
    stripped = caption.strip()
    lower = stripped.lower()
    for prefix in prefixes:
        if lower == prefix:
            return True, ""
        if lower.startswith(f"{prefix} ") or lower.startswith(f"{prefix}\n"):
            return True, stripped[len(prefix):].strip()
    return False, stripped


async def _download_telegram_file(bot: Bot, file_id: str, *, max_bytes: int) -> bytes:
    try:
        tg_file = await bot.get_file(file_id)
        if not tg_file.file_path:
            raise ValidationError("Telegram не вернул путь к файлу")
        if tg_file.file_size and tg_file.file_size > max_bytes:
            raise ValidationError(f"Файл превышает допустимый размер ({max_bytes // (1024 * 1024)} МБ)")
        buffer = io.BytesIO()
        await bot.download_file(tg_file.file_path, destination=buffer)
        data = buffer.getvalue()
    except TelegramBadRequest as exc:
        if "file is too big" in exc.message.lower():
            raise ValidationError("Файл слишком большой для скачивания через Bot API (лимит Telegram — 20 МБ)") from exc
        raise ValidationError(f"Не удалось скачать файл из Telegram: {exc.message}") from exc
    except TelegramAPIError as exc:
        raise ValidationError(f"Ошибка загрузки файла из Telegram: {exc.message}") from exc

    if not data:
        raise ValidationError("Скачанный файл пуст")
    if len(data) > max_bytes:
        raise ValidationError(f"Файл превышает допустимый размер ({max_bytes // (1024 * 1024)} МБ)")
    return data


async def _reply_or_edit(
    target_msg: Message,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
    edit: bool = False,
) -> None:
    if edit:
        try:
            await target_msg.edit_text(text, reply_markup=reply_markup)
            return
        except TelegramBadRequest as exc:
            if "message is not modified" in exc.message.lower():
                return
        except TelegramAPIError:
            pass
    await target_msg.answer(text, reply_markup=reply_markup)


async def _send_or_edit_rich_faq(
    bot: Bot,
    *,
    chat_id: int,
    rich_html: str,
    fallback_text: str,
    fallback_kb: InlineKeyboardMarkup,
    edit_message_id: int | None = None,
) -> None:
    """Отправляет или редактирует FAQ как нативную статью sendRichMessage с откатом на обычный HTML."""
    rich_msg = InputRichMessage(html=rich_html)
    if edit_message_id is not None:
        try:
            await bot.edit_message_text(chat_id=chat_id, message_id=edit_message_id, rich_message=rich_msg)
            return
        except TelegramBadRequest as exc:
            if "message is not modified" in exc.message.lower():
                return
            logger.warning("edit_message_text(rich_message) для FAQ не сработал: %s", exc)
        except TelegramAPIError as exc:
            logger.warning("Ошибка редактирования Rich-FAQ: %s", exc)
        # Если старое сообщение нельзя отредактировать как rich — пробуем отправить новое rich-сообщение
    try:
        await bot.send_rich_message(chat_id=chat_id, rich_message=rich_msg, disable_notification=True)
        return
    except TelegramAPIError as exc:
        logger.warning("send_rich_message для FAQ не сработал, fallback на HTML: %s", exc)

    if edit_message_id is not None:
        try:
            await bot.edit_message_text(
                chat_id=chat_id,
                message_id=edit_message_id,
                text=fallback_text,
                reply_markup=fallback_kb,
            )
            return
        except TelegramAPIError:
            pass
    await bot.send_message(chat_id=chat_id, text=fallback_text, reply_markup=fallback_kb)


def _format_imported_message(article: dict[str, Any], result: ImportResult, source_label: str) -> str:
    lines = [
        f"<b>{html.escape(source_label)}</b>",
        f"Черновик: <b>{html.escape(str(article['title']))}</b>",
        f"Блоков: {len(result.blocks)} · Формат: <code>{html.escape(result.detected_format)}</code>",
    ]
    if result.warnings:
        lines.append("")
        for warn in result.warnings[:3]:
            lines.append(f"• {html.escape(warn)}")
    return "\n".join(lines)


def _resolve_markup_format(filename: str, mime_type: str) -> str | None:
    ext = Path(filename).suffix.lower()
    if ext in {".html", ".htm"}:
        return "html"
    if ext in {".md", ".markdown"}:
        return "markdown"
    if ext == ".txt":
        return "auto"
    if not ext:
        return MARKUP_IMPORT_MIME_MAP.get(mime_type.lower())
    return None


def create_bot_router(
    settings: Settings, db: Database, publisher: TelegramPublisher, emoji_service: EmojiService
) -> Router:
    """Создаёт и настраивает роутер бота (редактор, нативный FAQ, команды, ревью, чат-импорт и виджеты)."""
    router = Router(name="article_studio")
    webapp_host = (urlparse(settings.webapp_url).hostname or "").lower()
    blocked_fetch_hosts = frozenset({webapp_host}) if webapp_host else frozenset()

    async def _is_author_allowed(user_id: int) -> bool:
        allowed = settings.allowed_user_id_set
        if not allowed or user_id in allowed:
            return True
        return await db.is_any_team_member(user_id)

    def _can_reader_access_article(article: dict[str, Any] | None, reader_id: int) -> bool:
        if article is None:
            return False
        return bool(article.get("is_published")) or int(article["user_id"]) == reader_id

    async def _handle_deep_link(message: Message, payload: str) -> bool:
        if not message.from_user:
            return False
        reader_id = message.from_user.id

        team_match = _DEEP_TEAM_RE.match(payload)
        if team_match:
            token = team_match.group(1)
            try:
                joined = await db.accept_team_invite(
                    token,
                    reader_id,
                    first_name=message.from_user.first_name or "",
                    username=message.from_user.username or "",
                )
            except AppError as exc:
                await message.answer(html.escape(exc.message))
                return True
            role_label = _ROLE_LABELS.get(joined["role"], joined["role"])
            prefix = "Вы уже состоите в команде" if joined["already_member"] else "Вы присоединились к команде"
            await message.answer(
                f"{prefix} <b>{html.escape(joined['team_title'])}</b>.\n"
                f"Ваша роль: <b>{html.escape(role_label)}</b>.",
                reply_markup=_open_studio_keyboard(settings.webapp_url, "Открыть Articler", include_faq_btn=True),
            )
            return True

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
            await message.answer(html.escape(dm_text) if dm_text else "Готово!")
            return True

        return False

    async def _import_voice_or_audio(
        message: Message,
        *,
        file_id: str,
        file_size: int | None,
        filename: str,
        mime_type: str,
        custom_title: str = "",
    ) -> None:
        if not message.from_user:
            return
        if not settings.transcription_api_key:
            await message.answer(
                "Голосовой импорт ещё не настроен.\n"
                "Добавьте <code>TRANSCRIPTION_API_KEY</code> (и при необходимости "
                "<code>TRANSCRIPTION_API_BASE</code>, <code>TRANSCRIPTION_MODEL</code>, <code>STRUCTURE_MODEL</code>) "
                "в переменные окружения."
            )
            return
        if file_size and file_size > VOICE_MAX_BYTES:
            await message.answer(f"Запись превышает лимит {VOICE_MAX_BYTES // (1024 * 1024)} МБ.")
            return

        status_msg = await message.answer("Расшифровываю запись и собираю блоки статьи…")
        try:
            audio_bytes = await _download_telegram_file(message.bot, file_id, max_bytes=VOICE_MAX_BYTES)
            result = await transcribe_and_structure_voice(
                audio_bytes=audio_bytes,
                filename=filename,
                mime_type=mime_type,
                settings=settings,
            )
            title = (custom_title or result.suggested_title or "Голосовая заметка")[:160]
            article = await db.create_article(message.from_user.id, title, result.blocks, _DEFAULT_ARTICLE_SETTINGS)
            await _reply_or_edit(
                status_msg,
                _format_imported_message(article, result, "Голосовая заметка превращена в статью"),
                reply_markup=_open_studio_keyboard(
                    settings.webapp_url,
                    "Править в Articler",
                    article_id=article["id"],
                ),
                edit=True,
            )
        except AppError as exc:
            await _reply_or_edit(status_msg, html.escape(exc.message), edit=True)
        except Exception as exc:
            logger.exception("Неожиданная ошибка голосового импорта: %s", exc)
            await _reply_or_edit(status_msg, "Не удалось расшифровать запись — попробуйте позже.", edit=True)

    @router.message(F.write_access_allowed & (F.chat.type == "private"))
    async def on_write_access_allowed(message: Message) -> None:
        if not message.from_user:
            return
        if await _is_author_allowed(message.from_user.id):
            await message.answer(
                "Доступ на сообщения открыт! Вы можете открывать редактор и получать уведомления по статьям.",
                reply_markup=_open_studio_keyboard(settings.webapp_url, include_faq_btn=True),
            )
        else:
            await message.answer(
                "Доступ к сообщениям открыт! Чтобы получить роль в редакторской команде, "
                "перейдите по персональной ссылке-приглашению от владельца команды."
            )

    @router.message(CommandStart())
    async def cmd_start(message: Message, command: CommandObject) -> None:
        if not message.from_user:
            return
        deep_arg = (command.args or "").strip()
        if deep_arg and await _handle_deep_link(message, deep_arg):
            return

        if not await _is_author_allowed(message.from_user.id):
            await message.answer(
                "Этот бот сохраняет статьи из каналов и отвечает на интерактивные кнопки в постах.\n"
                "Сохранённые материалы: /bookmarks\n"
                "Частые вопросы: /faq",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[[InlineKeyboardButton(text="Частые вопросы (FAQ)", callback_data="fq:open")]]
                ),
            )
            return

        await message.answer(
            "<b>Articler</b> — редактор статей для Telegram\n\n"
            "Редактор лонгридов до 32 768 символов без Premium.\n"
            "Заголовки, таблицы, формулы, чек-листы, медиа и кнопки внутри текста.\n\n"
            "01 — Подключение\n"
            "Отправьте /connect @username или перешлите сюда любой пост из канала.\n\n"
            "02 — Быстрый импорт\n"
            "Пришлите файл (.md, .html, .txt), ссылку на статью (Telegraph, Habr, блоги) "
            "или голосовое сообщение — бот соберёт черновик.\n\n"
            "03 — Медиатека\n"
            "Скиньте фото, видео, GIF, аудио или бинарный документ — файлы появятся в редакторе.",
            reply_markup=_open_studio_keyboard(settings.webapp_url, include_faq_btn=True),
        )

    @router.message(Command("faq"))
    async def cmd_faq(message: Message, command: CommandObject) -> None:
        if not message.from_user:
            return
        is_author = await _is_author_allowed(message.from_user.id)
        allow_webapp = is_author and message.chat.type == "private"
        query = (command.args or "").strip()
        if query:
            matches = search_faq(query, include_author=is_author)
            if len(matches) == 1:
                cat, item = matches[0]
                await _send_or_edit_rich_faq(
                    message.bot,
                    chat_id=message.chat.id,
                    rich_html=render_faq_answer_rich_html(cat, item, webapp_url=settings.webapp_url, include_studio_btn=allow_webapp),
                    fallback_text=render_faq_answer_text(cat, item),
                    fallback_kb=build_faq_answer_keyboard(cat, settings.webapp_url, include_studio_btn=allow_webapp),
                )
                return
            await _send_or_edit_rich_faq(
                message.bot,
                chat_id=message.chat.id,
                rich_html=render_faq_search_rich_html(query, matches, webapp_url=settings.webapp_url, include_studio_btn=allow_webapp),
                fallback_text=render_faq_search_text(query, matches),
                fallback_kb=build_faq_search_keyboard(matches),
            )
            return

        categories = get_visible_categories(include_author=is_author)
        await _send_or_edit_rich_faq(
            message.bot,
            chat_id=message.chat.id,
            rich_html=render_faq_home_rich_html(include_author=is_author, webapp_url=settings.webapp_url, include_studio_btn=allow_webapp),
            fallback_text=render_faq_home_text(include_author=is_author),
            fallback_kb=build_faq_home_keyboard(categories, settings.webapp_url, include_studio_btn=allow_webapp),
        )

    @router.callback_query(F.data.startswith("fq:"))
    async def cb_faq_navigation(callback: CallbackQuery) -> None:
        if not callback.message:
            await callback.answer()
            return
        parts = (callback.data or "").split(":")
        is_author = await _is_author_allowed(callback.from_user.id)
        allow_webapp = is_author and callback.message.chat.type == "private"
        categories = get_visible_categories(include_author=is_author)
        target = parts[1] if len(parts) >= 2 else "home"

        # fq:open вызывается с обычных сообщений (/start, /help) — всегда отправляем свежую нативную статью
        edit_id: int | None = None if target == "open" else callback.message.message_id

        if target in {"home", "open"}:
            rich_html = render_faq_home_rich_html(include_author=is_author, webapp_url=settings.webapp_url, include_studio_btn=allow_webapp)
            fb_text = render_faq_home_text(include_author=is_author)
            fb_kb = build_faq_home_keyboard(categories, settings.webapp_url, include_studio_btn=allow_webapp)
        elif target == "all":
            rich_html = render_faq_full_rich_html(include_author=is_author, webapp_url=settings.webapp_url, include_studio_btn=allow_webapp)
            fb_text = render_faq_home_text(include_author=is_author)
            fb_kb = build_faq_home_keyboard(categories, settings.webapp_url, include_studio_btn=allow_webapp)
        elif target == "cat" and len(parts) == 3:
            category = get_category(parts[2], include_author=is_author)
            if category is None:
                await callback.answer("Раздел не найден", show_alert=True)
                return
            rich_html = render_faq_category_rich_html(category, all_categories=categories, webapp_url=settings.webapp_url, include_studio_btn=allow_webapp)
            fb_text = render_faq_category_text(category)
            fb_kb = build_faq_category_keyboard(category)
        elif target == "q" and len(parts) == 4:
            found = get_question(parts[2], parts[3], include_author=is_author)
            if found is None:
                await callback.answer("Ответ не найден", show_alert=True)
                return
            category, item = found
            rich_html = render_faq_answer_rich_html(category, item, webapp_url=settings.webapp_url, include_studio_btn=allow_webapp)
            fb_text = render_faq_answer_text(category, item)
            fb_kb = build_faq_answer_keyboard(category, settings.webapp_url, include_studio_btn=allow_webapp)
        else:
            await callback.answer("Некорректный раздел")
            return

        await _send_or_edit_rich_faq(
            callback.bot,
            chat_id=callback.message.chat.id,
            rich_html=rich_html,
            fallback_text=fb_text,
            fallback_kb=fb_kb,
            edit_message_id=edit_id,
        )
        await callback.answer()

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

    @router.callback_query(F.data.startswith("rv:"))
    async def cb_review_action(callback: CallbackQuery) -> None:
        parts = (callback.data or "").split(":")
        if len(parts) != 3:
            await callback.answer("Некорректная команда")
            return
        _, action, article_id = parts
        actor_id = callback.from_user.id
        try:
            article = await db.get_article(article_id, actor_id)
        except AppError:
            await callback.answer("Статья недоступна или удалена.", show_alert=True)
            return

        if article["team_id"] and article["my_role"] not in {"owner", "editor"}:
            await callback.answer("Только редактор или владелец может выносить решение.", show_alert=True)
            return

        reviewer_name = (
            f"{callback.from_user.first_name or ''} {callback.from_user.last_name or ''}".strip()
            or (f"@{callback.from_user.username}" if callback.from_user.username else f"User {actor_id}")
        )
        if action == "ok":
            await db.update_article_review(article_id, review_status="approved", keep_assigned=True)
            status_text = "✓ Статья одобрена к публикации."
            notify_text = f"<b>Статья одобрена к публикации:</b> {html.escape(article['title'])}\nПроверил: {html.escape(reviewer_name)}"
        elif action == "fix":
            await db.update_article_review(article_id, review_status="changes_requested", keep_assigned=True)
            status_text = "↩ Статья возвращена на доработку."
            notify_text = f"<b>Нужны правки:</b> {html.escape(article['title'])}\nРедактор: {html.escape(reviewer_name)}\n\nОставьте детали в комментариях внутри редактора."
        else:
            await callback.answer("Неизвестное действие")
            return

        if int(article["user_id"]) != actor_id:
            await publisher.notify_user(
                int(article["user_id"]),
                notify_text,
                reply_markup=_open_studio_keyboard(settings.webapp_url, "Открыть в Articler", article_id=article_id),
            )
        if callback.message:
            await _reply_or_edit(
                callback.message,
                f"<b>{html.escape(article['title'])}</b>\n{status_text}",
                reply_markup=_open_studio_keyboard(settings.webapp_url, "Открыть в Articler", article_id=article_id),
                edit=True,
            )
        await callback.answer(status_text)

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
        if message.from_user and await _is_author_allowed(message.from_user.id):
            await message.answer("Создайте новую статью в Mini App:", reply_markup=_open_studio_keyboard(settings.webapp_url, "Новая статья"))

    @router.message(Command("addemoji"))
    async def cmd_add_emoji(message: Message, command: CommandObject) -> None:
        if not message.from_user or not await _is_author_allowed(message.from_user.id):
            return
        raw_arg = (command.args or "").strip()
        if not raw_arg:
            await message.answer("Отправьте ссылку на набор кастомных эмодзи:\n<code>/addemoji https://t.me/addemoji/имя_пака</code>")
            return
        try:
            pack = await emoji_service.add_pack(message.from_user.id, raw_arg)
        except AppError as exc:
            await message.answer(html.escape(exc.message))
            return
        await message.answer(
            f"Пак <b>{html.escape(str(pack['title']))}</b> добавлен ({pack['count']} эмодзи).\n"
            "Откройте редактор и нажмите кнопку «Эмодзи».",
            reply_markup=_open_studio_keyboard(settings.webapp_url),
        )

    @router.message(Command("emojis"))
    async def cmd_emojis(message: Message) -> None:
        if not message.from_user or not await _is_author_allowed(message.from_user.id):
            return
        packs = await emoji_service.list_packs(message.from_user.id)
        if not packs:
            await message.answer("Паки кастомных эмодзи пока не добавлены.\n\n<code>/addemoji https://t.me/addemoji/имя_пака</code>")
            return
        lines = ["<b>Подключённые паки эмодзи:</b>"] + [
            f"• {html.escape(str(p['title']))} — <code>{html.escape(str(p['short_name']))}</code> ({len(p['items'])} шт.)"
            for p in packs
        ]
        lines.append("\nУдалить пак: <code>/delemoji имя_пака</code>")
        await message.answer("\n".join(lines), reply_markup=_open_studio_keyboard(settings.webapp_url))

    @router.message(Command("delemoji"))
    async def cmd_del_emoji(message: Message, command: CommandObject) -> None:
        if not message.from_user or not await _is_author_allowed(message.from_user.id):
            return
        raw_arg = (command.args or "").strip()
        if not raw_arg:
            await message.answer("Использование: <code>/delemoji имя_пака</code>")
            return
        try:
            removed = await emoji_service.delete_pack(message.from_user.id, raw_arg)
        except AppError as exc:
            await message.answer(html.escape(exc.message))
            return
        await message.answer(f"Пак <code>{html.escape(removed)}</code> удалён.")

    @router.message(Command("channels"))
    async def cmd_channels(message: Message) -> None:
        if not message.from_user or not await _is_author_allowed(message.from_user.id):
            return
        channels = await db.list_channels(message.from_user.id)
        if not channels:
            await message.answer("Каналы пока не подключены.\n\nДобавьте бота администратором и отправьте:\n<code>/connect @your_channel</code>\nили перешлите пост из канала.")
            return
        lines = ["<b>Подключённые каналы:</b>"] + [
            f"• {html.escape(str(c['title']))}{' (@' + html.escape(str(c['username'])) + ')' if c['username'] else ''} — <code>{c['chat_id']}</code>"
            for c in channels
        ]
        await message.answer("\n".join(lines), reply_markup=_open_studio_keyboard(settings.webapp_url))

    @router.message(Command("connect"))
    async def cmd_connect(message: Message, command: CommandObject) -> None:
        if not message.from_user or not await _is_author_allowed(message.from_user.id):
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
            await message.answer(f"Не удалось подключить канал: {html.escape(exc.message)}")
            return
        except Exception as exc:
            logger.warning("Ошибка /connect (%s): %s", target, exc)
            await message.answer("Не удалось найти канал. Проверьте @username и права бота.")
            return
        await message.answer(f"Канал <b>{html.escape(title)}</b> подключён.", reply_markup=_open_studio_keyboard(settings.webapp_url))

    @router.message(F.forward_origin.type == "channel")
    async def on_forwarded_channel_post(message: Message) -> None:
        if not message.from_user or not await _is_author_allowed(message.from_user.id):
            return
        channel_chat = getattr(message.forward_origin, "chat", None)
        if channel_chat is None:
            return
        try:
            title, username = await publisher.verify_channel_access(message.from_user.id, channel_chat.id)
            await db.upsert_channel(message.from_user.id, channel_chat.id, title, username)
        except AppError as exc:
            await message.answer(f"Не удалось подключить канал: {html.escape(exc.message)}")
            return
        await message.answer(f"Канал <b>{html.escape(title)}</b> успешно привязан.", reply_markup=_open_studio_keyboard(settings.webapp_url))

    @router.message(Command("help"))
    async def cmd_help(message: Message) -> None:
        if not message.from_user:
            return
        if not await _is_author_allowed(message.from_user.id):
            await message.answer(
                "Команды читателя:\n"
                "/bookmarks — ваши сохранённые статьи\n"
                "/faq — частые вопросы",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[[InlineKeyboardButton(text="Открыть FAQ", callback_data="fq:open")]]
                ),
            )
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
            "/delemoji имя — удалить пак эмодзи\n"
            "/faq — нативная справка со спойлерами и кнопками (поиск: <code>/faq квиз</code>)\n\n"
            "<b>Импорт прямо в чат:</b>\n"
            "• Отправьте файл <code>.md</code>, <code>.html</code> или <code>.txt</code> — создастся черновик "
            "(подпись <code>/file</code> сохранит файл в медиатеку).\n"
            "• Пришлите ссылку на статью (Telegraph, Habr, блоги) — бот извлечёт текст и структуру.\n"
            "• Отправьте голосовое сообщение (или аудио с подписью <code>/transcribe</code>) — бот расшифрует его в блоки.\n"
            "• Фото, видео, GIF, аудио и прочие документы сохраняются в медиатеку.",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[InlineKeyboardButton(text="Открыть FAQ", callback_data="fq:open")]]
            ),
        )

    @router.message(F.text & ~F.text.startswith("/") & F.forward_origin.is_(None) & (F.chat.type == "private"))
    async def on_text_url(message: Message) -> None:
        if not message.from_user or not await _is_author_allowed(message.from_user.id) or not message.text:
            return
        raw_text = message.text.strip()
        if _ADDEMOJI_HINT_RE.match(raw_text):
            await message.answer(
                f"Чтобы добавить пак эмодзи, отправьте:\n<code>/addemoji {html.escape(raw_text)}</code>"
            )
            return

        parsed_pair = extract_import_url_and_title(raw_text)
        if not parsed_pair:
            return
        url, custom_title = parsed_pair
        host = (urlparse(url).hostname or "").lower()
        if host in _TG_HOSTS:
            return

        status_msg = await message.answer("Загружаю и разбираю статью по ссылке…")
        try:
            result = await extract_article_from_url(url, blocked_hosts=blocked_fetch_hosts)
            title = (custom_title or result.suggested_title or "Импортированная статья")[:160]
            article = await db.create_article(message.from_user.id, title, result.blocks, _DEFAULT_ARTICLE_SETTINGS)
            await _reply_or_edit(
                status_msg,
                _format_imported_message(article, result, "Статья импортирована по ссылке"),
                reply_markup=_open_studio_keyboard(
                    settings.webapp_url,
                    "Править в Articler",
                    article_id=article["id"],
                ),
                edit=True,
            )
        except AppError as exc:
            await _reply_or_edit(status_msg, html.escape(exc.message), edit=True)
        except Exception as exc:
            logger.exception("Неожиданная ошибка импорта URL (%s): %s", url, exc)
            await _reply_or_edit(status_msg, "Не удалось загрузить статью по ссылке.", edit=True)

    @router.message(F.photo & (F.chat.type == "private"))
    async def on_photo(message: Message) -> None:
        if not message.from_user or not await _is_author_allowed(message.from_user.id) or not message.photo:
            return
        best = message.photo[-1]
        asset = await db.create_media(user_id=message.from_user.id, media_kind="photo", title=(message.caption or "Фото").strip()[:80], mime_type="image/jpeg", telegram_file_id=best.file_id, file_size=best.file_size or 0)
        await message.answer(f"Фото добавлено в медиатеку: <code>{asset['id']}</code>", reply_markup=_open_studio_keyboard(settings.webapp_url))

    @router.message(F.animation & (F.chat.type == "private"))
    async def on_animation(message: Message) -> None:
        if not message.from_user or not await _is_author_allowed(message.from_user.id) or not message.animation:
            return
        asset = await db.create_media(user_id=message.from_user.id, media_kind="animation", title=(message.animation.file_name or message.caption or "GIF-анимация")[:80], mime_type=message.animation.mime_type or "video/mp4", telegram_file_id=message.animation.file_id, file_size=message.animation.file_size or 0)
        await message.answer(f"GIF добавлен в медиатеку: <code>{asset['id']}</code>", reply_markup=_open_studio_keyboard(settings.webapp_url))

    @router.message(F.video & (F.chat.type == "private"))
    async def on_video(message: Message) -> None:
        if not message.from_user or not await _is_author_allowed(message.from_user.id) or not message.video:
            return
        asset = await db.create_media(user_id=message.from_user.id, media_kind="video", title=(message.video.file_name or message.caption or "Видео")[:80], mime_type=message.video.mime_type or "video/mp4", telegram_file_id=message.video.file_id, file_size=message.video.file_size or 0)
        await message.answer(f"Видео добавлено в медиатеку: <code>{asset['id']}</code>", reply_markup=_open_studio_keyboard(settings.webapp_url))

    @router.message(F.voice & (F.chat.type == "private"))
    async def on_voice(message: Message) -> None:
        if not message.from_user or not await _is_author_allowed(message.from_user.id) or not message.voice:
            return
        voice = message.voice
        await _import_voice_or_audio(
            message,
            file_id=voice.file_id,
            file_size=voice.file_size,
            filename=f"voice_{voice.file_unique_id}.ogg",
            mime_type=voice.mime_type or VOICE_DEFAULT_MIME_TYPE,
            custom_title=(message.caption or "").strip()[:160],
        )

    @router.message(F.audio & (F.chat.type == "private"))
    async def on_audio(message: Message) -> None:
        if not message.from_user or not await _is_author_allowed(message.from_user.id) or not message.audio:
            return
        audio = message.audio
        wants_transcribe, clean_caption = _strip_command_prefix(message.caption or "", _TRANSCRIBE_PREFIXES)
        if wants_transcribe:
            await _import_voice_or_audio(
                message,
                file_id=audio.file_id,
                file_size=audio.file_size,
                filename=audio.file_name or f"audio_{audio.file_unique_id}.mp3",
                mime_type=audio.mime_type or "audio/mpeg",
                custom_title=clean_caption[:160],
            )
            return

        asset = await db.create_media(
            user_id=message.from_user.id,
            media_kind="audio",
            title=(audio.title or audio.file_name or message.caption or "Аудио")[:80],
            mime_type=audio.mime_type or "audio/mpeg",
            telegram_file_id=audio.file_id,
            file_size=audio.file_size or 0,
        )
        hint = "\nДля расшифровки в черновик отправьте аудио с подписью <code>/transcribe</code>." if settings.transcription_api_key else ""
        await message.answer(
            f"Аудио добавлено в медиатеку: <code>{asset['id']}</code>{hint}",
            reply_markup=_open_studio_keyboard(settings.webapp_url),
        )

    @router.message(F.document & (F.chat.type == "private"))
    async def on_document(message: Message) -> None:
        if not message.from_user or not await _is_author_allowed(message.from_user.id) or not message.document:
            return
        doc = message.document
        filename = (doc.file_name or "document").strip()
        mime_type = (doc.mime_type or "application/octet-stream").split(";")[0].strip().lower()
        save_as_media, clean_caption = _strip_command_prefix(message.caption or "", _RAW_FILE_PREFIXES)

        import_fmt = None if save_as_media else _resolve_markup_format(filename, mime_type)
        if import_fmt is not None:
            status_msg = await message.answer("Читаю файл и собираю черновик…")
            try:
                raw_bytes = await _download_telegram_file(
                    message.bot,
                    doc.file_id,
                    max_bytes=MARKUP_IMPORT_MAX_BYTES,
                )
                raw_text = decode_uploaded_text(raw_bytes)
                result = parse_markup_to_blocks(raw_text, fmt=import_fmt)
                stem_title = Path(filename).stem.strip()[:160]
                if clean_caption:
                    title = clean_caption[:160]
                elif result.suggested_title and result.suggested_title != "Импортированная статья":
                    title = result.suggested_title
                else:
                    title = stem_title or result.suggested_title
                article = await db.create_article(
                    message.from_user.id,
                    title,
                    result.blocks,
                    _DEFAULT_ARTICLE_SETTINGS,
                )
                await _reply_or_edit(
                    status_msg,
                    _format_imported_message(article, result, f"Импортирован файл {filename}"),
                    reply_markup=_open_studio_keyboard(
                        settings.webapp_url,
                        "Править в Articler",
                        article_id=article["id"],
                    ),
                    edit=True,
                )
            except AppError as exc:
                ext_list = ", ".join(sorted(MARKUP_IMPORT_EXTENSIONS))
                await _reply_or_edit(
                    status_msg,
                    f"{html.escape(exc.message)}\n\nЧтобы сохранить файл ({ext_list}) в медиатеку, отправьте его с подписью <code>/file</code>.",
                    edit=True,
                )
            except Exception as exc:
                logger.exception("Неожиданная ошибка импорта документа (%s): %s", filename, exc)
                await _reply_or_edit(status_msg, "Не удалось разобрать документ.", edit=True)
            return

        asset = await db.create_media(
            user_id=message.from_user.id,
            media_kind="document",
            title=(clean_caption or filename or "Документ")[:80],
            mime_type=mime_type,
            telegram_file_id=doc.file_id,
            file_size=doc.file_size or 0,
        )
        await message.answer(
            f"Документ добавлен в медиатеку: <code>{asset['id']}</code>",
            reply_markup=_open_studio_keyboard(settings.webapp_url),
        )

    return router