/** Визуальный inline-редактор, контекстное меню выделения и адаптивный рендер <tg-emoji>. */

import { applyEmojiContrast, getEmojiPreview } from "./emoji_picker.js?v=13";

const FORMAT_ITEMS = [
  { key: "b", label: "B", title: "Жирный (Ctrl+B)", aliases: ["b", "strong"] },
  { key: "i", label: "I", title: "Курсив (Ctrl+I)", aliases: ["i", "em"] },
  { key: "u", label: "U", title: "Подчёркнутый (Ctrl+U)", aliases: ["u", "ins"] },
  { key: "s", label: "S", title: "Зачёркнутый", aliases: ["s", "strike", "del"] },
  { key: "code", label: "Code", title: "Инлайн-код", aliases: ["code"] },
  { key: "mark", label: "Mark", title: "Выделение", aliases: ["mark"] },
  { key: "tg-spoiler", label: "Spoiler", title: "Спойлер", aliases: ["tg-spoiler"] },
  { key: "a", label: "Link", title: "Ссылка (Ctrl+K)", aliases: ["a"], needsUrl: true },
  { key: "tg-math", label: "Math", title: "Формула", aliases: ["tg-math"] },
];

const FORMAT_BY_KEY = new Map(FORMAT_ITEMS.map((item) => [item.key, item]));

const TAG_ALIASES = {
  b: "b",
  strong: "b",
  i: "i",
  em: "i",
  u: "u",
  ins: "u",
  s: "s",
  strike: "s",
  del: "s",
  code: "code",
  mark: "mark",
  sub: "sub",
  sup: "sup",
  "tg-spoiler": "tg-spoiler",
  "tg-math": "tg-math",
  "tg-time": "tg-time",
  "tg-emoji": "tg-emoji",
  a: "a",
};

const SKIPPED_PASTE_TAGS = new Set(["script", "style", "noscript", "template", "head", "iframe", "object"]);
const BLOCK_BREAK_TAGS = new Set(["div", "p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "blockquote"]);
const ALLOWED_URL_SCHEMES = new Set(["https:", "http:", "mailto:", "tel:", "tg:"]);
const ANCHOR_RE = /^[A-Za-z0-9_-]{1,64}$/;
const EMOJI_ID_RE = /^\d{1,25}$/;
const MENU_MARGIN_PX = 8;
const MENU_OFFSET_PX = 10;
const SELECTION_DEBOUNCE_MS = 50;

const editorCallbacks = new WeakMap();

let menuEl = null;
let buttonsRowEl = null;
let linkFormEl = null;
let linkInputEl = null;
let menuButtons = new Map();
let activeEditor = null;
let savedRange = null;
let lastFocusedEditor = null;
let lastCaretRange = null;
let onEmojiMenuRequest = null;
let isLinkMode = false;
let selectionTimer = null;
let initialized = false;

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

function escapeAttr(value) {
  return escapeHtml(value).replaceAll('"', "&quot;");
}

function isSafeUrl(rawUrl) {
  const url = String(rawUrl ?? "").trim();
  if (!url) return false;
  if (url.startsWith("#")) return ANCHOR_RE.test(url.slice(1));
  try {
    const parsed = new URL(url, window.location.href);
    return ALLOWED_URL_SCHEMES.has(parsed.protocol.toLowerCase());
  } catch {
    return false;
  }
}

function canonicalTagOf(node) {
  if (!node || node.nodeType !== Node.ELEMENT_NODE) return "";
  const lower = node.tagName.toLowerCase();
  if (lower === "span" && node.classList.contains("tg-spoiler")) return "tg-spoiler";
  return TAG_ALIASES[lower] || "";
}

function matchesFormat(el, formatKey) {
  if (!el || el.nodeType !== Node.ELEMENT_NODE) return false;
  const spec = FORMAT_BY_KEY.get(formatKey);
  if (!spec) return false;
  const lower = el.tagName.toLowerCase();
  if (formatKey === "tg-spoiler" && lower === "span" && el.classList.contains("tg-spoiler")) {
    return true;
  }
  return spec.aliases.includes(lower);
}

function closestMatchingAncestor(node, root, formatKey) {
  let cur = node?.nodeType === Node.ELEMENT_NODE ? node : node?.parentNode;
  while (cur && cur !== root) {
    if (matchesFormat(cur, formatKey)) return cur;
    cur = cur.parentNode;
  }
  return null;
}

function sameInlineElementSignature(a, b) {
  if (a.nodeType !== Node.ELEMENT_NODE || b.nodeType !== Node.ELEMENT_NODE) return false;
  const tagA = canonicalTagOf(a);
  const tagB = canonicalTagOf(b);
  if (!tagA || tagA !== tagB) return false;
  if (tagA === "tg-emoji") return false;
  if (tagA === "a") return (a.getAttribute("href") || "") === (b.getAttribute("href") || "");
  if (tagA === "tg-time") {
    return (
      (a.getAttribute("unix") || "") === (b.getAttribute("unix") || "") &&
      (a.getAttribute("format") || "") === (b.getAttribute("format") || "")
    );
  }
  return true;
}

function unwrapElement(el) {
  const parent = el.parentNode;
  if (!parent) return;
  while (el.firstChild) {
    parent.insertBefore(el.firstChild, el);
  }
  parent.removeChild(el);
}

function copySafeAttrs(fromEl, toEl, canonicalTag) {
  if (canonicalTag === "a") {
    const href = fromEl.getAttribute("href") || "";
    if (isSafeUrl(href)) toEl.setAttribute("href", href);
  } else if (canonicalTag === "tg-time") {
    const unix = fromEl.getAttribute("unix") || "";
    const fmt = fromEl.getAttribute("format") || "";
    if (unix) toEl.setAttribute("unix", unix);
    if (fmt) toEl.setAttribute("format", fmt);
  } else if (canonicalTag === "tg-emoji") {
    const eid = fromEl.getAttribute("emoji-id") || "";
    if (eid) toEl.setAttribute("emoji-id", eid);
  }
}

function buildTgEmojiNode(emojiId, fallbackEmoji) {
  const fallback = String(fallbackEmoji || "🙂").trim() || "🙂";
  const el = document.createElement("tg-emoji");
  el.setAttribute("emoji-id", String(emojiId));
  el.setAttribute("contenteditable", "false");
  el.dataset.fallback = fallback;

  const preview = getEmojiPreview(emojiId);
  const src = preview?.thumb_url || "";
  if (src) {
    const img = document.createElement("img");
    img.className = "tg-emoji-img";
    img.alt = fallback;
    img.addEventListener("error", () => {
      img.replaceWith(document.createTextNode(fallback));
    });
    img.src = src;
    applyEmojiContrast(img, {
      needsRepainting: Boolean(preview?.needs_repainting),
      thumbUrl: src,
    });
    el.appendChild(img);
  } else {
    el.textContent = fallback;
  }
  return el;
}

function normalizeInlineTree(container) {
  let child = container.firstChild;
  while (child) {
    const next = child.nextSibling;
    if (child.nodeType === Node.ELEMENT_NODE) {
      const tag = child.tagName.toLowerCase();
      if (tag === "br" || tag === "tg-emoji") {
        child = next;
        continue;
      }
      normalizeInlineTree(child);
      if (!child.firstChild) {
        child.remove();
        child = next;
        continue;
      }
      if (next && sameInlineElementSignature(child, next)) {
        while (next.firstChild) {
          child.appendChild(next.firstChild);
        }
        next.remove();
        continue;
      }
    }
    child = next;
  }
  container.normalize();
}

function cleanupEmptyState(root) {
  if (!root.textContent && !root.querySelector("tg-emoji") && !root.querySelector("br:not(:only-child)")) {
    const trimmed = root.innerHTML.trim().toLowerCase();
    if (trimmed === "<br>" || trimmed === "") {
      root.innerHTML = "";
    }
  }
}

function sanitizeNodeToFragment(sourceNode, { singleLine = false } = {}) {
  const frag = document.createDocumentFragment();
  for (const child of sourceNode.childNodes) {
    if (child.nodeType === Node.TEXT_NODE) {
      const text = singleLine ? child.nodeValue.replace(/[\r\n]+/g, " ") : child.nodeValue;
      if (text) frag.appendChild(document.createTextNode(text));
      continue;
    }
    if (child.nodeType !== Node.ELEMENT_NODE) continue;
    const lower = child.tagName.toLowerCase();
    if (SKIPPED_PASTE_TAGS.has(lower)) continue;

    if (lower === "br") {
      frag.appendChild(singleLine ? document.createTextNode(" ") : document.createElement("br"));
      continue;
    }

    const canonical = canonicalTagOf(child);
    if (canonical) {
      if (canonical === "tg-emoji") {
        const eid = (child.getAttribute("emoji-id") || "").trim();
        if (EMOJI_ID_RE.test(eid)) {
          const imgAlt = child.querySelector?.("img")?.getAttribute("alt") || "";
          const fallback = (child.getAttribute("data-fallback") || imgAlt || child.textContent || "🙂").trim() || "🙂";
          frag.appendChild(buildTgEmojiNode(eid, fallback));
        }
        continue;
      }
      if (canonical === "a" && !isSafeUrl(child.getAttribute("href") || "")) {
        frag.appendChild(sanitizeNodeToFragment(child, { singleLine }));
        continue;
      }
      const el = document.createElement(canonical);
      copySafeAttrs(child, el, canonical);
      const inner = sanitizeNodeToFragment(child, { singleLine });
      if (inner.childNodes.length) {
        el.appendChild(inner);
        frag.appendChild(el);
      }
      continue;
    }

    const inner = sanitizeNodeToFragment(child, { singleLine });
    if (BLOCK_BREAK_TAGS.has(lower)) {
      if (frag.lastChild && frag.lastChild.nodeName.toLowerCase() !== "br") {
        frag.appendChild(singleLine ? document.createTextNode(" ") : document.createElement("br"));
      }
      frag.appendChild(inner);
      if (child.nextSibling && !singleLine) {
        frag.appendChild(document.createElement("br"));
      }
    } else {
      frag.appendChild(inner);
    }
  }
  return frag;
}

/** Разбирает безопасный Telegram inline HTML в DOM-фрагмент. */
export function parseSafeInlineToFragment(rawHtml, { singleLine = false } = {}) {
  const doc = new DOMParser().parseFromString(`<div>${rawHtml || ""}</div>`, "text/html");
  const root = doc.body.firstChild;
  if (!root) return document.createDocumentFragment();
  const frag = sanitizeNodeToFragment(root, { singleLine });
  while (frag.firstChild?.nodeName?.toLowerCase() === "br") {
    frag.firstChild.remove();
  }
  while (frag.lastChild?.nodeName?.toLowerCase() === "br") {
    frag.lastChild.remove();
  }
  return frag;
}

function serializeNode(node, { singleLine = false } = {}) {
  if (node.nodeType === Node.TEXT_NODE) {
    const val = singleLine ? node.nodeValue.replace(/[\r\n]+/g, " ") : node.nodeValue;
    return escapeHtml(val);
  }
  if (node.nodeType !== Node.ELEMENT_NODE) return "";

  const lower = node.tagName.toLowerCase();
  if (lower === "br") {
    return singleLine ? " " : "<br/>";
  }

  const canonical = canonicalTagOf(node);
  const inner = Array.from(node.childNodes)
    .map((child) => serializeNode(child, { singleLine }))
    .join("");

  if (canonical) {
    if (!inner && canonical !== "tg-emoji") return "";
    if (canonical === "tg-emoji") {
      const eid = (node.getAttribute("emoji-id") || "").trim();
      if (!EMOJI_ID_RE.test(eid)) return "";
      const imgAlt = node.querySelector?.("img")?.getAttribute("alt") || "";
      const fallback = (node.dataset?.fallback || imgAlt || node.textContent || "🙂").trim() || "🙂";
      return `<tg-emoji emoji-id="${eid}">${escapeHtml(fallback)}</tg-emoji>`;
    }
    if (canonical === "a") {
      const href = (node.getAttribute("href") || "").trim();
      if (!isSafeUrl(href)) return inner;
      return `<a href="${escapeAttr(href)}">${inner}</a>`;
    }
    if (canonical === "tg-time") {
      const unix = (node.getAttribute("unix") || "").trim();
      const fmt = (node.getAttribute("format") || "").trim();
      if (!/^\d+$/.test(unix)) return inner;
      const fmtAttr = fmt ? ` format="${escapeAttr(fmt)}"` : "";
      return `<tg-time unix="${unix}"${fmtAttr}>${inner}</tg-time>`;
    }
    return `<${canonical}>${inner}</${canonical}>`;
  }

  if (BLOCK_BREAK_TAGS.has(lower)) {
    return singleLine ? ` ${inner}` : `${inner}<br/>`;
  }
  return inner;
}

/** Сериализует DOM редактора обратно в чистый Telegram inline HTML. */
export function serializeRichEditor(root, { singleLine = false } = {}) {
  const raw = Array.from(root.childNodes)
    .map((child) => serializeNode(child, { singleLine }))
    .join("");
  return singleLine
    ? raw.replace(/\s+/g, " ").trim()
    : raw.replace(/^(?:<br\/>)+|(?:<br\/>)+$/g, "");
}

function getIntersectingTextNodes(root, range) {
  const nodes = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      if (!node.nodeValue || !node.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
      return range.intersectsNode(node) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT;
    },
  });
  let current = walker.nextNode();
  while (current) {
    nodes.push(current);
    current = walker.nextNode();
  }
  return nodes;
}

function isFormatActive(root, range, formatKey) {
  if (!root || !range || range.collapsed) return false;
  if (closestMatchingAncestor(range.commonAncestorContainer, root, formatKey)) {
    return true;
  }
  const textNodes = getIntersectingTextNodes(root, range);
  if (!textNodes.length) return false;
  return textNodes.every((node) => Boolean(closestMatchingAncestor(node, root, formatKey)));
}

function splitAndUnwrapElement(el, selectionRange, formatKey) {
  if (!el.parentNode) return;
  const elRange = document.createRange();
  elRange.selectNodeContents(el);

  const startsBeforeOrAt = selectionRange.compareBoundaryPoints(Range.START_TO_START, elRange) <= 0;
  const endsAfterOrAt = selectionRange.compareBoundaryPoints(Range.END_TO_END, elRange) >= 0;

  if (startsBeforeOrAt && endsAfterOrAt) {
    unwrapElement(el);
    return;
  }

  const beforeRange = document.createRange();
  beforeRange.setStart(elRange.startContainer, elRange.startOffset);
  beforeRange.setEnd(
    startsBeforeOrAt ? elRange.startContainer : selectionRange.startContainer,
    startsBeforeOrAt ? elRange.startOffset : selectionRange.startOffset
  );

  const afterRange = document.createRange();
  afterRange.setStart(
    endsAfterOrAt ? elRange.endContainer : selectionRange.endContainer,
    endsAfterOrAt ? elRange.endOffset : selectionRange.endOffset
  );
  afterRange.setEnd(elRange.endContainer, elRange.endOffset);

  const midRange = document.createRange();
  midRange.setStart(beforeRange.endContainer, beforeRange.endOffset);
  midRange.setEnd(afterRange.startContainer, afterRange.startOffset);

  const frag = document.createDocumentFragment();
  const canonical = canonicalTagOf(el) || formatKey;

  const afterContents = afterRange.extractContents();
  const midContents = midRange.extractContents();
  const beforeContents = beforeRange.extractContents();

  if (beforeContents.textContent.length > 0 || beforeContents.querySelector?.("br, tg-emoji")) {
    const beforeWrap = document.createElement(canonical);
    copySafeAttrs(el, beforeWrap, canonical);
    beforeWrap.appendChild(beforeContents);
    frag.appendChild(beforeWrap);
  }
  frag.appendChild(midContents);
  if (afterContents.textContent.length > 0 || afterContents.querySelector?.("br, tg-emoji")) {
    const afterWrap = document.createElement(canonical);
    copySafeAttrs(el, afterWrap, canonical);
    afterWrap.appendChild(afterContents);
    frag.appendChild(afterWrap);
  }

  el.parentNode.replaceChild(frag, el);
}

function getBoundaryBookmark(root, range) {
  const preStart = document.createRange();
  preStart.selectNodeContents(root);
  preStart.setEnd(range.startContainer, range.startOffset);
  const startOffset = preStart.toString().length;

  const preEnd = document.createRange();
  preEnd.selectNodeContents(root);
  preEnd.setEnd(range.endContainer, range.endOffset);
  const endOffset = preEnd.toString().length;

  return { startOffset, endOffset };
}

function restoreSelectionFromBookmark(root, bookmark) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let pos = 0;
  let startNode = null;
  let startLocal = 0;
  let endNode = null;
  let endLocal = 0;

  let node = walker.nextNode();
  while (node) {
    const len = node.nodeValue.length;
    if (startNode === null && pos + len >= bookmark.startOffset) {
      startNode = node;
      startLocal = Math.max(0, bookmark.startOffset - pos);
    }
    if (endNode === null && pos + len >= bookmark.endOffset) {
      endNode = node;
      endLocal = Math.max(0, bookmark.endOffset - pos);
      break;
    }
    pos += len;
    node = walker.nextNode();
  }

  if (!startNode || !endNode) return null;
  const restored = document.createRange();
  restored.setStart(startNode, Math.min(startLocal, startNode.nodeValue.length));
  restored.setEnd(endNode, Math.min(endLocal, endNode.nodeValue.length));
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(restored);
  return restored;
}

function removeFormatInRange(root, range, formatKey) {
  const spec = FORMAT_BY_KEY.get(formatKey);
  if (!spec) return;

  const outerAncestor = closestMatchingAncestor(range.commonAncestorContainer, root, formatKey);
  if (outerAncestor) {
    splitAndUnwrapElement(outerAncestor, range, formatKey);
    return;
  }

  const candidates = new Set();
  const textNodes = getIntersectingTextNodes(root, range);
  for (const tn of textNodes) {
    let cur = tn.parentNode;
    while (cur && cur !== root) {
      if (matchesFormat(cur, formatKey)) {
        candidates.add(cur);
      }
      cur = cur.parentNode;
    }
  }
  const ordered = Array.from(candidates).sort((a, b) => (a.contains(b) ? 1 : b.contains(a) ? -1 : 0));
  for (const el of ordered) {
    if (el.isConnected && range.intersectsNode(el)) {
      splitAndUnwrapElement(el, range, formatKey);
    }
  }
}

function applyFormatInRange(root, range, formatKey, attrs = {}) {
  const wrapper = document.createElement(formatKey);
  if (formatKey === "a" && attrs.href) {
    wrapper.setAttribute("href", attrs.href);
  }
  const contents = range.extractContents();
  wrapper.appendChild(contents);

  const nestedMatches = [];
  const walker = document.createTreeWalker(wrapper, NodeFilter.SHOW_ELEMENT);
  let cur = walker.nextNode();
  while (cur) {
    if (matchesFormat(cur, formatKey)) nestedMatches.push(cur);
    cur = walker.nextNode();
  }
  for (const dup of nestedMatches) {
    unwrapElement(dup);
  }

  range.insertNode(wrapper);
}

function notifyEditorChange(editor) {
  const cb = editorCallbacks.get(editor);
  if (cb) {
    cb(serializeRichEditor(editor, { singleLine: editor.dataset.singleLine === "true" }));
  }
}

function applyToggle(formatKey, attrs = {}) {
  if (!activeEditor || !savedRange || savedRange.collapsed) return;
  const bookmark = getBoundaryBookmark(activeEditor, savedRange);
  const currentlyActive = isFormatActive(activeEditor, savedRange, formatKey);

  if (currentlyActive) {
    removeFormatInRange(activeEditor, savedRange, formatKey);
  } else {
    applyFormatInRange(activeEditor, savedRange, formatKey, attrs);
  }

  normalizeInlineTree(activeEditor);
  cleanupEmptyState(activeEditor);
  activeEditor.focus({ preventScroll: true });
  savedRange = restoreSelectionFromBookmark(activeEditor, bookmark);
  lastFocusedEditor = activeEditor;
  lastCaretRange = savedRange ? savedRange.cloneRange() : null;
  notifyEditorChange(activeEditor);
  updateMenuStateAndPosition();
}

/* --- Плавающее контекстное меню --- */

function ensureMenuDom() {
  if (menuEl) return menuEl;

  menuEl = document.createElement("div");
  menuEl.className = "selection-menu hidden";
  menuEl.setAttribute("role", "toolbar");
  menuEl.setAttribute("aria-label", "Форматирование выделенного текста");

  buttonsRowEl = document.createElement("div");
  buttonsRowEl.className = "selection-menu__row";

  menuButtons = new Map();
  for (const item of FORMAT_ITEMS) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "selection-menu__btn";
    btn.textContent = item.label;
    btn.title = item.title;
    btn.setAttribute("aria-pressed", "false");

    btn.addEventListener("mousedown", (e) => e.preventDefault());

    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (!activeEditor || !savedRange || savedRange.collapsed) return;

      if (item.needsUrl) {
        if (isFormatActive(activeEditor, savedRange, "a")) {
          applyToggle("a");
        } else {
          enterLinkMode();
        }
        return;
      }
      applyToggle(item.key);
    });

    buttonsRowEl.appendChild(btn);
    menuButtons.set(item.key, btn);
  }

  const emojiBtn = document.createElement("button");
  emojiBtn.type = "button";
  emojiBtn.className = "selection-menu__btn";
  emojiBtn.textContent = "Эмодзи";
  emojiBtn.title = "Вставить кастомный эмодзи";
  emojiBtn.addEventListener("mousedown", (e) => e.preventDefault());
  emojiBtn.addEventListener("click", (e) => {
    e.preventDefault();
    e.stopPropagation();
    if (activeEditor && savedRange) {
      lastFocusedEditor = activeEditor;
      lastCaretRange = savedRange.cloneRange();
    }
    hideSelectionMenu();
    onEmojiMenuRequest?.();
  });
  buttonsRowEl.appendChild(emojiBtn);

  linkFormEl = document.createElement("form");
  linkFormEl.className = "selection-menu__link-form hidden";

  linkInputEl = document.createElement("input");
  linkInputEl.type = "url";
  linkInputEl.className = "input selection-menu__link-input";
  linkInputEl.placeholder = "https://example.com";

  const applyLinkBtn = document.createElement("button");
  applyLinkBtn.type = "submit";
  applyLinkBtn.className = "btn btn--primary btn--sm";
  applyLinkBtn.textContent = "Готово";

  const cancelLinkBtn = document.createElement("button");
  cancelLinkBtn.type = "button";
  cancelLinkBtn.className = "btn btn--ghost btn--sm";
  cancelLinkBtn.textContent = "Отмена";
  cancelLinkBtn.addEventListener("click", () => {
    exitLinkMode({ restoreFocus: true });
  });

  linkFormEl.addEventListener("submit", (e) => {
    e.preventDefault();
    const rawUrl = linkInputEl.value.trim();
    if (!isSafeUrl(rawUrl)) {
      linkInputEl.focus();
      linkInputEl.setCustomValidity("Введите ссылку с https://, http://, mailto:, tg:// или #якорем");
      linkInputEl.reportValidity();
      return;
    }
    linkInputEl.setCustomValidity("");
    exitLinkMode({ restoreFocus: false });
    applyToggle("a", { href: rawUrl });
  });

  linkInputEl.addEventListener("input", () => linkInputEl.setCustomValidity(""));
  linkInputEl.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      e.preventDefault();
      exitLinkMode({ restoreFocus: true });
    }
  });

  linkFormEl.append(linkInputEl, applyLinkBtn, cancelLinkBtn);
  menuEl.append(buttonsRowEl, linkFormEl);
  document.body.appendChild(menuEl);
  return menuEl;
}

function enterLinkMode() {
  ensureMenuDom();
  isLinkMode = true;
  buttonsRowEl.classList.add("hidden");
  linkFormEl.classList.remove("hidden");
  linkInputEl.value = "https://";
  positionMenuForRange(savedRange);
  setTimeout(() => {
    linkInputEl.focus();
    linkInputEl.setSelectionRange(linkInputEl.value.length, linkInputEl.value.length);
  }, 10);
}

function exitLinkMode({ restoreFocus = false } = {}) {
  isLinkMode = false;
  if (!menuEl) return;
  linkFormEl.classList.add("hidden");
  buttonsRowEl.classList.remove("hidden");
  if (restoreFocus && activeEditor && savedRange) {
    activeEditor.focus({ preventScroll: true });
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(savedRange);
    positionMenuForRange(savedRange);
  }
}

function hideSelectionMenu() {
  if (!menuEl) return;
  isLinkMode = false;
  linkFormEl?.classList.add("hidden");
  buttonsRowEl?.classList.remove("hidden");
  menuEl.classList.add("hidden");
  activeEditor = null;
  savedRange = null;
}

function positionMenuForRange(range) {
  if (!menuEl || !range) return;
  menuEl.classList.remove("hidden");

  const rects = range.getClientRects();
  const rect = rects.length ? range.getBoundingClientRect() : null;
  if (!rect || (rect.width === 0 && rect.height === 0)) {
    hideSelectionMenu();
    return;
  }

  const menuRect = menuEl.getBoundingClientRect();
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const headerBottom = document.querySelector(".studio-header")?.getBoundingClientRect().bottom || 54;
  const isTouch = window.matchMedia?.("(pointer: coarse)").matches;

  let left = rect.left + rect.width / 2 - menuRect.width / 2;
  left = Math.max(MENU_MARGIN_PX, Math.min(vw - menuRect.width - MENU_MARGIN_PX, left));

  let top;
  if (isTouch) {
    top = rect.bottom + MENU_OFFSET_PX;
    if (top + menuRect.height > vh - MENU_MARGIN_PX) {
      top = Math.max(headerBottom + MENU_MARGIN_PX, rect.top - menuRect.height - MENU_OFFSET_PX);
    }
  } else {
    top = rect.top - menuRect.height - MENU_OFFSET_PX;
    if (top < headerBottom + MENU_MARGIN_PX) {
      top = Math.min(vh - menuRect.height - MENU_MARGIN_PX, rect.bottom + MENU_OFFSET_PX);
    }
  }

  menuEl.style.left = `${Math.round(left)}px`;
  menuEl.style.top = `${Math.round(top)}px`;
}

function updateMenuStateAndPosition() {
  if (isLinkMode) return;
  const sel = window.getSelection();
  if (!sel || sel.rangeCount === 0 || sel.isCollapsed) {
    hideSelectionMenu();
    return;
  }

  const range = sel.getRangeAt(0);
  const startEl = range.startContainer.nodeType === Node.ELEMENT_NODE
    ? range.startContainer
    : range.startContainer.parentElement;
  const editor = startEl?.closest?.('[data-rich-editor="true"]');

  if (!editor || !editor.contains(range.endContainer) || !range.toString().trim()) {
    hideSelectionMenu();
    return;
  }

  ensureMenuDom();
  activeEditor = editor;
  savedRange = range.cloneRange();
  lastFocusedEditor = editor;
  lastCaretRange = range.cloneRange();

  for (const item of FORMAT_ITEMS) {
    const btn = menuButtons.get(item.key);
    if (!btn) continue;
    const isActive = isFormatActive(editor, savedRange, item.key);
    btn.classList.toggle("is-active", isActive);
    btn.setAttribute("aria-pressed", String(isActive));
  }

  positionMenuForRange(savedRange);
}

function scheduleMenuUpdate() {
  if (isLinkMode) return;
  clearTimeout(selectionTimer);
  selectionTimer = setTimeout(updateMenuStateAndPosition, SELECTION_DEBOUNCE_MS);
}

export function initSelectionMenu(options = {}) {
  onEmojiMenuRequest = options.onOpenEmojiPicker || null;
  if (initialized) return;
  initialized = true;
  ensureMenuDom();

  document.addEventListener("selectionchange", scheduleMenuUpdate);
  document.addEventListener("mouseup", () => setTimeout(updateMenuStateAndPosition, 0));
  document.addEventListener("keyup", (e) => {
    if (e.key === "Escape") {
      hideSelectionMenu();
      return;
    }
    scheduleMenuUpdate();
  });

  document.addEventListener("pointerdown", (e) => {
    if (menuEl && menuEl.contains(e.target)) return;
    if (isLinkMode) {
      hideSelectionMenu();
    }
  });

  window.addEventListener("scroll", () => {
    if (!menuEl || menuEl.classList.contains("hidden")) return;
    if (isLinkMode && savedRange) {
      positionMenuForRange(savedRange);
      return;
    }
    scheduleMenuUpdate();
  }, { passive: true });

  window.addEventListener("resize", () => {
    if (menuEl && !menuEl.classList.contains("hidden") && savedRange) {
      positionMenuForRange(savedRange);
    }
  }, { passive: true });
}

/** Вставляет кастомный эмодзи в последнюю сохранённую позицию курсора. */
export function insertCustomEmojiAtCaret({ custom_emoji_id, emoji }) {
  if (!lastFocusedEditor || !lastFocusedEditor.isConnected) return false;
  lastFocusedEditor.focus({ preventScroll: true });

  const sel = window.getSelection();
  let range = null;
  if (lastCaretRange && lastFocusedEditor.contains(lastCaretRange.startContainer)) {
    range = lastCaretRange.cloneRange();
  } else if (sel && sel.rangeCount > 0 && lastFocusedEditor.contains(sel.getRangeAt(0).startContainer)) {
    range = sel.getRangeAt(0).cloneRange();
  } else {
    range = document.createRange();
    range.selectNodeContents(lastFocusedEditor);
    range.collapse(false);
  }

  range.deleteContents();
  const node = buildTgEmojiNode(custom_emoji_id, emoji);
  range.insertNode(node);
  range.setStartAfter(node);
  range.collapse(true);
  sel.removeAllRanges();
  sel.addRange(range);
  lastCaretRange = range.cloneRange();

  cleanupEmptyState(lastFocusedEditor);
  notifyEditorChange(lastFocusedEditor);
  return true;
}

export function setActiveRichEditor(editorEl) {
  lastFocusedEditor = editorEl;
}

/** Создаёт contenteditable-поле с визуальной разметкой, безопасной вставкой и поддержкой контекстного меню. */
export function makeRichEditor(value, placeholder, onInput, { singleLine = false, isDisplay = false } = {}) {
  const el = document.createElement("div");
  el.className = `rich-editor${singleLine ? " rich-editor--single" : ""}${isDisplay ? " rich-editor--display" : ""}`;
  el.contentEditable = "true";
  el.dataset.richEditor = "true";
  el.dataset.singleLine = singleLine ? "true" : "false";
  el.dataset.placeholder = placeholder || "";
  el.setAttribute("role", "textbox");
  el.setAttribute("aria-multiline", singleLine ? "false" : "true");
  el.spellcheck = true;

  if (value) {
    el.appendChild(parseSafeInlineToFragment(String(value), { singleLine }));
  }
  cleanupEmptyState(el);

  editorCallbacks.set(el, onInput);

  const rememberCaret = () => {
    lastFocusedEditor = el;
    const sel = window.getSelection();
    if (sel && sel.rangeCount > 0 && el.contains(sel.getRangeAt(0).startContainer)) {
      lastCaretRange = sel.getRangeAt(0).cloneRange();
    }
  };

  el.addEventListener("focus", rememberCaret);
  el.addEventListener("mouseup", rememberCaret);
  el.addEventListener("touchend", rememberCaret);
  el.addEventListener("keyup", rememberCaret);

  el.addEventListener("input", () => {
    cleanupEmptyState(el);
    rememberCaret();
    notifyEditorChange(el);
  });

  el.addEventListener("blur", () => {
    cleanupEmptyState(el);
    notifyEditorChange(el);
  });

  el.addEventListener("keydown", (e) => {
    if (singleLine && e.key === "Enter") {
      e.preventDefault();
      return;
    }

    if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
    const key = e.key.toLowerCase();
    const shortcutMap = { b: "b", i: "i", u: "u" };
    if (shortcutMap[key] || key === "k") {
      const sel = window.getSelection();
      if (!sel || sel.rangeCount === 0 || sel.isCollapsed) return;
      e.preventDefault();
      activeEditor = el;
      savedRange = sel.getRangeAt(0).cloneRange();
      ensureMenuDom();
      if (key === "k") {
        if (isFormatActive(el, savedRange, "a")) {
          applyToggle("a");
        } else {
          enterLinkMode();
        }
      } else {
        applyToggle(shortcutMap[key]);
      }
    }
  });

  el.addEventListener("paste", (e) => {
    e.preventDefault();
    const htmlData = e.clipboardData?.getData("text/html") || "";
    const textData = e.clipboardData?.getData("text/plain") || "";
    const sel = window.getSelection();
    if (!sel || sel.rangeCount === 0) return;

    const range = sel.getRangeAt(0);
    range.deleteContents();

    let frag;
    if (htmlData) {
      frag = parseSafeInlineToFragment(htmlData, { singleLine });
    } else {
      frag = document.createDocumentFragment();
      const lines = singleLine
        ? [textData.replace(/[\r\n]+/g, " ")]
        : textData.replace(/\r\n/g, "\n").split("\n");
      lines.forEach((line, idx) => {
        if (idx > 0) frag.appendChild(document.createElement("br"));
        if (line) frag.appendChild(document.createTextNode(line));
      });
    }

    const lastInserted = frag.lastChild;
    range.insertNode(frag);
    if (lastInserted) {
      range.setStartAfter(lastInserted);
      range.collapse(true);
      sel.removeAllRanges();
      sel.addRange(range);
    }

    normalizeInlineTree(el);
    cleanupEmptyState(el);
    rememberCaret();
    notifyEditorChange(el);
  });

  return el;
}