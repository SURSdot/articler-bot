/** Каталог блоков статьи (все 22 контентных блока в Simple + 3 интерактивных виджета в Pro) и предпросмотр. */

import { applyEmojiContrast } from "./emoji_picker.js?v=13";

export const BLOCK_CATALOG = [
  { type: "heading", label: "Заголовок" },
  { type: "paragraph", label: "Абзац" },
  { type: "blockquote", label: "Цитата" },
  { type: "expandable_blockquote", label: "Свернуть цитату" },
  { type: "pullquote", label: "Вынос (aside)" },
  { type: "details", label: "Спойлер-блок" },
  { type: "bullet_list", label: "Список" },
  { type: "ordered_list", label: "Нумер. список" },
  { type: "checklist", label: "Чек-лист" },
  { type: "code", label: "Код" },
  { type: "table", label: "Таблица" },
  { type: "photo", label: "Фото" },
  { type: "video", label: "Видео" },
  { type: "animation", label: "GIF-анимация" },
  { type: "audio", label: "Аудио" },
  { type: "document", label: "Документ" },
  { type: "collage", label: "Коллаж" },
  { type: "slideshow", label: "Слайд-шоу" },
  { type: "map", label: "Карта" },
  { type: "buttons", label: "Кнопки" },
  { type: "widget:bookmark", label: "Виджет: В закладки", pro: true },
  { type: "widget:quiz", label: "Виджет: Мини-квиз", pro: true },
  { type: "widget:cta", label: "Виджет: Лид-кнопка", pro: true },
  { type: "divider", label: "Разделитель" },
  { type: "footer", label: "Подвал" },
];

export const TEXT_BLOCK_TYPES = [
  "heading", "paragraph", "blockquote", "expandable_blockquote", "pullquote",
  "details", "bullet_list", "ordered_list", "checklist", "footer",
];

const TEXT_BLOCK_TYPE_SET = new Set(TEXT_BLOCK_TYPES);
export const isTextBlock = (type) => TEXT_BLOCK_TYPE_SET.has(type);

export function getVisibleBlockCatalog(isPro) {
  return isPro ? BLOCK_CATALOG : BLOCK_CATALOG.filter((item) => !item.pro);
}

export const CODE_LANGUAGES = [
  "", "python", "javascript", "typescript", "json", "yaml", "sql",
  "bash", "html", "css", "go", "rust", "java", "kotlin", "swift",
];

export function newWidgetId() {
  const alphabet = "abcdefghijklmnopqrstuvwxyz0123456789";
  let out = "";
  if (globalThis.crypto?.getRandomValues) {
    const arr = new Uint8Array(6);
    globalThis.crypto.getRandomValues(arr);
    for (const b of arr) out += alphabet[b % alphabet.length];
    return out;
  }
  for (let i = 0; i < 6; i += 1) {
    out += alphabet[Math.floor(Math.random() * alphabet.length)];
  }
  return out;
}

export const getBlockLabel = (type) => BLOCK_CATALOG.find((i) => i.type === type)?.label || type;

export function getBlockTitle(block) {
  if (!block) return "";
  if (block.type === "widget") {
    return getBlockLabel(`widget:${block.widget_kind || "bookmark"}`);
  }
  return getBlockLabel(block.type);
}

export function createDefaultBlock(type) {
  if (type === "widget:bookmark") {
    return {
      type: "widget",
      widget_kind: "bookmark",
      widget_id: newWidgetId(),
      align: "center",
      style: "primary",
      label: "Сохранить в закладки",
      reply_text: "Статья сохранена в личный чат с ботом!",
    };
  }
  if (type === "widget:quiz") {
    return {
      type: "widget",
      widget_kind: "quiz",
      widget_id: newWidgetId(),
      align: "center",
      style: "default",
      question: "Какой вариант выберете?",
      options: [
        { text: "Вариант А", reply_text: "Вы выбрали вариант А!" },
        { text: "Вариант Б", reply_text: "Вы выбрали вариант Б!" },
      ],
    };
  }
  if (type === "widget:cta") {
    return {
      type: "widget",
      widget_kind: "cta",
      widget_id: newWidgetId(),
      align: "center",
      style: "primary",
      label: "Получить чек-лист",
      reply_text: "Готово! Заявка учтена.",
      dm_text: "",
    };
  }

  switch (type) {
    case "heading": return { type, level: 2, text: "", anchor: "" };
    case "paragraph": return { type, text: "" };
    case "blockquote":
    case "expandable_blockquote":
    case "pullquote": return { type, text: "", credit: "" };
    case "details": return { type, summary: "Развернуть подробности", text: "", is_open: false };
    case "bullet_list": return { type, items: [""] };
    case "ordered_list": return { type, start: 1, list_type: "1", reversed: false, items: [""] };
    case "checklist": return { type, items: [{ text: "", checked: false }] };
    case "code": return { type, language: "python", code: "" };
    case "math": return { type, expression: "E = mc^2" };
    case "table": return { type, caption: "", has_header: true, bordered: true, striped: true, compact: false, rows: [["Параметр", "Значение"], ["", ""]] };
    case "photo":
    case "video":
    case "animation":
    case "audio":
    case "document": return { type, media_id: "", url: "", caption: "", credit: "", spoiler: false };
    case "collage":
    case "slideshow": return { type, caption: "", credit: "", items: [{ kind: "photo", media_id: "", url: "", spoiler: false }] };
    case "map": return { type, lat: 43.238949, long: 76.889709, zoom: 14 };
    case "buttons": return { type, widget_id: newWidgetId(), align: "center", buttons: [{ text: "Открыть ссылку", button_type: "url", style: "primary", value: "https://" }] };
    case "divider": return { type };
    case "footer": return { type, text: "" };
    default: return { type: "paragraph", text: "" };
  }
}

function splitTextToLines(rawText) {
  const lines = String(rawText ?? "").replace(/<br\s*\/?>/gi, "\n").replace(/\r\n?/g, "\n").split("\n").map((l) => l.trim());
  const nonEmpty = lines.filter(Boolean);
  return nonEmpty.length ? nonEmpty : [""];
}

function extractTextLinesFromBlock(block) {
  if (block.type === "checklist") {
    const lines = (Array.isArray(block.items) ? block.items : []).map((i) => String(i?.text ?? "").trim());
    return lines.length ? lines : [""];
  }
  if (block.type === "bullet_list" || block.type === "ordered_list") {
    const lines = (Array.isArray(block.items) ? block.items : []).map((i) => String(i ?? "").trim());
    return lines.length ? lines : [""];
  }
  if (block.type === "details") {
    const body = String(block.text ?? "").trim();
    if (body) return splitTextToLines(body);
    const summary = String(block.summary ?? "").trim();
    return summary && summary !== "Развернуть подробности" && summary !== "Подробности" ? [summary] : [""];
  }
  return splitTextToLines(block.text);
}

export function convertTextBlock(block, targetType) {
  if (!block || !isTextBlock(block.type) || !isTextBlock(targetType) || block.type === targetType) return block;
  const lines = extractTextLinesFromBlock(block);
  const joinedMulti = lines.join("<br/>");
  const joinedSingle = lines.filter(Boolean).join(" ");
  const credit = String(block.credit ?? "");
  switch (targetType) {
    case "heading": return { type: "heading", level: Number(block.level) || 2, text: joinedSingle, anchor: String(block.anchor ?? "") };
    case "paragraph": return { type: "paragraph", text: joinedMulti };
    case "blockquote":
    case "expandable_blockquote":
    case "pullquote": return { type: targetType, text: joinedMulti, credit };
    case "details": return { type: "details", summary: String(block.summary ?? "").trim() || "Подробности", text: joinedMulti, is_open: Boolean(block.is_open) };
    case "bullet_list": return { type: "bullet_list", items: lines };
    case "ordered_list": return { type: "ordered_list", start: Number(block.start) || 1, list_type: String(block.list_type || "1"), reversed: Boolean(block.reversed), items: lines };
    case "checklist": return { type: "checklist", items: block.type === "checklist" ? block.items : lines.map((text) => ({ text, checked: false })) };
    case "footer": return { type: "footer", text: joinedMulti };
    default: return block;
  }
}

export const escapeHtml = (str) => String(str ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");

export function renderSafePreviewHtml(richHtml, mediaList, getEmojiPreviewFn = null) {
  const mediaById = new Map(mediaList.map((m) => [m.id, m]));
  const root = new DOMParser().parseFromString(`<div>${richHtml || ""}</div>`, "text/html").body.firstChild;
  const ALLOWED = new Set(["h1", "h2", "h3", "h4", "h5", "h6", "p", "br", "hr", "footer", "b", "i", "u", "s", "code", "pre", "mark", "sub", "sup", "blockquote", "cite", "aside", "details", "summary", "ul", "ol", "li", "table", "caption", "tr", "th", "td", "figure", "figcaption", "a"]);

  function resolveMedia(rawSrc) {
    if (!rawSrc) return null;
    if (rawSrc.startsWith("tg://")) {
      const m = rawSrc.match(/[?&]id=([A-Za-z0-9_-]+)/);
      return (m && mediaById.has(m[1])) ? mediaById.get(m[1]) : { title: rawSrc, preview_url: null, media_kind: "media" };
    }
    return /^https?:\/\//.test(rawSrc) ? { title: rawSrc, preview_url: rawSrc, media_kind: "photo" } : null;
  }

  function convertNode(node) {
    if (node.nodeType === Node.TEXT_NODE) return document.createTextNode(node.textContent || "");
    if (node.nodeType !== Node.ELEMENT_NODE) return document.createDocumentFragment();
    const tag = node.tagName.toLowerCase();
    if (tag === "tg-emoji") {
      const info = typeof getEmojiPreviewFn === "function" ? getEmojiPreviewFn(node.getAttribute("emoji-id") || "") : null;
      if (info?.thumb_url) {
        const img = document.createElement("img"); img.className = "tg-emoji-img"; img.alt = node.textContent || info.emoji || "🙂"; img.src = info.thumb_url;
        applyEmojiContrast(img, { needsRepainting: Boolean(info.needs_repainting), thumbUrl: info.thumb_url });
        return img;
      }
      return document.createTextNode(node.textContent || "🙂");
    }
    if (tag === "tg-spoiler") { const s = document.createElement("span"); s.className = "spoiler-pill"; s.textContent = node.textContent || "спойлер"; return s; }
    if (tag === "tg-math" || tag === "tg-math-block") { const el = document.createElement(tag === "tg-math-block" ? "pre" : "code"); el.textContent = node.textContent || ""; return el; }
    if (tag === "tg-map") { const b = document.createElement("div"); b.className = "pv-media-box"; b.textContent = `Карта: ${node.getAttribute("lat")}, ${node.getAttribute("long")} (zoom ${node.getAttribute("zoom")})`; return b; }
    if (tag === "img") {
      const info = resolveMedia(node.getAttribute("src") || "");
      if (info?.preview_url) { const img = document.createElement("img"); img.src = info.preview_url; img.alt = info.title || "Фото"; return img; }
      const b = document.createElement("div"); b.className = "pv-media-box"; b.textContent = `Фото: ${info?.title || "Telegram media"}`; return b;
    }
    if (tag === "video" || tag === "audio" || tag === "tg-document") {
      const info = resolveMedia(node.getAttribute("src") || "");
      const b = document.createElement("div"); b.className = "pv-media-box";
      const lbl = info?.media_kind === "animation" ? "GIF-анимация" : (tag === "video" ? "Видео" : (tag === "audio" ? "Аудио" : "Документ"));
      b.textContent = `${lbl}: ${info?.title || "Telegram media"}`; return b;
    }
    if (tag === "tg-collage" || tag === "tg-slideshow") {
      const w = document.createElement("div"); w.className = "pv-media-box";
      const t = document.createElement("div"); t.style.fontWeight = "600"; t.style.marginBottom = "6px"; t.textContent = tag === "tg-collage" ? "Коллаж" : "Слайд-шоу";
      w.appendChild(t); for (const c of node.childNodes) w.appendChild(convertNode(c)); return w;
    }
    if (tag === "tg-button-row") {
      const row = document.createElement("div"); row.className = "pv-btn-row";
      const align = node.getAttribute("align") || "center";
      row.style.justifyContent = align === "left" ? "flex-start" : align === "right" ? "flex-end" : "center";
      for (const c of node.children) if (c.tagName.toLowerCase() === "tg-button") {
        const btn = document.createElement("span"); btn.className = `pv-btn ${c.getAttribute("style") || ""}`.trim(); btn.textContent = c.textContent || "Кнопка"; row.appendChild(btn);
      }
      return row;
    }
    if (tag === "input" && node.getAttribute("type") === "checkbox") { const cb = document.createElement("input"); cb.type = "checkbox"; cb.disabled = true; cb.checked = node.hasAttribute("checked"); return cb; }
    if (!ALLOWED.has(tag)) { const f = document.createDocumentFragment(); for (const c of node.childNodes) f.appendChild(convertNode(c)); return f; }
    const out = document.createElement(tag);
    if (tag === "a") { const h = node.getAttribute("href") || ""; if (/^(https?:\/\/|#)/.test(h)) { out.setAttribute("href", h); out.setAttribute("target", "_blank"); out.setAttribute("rel", "noopener noreferrer"); } }
    if (tag === "details" && node.hasAttribute("open")) out.setAttribute("open", "");
    if (tag === "ol" && node.hasAttribute("start")) out.setAttribute("start", node.getAttribute("start"));
    for (const c of node.childNodes) out.appendChild(convertNode(c)); return out;
  }

  const frag = document.createDocumentFragment();
  if (root) for (const c of root.childNodes) frag.appendChild(convertNode(c));
  return frag;
}