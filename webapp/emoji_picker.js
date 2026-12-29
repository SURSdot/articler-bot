/** Клавиатура-пикер кастомных эмодзи (монохром, Articulat CF) с добавлением паков по ссылке. */

import { api } from "./api.js?v=12";

const emojiLookup = new Map();
let packsState = [];
let activePackName = "";
let pickerEl = null;
let tabsEl = null;
let gridEl = null;
let errorEl = null;
let addInputEl = null;
let onSelectCallback = null;
let onPacksChangedCallback = null;
let initialized = false;

export function setEmojiPacks(packs) {
  packsState = Array.isArray(packs) ? packs : [];
  emojiLookup.clear();
  for (const pack of packsState) {
    for (const item of pack.items || []) {
      emojiLookup.set(String(item.custom_emoji_id), {
        custom_emoji_id: String(item.custom_emoji_id),
        emoji: item.emoji || "🙂",
        thumb_url: item.thumb_url || "",
      });
    }
  }
  if (!packsState.some((p) => p.short_name === activePackName)) {
    activePackName = packsState[0]?.short_name || "";
  }
  if (pickerEl && !pickerEl.classList.contains("hidden")) {
    renderPickerContents();
  }
}

export function getEmojiPreview(customEmojiId) {
  return emojiLookup.get(String(customEmojiId)) || null;
}

function showPickerError(msg) {
  if (!errorEl) return;
  if (!msg) {
    errorEl.classList.add("hidden");
    errorEl.textContent = "";
    return;
  }
  errorEl.textContent = msg;
  errorEl.classList.remove("hidden");
}

function renderPickerContents() {
  if (!tabsEl || !gridEl) return;
  tabsEl.innerHTML = "";
  gridEl.innerHTML = "";

  if (!packsState.length) {
    const empty = document.createElement("div");
    empty.className = "emoji-picker__empty";
    empty.textContent = "Паков пока нет. Вставьте ссылку t.me/addemoji/... выше или отправьте /addemoji боту.";
    gridEl.appendChild(empty);
    return;
  }

  for (const pack of packsState) {
    const tabWrap = document.createElement("div");
    tabWrap.className = `emoji-picker__tab${pack.short_name === activePackName ? " active" : ""}`;

    const tabBtn = document.createElement("button");
    tabBtn.type = "button";
    tabBtn.className = "emoji-picker__tab-btn";
    tabBtn.textContent = pack.title;
    tabBtn.addEventListener("click", () => {
      activePackName = pack.short_name;
      renderPickerContents();
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "emoji-picker__tab-del";
    delBtn.textContent = "✕";
    delBtn.title = "Удалить пак";
    delBtn.setAttribute("aria-label", `Удалить пак ${pack.title}`);
    delBtn.addEventListener("click", async (e) => {
      e.stopPropagation();
      try {
        await api.deleteEmojiPack(pack.short_name);
        const next = packsState.filter((p) => p.short_name !== pack.short_name);
        setEmojiPacks(next);
        onPacksChangedCallback?.(next, "Пак удалён");
      } catch (err) {
        showPickerError(err.message);
      }
    });

    tabWrap.append(tabBtn, delBtn);
    tabsEl.appendChild(tabWrap);
  }

  const currentPack = packsState.find((p) => p.short_name === activePackName) || packsState[0];
  for (const item of currentPack.items || []) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "emoji-picker__cell";
    btn.title = item.emoji;

    if (item.thumb_url) {
      const img = document.createElement("img");
      img.className = "emoji-picker__img";
      img.src = item.thumb_url;
      img.alt = item.emoji;
      img.loading = "lazy";
      img.addEventListener("error", () => {
        img.replaceWith(document.createTextNode(item.emoji));
      });
      btn.appendChild(img);
    } else {
      btn.textContent = item.emoji;
    }

    btn.addEventListener("mousedown", (e) => e.preventDefault());
    btn.addEventListener("click", () => {
      onSelectCallback?.({
        custom_emoji_id: String(item.custom_emoji_id),
        emoji: item.emoji || "🙂",
        thumb_url: item.thumb_url || "",
      });
    });

    gridEl.appendChild(btn);
  }
}

function ensurePickerDom() {
  if (pickerEl) return pickerEl;

  pickerEl = document.createElement("div");
  pickerEl.className = "emoji-picker hidden";
  pickerEl.setAttribute("role", "dialog");
  pickerEl.setAttribute("aria-label", "Премиум-эмодзи");

  const head = document.createElement("div");
  head.className = "emoji-picker__head";

  const title = document.createElement("span");
  title.className = "emoji-picker__title";
  title.textContent = "Премиум-эмодзи";

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "icon-btn";
  closeBtn.textContent = "✕";
  closeBtn.setAttribute("aria-label", "Закрыть панель эмодзи");
  closeBtn.addEventListener("click", closeEmojiPicker);

  head.append(title, closeBtn);

  const addForm = document.createElement("form");
  addForm.className = "emoji-picker__add";

  addInputEl = document.createElement("input");
  addInputEl.type = "text";
  addInputEl.className = "input emoji-picker__add-input";
  addInputEl.placeholder = "https://t.me/addemoji/имя_пака";

  const addBtn = document.createElement("button");
  addBtn.type = "submit";
  addBtn.className = "btn btn--secondary btn--sm";
  addBtn.textContent = "Добавить";

  addForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const raw = addInputEl.value.trim();
    if (!raw) return;
    showPickerError("");
    addBtn.disabled = true;
    try {
      const res = await api.addEmojiPack(raw);
      addInputEl.value = "";
      activePackName = res.added.short_name;
      setEmojiPacks(res.items);
      onPacksChangedCallback?.(res.items, `Добавлено: ${res.added.title}`);
    } catch (err) {
      showPickerError(err.message);
    } finally {
      addBtn.disabled = false;
    }
  });

  addForm.append(addInputEl, addBtn);

  errorEl = document.createElement("div");
  errorEl.className = "notice notice--warn emoji-picker__error hidden";

  tabsEl = document.createElement("div");
  tabsEl.className = "emoji-picker__tabs";

  gridEl = document.createElement("div");
  gridEl.className = "emoji-picker__grid";

  pickerEl.append(head, addForm, errorEl, tabsEl, gridEl);
  document.body.appendChild(pickerEl);
  return pickerEl;
}

export function initEmojiPicker({ onSelect, onPacksChanged }) {
  if (initialized) return;
  initialized = true;
  onSelectCallback = onSelect;
  onPacksChangedCallback = onPacksChanged;
  ensurePickerDom();

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && isEmojiPickerOpen()) {
      closeEmojiPicker();
    }
  });
}

export function isEmojiPickerOpen() {
  return Boolean(pickerEl && !pickerEl.classList.contains("hidden"));
}

export function openEmojiPicker() {
  ensurePickerDom();
  showPickerError("");
  renderPickerContents();
  pickerEl.classList.remove("hidden");
}

export function closeEmojiPicker() {
  pickerEl?.classList.add("hidden");
}

export function toggleEmojiPicker() {
  if (isEmojiPickerOpen()) closeEmojiPicker();
  else openEmojiPicker();
}