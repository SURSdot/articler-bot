"""Парсер и конвертер разметки (Markdown и Telegram Rich HTML) в редактируемые блоки статьи."""

import html
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Final

from config import (
    ALLOWED_BUTTON_ALIGNS,
    ALLOWED_BUTTON_STYLES,
    ALLOWED_BUTTON_TYPES,
    ALLOWED_CODE_LANGUAGES,
    ALLOWED_LIST_TYPES,
    MAX_BUTTONS_PER_ROW,
    MAX_IMPORT_RAW_CHARS,
    MAX_TABLE_COLS,
    MAX_TABLE_ROWS,
    RICH_MESSAGE_MAX_BLOCKS,
)
from exceptions import ValidationError
from rich_html import ANCHOR_PATTERN, MEDIA_ID_PATTERN, _is_safe_url, sanitize_inline_html

SUPPORTED_IMPORT_FORMATS: Final[frozenset[str]] = frozenset({"auto", "markdown", "html"})

_HTML_BLOCK_HINT_RE: Final[re.Pattern[str]] = re.compile(
    r"<\s*(?:h[1-6]|p|div|article|section|blockquote|aside|details|ul|ol|li|pre|table|figure|img|video|audio|hr|footer|tg-[a-z-]+)(?:\s|>|/)",
    re.IGNORECASE,
)
_MD_HEADING_RE: Final[re.Pattern[str]] = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_MD_ANCHOR_SUFFIX_RE: Final[re.Pattern[str]] = re.compile(r"\s*\{#([A-Za-z0-9_-]{1,64})\}\s*$")
_MD_DIVIDER_RE: Final[re.Pattern[str]] = re.compile(r"^(?:-\s*){3,}$|^(?:\*\s*){3,}$|^(?:_\s*){3,}$")
_MD_FENCE_OPEN_RE: Final[re.Pattern[str]] = re.compile(r"^(`{3,}|~{3,})\s*([A-Za-z0-9_+-]*)\s*$")
_MD_DETAILS_OPEN_RE: Final[re.Pattern[str]] = re.compile(r"^:::details(?:\s+(.+))?$", re.IGNORECASE)
_MD_IMAGE_RE: Final[re.Pattern[str]] = re.compile(r"^!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)\s*$")
_MD_CHECKLIST_RE: Final[re.Pattern[str]] = re.compile(r"^[-*+]\s+\[([ xX])\]\s+(.*)$")
_MD_BULLET_RE: Final[re.Pattern[str]] = re.compile(r"^[-*+]\s+(.*)$")
_MD_ORDERED_RE: Final[re.Pattern[str]] = re.compile(r"^(\d+)[.)]\s+(.*)$")
_MD_TABLE_SEP_RE: Final[re.Pattern[str]] = re.compile(r"^\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$")
_MD_QUOTE_CREDIT_RE: Final[re.Pattern[str]] = re.compile(r"^(?:—|–|--)\s+(.+)$")

_MD_PROTECT_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"(`[^`\n]+`|\$(?!\s)[^$\n]+?(?<!\s)\$|\[[^\]]+\]\([^)\s]+\))"
)
_MD_LINK_RE: Final[re.Pattern[str]] = re.compile(r"^\[([^\]]+)\]\(([^)\s]+)\)$")
_TAG_STRIP_RE: Final[re.Pattern[str]] = re.compile(r"<[^>]+>")
_TG_MEDIA_ID_RE: Final[re.Pattern[str]] = re.compile(r"^tg://(?:photo|video|audio|document)\?id=([A-Za-z0-9_-]+)$")

_SKIPPED_HTML_TAGS: Final[frozenset[str]] = frozenset({"script", "style", "noscript", "template", "head"})
_INLINE_HTML_TAGS: Final[frozenset[str]] = frozenset(
    {"b", "strong", "i", "em", "u", "ins", "s", "strike", "del", "code", "mark", "sub", "sup", "tg-spoiler", "tg-math", "tg-time", "tg-emoji", "a", "br", "span"}
)


@dataclass(slots=True)
class ImportResult:
    """Результат разбора текста с разметкой в блоки редактора."""

    blocks: list[dict[str, Any]]
    detected_format: str
    suggested_title: str
    warnings: list[str] = field(default_factory=list)


def detect_markup_format(raw_text: str) -> str:
    """Определяет формат входного текста: 'html' или 'markdown'."""
    if _HTML_BLOCK_HINT_RE.search(raw_text):
        return "html"
    return "markdown"


def _strip_tags(raw_html: str) -> str:
    return html.unescape(_TAG_STRIP_RE.sub("", raw_html)).strip()


def _extract_suggested_title(blocks: list[dict[str, Any]]) -> str:
    for block in blocks:
        if block.get("type") == "heading":
            text = _strip_tags(str(block.get("text", "")))
            if text:
                return text[:160]
    for block in blocks:
        if block.get("type") == "paragraph":
            text = _strip_tags(str(block.get("text", "")))
            if text:
                return text[:80]
    return "Импортированная статья"


def _normalize_code_language(raw_lang: str) -> str:
    lang = raw_lang.strip().lower()
    if lang.startswith("language-"):
        lang = lang[len("language-"):]
    aliases = {"py": "python", "js": "javascript", "ts": "typescript", "yml": "yaml", "shell": "bash", "md": "markdown"}
    lang = aliases.get(lang, lang)
    return lang if lang in ALLOWED_CODE_LANGUAGES else ""


def _split_table_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|") and not stripped.endswith(r"\|"):
        stripped = stripped[:-1]
    cells: list[str] = []
    current: list[str] = []
    escaped = False
    for ch in stripped:
        if escaped:
            current.append(ch)
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == "|":
            cells.append("".join(current).strip())
            current = []
        else:
            current.append(ch)
    cells.append("".join(current).strip())
    return cells


# ---------------------------------------------------------------------------
# Markdown → блоки редактора
# ---------------------------------------------------------------------------


def _apply_md_inline_styles(escaped_text: str) -> str:
    """Применяет Markdown-стили к уже санитизированному фрагменту текста."""
    out = escaped_text
    out = re.sub(r"\|\|([^\n|]+?)\|\|", r"<tg-spoiler>\1</tg-spoiler>", out)
    out = re.sub(r"==([^\n=]+?)==", r"<mark>\1</mark>", out)
    out = re.sub(r"~~([^\n~]+?)~~", r"<s>\1</s>", out)
    out = re.sub(r"\*\*([^\n*]+?)\*\*", r"<b>\1</b>", out)
    out = re.sub(r"(?<!\w)__([^\n_]+?)__(?!\w)", r"<b>\1</b>", out)
    out = re.sub(r"(?<!\*)\*([^\n*]+?)\*(?!\*)", r"<i>\1</i>", out)
    out = re.sub(r"(?<!\w)_([^\n_]+?)_(?!\w)", r"<i>\1</i>", out)
    return out


def _markdown_inline_to_html(raw: str) -> str:
    """Конвертирует инлайн-Markdown в безопасный Telegram Rich HTML."""
    if not raw:
        return ""
    placeholders: dict[str, str] = {}

    def protect(match: re.Match[str]) -> str:
        token = match.group(0)
        key = f"\x00PH{len(placeholders)}\x00"
        if token.startswith("`"):
            inner = token[1:-1]
            placeholders[key] = f"<code>{html.escape(inner, quote=False)}</code>"
        elif token.startswith("$"):
            inner = token[1:-1].strip()
            placeholders[key] = f"<tg-math>{html.escape(inner, quote=False)}</tg-math>"
        else:
            lm = _MD_LINK_RE.match(token)
            if lm:
                label_raw, url_raw = lm.group(1), lm.group(2).strip()
                label_html = _apply_md_inline_styles(sanitize_inline_html(label_raw))
                if _is_safe_url(url_raw, allow_anchor=True):
                    placeholders[key] = f'<a href="{html.escape(url_raw, quote=True)}">{label_html}</a>'
                else:
                    placeholders[key] = label_html
            else:
                placeholders[key] = html.escape(token, quote=False)
        return key

    protected = _MD_PROTECT_TOKEN_RE.sub(protect, raw)
    sanitized = sanitize_inline_html(protected)
    styled = _apply_md_inline_styles(sanitized)
    for key, replacement in placeholders.items():
        styled = styled.replace(key, replacement)
    return styled


def _parse_markdown(raw_text: str, warnings: list[str]) -> list[dict[str, Any]]:
    lines = raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[dict[str, Any]] = []
    idx = 0
    total = len(lines)

    while idx < total:
        line = lines[idx]
        stripped = line.strip()

        if not stripped:
            idx += 1
            continue

        # 1. Блок кода (``` или ~~~)
        fence_match = _MD_FENCE_OPEN_RE.match(stripped)
        if fence_match:
            fence_char = fence_match.group(1)[0]
            fence_len = len(fence_match.group(1))
            lang = _normalize_code_language(fence_match.group(2))
            close_re = re.compile(rf"^{re.escape(fence_char)}{{{fence_len},}}\s*$")
            code_lines: list[str] = []
            idx += 1
            while idx < total and not close_re.match(lines[idx].strip()):
                code_lines.append(lines[idx])
                idx += 1
            if idx < total:
                idx += 1
            blocks.append({"type": "code", "language": lang, "code": "\n".join(code_lines)})
            continue

        # 2. Блок формулы LaTeX ($$ ... $$)
        if stripped.startswith("$$"):
            if stripped.endswith("$$") and len(stripped) > 4:
                expr = stripped[2:-2].strip()
                idx += 1
            else:
                expr_lines: list[str] = []
                first_rest = stripped[2:].strip()
                if first_rest:
                    expr_lines.append(first_rest)
                idx += 1
                while idx < total:
                    cur = lines[idx].strip()
                    if cur.endswith("$$"):
                        before = cur[:-2].strip()
                        if before:
                            expr_lines.append(before)
                        idx += 1
                        break
                    expr_lines.append(lines[idx])
                    idx += 1
                expr = "\n".join(expr_lines).strip()
            if expr:
                blocks.append({"type": "math", "expression": expr})
            continue

        # 3. Спойлер-блок (:::details Заголовок ... :::)
        details_match = _MD_DETAILS_OPEN_RE.match(stripped)
        if details_match:
            summary = _markdown_inline_to_html((details_match.group(1) or "Подробности").strip())
            body_lines: list[str] = []
            idx += 1
            while idx < total and lines[idx].strip() != ":::":
                body_lines.append(lines[idx])
                idx += 1
            if idx < total:
                idx += 1
            body_text = _markdown_inline_to_html("\n".join(body_lines).strip()).replace("\n", "<br/>")
            blocks.append({"type": "details", "summary": summary, "text": body_text, "is_open": False})
            continue

        # 4. Заголовок (# ... ######)
        heading_match = _MD_HEADING_RE.match(stripped)
        if heading_match:
            level = len(heading_match.group(1))
            raw_title = heading_match.group(2).strip()
            anchor = ""
            anchor_match = _MD_ANCHOR_SUFFIX_RE.search(raw_title)
            if anchor_match:
                candidate = anchor_match.group(1)
                if ANCHOR_PATTERN.match(candidate):
                    anchor = candidate
                raw_title = raw_title[:anchor_match.start()].strip()
            blocks.append(
                {
                    "type": "heading",
                    "level": level,
                    "text": _markdown_inline_to_html(raw_title),
                    "anchor": anchor,
                }
            )
            idx += 1
            continue

        # 5. Разделитель (--- / *** / ___)
        if _MD_DIVIDER_RE.match(stripped):
            blocks.append({"type": "divider"})
            idx += 1
            continue

        # 6. Отдельное изображение (![caption](url))
        img_match = _MD_IMAGE_RE.match(stripped)
        if img_match:
            caption = _markdown_inline_to_html(img_match.group(1).strip())
            url = img_match.group(2).strip()
            if _is_safe_url(url, allow_media_only=True):
                blocks.append(
                    {
                        "type": "photo",
                        "media_id": "",
                        "url": url,
                        "caption": caption,
                        "credit": "",
                        "spoiler": False,
                    }
                )
            else:
                warnings.append(f"Изображение с недопустимым URL пропущено: {url[:80]}")
            idx += 1
            continue

        # 7. Цитата (> или >!)
        if stripped.startswith(">"):
            expandable = stripped.startswith(">!")
            quote_lines: list[str] = []
            first = True
            while idx < total and lines[idx].strip().startswith(">"):
                q_line = lines[idx].strip()
                if first and q_line.startswith(">!"):
                    q_line = q_line[2:].strip()
                else:
                    q_line = q_line[1:].strip()
                first = False
                if q_line:
                    quote_lines.append(q_line)
                idx += 1
            credit = ""
            if len(quote_lines) >= 2:
                credit_match = _MD_QUOTE_CREDIT_RE.match(quote_lines[-1])
                if credit_match:
                    credit = _markdown_inline_to_html(credit_match.group(1).strip())
                    quote_lines.pop()
            quote_html = "<br/>".join(_markdown_inline_to_html(q) for q in quote_lines)
            if quote_html:
                blocks.append(
                    {
                        "type": "expandable_blockquote" if expandable else "blockquote",
                        "text": quote_html,
                        "credit": credit,
                    }
                )
            continue

        # 8. GFM таблица
        if "|" in stripped and idx + 1 < total and _MD_TABLE_SEP_RE.match(lines[idx + 1].strip()):
            header_cells = [_markdown_inline_to_html(c) for c in _split_table_row(lines[idx])]
            rows: list[list[str]] = [header_cells]
            idx += 2
            while idx < total:
                row_line = lines[idx].strip()
                if not row_line or "|" not in row_line:
                    break
                if len(rows) >= MAX_TABLE_ROWS:
                    warnings.append(f"Таблица обрезана до {MAX_TABLE_ROWS} строк (лимит редактора).")
                    idx += 1
                    while idx < total and "|" in lines[idx].strip():
                        idx += 1
                    break
                row_cells = [_markdown_inline_to_html(c) for c in _split_table_row(row_line)]
                if len(row_cells) > MAX_TABLE_COLS:
                    row_cells = row_cells[:MAX_TABLE_COLS]
                while len(row_cells) < len(header_cells):
                    row_cells.append("")
                rows.append(row_cells[:max(len(header_cells), 1)])
                idx += 1
            blocks.append(
                {
                    "type": "table",
                    "caption": "",
                    "has_header": True,
                    "bordered": True,
                    "striped": True,
                    "compact": False,
                    "rows": rows,
                }
            )
            continue

        # 9. Чек-лист (- [ ] / - [x])
        if _MD_CHECKLIST_RE.match(stripped):
            items: list[dict[str, Any]] = []
            while idx < total:
                m = _MD_CHECKLIST_RE.match(lines[idx].strip())
                if not m:
                    break
                items.append({"checked": m.group(1).lower() == "x", "text": _markdown_inline_to_html(m.group(2).strip())})
                idx += 1
            blocks.append({"type": "checklist", "items": items})
            continue

        # 10. Маркированный список (- / * / +)
        if _MD_BULLET_RE.match(stripped):
            bullet_items: list[str] = []
            while idx < total:
                s = lines[idx].strip()
                if _MD_CHECKLIST_RE.match(s):
                    break
                m = _MD_BULLET_RE.match(s)
                if not m:
                    break
                bullet_items.append(_markdown_inline_to_html(m.group(1).strip()))
                idx += 1
            blocks.append({"type": "bullet_list", "items": bullet_items})
            continue

        # 11. Нумерованный список (1. / 2.)
        ord_first = _MD_ORDERED_RE.match(stripped)
        if ord_first:
            start_num = max(1, int(ord_first.group(1)))
            ord_items: list[str] = []
            while idx < total:
                m = _MD_ORDERED_RE.match(lines[idx].strip())
                if not m:
                    break
                ord_items.append(_markdown_inline_to_html(m.group(2).strip()))
                idx += 1
            blocks.append({"type": "ordered_list", "start": start_num, "list_type": "1", "reversed": False, "items": ord_items})
            continue

        # 12. Обычный абзац (до пустой строки или начала другого блока)
        para_lines: list[str] = [stripped]
        idx += 1
        while idx < total:
            nxt = lines[idx].strip()
            if (
                not nxt
                or _MD_FENCE_OPEN_RE.match(nxt)
                or nxt.startswith("$$")
                or _MD_DETAILS_OPEN_RE.match(nxt)
                or _MD_HEADING_RE.match(nxt)
                or _MD_DIVIDER_RE.match(nxt)
                or _MD_IMAGE_RE.match(nxt)
                or nxt.startswith(">")
                or _MD_CHECKLIST_RE.match(nxt)
                or _MD_BULLET_RE.match(nxt)
                or _MD_ORDERED_RE.match(nxt)
                or ("|" in nxt and idx + 1 < total and _MD_TABLE_SEP_RE.match(lines[idx + 1].strip()))
            ):
                break
            para_lines.append(nxt)
            idx += 1
        para_html = "<br/>".join(_markdown_inline_to_html(p) for p in para_lines)
        if para_html:
            blocks.append({"type": "paragraph", "text": para_html})

    return blocks


# ---------------------------------------------------------------------------
# HTML / Telegram Rich HTML → блоки редактора
# ---------------------------------------------------------------------------


def _extract_media_ref_from_src(raw_src: str) -> tuple[str, str]:
    src = raw_src.strip()
    tg_match = _TG_MEDIA_ID_RE.match(src)
    if tg_match and MEDIA_ID_PATTERN.match(tg_match.group(1)):
        return tg_match.group(1), ""
    if _is_safe_url(src, allow_media_only=True):
        return "", src
    return "", ""


class _RichHtmlBlockParser(HTMLParser):
    """Преобразует HTML / Telegram Rich HTML в плоский список блоков редактора."""

    def __init__(self, warnings: list[str]) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[dict[str, Any]] = []
        self._warnings = warnings
        self._skip_depth = 0
        self._pending_anchor = ""

        # Текущее состояние активного контейнера
        self._mode: str | None = None
        self._buf: list[str] = []
        self._credit_buf: list[str] = []
        self._in_cite = False

        # Специфичное состояние блоков
        self._heading_level = 2
        self._heading_anchor = ""
        self._code_lang = ""
        self._code_buf: list[str] = []
        self._details_open = False
        self._details_summary: list[str] = []
        self._in_summary = False

        self._list_type = "bullet_list"
        self._list_start = 1
        self._list_num_type = "1"
        self._list_reversed = False
        self._list_items: list[dict[str, Any]] = []
        self._in_li = False
        self._li_checked = False
        self._li_is_checkbox = False
        self._li_buf: list[str] = []

        self._table_caption: list[str] = []
        self._in_caption = False
        self._table_rows: list[list[str]] = []
        self._table_has_header = False
        self._table_bordered = True
        self._table_striped = True
        self._table_compact = False
        self._current_row: list[str] = []
        self._in_cell = False
        self._cell_buf: list[str] = []

        self._figure_media: list[dict[str, Any]] = []
        self._figure_caption: list[str] = []
        self._in_figcaption = False
        self._figure_kind = "single"

        self._btn_align = "center"
        self._btn_items: list[dict[str, Any]] = []
        self._in_button = False
        self._current_btn: dict[str, Any] = {}
        self._btn_buf: list[str] = []

    @staticmethod
    def _attr_map(attrs: list[tuple[str, str | None]]) -> dict[str, str]:
        return {k.lower(): ("" if v is None else v) for k, v in attrs}

    @staticmethod
    def _has_attr(attrs: list[tuple[str, str | None]], name: str) -> bool:
        target = name.lower()
        return any(k.lower() == target for k, _ in attrs)

    def _serialize_inline_open(self, tag: str, amap: dict[str, str]) -> str:
        lower = tag.lower()
        if lower == "br":
            return "<br/>"
        if lower == "a":
            href = amap.get("href", "").strip()
            if _is_safe_url(href, allow_anchor=True):
                return f'<a href="{html.escape(href, quote=True)}">'
            return ""
        if lower == "tg-time":
            unix = amap.get("unix", "").strip()
            fmt = amap.get("format", "").strip()
            fmt_attr = f' format="{html.escape(fmt, quote=True)}"' if fmt else ""
            return f'<tg-time unix="{html.escape(unix, quote=True)}"{fmt_attr}>'
        if lower == "tg-emoji":
            eid = amap.get("emoji-id", "").strip()
            return f'<tg-emoji emoji-id="{html.escape(eid, quote=True)}">'
        if lower == "span" and "tg-spoiler" in amap.get("class", "").split():
            return "<tg-spoiler>"
        if lower == "span":
            return ""
        return f"<{lower}>"

    def _serialize_inline_close(self, tag: str) -> str:
        lower = tag.lower()
        if lower == "br" or lower == "span":
            return ""
        return f"</{lower}>"

    def _target_inline_buf(self) -> list[str] | None:
        if self._in_button:
            return self._btn_buf
        if self._in_cite:
            return self._credit_buf
        if self._in_summary:
            return self._details_summary
        if self._in_caption:
            return self._table_caption
        if self._in_figcaption:
            return self._figure_caption
        if self._in_cell:
            return self._cell_buf
        if self._in_li:
            return self._li_buf
        if self._mode in {"heading", "paragraph", "blockquote", "expandable_blockquote", "pullquote", "details", "footer"}:
            return self._buf
        return None

    def _flush_loose_paragraph(self) -> None:
        if self._mode == "paragraph":
            text = sanitize_inline_html("".join(self._buf).strip())
            if text:
                self.blocks.append({"type": "paragraph", "text": text})
            self._mode = None
            self._buf = []

    def _record_media_element(self, kind: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = self._attr_map(attrs)
        media_id, url = _extract_media_ref_from_src(amap.get("src", ""))
        if not media_id and not url:
            self._warnings.append(f"Медиаэлемент <{kind}> пропущен: отсутствует корректный src.")
            return
        entry = {
            "kind": kind,
            "media_id": media_id,
            "url": url,
            "spoiler": self._has_attr(attrs, "tg-spoiler"),
        }
        if self._mode == "figure":
            self._figure_media.append(entry)
        else:
            self.blocks.append(
                {
                    "type": kind,
                    "media_id": media_id,
                    "url": url,
                    "caption": "",
                    "credit": "",
                    "spoiler": entry["spoiler"],
                }
            )

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower in _SKIPPED_HTML_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return

        amap = self._attr_map(attrs)

        # Якорь перед заголовком (<a name="anchor">)
        if lower == "a" and not amap.get("href") and amap.get("name"):
            cand = amap["name"].strip()
            if ANCHOR_PATTERN.match(cand):
                self._pending_anchor = cand
            return

        if lower == "pre":
            self._flush_loose_paragraph()
            self._mode = "code"
            self._code_lang = ""
            self._code_buf = []
            return

        if self._mode == "code":
            if lower == "code":
                self._code_lang = _normalize_code_language(amap.get("class", ""))
            return

        if lower == "tg-math-block":
            self._flush_loose_paragraph()
            self._mode = "math"
            self._code_buf = []
            return

        if lower in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self._flush_loose_paragraph()
            self._mode = "heading"
            self._heading_level = int(lower[1])
            self._heading_anchor = self._pending_anchor
            self._pending_anchor = ""
            self._buf = []
            return

        if lower == "p":
            if self._mode in {"blockquote", "expandable_blockquote", "details"}:
                if self._buf and not self._buf[-1].endswith("<br/>"):
                    self._buf.append("<br/>")
                return
            if self._mode is None:
                self._mode = "paragraph"
                self._buf = []
            return

        if lower == "blockquote":
            self._flush_loose_paragraph()
            self._mode = "expandable_blockquote" if self._has_attr(attrs, "expandable") else "blockquote"
            self._buf = []
            self._credit_buf = []
            return

        if lower == "aside":
            self._flush_loose_paragraph()
            self._mode = "pullquote"
            self._buf = []
            self._credit_buf = []
            return

        if lower == "details":
            self._flush_loose_paragraph()
            self._mode = "details"
            self._details_open = self._has_attr(attrs, "open")
            self._details_summary = []
            self._buf = []
            return

        if lower == "summary" and self._mode == "details":
            self._in_summary = True
            return

        if lower == "cite" and (self._mode in {"blockquote", "expandable_blockquote", "pullquote"} or self._in_figcaption):
            self._in_cite = True
            return

        if lower == "footer":
            self._flush_loose_paragraph()
            self._mode = "footer"
            self._buf = []
            return

        if lower == "hr":
            self._flush_loose_paragraph()
            self.blocks.append({"type": "divider"})
            return

        if lower in {"ul", "ol"}:
            self._flush_loose_paragraph()
            self._mode = "list"
            self._list_type = "ordered_list" if lower == "ol" else "bullet_list"
            start_str = amap.get("start", "1").strip()
            self._list_start = int(start_str) if start_str.isdigit() else 1
            lt = amap.get("type", "1").strip()
            self._list_num_type = lt if lt in ALLOWED_LIST_TYPES else "1"
            self._list_reversed = self._has_attr(attrs, "reversed")
            self._list_items = []
            return

        if lower == "li" and self._mode == "list":
            self._in_li = True
            self._li_checked = False
            self._li_is_checkbox = False
            self._li_buf = []
            return

        if lower == "input" and self._in_li and amap.get("type", "").lower() == "checkbox":
            self._li_is_checkbox = True
            self._li_checked = self._has_attr(attrs, "checked")
            return

        if lower == "table":
            self._flush_loose_paragraph()
            self._mode = "table"
            self._table_caption = []
            self._table_rows = []
            self._table_has_header = False
            self._table_bordered = self._has_attr(attrs, "bordered") or not attrs
            self._table_striped = self._has_attr(attrs, "striped")
            self._table_compact = self._has_attr(attrs, "compact")
            return

        if lower == "caption" and self._mode == "table":
            self._in_caption = True
            return

        if lower == "tr" and self._mode == "table":
            self._current_row = []
            return

        if lower in {"th", "td"} and self._mode == "table":
            if lower == "th" and not self._table_rows:
                self._table_has_header = True
            self._in_cell = True
            self._cell_buf = []
            return

        if lower in {"figure", "tg-collage", "tg-slideshow"}:
            self._flush_loose_paragraph()
            self._mode = "figure"
            self._figure_kind = "collage" if lower == "tg-collage" else ("slideshow" if lower == "tg-slideshow" else "single")
            self._figure_media = []
            self._figure_caption = []
            self._credit_buf = []
            return

        if lower == "figcaption" and self._mode == "figure":
            self._in_figcaption = True
            return

        if lower == "img":
            self._flush_loose_paragraph()
            self._record_media_element("photo", attrs)
            return

        if lower == "video":
            self._flush_loose_paragraph()
            self._record_media_element("video", attrs)
            return

        if lower == "audio":
            self._flush_loose_paragraph()
            self._record_media_element("audio", attrs)
            return

        if lower == "tg-document":
            self._flush_loose_paragraph()
            self._record_media_element("document", attrs)
            return

        if lower == "tg-map":
            self._flush_loose_paragraph()
            try:
                lat = float(amap.get("lat", "0"))
                lon = float(amap.get("long", "0"))
                zoom = max(0, min(24, int(amap.get("zoom", "14"))))
                self.blocks.append({"type": "map", "lat": lat, "long": lon, "zoom": zoom})
            except ValueError:
                self._warnings.append("Тег <tg-map> пропущен из-за некорректных координат.")
            return

        if lower == "tg-button-row":
            self._flush_loose_paragraph()
            self._mode = "buttons"
            align = amap.get("align", "center").lower()
            self._btn_align = align if align in ALLOWED_BUTTON_ALIGNS else "center"
            self._btn_items = []
            return

        if lower == "tg-button" and self._mode == "buttons":
            btype = amap.get("type", "url").strip()
            if btype not in ALLOWED_BUTTON_TYPES:
                btype = "url"
            style = amap.get("style", "default").strip()
            if style not in ALLOWED_BUTTON_STYLES:
                style = "default"
            value = amap.get("url") or amap.get("text") or amap.get("query") or ""
            self._current_btn = {"text": "", "button_type": btype, "style": style, "value": value}
            self._btn_buf = []
            self._in_button = True
            return

        if lower in _INLINE_HTML_TAGS:
            buf = self._target_inline_buf()
            if buf is not None:
                buf.append(self._serialize_inline_open(lower, amap))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        lower = tag.lower()
        if lower in {"br", "hr", "img", "tg-document", "tg-map", "input"}:
            return
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in _SKIPPED_HTML_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth > 0:
            return

        if self._mode == "code" and lower == "pre":
            code_text = "".join(self._code_buf)
            if code_text.strip():
                self.blocks.append({"type": "code", "language": self._code_lang, "code": code_text})
            self._mode = None
            self._code_buf = []
            self._code_lang = ""
            return

        if self._mode == "code":
            return

        if self._mode == "math" and lower == "tg-math-block":
            expr = "".join(self._code_buf).strip()
            if expr:
                self.blocks.append({"type": "math", "expression": expr})
            self._mode = None
            self._code_buf = []
            return

        if lower in {"h1", "h2", "h3", "h4", "h5", "h6"} and self._mode == "heading":
            text = sanitize_inline_html("".join(self._buf).strip())
            if text:
                self.blocks.append(
                    {"type": "heading", "level": self._heading_level, "text": text, "anchor": self._heading_anchor}
                )
            self._mode = None
            self._buf = []
            return

        if lower == "p" and self._mode == "paragraph":
            self._flush_loose_paragraph()
            return

        if lower == "cite":
            self._in_cite = False
            return

        if lower == "blockquote" and self._mode in {"blockquote", "expandable_blockquote"}:
            text = sanitize_inline_html("".join(self._buf).strip())
            credit = sanitize_inline_html("".join(self._credit_buf).strip())
            if text:
                self.blocks.append({"type": self._mode, "text": text, "credit": credit})
            self._mode = None
            self._buf = []
            self._credit_buf = []
            return

        if lower == "aside" and self._mode == "pullquote":
            text = sanitize_inline_html("".join(self._buf).strip())
            credit = sanitize_inline_html("".join(self._credit_buf).strip())
            if text:
                self.blocks.append({"type": "pullquote", "text": text, "credit": credit})
            self._mode = None
            self._buf = []
            self._credit_buf = []
            return

        if lower == "summary" and self._in_summary:
            self._in_summary = False
            return

        if lower == "details" and self._mode == "details":
            summary = sanitize_inline_html("".join(self._details_summary).strip()) or "Подробности"
            body = sanitize_inline_html("".join(self._buf).strip())
            if body:
                self.blocks.append({"type": "details", "summary": summary, "text": body, "is_open": self._details_open})
            self._mode = None
            self._details_summary = []
            self._buf = []
            return

        if lower == "footer" and self._mode == "footer":
            text = sanitize_inline_html("".join(self._buf).strip())
            if text:
                self.blocks.append({"type": "footer", "text": text})
            self._mode = None
            self._buf = []
            return

        if lower == "li" and self._in_li:
            text = sanitize_inline_html("".join(self._li_buf).strip())
            if text:
                self._list_items.append({"text": text, "checked": self._li_checked, "is_checkbox": self._li_is_checkbox})
            self._in_li = False
            self._li_buf = []
            return

        if lower in {"ul", "ol"} and self._mode == "list":
            if self._list_items:
                if any(it["is_checkbox"] for it in self._list_items):
                    self.blocks.append(
                        {
                            "type": "checklist",
                            "items": [{"text": it["text"], "checked": it["checked"]} for it in self._list_items],
                        }
                    )
                elif self._list_type == "ordered_list":
                    self.blocks.append(
                        {
                            "type": "ordered_list",
                            "start": self._list_start,
                            "list_type": self._list_num_type,
                            "reversed": self._list_reversed,
                            "items": [it["text"] for it in self._list_items],
                        }
                    )
                else:
                    self.blocks.append({"type": "bullet_list", "items": [it["text"] for it in self._list_items]})
            self._mode = None
            self._list_items = []
            return

        if lower == "caption" and self._in_caption:
            self._in_caption = False
            return

        if lower in {"th", "td"} and self._in_cell:
            self._current_row.append(sanitize_inline_html("".join(self._cell_buf).strip()))
            self._in_cell = False
            self._cell_buf = []
            return

        if lower == "tr" and self._mode == "table":
            if self._current_row:
                self._table_rows.append(self._current_row[:MAX_TABLE_COLS])
            self._current_row = []
            return

        if lower == "table" and self._mode == "table":
            if self._table_rows:
                rows = self._table_rows[:MAX_TABLE_ROWS]
                width = max(len(r) for r in rows)
                for r in rows:
                    while len(r) < width:
                        r.append("")
                self.blocks.append(
                    {
                        "type": "table",
                        "caption": sanitize_inline_html("".join(self._table_caption).strip()),
                        "has_header": self._table_has_header,
                        "bordered": self._table_bordered,
                        "striped": self._table_striped,
                        "compact": self._table_compact,
                        "rows": rows,
                    }
                )
            self._mode = None
            self._table_rows = []
            self._table_caption = []
            return

        if lower == "figcaption" and self._in_figcaption:
            self._in_figcaption = False
            return

        if lower in {"figure", "tg-collage", "tg-slideshow"} and self._mode == "figure":
            caption = sanitize_inline_html("".join(self._figure_caption).strip())
            credit = sanitize_inline_html("".join(self._credit_buf).strip())
            if self._figure_media:
                if self._figure_kind == "single" and len(self._figure_media) == 1:
                    first = self._figure_media[0]
                    self.blocks.append(
                        {
                            "type": first["kind"],
                            "media_id": first["media_id"],
                            "url": first["url"],
                            "caption": caption,
                            "credit": credit,
                            "spoiler": first["spoiler"],
                        }
                    )
                else:
                    block_type = "slideshow" if self._figure_kind == "slideshow" else "collage"
                    self.blocks.append(
                        {"type": block_type, "caption": caption, "credit": credit, "items": self._figure_media}
                    )
            self._mode = None
            self._figure_media = []
            self._figure_caption = []
            self._credit_buf = []
            return

        if lower == "tg-button" and self._in_button:
            label = "".join(self._btn_buf).strip()
            if label and len(self._btn_items) < MAX_BUTTONS_PER_ROW:
                self._current_btn["text"] = label
                self._btn_items.append(self._current_btn)
            self._in_button = False
            self._btn_buf = []
            self._current_btn = {}
            return

        if lower == "tg-button-row" and self._mode == "buttons":
            if self._btn_items:
                self.blocks.append({"type": "buttons", "align": self._btn_align, "buttons": self._btn_items})
            self._mode = None
            self._btn_items = []
            return

        if lower in _INLINE_HTML_TAGS:
            buf = self._target_inline_buf()
            if buf is not None:
                buf.append(self._serialize_inline_close(lower))

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._mode in {"code", "math"}:
            self._code_buf.append(data)
            return
        if self._in_button:
            self._btn_buf.append(data)
            return
        buf = self._target_inline_buf()
        if buf is not None:
            buf.append(html.escape(data, quote=False))
            return
        # Текст вне блочных тегов собираем в обычный абзац
        if data.strip():
            self._mode = "paragraph"
            self._buf = [html.escape(data, quote=False)]

    def finalize(self) -> list[dict[str, Any]]:
        self._flush_loose_paragraph()
        return self.blocks


def _parse_html(raw_text: str, warnings: list[str]) -> list[dict[str, Any]]:
    parser = _RichHtmlBlockParser(warnings)
    parser.feed(raw_text)
    parser.close()
    return parser.finalize()


def parse_markup_to_blocks(raw_text: str, *, fmt: str = "auto") -> ImportResult:
    """Разбирает Markdown или HTML в массив редактируемых блоков статьи."""
    normalized_fmt = fmt.strip().lower()
    if normalized_fmt not in SUPPORTED_IMPORT_FORMATS:
        raise ValidationError("Неподдерживаемый формат импорта (допустимы: auto, markdown, html)")

    cleaned = raw_text.strip()
    if not cleaned:
        raise ValidationError("Вставьте текст с разметкой для импорта")
    if len(cleaned) > MAX_IMPORT_RAW_CHARS:
        raise ValidationError(f"Текст слишком большой: максимум {MAX_IMPORT_RAW_CHARS:,} символов".replace(",", " "))

    detected = detect_markup_format(cleaned) if normalized_fmt == "auto" else normalized_fmt
    warnings: list[str] = []

    blocks = _parse_html(cleaned, warnings) if detected == "html" else _parse_markdown(cleaned, warnings)
    if not blocks:
        raise ValidationError("Не удалось распознать ни одного непустого блока. Проверьте разметку.")

    if len(blocks) > RICH_MESSAGE_MAX_BLOCKS:
        warnings.append(
            f"Импортировано блоков: {len(blocks)} (лимит Telegram — {RICH_MESSAGE_MAX_BLOCKS}; перед публикацией сократите статью)."
        )

    return ImportResult(
        blocks=blocks,
        detected_format=detected,
        suggested_title=_extract_suggested_title(blocks),
        warnings=warnings,
    )