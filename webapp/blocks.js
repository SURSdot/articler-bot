/** Каталог блоков статьи, конвертер типов текстовых блоков и безопасный предпросмотр. */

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
  { type: "audio", label: "Аудио" },
  { type: "document", label: "Документ" },
  { type: "collage", label: "Коллаж" },
  { type: "slideshow", label: "Слайд-шоу" },
  { type: "math", label: "Формула" },
  { type: "map", label: "Карта" },
  { type: "buttons", label: "Кнопки" },
  { type: "divider", label: "Разделитель" },
  { type: "footer", label: "Подвал" },
];

/** Типы текстовых блоков, между которыми можно переключаться без потери текста. */
export const TEXT_BLOCK_TYPES = [
  "heading",
  "paragraph",
  "blockquote",
  "expandable_blockquote",
  "pullquote",
  "details",
  "bullet_list",
  "ordered_list",
  "checklist",
  "footer",
];

const TEXT_BLOCK_TYPE_SET = new Set(TEXT_BLOCK_TYPES);

export function isTextBlock(type) {
  return TEXT_BLOCK_TYPE_SET.has(type);
}

export const CODE_LANGUAGES = [
  "",
  "python",
  "javascript",
  "typescript",
  "json",
  "yaml",
  "sql",
  "bash",
  "html",
  "css",
  "go",
  "rust",
  "java",
  "kotlin",
  "swift",
];

export const INLINE_TOOLS = [
  { label: "B", open: "<b>", close: "</b>", title: "Жирный" },
  { label: "I", open: "<i>", close: "</i>", title: "Курсив" },
  { label: "U", open: "<u>", close: "</u>", title: "Подчёркнутый" },
  { label: "S", open: "<s>", close: "</s>", title: "Зачёркнутый" },
  { label: "Code", open: "<code>", close: "</code>", title: "Инлайн-код" },
  { label: "Mark", open: "<mark>", close: "</mark>", title: "Выделение" },
  { label: "Spoiler", open: "<tg-spoiler>", close: "</tg-spoiler>", title: "Спойлер" },
  { label: "Link", open: '<a href="https://">', close: "</a>", title: "Ссылка" },
  { label: "Math", open: "<tg-math>", close: "</tg-math>", title: "Формула" },
];

export function getBlockLabel(type) {
  return BLOCK_CATALOG.find((item) => item.type === type)?.label || type;
}

export function createDefaultBlock(type) {
  switch (type) {
    case "heading":
      return { type, level: 2, text: "", anchor: "" };
    case "paragraph":
      return { type, text: "" };
    case "blockquote":
    case "expandable_blockquote":
    case "pullquote":
      return { type, text: "", credit: "" };
    case "details":
      return { type, summary: "Развернуть подробности", text: "", is_open: false };
    case "bullet_list":
      return { type, items: [""] };
    case "ordered_list":
      return { type, start: 1, list_type: "1", reversed: false, items: [""] };
    case "checklist":
      return { type, items: [{ text: "", checked: false }] };
    case "code":
      return { type, language: "python", code: "" };
    case "math":
      return { type, expression: "E = mc^2" };
    case "table":
      return {
        type,
        caption: "",
        has_header: true,
        bordered: true,
        striped: true,
        compact: false,
        rows: [
          ["Параметр", "Значение"],
          ["", ""],
        ],
      };
    case "photo":
    case "video":
    case "audio":
    case "document":
      return { type, media_id: "", url: "", caption: "", credit: "", spoiler: false };
    case "collage":
    case "slideshow":
      return {
        type,
        caption: "",
        credit: "",
        items: [{ kind: "photo", media_id: "", url: "", spoiler: false }],
      };
    case "map":
      return { type, lat: 43.238949, long: 76.889709, zoom: 14 };
    case "buttons":
      return {
        type,
        align: "center",
        buttons: [{ text: "Открыть ссылку", button_type: "url", style: "primary", value: "https://" }],
      };
    case "divider":
      return { type };
    case "footer":
      return { type, text: "" };
    default:
      return { type: "paragraph", text: "" };
  }
}

function splitTextToLines(rawText) {
  const normalized = String(rawText ?? "")
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/\r\n/g, "\n")
    .replace(/\r/g, "\n");
  const lines = normalized.split("\n").map((line) => line.trim());
  const nonEmpty = lines.filter((line) => line.length > 0);
  return nonEmpty.length ? nonEmpty : [""];
}

function extractTextLinesFromBlock(block) {
  if (block.type === "checklist") {
    const items = Array.isArray(block.items) ? block.items : [];
    const lines = items.map((item) => String(item?.text ?? "").trim());
    return lines.length ? lines : [""];
  }
  if (block.type === "bullet_list" || block.type === "ordered_list") {
    const items = Array.isArray(block.items) ? block.items : [];
    const lines = items.map((item) => String(item ?? "").trim());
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

/**
 * Конвертирует текстовый блок в другой текстовый тип с сохранением содержимого.
 * Для нетекстовых блоков возвращает исходный объект без изменений.
 */
export function convertTextBlock(block, targetType) {
  if (!block || !isTextBlock(block.type) || !isTextBlock(targetType)) {
    return block;
  }
  if (block.type === targetType) {
    return block;
  }

  const lines = extractTextLinesFromBlock(block);
  const joinedMultiline = lines.join("<br/>");
  const joinedSingleLine = lines.filter(Boolean).join(" ");
  const preservedCredit = String(block.credit ?? "");

  switch (targetType) {
    case "heading":
      return {
        type: "heading",
        level: Number(block.level) || 2,
        text: joinedSingleLine,
        anchor: String(block.anchor ?? ""),
      };
    case "paragraph":
      return {
        type: "paragraph",
        text: joinedMultiline,
      };
    case "blockquote":
    case "expandable_blockquote":
    case "pullquote":
      return {
        type: targetType,
        text: joinedMultiline,
        credit: preservedCredit,
      };
    case "details":
      return {
        type: "details",
        summary: String(block.summary ?? "").trim() || "Подробности",
        text: joinedMultiline,
        is_open: Boolean(block.is_open),
      };
    case "bullet_list":
      return {
        type: "bullet_list",
        items: lines,
      };
    case "ordered_list":
      return {
        type: "ordered_list",
        start: Number(block.start) || 1,
        list_type: String(block.list_type || "1"),
        reversed: Boolean(block.reversed),
        items: lines,
      };
    case "checklist":
      return {
        type: "checklist",
        items:
          block.type === "checklist"
            ? block.items
            : lines.map((text) => ({ text, checked: false })),
      };
    case "footer":
      return {
        type: "footer",
        text: joinedMultiline,
      };
    default:
      return block;
  }
}

export function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

/** Превращает серверный Rich HTML в безопасный HTML для предпросмотра внутри Mini App. */
export function renderSafePreviewHtml(richHtml, mediaList) {
  const mediaById = new Map(mediaList.map((m) => [m.id, m]));
  const doc = new DOMParser().parseFromString(`<div>${richHtml || ""}</div>`, "text/html");
  const root = doc.body.firstChild;

  const ALLOWED_TAGS = new Set([
    "h1", "h2", "h3", "h4", "h5", "h6", "p", "br", "hr", "footer",
    "b", "i", "u", "s", "code", "pre", "mark", "sub", "sup",
    "blockquote", "cite", "aside", "details", "summary",
    "ul", "ol", "li", "table", "caption", "tr", "th", "td",
    "figure", "figcaption", "a",
  ]);

  function resolveMediaSrc(rawSrc) {
    if (!rawSrc) return null;
    if (rawSrc.startsWith("tg://")) {
      const m = rawSrc.match(/[?&]id=([A-Za-z0-9_-]+)/);
      if (m && mediaById.has(m[1])) {
        return mediaById.get(m[1]);
      }
      return { title: rawSrc, preview_url: null, media_kind: "media" };
    }
    if (rawSrc.startsWith("https://") || rawSrc.startsWith("http://")) {
      return { title: rawSrc, preview_url: rawSrc, media_kind: "photo" };
    }
    return null;
  }

  function convertNode(node) {
    if (node.nodeType === Node.TEXT_NODE) {
      return document.createTextNode(node.textContent || "");
    }
    if (node.nodeType !== Node.ELEMENT_NODE) {
      return document.createDocumentFragment();
    }

    const tag = node.tagName.toLowerCase();
    if (tag === "tg-emoji") {
      const eid = node.getAttribute("emoji-id") || "";
      const info = typeof getEmojiPreviewFn === "function" ? getEmojiPreviewFn(eid) : null;
      if (info?.thumb_url) {
        const img = document.createElement("img");
        img.className = "tg-emoji-img";
        img.src = info.thumb_url;
        img.alt = node.textContent || info.emoji || "🙂";
        return img;
      }
      return document.createTextNode(node.textContent || "🙂");
    }
    if (tag === "tg-spoiler") {
      const span = document.createElement("span");
      span.className = "spoiler-pill";
      span.textContent = node.textContent || "спойлер";
      return span;
    }
    if (tag === "tg-math" || tag === "tg-math-block") {
      const el = document.createElement(tag === "tg-math-block" ? "pre" : "code");
      el.textContent = node.textContent || "";
      return el;
    }
    if (tag === "tg-map") {
      const box = document.createElement("div");
      box.className = "pv-media-box";
      box.textContent = `Карта: ${node.getAttribute("lat")}, ${node.getAttribute("long")} (zoom ${node.getAttribute("zoom")})`;
      return box;
    }
    if (tag === "img") {
      const info = resolveMediaSrc(node.getAttribute("src") || "");
      if (info?.preview_url) {
        const img = document.createElement("img");
        img.src = info.preview_url;
        img.alt = info.title || "Фото";
        return img;
      }
      const box = document.createElement("div");
      box.className = "pv-media-box";
      box.textContent = `Фото: ${info?.title || "Telegram media"}`;
      return box;
    }
    if (tag === "video" || tag === "audio" || tag === "tg-document") {
      const info = resolveMediaSrc(node.getAttribute("src") || "");
      const box = document.createElement("div");
      box.className = "pv-media-box";
      const label = tag === "video" ? "Видео" : tag === "audio" ? "Аудио" : "Документ";
      box.textContent = `${label}: ${info?.title || "Telegram media"}`;
      return box;
    }
    if (tag === "tg-collage" || tag === "tg-slideshow") {
      const wrap = document.createElement("div");
      wrap.className = "pv-media-box";
      const title = document.createElement("div");
      title.style.fontWeight = "600";
      title.style.marginBottom = "6px";
      title.textContent = tag === "tg-collage" ? "Коллаж" : "Слайд-шоу";
      wrap.appendChild(title);
      for (const child of node.childNodes) {
        wrap.appendChild(convertNode(child));
      }
      return wrap;
    }
    if (tag === "tg-button-row") {
      const row = document.createElement("div");
      row.className = "pv-btn-row";
      const align = node.getAttribute("align") || "center";
      row.style.justifyContent = align === "left" ? "flex-start" : align === "right" ? "flex-end" : "center";
      for (const child of node.children) {
        if (child.tagName.toLowerCase() === "tg-button") {
          const btn = document.createElement("span");
          const style = child.getAttribute("style") || "";
          btn.className = `pv-btn ${style}`.trim();
          btn.textContent = child.textContent || "Кнопка";
          row.appendChild(btn);
        }
      }
      return row;
    }
    if (tag === "input" && node.getAttribute("type") === "checkbox") {
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.disabled = true;
      cb.checked = node.hasAttribute("checked");
      return cb;
    }
    if (!ALLOWED_TAGS.has(tag)) {
      const frag = document.createDocumentFragment();
      for (const child of node.childNodes) {
        frag.appendChild(convertNode(child));
      }
      return frag;
    }

    const out = document.createElement(tag);
    if (tag === "a") {
      const href = node.getAttribute("href") || "";
      if (href.startsWith("https://") || href.startsWith("http://") || href.startsWith("#")) {
        out.setAttribute("href", href);
        out.setAttribute("target", "_blank");
        out.setAttribute("rel", "noopener noreferrer");
      }
    }
    if (tag === "details" && node.hasAttribute("open")) {
      out.setAttribute("open", "");
    }
    if (tag === "ol" && node.hasAttribute("start")) {
      out.setAttribute("start", node.getAttribute("start"));
    }
    for (const child of node.childNodes) {
      out.appendChild(convertNode(child));
    }
    return out;
  }

  const fragment = document.createDocumentFragment();
  if (root) {
    for (const child of root.childNodes) {
      fragment.appendChild(convertNode(child));
    }
  }
  return fragment;
}