"""Загрузка, поиск и форматирование модульного FAQ (нативный Telegram Rich HTML + fallback + API)."""

import html
import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from config import BASE_DIR, RICH_MESSAGE_MAX_CHARS

FAQ_DATA_PATH: Final[Path] = BASE_DIR / "faq_data.json"
TELEGRAM_HTML_MAX_CHARS: Final[int] = 4_000
FAQ_SEARCH_MAX_RESULTS: Final[int] = 8
FAQ_RICH_BUTTONS_PER_ROW: Final[int] = 2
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


def _escape_attr(value: str) -> str:
    return html.escape(value, quote=True)


def _format_inline_code_html(raw_text: str) -> str:
    """Безопасно экранирует HTML и подсвечивает фрагменты в обратных кавычках как <code>."""
    escaped = html.escape(raw_text, quote=False)
    return _INLINE_CODE_RE.sub(r"<code>\1</code>", escaped)


def _format_rich_body_html(raw_text: str) -> str:
    return _format_inline_code_html(raw_text).replace("\n", "<br/>")


def _clip_html(text: str, limit: int = TELEGRAM_HTML_MAX_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _rich_cb_button(label: str, data: str, *, style: str = "default") -> str:
    style_attr = f' style="{style}"' if style and style != "default" else ""
    return f'<tg-button type="callback_data"{style_attr} data="{_escape_attr(data)}">{html.escape(label, quote=False)}</tg-button>'


def _rich_webapp_button(label: str, url: str, *, style: str = "primary") -> str:
    style_attr = f' style="{style}"' if style and style != "default" else ""
    return f'<tg-button type="web_app"{style_attr} url="{_escape_attr(url)}">{html.escape(label, quote=False)}</tg-button>'


def _rich_button_row(buttons: list[str], *, align: str = "center") -> str:
    if not buttons:
        return ""
    return f'<tg-button-row align="{align}">{"".join(buttons)}</tg-button-row>'


def _chunk_buttons(buttons: list[str], per_row: int = FAQ_RICH_BUTTONS_PER_ROW) -> list[str]:
    rows: list[str] = []
    for idx in range(0, len(buttons), per_row):
        rows.append(_rich_button_row(buttons[idx: idx + per_row], align="center"))
    return rows


def _render_details_item(item: FaqItem, *, is_open: bool = False) -> str:
    open_attr = " open" if is_open else ""
    summary = html.escape(item.q, quote=False)
    body = _format_rich_body_html(item.a)
    return f"<details{open_attr}><summary>{summary}</summary><p>{body}</p></details>"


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


# ---------------------------------------------------------------------------
# Нативный Telegram Rich HTML (sendRichMessage / edit_message_text)
# ---------------------------------------------------------------------------


def render_faq_home_rich_html(
    *,
    include_author: bool,
    webapp_url: str,
    include_studio_btn: bool,
) -> str:
    """Компактный интерактивный главный экран FAQ в формате нативной статьи."""
    categories = get_visible_categories(include_author=include_author)
    if len(categories) == 1:
        return render_faq_category_rich_html(
            categories[0],
            all_categories=categories,
            webapp_url=webapp_url,
            include_studio_btn=include_studio_btn,
        )

    parts = [
        "<h1>FAQ по Articler</h1>",
        "<p>Выберите раздел кнопкой ниже — ответы откроются прямо здесь в раскрывающихся спойлерах. Для поиска напишите <code>/faq слово</code>.</p>",
        "<hr/>",
    ]
    cat_buttons = [_rich_cb_button(cat.short_title, f"fq:cat:{cat.id}") for cat in categories]
    parts.extend(_chunk_buttons(cat_buttons))
    parts.append("<hr/>")
    parts.append(_rich_button_row([_rich_cb_button("Вся справка одной статьёй", "fq:all")]))
    if include_studio_btn:
        parts.append(_rich_button_row([_rich_webapp_button("Открыть редактор", webapp_url)]))
    parts.append("<footer>Эта справка оформлена как нативная статья Articler (Rich Messages).</footer>")
    return "\n".join(parts)


def render_faq_category_rich_html(
    category: FaqCategory,
    *,
    all_categories: list[FaqCategory],
    webapp_url: str,
    include_studio_btn: bool,
) -> str:
    """Раздел FAQ как нативная статья со всеми вопросами в спойлерах <details>."""
    parts = [
        f"<h1>{html.escape(category.title, quote=False)}</h1>",
    ]
    if category.description:
        parts.append(f"<p>{html.escape(category.description, quote=False)}</p>")
    parts.append("<hr/>")
    for item in category.items:
        parts.append(_render_details_item(item, is_open=False))

    nav_buttons: list[str] = []
    if len(all_categories) > 1:
        nav_buttons.append(_rich_cb_button("← Все разделы", "fq:home"))
        cur_idx = next((i for i, c in enumerate(all_categories) if c.id == category.id), -1)
        if cur_idx >= 0:
            nxt = all_categories[(cur_idx + 1) % len(all_categories)]
            nav_buttons.append(_rich_cb_button(f"{nxt.short_title} →", f"fq:cat:{nxt.id}"))
    if nav_buttons:
        parts.append("<hr/>")
        parts.append(_rich_button_row(nav_buttons))
    if include_studio_btn:
        parts.append(_rich_button_row([_rich_webapp_button("Открыть редактор", webapp_url)]))
    return "\n".join(parts)


def render_faq_full_rich_html(
    *,
    include_author: bool,
    webapp_url: str,
    include_studio_btn: bool,
) -> str:
    """Полный справочник Articler одним нативным лонгридом с оглавлением на якорях и спойлерами."""
    categories = get_visible_categories(include_author=include_author)
    toc_items = [
        f'<li><a href="#faq-{_escape_attr(cat.id)}">{html.escape(cat.title, quote=False)}</a></li>'
        for cat in categories
    ]
    parts = [
        "<h1>Полный FAQ по Articler</h1>",
        "<p>Нажимайте на разделы в содержании для быстрого перехода и раскрывайте нужные вопросы.</p>",
        "<h2>Содержание</h2>",
        f"<ul>{''.join(toc_items)}</ul>",
    ]
    for cat in categories:
        parts.append("<hr/>")
        parts.append(f'<a name="faq-{_escape_attr(cat.id)}"></a>')
        parts.append(f"<h2>{html.escape(cat.title, quote=False)}</h2>")
        if cat.description:
            parts.append(f"<p>{html.escape(cat.description, quote=False)}</p>")
        for item in cat.items:
            parts.append(_render_details_item(item, is_open=False))

    parts.append("<hr/>")
    parts.append(_rich_button_row([_rich_cb_button("← По разделам", "fq:home")]))
    if include_studio_btn:
        parts.append(_rich_button_row([_rich_webapp_button("Открыть редактор", webapp_url)]))
    parts.append("<footer>Подсказка: быстрый поиск работает командой /faq слово.</footer>")

    compiled = "\n".join(parts)
    if len(compiled) > RICH_MESSAGE_MAX_CHARS:
        return render_faq_home_rich_html(
            include_author=include_author,
            webapp_url=webapp_url,
            include_studio_btn=include_studio_btn,
        )
    return compiled


def render_faq_answer_rich_html(
    category: FaqCategory,
    item: FaqItem,
    *,
    webapp_url: str,
    include_studio_btn: bool,
) -> str:
    """Отдельный ответ в формате нативной карточки-статьи."""
    parts = [
        f"<h1>{html.escape(item.q, quote=False)}</h1>",
        f"<p><i>{html.escape(category.title, quote=False)}</i></p>",
        "<hr/>",
        f"<p>{_format_rich_body_html(item.a)}</p>",
        "<hr/>",
        _rich_button_row([
            _rich_cb_button("← К разделу", f"fq:cat:{category.id}"),
            _rich_cb_button("Все разделы", "fq:home"),
        ]),
    ]
    if include_studio_btn:
        parts.append(_rich_button_row([_rich_webapp_button("Открыть редактор", webapp_url)]))
    return "\n".join(parts)


def render_faq_search_rich_html(
    query: str,
    matches: list[tuple[FaqCategory, FaqItem]],
    *,
    webapp_url: str,
    include_studio_btn: bool,
) -> str:
    """Результаты поиска /faq слово в виде нативной статьи с раскрытыми спойлерами."""
    safe_q = html.escape(query.strip()[:80], quote=False)
    parts = [f"<h1>Поиск: {safe_q}</h1>"]
    if not matches:
        parts.append("<p>По этому запросу ничего не найдено. Попробуйте другое слово или откройте разделы ниже.</p>")
    else:
        parts.append(f"<p>Найдено ответов: <b>{len(matches)}</b>.</p>")
        parts.append("<hr/>")
        open_all = len(matches) <= 3
        for cat, item in matches:
            parts.append(_render_details_item(item, is_open=open_all))

    parts.append("<hr/>")
    parts.append(_rich_button_row([
        _rich_cb_button("← Все разделы", "fq:home"),
        _rich_cb_button("Весь FAQ", "fq:all"),
    ]))
    if include_studio_btn:
        parts.append(_rich_button_row([_rich_webapp_button("Открыть редактор", webapp_url)]))
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Классический HTML + InlineKeyboardMarkup (fallback)
# ---------------------------------------------------------------------------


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