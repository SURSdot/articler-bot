/** Главный контроллер Articler (фундамент v2). */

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
import { optimizeImageForUpload } from "./media_utils.js?v=14";
import { initSelectionMenu, insertCustomEmojiAtCaret, makeRichEditor } from "./rich_editor.js?v=13";

const tg = window.Telegram?.WebApp;

const THEME_STORAGE_KEY = "article_studio_theme";
const OFFLINE_DRAFT_PREFIX = "articler_draft_";
const AUTOSAVE_DELAY_MS = 1000;
const SEARCH_DEBOUNCE_MS = 280;
const TOAST_DURATION_MS = 3400;
const MAX_UNDO_STACK = 40;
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
const REVISION_REASON_LABELS = {
  manual: "Вручную",
  publish: "Перед публикацией",
  update: "Перед обновлением поста",
  before_import_replace: "Перед заменой импортом",
  before_restore: "Перед откатом версии",
};

const state = {
  user: null,
  limits: {
    max_chars: 32768,
    max_blocks: 500,
    max_media: 50,
    max_upload_size_mb: 20,
    max_import_chars: 200000,
    trash_retention_days: 30,
  },
  articles: [],
  articlesFilter: "all",
  articlesSearch: "",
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
  searchTimer: null,
  toastTimer: null,
  importTarget: "new",
  importFormat: "auto",
  importMode: "append",
  deliveryMode: "direct",
  undoStack: [],
  redoStack: [],
  dragSourceIndex: null,
};

const $ = (id) => document.getElementById(id);
const els = {
  saveStatus: $("save-status"),
  btnUndo: $("btn-undo"),
  btnRedo: $("btn-redo"),
  btnOpenRevisions: $("btn-open-revisions"),
  btnHeaderUpdatePost: $("btn-header-update-post"),
  btnSaveNow: $("btn-save-now"),
  usagePill: $("usage-pill"),
  usageRail: $("usage-rail"),
  usageBarFill: $("usage-bar-fill"),
  themeToggle: $("theme-toggle"),
  tabs: $("tabs"),
  views: {
    articles: $("view-articles"),
    editor: $("view-editor"),
    preview: $("view-preview"),
    publish: $("view-publish"),
    media: $("view-media"),
  },
  articlesFilters: $("articles-filters"),
  articlesSearch: $("articles-search"),
  articlesList: $("articles-list"),
  btnOpenImportList: $("btn-open-import-list"),
  btnOpenImportEditor: $("btn-open-import-editor"),
  btnOpenEmojiPalette: $("btn-open-emoji-palette"),
  btnCreateArticle: $("btn-create-article"),
  offlineBanner: $("offline-banner"),
  articleTitle: $("article-title"),
  settingRtl: $("setting-rtl"),
  settingSkipEntities: $("setting-skip-entities"),
  blocksContainer: $("blocks-container"),
  blockPalette: $("block-palette"),
  btnRefreshPreview: $("btn-refresh-preview"),
  previewMetrics: $("preview-metrics"),
  previewWarnings: $("preview-warnings"),
  previewSurface: $("preview-surface"),
  compiledHtmlView: $("compiled-html-view"),
  btnCopyHtml: $("btn-copy-html"),
  btnSendPreview: $("btn-send-preview"),
  publishChannelsEmpty: $("publish-channels-empty"),
  publishChannelSelect: $("publish-channel-select"),
  deliveryModeGroup: $("delivery-mode-group"),
  deliveryModeHint: $("delivery-mode-hint"),
  optSilent: $("opt-silent"),
  optProtect: $("opt-protect"),
  btnPublishNew: $("btn-publish-new"),
  scheduleDatetime: $("schedule-datetime"),
  btnScheduleSubmit: $("btn-schedule-submit"),
  btnPublishUpdateAll: $("btn-publish-update-all"),
  publicationsList: $("publications-list"),
  scheduledList: $("scheduled-list"),
  connectChannelInput: $("connect-channel-input"),
  btnConnectChannel: $("btn-connect-channel"),
  channelsList: $("channels-list"),
  mediaFileInput: $("media-file-input"),
  mediaList: $("media-list"),
  importModal: $("import-modal"),
  importModalTitle: $("import-modal-title"),
  btnCloseImport: $("btn-close-import"),
  btnCancelImport: $("btn-cancel-import"),
  btnSubmitImport: $("btn-submit-import"),
  importFormatGroup: $("import-format-group"),
  importModeGroupWrap: $("import-mode-group-wrap"),
  importModeGroup: $("import-mode-group"),
  importTitleWrap: $("import-title-wrap"),
  importTitleInput: $("import-title-input"),
  importFileInput: $("import-file-input"),
  importTextarea: $("import-textarea"),
  importError: $("import-error"),
  revisionsModal: $("revisions-modal"),
  btnCloseRevisions: $("btn-close-revisions"),
  btnCreateRevision: $("btn-create-revision"),
  revisionsList: $("revisions-list"),
  toast: $("toast"),
};

/* --- Тема --- */

function getCurrentTheme() {
  return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
}

function applyTheme(theme, { persist = false } = {}) {
  const normalized = theme === "dark" ? "dark" : "light";
  document.documentElement.setAttribute("data-theme", normalized);
  els.themeToggle.textContent = normalized === "dark" ? "Светлая" : "Тёмная";
  els.themeToggle.setAttribute("aria-pressed", String(normalized === "dark"));
  if (persist) {
    try { localStorage.setItem(THEME_STORAGE_KEY, normalized); } catch {}
  }
  const color = normalized === "dark" ? "#000000" : "#F7F7F7";
  try { tg?.setHeaderColor?.(color); tg?.setBackgroundColor?.(color); } catch {}
}

function initTheme() {
  applyTheme(getCurrentTheme());
  els.themeToggle.addEventListener("click", () => {
    applyTheme(getCurrentTheme() === "dark" ? "light" : "dark", { persist: true });
  });
  window.matchMedia?.("(prefers-color-scheme: dark)")?.addEventListener?.("change", (ev) => {
    try {
      if (!localStorage.getItem(THEME_STORAGE_KEY)) applyTheme(ev.matches ? "dark" : "light");
    } catch { applyTheme(ev.matches ? "dark" : "light"); }
  });
  tg?.onEvent?.("themeChanged", () => {
    try {
      if (!localStorage.getItem(THEME_STORAGE_KEY) && tg?.colorScheme) applyTheme(tg.colorScheme);
    } catch {}
  });
}

/* --- Оффлайн-черновик --- */

const draftKey = (id) => `${OFFLINE_DRAFT_PREFIX}${id}`;

function writeOfflineDraft(article) {
  if (!article?.id) return;
  try {
    localStorage.setItem(
      draftKey(article.id),
      JSON.stringify({ id: article.id, title: article.title, blocks: article.blocks, settings: article.settings, savedAt: Date.now() })
    );
  } catch {}
}

function readOfflineDraft(id) {
  try {
    const raw = localStorage.getItem(draftKey(id));
    return raw ? JSON.parse(raw) : null;
  } catch { return null; }
}

function clearOfflineDraft(id) {
  try { if (id) localStorage.removeItem(draftKey(id)); } catch {}
}

function renderOfflineBanner(localDraft) {
  els.offlineBanner.innerHTML = "";
  if (!localDraft) { els.offlineBanner.classList.add("hidden"); return; }
  const text = document.createElement("span");
  text.textContent = `Найдены несинхронизированные локальные правки от ${new Date(localDraft.savedAt).toLocaleString("ru-RU")}.`;
  const actions = document.createElement("div");
  actions.className = "actions-row";
  actions.style.marginTop = "8px";
  actions.append(
    makeBtn("Восстановить", "btn btn--primary btn--sm", () => {
      pushUndoSnapshot();
      state.activeArticle.title = localDraft.title;
      state.activeArticle.blocks = Array.isArray(localDraft.blocks) ? localDraft.blocks : [];
      state.activeArticle.settings = localDraft.settings || state.activeArticle.settings;
      els.articleTitle.value = state.activeArticle.title;
      els.settingRtl.checked = Boolean(state.activeArticle.settings.is_rtl);
      els.settingSkipEntities.checked = Boolean(state.activeArticle.settings.skip_entity_detection);
      renderBlocks();
      els.offlineBanner.classList.add("hidden");
      scheduleAutosave();
      showToast("Локальные правки восстановлены");
    }),
    makeBtn("Отбросить", "btn btn--ghost btn--sm", () => {
      clearOfflineDraft(state.activeArticle.id);
      els.offlineBanner.classList.add("hidden");
    })
  );
  els.offlineBanner.append(text, actions);
  els.offlineBanner.classList.remove("hidden");
}

/* --- Undo / Redo --- */

const cloneSnap = () =>
  state.activeArticle ? { title: state.activeArticle.title, blocks: JSON.parse(JSON.stringify(state.activeArticle.blocks || [])) } : null;

function updateUndoRedoButtons() {
  els.btnUndo.disabled = state.undoStack.length === 0;
  els.btnRedo.disabled = state.redoStack.length === 0;
}

function pushUndoSnapshot() {
  const s = cloneSnap();
  if (!s) return;
  state.undoStack.push(s);
  if (state.undoStack.length > MAX_UNDO_STACK) state.undoStack.shift();
  state.redoStack = [];
  updateUndoRedoButtons();
}

function applySnapshot(s) {
  if (!state.activeArticle || !s) return;
  state.activeArticle.title = s.title;
  state.activeArticle.blocks = JSON.parse(JSON.stringify(s.blocks));
  els.articleTitle.value = state.activeArticle.title;
  renderBlocks();
  scheduleAutosave();
  updateUndoRedoButtons();
}

function performUndo() {
  if (!state.activeArticle || !state.undoStack.length) return;
  state.redoStack.push(cloneSnap());
  applySnapshot(state.undoStack.pop());
  showToast("Отменено");
}

function performRedo() {
  if (!state.activeArticle || !state.redoStack.length) return;
  state.undoStack.push(cloneSnap());
  applySnapshot(state.redoStack.pop());
  showToast("Возвращено");
}

/* --- Утилиты --- */

function haptic(type = "light") { try { tg?.HapticFeedback?.impactOccurred?.(type); } catch {} }

function showToast(message, isError = false) {
  els.toast.textContent = message;
  els.toast.classList.toggle("error", isError);
  els.toast.classList.remove("hidden");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => els.toast.classList.add("hidden"), TOAST_DURATION_MS);
}

const setStatus = (t) => { els.saveStatus.textContent = t; };
const fmtDate = (iso) => (iso ? new Date(iso).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "");

function applySafeAreas() {
  if (!tg) return;
  document.documentElement.style.setProperty("--tg-content-safe-area-inset-top", `${tg.contentSafeAreaInset?.top || 0}px`);
  document.documentElement.style.setProperty("--tg-safe-area-inset-bottom", `${tg.safeAreaInset?.bottom || 0}px`);
}

function requestDesktopFullscreen() {
  if (!tg) return;
  if (!DESKTOP_PLATFORMS.has(String(tg.platform || "").toLowerCase())) return;
  if (tg.isFullscreen || typeof tg.requestFullscreen !== "function") return;
  if (typeof tg.isVersionAtLeast === "function" && !tg.isVersionAtLeast("8.0")) return;
  try { tg.requestFullscreen(); } catch {}
}

const countPlain = (html) => String(html ?? "").replace(/<br\s*\/?>/gi, "\n").replace(/<[^>]+>/g, "").length;

function countArticleChars(article) {
  if (!article) return 0;
  let total = 0;
  for (const b of article.blocks || []) {
    for (const k of ["text", "summary", "credit", "caption"]) if (typeof b[k] === "string") total += countPlain(b[k]);
    if (typeof b.code === "string") total += b.code.length;
    if (typeof b.expression === "string") total += b.expression.length;
    if (Array.isArray(b.items)) for (const it of b.items) total += countPlain(typeof it === "string" ? it : it?.text || "");
    if (Array.isArray(b.rows)) for (const r of b.rows) if (Array.isArray(r)) for (const c of r) total += countPlain(c);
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

const getEditablePubs = () =>
  (state.activeArticle?.publications || []).filter((p) => p.status === "active" && p.delivery_mode === "direct");

function syncHeaderControls() {
  const isOpen = state.activeTab !== "articles" && Boolean(state.activeArticle);
  [els.tabs, els.btnSaveNow, els.usagePill, els.usageRail, els.saveStatus, els.btnUndo, els.btnRedo, els.btnOpenRevisions]
    .forEach((el) => el.classList.toggle("hidden", !isOpen));
  const pubs = isOpen ? getEditablePubs() : [];
  els.btnHeaderUpdatePost.classList.toggle("hidden", pubs.length === 0);
  els.btnHeaderUpdatePost.textContent = pubs.length > 1 ? "Обновить посты" : "Обновить пост";
}

function syncBackButton() {
  if (!tg?.BackButton) return;
  if (state.activeArticle) tg.BackButton.show(); else tg.BackButton.hide();
}

function switchView(viewName) {
  state.activeTab = viewName;
  syncHeaderControls();
  if (viewName !== "editor") closeEmojiPicker();
  Object.entries(els.views).forEach(([k, node]) => node.classList.toggle("hidden", k !== viewName));
  els.tabs.querySelectorAll(".studio-nav__item").forEach((btn) => {
    const active = btn.dataset.tab === viewName;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  syncBackButton();
  if (viewName === "preview") refreshPreview();
  else if (viewName === "publish") renderPublishView();
  else if (viewName === "media") renderMediaLibrary();
}

/* --- Автосохранение --- */

function scheduleAutosave() {
  if (!state.activeArticle) return;
  state.editVersion += 1;
  state.dirty = true;
  setStatus("Есть изменения");
  writeOfflineDraft(state.activeArticle);
  updateUsagePill();
  clearTimeout(state.saveTimer);
  state.saveTimer = setTimeout(() => saveActiveArticle({ silent: true }), AUTOSAVE_DELAY_MS);
}

function mergeArticleMetadata(article) {
  if (!state.activeArticle || state.activeArticle.id !== article.id) return;
  state.activeArticle.updated_at = article.updated_at;
  state.activeArticle.published_channel_id = article.published_channel_id;
  state.activeArticle.published_message_id = article.published_message_id;
  state.activeArticle.published_at = article.published_at;
  state.activeArticle.publications_count = article.publications_count ?? state.activeArticle.publications_count;
  state.activeArticle.scheduled_count = article.scheduled_count ?? state.activeArticle.scheduled_count;
  state.activeArticle.has_unpublished_changes = article.has_unpublished_changes ?? state.activeArticle.has_unpublished_changes;
  if (Array.isArray(article.publications)) state.activeArticle.publications = article.publications;
  if (Array.isArray(article.scheduled_posts)) state.activeArticle.scheduled_posts = article.scheduled_posts;
  syncHeaderControls();
}

async function saveActiveArticle({ silent = false, force = false } = {}) {
  if (!state.activeArticle) return true;
  clearTimeout(state.saveTimer);
  if (state.savePromise) {
    const prevOk = await state.savePromise;
    if (!force && state.editVersion <= state.savedVersion) return prevOk;
  }

  const loop = async () => {
    let shouldForce = force;
    while (state.activeArticle && (shouldForce || state.editVersion > state.savedVersion)) {
      const target = state.activeArticle;
      const version = state.editVersion;
      shouldForce = false;
      setStatus("Сохранение");
      try {
        const res = await api.updateArticle(target.id, {
          title: (target.title || "").trim() || "Без названия",
          blocks: target.blocks || [],
          settings: target.settings || { is_rtl: false, skip_entity_detection: false },
        });
        mergeArticleMetadata(res.article);
        const idx = state.articles.findIndex((a) => a.id === res.article.id);
        if (idx >= 0) state.articles[idx] = res.article;
        state.savedVersion = Math.max(state.savedVersion, version);
        state.dirty = state.editVersion > state.savedVersion;
        if (!state.dirty) clearOfflineDraft(target.id);
      } catch (err) {
        state.dirty = true;
        setStatus("Оффлайн — сохранено локально");
        writeOfflineDraft(target);
        showToast(err.message, true);
        return false;
      }
    }
    if (!state.dirty) {
      setStatus("Сохранено");
      if (!silent) showToast("Сохранено");
    }
    return true;
  };

  state.savePromise = loop();
  try { return await state.savePromise; } finally { state.savePromise = null; }
}

/* --- Список статей, поиск, фильтры, корзина --- */

async function reloadArticlesList() {
  try {
    const res = await api.listArticles({ status: state.articlesFilter, search: state.articlesSearch });
    state.articles = res.items;
    renderArticlesList();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function openArticle(articleId) {
  try {
    const res = await api.getArticle(articleId);
    state.activeArticle = res.article;
    state.activeArticle.blocks = Array.isArray(res.article.blocks) ? res.article.blocks : [];
    state.activeArticle.settings = res.article.settings || { is_rtl: false, skip_entity_detection: false };
    state.activeArticle.publications = Array.isArray(res.article.publications) ? res.article.publications : [];
    state.activeArticle.scheduled_posts = Array.isArray(res.article.scheduled_posts) ? res.article.scheduled_posts : [];
    state.editVersion = 0;
    state.savedVersion = 0;
    state.dirty = false;
    state.undoStack = [];
    state.redoStack = [];
    updateUndoRedoButtons();
    els.articleTitle.value = state.activeArticle.title;
    els.settingRtl.checked = Boolean(state.activeArticle.settings.is_rtl);
    els.settingSkipEntities.checked = Boolean(state.activeArticle.settings.skip_entity_detection);
    setStatus("Сохранено");
    renderBlocks();
    updateUsagePill();
    renderOfflineBanner(readOfflineDraft(articleId));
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
    await openArticle(res.article.id);
  } catch (err) {
    showToast(err.message, true);
  }
}

function renderArticlesList() {
  els.articlesList.innerHTML = "";
  const isTrash = state.articlesFilter === "trash";
  if (!state.articles.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    const h = document.createElement("h2");
    h.className = "empty-state__title";
    h.textContent = isTrash ? "Корзина пуста" : (state.articlesSearch ? "Ничего не найдено" : "Статей пока нет");
    const p = document.createElement("p");
    p.className = "empty-state__text";
    p.textContent = isTrash
      ? `Удалённые статьи хранятся ${state.limits.trash_retention_days} дней перед окончательным удалением.`
      : (state.articlesSearch ? "Попробуйте изменить запрос или фильтр." : "Создайте черновик или импортируйте готовую разметку.");
    empty.append(h, p);
    if (!isTrash && !state.articlesSearch) {
      const actions = document.createElement("div");
      actions.className = "actions-row";
      actions.append(makeBtn("Создать статью", "btn btn--primary", createNewArticle), makeBtn("Импорт разметки", "btn btn--secondary", () => openImportModal("new")));
      empty.appendChild(actions);
    }
    els.articlesList.appendChild(empty);
    return;
  }

  for (const article of state.articles) {
    const row = document.createElement("article");
    row.className = "article-row";

    const content = document.createElement("div");
    content.className = "article-row__content";
    if (!isTrash) content.addEventListener("click", () => openArticle(article.id));

    const title = document.createElement("div");
    title.className = "article-row__title";
    title.textContent = article.title;

    const meta = document.createElement("div");
    meta.className = "article-row__meta";

    const status = document.createElement("span");
    if (isTrash) {
      status.className = "article-row__status";
      status.textContent = `В корзине (${fmtDate(article.deleted_at)})`;
    } else if (article.has_unpublished_changes) {
      status.className = "article-row__status article-row__status--dirty";
      status.textContent = "Есть неопубликованные правки";
    } else if (article.publications_count > 0 || article.published_message_id) {
      status.className = "article-row__status article-row__status--published";
      status.textContent = article.publications_count > 1 ? `Опубликовано (${article.publications_count})` : "Опубликовано";
    } else {
      status.className = "article-row__status";
      status.textContent = "Черновик";
    }
    meta.appendChild(status);

    if (!isTrash && article.scheduled_count > 0) {
      const sch = document.createElement("span");
      sch.textContent = `Запланировано: ${article.scheduled_count}`;
      meta.appendChild(sch);
    }

    const blocksCount = document.createElement("span");
    blocksCount.textContent = `Блоков: ${(article.blocks || []).length}`;
    const charCount = document.createElement("span");
    charCount.textContent = `Символов: ${countArticleChars(article).toLocaleString("ru-RU")} / ${state.limits.max_chars.toLocaleString("ru-RU")}`;
    const date = document.createElement("span");
    date.textContent = fmtDate(article.updated_at);
    meta.append(blocksCount, charCount, date);
    content.append(title, meta);

    const actions = document.createElement("div");
    actions.className = "article-row__actions";
    if (isTrash) {
      actions.append(
        makeBtn("Восстановить", "btn btn--primary btn--sm", async () => {
          try {
            await api.restoreArticle(article.id);
            showToast("Статья восстановлена");
            reloadArticlesList();
          } catch (err) { showToast(err.message, true); }
        }),
        makeBtn("Удалить навсегда", "btn btn--danger btn--sm", async () => {
          if (!confirm(`Удалить «${article.title}» навсегда? Это действие необратимо.`)) return;
          try {
            await api.deleteArticlePermanent(article.id);
            clearOfflineDraft(article.id);
            showToast("Удалено навсегда");
            reloadArticlesList();
          } catch (err) { showToast(err.message, true); }
        })
      );
    } else {
      actions.append(
        makeBtn("Открыть", "btn btn--secondary btn--sm", () => openArticle(article.id)),
        makeBtn("Дублировать", "btn btn--ghost btn--sm", async () => {
          try {
            await api.duplicateArticle(article.id);
            showToast("Статья дублирована");
            reloadArticlesList();
          } catch (err) { showToast(err.message, true); }
        }),
        makeBtn("В корзину", "btn btn--danger btn--sm", async () => {
          try {
            await api.deleteArticle(article.id);
            showToast(`Перемещено в корзину (${state.limits.trash_retention_days} дн.)`);
            reloadArticlesList();
          } catch (err) { showToast(err.message, true); }
        })
      );
    }

    row.append(content, actions);
    els.articlesList.appendChild(row);
  }
}

/* --- Модальное окно версий --- */

async function openRevisionsModal() {
  if (!state.activeArticle) return;
  closeEmojiPicker();
  els.revisionsModal.classList.remove("hidden");
  document.body.classList.add("modal-open");
  els.revisionsList.innerHTML = "";
  try {
    const res = await api.listRevisions(state.activeArticle.id);
    if (!res.items.length) {
      const p = document.createElement("p");
      p.className = "section-hint";
      p.style.padding = "12px 0";
      p.textContent = "Снимков пока нет. Нажмите «Сохранить снимок» или опубликуйте статью.";
      els.revisionsList.appendChild(p);
      return;
    }
    for (const rev of res.items) {
      const row = document.createElement("div");
      row.className = "list-row";
      const main = document.createElement("div");
      main.className = "list-row__main";
      const t = document.createElement("span");
      t.className = "list-row__title";
      t.textContent = rev.title;
      const m = document.createElement("span");
      m.className = "list-row__meta";
      m.textContent = `${REVISION_REASON_LABELS[rev.reason] || rev.reason} · Блоков: ${rev.blocks_count} · ${fmtDate(rev.created_at)}`;
      main.append(t, m);
      row.append(
        main,
        makeBtn("Восстановить", "btn btn--secondary btn--sm", async () => {
          if (!confirm("Восстановить эту версию? Текущее состояние сохранится отдельным снимком.")) return;
          try {
            const restored = await api.restoreRevision(state.activeArticle.id, rev.id);
            closeRevisionsModal();
            state.activeArticle = restored.article;
            state.editVersion = 0;
            state.savedVersion = 0;
            state.dirty = false;
            clearOfflineDraft(state.activeArticle.id);
            els.articleTitle.value = state.activeArticle.title;
            renderBlocks();
            updateUsagePill();
            showToast("Версия восстановлена");
          } catch (err) { showToast(err.message, true); }
        })
      );
      els.revisionsList.appendChild(row);
    }
  } catch (err) {
    showToast(err.message, true);
  }
}

function closeRevisionsModal() {
  els.revisionsModal.classList.add("hidden");
  document.body.classList.remove("modal-open");
}

/* --- Импорт разметки --- */

function syncSegmented(groupEl, attr, val) {
  groupEl.querySelectorAll(".segmented__btn").forEach((btn) => {
    const active = btn.dataset[attr] === val;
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
  syncSegmented(els.importFormatGroup, "format", state.importFormat);
  syncSegmented(els.importModeGroup, "mode", state.importMode);
  els.importModal.classList.remove("hidden");
  document.body.classList.add("modal-open");
  setTimeout(() => els.importTextarea.focus(), 40);
}

function closeImportModal() {
  els.importModal.classList.add("hidden");
  document.body.classList.remove("modal-open");
}

async function submitImport() {
  const rawText = els.importTextarea.value.trim();
  if (!rawText) {
    els.importError.textContent = "Вставьте текст с разметкой или выберите файл.";
    els.importError.classList.remove("hidden");
    return;
  }
  els.importError.classList.add("hidden");
  els.btnSubmitImport.disabled = true;
  try {
    if (state.importTarget === "current" && state.activeArticle) {
      if (!(await saveActiveArticle({ silent: true }))) return;
      pushUndoSnapshot();
      const res = await api.importIntoArticle(state.activeArticle.id, { text: rawText, format: state.importFormat, mode: state.importMode });
      state.activeArticle = res.article;
      state.editVersion = 0;
      state.savedVersion = 0;
      state.dirty = false;
      clearOfflineDraft(state.activeArticle.id);
      renderBlocks();
      updateUsagePill();
      setStatus("Сохранено");
      closeImportModal();
      switchView("editor");
      showToast(`Импортировано блоков: ${res.imported_count} (${res.detected_format})`);
    } else {
      const res = await api.importNewArticle({ text: rawText, format: state.importFormat, title: els.importTitleInput.value.trim() });
      closeImportModal();
      await openArticle(res.article.id);
      showToast(`Импортировано блоков: ${res.imported_count} (${res.detected_format})`);
    }
  } catch (err) {
    els.importError.textContent = err.message;
    els.importError.classList.remove("hidden");
  } finally {
    els.btnSubmitImport.disabled = false;
  }
}

/* --- Фабрики контролов и сжатие медиа --- */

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
  const sync = () => { onInput(type === "number" ? Number(input.value) : input.value); scheduleAutosave(); };
  input.addEventListener("input", sync);
  input.addEventListener("change", sync);
  return input;
}

function makePlainTextarea(value, placeholder, onInput, { isCode = false } = {}) {
  const ta = document.createElement("textarea");
  ta.className = `textarea${isCode ? " textarea--code" : ""}`;
  ta.value = value ?? "";
  ta.placeholder = placeholder;
  const sync = () => { onInput(ta.value); scheduleAutosave(); };
  ta.addEventListener("input", sync);
  ta.addEventListener("change", sync);
  return ta;
}

const makeFormattedField = (value, placeholder, onInput, { singleLine = false } = {}) =>
  makeRichEditor(value, placeholder, (html) => { onInput(html); scheduleAutosave(); }, { singleLine });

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
  sel.addEventListener("change", () => { onChange(sel.value); scheduleAutosave(); });
  return sel;
}

function makeMediaPicker(kindFilter, currentId, onPick) {
  const options = [{ value: "", label: "Не выбрано" }];
  for (const m of state.media.filter((x) => kindFilter === "any" || x.media_kind === kindFilter)) {
    options.push({ value: m.id, label: `${m.title} (${m.media_kind})` });
  }
  return makeSelect(options, currentId || "", onPick);
}

async function uploadOptimizedFile(rawFile) {
  const prepared = await optimizeImageForUpload(rawFile);
  return api.uploadMedia(prepared, prepared.name);
}

function makeInlineMediaUpload(expectedKind, onUploaded) {
  const wrap = document.createElement("div");
  wrap.className = "block-media-actions";
  const label = document.createElement("label");
  label.className = "btn btn--secondary btn--sm upload-trigger";
  const span = document.createElement("span");
  span.textContent = MEDIA_UPLOAD_LABELS[expectedKind] || "Загрузить файл";
  const input = document.createElement("input");
  input.type = "file";
  input.hidden = true;
  input.accept = MEDIA_ACCEPT_MAP[expectedKind] || "";
  input.addEventListener("change", async () => {
    const file = input.files?.[0];
    if (!file) return;
    const prev = span.textContent;
    label.classList.add("is-loading");
    span.textContent = "Загрузка…";
    try {
      const res = await uploadOptimizedFile(file);
      state.media.unshift(res.item);
      pushUndoSnapshot();
      onUploaded(res.item);
      scheduleAutosave();
      renderBlocks();
      showToast("Файл загружен");
    } catch (err) { showToast(err.message, true); }
    finally { label.classList.remove("is-loading"); span.textContent = prev; input.value = ""; }
  });
  label.append(span, input);
  wrap.appendChild(label);
  return wrap;
}

function maybePhotoThumb(mediaId, url, alt) {
  const asset = mediaId ? state.media.find((m) => m.id === mediaId) : null;
  const cleanUrl = String(url || "").trim();
  const src = asset?.preview_url || (/^https?:\/\//.test(cleanUrl) ? cleanUrl : "");
  if (!src) return null;
  const img = document.createElement("img");
  img.className = "block-media-thumb";
  img.src = src;
  img.alt = alt || "Превью";
  return img;
}

/* --- Редактор блоков (с DnD, дублированием и сменой типа) --- */

function renderBlockBody(block, bodyEl) {
  const t = block.type;
  if (t === "heading") {
    const row = document.createElement("div");
    row.className = "row-2";
    row.append(
      makeField("Уровень", makeSelect([1, 2, 3, 4, 5, 6].map((l) => ({ value: l, label: `H${l}` })), block.level || 2, (v) => (block.level = Number(v)))),
      makeField("Якорь", makeInput(block.anchor, "intro", (v) => (block.anchor = v)))
    );
    bodyEl.append(row, makeFormattedField(block.text, "Текст заголовка", (v) => (block.text = v), { singleLine: true }));
    return;
  }
  if (t === "paragraph") { bodyEl.append(makeFormattedField(block.text, "Текст абзаца", (v) => (block.text = v))); return; }
  if (t === "blockquote" || t === "expandable_blockquote" || t === "pullquote") {
    bodyEl.append(makeFormattedField(block.text, "Текст цитаты", (v) => (block.text = v)), makeField("Автор или источник", makeFormattedField(block.credit, "Необязательно", (v) => (block.credit = v), { singleLine: true })));
    return;
  }
  if (t === "details") {
    const lbl = document.createElement("label");
    lbl.className = "check-option";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = Boolean(block.is_open);
    cb.addEventListener("change", () => { block.is_open = cb.checked; scheduleAutosave(); });
    lbl.append(cb, "Открыт по умолчанию");
    bodyEl.append(makeField("Заголовок спойлера", makeFormattedField(block.summary, "Подробности", (v) => (block.summary = v), { singleLine: true })), makeFormattedField(block.text, "Скрытый текст", (v) => (block.text = v)), lbl);
    return;
  }
  if (t === "bullet_list" || t === "ordered_list" || t === "checklist") {
    if (t === "ordered_list") {
      const row = document.createElement("div");
      row.className = "row-2";
      row.append(
        makeField("Начать с", makeInput(block.start || 1, "1", (v) => (block.start = v || 1), "number")),
        makeField("Нумерация", makeSelect([{ value: "1", label: "1, 2, 3" }, { value: "a", label: "a, b, c" }, { value: "A", label: "A, B, C" }, { value: "i", label: "i, ii, iii" }, { value: "I", label: "I, II, III" }], block.list_type || "1", (v) => (block.list_type = v)))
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
        cb.addEventListener("change", () => { block.items[idx].checked = cb.checked; scheduleAutosave(); });
        row.appendChild(cb);
      }
      row.append(
        makeFormattedField(t === "checklist" ? item.text : item, `Пункт ${idx + 1}`, (v) => { if (t === "checklist") block.items[idx].text = v; else block.items[idx] = v; }, { singleLine: true }),
        makeBtn("✕", "icon-btn icon-btn--danger", () => { pushUndoSnapshot(); block.items.splice(idx, 1); scheduleAutosave(); renderBlocks(); })
      );
      bodyEl.appendChild(row);
    });
    bodyEl.appendChild(makeBtn("Добавить пункт", "btn btn--secondary btn--sm", () => { pushUndoSnapshot(); block.items.push(t === "checklist" ? { text: "", checked: false } : ""); scheduleAutosave(); renderBlocks(); }));
    return;
  }
  if (t === "code") {
    bodyEl.append(makeField("Язык", makeSelect(CODE_LANGUAGES.map((l) => ({ value: l, label: l || "Без подсветки" })), block.language || "", (v) => (block.language = v))), makePlainTextarea(block.code, "Вставьте код", (v) => (block.code = v), { isCode: true }));
    return;
  }
  if (t === "math") {
    bodyEl.append(makeField("Формула LaTeX", makePlainTextarea(block.expression, "\\int_0^1 x^2 dx", (v) => (block.expression = v), { isCode: true })));
    return;
  }
  if (t === "table") {
    block.rows = Array.isArray(block.rows) && block.rows.length ? block.rows : [["Колонка 1", "Колонка 2"]];
    bodyEl.appendChild(makeField("Подпись таблицы", makeFormattedField(block.caption, "Необязательно", (v) => (block.caption = v), { singleLine: true })));
    const toggles = document.createElement("div");
    toggles.className = "options-row";
    [["has_header", "Заголовки"], ["bordered", "Рамки"], ["striped", "Чередование строк"], ["compact", "Компактная"]].forEach(([key, lblText]) => {
      const lbl = document.createElement("label");
      lbl.className = "check-option";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = Boolean(block[key]);
      cb.addEventListener("change", () => { block[key] = cb.checked; scheduleAutosave(); });
      lbl.append(cb, lblText);
      toggles.appendChild(lbl);
    });
    bodyEl.appendChild(toggles);
    const wrap = document.createElement("div");
    wrap.className = "table-editor";
    const tbl = document.createElement("table");
    block.rows.forEach((r, rIdx) => {
      const tr = document.createElement("tr");
      r.forEach((cVal, cIdx) => {
        const td = document.createElement("td");
        td.appendChild(makeFormattedField(cVal, rIdx === 0 && block.has_header ? "Заголовок" : "Ячейка", (v) => { block.rows[rIdx][cIdx] = v; }, { singleLine: true }));
        tr.appendChild(td);
      });
      tbl.appendChild(tr);
    });
    wrap.appendChild(tbl);
    const ctrls = document.createElement("div");
    ctrls.className = "block-media-actions";
    ctrls.append(
      makeBtn("Добавить строку", "btn btn--secondary btn--sm", () => { pushUndoSnapshot(); block.rows.push(Array(block.rows[0]?.length || 2).fill("")); scheduleAutosave(); renderBlocks(); }),
      makeBtn("Добавить столбец", "btn btn--secondary btn--sm", () => { pushUndoSnapshot(); block.rows.forEach((r) => r.push("")); scheduleAutosave(); renderBlocks(); }),
      makeBtn("Убрать строку", "btn btn--ghost btn--sm", () => { if (block.rows.length > 1) { pushUndoSnapshot(); block.rows.pop(); scheduleAutosave(); renderBlocks(); } }),
      makeBtn("Убрать столбец", "btn btn--ghost btn--sm", () => { if ((block.rows[0]?.length || 0) > 1) { pushUndoSnapshot(); block.rows.forEach((r) => r.pop()); scheduleAutosave(); renderBlocks(); } })
    );
    bodyEl.append(wrap, ctrls);
    return;
  }
  if (["photo", "video", "audio", "document"].includes(t)) {
    bodyEl.appendChild(makeInlineMediaUpload(t, (u) => { block.media_id = u.id; block.url = ""; }));
    if (t === "photo") { const th = maybePhotoThumb(block.media_id, block.url, block.caption); if (th) bodyEl.appendChild(th); }
    bodyEl.append(
      makeField("Файл из медиатеки", makeMediaPicker(t, block.media_id, (v) => { block.media_id = v; if (v) block.url = ""; renderBlocks(); })),
      makeField("Внешний HTTPS URL", makeInput(block.url, "https://...", (v) => { block.url = v; if (v.trim()) block.media_id = ""; })),
      makeField("Подпись", makeFormattedField(block.caption, "Необязательно", (v) => (block.caption = v), { singleLine: true })),
      makeField("Источник или автор", makeFormattedField(block.credit, "Необязательно", (v) => (block.credit = v), { singleLine: true }))
    );
    if (t === "photo" || t === "video") {
      const lbl = document.createElement("label");
      lbl.className = "check-option";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = Boolean(block.spoiler);
      cb.addEventListener("change", () => { block.spoiler = cb.checked; scheduleAutosave(); });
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
      const kind = item.kind || "photo";
      const row = document.createElement("div");
      row.className = "row-2";
      const allowed = t === "slideshow" ? ["photo", "video"] : ["photo", "video", "audio", "document"];
      row.append(
        makeField("Тип", makeSelect(allowed.map((k) => ({ value: k, label: k })), kind, (v) => { item.kind = v; item.media_id = ""; renderBlocks(); })),
        makeField("Медиатека", makeMediaPicker(kind, item.media_id, (v) => { item.media_id = v; if (v) item.url = ""; renderBlocks(); }))
      );
      sub.appendChild(makeInlineMediaUpload(kind, (u) => { item.media_id = u.id; item.url = ""; }));
      if (kind === "photo") { const th = maybePhotoThumb(item.media_id, item.url, block.caption); if (th) sub.appendChild(th); }
      sub.append(row, makeField("Внешний HTTPS URL", makeInput(item.url, "https://...", (v) => { item.url = v; if (v.trim()) item.media_id = ""; })), makeBtn("Убрать элемент", "btn btn--danger btn--sm", () => { pushUndoSnapshot(); block.items.splice(idx, 1); scheduleAutosave(); renderBlocks(); }));
      bodyEl.appendChild(sub);
    });
    bodyEl.append(makeBtn("Добавить медиа", "btn btn--secondary btn--sm", () => { pushUndoSnapshot(); block.items.push({ kind: "photo", media_id: "", url: "", spoiler: false }); scheduleAutosave(); renderBlocks(); }), makeField("Общая подпись", makeFormattedField(block.caption, "Необязательно", (v) => (block.caption = v), { singleLine: true })), makeField("Автор", makeFormattedField(block.credit, "Необязательно", (v) => (block.credit = v), { singleLine: true })));
    return;
  }
  if (t === "map") {
    const row = document.createElement("div");
    row.className = "row-3";
    row.append(makeField("Широта", makeInput(block.lat, "43.2389", (v) => (block.lat = v), "number")), makeField("Долгота", makeInput(block.long, "76.8897", (v) => (block.long = v), "number")), makeField("Масштаб", makeInput(block.zoom, "14", (v) => (block.zoom = v), "number")));
    bodyEl.appendChild(row);
    return;
  }
  if (t === "buttons") {
    bodyEl.appendChild(makeField("Выравнивание", makeSelect([{ value: "left", label: "По левому краю" }, { value: "center", label: "По центру" }, { value: "right", label: "По правому краю" }], block.align || "center", (v) => (block.align = v))));
    block.buttons = Array.isArray(block.buttons) ? block.buttons : [];
    block.buttons.forEach((btnCfg, idx) => {
      const box = document.createElement("div");
      box.className = "sub-block";
      const row = document.createElement("div");
      row.className = "row-2";
      row.append(
        makeField("Действие", makeSelect([{ value: "url", label: "Открыть ссылку" }, { value: "copy_text", label: "Скопировать текст" }, { value: "web_app", label: "Mini App (только ЛС)" }, { value: "switch_inline_query", label: "Inline-запрос" }], btnCfg.button_type || "url", (v) => (btnCfg.button_type = v))),
        makeField("Стиль", makeSelect([{ value: "default", label: "Нейтральный" }, { value: "primary", label: "Основной" }, { value: "success", label: "Успех" }, { value: "danger", label: "Акцент" }, { value: "link", label: "Ссылка" }], btnCfg.style || "default", (v) => (btnCfg.style = v)))
      );
      box.append(makeField("Подпись кнопки", makeInput(btnCfg.text, "Подробнее", (v) => (btnCfg.text = v))), row, makeField("URL, текст или запрос", makeInput(btnCfg.value, "https://...", (v) => (btnCfg.value = v))), makeBtn("Удалить кнопку", "btn btn--danger btn--sm", () => { pushUndoSnapshot(); block.buttons.splice(idx, 1); scheduleAutosave(); renderBlocks(); }));
      bodyEl.appendChild(box);
    });
    bodyEl.appendChild(makeBtn("Добавить кнопку", "btn btn--secondary btn--sm", () => { pushUndoSnapshot(); block.buttons.push({ text: "Кнопка", button_type: "url", style: "default", value: "https://" }); scheduleAutosave(); renderBlocks(); }));
    return;
  }
  if (t === "divider") {
    const n = document.createElement("div");
    n.className = "section-hint";
    n.style.marginBottom = "0";
    n.textContent = "Горизонтальная линия между разделами статьи.";
    bodyEl.appendChild(n);
    return;
  }
  if (t === "footer") bodyEl.append(makeFormattedField(block.text, "Подпись, дата или примечание", (v) => (block.text = v)));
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
    if (sel.value === block.type) return;
    pushUndoSnapshot();
    blocks[index] = convertTextBlock(block, sel.value);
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
    row.dataset.index = String(index);

    const gutter = document.createElement("div");
    gutter.className = "block-row__gutter";
    const indexEl = document.createElement("div");
    indexEl.className = "block-row__index";
    indexEl.textContent = String(index + 1);

    const handle = document.createElement("button");
    handle.type = "button";
    handle.className = "block-drag-handle";
    handle.textContent = "⋮⋮";
    handle.title = "Перетащить блок";
    handle.setAttribute("aria-label", "Перетащить блок");
    handle.draggable = true;
    handle.addEventListener("dragstart", (e) => {
      state.dragSourceIndex = index;
      row.classList.add("is-dragging");
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", String(index));
    });
    handle.addEventListener("dragend", () => {
      state.dragSourceIndex = null;
      els.blocksContainer.querySelectorAll(".block-row").forEach((el) => el.classList.remove("is-dragging", "is-drop-target"));
    });
    gutter.append(indexEl, handle);

    row.addEventListener("dragover", (e) => {
      if (state.dragSourceIndex === null || state.dragSourceIndex === index) return;
      e.preventDefault();
      row.classList.add("is-drop-target");
    });
    row.addEventListener("dragleave", () => row.classList.remove("is-drop-target"));
    row.addEventListener("drop", (e) => {
      e.preventDefault();
      row.classList.remove("is-drop-target");
      const from = state.dragSourceIndex;
      if (from === null || from === index) return;
      pushUndoSnapshot();
      const [moved] = blocks.splice(from, 1);
      blocks.splice(index, 0, moved);
      state.dragSourceIndex = null;
      scheduleAutosave();
      renderBlocks();
      haptic("light");
    });

    const content = document.createElement("div");
    content.className = "block-row__content";
    const head = document.createElement("div");
    head.className = "block-row__head";
    const controls = document.createElement("div");
    controls.className = "block-row__controls";

    if (isTextBlock(block.type)) {
      const emBtn = makeBtn("Эмодзи", "icon-btn", toggleEmojiPicker);
      emBtn.addEventListener("mousedown", (e) => e.preventDefault());
      controls.appendChild(emBtn);
    }

    const dupBtn = makeBtn("⧉", "icon-btn", () => {
      pushUndoSnapshot();
      blocks.splice(index + 1, 0, JSON.parse(JSON.stringify(block)));
      scheduleAutosave();
      renderBlocks();
      showToast("Блок продублирован");
    });
    dupBtn.title = "Дублировать блок";
    dupBtn.setAttribute("aria-label", "Дублировать блок");

    controls.append(
      dupBtn,
      makeBtn("↑", "icon-btn", () => { if (index === 0) return; pushUndoSnapshot(); [blocks[index - 1], blocks[index]] = [blocks[index], blocks[index - 1]]; scheduleAutosave(); renderBlocks(); }),
      makeBtn("↓", "icon-btn", () => { if (index >= blocks.length - 1) return; pushUndoSnapshot(); [blocks[index + 1], blocks[index]] = [blocks[index], blocks[index + 1]]; scheduleAutosave(); renderBlocks(); }),
      makeBtn("✕", "icon-btn icon-btn--danger", () => { pushUndoSnapshot(); blocks.splice(index, 1); scheduleAutosave(); renderBlocks(); })
    );
    head.append(buildBlockTypeHeader(block, index, blocks), controls);

    const body = document.createElement("div");
    body.className = "block-row__body";
    renderBlockBody(block, body);
    content.append(head, body);
    row.append(gutter, content);
    els.blocksContainer.appendChild(row);
  });
}

function renderPalette() {
  els.blockPalette.innerHTML = "";
  for (const item of BLOCK_CATALOG) {
    els.blockPalette.appendChild(makeBtn(item.label, "palette-btn", () => {
      if (!state.activeArticle) return;
      pushUndoSnapshot();
      haptic("light");
      state.activeArticle.blocks.push(createDefaultBlock(item.type));
      scheduleAutosave();
      renderBlocks();
      els.blocksContainer.lastElementChild?.scrollIntoView({ behavior: "smooth", block: "center" });
    }));
  }
}

/* --- Превью --- */

async function refreshPreview() {
  if (!state.activeArticle) return;
  els.previewSurface.innerHTML = "";
  els.previewMetrics.innerHTML = "";
  els.previewWarnings.classList.add("hidden");
  if (!(await saveActiveArticle({ silent: true }))) {
    els.previewWarnings.textContent = "Черновик не удалось сохранить. Проверьте соединение.";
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
    ].forEach(([l, v]) => {
      const box = document.createElement("div");
      box.className = "metric-item";
      const ls = document.createElement("span"); ls.className = "metric-item__label"; ls.textContent = l;
      const vs = document.createElement("span"); vs.className = "metric-item__value"; vs.textContent = v;
      box.append(ls, vs);
      els.previewMetrics.appendChild(box);
    });
    const warnings = [...(res.warnings || [])];
    if (getEditablePubs().length > 0 && res.html.includes("<tg-emoji")) {
      warnings.push("При обновлении опубликованного rich-поста с custom emoji Telegram может заменить их на обычные (Bot API #865).");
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

/* --- Публикация, мульти-каналы, отложенный постинг --- */

async function updateAllEditablePosts() {
  if (!state.activeArticle || !(await saveActiveArticle({ silent: true }))) return;
  els.btnHeaderUpdatePost.disabled = true;
  els.btnPublishUpdateAll.disabled = true;
  try {
    const res = await api.publishArticle(state.activeArticle.id, { mode: "update_all" });
    mergeArticleMetadata(res.article);
    renderPublishView();
    const s = res.summary || {};
    if (res.errors?.length) showToast(`Ошибки: ${res.errors[0]}`, true);
    else if (s.updated > 0) showToast(`Обновлено постов: ${s.updated}`);
    else showToast("Изменений нет — посты уже актуальны");
  } catch (err) { showToast(err.message, true); }
  finally { els.btnHeaderUpdatePost.disabled = false; els.btnPublishUpdateAll.disabled = false; }
}

function renderPublishView() {
  const hasChannels = state.channels.length > 0;
  els.publishChannelsEmpty.classList.toggle("hidden", hasChannels);
  els.publishChannelSelect.innerHTML = "";
  for (const ch of state.channels) {
    const opt = document.createElement("option");
    opt.value = ch.chat_id;
    opt.textContent = ch.username ? `${ch.title} (@${ch.username})` : `${ch.title} (${ch.chat_id})`;
    els.publishChannelSelect.appendChild(opt);
  }

  // Публикации
  const pubs = state.activeArticle?.publications || [];
  const editablePubs = getEditablePubs();
  els.btnPublishUpdateAll.classList.toggle("hidden", editablePubs.length < 2);
  els.publicationsList.innerHTML = "";
  if (!pubs.length) {
    const p = document.createElement("p");
    p.className = "section-hint";
    p.style.paddingTop = "10px";
    p.textContent = "Статья ещё не публиковалась.";
    els.publicationsList.appendChild(p);
  } else {
    for (const pub of pubs) {
      const row = document.createElement("div");
      row.className = "list-row";
      const main = document.createElement("div");
      main.className = "list-row__main";
      const t = document.createElement("span");
      t.className = "list-row__title";
      t.textContent = pub.channel_title || String(pub.channel_id);
      const m = document.createElement("span");
      m.className = "list-row__meta";
      const modeLabel = pub.delivery_mode === "forward" ? "Пересылка (не редактируется)" : "Прямая публикация";
      const stLabel = pub.status === "deleted_remote" ? " · Удалён в канале" : "";
      m.textContent = `#${pub.message_id} · ${modeLabel}${stLabel} · Изм.: ${fmtDate(pub.last_edited_at)}`;
      main.append(t, m);

      const acts = document.createElement("div");
      acts.className = "list-row__actions";
      if (pub.status === "active" && pub.delivery_mode === "direct") {
        acts.appendChild(makeBtn("Обновить", "btn btn--secondary btn--sm", async () => {
          if (!(await saveActiveArticle({ silent: true }))) return;
          try {
            const res = await api.publishArticle(state.activeArticle.id, { mode: "update", publication_id: pub.id });
            mergeArticleMetadata(res.article);
            renderPublishView();
            showToast(res.status === "unchanged" ? "Изменений нет — пост уже актуален" : "Пост обновлён");
          } catch (err) {
            showToast(err.message, true);
            try { const fresh = await api.getArticle(state.activeArticle.id); mergeArticleMetadata(fresh.article); renderPublishView(); } catch {}
          }
        }));
      }
      acts.appendChild(makeBtn("Отвязать", "btn btn--danger btn--sm", async () => {
        try {
          await api.unlinkPublication(pub.id);
          const fresh = await api.getArticle(state.activeArticle.id);
          mergeArticleMetadata(fresh.article);
          renderPublishView();
          showToast("Публикация отвязана");
        } catch (err) { showToast(err.message, true); }
      }));
      row.append(main, acts);
      els.publicationsList.appendChild(row);
    }
  }

  // Отложенные
  const scheduled = state.activeArticle?.scheduled_posts || [];
  els.scheduledList.innerHTML = "";
  if (!scheduled.length) {
    const p = document.createElement("p");
    p.className = "section-hint";
    p.style.paddingTop = "10px";
    p.textContent = "Запланированных публикаций нет.";
    els.scheduledList.appendChild(p);
  } else {
    for (const job of scheduled) {
      const row = document.createElement("div");
      row.className = "list-row";
      const main = document.createElement("div");
      main.className = "list-row__main";
      const t = document.createElement("span");
      t.className = "list-row__title";
      t.textContent = `${job.channel_title || job.channel_id} — ${fmtDate(job.scheduled_for)}`;
      const m = document.createElement("span");
      m.className = "list-row__meta";
      m.textContent = job.status === "failed" ? `Ошибка: ${job.last_error || "неизвестно"}` : (job.status === "sending" ? "Отправляется…" : `Ожидает (${job.delivery_mode === "forward" ? "пересылка" : "напрямую"})`);
      main.append(t, m);
      row.append(main, makeBtn("Отменить", "btn btn--danger btn--sm", async () => {
        try {
          await api.cancelScheduled(job.id);
          const fresh = await api.getArticle(state.activeArticle.id);
          mergeArticleMetadata(fresh.article);
          renderPublishView();
          showToast("Публикация отменена");
        } catch (err) { showToast(err.message, true); }
      }));
      els.scheduledList.appendChild(row);
    }
  }

  // Каналы
  els.channelsList.innerHTML = "";
  for (const ch of state.channels) {
    const row = document.createElement("div");
    row.className = "list-row";
    const info = document.createElement("span");
    info.textContent = ch.username ? `${ch.title} (@${ch.username})` : ch.title;
    row.append(info, makeBtn("Отключить", "btn btn--danger btn--sm", async () => {
      try {
        await api.deleteChannel(ch.chat_id);
        state.channels = state.channels.filter((c) => c.chat_id !== ch.chat_id);
        renderPublishView();
        showToast("Канал отключён");
      } catch (err) { showToast(err.message, true); }
    }));
    els.channelsList.appendChild(row);
  }
}

/* --- Медиатека --- */

function renderMediaLibrary() {
  els.mediaList.innerHTML = "";
  if (!state.media.length) {
    const p = document.createElement("p");
    p.className = "section-hint";
    p.textContent = "Медиафайлов пока нет. Загрузите файл или отправьте его боту в чат.";
    els.mediaList.appendChild(p);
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
    const acts = document.createElement("div");
    acts.className = "media-item__actions";
    acts.append(
      makeBtn("Вставить", "btn btn--secondary btn--sm", () => {
        if (!state.activeArticle) return;
        pushUndoSnapshot();
        state.activeArticle.blocks.push({ type: item.media_kind, media_id: item.id, url: "", caption: "", credit: "", spoiler: false });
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
        } catch (err) { showToast(err.message, true); }
      })
    );
    card.append(title, acts);
    els.mediaList.appendChild(card);
  }
}

/* --- События --- */

function bindEvents() {
  els.btnCreateArticle.addEventListener("click", createNewArticle);
  els.btnOpenImportList.addEventListener("click", () => openImportModal("new"));
  els.btnOpenImportEditor.addEventListener("click", () => openImportModal("current"));
  els.btnOpenEmojiPalette?.addEventListener("mousedown", (e) => e.preventDefault());
  els.btnOpenEmojiPalette?.addEventListener("click", toggleEmojiPicker);
  els.btnUndo.addEventListener("click", performUndo);
  els.btnRedo.addEventListener("click", performRedo);
  els.btnOpenRevisions.addEventListener("click", openRevisionsModal);
  els.btnCloseRevisions.addEventListener("click", closeRevisionsModal);
  els.btnCreateRevision.addEventListener("click", async () => {
    if (!state.activeArticle || !(await saveActiveArticle({ silent: true }))) return;
    try {
      await api.createRevision(state.activeArticle.id, "manual");
      showToast("Снимок сохранён");
      openRevisionsModal();
    } catch (err) { showToast(err.message, true); }
  });
  els.btnHeaderUpdatePost.addEventListener("click", updateAllEditablePosts);
  els.btnPublishUpdateAll.addEventListener("click", updateAllEditablePosts);
  els.btnSaveNow.addEventListener("click", () => saveActiveArticle({ silent: false, force: true }));

  els.articlesFilters.addEventListener("click", (e) => {
    const btn = e.target.closest(".filter-tab");
    if (!btn) return;
    state.articlesFilter = btn.dataset.status;
    els.articlesFilters.querySelectorAll(".filter-tab").forEach((el) => {
      const active = el.dataset.status === state.articlesFilter;
      el.classList.toggle("active", active);
      el.setAttribute("aria-selected", String(active));
    });
    reloadArticlesList();
  });

  els.articlesSearch.addEventListener("input", () => {
    state.articlesSearch = els.articlesSearch.value;
    clearTimeout(state.searchTimer);
    state.searchTimer = setTimeout(reloadArticlesList, SEARCH_DEBOUNCE_MS);
  });

  els.deliveryModeGroup.addEventListener("click", (e) => {
    const btn = e.target.closest(".segmented__btn");
    if (!btn) return;
    state.deliveryMode = btn.dataset.delivery;
    syncSegmented(els.deliveryModeGroup, "delivery", state.deliveryMode);
    els.deliveryModeHint.textContent =
      state.deliveryMode === "forward"
        ? "Бот отправит статью вам в личку (с премиум-эмодзи) и перешлёт в канал. Пересланные посты нельзя редактировать."
        : "Прямая отправка позволяет потом редактировать пост в канале.";
  });

  els.btnCloseImport.addEventListener("click", closeImportModal);
  els.btnCancelImport.addEventListener("click", closeImportModal);
  els.btnSubmitImport.addEventListener("click", submitImport);
  els.importModal.addEventListener("click", (e) => { if (e.target.dataset?.closeModal === "import") closeImportModal(); });
  els.revisionsModal.addEventListener("click", (e) => { if (e.target.dataset?.closeModal === "revisions") closeRevisionsModal(); });
  els.importFormatGroup.addEventListener("click", (e) => {
    const btn = e.target.closest(".segmented__btn");
    if (!btn) return;
    state.importFormat = btn.dataset.format;
    syncSegmented(els.importFormatGroup, "format", state.importFormat);
  });
  els.importModeGroup.addEventListener("click", (e) => {
    const btn = e.target.closest(".segmented__btn");
    if (!btn) return;
    state.importMode = btn.dataset.mode;
    syncSegmented(els.importModeGroup, "mode", state.importMode);
  });
  els.importFileInput.addEventListener("change", async () => {
    const file = els.importFileInput.files?.[0];
    if (!file) return;
    try {
      els.importTextarea.value = await file.text();
      const ln = file.name.toLowerCase();
      state.importFormat = /\.html?$/.test(ln) ? "html" : (/\.m(d|arkdown)$/.test(ln) ? "markdown" : "auto");
      syncSegmented(els.importFormatGroup, "format", state.importFormat);
      if (state.importTarget === "new" && !els.importTitleInput.value.trim()) {
        els.importTitleInput.value = file.name.replace(/\.(md|markdown|txt|html|htm)$/i, "");
      }
      els.importError.classList.add("hidden");
    } catch { showToast("Не удалось прочитать файл", true); }
    finally { els.importFileInput.value = ""; }
  });
  els.importTextarea.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); submitImport(); }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (!els.revisionsModal.classList.contains("hidden")) closeRevisionsModal();
      else if (!els.importModal.classList.contains("hidden")) closeImportModal();
      return;
    }
    const inEditable = e.target.matches?.("input, textarea, [contenteditable='true']");
    if (!inEditable && state.activeArticle && state.activeTab === "editor" && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
      e.preventDefault();
      if (e.shiftKey) performRedo(); else performUndo();
    } else if (!inEditable && state.activeArticle && state.activeTab === "editor" && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") {
      e.preventDefault();
      performRedo();
    }
  });

  els.tabs.addEventListener("click", (e) => {
    const btn = e.target.closest(".studio-nav__item");
    if (btn) { haptic("light"); switchView(btn.dataset.tab); }
  });
  els.articleTitle.addEventListener("input", () => { if (state.activeArticle) { state.activeArticle.title = els.articleTitle.value; scheduleAutosave(); } });
  els.settingRtl.addEventListener("change", () => { if (state.activeArticle) { state.activeArticle.settings.is_rtl = els.settingRtl.checked; scheduleAutosave(); } });
  els.settingSkipEntities.addEventListener("change", () => { if (state.activeArticle) { state.activeArticle.settings.skip_entity_detection = els.settingSkipEntities.checked; scheduleAutosave(); } });

  els.btnRefreshPreview.addEventListener("click", refreshPreview);
  els.btnCopyHtml.addEventListener("click", async () => {
    if (!state.lastCompiledHtml) return;
    try { await navigator.clipboard.writeText(state.lastCompiledHtml); showToast("Скопировано"); }
    catch { showToast("Не удалось скопировать", true); }
  });

  els.btnSendPreview.addEventListener("click", async () => {
    if (!state.activeArticle || !(await saveActiveArticle({ silent: true }))) return;
    els.btnSendPreview.disabled = true;
    try { await api.sendPreview(state.activeArticle.id); haptic("medium"); showToast("Превью отправлено"); }
    catch (err) { showToast(err.message, true); }
    finally { els.btnSendPreview.disabled = false; }
  });

  els.btnPublishNew.addEventListener("click", async () => {
    if (!state.activeArticle) return;
    const channelId = Number(els.publishChannelSelect.value);
    if (!channelId) { showToast("Выберите канал", true); return; }
    if (!(await saveActiveArticle({ silent: true }))) return;
    els.btnPublishNew.disabled = true;
    try {
      const res = await api.publishArticle(state.activeArticle.id, {
        mode: "new",
        channel_id: channelId,
        disable_notification: els.optSilent.checked,
        protect_content: els.optProtect.checked,
        delivery_mode: state.deliveryMode,
      });
      mergeArticleMetadata(res.article);
      renderPublishView();
      haptic("heavy");
      showToast("Опубликовано");
    } catch (err) { showToast(err.message, true); }
    finally { els.btnPublishNew.disabled = false; }
  });

  els.btnScheduleSubmit.addEventListener("click", async () => {
    if (!state.activeArticle) return;
    const channelId = Number(els.publishChannelSelect.value);
    if (!channelId) { showToast("Выберите канал", true); return; }
    const localVal = els.scheduleDatetime.value;
    if (!localVal) { showToast("Выберите дату и время", true); return; }
    const scheduledDate = new Date(localVal);
    if (Number.isNaN(scheduledDate.getTime()) || scheduledDate <= new Date()) {
      showToast("Выберите время в будущем", true);
      return;
    }
    if (!(await saveActiveArticle({ silent: true }))) return;
    els.btnScheduleSubmit.disabled = true;
    try {
      const res = await api.scheduleArticle(state.activeArticle.id, {
        channel_id: channelId,
        scheduled_for: scheduledDate.toISOString(),
        disable_notification: els.optSilent.checked,
        protect_content: els.optProtect.checked,
        delivery_mode: state.deliveryMode,
      });
      mergeArticleMetadata(res.article);
      els.scheduleDatetime.value = "";
      renderPublishView();
      showToast("Запланировано");
    } catch (err) { showToast(err.message, true); }
    finally { els.btnScheduleSubmit.disabled = false; }
  });

  els.btnConnectChannel.addEventListener("click", async () => {
    const ident = els.connectChannelInput.value.trim();
    if (!ident) return;
    els.btnConnectChannel.disabled = true;
    try {
      const res = await api.connectChannel(ident);
      const idx = state.channels.findIndex((c) => c.chat_id === res.channel.chat_id);
      if (idx >= 0) state.channels[idx] = res.channel; else state.channels.unshift(res.channel);
      els.connectChannelInput.value = "";
      renderPublishView();
      showToast("Канал подключён");
    } catch (err) { showToast(err.message, true); }
    finally { els.btnConnectChannel.disabled = false; }
  });

  els.mediaFileInput.addEventListener("change", async () => {
    const file = els.mediaFileInput.files?.[0];
    if (!file) return;
    try {
      const res = await uploadOptimizedFile(file);
      state.media.unshift(res.item);
      renderMediaLibrary();
      showToast("Файл загружен");
    } catch (err) { showToast(err.message, true); }
    finally { els.mediaFileInput.value = ""; }
  });

  if (tg?.BackButton) {
    tg.BackButton.onClick(async () => {
      if (!els.revisionsModal.classList.contains("hidden")) { closeRevisionsModal(); return; }
      if (isEmojiPickerOpen()) { closeEmojiPicker(); return; }
      if (!els.importModal.classList.contains("hidden")) { closeImportModal(); return; }
      await saveActiveArticle({ silent: true });
      state.activeArticle = null;
      updateUsagePill();
      switchView("articles");
      await reloadArticlesList();
    });
  }
}

async function bootstrap() {
  initTheme();
  initSelectionMenu({ onOpenEmojiPicker: toggleEmojiPicker });
  initEmojiPicker({
    onSelect: (item) => {
      if (!insertCustomEmojiAtCaret(item)) showToast("Поставьте курсор в текстовый блок", true);
      else haptic("light");
    },
    onPacksChanged: (_packs, msg) => {
      if (msg) showToast(msg);
      if (state.activeArticle && state.activeTab === "editor" && !state.savePromise) renderBlocks();
      else if (state.activeTab === "preview") refreshPreview();
    },
  });

  if (tg) {
    tg.ready();
    tg.expand();
    applySafeAreas();
    tg.onEvent?.("safeAreaChanged", applySafeAreas);
    tg.onEvent?.("contentSafeAreaChanged", applySafeAreas);
    tg.onEvent?.("fullscreenChanged", applySafeAreas);
    tg.onEvent?.("fullscreenFailed", () => { tg.expand?.(); applySafeAreas(); });
    requestDesktopFullscreen();
  }

  renderPalette();
  bindEvents();

  try {
    const [meRes, articlesRes, channelsRes, mediaRes, emojiRes] = await Promise.all([
      api.getMe(),
      api.listArticles({ status: state.articlesFilter, search: state.articlesSearch }),
      api.listChannels(),
      api.listMedia(),
      api.listEmojiPacks().catch(() => ({ items: [] })),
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