"""Рендер внешней read-only HTML-страницы согласования (/preview/shared_<token>) в швейцарском стиле."""

import html
import re
from html.parser import HTMLParser
from typing import Any, Final

from config import MAX_COMMENT_CHARS
from rich_html import _is_safe_url
from security import create_media_access_token

SHARE_CSP_HEADER: Final[str] = (
    "default-src 'none'; img-src 'self' https: data:; style-src 'unsafe-inline'; "
    "font-src 'self'; script-src 'unsafe-inline'; connect-src 'self'; "
    "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)

_SAFE_HTML_TAGS: Final[frozenset[str]] = frozenset(
    {
        "h1", "h2", "h3", "h4", "h5", "h6", "p", "br", "hr", "footer",
        "b", "i", "u", "s", "code", "pre", "mark", "sub", "sup",
        "blockquote", "cite", "aside", "details", "summary",
        "ul", "ol", "li", "table", "caption", "tr", "th", "td",
        "figure", "figcaption", "a",
    }
)
_VOID_TAGS: Final[frozenset[str]] = frozenset({"br", "hr"})
_TG_MEDIA_ID_RE: Final[re.Pattern[str]] = re.compile(r"^tg://(?:photo|video|audio|document)\?id=([A-Za-z0-9_-]+)$")
_REVIEW_LABELS: Final[dict[str, str]] = {
    "draft": "Черновик",
    "in_review": "На проверке",
    "changes_requested": "Нужны правки",
    "approved": "Согласовано",
}


class _RichToWebHtmlRenderer(HTMLParser):
    """Безопасно конвертирует скомпилированный Telegram Rich HTML в браузерный HTML с подписанными медиа-ссылками."""

    def __init__(self, *, media_lookup: dict[str, dict[str, Any]], owner_id: int, bot_token: str, media_ttl: int) -> None:
        super().__init__(convert_charrefs=True)
        self._media_lookup = media_lookup
        self._owner_id = owner_id
        self._bot_token = bot_token
        self._media_ttl = media_ttl
        self._parts: list[str] = []
        self._stack: list[str] = []
        self._in_btn_row = False
        self._in_btn = False
        self._btn_style = ""
        self._btn_buf: list[str] = []

    def _resolve_media_url(self, raw_src: str) -> tuple[str | None, str]:
        match = _TG_MEDIA_ID_RE.match(raw_src.strip())
        if match:
            mid = match.group(1)
            asset = self._media_lookup.get(mid)
            if not asset:
                return None, raw_src
            if asset.get("storage_key"):
                tok = create_media_access_token(mid, self._owner_id, self._bot_token, ttl_seconds=self._media_ttl)
                return f"/api/media/{mid}/file?token={tok}", str(asset.get("title") or mid)
            return None, str(asset.get("title") or "Медиафайл из Telegram")
        if _is_safe_url(raw_src, allow_media_only=True):
            return raw_src.strip(), ""
        return None, ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        amap = {k.lower(): ("" if v is None else v) for k, v in attrs}

        if lower == "tg-button-row":
            align = amap.get("align", "center")
            jc = "flex-start" if align == "left" else ("flex-end" if align == "right" else "center")
            self._parts.append(f'<div class="btn-row" style="justify-content:{jc}">')
            self._in_btn_row = True
            return
        if lower == "tg-button" and self._in_btn_row:
            self._in_btn = True
            self._btn_style = amap.get("style", "")
            self._btn_buf = []
            return
        if lower == "tg-collage" or lower == "tg-slideshow":
            label = "Коллаж" if lower == "tg-collage" else "Слайд-шоу"
            self._parts.append(f'<div class="media-group"><div class="media-group__label">{label}</div>')
            self._stack.append("div")
            return
        if lower == "tg-map":
            lat = html.escape(amap.get("lat", ""), quote=True)
            lon = html.escape(amap.get("long", ""), quote=True)
            zoom = html.escape(amap.get("zoom", ""), quote=True)
            self._parts.append(f'<div class="media-box">Карта: {lat}, {lon} (zoom {zoom})</div>')
            return
        if lower == "tg-spoiler":
            self._parts.append('<span class="spoiler">')
            self._stack.append("span")
            return
        if lower == "tg-math-block":
            self._parts.append("<pre><code>")
            self._stack.append("code")
            self._stack.append("pre")
            return
        if lower == "tg-math":
            self._parts.append("<code>")
            self._stack.append("code")
            return
        if lower == "img":
            url, alt = self._resolve_media_url(amap.get("src", ""))
            if url:
                self._parts.append(f'<img src="{html.escape(url, quote=True)}" alt="{html.escape(alt or "Изображение", quote=True)}" loading="lazy" />')
            else:
                self._parts.append(f'<div class="media-box">Фото: {html.escape(alt or "Telegram media")}</div>')
            return
        if lower in {"video", "audio", "tg-document"}:
            url, title = self._resolve_media_url(amap.get("src", ""))
            label = "Видео" if lower == "video" else ("Аудио" if lower == "audio" else "Документ")
            if url and lower in {"video", "audio"}:
                self._parts.append(f'<{lower} src="{html.escape(url, quote=True)}" controls preload="metadata"></{lower}>')
            else:
                self._parts.append(f'<div class="media-box">{label}: {html.escape(title or "Telegram media")}</div>')
            return
        if lower == "input" and amap.get("type", "").lower() == "checkbox":
            checked = " checked" if "checked" in amap else ""
            self._parts.append(f'<input type="checkbox" disabled{checked} />')
            return
        if lower in _VOID_TAGS:
            self._parts.append(f"<{lower}/>")
            return
        if lower not in _SAFE_HTML_TAGS:
            return

        rendered_attrs = ""
        if lower == "a":
            href = amap.get("href", "").strip()
            if _is_safe_url(href, allow_anchor=True):
                target = "" if href.startswith("#") else ' target="_blank" rel="noopener noreferrer"'
                rendered_attrs = f' href="{html.escape(href, quote=True)}"{target}'
            elif amap.get("name"):
                rendered_attrs = f' id="{html.escape(amap["name"].strip(), quote=True)}"'
            else:
                return
        elif lower == "details" and "open" in amap:
            rendered_attrs = " open"
        elif lower == "ol" and amap.get("start", "").isdigit():
            rendered_attrs = f' start="{amap["start"]}"'
        self._parts.append(f"<{lower}{rendered_attrs}>")
        self._stack.append(lower)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        lower = tag.lower()
        if lower not in _VOID_TAGS and lower not in {"img", "tg-document", "tg-map", "input"}:
            self.handle_endtag(lower)

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower == "tg-button" and self._in_btn:
            label = html.escape("".join(self._btn_buf).strip() or "Кнопка")
            style_cls = f" pv-btn--{html.escape(self._btn_style, quote=True)}" if self._btn_style in {"primary", "success", "danger"} else ""
            self._parts.append(f'<span class="pv-btn{style_cls}">{label}</span>')
            self._in_btn = False
            self._btn_buf = []
            return
        if lower == "tg-button-row" and self._in_btn_row:
            self._parts.append("</div>")
            self._in_btn_row = False
            return
        close_map = {"tg-collage": "div", "tg-slideshow": "div", "tg-spoiler": "span", "tg-math": "code"}
        if lower == "tg-math-block":
            self._parts.append("</code></pre>")
            if self._stack and self._stack[-1] == "pre":
                self._stack.pop()
            if self._stack and self._stack[-1] == "code":
                self._stack.pop()
            return
        mapped = close_map.get(lower, lower)
        if mapped in self._stack:
            while self._stack:
                opened = self._stack.pop()
                self._parts.append(f"</{opened}>")
                if opened == mapped:
                    break

    def handle_data(self, data: str) -> None:
        if self._in_btn:
            self._btn_buf.append(data)
            return
        self._parts.append(html.escape(data, quote=False))

    def get_html(self) -> str:
        while self._stack:
            self._parts.append(f"</{self._stack.pop()}>")
        return "".join(self._parts)


def render_share_preview_page(
    *,
    token: str,
    article: dict[str, Any],
    share: dict[str, Any],
    compiled_html: str,
    media_lookup: dict[str, dict[str, Any]],
    comments: list[dict[str, Any]],
    bot_token: str,
    media_ttl_seconds: int,
) -> str:
    """Формирует цельную HTML-страницу read-only согласования статьи для внешнего заказчика."""
    renderer = _RichToWebHtmlRenderer(
        media_lookup=media_lookup,
        owner_id=int(article["user_id"]),
        bot_token=bot_token,
        media_ttl=media_ttl_seconds,
    )
    renderer.feed(compiled_html)
    renderer.close()
    safe_article_html = renderer.get_html()

    title_esc = html.escape(str(article.get("title") or "Статья"))
    status_key = "approved" if share.get("approved_at") else str(article.get("review_status") or "in_review")
    status_label = html.escape(_REVIEW_LABELS.get(status_key, "На согласовании"))
    expires_label = html.escape(str(share.get("expires_at") or "")[:10])
    approved_by = html.escape(str(share.get("approved_by_name") or ""))
    dir_attr = ' dir="rtl"' if (article.get("settings") or {}).get("is_rtl") else ""
    safe_token = html.escape(token, quote=True)

    comments_html_parts: list[str] = []
    for c in comments:
        author = html.escape(str(c.get("author_name") or "Клиент"))
        body = html.escape(str(c.get("text") or "")).replace("\n", "<br/>")
        created = html.escape(str(c.get("created_at") or "")[:16].replace("T", " "))
        comments_html_parts.append(
            f'<div class="comment"><div class="comment__meta"><strong>{author}</strong> · {created}</div>'
            f'<div class="comment__body">{body}</div></div>'
        )
    comments_list_html = "".join(comments_html_parts) or '<p class="muted" id="comments-empty">Комментариев пока нет.</p>'

    approve_block = ""
    if share.get("allow_approval"):
        if share.get("approved_at"):
            approve_block = f'<div class="approved-box">✓ Материал согласован ({approved_by or "Клиент"}).</div>'
        else:
            approve_block = (
                '<form id="approve-form" class="action-card">'
                '<div class="action-card__title">Согласовать материал</div>'
                '<input type="text" name="name" maxlength="80" class="input" placeholder="Ваше имя (необязательно)" />'
                '<button type="submit" class="btn btn--primary">Согласовано</button>'
                '<div id="approve-msg" class="msg"></div>'
                '</form>'
            )

    comment_block = ""
    if share.get("allow_comments"):
        comment_block = (
            '<form id="comment-form" class="action-card">'
            '<div class="action-card__title">Оставить комментарий</div>'
            '<input type="text" name="name" maxlength="80" class="input" placeholder="Ваше имя" required />'
            f'<textarea name="text" maxlength="{MAX_COMMENT_CHARS}" class="textarea" placeholder="Напишите правки или вопросы по тексту…" required></textarea>'
            '<button type="submit" class="btn btn--secondary">Отправить комментарий</button>'
            '<div id="comment-msg" class="msg"></div>'
            '</form>'
        )

    return f"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<meta name="robots" content="noindex, nofollow" />
<title>{title_esc} — согласование Articler</title>
<style>
@font-face {{ font-family: "Articulat CF"; src: url("/fonts/ARTICULATCF-REGULAR.otf") format("opentype"); font-weight: 400; font-display: swap; }}
@font-face {{ font-family: "Articulat CF"; src: url("/fonts/ARTICULATCF-MEDIUM.otf") format("opentype"); font-weight: 500; font-display: swap; }}
@font-face {{ font-family: "Articulat CF"; src: url("/fonts/ARTICULATCF-DEMIBOLD.otf") format("opentype"); font-weight: 600; font-display: swap; }}
@font-face {{ font-family: "Articulat CF"; src: url("/fonts/ARTICULATCF-BOLD.otf") format("opentype"); font-weight: 700; font-display: swap; }}
:root {{ --canvas:#f7f7f7; --surface:#ffffff; --subtle:#ededed; --ink:#000000; --muted:#525252; --rule:#d4d4d4; --radius:2px; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; padding:0; background:var(--canvas); color:var(--ink); font-family:"Articulat CF","Helvetica Neue",Arial,sans-serif; font-size:16px; line-height:1.58; }}
.bar {{ border-bottom:1px solid var(--rule); background:var(--canvas); position:sticky; top:0; z-index:10; }}
.bar__inner {{ max-width:780px; margin:0 auto; padding:12px 20px; display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; }}
.brand {{ font-weight:700; letter-spacing:-0.01em; display:flex; align-items:center; gap:8px; }}
.brand img {{ width:20px; height:20px; }}
.meta {{ font-size:13px; color:var(--muted); display:flex; gap:10px; align-items:center; }}
.status {{ border:1px solid var(--ink); padding:2px 8px; font-size:12px; font-weight:600; color:var(--ink); }}
.wrap {{ max-width:780px; margin:0 auto; padding:32px 20px 64px; }}
.sheet {{ background:var(--surface); border:1px solid var(--rule); padding:32px; }}
@media (max-width:600px) {{ .sheet {{ padding:20px; }} }}
.article h1 {{ font-size:clamp(1.6rem,4vw,2.2rem); line-height:1.15; letter-spacing:-0.025em; margin:0 0 18px; }}
.article h2 {{ font-size:1.35rem; margin:28px 0 10px; letter-spacing:-0.015em; }}
.article h3 {{ font-size:1.12rem; margin:22px 0 8px; }}
.article p {{ margin:0 0 14px; }}
.article a {{ color:var(--ink); text-decoration:underline; text-underline-offset:3px; }}
.article blockquote {{ margin:18px 0; padding:12px 16px; border-left:2px solid var(--ink); background:var(--subtle); }}
.article blockquote cite {{ display:block; margin-top:6px; font-size:13px; font-style:normal; color:var(--muted); }}
.article aside {{ margin:20px 0; padding:14px 0; border-top:1px solid var(--ink); border-bottom:1px solid var(--ink); font-size:17px; font-weight:500; }}
.article details {{ margin:14px 0; padding:12px 14px; border:1px solid var(--rule); }}
.article summary {{ font-weight:600; cursor:pointer; }}
.article pre {{ margin:16px 0; padding:16px; background:#141414; color:#f5f5f5; overflow-x:auto; font-size:14px; }}
.article code {{ background:var(--subtle); padding:1px 4px; font-size:0.92em; }}
.article pre code {{ background:none; padding:0; }}
.article table {{ width:100%; border-collapse:collapse; margin:16px 0; font-size:14px; }}
.article th,.article td {{ border-bottom:1px solid var(--rule); padding:8px 10px; text-align:left; }}
.article th {{ border-bottom:1px solid var(--ink); font-weight:600; }}
.article img,.article video,.article audio {{ max-width:100%; display:block; margin:14px 0; }}
.article hr {{ border:0; border-top:1px solid var(--rule); margin:24px 0; }}
.article footer {{ font-size:13px; color:var(--muted); margin-top:20px; }}
.article .spoiler {{ background:var(--ink); color:var(--ink); padding:0 4px; }}
.article .spoiler:hover {{ background:var(--subtle); }}
.media-box {{ border:1px dashed var(--rule); padding:14px; margin:14px 0; text-align:center; font-size:14px; color:var(--muted); }}
.media-group {{ border:1px dashed var(--rule); padding:14px; margin:14px 0; }}
.media-group__label {{ font-size:12px; font-weight:600; color:var(--muted); margin-bottom:8px; }}
.btn-row {{ display:flex; flex-wrap:wrap; gap:8px; margin:16px 0; }}
.pv-btn {{ padding:7px 14px; border:1px solid var(--rule); border-radius:var(--radius); font-size:14px; font-weight:600; background:var(--subtle); }}
.pv-btn--primary {{ background:var(--ink); color:#fff; border-color:var(--ink); }}
.pv-btn--danger {{ background:var(--surface); border-style:dashed; border-color:var(--ink); }}
.panel {{ margin-top:28px; display:flex; flex-direction:column; gap:18px; }}
.action-card {{ background:var(--surface); border:1px solid var(--rule); padding:20px; display:flex; flex-direction:column; gap:10px; }}
.action-card__title {{ font-weight:700; font-size:15px; }}
.input,.textarea {{ width:100%; border:1px solid var(--rule); border-radius:var(--radius); padding:9px 12px; font:inherit; font-size:15px; background:var(--surface); color:var(--ink); }}
.textarea {{ min-height:92px; resize:vertical; }}
.btn {{ border:1px solid var(--ink); border-radius:var(--radius); padding:10px 18px; font:inherit; font-size:14px; font-weight:600; cursor:pointer; align-self:flex-start; }}
.btn--primary {{ background:var(--ink); color:#fff; }}
.btn--secondary {{ background:var(--surface); color:var(--ink); border-color:var(--rule); }}
.btn:hover {{ opacity:0.86; }}
.btn:disabled {{ opacity:0.45; cursor:not-allowed; }}
.approved-box {{ background:var(--ink); color:#fff; padding:14px 18px; font-weight:600; }}
.msg {{ font-size:13px; color:var(--muted); min-height:1em; }}
.comments {{ background:var(--surface); border:1px solid var(--rule); padding:20px; }}
.comment {{ border-top:1px solid var(--rule); padding:10px 0; }}
.comment:first-of-type {{ margin-top:8px; }}
.comment__meta {{ font-size:12px; color:var(--muted); margin-bottom:4px; }}
.comment__body {{ font-size:14px; }}
.muted {{ font-size:14px; color:var(--muted); margin:6px 0 0; }}
</style>
</head>
<body>
<header class="bar"><div class="bar__inner">
  <div class="brand"><img src="/Articler_Logo.svg" alt="Articler" /><span>Articler</span></div>
  <div class="meta"><span class="status" id="doc-status">{status_label}</span><span>До {expires_label}</span></div>
</div></header>
<main class="wrap">
  <div class="sheet"><article class="article"{dir_attr}>{safe_article_html}</article></div>
  <section class="panel">
    {approve_block}
    {comment_block}
    <div class="comments">
      <div class="action-card__title">Комментарии по согласованию</div>
      <div id="comments-list">{comments_list_html}</div>
    </div>
  </section>
</main>
<script>
(function () {{
  var token = "{safe_token}";
  var af = document.getElementById("approve-form");
  if (af) {{
    af.addEventListener("submit", async function (e) {{
      e.preventDefault();
      var btn = af.querySelector("button"); var msg = document.getElementById("approve-msg");
      btn.disabled = true; msg.textContent = "Сохраняем…";
      try {{
        var res = await fetch("/api/preview/" + encodeURIComponent(token) + "/approve", {{
          method: "POST", headers: {{ "Content-Type": "application/json" }},
          body: JSON.stringify({{ name: (af.elements.name.value || "").trim() }})
        }});
        var data = await res.json();
        if (!res.ok || !data.ok) throw new Error(data.message || "Ошибка");
        var box = document.createElement("div"); box.className = "approved-box";
        box.textContent = "✓ Материал согласован.";
        af.replaceWith(box);
        var st = document.getElementById("doc-status"); if (st) st.textContent = "Согласовано";
      }} catch (err) {{ msg.textContent = err.message; btn.disabled = false; }}
    }});
  }}
  var cf = document.getElementById("comment-form");
  if (cf) {{
    cf.addEventListener("submit", async function (e) {{
      e.preventDefault();
      var btn = cf.querySelector("button"); var msg = document.getElementById("comment-msg");
      var name = (cf.elements.name.value || "").trim();
      var text = (cf.elements.text.value || "").trim();
      if (!name || !text) return;
      btn.disabled = true; msg.textContent = "Отправляем…";
      try {{
        var res = await fetch("/api/preview/" + encodeURIComponent(token) + "/comment", {{
          method: "POST", headers: {{ "Content-Type": "application/json" }},
          body: JSON.stringify({{ name: name, text: text }})
        }});
        var data = await res.json();
        if (!res.ok || !data.ok) throw new Error(data.message || "Ошибка");
        var empty = document.getElementById("comments-empty"); if (empty) empty.remove();
        var item = document.createElement("div"); item.className = "comment";
        var meta = document.createElement("div"); meta.className = "comment__meta";
        var st = document.createElement("strong"); st.textContent = data.comment.author_name;
        meta.appendChild(st); meta.appendChild(document.createTextNode(" · только что"));
        var body = document.createElement("div"); body.className = "comment__body"; body.textContent = data.comment.text;
        item.append(meta, body);
        document.getElementById("comments-list").appendChild(item);
        cf.elements.text.value = ""; msg.textContent = "Комментарий отправлен редакции.";
      }} catch (err) {{ msg.textContent = err.message; }} finally {{ btn.disabled = false; }}
    }});
  }}
}})();
</script>
</body>
</html>"""