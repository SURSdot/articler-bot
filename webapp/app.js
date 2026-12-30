/** Главный контроллер Articler: темы, фуллскрин, контекстное меню, кастомные эмодзи, смена типа блоков, медиа и импорт. */

import { api } from "./api.js?v=13";
import {
  BLOCK_CATALOG,
  CODE_LANGUAGES,
  TEXT_BLOCK_TYPES,
  convertTextBlock,
  createDefaultBlock,
  getBlockLabel,
  isTextBlock,
  renderSafePreviewHtml,
} from "./blocks.js?v=13";
import {
  closeEmojiPicker,
  getEmojiPreview,
  initEmojiPicker,
  isEmojiPickerOpen,
  setEmojiPacks,
  toggleEmojiPicker,
} from "./emoji_picker.js?v=13";
import { initSelectionMenu, insertCustomEmojiAtCaret, makeRichEditor } from "./rich_editor.js?v=13";

const tg = window.Telegram?.WebApp;

const THEME_STORAGE_KEY = "article_studio_theme";
const AUTOSAVE_DELAY_MS = 1000;
const TOAST_DURATION_MS = 3200;
const DESKTOP_PLATFORMS = new Set(["tdesktop", "macos", "web", "weba", "webk", "unigram"]);

const MEDIA_ACCEPT_MAP = {
  photo: "image/jpeg,image/png,image/webp",
  video: "video/mp4,video/webm",
  audio: "audio/mpeg,audio/ogg,audio/mp4,audio/x-wav",
  document: "application/pdf,application/zip,text/plain",
};

const MEDIA_UPLOAD_LABELS = {
  photo: "Загрузить фото",
  video: "Загрузить видео",
  audio: "Загрузить аудио",
  document: "Загрузить файл",
};

const state = {
  user: null,
  limits: {
    max_chars: 32768,
    max_blocks: 500,
    max_media: 50,
    max_upload_size_mb: 20,
    max_import_chars: 200000,
  },
  articles: [],
  channels: [],
  media: [],
  activeArticle: null,
  activeTab: "articles",
  dirty: false,
  editVersion: 0,
  savedVersion: 0,
  savePromise: null,
  lastCompiledHtml: "",
  saveTimer: null,
  toastTimer: null,
  importTarget: "new",
  importFormat: "auto",
  importMode: "append",
};

const els = {
  saveStatus: document.getElementById("save-status"),
  btnSaveNow: document.getElementById("btn-save-now"),
  usagePill: document.getElementById("usage-pill"),
  usageRail: document.getElementById("usage-rail"),
  usageBarFill: document.getElementById("usage-bar-fill"),
  themeToggle: document.getElementById("theme-toggle"),
  tabs: document.getElementById("tabs"),
  views: {
    articles: document.getElementById("view-articles"),
    editor: document.getElementById("view-editor"),
    preview: document.getElementById("view-preview"),
    publish: document.getElementById("view-publish"),
    media: document.getElementById("view-media"),
  },
  articlesList: document.getElementById("articles-list"),
  btnOpenImportList: document.getElementById("btn-open-import-list"),
  btnOpenImportEditor: document.getElementById("btn-open-import-editor"),
  btnCreateArticle: document.getElementById("btn-create-article"),
  articleTitle: document.getElementById("article-title"),
  settingRtl: document.getElementById("setting-rtl"),
  settingSkipEntities: document.getElementById("setting-skip-entities"),
  blocksContainer: document.getElementById("blocks-container"),
  blockPalette: document.getElementById("block-palette"),
  btnRefreshPreview: document.getElementById("btn-refresh-preview"),
  previewMetrics: document.getElementById("preview-metrics"),
  previewWarnings: document.getElementById("preview-warnings"),
  previewSurface: document.getElementById("preview-surface"),
  compiledHtmlView: document.getElementById("compiled-html-view"),
  btnCopyHtml: document.getElementById("btn-copy-html"),
  btnSendPreview: document.getElementById("btn-send-preview"),
  publishChannelsEmpty: document.getElementById("publish-channels-empty"),
  publishChannelSelect: document.getElementById("publish-channel-select"),
  optSilent: document.getElementById("opt-silent"),
  optProtect: document.getElementById("opt-protect"),
  btnPublishNew: document.getElementById("btn-publish-new"),
  btnPublishUpdate: document.getElementById("btn-publish-update"),
  publishedMeta: document.getElementById("published-meta"),
  connectChannelInput: document.getElementById("connect-channel-input"),
  btnConnectChannel: document.getElementById("btn-connect-channel"),
  channelsList: document.getElementById("channels-list"),
  mediaFileInput: document.getElementById("media-file-input"),
  mediaList: document.getElementById("media-list"),
  importModal: document.getElementById("import-modal"),
  importModalTitle: document.getElementById("import-modal-title"),
  btnCloseImport: document.getElementById("btn-close-import"),
  btnCancelImport: document.getElementById("btn-cancel-import"),
  btnSubmitImport: document.getElementById("btn-submit-import"),
  importFormatGroup: document.getElementById("import-format-group"),
  importModeGroupWrap: document.getElementById("import-mode-group-wrap"),
  importModeGroup: document.getElementById("import-mode-group"),
  importTitleWrap: document.getElementById("import-title-wrap"),
  importTitleInput: document.getElementById("import-title-input"),
  importFileInput: document.getElementById("import-file-input"),
  importTextarea: document.getElementById("import-textarea"),
  importError: document.getElementById("import-error"),
  toast: document.getElementById("toast"),
};

/* --- Тема оформления (монохром светлая / тёмная + Telegram) --- */

function getCurrentTheme() {
  return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
}

function applyTheme(theme, { persist = false } = {}) {
  const normalized = theme === "dark" ? "dark" : "light";
  document.documentElement.setAttribute("data-theme", normalized);
  els.themeToggle.textContent = normalized === "dark" ? "Светлая" : "Тёмная";
  els.themeToggle.setAttribute("aria-pressed", String(normalized === "dark"));

  if (persist) {
    try {
      localStorage.setItem(THEME_STORAGE_KEY, normalized);
    } catch {
      // ignore storage restrictions
    }
  }

  const canvasColor = normalized === "dark" ? "#000000" : "#F7F7F7";
  try {
    tg?.setHeaderColor?.(canvasColor);
    tg?.setBackgroundColor?.(canvasColor);
  } catch {
    // ignore on older Telegram clients
  }
}

function initTheme() {
  applyTheme(getCurrentTheme(), { persist: false });

  els.themeToggle.addEventListener("click", () => {
    const next = getCurrentTheme() === "dark" ? "light" : "dark";
    applyTheme(next, { persist: true });
  });

  const mq = window.matchMedia?.("(prefers-color-scheme: dark)");
  mq?.addEventListener?.("change", (ev) => {
    try {
      if (!localStorage.getItem(THEME_STORAGE_KEY)) {
        applyTheme(ev.matches ? "dark" : "light", { persist: false });
      }
    } catch {
      applyTheme(ev.matches ? "dark" : "light", { persist: false });
    }
  });

  tg?.onEvent?.("themeChanged", () => {
    try {
      if (!localStorage.getItem(THEME_STORAGE_KEY) && tg?.colorScheme) {
        applyTheme(tg.colorScheme, { persist: false });
      }
    } catch {
      // ignore
    }
  });
}

/* --- Утилиты и фуллскрин для десктопа --- */

function haptic(type = "light") {
  try {
    tg?.HapticFeedback?.impactOccurred?.(type);
  } catch {
    // ignore outside Telegram
  }
}

function showToast(message, isError = false) {
  els.toast.textContent = message;
  els.toast.classList.toggle("error", isError);
  els.toast.classList.remove("hidden");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => els.toast.classList.add("hidden"), TOAST_DURATION_MS);
}

function setStatus(text) {
  els.saveStatus.textContent = text;
}

function applySafeAreas() {
  if (!tg) return;
  const top = tg.contentSafeAreaInset?.top || 0;
  const bottom = tg.safeAreaInset?.bottom || 0;
  document.documentElement.style.setProperty("--tg-content-safe-area-inset-top", `${top}px`);
  document.documentElement.style.setProperty("--tg-safe-area-inset-bottom", `${bottom}px`);
}

function requestDesktopFullscreen() {
  if (!tg) return;
  const platform = String(tg.platform || "").toLowerCase();
  if (!DESKTOP_PLATFORMS.has(platform)) return;
  if (tg.isFullscreen) return;
  if (typeof tg.requestFullscreen !== "function") return;
  if (typeof tg.isVersionAtLeast === "function" && !tg.isVersionAtLeast("8.0")) return;

  try {
    tg.requestFullscreen();
  } catch {
    // Остаёмся в expand(), если клиент отклонил полноэкранный режим
  }
}

function countPlainChars(rawHtml) {
  return String(rawHtml ?? "")
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<[^>]+>/g, "")
    .length;
}

function countArticleChars(article) {
  if (!article) return 0;
  let total = 0;
  for (const block of article.blocks || []) {
    if (typeof block.text === "string") total += countPlainChars(block.text);
    if (typeof block.summary === "string") total += countPlainChars(block.summary);
    if (typeof block.credit === "string") total += countPlainChars(block.credit);
    if (typeof block.caption === "string") total += countPlainChars(block.caption);
    if (typeof block.code === "string") total += block.code.length;
    if (typeof block.expression === "string") total += block.expression.length;
    if (Array.isArray(block.items)) {
      for (const item of block.items) {
        if (typeof item === "string") total += countPlainChars(item);
        else if (item && typeof item.text === "string") total += countPlainChars(item.text);
      }
    }
    if (Array.isArray(block.rows)) {
      for (const row of block.rows) {
        if (Array.isArray(row)) {
          for (const cell of row) total += countPlainChars(cell);
        }
      }
    }
  }
  return total;
}

function updateUsagePill(exactChars = null) {
  if (!state.activeArticle) {
    els.usageBarFill.style.width = "0%";
    els.usageBarFill.classList.remove("warn", "danger");
    return;
  }
  const value = exactChars !== null ? exactChars : countArticleChars(state.activeArticle);
  const max = state.limits.max_chars;
  const pct = Math.min(100, Math.round((value / max) * 1000) / 10);
  const isWarn = value > max * 0.8 && value <= max;
  const isDanger = value > max;

  els.usagePill.textContent = `${value.toLocaleString("ru-RU")} / ${max.toLocaleString("ru-RU")}`;
  els.usagePill.classList.toggle("warn", isWarn);
  els.usagePill.classList.toggle("danger", isDanger);

  els.usageBarFill.style.width = `${pct}%`;
  els.usageBarFill.classList.toggle("warn", isWarn);
  els.usageBarFill.classList.toggle("danger", isDanger);
}

function syncBackButton() {
  if (!tg?.BackButton) return;
  if (state.activeArticle) tg.BackButton.show();
  else tg.BackButton.hide();
}

function switchView(viewName) {
  state.activeTab = viewName;
  const isArticles = viewName === "articles";

  els.tabs.classList.toggle("hidden", isArticles);
  els.btnSaveNow.classList.toggle("hidden", isArticles);
  els.usagePill.classList.toggle("hidden", isArticles);
  els.usageRail.classList.toggle("hidden", isArticles);
  els.saveStatus.classList.toggle("hidden", isArticles);

  if (viewName !== "editor") {
    closeEmojiPicker();
  }

  Object.entries(els.views).forEach(([key, node]) => {
    node.classList.toggle("hidden", key !== viewName);
  });

  els.tabs.querySelectorAll(".studio-nav__item").forEach((btn) => {
    const isActive = btn.dataset.tab === viewName;
    btn.classList.toggle("active", isActive);
    btn.setAttribute("aria-selected", String(isActive));
  });

  syncBackButton();
  if (viewName === "preview") {
    refreshPreview();
  } else if (viewName === "publish") {
    renderPublishView();
  } else if (viewName === "media") {
    renderMediaLibrary();
  }
}

/* --- Модальное окно импорта готовой разметки --- */

function syncImportSegmentedButtons(groupEl, attrName, currentValue) {
  groupEl.querySelectorAll(".segmented__btn").forEach((btn) => {
    const active = btn.dataset[attrName] === currentValue;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
}

function openImportModal(target = "new") {
  closeEmojiPicker();
  state.importTarget = target === "current" && state.activeArticle ? "current" : "new";
  state.importFormat = "auto";
  state.importMode = "append";

  const isCurrent = state.importTarget === "current";
  els.importModalTitle.textContent = isCurrent ? "Импорт в текущую статью" : "Импорт новой статьи";
  els.importModeGroupWrap.classList.toggle("hidden", !isCurrent);
  els.importTitleWrap.classList.toggle("hidden", isCurrent);
  els.importTitleInput.value = "";
  els.importTextarea.value = "";
  els.importError.classList.add("hidden");
  els.importError.textContent = "";

  syncImportSegmentedButtons(els.importFormatGroup, "format", state.importFormat);
  syncImportSegmentedButtons(els.importModeGroup, "mode", state.importMode);

  els.importModal.classList.remove("hidden");
  document.body.classList.add("modal-open");
  setTimeout(() => els.importTextarea.focus(), 40);
}

function closeImportModal() {
  els.importModal.classList.add("hidden");
  document.body.classList.remove("modal-open");
}

function showImportError(message) {
  els.importError.textContent = message;
  els.importError.classList.remove("hidden");
}

async function submitImport() {
  const rawText = els.importTextarea.value.trim();
  if (!rawText) {
    showImportError("Вставьте текст с разметкой или выберите файл.");
    els.importTextarea.focus();
    return;
  }

  els.importError.classList.add("hidden");
  els.btnSubmitImport.disabled = true;

  try {
    if (state.importTarget === "current" && state.activeArticle) {
      const savedOk = await saveActiveArticle({ silent: true });
      if (!savedOk) {
        showImportError("Не удалось сохранить текущие правки перед импортом.");
        return;
      }
      const res = await api.importIntoArticle(state.activeArticle.id, {
        text: rawText,
        format: state.importFormat,
        mode: state.importMode,
      });
      state.activeArticle = res.article;
      state.activeArticle.blocks = Array.isArray(state.activeArticle.blocks) ? state.activeArticle.blocks : [];
      state.editVersion = 0;
      state.savedVersion = 0;
      state.dirty = false;

      const idx = state.articles.findIndex((a) => a.id === res.article.id);
      if (idx >= 0) state.articles[idx] = res.article;

      renderBlocks();
      updateUsagePill();
      setStatus("Сохранено");
      closeImportModal();
      switchView("editor");
      haptic("medium");

      const warnSuffix = res.warnings?.length ? ` (${res.warnings[0]})` : "";
      showToast(`Импортировано блоков: ${res.imported_count} (${res.detected_format})${warnSuffix}`);
    } else {
      const res = await api.importNewArticle({
        text: rawText,
        format: state.importFormat,
        title: els.importTitleInput.value.trim(),
      });
      state.articles.unshift(res.article);
      closeImportModal();
      await openArticle(res.article.id);
      haptic("medium");

      const warnSuffix = res.warnings?.length ? ` (${res.warnings[0]})` : "";
      showToast(`Импортировано блоков: ${res.imported_count} (${res.detected_format})${warnSuffix}`);
    }
  } catch (err) {
    showImportError(err.message);
  } finally {
    els.btnSubmitImport.disabled = false;
  }
}

/* --- Автосохранение (очередь без потери ссылок на блоки) --- */

function scheduleAutosave() {
  if (!state.activeArticle) return;
  state.editVersion += 1;
  state.dirty = true;
  setStatus("Есть изменения");
  updateUsagePill();
  clearTimeout(state.saveTimer);
  state.saveTimer = setTimeout(() => {
    saveActiveArticle({ silent: true });
  }, AUTOSAVE_DELAY_MS);
}

async function saveActiveArticle({ silent = false, force = false } = {}) {
  if (!state.activeArticle) return true;
  clearTimeout(state.saveTimer);

  if (state.savePromise) {
    const prevOk = await state.savePromise;
    if (!force && state.editVersion <= state.savedVersion) {
      return prevOk;
    }
  }

  const runSaveLoop = async () => {
    let shouldForce = force;
    let lastOk = true;

    while (state.activeArticle && (shouldForce || state.editVersion > state.savedVersion)) {
      const targetArticle = state.activeArticle;
      const targetVersion = state.editVersion;
      shouldForce = false;

      setStatus("Сохранение");
      try {
        const res = await api.updateArticle(targetArticle.id, {
          title: (targetArticle.title || "").trim() || "Без названия",
          blocks: targetArticle.blocks || [],
          settings: targetArticle.settings || { is_rtl: false, skip_entity_detection: false },
        });

        if (state.activeArticle && state.activeArticle.id === res.article.id) {
          state.activeArticle.updated_at = res.article.updated_at;
          state.activeArticle.published_channel_id = res.article.published_channel_id;
          state.activeArticle.published_message_id = res.article.published_message_id;
          state.activeArticle.published_at = res.article.published_at;
        }

        const idx = state.articles.findIndex((a) => a.id === res.article.id);
        if (idx >= 0) state.articles[idx] = res.article;

        state.savedVersion = Math.max(state.savedVersion, targetVersion);
        state.dirty = state.editVersion > state.savedVersion;
        lastOk = true;
      } catch (err) {
        state.dirty = true;
        setStatus("Не сохранено");
        showToast(err.message, true);
        return false;
      }
    }

    if (!state.dirty) {
      setStatus("Сохранено");
      if (!silent) showToast("Сохранено");
    }
    return lastOk;
  };

  state.savePromise = runSaveLoop();
  try {
    return await state.savePromise;
  } finally {
    state.savePromise = null;
  }
}

/* --- CRUD статей --- */

async function openArticle(articleId) {
  try {
    const res = await api.getArticle(articleId);
    state.activeArticle = res.article;
    state.activeArticle.blocks = Array.isArray(state.activeArticle.blocks) ? state.activeArticle.blocks : [];
    state.activeArticle.settings = state.activeArticle.settings || { is_rtl: false, skip_entity_detection: false };
    state.editVersion = 0;
    state.savedVersion = 0;
    state.dirty = false;
    els.articleTitle.value = state.activeArticle.title;
    els.settingRtl.checked = Boolean(state.activeArticle.settings.is_rtl);
    els.settingSkipEntities.checked = Boolean(state.activeArticle.settings.skip_entity_detection);
    setStatus("Сохранено");
    renderBlocks();
    updateUsagePill();
    switchView("editor");
  } catch (err) {
    showToast(err.message, true);
  }
}

async function createNewArticle() {
  haptic("medium");
  try {
    const res = await api.createArticle({
      title: "Новая статья",
      blocks: [
        { type: "heading", level: 1, text: "Заголовок статьи", anchor: "" },
        { type: "paragraph", text: "Выделите любой фрагмент текста, чтобы отформатировать его через контекстное меню." },
      ],
      settings: { is_rtl: false, skip_entity_detection: false },
    });
    state.articles.unshift(res.article);
    await openArticle(res.article.id);
  } catch (err) {
    showToast(err.message, true);
  }
}

function renderArticlesList() {
  els.articlesList.innerHTML = "";
  if (!state.articles.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    const h = document.createElement("h2");
    h.className = "empty-state__title";
    h.textContent = "Статей пока нет";
    const p = document.createElement("p");
    p.className = "empty-state__text";
    p.textContent = "Создайте пустой черновик или импортируйте готовый текст в Markdown или HTML.";
    const actions = document.createElement("div");
    actions.className = "actions-row";
    actions.append(
      makeBtn("Создать статью", "btn btn--primary", createNewArticle),
      makeBtn("Импорт разметки", "btn btn--secondary", () => openImportModal("new"))
    );
    empty.append(h, p, actions);
    els.articlesList.appendChild(empty);
    return;
  }

  for (const article of state.articles) {
    const row = document.createElement("article");
    row.className = "article-row";

    const content = document.createElement("div");
    content.className = "article-row__content";
    content.addEventListener("click", () => openArticle(article.id));

    const title = document.createElement("div");
    title.className = "article-row__title";
    title.textContent = article.title;

    const meta = document.createElement("div");
    meta.className = "article-row__meta";

    const status = document.createElement("span");
    status.className = `article-row__status${article.published_message_id ? " article-row__status--published" : ""}`;
    status.textContent = article.published_message_id ? "Опубликовано" : "Черновик";

    const blocksCount = document.createElement("span");
    blocksCount.textContent = `Блоков: ${(article.blocks || []).length}`;

    const charCount = document.createElement("span");
    const chars = countArticleChars(article);
    charCount.textContent = `Символов: ${chars.toLocaleString("ru-RU")} / ${state.limits.max_chars.toLocaleString("ru-RU")}`;

    const date = document.createElement("span");
    date.textContent = new Date(article.updated_at).toLocaleString("ru-RU", {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });

    meta.append(status, blocksCount, charCount, date);
    content.append(title, meta);

    const actions = document.createElement("div");
    actions.className = "article-row__actions";
    actions.append(
      makeBtn("Открыть", "btn btn--secondary btn--sm", () => openArticle(article.id)),
      makeBtn("Дублировать", "btn btn--ghost btn--sm", async () => {
        try {
          const res = await api.duplicateArticle(article.id);
          state.articles.unshift(res.article);
          renderArticlesList();
          showToast("Статья дублирована");
        } catch (err) {
          showToast(err.message, true);
        }
      }),
      makeBtn("Удалить", "btn btn--danger btn--sm", async () => {
        if (!confirm(`Удалить «${article.title}»?`)) return;
        try {
          await api.deleteArticle(article.id);
          state.articles = state.articles.filter((a) => a.id !== article.id);
          renderArticlesList();
          showToast("Удалено");
        } catch (err) {
          showToast(err.message, true);
        }
      })
    );

    row.append(content, actions);
    els.articlesList.appendChild(row);
  }
}

/* --- Фабрики контролов --- */

function makeBtn(label, className, onClick) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = className;
  btn.textContent = label;
  btn.addEventListener("click", onClick);
  return btn;
}

function makeField(labelText, inputEl) {
  const wrap = document.createElement("div");
  const label = document.createElement("label");
  label.className = "field__label";
  label.textContent = labelText;
  wrap.append(label, inputEl);
  return wrap;
}

function makeInput(value, placeholder, onInput, type = "text") {
  const input = document.createElement("input");
  input.type = type;
  input.className = "input";
  input.value = value ?? "";
  input.placeholder = placeholder;
  const sync = () => {
    onInput(type === "number" ? Number(input.value) : input.value);
    scheduleAutosave();
  };
  input.addEventListener("input", sync);
  input.addEventListener("change", sync);
  return input;
}

function makePlainTextarea(value, placeholder, onInput, { isCode = false } = {}) {
  const ta = document.createElement("textarea");
  ta.className = `textarea${isCode ? " textarea--code" : ""}`;
  ta.value = value ?? "";
  ta.placeholder = placeholder;
  const sync = () => {
    onInput(ta.value);
    scheduleAutosave();
  };
  ta.addEventListener("input", sync);
  ta.addEventListener("change", sync);
  return ta;
}

function makeFormattedField(value, placeholder, onInput, { singleLine = false } = {}) {
  return makeRichEditor(
    value,
    placeholder,
    (nextHtml) => {
      onInput(nextHtml);
      scheduleAutosave();
    },
    { singleLine }
  );
}

function makeSelect(options, current, onChange) {
  const sel = document.createElement("select");
  sel.className = "input";
  for (const opt of options) {
    const o = document.createElement("option");
    o.value = opt.value;
    o.textContent = opt.label;
    if (String(opt.value) === String(current)) o.selected = true;
    sel.appendChild(o);
  }
  sel.addEventListener("change", () => {
    onChange(sel.value);
    scheduleAutosave();
  });
  return sel;
}

function makeMediaPicker(kindFilter, currentId, onPick) {
  const filtered = state.media.filter((m) => kindFilter === "any" || m.media_kind === kindFilter);
  const options = [{ value: "", label: "Не выбрано" }];
  for (const item of filtered) {
    options.push({ value: item.id, label: `${item.title} (${item.media_kind})` });
  }
  return makeSelect(options, currentId || "", onPick);
}

function makeInlineMediaUpload(expectedKind, onUploaded) {
  const wrap = document.createElement("div");
  wrap.className = "block-media-actions";

  const label = document.createElement("label");
  label.className = "btn btn--secondary btn--sm upload-trigger";
  const textSpan = document.createElement("span");
  textSpan.textContent = MEDIA_UPLOAD_LABELS[expectedKind] || "Загрузить файл";

  const input = document.createElement("input");
  input.type = "file";
  input.hidden = true;
  input.accept = MEDIA_ACCEPT_MAP[expectedKind] || "";

  input.addEventListener("change", async () => {
    const file = input.files?.[0];
    if (!file) return;
    const prevLabel = textSpan.textContent;
    label.classList.add("is-loading");
    textSpan.textContent = "Загрузка…";
    try {
      const res = await api.uploadMedia(file, file.name);
      state.media.unshift(res.item);
      onUploaded(res.item);
      scheduleAutosave();
      renderBlocks();
      haptic("light");
      showToast("Файл загружен");
    } catch (err) {
      showToast(err.message, true);
    } finally {
      label.classList.remove("is-loading");
      textSpan.textContent = prevLabel;
      input.value = "";
    }
  });

  label.append(textSpan, input);
  wrap.appendChild(label);
  return wrap;
}

function resolvePhotoPreviewUrl(mediaId, externalUrl) {
  if (mediaId) {
    const asset = state.media.find((m) => m.id === mediaId);
    if (asset?.preview_url) return asset.preview_url;
  }
  const cleanUrl = String(externalUrl || "").trim();
  if (cleanUrl.startsWith("https://") || cleanUrl.startsWith("http://")) {
    return cleanUrl;
  }
  return "";
}

function maybeBuildPhotoThumb(mediaId, externalUrl, altText) {
  const src = resolvePhotoPreviewUrl(mediaId, externalUrl);
  if (!src) return null;
  const img = document.createElement("img");
  img.className = "block-media-thumb";
  img.src = src;
  img.alt = altText || "Превью изображения";
  return img;
}

/* --- Рендер редактора блоков --- */

function renderBlockBody(block, bodyEl) {
  const t = block.type;

  if (t === "heading") {
    const row = document.createElement("div");
    row.className = "row-2";
    row.append(
      makeField(
        "Уровень",
        makeSelect(
          [1, 2, 3, 4, 5, 6].map((lvl) => ({ value: lvl, label: `H${lvl}` })),
          block.level || 2,
          (v) => (block.level = Number(v))
        )
      ),
      makeField("Якорь", makeInput(block.anchor, "intro", (v) => (block.anchor = v)))
    );
    bodyEl.append(
      row,
      makeFormattedField(block.text, "Текст заголовка", (v) => (block.text = v), { singleLine: true })
    );
    return;
  }

  if (t === "paragraph") {
    bodyEl.append(makeFormattedField(block.text, "Текст абзаца", (v) => (block.text = v)));
    return;
  }

  if (t === "blockquote" || t === "expandable_blockquote" || t === "pullquote") {
    bodyEl.append(
      makeFormattedField(block.text, "Текст цитаты", (v) => (block.text = v)),
      makeField(
        "Автор или источник",
        makeFormattedField(block.credit, "Необязательно", (v) => (block.credit = v), { singleLine: true })
      )
    );
    return;
  }

  if (t === "details") {
    const cbLabel = document.createElement("label");
    cbLabel.className = "check-option";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = Boolean(block.is_open);
    cb.addEventListener("change", () => {
      block.is_open = cb.checked;
      scheduleAutosave();
    });
    cbLabel.append(cb, "Открыт по умолчанию");
    bodyEl.append(
      makeField(
        "Заголовок спойлера",
        makeFormattedField(block.summary, "Подробности", (v) => (block.summary = v), { singleLine: true })
      ),
      makeFormattedField(block.text, "Скрытый текст", (v) => (block.text = v)),
      cbLabel
    );
    return;
  }

  if (t === "bullet_list" || t === "ordered_list" || t === "checklist") {
    if (t === "ordered_list") {
      const row = document.createElement("div");
      row.className = "row-2";
      row.append(
        makeField("Начать с", makeInput(block.start || 1, "1", (v) => (block.start = v || 1), "number")),
        makeField(
          "Нумерация",
          makeSelect(
            [
              { value: "1", label: "1, 2, 3" },
              { value: "a", label: "a, b, c" },
              { value: "A", label: "A, B, C" },
              { value: "i", label: "i, ii, iii" },
              { value: "I", label: "I, II, III" },
            ],
            block.list_type || "1",
            (v) => (block.list_type = v)
          )
        )
      );
      bodyEl.appendChild(row);
    }

    block.items = Array.isArray(block.items) ? block.items : [];
    block.items.forEach((item, idx) => {
      const row = document.createElement("div");
      row.className = t === "checklist" ? "item-row" : "item-row item-row--simple";
      if (t === "checklist") {
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.checked = Boolean(item.checked);
        cb.addEventListener("change", () => {
          block.items[idx].checked = cb.checked;
          scheduleAutosave();
        });
        row.appendChild(cb);
      }
      const val = t === "checklist" ? item.text : item;
      const inp = makeFormattedField(
        val,
        `Пункт ${idx + 1}`,
        (v) => {
          if (t === "checklist") block.items[idx].text = v;
          else block.items[idx] = v;
        },
        { singleLine: true }
      );
      const del = makeBtn("✕", "icon-btn icon-btn--danger", () => {
        block.items.splice(idx, 1);
        scheduleAutosave();
        renderBlocks();
      });
      del.setAttribute("aria-label", "Удалить пункт");
      row.append(inp, del);
      bodyEl.appendChild(row);
    });

    bodyEl.appendChild(
      makeBtn("Добавить пункт", "btn btn--secondary btn--sm", () => {
        block.items.push(t === "checklist" ? { text: "", checked: false } : "");
        scheduleAutosave();
        renderBlocks();
      })
    );
    return;
  }

  if (t === "code") {
    bodyEl.append(
      makeField(
        "Язык",
        makeSelect(
          CODE_LANGUAGES.map((lang) => ({ value: lang, label: lang || "Без подсветки" })),
          block.language || "",
          (v) => (block.language = v)
        )
      ),
      makePlainTextarea(block.code, "Вставьте код", (v) => (block.code = v), { isCode: true })
    );
    return;
  }

  if (t === "math") {
    bodyEl.append(
      makeField(
        "Формула LaTeX",
        makePlainTextarea(block.expression, "\\int_0^1 x^2 dx", (v) => (block.expression = v), { isCode: true })
      )
    );
    return;
  }

  if (t === "table") {
    block.rows = Array.isArray(block.rows) && block.rows.length ? block.rows : [["Колонка 1", "Колонка 2"]];
    bodyEl.appendChild(
      makeField(
        "Подпись таблицы",
        makeFormattedField(block.caption, "Необязательно", (v) => (block.caption = v), { singleLine: true })
      )
    );

    const toggles = document.createElement("div");
    toggles.className = "options-row";
    [
      ["has_header", "Заголовки"],
      ["bordered", "Рамки"],
      ["striped", "Чередование строк"],
      ["compact", "Компактная"],
    ].forEach(([key, label]) => {
      const lbl = document.createElement("label");
      lbl.className = "check-option";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = Boolean(block[key]);
      cb.addEventListener("change", () => {
        block[key] = cb.checked;
        scheduleAutosave();
      });
      lbl.append(cb, label);
      toggles.appendChild(lbl);
    });
    bodyEl.appendChild(toggles);

    const wrap = document.createElement("div");
    wrap.className = "table-editor";
    const tbl = document.createElement("table");
    block.rows.forEach((r, rIdx) => {
      const tr = document.createElement("tr");
      r.forEach((cellVal, cIdx) => {
        const td = document.createElement("td");
        td.appendChild(
          makeFormattedField(
            cellVal,
            rIdx === 0 && block.has_header ? "Заголовок" : "Ячейка",
            (v) => {
              block.rows[rIdx][cIdx] = v;
            },
            { singleLine: true }
          )
        );
        tr.appendChild(td);
      });
      tbl.appendChild(tr);
    });
    wrap.appendChild(tbl);
    bodyEl.appendChild(wrap);

    const controls = document.createElement("div");
    controls.className = "block-media-actions";
    controls.append(
      makeBtn("Добавить строку", "btn btn--secondary btn--sm", () => {
        const cols = block.rows[0]?.length || 2;
        block.rows.push(Array(cols).fill(""));
        scheduleAutosave();
        renderBlocks();
      }),
      makeBtn("Добавить столбец", "btn btn--secondary btn--sm", () => {
        block.rows.forEach((r) => r.push(""));
        scheduleAutosave();
        renderBlocks();
      }),
      makeBtn("Убрать строку", "btn btn--ghost btn--sm", () => {
        if (block.rows.length > 1) {
          block.rows.pop();
          scheduleAutosave();
          renderBlocks();
        }
      }),
      makeBtn("Убрать столбец", "btn btn--ghost btn--sm", () => {
        if ((block.rows[0]?.length || 0) > 1) {
          block.rows.forEach((r) => r.pop());
          scheduleAutosave();
          renderBlocks();
        }
      })
    );
    bodyEl.appendChild(controls);
    return;
  }

  if (["photo", "video", "audio", "document"].includes(t)) {
    bodyEl.appendChild(
      makeInlineMediaUpload(t, (uploaded) => {
        block.media_id = uploaded.id;
        block.url = "";
      })
    );

    if (t === "photo") {
      const thumb = maybeBuildPhotoThumb(block.media_id, block.url, block.caption);
      if (thumb) bodyEl.appendChild(thumb);
    }

    bodyEl.append(
      makeField(
        "Файл из медиатеки",
        makeMediaPicker(t, block.media_id, (v) => {
          block.media_id = v;
          if (v) block.url = "";
          renderBlocks();
        })
      ),
      makeField(
        "Внешний HTTPS URL",
        makeInput(block.url, "https://...", (v) => {
          block.url = v;
          if (v.trim()) block.media_id = "";
        })
      ),
      makeField(
        "Подпись",
        makeFormattedField(block.caption, "Необязательно", (v) => (block.caption = v), { singleLine: true })
      ),
      makeField(
        "Источник или автор",
        makeFormattedField(block.credit, "Необязательно", (v) => (block.credit = v), { singleLine: true })
      )
    );
    if (t === "photo" || t === "video") {
      const lbl = document.createElement("label");
      lbl.className = "check-option";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = Boolean(block.spoiler);
      cb.addEventListener("change", () => {
        block.spoiler = cb.checked;
        scheduleAutosave();
      });
      lbl.append(cb, "Скрыть под спойлером");
      bodyEl.appendChild(lbl);
    }
    return;
  }

  if (t === "collage" || t === "slideshow") {
    block.items = Array.isArray(block.items) ? block.items : [];
    block.items.forEach((item, idx) => {
      const sub = document.createElement("div");
      sub.className = "sub-block";
      const itemKind = item.kind || "photo";
      const row = document.createElement("div");
      row.className = "row-2";
      const allowedKinds = t === "slideshow" ? ["photo", "video"] : ["photo", "video", "audio", "document"];
      row.append(
        makeField(
          "Тип",
          makeSelect(
            allowedKinds.map((k) => ({ value: k, label: k })),
            itemKind,
            (v) => {
              item.kind = v;
              item.media_id = "";
              renderBlocks();
            }
          )
        ),
        makeField(
          "Медиатека",
          makeMediaPicker(itemKind, item.media_id, (v) => {
            item.media_id = v;
            if (v) item.url = "";
            renderBlocks();
          })
        )
      );
      sub.append(
        makeInlineMediaUpload(itemKind, (uploaded) => {
          item.media_id = uploaded.id;
          item.url = "";
        })
      );
      if (itemKind === "photo") {
        const thumb = maybeBuildPhotoThumb(item.media_id, item.url, block.caption);
        if (thumb) sub.appendChild(thumb);
      }
      sub.append(
        row,
        makeField(
          "Внешний HTTPS URL",
          makeInput(item.url, "https://...", (v) => {
            item.url = v;
            if (v.trim()) item.media_id = "";
          })
        ),
        makeBtn("Убрать элемент", "btn btn--danger btn--sm", () => {
          block.items.splice(idx, 1);
          scheduleAutosave();
          renderBlocks();
        })
      );
      bodyEl.appendChild(sub);
    });
    bodyEl.append(
      makeBtn("Добавить медиа", "btn btn--secondary btn--sm", () => {
        block.items.push({ kind: "photo", media_id: "", url: "", spoiler: false });
        scheduleAutosave();
        renderBlocks();
      }),
      makeField(
        "Общая подпись",
        makeFormattedField(block.caption, "Необязательно", (v) => (block.caption = v), { singleLine: true })
      ),
      makeField(
        "Автор",
        makeFormattedField(block.credit, "Необязательно", (v) => (block.credit = v), { singleLine: true })
      )
    );
    return;
  }

  if (t === "map") {
    const row = document.createElement("div");
    row.className = "row-3";
    row.append(
      makeField("Широта", makeInput(block.lat, "43.2389", (v) => (block.lat = v), "number")),
      makeField("Долгота", makeInput(block.long, "76.8897", (v) => (block.long = v), "number")),
      makeField("Масштаб", makeInput(block.zoom, "14", (v) => (block.zoom = v), "number"))
    );
    bodyEl.appendChild(row);
    return;
  }

  if (t === "buttons") {
    bodyEl.appendChild(
      makeField(
        "Выравнивание",
        makeSelect(
          [
            { value: "left", label: "По левому краю" },
            { value: "center", label: "По центру" },
            { value: "right", label: "По правому краю" },
          ],
          block.align || "center",
          (v) => (block.align = v)
        )
      )
    );
    block.buttons = Array.isArray(block.buttons) ? block.buttons : [];
    block.buttons.forEach((btnCfg, idx) => {
      const box = document.createElement("div");
      box.className = "sub-block";
      const row = document.createElement("div");
      row.className = "row-2";
      row.append(
        makeField(
          "Действие",
          makeSelect(
            [
              { value: "url", label: "Открыть ссылку" },
              { value: "copy_text", label: "Скопировать текст" },
              { value: "web_app", label: "Mini App (только личный чат)" },
              { value: "switch_inline_query", label: "Inline-запрос" },
            ],
            btnCfg.button_type || "url",
            (v) => (btnCfg.button_type = v)
          )
        ),
        makeField(
          "Стиль",
          makeSelect(
            [
              { value: "default", label: "Нейтральный" },
              { value: "primary", label: "Основной" },
              { value: "success", label: "Успех" },
              { value: "danger", label: "Акцент" },
              { value: "link", label: "Ссылка" },
            ],
            btnCfg.style || "default",
            (v) => (btnCfg.style = v)
          )
        )
      );
      box.append(
        makeField("Подпись кнопки", makeInput(btnCfg.text, "Подробнее", (v) => (btnCfg.text = v))),
        row,
        makeField("URL, текст или запрос", makeInput(btnCfg.value, "https://...", (v) => (btnCfg.value = v))),
        makeBtn("Удалить кнопку", "btn btn--danger btn--sm", () => {
          block.buttons.splice(idx, 1);
          scheduleAutosave();
          renderBlocks();
        })
      );
      bodyEl.appendChild(box);
    });
    bodyEl.appendChild(
      makeBtn("Добавить кнопку", "btn btn--secondary btn--sm", () => {
        block.buttons.push({ text: "Кнопка", button_type: "url", style: "default", value: "https://" });
        scheduleAutosave();
        renderBlocks();
      })
    );
    return;
  }

  if (t === "divider") {
    const note = document.createElement("div");
    note.className = "section-hint";
    note.style.marginBottom = "0";
    note.textContent = "Горизонтальная линия между разделами статьи.";
    bodyEl.appendChild(note);
    return;
  }

  if (t === "footer") {
    bodyEl.append(makeFormattedField(block.text, "Подпись, дата или примечание", (v) => (block.text = v)));
  }
}

function buildBlockTypeHeader(block, index, blocks) {
  if (!isTextBlock(block.type)) {
    const label = document.createElement("span");
    label.className = "block-row__type";
    label.textContent = getBlockLabel(block.type);
    return label;
  }

  const sel = document.createElement("select");
  sel.className = "block-type-select";
  sel.setAttribute("aria-label", `Тип блока ${index + 1}`);
  for (const typeName of TEXT_BLOCK_TYPES) {
    const opt = document.createElement("option");
    opt.value = typeName;
    opt.textContent = getBlockLabel(typeName);
    if (typeName === block.type) opt.selected = true;
    sel.appendChild(opt);
  }
  sel.addEventListener("change", () => {
    const nextType = sel.value;
    if (nextType === block.type) return;
    blocks[index] = convertTextBlock(block, nextType);
    scheduleAutosave();
    renderBlocks();
    haptic("light");
  });
  return sel;
}

function renderBlocks() {
  els.blocksContainer.innerHTML = "";
  const blocks = state.activeArticle?.blocks || [];

  blocks.forEach((block, index) => {
    const row = document.createElement("section");
    row.className = "block-row";

    const indexEl = document.createElement("div");
    indexEl.className = "block-row__index";
    indexEl.textContent = String(index + 1);

    const content = document.createElement("div");
    content.className = "block-row__content";

    const head = document.createElement("div");
    head.className = "block-row__head";

    const typeControl = buildBlockTypeHeader(block, index, blocks);

    const controls = document.createElement("div");
    controls.className = "block-row__controls";

    if (isTextBlock(block.type)) {
      const emojiBtn = makeBtn("Эмодзи", "icon-btn", toggleEmojiPicker);
      emojiBtn.setAttribute("aria-label", "Открыть клавиатуру премиум-эмодзи");
      emojiBtn.addEventListener("mousedown", (e) => e.preventDefault());
      controls.appendChild(emojiBtn);
    }

    const up = makeBtn("↑", "icon-btn", () => {
      if (index === 0) return;
      [blocks[index - 1], blocks[index]] = [blocks[index], blocks[index - 1]];
      scheduleAutosave();
      renderBlocks();
    });
    up.setAttribute("aria-label", "Переместить блок вверх");

    const down = makeBtn("↓", "icon-btn", () => {
      if (index >= blocks.length - 1) return;
      [blocks[index + 1], blocks[index]] = [blocks[index], blocks[index + 1]];
      scheduleAutosave();
      renderBlocks();
    });
    down.setAttribute("aria-label", "Переместить блок вниз");

    const del = makeBtn("✕", "icon-btn icon-btn--danger", () => {
      blocks.splice(index, 1);
      scheduleAutosave();
      renderBlocks();
    });
    del.setAttribute("aria-label", "Удалить блок");

    controls.append(up, down, del);
    head.append(typeControl, controls);

    const body = document.createElement("div");
    body.className = "block-row__body";
    renderBlockBody(block, body);

    content.append(head, body);
    row.append(indexEl, content);
    els.blocksContainer.appendChild(row);
  });
}

function renderPalette() {
  // Добавляем кнопку открытия пикера эмодзи прямо в верхний блок палитры
  const importBox = els.btnOpenImportEditor?.closest(".palette-import-box");
  if (importBox && !document.getElementById("btn-open-emoji-palette")) {
    const emojiPaletteBtn = makeBtn("Премиум-эмодзи", "btn btn--secondary palette-import-btn", toggleEmojiPicker);
    emojiPaletteBtn.id = "btn-open-emoji-palette";
    emojiPaletteBtn.style.marginTop = "8px";
    emojiPaletteBtn.addEventListener("mousedown", (e) => e.preventDefault());
    importBox.appendChild(emojiPaletteBtn);
  }

  els.blockPalette.innerHTML = "";
  for (const item of BLOCK_CATALOG) {
    const btn = makeBtn(item.label, "palette-btn", () => {
      if (!state.activeArticle) return;
      haptic("light");
      state.activeArticle.blocks.push(createDefaultBlock(item.type));
      scheduleAutosave();
      renderBlocks();
      els.blocksContainer.lastElementChild?.scrollIntoView({ behavior: "smooth", block: "center" });
    });
    els.blockPalette.appendChild(btn);
  }
}

/* --- Превью --- */

async function refreshPreview() {
  if (!state.activeArticle) return;

  els.previewSurface.innerHTML = "";
  els.previewMetrics.innerHTML = "";
  els.previewWarnings.classList.add("hidden");

  const savedOk = await saveActiveArticle({ silent: true });
  if (!savedOk) {
    els.previewWarnings.textContent = "Черновик не удалось сохранить. Проверьте соединение и повторите попытку.";
    els.previewWarnings.classList.remove("hidden");
    return;
  }

  try {
    const res = await api.compileArticle(state.activeArticle.id, "channel");
    state.lastCompiledHtml = res.html;
    updateUsagePill(res.plain_text_len);

    [
      ["Символов", `${res.plain_text_len.toLocaleString("ru-RU")} / ${state.limits.max_chars.toLocaleString("ru-RU")}`],
      ["Блоков", `${res.block_count} / ${state.limits.max_blocks}`],
      ["Медиа", `${res.media_count} / ${state.limits.max_media}`],
    ].forEach(([label, value]) => {
      const box = document.createElement("div");
      box.className = "metric-item";
      const l = document.createElement("span");
      l.className = "metric-item__label";
      l.textContent = label;
      const v = document.createElement("span");
      v.className = "metric-item__value";
      v.textContent = value;
      box.append(l, v);
      els.previewMetrics.appendChild(box);
    });

    const warnings = [...(res.warnings || [])];
    const isPublished = Boolean(state.activeArticle.published_channel_id && state.activeArticle.published_message_id);
    if (isPublished && res.html.includes("<tg-emoji")) {
      warnings.push(
        "Внимание: при обновлении опубликованного rich-поста с custom emoji Telegram может заменить их на обычные (ошибка Bot API #865). При необходимости отправьте статью как новый пост."
      );
    }

    if (warnings.length) {
      els.previewWarnings.textContent = warnings.join(" ");
      els.previewWarnings.classList.remove("hidden");
    }

    els.previewSurface.appendChild(renderSafePreviewHtml(res.html, state.media, getEmojiPreview));
    els.compiledHtmlView.textContent = res.html;
  } catch (err) {
    els.previewWarnings.textContent = err.message;
    els.previewWarnings.classList.remove("hidden");
    els.compiledHtmlView.textContent = "";
  }
}

/* --- Публикация и каналы --- */

function renderPublishView() {
  const hasChannels = state.channels.length > 0;
  els.publishChannelsEmpty.classList.toggle("hidden", hasChannels);
  els.publishChannelSelect.innerHTML = "";
  for (const ch of state.channels) {
    const opt = document.createElement("option");
    opt.value = ch.chat_id;
    opt.textContent = ch.username ? `${ch.title} (@${ch.username})` : `${ch.title} (${ch.chat_id})`;
    if (String(state.activeArticle?.published_channel_id) === String(ch.chat_id)) {
      opt.selected = true;
    }
    els.publishChannelSelect.appendChild(opt);
  }

  const isPublished = Boolean(state.activeArticle?.published_channel_id && state.activeArticle?.published_message_id);
  els.btnPublishUpdate.classList.toggle("hidden", !isPublished);
  els.publishedMeta.classList.toggle("hidden", !isPublished);
  if (isPublished) {
    const dt = state.activeArticle.published_at
      ? new Date(state.activeArticle.published_at).toLocaleString("ru-RU")
      : "";
    els.publishedMeta.textContent = `Последняя публикация: сообщение #${state.activeArticle.published_message_id} в канале ${state.activeArticle.published_channel_id}, ${dt}`;
  }

  els.channelsList.innerHTML = "";
  for (const ch of state.channels) {
    const row = document.createElement("div");
    row.className = "list-row";
    const info = document.createElement("span");
    info.textContent = ch.username ? `${ch.title} (@${ch.username})` : ch.title;
    const del = makeBtn("Отключить", "btn btn--danger btn--sm", async () => {
      try {
        await api.deleteChannel(ch.chat_id);
        state.channels = state.channels.filter((c) => c.chat_id !== ch.chat_id);
        renderPublishView();
        showToast("Канал отключён");
      } catch (err) {
        showToast(err.message, true);
      }
    });
    row.append(info, del);
    els.channelsList.appendChild(row);
  }
}

/* --- Медиатека --- */

function renderMediaLibrary() {
  els.mediaList.innerHTML = "";
  if (!state.media.length) {
    const empty = document.createElement("p");
    empty.className = "section-hint";
    empty.textContent = "Медиафайлов пока нет. Загрузите файл или отправьте его боту в чат.";
    els.mediaList.appendChild(empty);
    return;
  }

  for (const item of state.media) {
    const card = document.createElement("div");
    card.className = "media-item";

    if (item.media_kind === "photo" && item.preview_url) {
      const img = document.createElement("img");
      img.className = "media-item__thumb";
      img.src = item.preview_url;
      img.alt = item.title;
      card.appendChild(img);
    } else {
      const ph = document.createElement("div");
      ph.className = "media-item__placeholder";
      ph.textContent = item.has_telegram_file_id ? `${item.media_kind} (Telegram)` : item.media_kind;
      card.appendChild(ph);
    }

    const title = document.createElement("div");
    title.className = "media-item__title";
    title.textContent = item.title;

    const actions = document.createElement("div");
    actions.className = "media-item__actions";
    actions.append(
      makeBtn("Вставить", "btn btn--secondary btn--sm", () => {
        if (!state.activeArticle) return;
        state.activeArticle.blocks.push({
          type: item.media_kind,
          media_id: item.id,
          url: "",
          caption: "",
          credit: "",
          spoiler: false,
        });
        scheduleAutosave();
        renderBlocks();
        switchView("editor");
        showToast("Блок добавлен");
      }),
      makeBtn("Удалить", "btn btn--danger btn--sm", async () => {
        try {
          await api.deleteMedia(item.id);
          state.media = state.media.filter((m) => m.id !== item.id);
          renderMediaLibrary();
          showToast("Файл удалён");
        } catch (err) {
          showToast(err.message, true);
        }
      })
    );
    card.append(title, actions);
    els.mediaList.appendChild(card);
  }
}

/* --- События --- */

function bindEvents() {
  els.btnCreateArticle.addEventListener("click", createNewArticle);
  els.btnOpenImportList.addEventListener("click", () => openImportModal("new"));
  els.btnOpenImportEditor.addEventListener("click", () => openImportModal("current"));
  els.btnSaveNow.addEventListener("click", () => saveActiveArticle({ silent: false, force: true }));

  els.btnCloseImport.addEventListener("click", closeImportModal);
  els.btnCancelImport.addEventListener("click", closeImportModal);
  els.btnSubmitImport.addEventListener("click", submitImport);

  els.importModal.addEventListener("click", (e) => {
    if (e.target.dataset?.closeModal === "true") {
      closeImportModal();
    }
  });

  els.importFormatGroup.addEventListener("click", (e) => {
    const btn = e.target.closest(".segmented__btn");
    if (!btn) return;
    state.importFormat = btn.dataset.format;
    syncImportSegmentedButtons(els.importFormatGroup, "format", state.importFormat);
  });

  els.importModeGroup.addEventListener("click", (e) => {
    const btn = e.target.closest(".segmented__btn");
    if (!btn) return;
    state.importMode = btn.dataset.mode;
    syncImportSegmentedButtons(els.importModeGroup, "mode", state.importMode);
  });

  els.importFileInput.addEventListener("change", async () => {
    const file = els.importFileInput.files?.[0];
    if (!file) return;
    try {
      const content = await file.text();
      els.importTextarea.value = content;
      const lowerName = file.name.toLowerCase();
      if (lowerName.endsWith(".html") || lowerName.endsWith(".htm")) {
        state.importFormat = "html";
      } else if (lowerName.endsWith(".md") || lowerName.endsWith(".markdown")) {
        state.importFormat = "markdown";
      } else {
        state.importFormat = "auto";
      }
      syncImportSegmentedButtons(els.importFormatGroup, "format", state.importFormat);
      if (state.importTarget === "new" && !els.importTitleInput.value.trim()) {
        els.importTitleInput.value = file.name.replace(/\.(md|markdown|txt|html|htm)$/i, "");
      }
      els.importError.classList.add("hidden");
    } catch {
      showImportError("Не удалось прочитать выбранный файл.");
    } finally {
      els.importFileInput.value = "";
    }
  });

  els.importTextarea.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      e.preventDefault();
      submitImport();
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !els.importModal.classList.contains("hidden")) {
      closeImportModal();
    }
  });

  els.tabs.addEventListener("click", (e) => {
    const btn = e.target.closest(".studio-nav__item");
    if (!btn) return;
    haptic("light");
    switchView(btn.dataset.tab);
  });

  els.articleTitle.addEventListener("input", () => {
    if (!state.activeArticle) return;
    state.activeArticle.title = els.articleTitle.value;
    scheduleAutosave();
  });

  els.settingRtl.addEventListener("change", () => {
    if (!state.activeArticle) return;
    state.activeArticle.settings.is_rtl = els.settingRtl.checked;
    scheduleAutosave();
  });

  els.settingSkipEntities.addEventListener("change", () => {
    if (!state.activeArticle) return;
    state.activeArticle.settings.skip_entity_detection = els.settingSkipEntities.checked;
    scheduleAutosave();
  });

  els.btnRefreshPreview.addEventListener("click", refreshPreview);

  els.btnCopyHtml.addEventListener("click", async () => {
    if (!state.lastCompiledHtml) return;
    try {
      await navigator.clipboard.writeText(state.lastCompiledHtml);
      showToast("Скопировано");
    } catch {
      showToast("Не удалось скопировать", true);
    }
  });

  els.btnSendPreview.addEventListener("click", async () => {
    if (!state.activeArticle) return;
    const savedOk = await saveActiveArticle({ silent: true });
    if (!savedOk) return;
    els.btnSendPreview.disabled = true;
    try {
      await api.sendPreview(state.activeArticle.id);
      haptic("medium");
      showToast("Превью отправлено");
    } catch (err) {
      showToast(err.message, true);
    } finally {
      els.btnSendPreview.disabled = false;
    }
  });

  els.btnPublishNew.addEventListener("click", async () => {
    if (!state.activeArticle) return;
    const channelId = Number(els.publishChannelSelect.value);
    if (!channelId) {
      showToast("Выберите канал", true);
      return;
    }
    const savedOk = await saveActiveArticle({ silent: true });
    if (!savedOk) return;
    els.btnPublishNew.disabled = true;
    try {
      const res = await api.publishArticle(state.activeArticle.id, {
        mode: "new",
        channel_id: channelId,
        disable_notification: els.optSilent.checked,
        protect_content: els.optProtect.checked,
      });
      state.activeArticle.published_channel_id = res.article.published_channel_id;
      state.activeArticle.published_message_id = res.article.published_message_id;
      state.activeArticle.published_at = res.article.published_at;
      const idx = state.articles.findIndex((a) => a.id === res.article.id);
      if (idx >= 0) state.articles[idx] = res.article;
      renderPublishView();
      haptic("heavy");
      showToast("Опубликовано");
    } catch (err) {
      showToast(err.message, true);
    } finally {
      els.btnPublishNew.disabled = false;
    }
  });

  els.btnPublishUpdate.addEventListener("click", async () => {
    if (!state.activeArticle) return;
    const savedOk = await saveActiveArticle({ silent: true });
    if (!savedOk) return;
    els.btnPublishUpdate.disabled = true;
    try {
      const res = await api.publishArticle(state.activeArticle.id, { mode: "update" });
      state.activeArticle.updated_at = res.article.updated_at;
      const idx = state.articles.findIndex((a) => a.id === res.article.id);
      if (idx >= 0) state.articles[idx] = res.article;
      renderPublishView();
      showToast("Обновлено");
    } catch (err) {
      showToast(err.message, true);
    } finally {
      els.btnPublishUpdate.disabled = false;
    }
  });

  els.btnConnectChannel.addEventListener("click", async () => {
    const identifier = els.connectChannelInput.value.trim();
    if (!identifier) return;
    els.btnConnectChannel.disabled = true;
    try {
      const res = await api.connectChannel(identifier);
      const existingIdx = state.channels.findIndex((c) => c.chat_id === res.channel.chat_id);
      if (existingIdx >= 0) state.channels[existingIdx] = res.channel;
      else state.channels.unshift(res.channel);
      els.connectChannelInput.value = "";
      renderPublishView();
      showToast("Канал подключён");
    } catch (err) {
      showToast(err.message, true);
    } finally {
      els.btnConnectChannel.disabled = false;
    }
  });

  els.mediaFileInput.addEventListener("change", async () => {
    const file = els.mediaFileInput.files?.[0];
    if (!file) return;
    try {
      const res = await api.uploadMedia(file, file.name);
      state.media.unshift(res.item);
      renderMediaLibrary();
      showToast("Файл загружен");
    } catch (err) {
      showToast(err.message, true);
    } finally {
      els.mediaFileInput.value = "";
    }
  });

  if (tg?.BackButton) {
    tg.BackButton.onClick(async () => {
      if (isEmojiPickerOpen()) {
        closeEmojiPicker();
        return;
      }
      if (!els.importModal.classList.contains("hidden")) {
        closeImportModal();
        return;
      }
      await saveActiveArticle({ silent: true });
      state.activeArticle = null;
      updateUsagePill();
      renderArticlesList();
      switchView("articles");
    });
  }
}

async function bootstrap() {
  initTheme();
  initSelectionMenu({ onOpenEmojiPicker: toggleEmojiPicker });
  initEmojiPicker({
    onSelect: (emojiItem) => {
      if (!insertCustomEmojiAtCaret(emojiItem)) {
        showToast("Поставьте курсор в текстовый блок", true);
        return;
      }
      haptic("light");
    },
    onPacksChanged: (_packs, msg) => {
      if (msg) showToast(msg);
      if (state.activeArticle && state.activeTab === "editor" && !state.savePromise) {
        renderBlocks();
      } else if (state.activeTab === "preview") {
        refreshPreview();
      }
    },
  });

  if (tg) {
    tg.ready();
    tg.expand();
    applySafeAreas();
    tg.onEvent?.("safeAreaChanged", applySafeAreas);
    tg.onEvent?.("contentSafeAreaChanged", applySafeAreas);
    tg.onEvent?.("fullscreenChanged", applySafeAreas);
    tg.onEvent?.("fullscreenFailed", () => {
      tg.expand?.();
      applySafeAreas();
    });
    requestDesktopFullscreen();
  }

  renderPalette();
  bindEvents();

  try {
    const [meRes, articlesRes, channelsRes, mediaRes, emojiRes] = await Promise.all([
      api.getMe(),
      api.listArticles(),
      api.listChannels(),
      api.listMedia(),
      api.listEmojiPacks().catch((err) => {
        console.warn("Не удалось загрузить паки эмодзи:", err);
        return { items: [] };
      }),
    ]);
    state.user = meRes.user;
    state.limits = meRes.limits;
    state.articles = articlesRes.items;
    state.channels = channelsRes.items;
    state.media = mediaRes.items;
    setEmojiPacks(emojiRes.items || []);
    renderArticlesList();
    updateUsagePill();
    switchView("articles");
  } catch (err) {
    els.saveStatus.classList.remove("hidden");
    setStatus("Нет доступа");
    showToast(err.message, true);
    els.articlesList.innerHTML = "";
    const empty = document.createElement("div");
    empty.className = "empty-state";
    const h = document.createElement("h2");
    h.className = "empty-state__title";
    h.textContent = "Требуется запуск из Telegram";
    const p = document.createElement("p");
    p.className = "empty-state__text";
    p.textContent = "Откройте бота и нажмите кнопку запуска редактора, чтобы авторизоваться.";
    empty.append(h, p);
    els.articlesList.appendChild(empty);
  }
}

bootstrap();