"""Импорт статей из URL (Telegraph + trafilatura с защитой от SSRF), документов и голосовых заметок."""

import asyncio
import html
import ipaddress
import json
import logging
import re
import socket
from html.parser import HTMLParser
from typing import Final
from urllib.parse import quote, urljoin, urlparse

import aiohttp

from config import (
    DEFAULT_STORAGE_USER_AGENT,
    MAX_IMPORT_RAW_CHARS,
    MIN_TRAFILATURA_CHARS,
    TRANSCRIPTION_MAX_ERROR_CHARS,
    TRANSCRIPTION_TEMPERATURE,
    URL_FETCH_CHUNK_BYTES,
    URL_FETCH_MAX_BYTES,
    URL_FETCH_MAX_REDIRECTS,
    URL_FETCH_TIMEOUT_SECONDS,
    VOICE_MAX_BYTES,
    Settings,
)
from exceptions import AppError, ValidationError
from importer import ImportResult, parse_markup_to_blocks

try:
    import trafilatura as _trafilatura
except ImportError:  # pragma: no cover - fallback на встроенный парсер, если пакет не установлен
    _trafilatura = None

logger = logging.getLogger(__name__)

_TELEGRAPH_HOST_SET: Final[frozenset[str]] = frozenset({"telegra.ph", "www.telegra.ph"})
_LOCAL_HOSTS: Final[frozenset[str]] = frozenset({"localhost", "127.0.0.1", "::1"})
_NOISE_TAGS: Final[frozenset[str]] = frozenset(
    {"script", "style", "noscript", "template", "head", "nav", "header", "footer", "aside", "form", "svg", "iframe"}
)
_KEEP_CONTENT_TAGS: Final[frozenset[str]] = frozenset(
    {
        "h1", "h2", "h3", "h4", "h5", "h6", "p", "br", "hr",
        "blockquote", "pre", "code", "ul", "ol", "li",
        "table", "caption", "tr", "th", "td", "figure", "figcaption",
        "b", "strong", "i", "em", "u", "s", "del", "mark", "a", "img",
    }
)

_SINGLE_URL_MESSAGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(https?://[^\s<>\"']+)(?:\s+([^\r\n]{1,160}))?\s*$",
    re.IGNORECASE,
)
_META_CHARSET_RE: Final[re.Pattern[str]] = re.compile(
    br"<meta[^>]+charset\s*=\s*['\"]?([A-Za-z0-9._-]+)",
    re.IGNORECASE,
)
_OUTER_MD_FENCE_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*```(?:markdown|md)?\s*\r?\n(.*?)\r?\n```\s*$",
    re.IGNORECASE | re.DOTALL,
)
_MD_TARGET_RE: Final[re.Pattern[str]] = re.compile(r"(!?\[[^\]]*\]\()([^)\s]+)(\))")
_MD_FENCE_TOGGLE_RE: Final[re.Pattern[str]] = re.compile(r"^\s*(?:`{3,}|~{3,})")
_SCHEME_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(?:https?|mailto|tel|tg|data):", re.IGNORECASE)

_VOICE_STRUCTURING_PROMPT: Final[str] = (
    "Ты редактор-вёрстальщик. Перед тобой дословная расшифровка голосовой заметки автора.\n"
    "Преврати её в чистый структурированный Markdown для статьи:\n"
    "1. Сохраняй голос, смысл и формулировки автора — НЕ придумывай факты и НЕ добавляй «ИИ-воду».\n"
    "2. Убери явные слова-паразиты и повторы, расставь аккуратную пунктуацию.\n"
    "3. Начни с заголовка `# Название`, затем короткий лид-абзац.\n"
    "4. Разбей на логические разделы `##`, списки `-` / `1.`, чек-листы `- [ ]` (если автор перечисляет задачи) и цитаты `>` для ярких тезисов.\n"
    "5. Верни ТОЛЬКО готовый Markdown без пояснений и без внешней обёртки ```markdown."
)


def extract_import_url_and_title(raw_text: str) -> tuple[str, str] | None:
    """Извлекает одиночную http/https ссылку и опциональный пользовательский заголовок из сообщения."""
    match = _SINGLE_URL_MESSAGE_RE.match(raw_text or "")
    if not match:
        return None
    url = match.group(1).rstrip(".,;:")
    custom_title = (match.group(2) or "").strip()
    if "http://" in custom_title.lower() or "https://" in custom_title.lower():
        return None
    parsed = urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return None
    return url, custom_title


def decode_uploaded_text(raw_bytes: bytes, declared_charset: str | None = None) -> str:
    """Аккуратно декодирует текст документа или веб-страницы (UTF-8 / meta charset / cp1251 fallback)."""
    candidates: list[str] = []
    if declared_charset:
        candidates.append(declared_charset.strip())
    candidates.append("utf-8-sig")

    meta_match = _META_CHARSET_RE.search(raw_bytes[:2048])
    if meta_match:
        candidates.append(meta_match.group(1).decode("ascii", errors="ignore").strip())

    candidates.append("cp1251")

    seen: set[str] = set()
    for enc in candidates:
        lower = enc.lower()
        if not lower or lower in seen:
            continue
        seen.add(lower)
        try:
            return raw_bytes.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _strip_outer_markdown_fence(text: str) -> str:
    match = _OUTER_MD_FENCE_RE.match(text or "")
    return match.group(1).strip() if match else (text or "").strip()


def _resolve_relative_markdown_urls(md_text: str, base_url: str) -> str:
    """Приводит относительные ссылки и картинки в Markdown к абсолютным URL вне блоков кода."""
    in_fence = False
    out_lines: list[str] = []

    def _replace_target(match: re.Match[str]) -> str:
        prefix, target, suffix = match.group(1), match.group(2).strip(), match.group(3)
        if not target or target.startswith("#") or _SCHEME_PREFIX_RE.match(target):
            return match.group(0)
        return f"{prefix}{urljoin(base_url, target)}{suffix}"

    for line in md_text.splitlines():
        if _MD_FENCE_TOGGLE_RE.match(line):
            in_fence = not in_fence
            out_lines.append(line)
            continue
        out_lines.append(line if in_fence else _MD_TARGET_RE.sub(_replace_target, line))
    return "\n".join(out_lines)


def _is_public_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


async def _assert_safe_public_url(raw_url: str, blocked_hosts: frozenset[str] = frozenset()) -> str:
    url = raw_url.strip()
    parsed = urlparse(url)
    if parsed.scheme.lower() not in {"https", "http"} or not parsed.hostname:
        raise ValidationError("Поддерживаются только публичные http/https ссылки")
    host = parsed.hostname.lower()
    if host in _LOCAL_HOSTS or host.endswith(".local") or host in blocked_hosts:
        raise ValidationError("Доступ к локальным или служебным адресам запрещён")

    loop = asyncio.get_running_loop()
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValidationError(f"Не удалось разрешить домен {host}") from exc

    if not infos:
        raise ValidationError("Не удалось определить IP-адрес сайта")
    for info in infos:
        if not _is_public_ip(info[4][0]):
            raise ValidationError("Ссылки на внутренние или приватные сети запрещены")
    return url


class _ArticleHtmlExtractor(HTMLParser):
    """Fallback-экстрактор заголовка и основного контента <article>/<main>/<body> без шума."""

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self._base_url = base_url
        self._noise_depth = 0
        self._in_title = False
        self._title_parts: list[str] = []
        self._in_article_depth = 0
        self._in_main_depth = 0
        self._in_body_depth = 0
        self._article_parts: list[str] = []
        self._main_parts: list[str] = []
        self._body_parts: list[str] = []

    def _active_buffers(self) -> list[list[str]]:
        bufs: list[list[str]] = []
        if self._in_article_depth > 0:
            bufs.append(self._article_parts)
        if self._in_main_depth > 0:
            bufs.append(self._main_parts)
        if self._in_body_depth > 0:
            bufs.append(self._body_parts)
        return bufs

    def _append_all(self, chunk: str) -> None:
        for buf in self._active_buffers():
            buf.append(chunk)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower == "title":
            self._in_title = True
            return
        if lower in _NOISE_TAGS:
            self._noise_depth += 1
            return
        if self._noise_depth > 0:
            return
        if lower == "article":
            self._in_article_depth += 1
        elif lower == "main":
            self._in_main_depth += 1
        elif lower == "body":
            self._in_body_depth += 1

        if lower not in _KEEP_CONTENT_TAGS:
            return

        amap = {k.lower(): (v or "") for k, v in attrs}
        attr_str = ""
        if lower == "a" and amap.get("href"):
            abs_href = urljoin(self._base_url, amap["href"].strip())
            attr_str = f' href="{html.escape(abs_href, quote=True)}"'
        elif lower == "img":
            raw_src = (amap.get("src") or amap.get("data-src") or "").strip()
            if not raw_src or raw_src.startswith("data:"):
                return
            abs_src = urljoin(self._base_url, raw_src)
            attr_str = f' src="{html.escape(abs_src, quote=True)}"'
        elif lower == "code" and amap.get("class"):
            attr_str = f' class="{html.escape(amap["class"], quote=True)}"'

        self._append_all(f"<{lower}{attr_str}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        lower = tag.lower()
        if lower not in {"br", "hr", "img"}:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower == "title":
            self._in_title = False
            return
        if lower in _NOISE_TAGS:
            self._noise_depth = max(0, self._noise_depth - 1)
            return
        if self._noise_depth > 0:
            return
        if lower in _KEEP_CONTENT_TAGS and lower not in {"br", "hr", "img"}:
            self._append_all(f"</{lower}>")
        if lower == "article":
            self._in_article_depth = max(0, self._in_article_depth - 1)
        elif lower == "main":
            self._in_main_depth = max(0, self._in_main_depth - 1)
        elif lower == "body":
            self._in_body_depth = max(0, self._in_body_depth - 1)

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)
            return
        if self._noise_depth > 0:
            return
        self._append_all(html.escape(data, quote=False))

    def get_extracted(self) -> tuple[str, str]:
        page_title = "".join(self._title_parts).strip()
        raw_html = "".join(self._article_parts or self._main_parts or self._body_parts)
        return page_title, raw_html


def _telegraph_nodes_to_html(nodes: list, base_url: str = "https://telegra.ph") -> str:
    parts: list[str] = []
    for node in nodes:
        if isinstance(node, str):
            parts.append(html.escape(node, quote=False))
            continue
        if not isinstance(node, dict):
            continue
        tag = str(node.get("tag", "")).lower()
        if tag == "h3":
            tag = "h2"
        elif tag == "h4":
            tag = "h3"
        attrs = node.get("attrs") or {}
        attr_str = ""
        if tag == "a" and attrs.get("href"):
            attr_str = f' href="{html.escape(urljoin(base_url, str(attrs["href"])), quote=True)}"'
        elif tag == "img" and attrs.get("src"):
            attr_str = f' src="{html.escape(urljoin(base_url, str(attrs["src"])), quote=True)}"'
        children = node.get("children") or []
        inner = _telegraph_nodes_to_html(children, base_url)
        if tag in {"br", "hr", "img"}:
            parts.append(f"<{tag}{attr_str}/>")
        elif tag in _KEEP_CONTENT_TAGS:
            parts.append(f"<{tag}{attr_str}>{inner}</{tag}>")
        else:
            parts.append(inner)
    return "".join(parts)


async def _fetch_safe_response(url: str, *, blocked_hosts: frozenset[str] = frozenset()) -> tuple[str, str, str | None, bytes]:
    current_url = await _assert_safe_public_url(url, blocked_hosts)
    timeout = aiohttp.ClientTimeout(total=float(URL_FETCH_TIMEOUT_SECONDS))
    headers = {
        "User-Agent": DEFAULT_STORAGE_USER_AGENT,
        "Accept": "text/html,text/markdown,text/plain,application/json;q=0.9",
    }

    async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
        for _ in range(URL_FETCH_MAX_REDIRECTS):
            async with session.get(current_url, allow_redirects=False) as resp:
                if resp.status in {301, 302, 303, 307, 308} and resp.headers.get("Location"):
                    next_url = urljoin(current_url, resp.headers["Location"])
                    current_url = await _assert_safe_public_url(next_url, blocked_hosts)
                    continue
                if resp.status >= 400:
                    raise AppError(
                        f"Сайт вернул ошибку HTTP {resp.status}",
                        status_code=502,
                        error_code="url_fetch_failed",
                    )
                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.content.iter_chunked(URL_FETCH_CHUNK_BYTES):
                    total += len(chunk)
                    if total > URL_FETCH_MAX_BYTES:
                        raise ValidationError("Страница слишком большая (лимит 2 МБ)")
                    chunks.append(chunk)
                ctype = (resp.headers.get("Content-Type") or "").lower()
                return current_url, ctype, resp.charset, b"".join(chunks)
    raise ValidationError("Слишком много перенаправлений по ссылке")


def _extract_with_trafilatura_sync(raw_html: str, final_url: str) -> tuple[str, str] | None:
    if _trafilatura is None:
        return None
    try:
        markdown = _trafilatura.extract(
            raw_html,
            url=final_url,
            output_format="markdown",
            include_comments=False,
            include_tables=True,
            include_images=True,
            include_links=True,
            include_formatting=True,
            favor_precision=False,
            with_metadata=False,
        )
    except Exception as exc:
        logger.debug("trafilatura.extract не смог разобрать %s: %s", final_url, exc)
        return None

    if not markdown or len(markdown.strip()) < MIN_TRAFILATURA_CHARS:
        return None

    title = ""
    try:
        meta = _trafilatura.extract_metadata(raw_html, default_url=final_url)
        title = (getattr(meta, "title", "") or "").strip() if meta is not None else ""
    except Exception as exc:
        logger.debug("trafilatura.extract_metadata (%s): %s", final_url, exc)

    resolved_md = _resolve_relative_markdown_urls(markdown.strip(), final_url)
    return title, resolved_md


async def extract_article_from_url(
    raw_url: str,
    *,
    blocked_hosts: frozenset[str] = frozenset(),
) -> ImportResult:
    """Скачивает статью по URL (Telegraph API, trafilatura или HTML fallback) и собирает блоки Articler."""
    parsed = urlparse(raw_url.strip())
    if parsed.hostname and parsed.hostname.lower() in _TELEGRAPH_HOST_SET and parsed.path.strip("/"):
        slug = parsed.path.strip("/")
        if "/" not in slug and ".." not in slug:
            api_url = f"https://api.telegra.ph/getPage/{quote(slug, safe='')}?return_content=true"
            try:
                _, _, charset, body = await _fetch_safe_response(api_url, blocked_hosts=blocked_hosts)
                payload = json.loads(decode_uploaded_text(body, charset))
                if payload.get("ok") and isinstance(payload.get("result"), dict):
                    page = payload["result"]
                    title = str(page.get("title") or "").strip()
                    content_html = _telegraph_nodes_to_html(page.get("content") or [])
                    if title:
                        content_html = f"<h1>{html.escape(title, quote=False)}</h1>\n{content_html}"
                    return parse_markup_to_blocks(content_html[:MAX_IMPORT_RAW_CHARS], fmt="html")
            except Exception as exc:
                logger.debug("Fallback с Telegraph API на HTML (%s): %s", slug, exc)

    final_url, ctype, declared_charset, raw_bytes = await _fetch_safe_response(
        raw_url,
        blocked_hosts=blocked_hosts,
    )
    text = decode_uploaded_text(raw_bytes, declared_charset)
    if "markdown" in ctype or final_url.lower().endswith((".md", ".markdown")):
        return parse_markup_to_blocks(
            _resolve_relative_markdown_urls(text[:MAX_IMPORT_RAW_CHARS], final_url),
            fmt="markdown",
        )

    trafilatura_res = await asyncio.to_thread(_extract_with_trafilatura_sync, text, final_url)
    if trafilatura_res is not None:
        tf_title, tf_md = trafilatura_res
        if tf_title and not tf_md.lstrip().startswith("# "):
            tf_md = f"# {tf_title}\n\n{tf_md}"
        try:
            result = parse_markup_to_blocks(tf_md[:MAX_IMPORT_RAW_CHARS], fmt="markdown")
            if tf_title and (not result.suggested_title or result.suggested_title == "Импортированная статья"):
                result.suggested_title = tf_title[:160]
            return result
        except ValidationError as exc:
            logger.debug("Fallback с trafilatura на _ArticleHtmlExtractor (%s): %s", final_url, exc.message)

    extractor = _ArticleHtmlExtractor(final_url)
    extractor.feed(text)
    extractor.close()
    page_title, body_html = extractor.get_extracted()
    if not body_html.strip():
        raise ValidationError("Не удалось извлечь текст статьи со страницы")

    combined = (
        f"<h1>{html.escape(page_title, quote=False)}</h1>\n{body_html}"
        if page_title and "<h1" not in body_html[:400].lower()
        else body_html
    )
    result = parse_markup_to_blocks(combined[:MAX_IMPORT_RAW_CHARS], fmt="html")
    if page_title and (not result.suggested_title or result.suggested_title == "Импортированная статья"):
        result.suggested_title = page_title[:160]
    return result


async def transcribe_and_structure_voice(
    audio_bytes: bytes,
    filename: str,
    mime_type: str,
    settings: Settings,
) -> ImportResult:
    """Расшифровывает голосовую заметку через Whisper и структурирует её в готовые блоки Articler."""
    if not settings.transcription_api_key:
        raise ValidationError(
            "Голосовой импорт не настроен: добавьте TRANSCRIPTION_API_KEY в переменные окружения."
        )
    if not audio_bytes:
        raise ValidationError("Пустое голосовое сообщение")
    if len(audio_bytes) > VOICE_MAX_BYTES:
        raise ValidationError(f"Аудиофайл превышает лимит {VOICE_MAX_BYTES // (1024 * 1024)} МБ")

    api_base = settings.transcription_api_base.rstrip("/")
    headers = {"Authorization": f"Bearer {settings.transcription_api_key}"}
    timeout = aiohttp.ClientTimeout(total=float(settings.request_timeout_seconds))

    async with aiohttp.ClientSession(timeout=timeout) as session:
        form = aiohttp.FormData()
        form.add_field("file", audio_bytes, filename=filename, content_type=mime_type)
        form.add_field("model", settings.transcription_model)
        async with session.post(f"{api_base}/audio/transcriptions", data=form, headers=headers) as resp:
            if resp.status >= 400:
                detail = (await resp.text())[:TRANSCRIPTION_MAX_ERROR_CHARS]
                raise AppError(
                    f"Ошибка распознавания речи ({resp.status}): {detail}",
                    status_code=502,
                    error_code="transcription_failed",
                )
            tr_data = await resp.json()
            transcript = str(tr_data.get("text") or "").strip()

        if not transcript:
            raise ValidationError("Не удалось распознать речь в аудиозаписи")

        markdown_text = transcript
        if settings.structure_model:
            chat_payload = {
                "model": settings.structure_model,
                "temperature": TRANSCRIPTION_TEMPERATURE,
                "messages": [
                    {"role": "system", "content": _VOICE_STRUCTURING_PROMPT},
                    {"role": "user", "content": transcript},
                ],
            }
            async with session.post(
                f"{api_base}/chat/completions",
                json=chat_payload,
                headers={**headers, "Content-Type": "application/json"},
            ) as chat_resp:
                if chat_resp.status < 400:
                    chat_data = await chat_resp.json()
                    content = (
                        chat_data.get("choices", [{}])[0]
                        .get("message", {})
                        .get("content", "")
                    )
                    cleaned = _strip_outer_markdown_fence(str(content))
                    if cleaned:
                        markdown_text = cleaned
                else:
                    logger.warning(
                        "LLM структурирование вернуло HTTP %s, использую чистую расшифровку",
                        chat_resp.status,
                    )

    try:
        return parse_markup_to_blocks(markdown_text[:MAX_IMPORT_RAW_CHARS], fmt="markdown")
    except ValidationError:
        if markdown_text == transcript:
            raise
        logger.warning("Не удалось разобрать структурированный Markdown, откатываюсь к расшифровке")
        return parse_markup_to_blocks(transcript[:MAX_IMPORT_RAW_CHARS], fmt="markdown")