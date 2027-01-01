"""Компилятор блоков статьи в Telegram Rich HTML + подстановка умных переменных {{var}}."""

import html
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Final
from urllib.parse import urlparse

from config import (
    ALLOWED_BUTTON_ALIGNS,
    ALLOWED_BUTTON_STYLES,
    ALLOWED_BUTTON_TYPES,
    ALLOWED_CODE_LANGUAGES,
    ALLOWED_EXTERNAL_MEDIA_SCHEMES,
    ALLOWED_LIST_TYPES,
    ALLOWED_URL_SCHEMES,
    MAX_BUTTONS_PER_ROW,
    MAX_TABLE_COLS,
    MAX_TABLE_ROWS,
    MEDIA_ID_MAX_LEN,
    RICH_MESSAGE_MAX_BLOCKS,
    RICH_MESSAGE_MAX_CHARS,
    RICH_MESSAGE_MAX_MEDIA,
)
from exceptions import ValidationError

ANCHOR_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MEDIA_ID_PATTERN: Final[re.Pattern[str]] = re.compile(rf"^[A-Za-z0-9_-]{{1,{MEDIA_ID_MAX_LEN}}}$")
TIME_FORMAT_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[rwDdTt]{1,4}$")
EMOJI_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^\d{1,25}$")
TAG_STRIP_PATTERN: Final[re.Pattern[str]] = re.compile(r"<[^>]+>")
VAR_PLACEHOLDER_PATTERN: Final[re.Pattern[str]] = re.compile(r"\{\{([A-Za-z0-9_]{1,40})\}\}")

INLINE_TAG_ALIASES: Final[dict[str, str]] = {
    "b": "b", "strong": "b", "i": "i", "em": "i", "u": "u", "ins": "u",
    "s": "s", "strike": "s", "del": "s", "code": "code", "mark": "mark",
    "sub": "sub", "sup": "sup", "tg-spoiler": "tg-spoiler", "tg-math": "tg-math",
    "tg-time": "tg-time", "tg-emoji": "tg-emoji", "a": "a",
}
VOID_INLINE_TAGS: Final[frozenset[str]] = frozenset({"br"})
ALLOWED_TIME_UPPER_LIMIT: Final[int] = 2_147_483_647
SINGLE_MEDIA_TYPES: Final[frozenset[str]] = frozenset({"photo", "video", "animation", "audio", "document"})
SLIDESHOW_ALLOWED_TYPES: Final[frozenset[str]] = frozenset({"photo", "video", "animation"})


@dataclass(frozen=True, slots=True)
class MediaRef:
    id: str
    media_kind: str


@dataclass(slots=True)
class CompiledArticle:
    html: str
    plain_text_len: int
    block_count: int
    media_refs: list[MediaRef] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _is_safe_url(raw_url: str, *, allow_anchor: bool = False, allow_media_only: bool = False) -> bool:
    url = raw_url.strip()
    if not url:
        return False
    if allow_anchor and url.startswith("#"):
        return bool(ANCHOR_PATTERN.match(url[1:]))
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    if allow_media_only:
        return scheme in ALLOWED_EXTERNAL_MEDIA_SCHEMES and bool(parsed.netloc)
    if scheme not in ALLOWED_URL_SCHEMES:
        return False
    if scheme in {"http", "https"}:
        return bool(parsed.netloc)
    return bool(parsed.path or parsed.netloc)


def _escape_attr(value: str) -> str:
    return html.escape(value, quote=True)


def _escape_text(value: str) -> str:
    return html.escape(value, quote=False)


def _apply_vars_to_text(raw: str, variables: dict[str, str], *, escape_html: bool = True) -> str:
    if not raw or not variables or "{{" not in raw:
        return raw

    def repl(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in variables:
            return match.group(0)
        val = str(variables[key])
        return html.escape(val, quote=False) if escape_html else val

    return VAR_PLACEHOLDER_PATTERN.sub(repl, raw)


def substitute_variables_in_blocks(
    blocks: list[dict[str, Any]], variables: dict[str, str]
) -> list[dict[str, Any]]:
    """Подставляет известные переменные {{key}} в копии блоков, не затрагивая блоки code и math."""
    if not variables:
        return blocks
    result: list[dict[str, Any]] = []
    for raw_block in blocks:
        if not isinstance(raw_block, dict):
            result.append(raw_block)
            continue
        btype = str(raw_block.get("type", ""))
        if btype in {"code", "math"}:
            result.append(raw_block)
            continue

        block = dict(raw_block)
        for text_key in ("text", "summary", "credit", "caption"):
            if isinstance(block.get(text_key), str):
                block[text_key] = _apply_vars_to_text(block[text_key], variables, escape_html=True)

        if isinstance(block.get("url"), str):
            block["url"] = _apply_vars_to_text(block["url"], variables, escape_html=False)

        if btype in {"bullet_list", "ordered_list"} and isinstance(block.get("items"), list):
            block["items"] = [
                _apply_vars_to_text(str(it), variables, escape_html=True) if not isinstance(it, dict) else it
                for it in block["items"]
            ]
        elif btype == "checklist" and isinstance(block.get("items"), list):
            block["items"] = [
                {**it, "text": _apply_vars_to_text(str(it.get("text", "")), variables, escape_html=True)}
                if isinstance(it, dict)
                else it
                for it in block["items"]
            ]
        elif btype == "table" and isinstance(block.get("rows"), list):
            block["rows"] = [
                [_apply_vars_to_text(str(cell), variables, escape_html=True) for cell in row]
                if isinstance(row, list)
                else row
                for row in block["rows"]
            ]
        elif btype == "buttons" and isinstance(block.get("buttons"), list):
            block["buttons"] = [
                {
                    **btn,
                    "text": _apply_vars_to_text(str(btn.get("text", "")), variables, escape_html=False),
                    "value": _apply_vars_to_text(str(btn.get("value", "")), variables, escape_html=False),
                }
                if isinstance(btn, dict)
                else btn
                for btn in block["buttons"]
            ]

        result.append(block)
    return result


class _TelegramInlineSanitizer(HTMLParser):
    """Пропускает только безопасное инлайн-подмножество Telegram Rich HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower in VOID_INLINE_TAGS:
            self._parts.append("<br/>")
            return
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        canonical = "tg-spoiler" if (lower == "span" and "tg-spoiler" in attr_map.get("class", "").split()) else INLINE_TAG_ALIASES.get(lower, "")
        if not canonical:
            return
        rendered_attrs = ""
        if canonical == "a":
            href = attr_map.get("href", "").strip()
            if not _is_safe_url(href, allow_anchor=True):
                return
            rendered_attrs = f' href="{_escape_attr(href)}"'
        elif canonical == "tg-time":
            unix_str = attr_map.get("unix", "").strip()
            fmt = attr_map.get("format", "").strip()
            if not unix_str.isdigit() or int(unix_str) > ALLOWED_TIME_UPPER_LIMIT:
                return
            rendered_attrs = f' unix="{unix_str}"'
            if fmt and TIME_FORMAT_PATTERN.match(fmt):
                rendered_attrs += f' format="{fmt}"'
        elif canonical == "tg-emoji":
            emoji_id = attr_map.get("emoji-id", "").strip()
            if not EMOJI_ID_PATTERN.match(emoji_id):
                return
            rendered_attrs = f' emoji-id="{emoji_id}"'
        self._parts.append(f"<{canonical}{rendered_attrs}>")
        self._stack.append(canonical)

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        canonical = "tg-spoiler" if lower == "span" else INLINE_TAG_ALIASES.get(lower, "")
        if not canonical or canonical not in self._stack:
            return
        while self._stack:
            opened = self._stack.pop()
            self._parts.append(f"</{opened}>")
            if opened == canonical:
                break

    def handle_data(self, data: str) -> None:
        self._parts.append(_escape_text(data))

    def get_html(self) -> str:
        while self._stack:
            self._parts.append(f"</{self._stack.pop()}>")
        return "".join(self._parts)


def sanitize_inline_html(raw: str) -> str:
    if not raw:
        return ""
    sanitizer = _TelegramInlineSanitizer()
    sanitizer.feed(raw)
    sanitizer.close()
    return sanitizer.get_html()


def _estimate_plain_text_len(rich_html: str) -> int:
    text = re.sub(r"<br\s*/?>", "\n", rich_html)
    return len(html.unescape(TAG_STRIP_PATTERN.sub("", text)))


def collect_media_ids(blocks: list[dict[str, Any]]) -> list[str]:
    ids: list[str] = []
    for block in blocks:
        btype = str(block.get("type", ""))
        if btype in SINGLE_MEDIA_TYPES:
            mid = str(block.get("media_id", "")).strip()
            if mid:
                ids.append(mid)
        elif btype in {"collage", "slideshow"}:
            for item in block.get("items", []):
                if isinstance(item, dict):
                    mid = str(item.get("media_id", "")).strip()
                    if mid:
                        ids.append(mid)
    return list(dict.fromkeys(ids))


def _resolve_media_src(
    *, media_id: str, external_url: str, expected_kind: str,
    media_lookup: dict[str, dict[str, Any]], media_refs: dict[str, MediaRef],
) -> tuple[str, str]:
    if media_id:
        if not MEDIA_ID_PATTERN.match(media_id):
            raise ValidationError(f"Некорректный идентификатор медиа: {media_id}")
        asset = media_lookup.get(media_id)
        if asset is None:
            raise ValidationError(f"Медиафайл '{media_id}' не найден в вашей медиатеке")
        kind = str(asset["media_kind"])
        if expected_kind != "any" and kind != expected_kind:
            raise ValidationError(f"Ожидался тип медиа '{expected_kind}', получен '{kind}'")
        media_refs.setdefault(media_id, MediaRef(id=media_id, media_kind=kind))
        scheme_kind = "video" if kind == "animation" else kind
        return f"tg://{scheme_kind}?id={media_id}", kind

    if external_url:
        if not _is_safe_url(external_url, allow_media_only=True):
            raise ValidationError(f"Недопустимый URL медиа: {external_url}")
        return external_url.strip(), expected_kind

    raise ValidationError("Для медиаблока выберите файл из медиатеки или укажите HTTPS URL")


def _render_single_media_tag(src: str, kind: str, *, spoiler: bool = False) -> str:
    safe_src = _escape_attr(src)
    spoiler_attr = " tg-spoiler" if spoiler else ""
    if kind == "photo":
        return f'<img src="{safe_src}"{spoiler_attr}/>'
    if kind in {"video", "animation"}:
        return f'<video src="{safe_src}"{spoiler_attr}></video>'
    if kind == "audio":
        return f'<audio src="{safe_src}"></audio>'
    if kind == "document":
        return f'<tg-document src="{safe_src}"/>'
    raise ValidationError(f"Неподдерживаемый тип медиа: {kind}")


def _render_caption(caption: str, credit: str) -> str:
    clean_caption = sanitize_inline_html(caption.strip())
    clean_credit = sanitize_inline_html(credit.strip())
    if not clean_caption and not clean_credit:
        return ""
    credit_html = f"<cite>{clean_credit}</cite>" if clean_credit else ""
    return f"<figcaption>{clean_caption}{credit_html}</figcaption>"


def _compile_button_row(block: dict[str, Any], target: str, warnings: list[str]) -> str:
    align = str(block.get("align", "center")).lower()
    if align not in ALLOWED_BUTTON_ALIGNS:
        align = "center"
    buttons = block.get("buttons", [])
    if not isinstance(buttons, list) or not buttons:
        return ""
    if len(buttons) > MAX_BUTTONS_PER_ROW:
        raise ValidationError(f"В одном ряду допускается не более {MAX_BUTTONS_PER_ROW} кнопок")

    rendered: list[str] = []
    for btn in buttons:
        if not isinstance(btn, dict):
            continue
        label = _escape_text(str(btn.get("text", "")).strip())
        if not label:
            raise ValidationError("Текст кнопки не может быть пустым")
        btype = str(btn.get("button_type", "url")).strip()
        if btype not in ALLOWED_BUTTON_TYPES:
            raise ValidationError(f"Неподдерживаемый тип кнопки: {btype}")
        style = str(btn.get("style", "default")).strip()
        style_attr = f' style="{style}"' if style in ALLOWED_BUTTON_STYLES and style != "default" else ""

        if btype == "url":
            url = str(btn.get("value", "")).strip()
            if not _is_safe_url(url):
                raise ValidationError(f"Некорректный URL в кнопке '{label}'")
            rendered.append(f'<tg-button type="url"{style_attr} url="{_escape_attr(url)}">{label}</tg-button>')
        elif btype == "web_app":
            url = str(btn.get("value", "")).strip()
            if not url.startswith("https://"):
                raise ValidationError(f"Кнопка Mini App '{label}' требует HTTPS URL")
            if target == "channel":
                warnings.append(f"Кнопка Mini App «{btn.get('text', '')}» работает только в личных чатах — в канале Telegram её отклонит.")
            rendered.append(f'<tg-button type="web_app"{style_attr} url="{_escape_attr(url)}">{label}</tg-button>')
        elif btype == "copy_text":
            val = str(btn.get("value", "")).strip()
            if not val:
                raise ValidationError(f"Укажите текст для копирования в кнопке '{label}'")
            rendered.append(f'<tg-button type="copy_text"{style_attr} text="{_escape_attr(val)}">{label}</tg-button>')
        elif btype in {"switch_inline_query", "switch_inline_query_current_chat"}:
            rendered.append(f'<tg-button type="{btype}"{style_attr} query="{_escape_attr(str(btn.get("value", "")))}">{label}</tg-button>')
        elif btype == "disabled":
            rendered.append(f'<tg-button type="disabled"{style_attr}>{label}</tg-button>')

    return f'<tg-button-row align="{align}">{"".join(rendered)}</tg-button-row>' if rendered else ""


def _compile_table(block: dict[str, Any]) -> tuple[str, int]:
    rows = block.get("rows", [])
    if not isinstance(rows, list) or not rows:
        return "", 0
    if len(rows) > MAX_TABLE_ROWS:
        raise ValidationError(f"В таблице допускается не более {MAX_TABLE_ROWS} строк")
    attrs = [name for name, default in (("bordered", True), ("striped", True), ("compact", False)) if block.get(name, default)]
    parts = [f"<table{(' ' + ' '.join(attrs)) if attrs else ''}>"]
    caption = sanitize_inline_html(str(block.get("caption", "")).strip())
    if caption:
        parts.append(f"<caption>{caption}</caption>")
    has_header = bool(block.get("has_header", True))
    for r_idx, row in enumerate(rows):
        if not isinstance(row, list):
            continue
        if len(row) > MAX_TABLE_COLS:
            raise ValidationError(f"В таблице допускается не более {MAX_TABLE_COLS} столбцов")
        tag = "th" if (r_idx == 0 and has_header) else "td"
        parts.append(f"<tr>{''.join(f'<{tag}>{sanitize_inline_html(str(c))}</{tag}>' for c in row)}</tr>")
    parts.append("</table>")
    return "".join(parts), 1 + len(rows)


def compile_article_to_rich_html(
    blocks: list[dict[str, Any]],
    media_lookup: dict[str, dict[str, Any]],
    *,
    target: str = "private",
    variables: dict[str, str] | None = None,
) -> CompiledArticle:
    """Компилирует массив блоков статьи в валидный Telegram Rich HTML с подстановкой переменных."""
    if not isinstance(blocks, list) or not blocks:
        raise ValidationError("Статья должна содержать хотя бы один блок")

    prepared_blocks = substitute_variables_in_blocks(blocks, variables) if variables else blocks

    html_parts: list[str] = []
    media_refs: dict[str, MediaRef] = {}
    warnings: list[str] = []
    block_count = 0

    for idx, block in enumerate(prepared_blocks, start=1):
        if not isinstance(block, dict):
            raise ValidationError(f"Блок #{idx} имеет некорректный формат")
        btype = str(block.get("type", "")).strip()

        if btype == "heading":
            level = max(1, min(6, int(block.get("level", 2))))
            text = sanitize_inline_html(str(block.get("text", "")).strip())
            if not text:
                continue
            anchor = str(block.get("anchor", "")).strip()
            if anchor:
                if not ANCHOR_PATTERN.match(anchor):
                    raise ValidationError(f"Некорректный якорь '{anchor}'")
                html_parts.append(f'<a name="{anchor}"></a>')
                block_count += 1
            html_parts.append(f"<h{level}>{text}</h{level}>")
            block_count += 1
        elif btype == "paragraph":
            text = sanitize_inline_html(str(block.get("text", "")).strip())
            if text:
                html_parts.append(f"<p>{text}</p>")
                block_count += 1
        elif btype in {"blockquote", "expandable_blockquote"}:
            text = sanitize_inline_html(str(block.get("text", "")).strip())
            if not text:
                continue
            credit = sanitize_inline_html(str(block.get("credit", "")).strip())
            open_tag = "<blockquote expandable>" if btype == "expandable_blockquote" else "<blockquote>"
            html_parts.append(f"{open_tag}<p>{text}</p>{f'<cite>{credit}</cite>' if credit else ''}</blockquote>")
            block_count += 2
        elif btype == "pullquote":
            text = sanitize_inline_html(str(block.get("text", "")).strip())
            if text:
                credit = sanitize_inline_html(str(block.get("credit", "")).strip())
                html_parts.append(f"<aside>{text}{f'<cite>{credit}</cite>' if credit else ''}</aside>")
                block_count += 1
        elif btype == "details":
            summary = sanitize_inline_html(str(block.get("summary", "")).strip())
            body = sanitize_inline_html(str(block.get("text", "")).strip())
            if summary and body:
                html_parts.append(f"<details{' open' if block.get('is_open') else ''}><summary>{summary}</summary><p>{body}</p></details>")
                block_count += 2
        elif btype in {"bullet_list", "ordered_list", "checklist"}:
            items = block.get("items", [])
            if not isinstance(items, list) or not items:
                continue
            rendered: list[str] = []
            for item in items:
                it_text = sanitize_inline_html(str(item.get("text", "") if isinstance(item, dict) else item).strip())
                if not it_text:
                    continue
                if btype == "checklist":
                    checked = " checked" if (isinstance(item, dict) and item.get("checked")) else ""
                    rendered.append(f'<li><input type="checkbox"{checked}/> {it_text}</li>')
                else:
                    rendered.append(f"<li>{it_text}</li>")
            if not rendered:
                continue
            if btype == "ordered_list":
                lattrs: list[str] = []
                start = block.get("start")
                if start is not None and str(start).isdigit() and int(start) > 1:
                    lattrs.append(f'start="{int(start)}"')
                lt = str(block.get("list_type", "1"))
                if lt in ALLOWED_LIST_TYPES and lt != "1":
                    lattrs.append(f'type="{lt}"')
                if block.get("reversed"):
                    lattrs.append("reversed")
                html_parts.append(f"<ol{(' ' + ' '.join(lattrs)) if lattrs else ''}>{''.join(rendered)}</ol>")
            else:
                html_parts.append(f"<ul>{''.join(rendered)}</ul>")
            block_count += 1 + len(rendered)
        elif btype == "code":
            code_text = str(block.get("code", ""))
            if code_text.strip():
                lang = str(block.get("language", "")).strip().lower()
                lang = lang if lang in ALLOWED_CODE_LANGUAGES else ""
                esc = _escape_text(code_text)
                html_parts.append(f'<pre><code class="language-{lang}">{esc}</code></pre>' if lang else f"<pre>{esc}</pre>")
                block_count += 1
        elif btype == "math":
            expr = str(block.get("expression", "")).strip()
            if expr:
                html_parts.append(f"<tg-math-block>{_escape_text(expr)}</tg-math-block>")
                block_count += 1
        elif btype == "table":
            t_html, added = _compile_table(block)
            if t_html:
                html_parts.append(t_html)
                block_count += added
        elif btype in SINGLE_MEDIA_TYPES:
            src, kind = _resolve_media_src(
                media_id=str(block.get("media_id", "")).strip(),
                external_url=str(block.get("url", "")).strip(),
                expected_kind=btype,
                media_lookup=media_lookup,
                media_refs=media_refs,
            )
            spoiler = bool(block.get("spoiler", False)) and kind in {"photo", "video", "animation"}
            m_tag = _render_single_media_tag(src, kind, spoiler=spoiler)
            cap = _render_caption(str(block.get("caption", "")), str(block.get("credit", "")))
            html_parts.append(f"<figure>{m_tag}{cap}</figure>" if cap else m_tag)
            block_count += 1
        elif btype in {"collage", "slideshow"}:
            items = block.get("items", [])
            if not isinstance(items, list) or not items:
                continue
            tags: list[str] = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                ik = str(item.get("kind", "photo")).strip()
                if btype == "slideshow" and ik not in SLIDESHOW_ALLOWED_TYPES:
                    raise ValidationError("Слайд-шоу поддерживает только фото, видео и GIF-анимации")
                src, rk = _resolve_media_src(
                    media_id=str(item.get("media_id", "")).strip(),
                    external_url=str(item.get("url", "")).strip(),
                    expected_kind=ik,
                    media_lookup=media_lookup,
                    media_refs=media_refs,
                )
                if btype == "slideshow" and rk not in SLIDESHOW_ALLOWED_TYPES:
                    raise ValidationError("Слайд-шоу поддерживает только фото, видео и GIF-анимации")
                tags.append(_render_single_media_tag(src, rk, spoiler=bool(item.get("spoiler", False))))
            if tags:
                cap = _render_caption(str(block.get("caption", "")), str(block.get("credit", "")))
                wrap = "tg-collage" if btype == "collage" else "tg-slideshow"
                html_parts.append(f"<{wrap}>{''.join(tags)}{cap}</{wrap}>")
                block_count += 1 + len(tags)
        elif btype == "map":
            try:
                lat, lon, zoom = float(block.get("lat", 0)), float(block.get("long", 0)), int(block.get("zoom", 14))
            except (TypeError, ValueError) as exc:
                raise ValidationError("Некорректные координаты карты") from exc
            if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lon <= 180.0):
                raise ValidationError("Координаты карты вне диапазона")
            html_parts.append(f'<tg-map lat="{lat:.6f}" long="{lon:.6f}" zoom="{max(0, min(24, zoom))}"/>')
            block_count += 1
        elif btype == "buttons":
            row_html = _compile_button_row(block, target, warnings)
            if row_html:
                html_parts.append(row_html)
                block_count += 1
        elif btype == "divider":
            html_parts.append("<hr/>")
            block_count += 1
        elif btype == "footer":
            text = sanitize_inline_html(str(block.get("text", "")).strip())
            if text:
                html_parts.append(f"<footer>{text}</footer>")
                block_count += 1
        else:
            raise ValidationError(f"Неизвестный тип блока: {btype}")

    if not html_parts:
        raise ValidationError("Статья не содержит непустых блоков для публикации")

    final_html = "\n".join(html_parts)
    plain_len = _estimate_plain_text_len(final_html)
    media_list = list(media_refs.values())
    if plain_len > RICH_MESSAGE_MAX_CHARS:
        raise ValidationError(f"Превышен лимит Telegram: {plain_len} / {RICH_MESSAGE_MAX_CHARS} символов")
    if block_count > RICH_MESSAGE_MAX_BLOCKS:
        raise ValidationError(f"Превышен лимит Telegram: {block_count} / {RICH_MESSAGE_MAX_BLOCKS} блоков")
    if len(media_list) > RICH_MESSAGE_MAX_MEDIA:
        raise ValidationError(f"Превышен лимит Telegram: {len(media_list)} / {RICH_MESSAGE_MAX_MEDIA} медиафайлов")
    if "tg-emoji" in final_html and target == "channel":
        warnings.append("Custom emoji в каналах доступны только ботам с дополнительным username на Fragment.")

    return CompiledArticle(html=final_html, plain_text_len=plain_len, block_count=block_count, media_refs=media_list, warnings=warnings)