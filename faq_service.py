"""Загрузка, поиск и форматирование модульного FAQ для Telegram-бота и REST API."""

import html
import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from config import BASE_DIR

FAQ_DATA_PATH: Final[Path] = BASE_DIR / "faq_data.json"
TELEGRAM_HTML_MAX_CHARS: Final[int] = 4_000
FAQ_SEARCH_MAX_RESULTS: Final[int] = 8
_INLINE_CODE_RE: Final[re.Pattern[str]] = re.compile(r"`([^`\n]+)`")


@dataclass(frozen=True, slots=True)
class FaqItem:
    id: str
    q: str
    a: str


@dataclass(frozen=True, slots=True)
class FaqCategory:
    id: str
    title: str
    short_title: str
    description: str
    audience: str
    items: tuple[FaqItem, ...]


def _format_inline_code_html(raw_text: str) -> str:
    """Безопасно экранирует HTML и подсвечивает фрагменты в обратных кавычках как <code>."""
    escaped = html.escape(raw_text, quote=False)
    return _INLINE_CODE_RE.sub(r"<code>\1</code>", escaped)


def _clip_html(text: str, limit: int = TELEGRAM_HTML_MAX_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


@lru_cache(maxsize=1)
def load_faq_categories() -> tuple[FaqCategory, ...]:
    """Читает и кэширует faq_data.json как неизменяемые структуры данных."""
    raw = json.loads(FAQ_DATA_PATH.read_text(encoding="utf-8"))
    categories: list[FaqCategory] = []
    for cat in raw.get("categories", []):
        items = tuple(
            FaqItem(
                id=str(it["id"]),
                q=str(it["q"]).strip(),
                a=str(it["a"]).strip(),
            )
            for it in cat.get("items", [])
        )
        categories.append(
            FaqCategory(
                id=str(cat["id"]),
                title=str(cat["title"]).strip(),
                short_title=str(cat.get("short_title") or cat["title"]).strip(),
                description=str(cat.get("description") or "").strip(),
                audience=str(cat.get("audience") or "all").strip(),
                items=items,
            )
        )
    return tuple(categories)


def get_visible_categories(*, include_author: bool) -> list[FaqCategory]:
    return [
        cat
        for cat in load_faq_categories()
        if include_author or cat.audience == "all"
    ]


def serialize_faq_payload(*, include_author: bool) -> list[dict[str, Any]]:
    return [
        {
            "id": cat.id,
            "title": cat.title,
            "short_title": cat.short_title,
            "description": cat.description,
            "audience": cat.audience,
            "items": [{"id": it.id, "q": it.q, "a": it.a} for it in cat.items],
        }
        for cat in get_visible_categories(include_author=include_author)
    ]


def get_category(cat_id: str, *, include_author: bool) -> FaqCategory | None:
    return next(
        (cat for cat in get_visible_categories(include_author=include_author) if cat.id == cat_id),
        None,
    )


def get_question(cat_id: str, item_id: str, *, include_author: bool) -> tuple[FaqCategory, FaqItem] | None:
    cat = get_category(cat_id, include_author=include_author)
    if cat is None:
        return None
    item = next((it for it in cat.items if it.id == item_id), None)
    return (cat, item) if item is not None else None


def search_faq(
    query: str,
    *,
    include_author: bool,
    limit: int = FAQ_SEARCH_MAX_RESULTS,
) -> list[tuple[FaqCategory, FaqItem]]:
    """Ищет вопросы по подстрокам всех слов запроса (в заголовке раздела, вопросе и ответе)."""
    terms = [t.lower() for t in re.split(r"\s+", (query or "").strip()) if len(t) >= 2]
    if not terms:
        return []

    scored: list[tuple[int, FaqCategory, FaqItem]] = []
    for cat in get_visible_categories(include_author=include_author):
        cat_text = f"{cat.title} {cat.description}".lower()
        for item in cat.items:
            q_low = item.q.lower()
            a_low = item.a.lower()
            haystack = f"{cat_text} {q_low} {a_low}"
            if not all(term in haystack for term in terms):
                continue
            score = sum(3 if term in q_low else (2 if term in cat_text else 1) for term in terms)
            scored.append((score, cat, item))

    scored.sort(key=lambda entry: entry[0], reverse=True)
    return [(cat, item) for _, cat, item in scored[:limit]]


def render_faq_home_text(*, include_author: bool) -> str:
    categories = get_visible_categories(include_author=include_author)
    lines = ["<b>FAQ по Articler</b>\nВыберите раздел ниже или найдите нужное командой:\n<code>/faq слово</code>\n"]
    for cat in categories:
        lines.append(f"• <b>{html.escape(cat.title)}</b> — {html.escape(cat.description)}")
    return _clip_html("\n".join(lines))


def render_faq_category_text(category: FaqCategory) -> str:
    lines = [
        f"<b>{html.escape(category.title)}</b>",
        html.escape(category.description),
        "",
        "Выберите вопрос:",
    ]
    return _clip_html("\n".join(lines))


def render_faq_answer_text(category: FaqCategory, item: FaqItem) -> str:
    body = _format_inline_code_html(item.a)
    text = f"<i>{html.escape(category.title)}</i>\n<b>{html.escape(item.q)}</b>\n\n{body}"
    return _clip_html(text)


def render_faq_search_text(query: str, matches: list[tuple[FaqCategory, FaqItem]]) -> str:
    safe_q = html.escape(query.strip()[:80])
    if not matches:
        return (
            f"По запросу «<b>{safe_q}</b>» ничего не найдено.\n"
            "Попробуйте другое слово или откройте разделы командой /faq."
        )
    return f"Найдено ответов по запросу «<b>{safe_q}</b>»: {len(matches)}\nВыберите вопрос:"


def build_faq_home_keyboard(
    categories: list[FaqCategory],
    webapp_url: str,
    *,
    include_studio_btn: bool,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    current_row: list[InlineKeyboardButton] = []
    for cat in categories:
        current_row.append(InlineKeyboardButton(text=cat.short_title, callback_data=f"fq:cat:{cat.id}"))
        if len(current_row) == 2:
            rows.append(current_row)
            current_row = []
    if current_row:
        rows.append(current_row)
    if include_studio_btn:
        rows.append([InlineKeyboardButton(text="Открыть редактор", web_app=WebAppInfo(url=webapp_url))])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_faq_category_keyboard(category: FaqCategory) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text=item.q[:60], callback_data=f"fq:q:{category.id}:{item.id}")]
        for item in category.items
    ]
    rows.append([InlineKeyboardButton(text="← Все разделы", callback_data="fq:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_faq_answer_keyboard(
    category: FaqCategory,
    webapp_url: str,
    *,
    include_studio_btn: bool,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(text="← К разделу", callback_data=f"fq:cat:{category.id}"),
            InlineKeyboardButton(text="Все разделы", callback_data="fq:home"),
        ]
    ]
    if include_studio_btn:
        rows.append([InlineKeyboardButton(text="Открыть редактор", web_app=WebAppInfo(url=webapp_url))])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_faq_search_keyboard(matches: list[tuple[FaqCategory, FaqItem]]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text=item.q[:60], callback_data=f"fq:q:{cat.id}:{item.id}")]
        for cat, item in matches
    ]
    rows.append([InlineKeyboardButton(text="← Все разделы", callback_data="fq:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)