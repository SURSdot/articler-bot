/** Главный контроллер Articler (v22: режимы Простой / Профи, модульный FAQ, команды, ревью, комментарии, share, deep-link ?open=). */

import { api } from "./api.js?v=13";
import {
  CODE_LANGUAGES, TEXT_BLOCK_TYPES,
  convertTextBlock, createDefaultBlock, getBlockLabel, getBlockTitle, getVisibleBlockCatalog, isTextBlock, newWidgetId, renderSafePreviewHtml,
} from "./blocks.js?v=13";
import {
  COVER_SIZES, COVER_TEMPLATES,
  canvasToPngFile, loadPhotoFileForCover, renderCoverCanvas,
} from "./cover_generator.js?v=15";
import {
  closeEmojiPicker, getEmojiPreview, initEmojiPicker, isEmojiPickerOpen, setEmojiPacks, toggleEmojiPicker,
} from "./emoji_picker.js?v=13";
import { closeFaqModal, initFaqModal, isFaqModalOpen, openFaqModal } from "./faq.js?v=1";
import { optimizeImageForUpload } from "./media_utils.js?v=14";
import { initSelectionMenu, insertCustomEmojiAtCaret, makeRichEditor } from "./rich_editor.js?v=13";
import { BUILTIN_TEMPLATES } from "./templates_catalog.js?v=15";
import { buildOrUpdateTableOfContents } from "./toc.js?v=15";

const tg = window.Telegram?.WebApp;

const THEME_KEY = "article_studio_theme";
const UI_MODE_KEY = "articler_ui_mode";
const DRAFT_PREFIX = "articler_draft_";
const AUTOSAVE_MS = 1000;
const SEARCH_MS = 280;
const TOAST_MS = 3800;
const MAX_UNDO = 40;
const MAX_QUIZ_OPTIONS = 4;
const DESKTOP_PLATFORMS = new Set(["tdesktop", "macos", "web", "weba", "webk", "unigram"]);
const WEEKDAYS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];
const OPEN_ID_RE = /^[0-9a-f]{32}$/i;
const OPEN_HASH_RE = /^#open_([0-9a-f]{32})$/i;
const OPEN_START_PARAM_RE = /^open_([0-9a-f]{32})$/i;

const MEDIA_ACCEPT = { photo: "image/jpeg,image/png,image/webp", video: "video/mp4,video/webm", animation: "image/gif,video/mp4", audio: "audio/mpeg,audio/ogg,audio/mp4,audio/x-wav", document: "application/pdf,application/zip,text/plain" };
const MEDIA_LABELS = { photo: "Загрузить фото", video: "Загрузить видео", animation: "Загрузить GIF", audio: "Загрузить аудио", document: "Загрузить файл" };
const REV_REASONS = { manual: "Вручную", publish: "Перед публикацией", update: "Перед обновлением поста", before_import_replace: "Перед заменой импортом", before_restore: "Перед откатом версии", before_snippet_propagate: "Перед массовой заменой сниппета" };
const WIDGET_KIND_LABELS = { bookmark: "В закладки", quiz: "Мини-квиз", cta: "Лид-кнопка", callback: "Callback-кнопка" };
const REVIEW_LABELS = { draft: "Черновик", in_review: "На проверке", changes_requested: "Нужны правки", approved: "Согласовано" };
const ROLE_LABELS = { owner: "Владелец", editor: "Редактор", author: "Автор" };

const nowDate = new Date();
const state = {
  user: null,
  uiMode: "simple",
  userSettings: { timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC", variables: {}, ui_mode: "simple" },
  limits: { max_chars: 32768, fold_chars: 8000, max_blocks: 500, max_media: 50, max_upload_size_mb: 20, max_import_chars: 200000, trash_retention_days: 30, max_comment_chars: 1000 },
  articles: [], articlesFilter: "all", articlesSearch: "", channels: [], media: [], snippets: [],
  teams: [], activeTeamId: "", activeTeamDetail: null,
  activeComments: [], activeShares: [],
  activeArticle: null, activeTab: "articles", dirty: false, editVersion: 0, savedVersion: 0,
  savePromise: null, lastCompiledHtml: "", saveTimer: null, searchTimer: null, toastTimer: null,
  importTarget: "new", importFormat: "auto", importMode: "append", deliveryMode: "direct",
  templatesTab: "builtin", editingSnippet: null, coverPhotoImg: null,
  calYear: nowDate.getFullYear(), calMonth: nowDate.getMonth(), calSelectedDay: "", calData: { scheduled: [], published: [] },
  undoStack: [], redoStack: [], dragSourceIndex: null,
};

const $ = (id) => document.getElementById(id);
const els = {
  app: $("app"), saveStatus: $("save-status"), btnUndo: $("btn-undo"), btnRedo: $("btn-redo"),
  btnOpenComments: $("btn-open-comments"), btnOpenShare: $("btn-open-share"),
  btnOpenAnalytics: $("btn-open-analytics"), btnOpenRevisions: $("btn-open-revisions"),
  btnHeaderUpdatePost: $("btn-header-update-post"), btnSaveNow: $("btn-save-now"),
  uiModeToggle: $("ui-mode-toggle"), btnOpenFaq: $("btn-open-faq"),
  usagePill: $("usage-pill"), usageRail: $("usage-rail"), usageBarFill: $("usage-bar-fill"),
  themeToggle: $("theme-toggle"), tabs: $("tabs"),
  views: { articles: $("view-articles"), editor: $("view-editor"), preview: $("view-preview"), publish: $("view-publish"), media: $("view-media") },
  articlesFilters: $("articles-filters"), articlesSearch: $("articles-search"), articlesList: $("articles-list"),
  btnOpenTeams: $("btn-open-teams"), btnOpenCalendar: $("btn-open-calendar"), btnOpenSettings: $("btn-open-settings"),
  btnOpenTemplatesList: $("btn-open-templates-list"), btnOpenImportList: $("btn-open-import-list"),
  btnCreateArticle: $("btn-create-article"), offlineBanner: $("offline-banner"),
  articleTitle: $("article-title"), articleTeamSelect: $("article-team-select"),
  articleReviewBadge: $("article-review-badge"), articleReviewActions: $("article-review-actions"),
  settingRtl: $("setting-rtl"), settingSkipEntities: $("setting-skip-entities"),
  blocksContainer: $("blocks-container"), blockPalette: $("block-palette"),
  mobileAddBlockBar: $("mobile-add-block-bar"), btnOpenAddBlock: $("btn-open-add-block"),
  addBlockModal: $("add-block-modal"), btnCloseAddBlock: $("btn-close-add-block"), addBlockGrid: $("add-block-grid"),
  btnBuildToc: $("btn-build-toc"), btnOpenCover: $("btn-open-cover"),
  btnOpenTemplatesEditor: $("btn-open-templates-editor"), btnOpenImportEditor: $("btn-open-import-editor"),
  btnOpenEmojiPalette: $("btn-open-emoji-palette"),
  btnRefreshPreview: $("btn-refresh-preview"), previewMetrics: $("preview-metrics"),
  previewWarnings: $("preview-warnings"), previewSurface: $("preview-surface"),
  compiledHtmlView: $("compiled-html-view"), btnCopyHtml: $("btn-copy-html"),
  publishAuthorNotice: $("publish-author-notice"),
  btnSendPreview: $("btn-send-preview"), publishChannelsEmpty: $("publish-channels-empty"),
  publishChannelSelect: $("publish-channel-select"), deliveryModeGroup: $("delivery-mode-group"),
  deliveryModeHint: $("delivery-mode-hint"), optSilent: $("opt-silent"), optProtect: $("opt-protect"),
  btnPublishNew: $("btn-publish-new"), scheduleDatetime: $("schedule-datetime"), scheduleTzHint: $("schedule-tz-hint"),
  btnScheduleSubmit: $("btn-schedule-submit"), btnPublishUpdateAll: $("btn-publish-update-all"),
  publicationsList: $("publications-list"), scheduledList: $("scheduled-list"),
  connectChannelInput: $("connect-channel-input"), btnConnectChannel: $("btn-connect-channel"),
  channelsList: $("channels-list"), mediaFileInput: $("media-file-input"), mediaList: $("media-list"),
  teamsModal: $("teams-modal"), btnCloseTeams: $("btn-close-teams"),
  teamCreateName: $("team-create-name"), btnCreateTeam: $("btn-create-team"), teamsList: $("teams-list"),
  teamDetailPanel: $("team-detail-panel"), teamDetailTitle: $("team-detail-title"), teamDetailRole: $("team-detail-role"),
  btnDeleteTeam: $("btn-delete-team"), teamMembersList: $("team-members-list"),
  teamInvitePanel: $("team-invite-panel"), teamInviteRole: $("team-invite-role"),
  btnCreateInvite: $("btn-create-invite"), teamInvitesList: $("team-invites-list"), teamBotinviteHint: $("team-botinvite-hint"),
  commentsModal: $("comments-modal"), btnCloseComments: $("btn-close-comments"),
  commentsList: $("comments-list"), commentBlockSelect: $("comment-block-select"),
  commentTextarea: $("comment-textarea"), btnSubmitComment: $("btn-submit-comment"),
  shareModal: $("share-modal"), btnCloseShare: $("btn-close-share"),
  shareDaysInput: $("share-days-input"), shareAllowComments: $("share-allow-comments"),
  shareAllowApproval: $("share-allow-approval"), btnCreateShare: $("btn-create-share"), sharesList: $("shares-list"),
  analyticsModal: $("analytics-modal"), btnCloseAnalytics: $("btn-close-analytics"),
  btnRefreshAnalytics: $("btn-refresh-analytics"), analyticsSummary: $("analytics-summary"), analyticsWidgets: $("analytics-widgets"),
  calendarModal: $("calendar-modal"), btnCloseCalendar: $("btn-close-calendar"),
  btnCalPrev: $("btn-cal-prev"), btnCalNext: $("btn-cal-next"), calendarMonthLabel: $("calendar-month-label"),
  calendarTzLabel: $("calendar-tz-label"), calendarGrid: $("calendar-grid"),
  calendarDayTitle: $("calendar-day-title"), calendarDayItems: $("calendar-day-items"),
  settingsModal: $("settings-modal"), btnCloseSettings: $("btn-close-settings"),
  btnCancelSettings: $("btn-cancel-settings"), btnSaveSettings: $("btn-save-settings"),
  settingsUiModeGroup: $("settings-ui-mode-group"),
  settingsTimezoneInput: $("settings-timezone-input"), btnDetectTimezone: $("btn-detect-timezone"),
  settingsVarsList: $("settings-vars-list"), btnAddVariable: $("btn-add-variable"),
  importModal: $("import-modal"), importModalTitle: $("import-modal-title"),
  btnCloseImport: $("btn-close-import"), btnCancelImport: $("btn-cancel-import"), btnSubmitImport: $("btn-submit-import"),
  importFormatGroup: $("import-format-group"), importModeGroupWrap: $("import-mode-group-wrap"),
  importModeGroup: $("import-mode-group"), importTitleWrap: $("import-title-wrap"),
  importTitleInput: $("import-title-input"), importFileInput: $("import-file-input"),
  importTextarea: $("import-textarea"), importError: $("import-error"),
  revisionsModal: $("revisions-modal"), btnCloseRevisions: $("btn-close-revisions"),
  btnCreateRevision: $("btn-create-revision"), revisionsList: $("revisions-list"),
  coverModal: $("cover-modal"), btnCloseCover: $("btn-close-cover"), btnCancelCover: $("btn-cancel-cover"),
  coverCanvas: $("cover-canvas"), coverTemplateSelect: $("cover-template-select"),
  coverSizeSelect: $("cover-size-select"), coverTitleInput: $("cover-title-input"),
  coverRubricInput: $("cover-rubric-input"), coverMetaInput: $("cover-meta-input"),
  coverBrandMode: $("cover-brand-mode"), coverBrandTextWrap: $("cover-brand-text-wrap"), coverBrandText: $("cover-brand-text"),
  coverPhotoWrap: $("cover-photo-wrap"), coverPhotoInput: $("cover-photo-input"), btnCoverClearPhoto: $("btn-cover-clear-photo"),
  coverBlurRange: $("cover-blur-range"), coverBlurValue: $("cover-blur-value"),
  btnCoverDownload: $("btn-cover-download"), btnCoverInsert: $("btn-cover-insert"),
  templatesModal: $("templates-modal"), btnCloseTemplates: $("btn-close-templates"),
  templatesTabGroup: $("templates-tab-group"), templatesSaveBar: $("templates-save-bar"),
  btnTemplatesSaveCurrent: $("btn-templates-save-current"), templatesListContainer: $("templates-list-container"),
  snippetEditModal: $("snippet-edit-modal"), btnCloseSnippetEdit: $("btn-close-snippet-edit"),
  btnCancelSnippetEdit: $("btn-cancel-snippet-edit"), btnSaveSnippetEdit: $("btn-save-snippet-edit"),
  snippetEditTitle: $("snippet-edit-title"), snippetEditDesc: $("snippet-edit-desc"),
  snippetEditTextWrap: $("snippet-edit-text-wrap"), snippetEditText: $("snippet-edit-text"),
  snippetEditNote: $("snippet-edit-note"), snippetEditPropagate: $("snippet-edit-propagate"),
  toast: $("toast"),
};

/* --- Тема, режим интерфейса и утилиты --- */
const isProMode = () => state.uiMode === "pro";

const getTheme = () => (document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light");
function applyTheme(theme, { persist = false } = {}) {
  const n = theme === "dark" ? "dark" : "light";
  document.documentElement.setAttribute("data-theme", n);
  els.themeToggle.textContent = n === "dark" ? "Светлая" : "Тёмная";
  els.themeToggle.setAttribute("aria-pressed", String(n === "dark"));
  if (persist) { try { localStorage.setItem(THEME_KEY, n); } catch {} }
  const c = n === "dark" ? "#000000" : "#F7F7F7";
  try { tg?.setHeaderColor?.(c); tg?.setBackgroundColor?.(c); } catch {}
}
function initTheme() {
  applyTheme(getTheme());
  els.themeToggle.addEventListener("click", () => applyTheme(getTheme() === "dark" ? "light" : "dark", { persist: true }));
  window.matchMedia?.("(prefers-color-scheme: dark)")?.addEventListener?.("change", (ev) => {
    try { if (!localStorage.getItem(THEME_KEY)) applyTheme(ev.matches ? "dark" : "light"); } catch { applyTheme(ev.matches ? "dark" : "light"); }
  });
  tg?.onEvent?.("themeChanged", () => { try { if (!localStorage.getItem(THEME_KEY) && tg?.colorScheme) applyTheme(tg.colorScheme); } catch {} });
}

function applyUiMode(mode, { persistLocal = false, syncServer = false, silent = false } = {}) {
  const next = mode === "pro" ? "pro" : "simple";
  state.uiMode = next;
  if (state.userSettings) state.userSettings.ui_mode = next;
  document.documentElement.setAttribute("data-ui-mode", next);
  syncSegmented(els.uiModeToggle, "uiMode", next);
  syncSegmented(els.settingsUiModeGroup, "uiMode", next);
  if (persistLocal) { try { localStorage.setItem(UI_MODE_KEY, next); } catch {} }

  if (next === "simple") {
    if (state.articlesFilter === "in_review") {
      state.articlesFilter = "all";
      els.articlesFilters.querySelectorAll(".filter-tab").forEach((el) => {
        const a = el.dataset.status === "all";
        el.classList.toggle("active", a);
        el.setAttribute("aria-selected", String(a));
      });
      reloadArticlesList();
    }
    if (isModalOpen(els.teamsModal)) closeTeamsModal();
    if (isModalOpen(els.commentsModal)) closeCommentsModal();
    if (isModalOpen(els.shareModal)) closeShareModal();
    if (isModalOpen(els.analyticsModal)) closeAnalyticsModal();
    if (isModalOpen(els.revisionsModal)) closeRevisionsModal();
    if (isModalOpen(els.templatesModal)) closeTemplatesModal();
    if (isModalOpen(els.snippetEditModal)) closeSnippetEditModal();
  }

  renderPalette();
  renderArticlesList();
  if (state.activeArticle) {
    renderReviewBar();
    renderBlocks();
    syncHeaderControls();
  }

  if (syncServer) {
    api.setUiMode(next).catch(() => {});
  }
  if (!silent) {
    showToast(next === "pro" ? "Включён профессиональный режим" : "Включён упрощённый режим");
  }
}

function initUiMode() {
  const initial = document.documentElement.getAttribute("data-ui-mode") === "pro" ? "pro" : "simple";
  state.uiMode = initial;
  syncSegmented(els.uiModeToggle, "uiMode", initial);
  syncSegmented(els.settingsUiModeGroup, "uiMode", initial);

  els.uiModeToggle.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-ui-mode]");
    if (!btn || btn.dataset.uiMode === state.uiMode) return;
    haptic("light");
    applyUiMode(btn.dataset.uiMode, { persistLocal: true, syncServer: true, silent: false });
  });

  els.settingsUiModeGroup.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-ui-mode]");
    if (!btn || btn.dataset.uiMode === state.uiMode) return;
    haptic("light");
    applyUiMode(btn.dataset.uiMode, { persistLocal: true, syncServer: true, silent: true });
  });
}

function consumeRequestedArticleId() {
  let articleId = "";
  try {
    const url = new URL(window.location.href);
    const fromQuery = (url.searchParams.get("open") || "").trim();
    if (OPEN_ID_RE.test(fromQuery)) {
      articleId = fromQuery.toLowerCase();
      url.searchParams.delete("open");
      window.history.replaceState(null, "", url.pathname + url.search + url.hash);
    } else if (OPEN_HASH_RE.test(url.hash)) {
      articleId = url.hash.slice(6).toLowerCase();
      window.history.replaceState(null, "", url.pathname + url.search);
    }
  } catch {}
  if (!articleId) {
    const startParam = String(tg?.initDataUnsafe?.start_param || "").trim();
    const match = OPEN_START_PARAM_RE.exec(startParam);
    if (match) articleId = match[1].toLowerCase();
  }
  return articleId;
}

async function copyToClipboard(text, okMsg = "Скопировано") {
  try { await navigator.clipboard.writeText(text); showToast(okMsg); }
  catch { showToast("Не удалось скопировать", true); }
}

const haptic = (type = "light") => { try { tg?.HapticFeedback?.impactOccurred?.(type); } catch {} };
const setStatus = (t) => { els.saveStatus.textContent = t; };
const activeTz = () => state.userSettings?.timezone || "UTC";
const countPlain = (html) => String(html ?? "").replace(/<br\s*\/?>/gi, "\n").replace(/<[^>]+>/g, "").length;
const isModalOpen = (el) => el && !el.classList.contains("hidden");
const isTeamAuthor = (article = state.activeArticle) => Boolean(article?.team_id && article?.my_role === "author");
const canReviewOrShare = (article = state.activeArticle) => !article?.team_id || article?.my_role === "owner" || article?.my_role === "editor";

function fmtDate(iso) {
  if (!iso) return "";
  try { return new Date(iso).toLocaleString("ru-RU", { timeZone: activeTz(), day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" }); }
  catch { return new Date(iso).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" }); }
}
function dateKeyInTz(iso, timeZone = activeTz()) {
  try {
    const parts = new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(new Date(iso));
    const m = Object.fromEntries(parts.map((p) => [p.type, p.value]));
    return `${m.year}-${m.month}-${m.day}`;
  } catch { return new Date(iso).toISOString().slice(0, 10); }
}
function zonedLocalToUtcIso(localStr, timeZone) {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(localStr || "");
  if (!m) return null;
  const guess = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5]));
  try {
    const parts = Object.fromEntries(new Intl.DateTimeFormat("en-CA", { timeZone, hour12: false, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }).formatToParts(new Date(guess)).map((p) => [p.type, p.value]));
    const hr = parts.hour === "24" ? 0 : Number(parts.hour);
    const asUtc = Date.UTC(Number(parts.year), Number(parts.month) - 1, Number(parts.day), hr, Number(parts.minute));
    return new Date(guess - (asUtc - guess)).toISOString();
  } catch { return new Date(localStr).toISOString(); }
}

function showToast(message, isError = false) {
  els.toast.textContent = message;
  els.toast.classList.toggle("error", isError);
  els.toast.classList.remove("hidden");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => els.toast.classList.add("hidden"), TOAST_MS);
}

function syncBodyModalState() {
  const anyOpen = isFaqModalOpen() || [
    els.teamsModal, els.commentsModal, els.shareModal,
    els.analyticsModal, els.addBlockModal, els.calendarModal,
    els.settingsModal, els.importModal, els.revisionsModal,
    els.coverModal, els.templatesModal, els.snippetEditModal,
  ].some(isModalOpen);
  document.body.classList.toggle("modal-open", anyOpen);
}
function syncSegmented(groupEl, attr, val) {
  groupEl.querySelectorAll(".segmented__btn").forEach((btn) => {
    const active = btn.dataset[attr] === val;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
}
function applySafeAreas() {
  if (!tg) return;
  document.documentElement.style.setProperty("--tg-content-safe-area-inset-top", `${tg.contentSafeAreaInset?.top || 0}px`);
  document.documentElement.style.setProperty("--tg-safe-area-inset-bottom", `${tg.safeAreaInset?.bottom || 0}px`);
}
function requestDesktopFullscreen() {
  if (!tg || !DESKTOP_PLATFORMS.has(String(tg.platform || "").toLowerCase())) return;
  if (tg.isFullscreen || typeof tg.requestFullscreen !== "function") return;
  if (typeof tg.isVersionAtLeast === "function" && !tg.isVersionAtLeast("8.0")) return;
  try { tg.requestFullscreen(); } catch {}
}

function countArticleChars(article) {
  if (!article) return 0;
  let total = 0;
  for (const b of article.blocks || []) {
    for (const k of ["text", "summary", "credit", "caption", "question", "label"]) if (typeof b[k] === "string") total += countPlain(b[k]);
    if (typeof b.code === "string") total += b.code.length;
    if (typeof b.expression === "string") total += b.expression.length;
    if (Array.isArray(b.items)) for (const it of b.items) total += countPlain(typeof it === "string" ? it : it?.text || "");
    if (Array.isArray(b.rows)) for (const r of b.rows) if (Array.isArray(r)) for (const c of r) total += countPlain(c);
    if (Array.isArray(b.options)) for (const o of b.options) total += countPlain(typeof o === "string" ? o : o?.text || "");
  }
  return total;
}

function updateUsagePill(exactChars = null) {
  if (!state.activeArticle) { els.usageBarFill.style.width = "0%"; els.usageBarFill.classList.remove("warn", "danger"); return; }
  const val = exactChars !== null ? exactChars : countArticleChars(state.activeArticle);
  const max = state.limits.max_chars;
  const pct = Math.min(100, Math.round((val / max) * 1000) / 10);
  const warn = val > max * 0.8 && val <= max;
  const danger = val > max;
  els.usagePill.textContent = `${val.toLocaleString("ru-RU")} / ${max.toLocaleString("ru-RU")}`;
  els.usagePill.classList.toggle("warn", warn);
  els.usagePill.classList.toggle("danger", danger);
  els.usageBarFill.style.width = `${pct}%`;
  els.usageBarFill.classList.toggle("warn", warn);
  els.usageBarFill.classList.toggle("danger", danger);
}

const getEditablePubs = () => (state.activeArticle?.publications || []).filter((p) => p.status === "active" && p.delivery_mode === "direct");

function syncHeaderControls() {
  const isOpen = state.activeTab !== "articles" && Boolean(state.activeArticle);
  const showMobileBar = state.activeTab === "editor" && Boolean(state.activeArticle);
  [els.tabs, els.btnSaveNow, els.usagePill, els.usageRail, els.saveStatus, els.btnUndo, els.btnRedo, els.btnOpenComments, els.btnOpenAnalytics, els.btnOpenRevisions].forEach((el) => el.classList.toggle("hidden", !isOpen));
  els.btnOpenShare.classList.toggle("hidden", !isOpen || !canReviewOrShare());
  if (isOpen) {
    const openCnt = Number(state.activeArticle?.comments_open_count || 0);
    els.btnOpenComments.textContent = openCnt > 0 ? `Комментарии (${openCnt})` : "Комментарии";
  }
  els.mobileAddBlockBar.classList.toggle("hidden", !showMobileBar);
  els.app.classList.toggle("has-mobile-add-bar", showMobileBar);
  const pubs = isOpen && !isTeamAuthor() ? getEditablePubs() : [];
  els.btnHeaderUpdatePost.classList.toggle("hidden", pubs.length === 0);
  els.btnHeaderUpdatePost.textContent = pubs.length > 1 ? "Обновить посты" : "Обновить пост";
}

function syncBackButton() { if (tg?.BackButton) { if (state.activeArticle || isFaqModalOpen()) tg.BackButton.show(); else tg.BackButton.hide(); } }

function switchView(viewName) {
  state.activeTab = viewName;
  syncHeaderControls();
  if (viewName !== "editor") { closeEmojiPicker(); closeAddBlockModal(); }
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

/* --- Ревью-панель в шапке редактора (Трек 3, Pro) --- */
function renderReviewBar() {
  const a = state.activeArticle;
  if (!a) return;
  els.articleTeamSelect.innerHTML = "";
  const personalOpt = document.createElement("option");
  personalOpt.value = ""; personalOpt.textContent = "Личная статья";
  els.articleTeamSelect.appendChild(personalOpt);
  for (const t of state.teams) {
    const o = document.createElement("option"); o.value = t.id;
    o.textContent = `${t.title} (${ROLE_LABELS[t.my_role] || t.my_role})`;
    els.articleTeamSelect.appendChild(o);
  }
  els.articleTeamSelect.value = a.team_id || "";
  const canMoveTeam = a.user_id === state.user?.id || a.my_role === "owner";
  els.articleTeamSelect.disabled = !canMoveTeam;

  const status = a.review_status || "draft";
  els.articleReviewBadge.className = `review-badge review-badge--${status}`;
  els.articleReviewBadge.textContent = REVIEW_LABELS[status] || status;

  els.articleReviewActions.innerHTML = "";
  if (!a.team_id) return;

  if (status !== "in_review") {
    els.articleReviewActions.appendChild(makeBtn("На проверку", "btn btn--secondary btn--sm", async () => {
      if (!(await saveActiveArticle({ silent: true }))) return;
      const note = prompt("Комментарий для редактора (необязательно):", "");
      if (note === null) return;
      try {
        const res = await api.submitReview(a.id, { note: note.trim() });
        mergeArticleMetadata(res.article); renderReviewBar(); showToast("Отправлено на проверку");
      } catch (e) { showToast(e.message, true); }
    }));
  }

  if (canReviewOrShare(a)) {
    if (status !== "approved") {
      els.articleReviewActions.appendChild(makeBtn("Одобрить", "btn btn--primary btn--sm", async () => {
        if (!(await saveActiveArticle({ silent: true }))) return;
        try {
          const res = await api.approveReview(a.id);
          mergeArticleMetadata(res.article); renderReviewBar(); showToast("Статья одобрена");
        } catch (e) { showToast(e.message, true); }
      }));
    }
    if (status === "in_review" || status === "approved") {
      els.articleReviewActions.appendChild(makeBtn("На доработку", "btn btn--danger btn--sm", async () => {
        const comment = prompt("Что нужно поправить? (необязательно)", "");
        if (comment === null) return;
        try {
          const res = await api.requestReviewChanges(a.id, comment.trim());
          mergeArticleMetadata(res.article); renderReviewBar(); showToast("Возвращено на доработку");
        } catch (e) { showToast(e.message, true); }
      }));
    }
  }
}

/* --- Команды и роли --- */
async function openTeamsModal() {
  closeEmojiPicker();
  els.teamsModal.classList.remove("hidden");
  syncBodyModalState();
  await loadTeamsList();
}
function closeTeamsModal() { els.teamsModal.classList.add("hidden"); syncBodyModalState(); }

async function loadTeamsList() {
  try {
    state.teams = (await api.listTeams()).items || [];
    if (state.activeArticle) renderReviewBar();
  } catch (e) { showToast(e.message, true); }
  els.teamsList.innerHTML = "";
  if (!state.teams.length) {
    const p = document.createElement("p"); p.className = "section-hint"; p.style.padding = "12px 0";
    p.textContent = "Команд пока нет. Создайте первую выше.";
    els.teamsList.appendChild(p);
    els.teamDetailPanel.classList.add("hidden");
    return;
  }
  if (!state.teams.some((t) => t.id === state.activeTeamId)) state.activeTeamId = state.teams[0].id;
  for (const t of state.teams) {
    const btn = document.createElement("button"); btn.type = "button";
    btn.className = `team-item${t.id === state.activeTeamId ? " active" : ""}`;
    const title = document.createElement("span"); title.className = "team-item__title"; title.textContent = t.title;
    const meta = document.createElement("span"); meta.className = "team-item__meta";
    meta.textContent = `${ROLE_LABELS[t.my_role] || t.my_role} · Участников: ${t.members_count}`;
    btn.append(title, meta);
    btn.addEventListener("click", () => { state.activeTeamId = t.id; loadTeamsList(); });
    els.teamsList.appendChild(btn);
  }
  await loadTeamDetail(state.activeTeamId);
}

async function loadTeamDetail(teamId) {
  if (!teamId) { els.teamDetailPanel.classList.add("hidden"); return; }
  try {
    const { team } = await api.getTeam(teamId);
    state.activeTeamDetail = team;
    els.teamDetailPanel.classList.remove("hidden");
    els.teamDetailTitle.textContent = team.title;
    els.teamDetailRole.textContent = `Ваша роль: ${ROLE_LABELS[team.my_role] || team.my_role}`;
    const isOwner = team.my_role === "owner";
    els.btnDeleteTeam.classList.toggle("hidden", !isOwner);
    els.teamInvitePanel.classList.toggle("hidden", !isOwner);

    els.teamMembersList.innerHTML = "";
    for (const m of team.members || []) {
      const row = document.createElement("div"); row.className = "list-row";
      const main = document.createElement("div"); main.className = "list-row__main";
      const title = document.createElement("span"); title.className = "list-row__title";
      title.textContent = m.first_name || (m.username ? `@${m.username}` : `ID ${m.user_id}`);
      const meta = document.createElement("span"); meta.className = "list-row__meta";
      meta.textContent = `${ROLE_LABELS[m.role] || m.role}${m.username ? ` · @${m.username}` : ""} · ID ${m.user_id}`;
      main.append(title, meta);

      const acts = document.createElement("div"); acts.className = "list-row__actions";
      if (isOwner && m.role !== "owner") {
        const sel = makeSelect([{ value: "author", label: "Автор" }, { value: "editor", label: "Редактор" }], m.role, async (nextRole) => {
          try { await api.updateTeamMemberRole(team.id, m.user_id, nextRole); showToast("Роль обновлена"); await loadTeamDetail(team.id); }
          catch (e) { showToast(e.message, true); await loadTeamDetail(team.id); }
        });
        sel.style.width = "auto"; sel.style.padding = "5px 8px"; sel.style.fontSize = "13px";
        acts.appendChild(sel);
        acts.appendChild(makeBtn("Убрать", "btn btn--danger btn--sm", async () => {
          if (!confirm(`Удалить ${title.textContent} из команды?`)) return;
          try { await api.removeTeamMember(team.id, m.user_id); showToast("Удалён"); await loadTeamsList(); }
          catch (e) { showToast(e.message, true); }
        }));
      } else if (!isOwner && m.user_id === state.user?.id) {
        acts.appendChild(makeBtn("Выйти", "btn btn--danger btn--sm", async () => {
          if (!confirm(`Покинуть команду «${team.title}»?`)) return;
          try { await api.removeTeamMember(team.id, m.user_id); state.activeTeamId = ""; showToast("Вы покинули команду"); await loadTeamsList(); reloadArticlesList(); }
          catch (e) { showToast(e.message, true); }
        }));
      }
      row.append(main, acts);
      els.teamMembersList.appendChild(row);
    }

    if (isOwner) {
      els.teamInvitesList.innerHTML = "";
      const invites = team.invites || [];
      if (!invites.length) {
        const p = document.createElement("p"); p.className = "section-hint"; p.style.margin = "8px 0 0";
        p.textContent = "Активных ссылок-приглашений нет.";
        els.teamInvitesList.appendChild(p);
      } else {
        for (const inv of invites) {
          const row = document.createElement("div"); row.className = "list-row";
          const main = document.createElement("div"); main.className = "list-row__main";
          const t = document.createElement("span"); t.className = "list-row__title";
          t.textContent = `Роль: ${ROLE_LABELS[inv.role] || inv.role} · до ${fmtDate(inv.expires_at)}`;
          const u = document.createElement("span"); u.className = "share-row__url"; u.textContent = inv.url || inv.token;
          main.append(t, u);
          const acts = document.createElement("div"); acts.className = "list-row__actions";
          if (inv.url) acts.appendChild(makeBtn("Копировать", "btn btn--secondary btn--sm", () => copyToClipboard(inv.url, "Ссылка скопирована")));
          acts.appendChild(makeBtn("Отозвать", "btn btn--danger btn--sm", async () => {
            try { await api.revokeTeamInvite(inv.token); showToast("Отозвано"); await loadTeamDetail(team.id); }
            catch (e) { showToast(e.message, true); }
          }));
          row.append(main, acts);
          els.teamInvitesList.appendChild(row);
        }
      }
      els.teamBotinviteHint.textContent = team.bot_invite_url
        ? `Чтобы дать коллегам право получать уведомления от бота вручную (Bot API 10.5): ${team.bot_invite_url}`
        : "";
    }
  } catch (e) { showToast(e.message, true); }
}

/* --- Комментарии к блокам --- */
function syncCommentBlockSelect(selectedIndex = -1) {
  els.commentBlockSelect.innerHTML = "";
  const gen = document.createElement("option"); gen.value = "-1"; gen.textContent = "Общий комментарий к статье";
  els.commentBlockSelect.appendChild(gen);
  const blocks = state.activeArticle?.blocks || [];
  blocks.forEach((b, idx) => {
    const o = document.createElement("option"); o.value = String(idx);
    o.textContent = `Блок #${idx + 1} · ${getBlockTitle(b)}`;
    els.commentBlockSelect.appendChild(o);
  });
  els.commentBlockSelect.value = String(selectedIndex >= -1 && selectedIndex < blocks.length ? selectedIndex : -1);
}

async function openCommentsModal(blockIndex = -1) {
  if (!state.activeArticle) return;
  closeEmojiPicker();
  syncCommentBlockSelect(blockIndex);
  els.commentsModal.classList.remove("hidden");
  syncBodyModalState();
  await loadAndRenderComments();
}
function closeCommentsModal() { els.commentsModal.classList.add("hidden"); syncBodyModalState(); }

async function loadAndRenderComments() {
  if (!state.activeArticle) return;
  try {
    state.activeComments = (await api.listComments(state.activeArticle.id)).items || [];
    state.activeArticle.comments_open_count = state.activeComments.filter((c) => !c.is_resolved).length;
    syncHeaderControls();
  } catch (e) { showToast(e.message, true); }

  els.commentsList.innerHTML = "";
  if (!state.activeComments.length) {
    const p = document.createElement("p"); p.className = "section-hint"; p.style.padding = "10px 0"; p.style.marginBottom = "0";
    p.textContent = "Комментариев пока нет.";
    els.commentsList.appendChild(p);
    return;
  }

  for (const c of state.activeComments) {
    const row = document.createElement("div");
    row.className = `comment-row${c.is_resolved ? " is-resolved" : ""}${c.is_client ? " comment-row--client" : ""}`;
    const head = document.createElement("div"); head.className = "comment-row__head";
    const meta = document.createElement("span"); meta.className = "comment-row__meta";
    const scope = c.block_index >= 0 ? `Блок #${c.block_index + 1}` : "Общий";
    meta.textContent = `${c.author_name} · ${scope} · ${fmtDate(c.created_at)}${c.is_resolved ? " · Решено" : ""}`;

    const acts = document.createElement("div"); acts.className = "list-row__actions";
    const canManage = c.author_user_id === state.user?.id || canReviewOrShare();
    if (canManage) {
      acts.appendChild(makeBtn(c.is_resolved ? "Открыть" : "Решено", "btn btn--ghost btn--sm", async () => {
        try { await api.toggleCommentResolved(c.id); await loadAndRenderComments(); }
        catch (e) { showToast(e.message, true); }
      }));
      acts.appendChild(makeBtn("✕", "icon-btn icon-btn--danger", async () => {
        try { await api.deleteComment(c.id); await loadAndRenderComments(); }
        catch (e) { showToast(e.message, true); }
      }));
    }
    head.append(meta, acts);
    const body = document.createElement("div"); body.className = "comment-row__text"; body.textContent = c.text;
    row.append(head, body);
    els.commentsList.appendChild(row);
  }
}

/* --- Внешнее согласование (Share Links) --- */
async function openShareModal() {
  if (!state.activeArticle) return;
  closeEmojiPicker();
  els.shareModal.classList.remove("hidden");
  syncBodyModalState();
  await loadAndRenderShares();
}
function closeShareModal() { els.shareModal.classList.add("hidden"); syncBodyModalState(); }

async function loadAndRenderShares() {
  if (!state.activeArticle) return;
  try { state.activeShares = (await api.listShares(state.activeArticle.id)).items || []; }
  catch (e) { showToast(e.message, true); }

  els.sharesList.innerHTML = "";
  if (!state.activeShares.length) {
    const p = document.createElement("p"); p.className = "section-hint"; p.style.padding = "10px 0"; p.style.marginBottom = "0";
    p.textContent = "Активных ссылок согласования нет.";
    els.sharesList.appendChild(p);
    return;
  }
  for (const s of state.activeShares) {
    const row = document.createElement("div"); row.className = "list-row";
    const main = document.createElement("div"); main.className = "list-row__main";
    const t = document.createElement("span"); t.className = "list-row__title";
    t.textContent = s.approved_at ? `✓ Согласовано (${s.approved_by_name || "Клиент"}) · до ${fmtDate(s.expires_at)}` : `Действует до ${fmtDate(s.expires_at)}`;
    const u = document.createElement("span"); u.className = "share-row__url"; u.textContent = s.url;
    main.append(t, u);
    const acts = document.createElement("div"); acts.className = "list-row__actions";
    acts.append(
      makeBtn("Копировать", "btn btn--secondary btn--sm", () => copyToClipboard(s.url, "Ссылка скопирована")),
      makeBtn("Отозвать", "btn btn--danger btn--sm", async () => {
        try { await api.revokeShare(s.token); showToast("Ссылка отозвана"); await loadAndRenderShares(); }
        catch (e) { showToast(e.message, true); }
      })
    );
    row.append(main, acts);
    els.sharesList.appendChild(row);
  }
}

/* --- Аналитика статьи --- */
async function openAnalyticsModal() {
  if (!state.activeArticle) return;
  closeEmojiPicker();
  els.analyticsModal.classList.remove("hidden");
  syncBodyModalState();
  await loadAndRenderAnalytics();
}
function closeAnalyticsModal() { els.analyticsModal.classList.add("hidden"); syncBodyModalState(); }

async function loadAndRenderAnalytics() {
  if (!state.activeArticle) return;
  els.analyticsSummary.innerHTML = "";
  els.analyticsWidgets.innerHTML = "";
  try {
    const { analytics } = await api.getArticleAnalytics(state.activeArticle.id);
    [
      ["Всего кликов", analytics.total_clicks],
      ["Уникальных читателей", analytics.unique_readers],
      ["Сохранено в закладки", analytics.bookmarks],
    ].forEach(([l, v]) => {
      const box = document.createElement("div"); box.className = "metric-item";
      const ls = document.createElement("span"); ls.className = "metric-item__label"; ls.textContent = l;
      const vs = document.createElement("span"); vs.className = "metric-item__value"; vs.textContent = Number(v || 0).toLocaleString("ru-RU");
      box.append(ls, vs); els.analyticsSummary.appendChild(box);
    });

    if (!analytics.widgets?.length) {
      const p = document.createElement("p"); p.className = "section-hint"; p.style.marginBottom = "0";
      p.textContent = "В статье пока нет интерактивных виджетов («В закладки», «Мини-квиз», «Лид-кнопка») или callback-кнопок.";
      els.analyticsWidgets.appendChild(p);
      return;
    }

    for (const w of analytics.widgets) {
      const card = document.createElement("div"); card.className = "analytics-widget";
      const head = document.createElement("div"); head.className = "analytics-widget__head";
      const t = document.createElement("span"); t.className = "analytics-widget__title";
      t.textContent = `#${w.block_index} · ${WIDGET_KIND_LABELS[w.kind] || w.kind}: ${w.label}`;
      const m = document.createElement("span"); m.className = "analytics-widget__meta";
      m.textContent = `Кликов: ${w.clicks} · Уникальных: ${w.unique_users}`;
      head.append(t, m); card.appendChild(head);

      if (w.kind === "quiz" && Array.isArray(w.options)) {
        for (const opt of w.options) {
          const row = document.createElement("div"); row.className = "analytics-option";
          const lblRow = document.createElement("div"); lblRow.className = "analytics-option__row";
          const oText = document.createElement("span"); oText.textContent = opt.text;
          const oVal = document.createElement("span"); oVal.textContent = `${opt.percent}% (${opt.votes})`;
          lblRow.append(oText, oVal);
          const bar = document.createElement("div"); bar.className = "analytics-bar";
          const fill = document.createElement("div"); fill.className = "analytics-bar__fill";
          fill.style.width = `${opt.percent}%`;
          bar.appendChild(fill);
          row.append(lblRow, bar);
          card.appendChild(row);
        }
      }
      els.analyticsWidgets.appendChild(card);
    }
  } catch (e) { showToast(e.message, true); }
}

/* --- Настройки профиля --- */
function addVarRowToDom(key = "", value = "") {
  const row = document.createElement("div"); row.className = "var-row";
  const kInp = document.createElement("input"); kInp.type = "text"; kInp.className = "input"; kInp.placeholder = "имя_переменной"; kInp.value = key;
  const vInp = document.createElement("input"); vInp.type = "text"; vInp.className = "input"; vInp.placeholder = "Значение"; vInp.value = value;
  row.append(kInp, vInp, makeBtn("✕", "icon-btn icon-btn--danger", () => row.remove()));
  els.settingsVarsList.appendChild(row);
}
function openSettingsModal() {
  syncSegmented(els.settingsUiModeGroup, "uiMode", state.uiMode);
  els.settingsTimezoneInput.value = activeTz(); els.settingsVarsList.innerHTML = "";
  const entries = Object.entries(state.userSettings?.variables || {});
  if (entries.length) entries.forEach(([k, v]) => addVarRowToDom(k, v)); else addVarRowToDom("", "");
  els.settingsModal.classList.remove("hidden"); syncBodyModalState();
}
function closeSettingsModal() { els.settingsModal.classList.add("hidden"); syncBodyModalState(); }
async function saveSettings() {
  const tz = els.settingsTimezoneInput.value.trim() || "UTC"; const vars = {};
  for (const row of els.settingsVarsList.querySelectorAll(".var-row")) {
    const inputs = row.querySelectorAll("input"); const k = inputs[0]?.value.trim(); const v = inputs[1]?.value ?? "";
    if (k) vars[k] = v;
  }
  els.btnSaveSettings.disabled = true;
  try {
    const res = await api.updateSettings({ timezone: tz, variables: vars, ui_mode: state.uiMode });
    state.userSettings = res.settings; els.scheduleTzHint.textContent = activeTz();
    closeSettingsModal();
    if (state.activeTab === "preview") refreshPreview();
    if (isModalOpen(els.calendarModal)) loadAndRenderCalendar();
    showToast("Настройки сохранены");
  } catch (e) { showToast(e.message, true); } finally { els.btnSaveSettings.disabled = false; }
}

/* --- Контент-календарь --- */
async function openCalendarModal() { state.calSelectedDay = dateKeyInTz(new Date().toISOString()); els.calendarModal.classList.remove("hidden"); syncBodyModalState(); await loadAndRenderCalendar(); }
function closeCalendarModal() { els.calendarModal.classList.add("hidden"); syncBodyModalState(); }
async function loadAndRenderCalendar() {
  els.calendarTzLabel.textContent = `Часовой пояс: ${activeTz()}`;
  const monthStart = new Date(Date.UTC(state.calYear, state.calMonth, 1, 0, 0, 0));
  const monthEnd = new Date(Date.UTC(state.calYear, state.calMonth + 1, 1, 23, 59, 59));
  const lbl = new Date(Date.UTC(state.calYear, state.calMonth, 15)).toLocaleString("ru-RU", { month: "long", year: "numeric", timeZone: "UTC" });
  els.calendarMonthLabel.textContent = lbl.charAt(0).toUpperCase() + lbl.slice(1);
  try {
    const res = await api.getCalendar(new Date(monthStart.getTime() - 86_400_000).toISOString(), new Date(monthEnd.getTime() + 86_400_000).toISOString());
    state.calData = { scheduled: res.scheduled || [], published: res.published || [] };
  } catch (e) { showToast(e.message, true); }
  renderCalendarGrid();
}
function renderCalendarGrid() {
  const byDay = new Map();
  const ensure = (k) => { if (!byDay.has(k)) byDay.set(k, { scheduled: [], published: [] }); return byDay.get(k); };
  for (const s of state.calData.scheduled) ensure(dateKeyInTz(s.scheduled_for)).scheduled.push(s);
  for (const p of state.calData.published) ensure(dateKeyInTz(p.published_at)).published.push(p);
  els.calendarGrid.innerHTML = "";
  for (const wd of WEEKDAYS_RU) { const w = document.createElement("div"); w.className = "cal-weekday"; w.textContent = wd; els.calendarGrid.appendChild(w); }
  const offset = (new Date(Date.UTC(state.calYear, state.calMonth, 1)).getUTCDay() + 6) % 7;
  const days = new Date(Date.UTC(state.calYear, state.calMonth + 1, 0)).getUTCDate();
  const todayKey = dateKeyInTz(new Date().toISOString());
  for (let i = 0; i < offset; i += 1) { const e = document.createElement("div"); e.className = "cal-cell cal-cell--empty"; els.calendarGrid.appendChild(e); }
  for (let d = 1; d <= days; d += 1) {
    const key = `${state.calYear}-${String(state.calMonth + 1).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
    const cell = document.createElement("button"); cell.type = "button";
    cell.className = `cal-cell${key === todayKey ? " is-today" : ""}${key === state.calSelectedDay ? " is-selected" : ""}`;
    const num = document.createElement("span"); num.className = "cal-cell__day"; num.textContent = String(d);
    const badges = document.createElement("div"); badges.className = "cal-cell__badges";
    const info = byDay.get(key);
    if (info?.scheduled.length) { const b = document.createElement("span"); b.className = "cal-dot cal-dot--sch"; b.textContent = `◷${info.scheduled.length}`; badges.appendChild(b); }
    if (info?.published.length) { const b = document.createElement("span"); b.className = "cal-dot"; b.textContent = `✓${info.published.length}`; badges.appendChild(b); }
    cell.append(num, badges); cell.addEventListener("click", () => { state.calSelectedDay = key; renderCalendarGrid(); });
    els.calendarGrid.appendChild(cell);
  }
  renderCalendarDayPanel(byDay.get(state.calSelectedDay) || { scheduled: [], published: [] });
}
function renderCalendarDayPanel(dayData) {
  els.calendarDayTitle.textContent = state.calSelectedDay ? `События за ${state.calSelectedDay.split("-").reverse().join(".")}` : "Выберите день";
  els.calendarDayItems.innerHTML = "";
  const all = [...dayData.scheduled.map((s) => ({ kind: "scheduled", dt: s.scheduled_for, item: s })), ...dayData.published.map((p) => ({ kind: "published", dt: p.published_at, item: p }))].sort((a, b) => new Date(a.dt) - new Date(b.dt));
  if (!all.length) { const p = document.createElement("p"); p.className = "section-hint"; p.style.paddingTop = "8px"; p.textContent = "На этот день нет запланированных или вышедших постов."; els.calendarDayItems.appendChild(p); return; }
  for (const e of all) {
    const row = document.createElement("div"); row.className = "list-row";
    const main = document.createElement("div"); main.className = "list-row__main";
    const t = document.createElement("span"); t.className = "list-row__title"; t.textContent = e.item.article_title || "Статья";
    const m = document.createElement("span"); m.className = "list-row__meta";
    const timeOnly = fmtDate(e.dt).split(", ")[1] || fmtDate(e.dt);
    m.textContent = e.kind === "scheduled" ? `◷ ${timeOnly} · ${e.item.channel_title || e.item.channel_id} · ${e.item.status}` : `✓ ${timeOnly} · ${e.item.channel_title || e.item.channel_id} (#${e.item.message_id})`;
    main.append(t, m);
    const acts = document.createElement("div"); acts.className = "list-row__actions";
    acts.appendChild(makeBtn("Открыть", "btn btn--secondary btn--sm", async () => { closeCalendarModal(); await openArticle(e.item.article_id); }));
    if (e.kind === "scheduled" && (e.item.status === "pending" || e.item.status === "failed")) {
      acts.appendChild(makeBtn("Отменить", "btn btn--danger btn--sm", async () => { try { await api.cancelScheduled(e.item.id); showToast("Отменено"); await loadAndRenderCalendar(); } catch (err) { showToast(err.message, true); } }));
    }
    row.append(main, acts); els.calendarDayItems.appendChild(row);
  }
}

/* --- Блоки, оффлайн-буфер, Undo/Redo, автосохранение --- */
function openAddBlockModal() { closeEmojiPicker(); els.addBlockModal.classList.remove("hidden"); syncBodyModalState(); }
function closeAddBlockModal() { els.addBlockModal.classList.add("hidden"); syncBodyModalState(); }
function appendNewBlock(type) {
  if (!state.activeArticle) return;
  pushUndoSnapshot(); haptic("light");
  state.activeArticle.blocks.push(createDefaultBlock(type));
  scheduleAutosave(); renderBlocks(); closeAddBlockModal();
  setTimeout(() => els.blocksContainer.lastElementChild?.scrollIntoView({ behavior: "smooth", block: "center" }), 30);
}

const draftKey = (id) => `${DRAFT_PREFIX}${id}`;
function writeOfflineDraft(a) { if (a?.id) try { localStorage.setItem(draftKey(a.id), JSON.stringify({ id: a.id, title: a.title, blocks: a.blocks, settings: a.settings, savedAt: Date.now() })); } catch {} }
function readOfflineDraft(id) { try { const r = localStorage.getItem(draftKey(id)); return r ? JSON.parse(r) : null; } catch { return null; } }
function clearOfflineDraft(id) { if (id) try { localStorage.removeItem(draftKey(id)); } catch {} }
function flushDirtyOnReconnect() { if (state.activeArticle && state.dirty && !state.savePromise) saveActiveArticle({ silent: true }); }

function renderOfflineBanner(d) {
  els.offlineBanner.innerHTML = "";
  if (!d) { els.offlineBanner.classList.add("hidden"); return; }
  const txt = document.createElement("span"); txt.textContent = `Найдены несинхронизированные локальные правки от ${new Date(d.savedAt).toLocaleString("ru-RU")}.`;
  const a = document.createElement("div"); a.className = "actions-row"; a.style.marginTop = "8px";
  a.append(
    makeBtn("Восстановить", "btn btn--primary btn--sm", () => {
      pushUndoSnapshot();
      state.activeArticle.title = d.title; state.activeArticle.blocks = Array.isArray(d.blocks) ? d.blocks : []; state.activeArticle.settings = d.settings || state.activeArticle.settings;
      els.articleTitle.value = state.activeArticle.title; els.settingRtl.checked = Boolean(state.activeArticle.settings.is_rtl); els.settingSkipEntities.checked = Boolean(state.activeArticle.settings.skip_entity_detection);
      renderBlocks(); els.offlineBanner.classList.add("hidden"); scheduleAutosave(); showToast("Восстановлено");
    }),
    makeBtn("Отбросить", "btn btn--ghost btn--sm", () => { clearOfflineDraft(state.activeArticle.id); els.offlineBanner.classList.add("hidden"); })
  );
  els.offlineBanner.append(txt, a); els.offlineBanner.classList.remove("hidden");
}

const cloneSnap = () => (state.activeArticle ? { title: state.activeArticle.title, blocks: JSON.parse(JSON.stringify(state.activeArticle.blocks || [])) } : null);
function updateUndoBtns() { els.btnUndo.disabled = !state.undoStack.length; els.btnRedo.disabled = !state.redoStack.length; }
function pushUndoSnapshot() { const s = cloneSnap(); if (!s) return; state.undoStack.push(s); if (state.undoStack.length > MAX_UNDO) state.undoStack.shift(); state.redoStack = []; updateUndoBtns(); }
function applySnap(s) { if (!state.activeArticle || !s) return; state.activeArticle.title = s.title; state.activeArticle.blocks = JSON.parse(JSON.stringify(s.blocks)); els.articleTitle.value = s.title; renderBlocks(); scheduleAutosave(); updateUndoBtns(); }
function performUndo() { if (state.activeArticle && state.undoStack.length) { state.redoStack.push(cloneSnap()); applySnap(state.undoStack.pop()); showToast("Отменено"); } }
function performRedo() { if (state.activeArticle && state.redoStack.length) { state.undoStack.push(cloneSnap()); applySnap(state.redoStack.pop()); showToast("Возвращено"); } }

function scheduleAutosave() {
  if (!state.activeArticle) return;
  state.editVersion += 1; state.dirty = true; setStatus("Есть изменения");
  writeOfflineDraft(state.activeArticle); updateUsagePill();
  clearTimeout(state.saveTimer); state.saveTimer = setTimeout(() => saveActiveArticle({ silent: true }), AUTOSAVE_MS);
}
function mergeArticleMetadata(article) {
  if (!state.activeArticle || state.activeArticle.id !== article.id) return;
  for (const k of [
    "updated_at", "published_channel_id", "published_message_id", "published_at",
    "publications_count", "scheduled_count", "has_unpublished_changes",
    "team_id", "team_title", "review_status", "assigned_editor_id", "my_role", "comments_open_count",
  ]) {
    if (article[k] !== undefined) state.activeArticle[k] = article[k];
  }
  if (Array.isArray(article.publications)) state.activeArticle.publications = article.publications;
  if (Array.isArray(article.scheduled_posts)) state.activeArticle.scheduled_posts = article.scheduled_posts;
  syncHeaderControls();
}
async function saveActiveArticle({ silent = false, force = false } = {}) {
  if (!state.activeArticle) return true;
  clearTimeout(state.saveTimer);
  if (state.savePromise) { const ok = await state.savePromise; if (!force && state.editVersion <= state.savedVersion) return ok; }
  const loop = async () => {
    let f = force;
    while (state.activeArticle && (f || state.editVersion > state.savedVersion)) {
      const target = state.activeArticle; const ver = state.editVersion; f = false; setStatus("Сохранение");
      try {
        const res = await api.updateArticle(target.id, { title: (target.title || "").trim() || "Без названия", blocks: target.blocks || [], settings: target.settings || { is_rtl: false, skip_entity_detection: false } });
        mergeArticleMetadata(res.article);
        const idx = state.articles.findIndex((a) => a.id === res.article.id);
        if (idx >= 0) state.articles[idx] = res.article;
        state.savedVersion = Math.max(state.savedVersion, ver);
        state.dirty = state.editVersion > state.savedVersion;
        if (!state.dirty) clearOfflineDraft(target.id);
      } catch (e) { state.dirty = true; setStatus("Оффлайн"); writeOfflineDraft(target); showToast(e.message, true); return false; }
    }
    if (!state.dirty) { setStatus("Сохранено"); if (!silent) showToast("Сохранено"); }
    return true;
  };
  state.savePromise = loop();
  try { return await state.savePromise; } finally { state.savePromise = null; }
}

/* --- Список статей --- */
async function reloadArticlesList() {
  try { state.articles = (await api.listArticles({ status: state.articlesFilter, search: state.articlesSearch })).items; renderArticlesList(); }
  catch (e) { showToast(e.message, true); }
}
async function openArticle(id) {
  try {
    const res = await api.getArticle(id);
    state.activeArticle = res.article;
    state.activeArticle.blocks = Array.isArray(res.article.blocks) ? res.article.blocks : [];
    state.activeArticle.settings = res.article.settings || { is_rtl: false, skip_entity_detection: false };
    state.activeArticle.publications = Array.isArray(res.article.publications) ? res.article.publications : [];
    state.activeArticle.scheduled_posts = Array.isArray(res.article.scheduled_posts) ? res.article.scheduled_posts : [];
    state.editVersion = 0; state.savedVersion = 0; state.dirty = false; state.undoStack = []; state.redoStack = []; updateUndoBtns();
    els.articleTitle.value = state.activeArticle.title;
    els.settingRtl.checked = Boolean(state.activeArticle.settings.is_rtl);
    els.settingSkipEntities.checked = Boolean(state.activeArticle.settings.skip_entity_detection);
    setStatus("Сохранено"); renderReviewBar(); renderBlocks(); updateUsagePill(); renderOfflineBanner(readOfflineDraft(id)); switchView("editor");
    return true;
  } catch (e) {
    showToast(e.message, true);
    return false;
  }
}
async function createArticleWithPayload(title, blocks) {
  haptic("medium");
  try { await openArticle((await api.createArticle({ title, blocks, settings: { is_rtl: false, skip_entity_detection: false } })).article.id); }
  catch (e) { showToast(e.message, true); }
}
const createNewArticle = () => createArticleWithPayload("Новая статья", [{ type: "heading", level: 1, text: "Заголовок статьи", anchor: "" }, { type: "paragraph", text: "Выделите фрагмент текста для форматирования." }]);

function renderArticlesList() {
  els.articlesList.innerHTML = "";
  const isTrash = state.articlesFilter === "trash";
  if (!state.articles.length) {
    const empty = document.createElement("div"); empty.className = "empty-state";
    const h = document.createElement("h2"); h.className = "empty-state__title"; h.textContent = isTrash ? "Корзина пуста" : (state.articlesSearch ? "Ничего не найдено" : "Статей пока нет");
    const p = document.createElement("p"); p.className = "empty-state__text"; p.textContent = isTrash ? `Удалённые статьи хранятся ${state.limits.trash_retention_days} дней.` : (state.articlesSearch ? "Попробуйте изменить запрос или фильтр." : "Создайте черновик или импортируйте готовую разметку.");
    empty.append(h, p);
    if (!isTrash && !state.articlesSearch) {
      const a = document.createElement("div"); a.className = "actions-row";
      a.append(
        makeBtn("Создать статью", "btn btn--primary", createNewArticle),
        makeBtn("Импорт", "btn btn--secondary", () => openImportModal("new")),
        makeBtn("Шаблоны", "btn btn--secondary pro-only", () => openTemplatesModal("builtin"))
      );
      empty.appendChild(a);
    }
    els.articlesList.appendChild(empty); return;
  }
  for (const article of state.articles) {
    const row = document.createElement("article"); row.className = "article-row";
    const content = document.createElement("div"); content.className = "article-row__content";
    if (!isTrash) content.addEventListener("click", () => openArticle(article.id));
    const title = document.createElement("div"); title.className = "article-row__title"; title.textContent = article.title;
    const meta = document.createElement("div"); meta.className = "article-row__meta";
    const st = document.createElement("span");
    if (isTrash) { st.className = "article-row__status"; st.textContent = `В корзине (${fmtDate(article.deleted_at)})`; }
    else if (article.has_unpublished_changes) { st.className = "article-row__status article-row__status--dirty"; st.textContent = "Есть неопубликованные правки"; }
    else if (article.publications_count > 0 || article.published_message_id) { st.className = "article-row__status article-row__status--published"; st.textContent = article.publications_count > 1 ? `Опубликовано (${article.publications_count})` : "Опубликовано"; }
    else { st.className = "article-row__status"; st.textContent = isProMode() ? (REVIEW_LABELS[article.review_status] || "Черновик") : "Черновик"; }
    meta.appendChild(st);
    if (article.team_title) { const tm = document.createElement("span"); tm.className = "pro-only"; tm.textContent = `Команда: ${article.team_title}`; meta.appendChild(tm); }
    if (article.comments_open_count > 0) { const cm = document.createElement("span"); cm.className = "pro-only"; cm.textContent = `Правки: ${article.comments_open_count}`; meta.appendChild(cm); }
    if (!isTrash && article.scheduled_count > 0) { const s = document.createElement("span"); s.textContent = `Запланировано: ${article.scheduled_count}`; meta.appendChild(s); }
    const bc = document.createElement("span"); bc.textContent = `Блоков: ${(article.blocks || []).length}`;
    const cc = document.createElement("span"); cc.textContent = `${countArticleChars(article).toLocaleString("ru-RU")} / ${state.limits.max_chars.toLocaleString("ru-RU")}`;
    const dt = document.createElement("span"); dt.textContent = fmtDate(article.updated_at);
    meta.append(bc, cc, dt); content.append(title, meta);
    const acts = document.createElement("div"); acts.className = "article-row__actions";
    if (isTrash) {
      acts.append(
        makeBtn("Восстановить", "btn btn--primary btn--sm", async () => { try { await api.restoreArticle(article.id); showToast("Восстановлено"); reloadArticlesList(); } catch (e) { showToast(e.message, true); } }),
        makeBtn("Удалить навсегда", "btn btn--danger btn--sm", async () => { if (!confirm(`Удалить «${article.title}» навсегда?`)) return; try { await api.deleteArticlePermanent(article.id); clearOfflineDraft(article.id); showToast("Удалено навсегда"); reloadArticlesList(); } catch (e) { showToast(e.message, true); } })
      );
    } else {
      acts.append(
        makeBtn("Открыть", "btn btn--secondary btn--sm", () => openArticle(article.id)),
        makeBtn("Дублировать", "btn btn--ghost btn--sm", async () => { try { await api.duplicateArticle(article.id); showToast("Дублировано"); reloadArticlesList(); } catch (e) { showToast(e.message, true); } }),
        makeBtn("В корзину", "btn btn--danger btn--sm", async () => { try { await api.deleteArticle(article.id); showToast(`В корзине (${state.limits.trash_retention_days} дн.)`); reloadArticlesList(); } catch (e) { showToast(e.message, true); } })
      );
    }
    row.append(content, acts); els.articlesList.appendChild(row);
  }
}

/* --- Обложки, оглавление, шаблоны/сниппеты, версии, импорт --- */
function initCoverSelects() {
  els.coverTemplateSelect.innerHTML = "";
  for (const t of COVER_TEMPLATES) { const o = document.createElement("option"); o.value = t.id; o.textContent = t.label; els.coverTemplateSelect.appendChild(o); }
  els.coverSizeSelect.innerHTML = "";
  for (const s of COVER_SIZES) { const o = document.createElement("option"); o.value = s.id; o.textContent = s.label; els.coverSizeSelect.appendChild(o); }
}
function redrawCover() {
  const tpl = els.coverTemplateSelect.value || "monochrome-light";
  const bMode = els.coverBrandMode.value || "articler";
  const blurPx = Number(els.coverBlurRange.value || 0);
  els.coverPhotoWrap.classList.toggle("hidden", tpl !== "photo-overlay");
  els.coverBrandTextWrap.classList.toggle("hidden", bMode !== "custom");
  els.coverBlurValue.textContent = `${blurPx} px`;
  renderCoverCanvas(els.coverCanvas, {
    template: tpl, sizeId: els.coverSizeSelect.value || "1280x720",
    title: els.coverTitleInput.value.trim() || "Заголовок статьи",
    rubric: els.coverRubricInput.value, meta: els.coverMetaInput.value,
    brandMode: bMode, brandText: els.coverBrandText.value, blurPx, photoImg: state.coverPhotoImg,
  });
}
function openCoverModal() {
  closeEmojiPicker(); els.coverTitleInput.value = state.activeArticle?.title || "Заголовок статьи";
  if (!els.coverMetaInput.value) els.coverMetaInput.value = new Date().toLocaleDateString("ru-RU", { month: "long", year: "numeric" });
  if (!els.coverBrandText.value && state.channels[0]) els.coverBrandText.value = state.channels[0].title;
  els.coverModal.classList.remove("hidden"); syncBodyModalState(); redrawCover();
}
function closeCoverModal() { els.coverModal.classList.add("hidden"); syncBodyModalState(); }

function handleBuildToc() {
  if (!state.activeArticle) return;
  const { blocks, count } = buildOrUpdateTableOfContents(state.activeArticle.blocks || []);
  if (!count) { showToast("Добавьте хотя бы один заголовок H2 или H3", true); return; }
  pushUndoSnapshot(); state.activeArticle.blocks = blocks; scheduleAutosave(); renderBlocks(); haptic("medium"); showToast(`Оглавление обновлено (${count})`);
}

async function openTemplatesModal(tab = null) {
  closeEmojiPicker(); if (tab) state.templatesTab = tab;
  els.templatesSaveBar.classList.toggle("hidden", !state.activeArticle);
  syncSegmented(els.templatesTabGroup, "libTab", state.templatesTab);
  els.templatesModal.classList.remove("hidden"); syncBodyModalState();
  try { state.snippets = (await api.listSnippets()).items || []; } catch (e) { showToast(e.message, true); }
  renderTemplatesList();
}
function closeTemplatesModal() { els.templatesModal.classList.add("hidden"); syncBodyModalState(); }

function renderTemplatesList() {
  const box = els.templatesListContainer; box.innerHTML = "";
  if (state.templatesTab === "builtin") {
    for (const tpl of BUILTIN_TEMPLATES) {
      const card = document.createElement("div"); card.className = "template-card";
      const h = document.createElement("h3"); h.className = "template-card__title"; h.textContent = tpl.title;
      const d = document.createElement("p"); d.className = "template-card__desc"; d.textContent = tpl.description;
      const m = document.createElement("span"); m.className = "template-card__meta"; m.textContent = `Блоков: ${tpl.blocks.length}`;
      const a = document.createElement("div"); a.className = "template-card__actions";
      a.appendChild(makeBtn("Создать статью", "btn btn--primary btn--sm", () => { closeTemplatesModal(); createArticleWithPayload(tpl.title, JSON.parse(JSON.stringify(tpl.blocks))); }));
      if (state.activeArticle) a.appendChild(makeBtn("Добавить в текущую", "btn btn--secondary btn--sm", () => { pushUndoSnapshot(); state.activeArticle.blocks.push(...JSON.parse(JSON.stringify(tpl.blocks))); scheduleAutosave(); renderBlocks(); closeTemplatesModal(); switchView("editor"); showToast("Шаблон добавлен"); }));
      card.append(h, d, m, a); box.appendChild(card);
    }
    return;
  }
  const kind = state.templatesTab === "templates" ? "template" : "snippet";
  const items = state.snippets.filter((s) => s.kind === kind);
  if (!items.length) {
    const p = document.createElement("p"); p.className = "section-hint"; p.style.gridColumn = "1 / -1";
    p.textContent = kind === "template" ? "Личных шаблонов пока нет." : "Сниппетов пока нет. Нажмите ⊞ на любом блоке, чтобы сохранить его.";
    box.appendChild(p); return;
  }
  for (const item of items) {
    const card = document.createElement("div"); card.className = "template-card";
    const h = document.createElement("h3"); h.className = "template-card__title"; h.textContent = item.title;
    const d = document.createElement("p"); d.className = "template-card__desc"; d.textContent = item.description || "Без описания";
    const m = document.createElement("span"); m.className = "template-card__meta"; m.textContent = `Блоков: ${item.blocks_count} · ${fmtDate(item.updated_at)}`;
    const a = document.createElement("div"); a.className = "template-card__actions";
    if (kind === "template") a.appendChild(makeBtn("Создать статью", "btn btn--primary btn--sm", async () => { try { const r = await api.createArticleFromSnippet(item.id); closeTemplatesModal(); await openArticle(r.article.id); showToast("Создано из шаблона"); } catch (e) { showToast(e.message, true); } }));
    else if (state.activeArticle) a.appendChild(makeBtn("Вставить", "btn btn--primary btn--sm", () => { pushUndoSnapshot(); state.activeArticle.blocks.push(...item.blocks.map((b) => ({ ...JSON.parse(JSON.stringify(b)), snippet_id: item.id }))); scheduleAutosave(); renderBlocks(); closeTemplatesModal(); switchView("editor"); showToast("Сниппет вставлен"); }));
    if (kind === "snippet") a.appendChild(makeBtn("Изменить", "btn btn--secondary btn--sm", () => openSnippetEditModal(item)));
    a.appendChild(makeBtn("Удалить", "btn btn--danger btn--sm", async () => { if (!confirm(`Удалить «${item.title}»?`)) return; try { await api.deleteSnippet(item.id); state.snippets = state.snippets.filter((x) => x.id !== item.id); renderTemplatesList(); showToast("Удалено"); } catch (e) { showToast(e.message, true); } }));
    card.append(h, d, m, a); box.appendChild(card);
  }
}

function openSnippetEditModal(item) {
  state.editingSnippet = item; els.snippetEditTitle.value = item.title; els.snippetEditDesc.value = item.description || ""; els.snippetEditPropagate.checked = true;
  const first = item.blocks?.[0]; const ok = item.blocks?.length === 1 && first && typeof first.text === "string";
  els.snippetEditTextWrap.classList.toggle("hidden", !ok); els.snippetEditNote.classList.toggle("hidden", ok);
  if (ok) els.snippetEditText.value = first.text; else els.snippetEditNote.textContent = "Сложный блок: можно обновить название/описание и разослать текущие блоки во все статьи и шаблоны.";
  els.snippetEditModal.classList.remove("hidden"); syncBodyModalState();
}
function closeSnippetEditModal() { state.editingSnippet = null; els.snippetEditModal.classList.add("hidden"); syncBodyModalState(); }

async function saveSnippetFromBlock(block) {
  const title = prompt("Название сниппета:", `${getBlockTitle(block)} — сниппет`);
  if (!title || !title.trim()) return;
  try {
    const res = await api.createSnippet({ kind: "snippet", title: title.trim(), description: `Из блока «${getBlockTitle(block)}»`, blocks: [JSON.parse(JSON.stringify(block))] });
    block.snippet_id = res.item.id; scheduleAutosave(); state.snippets.unshift(res.item); showToast("Сниппет сохранён");
  } catch (e) { showToast(e.message, true); }
}

async function openRevisionsModal() {
  if (!state.activeArticle) return;
  closeEmojiPicker(); els.revisionsModal.classList.remove("hidden"); syncBodyModalState(); els.revisionsList.innerHTML = "";
  try {
    const res = await api.listRevisions(state.activeArticle.id);
    if (!res.items.length) { const p = document.createElement("p"); p.className = "section-hint"; p.style.padding = "12px 0"; p.textContent = "Снимков пока нет."; els.revisionsList.appendChild(p); return; }
    for (const rev of res.items) {
      const row = document.createElement("div"); row.className = "list-row";
      const main = document.createElement("div"); main.className = "list-row__main";
      const t = document.createElement("span"); t.className = "list-row__title"; t.textContent = rev.title;
      const m = document.createElement("span"); m.className = "list-row__meta"; m.textContent = `${REV_REASONS[rev.reason] || rev.reason} · Блоков: ${rev.blocks_count} · ${fmtDate(rev.created_at)}`;
      main.append(t, m);
      row.append(main, makeBtn("Восстановить", "btn btn--secondary btn--sm", async () => {
        if (!confirm("Восстановить эту версию?")) return;
        try {
          const r = await api.restoreRevision(state.activeArticle.id, rev.id);
          closeRevisionsModal(); state.activeArticle = r.article; state.editVersion = 0; state.savedVersion = 0; state.dirty = false;
          clearOfflineDraft(state.activeArticle.id); els.articleTitle.value = state.activeArticle.title; renderReviewBar(); renderBlocks(); updateUsagePill(); showToast("Версия восстановлена");
        } catch (e) { showToast(e.message, true); }
      }));
      els.revisionsList.appendChild(row);
    }
  } catch (e) { showToast(e.message, true); }
}
function closeRevisionsModal() { els.revisionsModal.classList.add("hidden"); syncBodyModalState(); }

function openImportModal(target = "new") {
  closeEmojiPicker(); state.importTarget = target === "current" && state.activeArticle ? "current" : "new";
  state.importFormat = "auto"; state.importMode = "append"; const cur = state.importTarget === "current";
  els.importModalTitle.textContent = cur ? "Импорт в текущую статью" : "Импорт новой статьи";
  els.importModeGroupWrap.classList.toggle("hidden", !cur); els.importTitleWrap.classList.toggle("hidden", cur);
  els.importTitleInput.value = ""; els.importTextarea.value = ""; els.importError.classList.add("hidden");
  syncSegmented(els.importFormatGroup, "format", "auto"); syncSegmented(els.importModeGroup, "mode", "append");
  els.importModal.classList.remove("hidden"); syncBodyModalState(); setTimeout(() => els.importTextarea.focus(), 40);
}
function closeImportModal() { els.importModal.classList.add("hidden"); syncBodyModalState(); }

async function submitImport() {
  const raw = els.importTextarea.value.trim();
  if (!raw) { els.importError.textContent = "Вставьте текст с разметкой или выберите файл."; els.importError.classList.remove("hidden"); return; }
  els.importError.classList.add("hidden"); els.btnSubmitImport.disabled = true;
  try {
    if (state.importTarget === "current" && state.activeArticle) {
      if (!(await saveActiveArticle({ silent: true }))) return;
      pushUndoSnapshot();
      const r = await api.importIntoArticle(state.activeArticle.id, { text: raw, format: state.importFormat, mode: state.importMode });
      state.activeArticle = r.article; state.editVersion = 0; state.savedVersion = 0; state.dirty = false;
      clearOfflineDraft(state.activeArticle.id); renderReviewBar(); renderBlocks(); updateUsagePill(); setStatus("Сохранено"); closeImportModal(); switchView("editor");
      showToast(`Импортировано блоков: ${r.imported_count} (${r.detected_format})`);
    } else {
      const r = await api.importNewArticle({ text: raw, format: state.importFormat, title: els.importTitleInput.value.trim() });
      closeImportModal(); await openArticle(r.article.id);
      showToast(`Импортировано блоков: ${r.imported_count} (${r.detected_format})`);
    }
  } catch (e) { els.importError.textContent = e.message; els.importError.classList.remove("hidden"); }
  finally { els.btnSubmitImport.disabled = false; }
}

/* --- Фабрики контролов --- */
function makeBtn(label, className, onClick) { const b = document.createElement("button"); b.type = "button"; b.className = className; b.textContent = label; b.addEventListener("click", onClick); return b; }
function makeField(lbl, el) { const w = document.createElement("div"); const l = document.createElement("label"); l.className = "field__label"; l.textContent = lbl; w.append(l, el); return w; }
function makeInput(val, ph, onInput, type = "text") {
  const i = document.createElement("input"); i.type = type; i.className = "input"; i.value = val ?? ""; i.placeholder = ph;
  const sync = () => { onInput(type === "number" ? Number(i.value) : i.value); scheduleAutosave(); };
  i.addEventListener("input", sync); i.addEventListener("change", sync); return i;
}
function makePlainTextarea(val, ph, onInput, { isCode = false } = {}) {
  const ta = document.createElement("textarea"); ta.className = `textarea${isCode ? " textarea--code" : ""}`; ta.value = val ?? ""; ta.placeholder = ph;
  const sync = () => { onInput(ta.value); scheduleAutosave(); };
  ta.addEventListener("input", sync); ta.addEventListener("change", sync); return ta;
}
const makeFormattedField = (val, ph, onInput, { singleLine = false } = {}) => makeRichEditor(val, ph, (h) => { onInput(h); scheduleAutosave(); }, { singleLine });
function makeSelect(options, cur, onChange) {
  const s = document.createElement("select"); s.className = "input";
  for (const opt of options) { const o = document.createElement("option"); o.value = opt.value; o.textContent = opt.label; if (String(opt.value) === String(cur)) o.selected = true; s.appendChild(o); }
  s.addEventListener("change", () => { onChange(s.value); scheduleAutosave(); }); return s;
}
function makeMediaPicker(kind, curId, onPick) {
  const opts = [{ value: "", label: "Не выбрано" }];
  for (const m of state.media.filter((x) => kind === "any" || x.media_kind === kind)) opts.push({ value: m.id, label: `${m.title} (${m.media_kind})` });
  return makeSelect(opts, curId || "", onPick);
}
async function uploadOptimizedFile(file) { const p = await optimizeImageForUpload(file); return api.uploadMedia(p, p.name); }
function makeInlineMediaUpload(kind, onUploaded) {
  const w = document.createElement("div"); w.className = "block-media-actions";
  const l = document.createElement("label"); l.className = "btn btn--secondary btn--sm upload-trigger";
  const s = document.createElement("span"); s.textContent = MEDIA_LABELS[kind] || "Загрузить файл";
  const inp = document.createElement("input"); inp.type = "file"; inp.hidden = true; inp.accept = MEDIA_ACCEPT[kind] || "";
  inp.addEventListener("change", async () => {
    const f = inp.files?.[0]; if (!f) return; const prev = s.textContent; l.classList.add("is-loading"); s.textContent = "Загрузка…";
    try { const r = await uploadOptimizedFile(f); state.media.unshift(r.item); pushUndoSnapshot(); onUploaded(r.item); scheduleAutosave(); renderBlocks(); showToast("Файл загружен"); }
    catch (e) { showToast(e.message, true); } finally { l.classList.remove("is-loading"); s.textContent = prev; inp.value = ""; }
  });
  l.append(s, inp); w.appendChild(l); return w;
}
function maybeMediaThumb(mediaId, url, alt, kind) {
  const asset = mediaId ? state.media.find((m) => m.id === mediaId) : null;
  const cu = String(url || "").trim();
  const isImg = kind === "photo" || (kind === "animation" && (!asset || asset.mime_type === "image/gif"));
  if (!isImg) return null;
  const src = asset?.preview_url || (/^https?:\/\//.test(cu) && (kind === "photo" || /\.gif(?:[?#]|$)/i.test(cu)) ? cu : "");
  if (!src) return null;
  const img = document.createElement("img"); img.className = "block-media-thumb"; img.src = src; img.alt = alt || "Превью";
  return img;
}

/* --- Touch + Mouse Drag-and-Drop --- */
function attachPointerReorder(handleEl, rowEl, sourceIndex, blocks) {
  handleEl.addEventListener("pointerdown", (startEvt) => {
    if (startEvt.button !== 0 && startEvt.pointerType === "mouse") return;
    startEvt.preventDefault();
    state.dragSourceIndex = sourceIndex;
    let targetIndex = sourceIndex;
    rowEl.classList.add("is-dragging");
    handleEl.setPointerCapture?.(startEvt.pointerId);
    const rows = Array.from(els.blocksContainer.querySelectorAll(".block-row"));
    const onMove = (moveEvt) => {
      rows.forEach((r) => r.classList.remove("is-drop-target"));
      const y = moveEvt.clientY;
      let matched = sourceIndex;
      for (const r of rows) { const rect = r.getBoundingClientRect(); if (y >= rect.top && y <= rect.bottom) { matched = Number(r.dataset.index); break; } }
      targetIndex = matched;
      if (targetIndex !== sourceIndex && rows[targetIndex]) rows[targetIndex].classList.add("is-drop-target");
    };
    const cleanup = () => {
      window.removeEventListener("pointermove", onMove); window.removeEventListener("pointerup", onUp); window.removeEventListener("pointercancel", onUp);
      rows.forEach((r) => r.classList.remove("is-dragging", "is-drop-target")); state.dragSourceIndex = null;
    };
    const onUp = () => {
      const to = targetIndex; cleanup();
      if (to !== sourceIndex && to >= 0 && to < blocks.length) {
        pushUndoSnapshot(); const [moved] = blocks.splice(sourceIndex, 1); blocks.splice(to, 0, moved);
        scheduleAutosave(); renderBlocks(); haptic("light");
      }
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
  });
}

/* --- Редактор блоков (все блоки + виджеты) --- */
const ALIGN_OPTS = [{ value: "left", label: "По левому краю" }, { value: "center", label: "По центру" }, { value: "right", label: "По правому краю" }];
const STYLE_OPTS = [{ value: "default", label: "Нейтральный" }, { value: "primary", label: "Основной" }, { value: "success", label: "Успех" }, { value: "danger", label: "Акцент" }, { value: "link", label: "Ссылка" }];

function renderBlockBody(block, bodyEl) {
  const t = block.type;
  if (t === "heading") {
    const r = document.createElement("div"); r.className = "row-2";
    r.append(makeField("Уровень", makeSelect([1, 2, 3, 4, 5, 6].map((l) => ({ value: l, label: `H${l}` })), block.level || 2, (v) => (block.level = Number(v)))), makeField("Якорь", makeInput(block.anchor, "intro", (v) => (block.anchor = v))));
    bodyEl.append(r, makeFormattedField(block.text, "Текст заголовка", (v) => (block.text = v), { singleLine: true })); return;
  }
  if (t === "paragraph") { bodyEl.append(makeFormattedField(block.text, "Текст абзаца", (v) => (block.text = v))); return; }
  if (t === "blockquote" || t === "expandable_blockquote" || t === "pullquote") { bodyEl.append(makeFormattedField(block.text, "Текст цитаты", (v) => (block.text = v)), makeField("Автор или источник", makeFormattedField(block.credit, "Необязательно", (v) => (block.credit = v), { singleLine: true }))); return; }
  if (t === "details") {
    const l = document.createElement("label"); l.className = "check-option"; const cb = document.createElement("input"); cb.type = "checkbox"; cb.checked = Boolean(block.is_open); cb.addEventListener("change", () => { block.is_open = cb.checked; scheduleAutosave(); }); l.append(cb, "Открыт по умолчанию");
    bodyEl.append(makeField("Заголовок спойлера", makeFormattedField(block.summary, "Подробности", (v) => (block.summary = v), { singleLine: true })), makeFormattedField(block.text, "Скрытый текст", (v) => (block.text = v)), l); return;
  }
  if (t === "bullet_list" || t === "ordered_list" || t === "checklist") {
    if (t === "ordered_list") {
      const r = document.createElement("div"); r.className = "row-2";
      r.append(makeField("Начать с", makeInput(block.start || 1, "1", (v) => (block.start = v || 1), "number")), makeField("Нумерация", makeSelect([{ value: "1", label: "1, 2, 3" }, { value: "a", label: "a, b, c" }, { value: "A", label: "A, B, C" }, { value: "i", label: "i, ii, iii" }, { value: "I", label: "I, II, III" }], block.list_type || "1", (v) => (block.list_type = v))));
      bodyEl.appendChild(r);
    }
    block.items = Array.isArray(block.items) ? block.items : [];
    block.items.forEach((item, idx) => {
      const r = document.createElement("div"); r.className = t === "checklist" ? "item-row" : "item-row item-row--simple";
      if (t === "checklist") { const cb = document.createElement("input"); cb.type = "checkbox"; cb.checked = Boolean(item.checked); cb.addEventListener("change", () => { block.items[idx].checked = cb.checked; scheduleAutosave(); }); r.appendChild(cb); }
      r.append(makeFormattedField(t === "checklist" ? item.text : item, `Пункт ${idx + 1}`, (v) => { if (t === "checklist") block.items[idx].text = v; else block.items[idx] = v; }, { singleLine: true }), makeBtn("✕", "icon-btn icon-btn--danger", () => { pushUndoSnapshot(); block.items.splice(idx, 1); scheduleAutosave(); renderBlocks(); }));
      bodyEl.appendChild(r);
    });
    bodyEl.appendChild(makeBtn("Добавить пункт", "btn btn--secondary btn--sm", () => { pushUndoSnapshot(); block.items.push(t === "checklist" ? { text: "", checked: false } : ""); scheduleAutosave(); renderBlocks(); })); return;
  }
  if (t === "code") { bodyEl.append(makeField("Язык", makeSelect(CODE_LANGUAGES.map((l) => ({ value: l, label: l || "Без подсветки" })), block.language || "", (v) => (block.language = v))), makePlainTextarea(block.code, "Вставьте код", (v) => (block.code = v), { isCode: true })); return; }
  if (t === "math") { bodyEl.append(makeField("Формула LaTeX", makePlainTextarea(block.expression, "\\int_0^1 x^2 dx", (v) => (block.expression = v), { isCode: true }))); return; }
  if (t === "table") {
    block.rows = Array.isArray(block.rows) && block.rows.length ? block.rows : [["Колонка 1", "Колонка 2"]];
    bodyEl.appendChild(makeField("Подпись таблицы", makeFormattedField(block.caption, "Необязательно", (v) => (block.caption = v), { singleLine: true })));
    const tgRow = document.createElement("div"); tgRow.className = "options-row";
    [["has_header", "Заголовки"], ["bordered", "Рамки"], ["striped", "Чередование строк"], ["compact", "Компактная"]].forEach(([k, lt]) => {
      const l = document.createElement("label"); l.className = "check-option"; const cb = document.createElement("input"); cb.type = "checkbox"; cb.checked = Boolean(block[k]); cb.addEventListener("change", () => { block[k] = cb.checked; scheduleAutosave(); }); l.append(cb, lt); tgRow.appendChild(l);
    });
    const wrap = document.createElement("div"); wrap.className = "table-editor"; const tbl = document.createElement("table");
    block.rows.forEach((r, ri) => { const tr = document.createElement("tr"); r.forEach((cv, ci) => { const td = document.createElement("td"); td.appendChild(makeFormattedField(cv, ri === 0 && block.has_header ? "Заголовок" : "Ячейка", (v) => { block.rows[ri][ci] = v; }, { singleLine: true })); tr.appendChild(td); }); tbl.appendChild(tr); });
    wrap.appendChild(tbl);
    const c = document.createElement("div"); c.className = "block-media-actions";
    c.append(
      makeBtn("Добавить строку", "btn btn--secondary btn--sm", () => { pushUndoSnapshot(); block.rows.push(Array(block.rows[0]?.length || 2).fill("")); scheduleAutosave(); renderBlocks(); }),
      makeBtn("Добавить столбец", "btn btn--secondary btn--sm", () => { pushUndoSnapshot(); block.rows.forEach((r) => r.push("")); scheduleAutosave(); renderBlocks(); }),
      makeBtn("Убрать строку", "btn btn--ghost btn--sm", () => { if (block.rows.length > 1) { pushUndoSnapshot(); block.rows.pop(); scheduleAutosave(); renderBlocks(); } }),
      makeBtn("Убрать столбец", "btn btn--ghost btn--sm", () => { if ((block.rows[0]?.length || 0) > 1) { pushUndoSnapshot(); block.rows.forEach((r) => r.pop()); scheduleAutosave(); renderBlocks(); } })
    );
    bodyEl.append(tgRow, wrap, c); return;
  }
  if (["photo", "video", "animation", "audio", "document"].includes(t)) {
    bodyEl.appendChild(makeInlineMediaUpload(t, (u) => { block.media_id = u.id; block.url = ""; }));
    const th = maybeMediaThumb(block.media_id, block.url, block.caption, t); if (th) bodyEl.appendChild(th);
    bodyEl.append(
      makeField("Файл из медиатеки", makeMediaPicker(t, block.media_id, (v) => { block.media_id = v; if (v) block.url = ""; renderBlocks(); })),
      makeField("Внешний HTTPS URL", makeInput(block.url, "https://...", (v) => { block.url = v; if (v.trim()) block.media_id = ""; })),
      makeField("Подпись", makeFormattedField(block.caption, "Необязательно", (v) => (block.caption = v), { singleLine: true })),
      makeField("Источник или автор", makeFormattedField(block.credit, "Необязательно", (v) => (block.credit = v), { singleLine: true }))
    );
    if (t === "photo" || t === "video" || t === "animation") { const l = document.createElement("label"); l.className = "check-option"; const cb = document.createElement("input"); cb.type = "checkbox"; cb.checked = Boolean(block.spoiler); cb.addEventListener("change", () => { block.spoiler = cb.checked; scheduleAutosave(); }); l.append(cb, "Скрыть под спойлером"); bodyEl.appendChild(l); }
    return;
  }
  if (t === "collage" || t === "slideshow") {
    block.items = Array.isArray(block.items) ? block.items : [];
    block.items.forEach((item, idx) => {
      const sub = document.createElement("div"); sub.className = "sub-block"; const kind = item.kind || "photo";
      const allowed = t === "slideshow" ? ["photo", "video", "animation"] : ["photo", "video", "animation", "audio", "document"];
      const r = document.createElement("div"); r.className = "row-2";
      r.append(makeField("Тип", makeSelect(allowed.map((k) => ({ value: k, label: getBlockLabel(k) })), kind, (v) => { item.kind = v; item.media_id = ""; renderBlocks(); })), makeField("Медиатека", makeMediaPicker(kind, item.media_id, (v) => { item.media_id = v; if (v) item.url = ""; renderBlocks(); })));
      sub.appendChild(makeInlineMediaUpload(kind, (u) => { item.media_id = u.id; item.url = ""; }));
      const th = maybeMediaThumb(item.media_id, item.url, block.caption, kind); if (th) sub.appendChild(th);
      sub.append(r, makeField("Внешний HTTPS URL", makeInput(item.url, "https://...", (v) => { item.url = v; if (v.trim()) item.media_id = ""; })), makeBtn("Убрать элемент", "btn btn--danger btn--sm", () => { pushUndoSnapshot(); block.items.splice(idx, 1); scheduleAutosave(); renderBlocks(); }));
      bodyEl.appendChild(sub);
    });
    bodyEl.append(makeBtn("Добавить медиа", "btn btn--secondary btn--sm", () => { pushUndoSnapshot(); block.items.push({ kind: "photo", media_id: "", url: "", spoiler: false }); scheduleAutosave(); renderBlocks(); }), makeField("Общая подпись", makeFormattedField(block.caption, "Необязательно", (v) => (block.caption = v), { singleLine: true })), makeField("Автор", makeFormattedField(block.credit, "Необязательно", (v) => (block.credit = v), { singleLine: true }))); return;
  }
  if (t === "map") { const r = document.createElement("div"); r.className = "row-3"; r.append(makeField("Широта", makeInput(block.lat, "43.2389", (v) => (block.lat = v), "number")), makeField("Долгота", makeInput(block.long, "76.8897", (v) => (block.long = v), "number")), makeField("Масштаб", makeInput(block.zoom, "14", (v) => (block.zoom = v), "number"))); bodyEl.appendChild(r); return; }
  if (t === "buttons") {
    bodyEl.appendChild(makeField("Выравнивание", makeSelect(ALIGN_OPTS, block.align || "center", (v) => (block.align = v))));
    block.buttons = Array.isArray(block.buttons) ? block.buttons : [];
    block.buttons.forEach((bc, idx) => {
      const box = document.createElement("div"); box.className = "sub-block"; const r = document.createElement("div"); r.className = "row-2";
      r.append(makeField("Действие", makeSelect([{ value: "url", label: "Открыть ссылку" }, { value: "callback_data", label: "Callback (data)" }, { value: "copy_text", label: "Скопировать текст" }, { value: "web_app", label: "Mini App (только ЛС)" }, { value: "switch_inline_query", label: "Inline-запрос" }], bc.button_type || "url", (v) => (bc.button_type = v))), makeField("Стиль", makeSelect(STYLE_OPTS, bc.style || "default", (v) => (bc.style = v))));
      box.append(makeField("Подпись кнопки", makeInput(bc.text, "Подробнее", (v) => (bc.text = v))), r, makeField("URL, текст, callback data или запрос", makeInput(bc.value, "https://...", (v) => (bc.value = v))), makeBtn("Удалить кнопку", "btn btn--danger btn--sm", () => { pushUndoSnapshot(); block.buttons.splice(idx, 1); scheduleAutosave(); renderBlocks(); }));
      bodyEl.appendChild(box);
    });
    bodyEl.appendChild(makeBtn("Добавить кнопку", "btn btn--secondary btn--sm", () => { pushUndoSnapshot(); block.buttons.push({ text: "Кнопка", button_type: "url", style: "default", value: "https://" }); scheduleAutosave(); renderBlocks(); })); return;
  }
  if (t === "widget") {
    if (!block.widget_id) block.widget_id = newWidgetId();
    const wk = block.widget_kind || "bookmark";
    const row = document.createElement("div"); row.className = "row-2";
    row.append(makeField("Выравнивание", makeSelect(ALIGN_OPTS, block.align || "center", (v) => (block.align = v))), makeField("Стиль кнопки", makeSelect(STYLE_OPTS, block.style || "primary", (v) => (block.style = v))));
    bodyEl.appendChild(row);
    if (wk === "bookmark") {
      bodyEl.append(makeField("Текст кнопки", makeInput(block.label, "Сохранить в закладки", (v) => (block.label = v))), makeField("Ответ при нажатии", makeInput(block.reply_text, "Статья сохранена в личный чат с ботом!", (v) => (block.reply_text = v))));
    } else if (wk === "cta") {
      bodyEl.append(
        makeField("Текст кнопки", makeInput(block.label, "Получить материал", (v) => (block.label = v))),
        makeField("Мгновенный ответ (alert до 200 симв.)", makeInput(block.reply_text, "Готово!", (v) => (block.reply_text = v))),
        makeField("Сообщение в ЛС читателю (необязательно)", makePlainTextarea(block.dm_text, "Если заполнить, бот отправит этот текст в личный чат (сработает и для новых читателей через start-ссылку).", (v) => (block.dm_text = v)))
      );
    } else if (wk === "quiz") {
      bodyEl.append(makeField("Вопрос над кнопками (необязательно)", makeFormattedField(block.question, "Какой вариант выберете?", (v) => (block.question = v), { singleLine: true })));
      block.options = Array.isArray(block.options) ? block.options : [];
      block.options.forEach((opt, oIdx) => {
        const sub = document.createElement("div"); sub.className = "sub-block";
        sub.append(
          makeField(`Вариант #${oIdx + 1}`, makeInput(opt.text, "Ответ", (v) => (opt.text = v))),
          makeField("Комментарий в alert", makeInput(opt.reply_text, "Показывается после голосования вместе с %", (v) => (opt.reply_text = v))),
          makeBtn("Удалить вариант", "btn btn--danger btn--sm", () => { pushUndoSnapshot(); block.options.splice(oIdx, 1); scheduleAutosave(); renderBlocks(); })
        );
        bodyEl.appendChild(sub);
      });
      if (block.options.length < MAX_QUIZ_OPTIONS) {
        bodyEl.appendChild(makeBtn("Добавить вариант", "btn btn--secondary btn--sm", () => { pushUndoSnapshot(); block.options.push({ text: `Вариант ${block.options.length + 1}`, reply_text: "" }); scheduleAutosave(); renderBlocks(); }));
      }
    }
    return;
  }
  if (t === "divider") { const n = document.createElement("div"); n.className = "section-hint"; n.style.marginBottom = "0"; n.textContent = "Горизонтальная линия между разделами статьи."; bodyEl.appendChild(n); return; }
  if (t === "footer") bodyEl.append(makeFormattedField(block.text, "Подпись, дата или примечание", (v) => (block.text = v)));
}

function buildBlockTypeHeader(block, index, blocks) {
  if (!isTextBlock(block.type)) { const s = document.createElement("span"); s.className = "block-row__type"; s.textContent = getBlockTitle(block); return s; }
  const sel = document.createElement("select"); sel.className = "block-type-select"; sel.setAttribute("aria-label", `Тип блока ${index + 1}`);
  for (const tn of TEXT_BLOCK_TYPES) { const o = document.createElement("option"); o.value = tn; o.textContent = getBlockLabel(tn); if (tn === block.type) o.selected = true; sel.appendChild(o); }
  sel.addEventListener("change", () => { if (sel.value === block.type) return; pushUndoSnapshot(); blocks[index] = convertTextBlock(block, sel.value); scheduleAutosave(); renderBlocks(); haptic("light"); });
  return sel;
}

function renderBlocks() {
  els.blocksContainer.innerHTML = "";
  const blocks = state.activeArticle?.blocks || [];
  blocks.forEach((block, index) => {
    const row = document.createElement("section"); row.className = "block-row"; row.dataset.index = String(index);
    const gutter = document.createElement("div"); gutter.className = "block-row__gutter";
    const idxEl = document.createElement("div"); idxEl.className = "block-row__index"; idxEl.textContent = String(index + 1);
    const handle = document.createElement("button"); handle.type = "button"; handle.className = "block-drag-handle"; handle.textContent = "⋮⋮"; handle.title = "Перетащить блок"; handle.setAttribute("aria-label", "Перетащить блок");
    attachPointerReorder(handle, row, index, blocks);
    gutter.append(idxEl, handle);

    const content = document.createElement("div"); content.className = "block-row__content";
    const head = document.createElement("div"); head.className = "block-row__head";
    const ctrls = document.createElement("div"); ctrls.className = "block-row__controls";
    if (isTextBlock(block.type)) { const em = makeBtn("Эмодзи", "icon-btn", toggleEmojiPicker); em.addEventListener("mousedown", (e) => e.preventDefault()); ctrls.appendChild(em); }
    const cmt = makeBtn("Коммент.", "icon-btn block-comment-badge pro-only", () => openCommentsModal(index));
    cmt.title = "Комментарии к этому блоку";
    const snip = makeBtn("⊞", "icon-btn pro-only", () => saveSnippetFromBlock(block)); snip.title = "Сохранить блок как сниппет";
    const dup = makeBtn("⧉", "icon-btn", () => {
      pushUndoSnapshot();
      const copy = JSON.parse(JSON.stringify(block));
      if (copy.widget_id) copy.widget_id = newWidgetId();
      blocks.splice(index + 1, 0, copy);
      scheduleAutosave(); renderBlocks(); showToast("Блок продублирован");
    }); dup.title = "Дублировать блок";
    ctrls.append(
      cmt, snip, dup,
      makeBtn("↑", "icon-btn", () => { if (index === 0) return; pushUndoSnapshot(); [blocks[index - 1], blocks[index]] = [blocks[index], blocks[index - 1]]; scheduleAutosave(); renderBlocks(); }),
      makeBtn("↓", "icon-btn", () => { if (index >= blocks.length - 1) return; pushUndoSnapshot(); [blocks[index + 1], blocks[index]] = [blocks[index], blocks[index + 1]]; scheduleAutosave(); renderBlocks(); }),
      makeBtn("✕", "icon-btn icon-btn--danger", () => { pushUndoSnapshot(); blocks.splice(index, 1); scheduleAutosave(); renderBlocks(); })
    );
    head.append(buildBlockTypeHeader(block, index, blocks), ctrls);
    const body = document.createElement("div"); body.className = "block-row__body";
    renderBlockBody(block, body);
    content.append(head, body); row.append(gutter, content); els.blocksContainer.appendChild(row);
  });
}

function renderPalette() {
  els.blockPalette.innerHTML = ""; els.addBlockGrid.innerHTML = "";
  for (const item of getVisibleBlockCatalog(isProMode())) {
    els.blockPalette.appendChild(makeBtn(item.label, "palette-btn", () => appendNewBlock(item.type)));
    els.addBlockGrid.appendChild(makeBtn(item.label, "palette-btn", () => appendNewBlock(item.type)));
  }
}

/* --- Превью + Линия «Показать ещё» --- */
function insertFoldLine(containerEl, foldLimit) {
  let cumulative = 0;
  for (const child of Array.from(containerEl.children)) {
    const len = (child.textContent || "").length;
    if (cumulative < foldLimit && cumulative + len >= foldLimit) {
      const m = document.createElement("div"); m.className = "fold-line";
      m.textContent = `Линия «Показать ещё» (~${foldLimit.toLocaleString("ru-RU")} символов)`;
      containerEl.insertBefore(m, child.nextSibling); return;
    }
    cumulative += len;
  }
}
async function refreshPreview() {
  if (!state.activeArticle) return;
  els.previewSurface.innerHTML = ""; els.previewMetrics.innerHTML = ""; els.previewWarnings.classList.add("hidden");
  if (!(await saveActiveArticle({ silent: true }))) { els.previewWarnings.textContent = "Черновик не удалось сохранить."; els.previewWarnings.classList.remove("hidden"); return; }
  try {
    const previewChId = state.activeArticle.published_channel_id || state.channels[0]?.chat_id || null;
    const res = await api.compileArticle(state.activeArticle.id, "channel", previewChId);
    state.lastCompiledHtml = res.html; updateUsagePill(res.plain_text_len);
    const fold = state.limits.fold_chars || 8000;
    [["Символов", `${res.plain_text_len.toLocaleString("ru-RU")} / ${state.limits.max_chars.toLocaleString("ru-RU")}`], ["До сворачивания", res.plain_text_len > fold ? `Свернётся на ${fold.toLocaleString("ru-RU")}` : "Видна целиком"], ["Блоков", `${res.block_count} / ${state.limits.max_blocks}`], ["Медиа", `${res.media_count} / ${state.limits.max_media}`]].forEach(([l, v]) => {
      const b = document.createElement("div"); b.className = "metric-item";
      const ls = document.createElement("span"); ls.className = "metric-item__label"; ls.textContent = l;
      const vs = document.createElement("span"); vs.className = "metric-item__value"; vs.textContent = v;
      b.append(ls, vs); els.previewMetrics.appendChild(b);
    });
    const w = [...(res.warnings || [])];
    if (getEditablePubs().length > 0 && res.html.includes("<tg-emoji")) w.push("При обновлении опубликованного rich-поста с custom emoji Telegram может заменить их на обычные (Bot API #865).");
    if (w.length) { els.previewWarnings.textContent = w.join(" "); els.previewWarnings.classList.remove("hidden"); }
    els.previewSurface.appendChild(renderSafePreviewHtml(res.html, state.media, getEmojiPreview));
    if (res.plain_text_len > fold) insertFoldLine(els.previewSurface, fold);
    els.compiledHtmlView.textContent = res.html;
  } catch (e) { els.previewWarnings.textContent = e.message; els.previewWarnings.classList.remove("hidden"); els.compiledHtmlView.textContent = ""; }
}

/* --- Публикация --- */
async function updateAllEditablePosts() {
  if (!state.activeArticle || !(await saveActiveArticle({ silent: true }))) return;
  els.btnHeaderUpdatePost.disabled = true; els.btnPublishUpdateAll.disabled = true;
  try {
    const res = await api.publishArticle(state.activeArticle.id, { mode: "update_all" });
    mergeArticleMetadata(res.article); renderPublishView();
    if (res.status === "queued") showToast(`Фоновое обновление запущено (${res.queued_count} постов). Отчёт придёт в личку.`);
    else if (res.errors?.length) showToast(`Ошибки: ${res.errors[0]}`, true);
    else if (res.summary?.updated > 0) showToast(`Обновлено постов: ${res.summary.updated}`);
    else showToast("Изменений нет — посты уже актуальны");
  } catch (e) { showToast(e.message, true); }
  finally { els.btnHeaderUpdatePost.disabled = false; els.btnPublishUpdateAll.disabled = false; }
}
function renderPublishView() {
  const authorRestricted = isTeamAuthor();
  els.publishAuthorNotice.classList.toggle("hidden", !authorRestricted);
  els.btnPublishNew.disabled = authorRestricted;
  els.btnScheduleSubmit.disabled = authorRestricted;

  els.scheduleTzHint.textContent = activeTz();
  els.publishChannelsEmpty.classList.toggle("hidden", state.channels.length > 0);
  els.publishChannelSelect.innerHTML = "";
  for (const ch of state.channels) { const o = document.createElement("option"); o.value = ch.chat_id; o.textContent = ch.username ? `${ch.title} (@${ch.username})` : `${ch.title} (${ch.chat_id})`; els.publishChannelSelect.appendChild(o); }
  const pubs = state.activeArticle?.publications || [];
  els.btnPublishUpdateAll.classList.toggle("hidden", authorRestricted || getEditablePubs().length < 2);
  els.publicationsList.innerHTML = "";
  if (!pubs.length) { const p = document.createElement("p"); p.className = "section-hint"; p.style.paddingTop = "10px"; p.textContent = "Статья ещё не публиковалась."; els.publicationsList.appendChild(p); }
  else for (const pub of pubs) {
    const row = document.createElement("div"); row.className = "list-row";
    const main = document.createElement("div"); main.className = "list-row__main";
    const t = document.createElement("span"); t.className = "list-row__title"; t.textContent = pub.channel_title || String(pub.channel_id);
    const m = document.createElement("span"); m.className = "list-row__meta"; m.textContent = `#${pub.message_id} · ${pub.delivery_mode === "forward" ? "Пересылка" : "Прямая"}${pub.status === "deleted_remote" ? " · Удалён в канале" : ""} · ${fmtDate(pub.last_edited_at)}`;
    main.append(t, m);
    const acts = document.createElement("div"); acts.className = "list-row__actions";
    if (!authorRestricted && pub.status === "active" && pub.delivery_mode === "direct") acts.appendChild(makeBtn("Обновить", "btn btn--secondary btn--sm", async () => { if (!(await saveActiveArticle({ silent: true }))) return; try { const r = await api.publishArticle(state.activeArticle.id, { mode: "update", publication_id: pub.id }); mergeArticleMetadata(r.article); renderPublishView(); showToast(r.status === "unchanged" ? "Изменений нет" : "Пост обновлён"); } catch (e) { showToast(e.message, true); try { mergeArticleMetadata((await api.getArticle(state.activeArticle.id)).article); renderPublishView(); } catch {} } }));
    if (!authorRestricted) acts.appendChild(makeBtn("Отвязать", "btn btn--danger btn--sm", async () => { try { await api.unlinkPublication(pub.id); mergeArticleMetadata((await api.getArticle(state.activeArticle.id)).article); renderPublishView(); showToast("Отвязано"); } catch (e) { showToast(e.message, true); } }));
    row.append(main, acts); els.publicationsList.appendChild(row);
  }
  const sch = state.activeArticle?.scheduled_posts || [];
  els.scheduledList.innerHTML = "";
  if (!sch.length) { const p = document.createElement("p"); p.className = "section-hint"; p.style.paddingTop = "10px"; p.textContent = "Запланированных публикаций нет."; els.scheduledList.appendChild(p); }
  else for (const job of sch) {
    const row = document.createElement("div"); row.className = "list-row";
    const main = document.createElement("div"); main.className = "list-row__main";
    const t = document.createElement("span"); t.className = "list-row__title"; t.textContent = `${job.channel_title || job.channel_id} — ${fmtDate(job.scheduled_for)}`;
    const m = document.createElement("span"); m.className = "list-row__meta"; m.textContent = job.status === "failed" ? `Ошибка: ${job.last_error || "неизвестно"}` : (job.status === "sending" ? "Отправляется…" : `Ожидает (${job.delivery_mode === "forward" ? "пересылка" : "напрямую"})`);
    main.append(t, m);
    row.append(main, makeBtn("Отменить", "btn btn--danger btn--sm", async () => { try { await api.cancelScheduled(job.id); mergeArticleMetadata((await api.getArticle(state.activeArticle.id)).article); renderPublishView(); showToast("Отменено"); } catch (e) { showToast(e.message, true); } }));
    els.scheduledList.appendChild(row);
  }
  els.channelsList.innerHTML = "";
  for (const ch of state.channels) {
    const row = document.createElement("div"); row.className = "list-row";
    const info = document.createElement("span"); info.textContent = ch.username ? `${ch.title} (@${ch.username})` : ch.title;
    row.append(info, makeBtn("Отключить", "btn btn--danger btn--sm", async () => { try { await api.deleteChannel(ch.chat_id); state.channels = state.channels.filter((c) => c.chat_id !== ch.chat_id); renderPublishView(); showToast("Канал отключён"); } catch (e) { showToast(e.message, true); } }));
    els.channelsList.appendChild(row);
  }
}

/* --- Медиатека --- */
function renderMediaLibrary() {
  els.mediaList.innerHTML = "";
  if (!state.media.length) { const p = document.createElement("p"); p.className = "section-hint"; p.textContent = "Медиафайлов пока нет."; els.mediaList.appendChild(p); return; }
  for (const item of state.media) {
    const card = document.createElement("div"); card.className = "media-item";
    if ((item.media_kind === "photo" || item.mime_type === "image/gif") && item.preview_url) { const img = document.createElement("img"); img.className = "media-item__thumb"; img.src = item.preview_url; img.alt = item.title; card.appendChild(img); }
    else { const ph = document.createElement("div"); ph.className = "media-item__placeholder"; ph.textContent = item.has_telegram_file_id ? `${item.media_kind} (Telegram)` : item.media_kind; card.appendChild(ph); }
    const title = document.createElement("div"); title.className = "media-item__title"; title.textContent = item.title;
    const acts = document.createElement("div"); acts.className = "media-item__actions";
    acts.append(
      makeBtn("Вставить", "btn btn--secondary btn--sm", () => { if (!state.activeArticle) return; pushUndoSnapshot(); state.activeArticle.blocks.push({ type: item.media_kind, media_id: item.id, url: "", caption: "", credit: "", spoiler: false }); scheduleAutosave(); renderBlocks(); switchView("editor"); showToast("Блок добавлен"); }),
      makeBtn("Удалить", "btn btn--danger btn--sm", async () => { try { await api.deleteMedia(item.id); state.media = state.media.filter((m) => m.id !== item.id); renderMediaLibrary(); showToast("Удалено"); } catch (e) { showToast(e.message, true); } })
    );
    card.append(title, acts); els.mediaList.appendChild(card);
  }
}

/* --- События --- */
function bindEvents() {
  window.addEventListener("online", flushDirtyOnReconnect);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") flushDirtyOnReconnect(); });

  els.btnOpenFaq?.addEventListener("click", () => { closeEmojiPicker(); openFaqModal(); });
  els.btnCreateArticle.addEventListener("click", createNewArticle);
  els.btnOpenTeams.addEventListener("click", openTeamsModal);
  els.btnCloseTeams.addEventListener("click", closeTeamsModal);
  els.btnCreateTeam.addEventListener("click", async () => {
    const title = els.teamCreateName.value.trim();
    if (!title) return;
    els.btnCreateTeam.disabled = true;
    try {
      const res = await api.createTeam(title);
      els.teamCreateName.value = "";
      state.activeTeamId = res.team.id;
      showToast("Команда создана");
      await loadTeamsList();
    } catch (e) { showToast(e.message, true); } finally { els.btnCreateTeam.disabled = false; }
  });
  els.btnDeleteTeam.addEventListener("click", async () => {
    const t = state.activeTeamDetail;
    if (!t || !confirm(`Удалить команду «${t.title}»? Статьи сохранятся как личные.`)) return;
    try {
      await api.deleteTeam(t.id);
      state.activeTeamId = ""; state.activeTeamDetail = null;
      showToast("Команда удалена");
      await loadTeamsList(); reloadArticlesList();
    } catch (e) { showToast(e.message, true); }
  });
  els.btnCreateInvite.addEventListener("click", async () => {
    if (!state.activeTeamDetail) return;
    els.btnCreateInvite.disabled = true;
    try {
      const res = await api.createTeamInvite(state.activeTeamDetail.id, els.teamInviteRole.value);
      await copyToClipboard(res.invite.url, "Ссылка создана и скопирована");
      await loadTeamDetail(state.activeTeamDetail.id);
    } catch (e) { showToast(e.message, true); } finally { els.btnCreateInvite.disabled = false; }
  });

  els.articleTeamSelect.addEventListener("change", async () => {
    if (!state.activeArticle) return;
    const nextTeamId = els.articleTeamSelect.value || null;
    try {
      const res = await api.setArticleTeam(state.activeArticle.id, nextTeamId);
      mergeArticleMetadata(res.article); renderReviewBar();
      showToast(nextTeamId ? "Статья привязана к команде" : "Статья переведена в личные");
    } catch (e) { showToast(e.message, true); renderReviewBar(); }
  });

  els.btnOpenComments.addEventListener("click", () => openCommentsModal(-1));
  els.btnCloseComments.addEventListener("click", closeCommentsModal);
  els.btnSubmitComment.addEventListener("click", async () => {
    if (!state.activeArticle) return;
    const text = els.commentTextarea.value.trim();
    if (!text) return;
    els.btnSubmitComment.disabled = true;
    try {
      await api.createComment(state.activeArticle.id, { block_index: Number(els.commentBlockSelect.value), text });
      els.commentTextarea.value = "";
      await loadAndRenderComments();
      showToast("Комментарий добавлен");
    } catch (e) { showToast(e.message, true); } finally { els.btnSubmitComment.disabled = false; }
  });

  els.btnOpenShare.addEventListener("click", openShareModal);
  els.btnCloseShare.addEventListener("click", closeShareModal);
  els.btnCreateShare.addEventListener("click", async () => {
    if (!state.activeArticle || !(await saveActiveArticle({ silent: true }))) return;
    els.btnCreateShare.disabled = true;
    try {
      const days = Math.max(1, Math.min(30, Number(els.shareDaysInput.value) || 7));
      const res = await api.createShare(state.activeArticle.id, {
        days,
        allow_comments: els.shareAllowComments.checked,
        allow_approval: els.shareAllowApproval.checked,
      });
      await copyToClipboard(res.share.url, "Ссылка согласования скопирована");
      await loadAndRenderShares();
    } catch (e) { showToast(e.message, true); } finally { els.btnCreateShare.disabled = false; }
  });

  els.btnOpenCalendar.addEventListener("click", openCalendarModal);
  els.btnCloseCalendar.addEventListener("click", closeCalendarModal);
  els.btnCalPrev.addEventListener("click", () => { state.calMonth -= 1; if (state.calMonth < 0) { state.calMonth = 11; state.calYear -= 1; } loadAndRenderCalendar(); });
  els.btnCalNext.addEventListener("click", () => { state.calMonth += 1; if (state.calMonth > 11) { state.calMonth = 0; state.calYear += 1; } loadAndRenderCalendar(); });

  els.btnOpenAnalytics.addEventListener("click", openAnalyticsModal);
  els.btnCloseAnalytics.addEventListener("click", closeAnalyticsModal);
  els.btnRefreshAnalytics.addEventListener("click", loadAndRenderAnalytics);

  els.btnOpenSettings.addEventListener("click", openSettingsModal);
  els.btnCloseSettings.addEventListener("click", closeSettingsModal);
  els.btnCancelSettings.addEventListener("click", closeSettingsModal);
  els.btnSaveSettings.addEventListener("click", saveSettings);
  els.btnAddVariable.addEventListener("click", () => addVarRowToDom("", ""));
  els.btnDetectTimezone.addEventListener("click", () => { const detected = Intl.DateTimeFormat().resolvedOptions().timeZone; if (detected) els.settingsTimezoneInput.value = detected; });

  els.btnOpenAddBlock.addEventListener("click", openAddBlockModal);
  els.btnCloseAddBlock.addEventListener("click", closeAddBlockModal);
  els.btnOpenTemplatesList.addEventListener("click", () => openTemplatesModal("builtin"));
  els.btnOpenTemplatesEditor.addEventListener("click", () => openTemplatesModal("snippets"));
  els.btnBuildToc.addEventListener("click", handleBuildToc);
  els.btnOpenCover.addEventListener("click", openCoverModal);
  els.btnOpenImportList.addEventListener("click", () => openImportModal("new"));
  els.btnOpenImportEditor.addEventListener("click", () => openImportModal("current"));
  els.btnOpenEmojiPalette?.addEventListener("mousedown", (e) => e.preventDefault());
  els.btnOpenEmojiPalette?.addEventListener("click", toggleEmojiPicker);
  els.btnUndo.addEventListener("click", performUndo);
  els.btnRedo.addEventListener("click", performRedo);
  els.btnOpenRevisions.addEventListener("click", openRevisionsModal);
  els.btnCloseRevisions.addEventListener("click", closeRevisionsModal);
  els.btnCreateRevision.addEventListener("click", async () => { if (!state.activeArticle || !(await saveActiveArticle({ silent: true }))) return; try { await api.createRevision(state.activeArticle.id, "manual"); showToast("Снимок сохранён"); openRevisionsModal(); } catch (e) { showToast(e.message, true); } });
  els.btnHeaderUpdatePost.addEventListener("click", updateAllEditablePosts);
  els.btnPublishUpdateAll.addEventListener("click", updateAllEditablePosts);
  els.btnSaveNow.addEventListener("click", () => saveActiveArticle({ silent: false, force: true }));

  els.btnCloseCover.addEventListener("click", closeCoverModal);
  els.btnCancelCover.addEventListener("click", closeCoverModal);
  [els.coverTemplateSelect, els.coverSizeSelect, els.coverBrandMode].forEach((el) => el.addEventListener("change", redrawCover));
  [els.coverTitleInput, els.coverRubricInput, els.coverMetaInput, els.coverBrandText, els.coverBlurRange].forEach((el) => el.addEventListener("input", redrawCover));
  els.coverPhotoInput.addEventListener("change", async () => { const f = els.coverPhotoInput.files?.[0]; if (!f) return; try { state.coverPhotoImg = await loadPhotoFileForCover(f); redrawCover(); } catch { showToast("Не удалось открыть фото", true); } finally { els.coverPhotoInput.value = ""; } });
  els.btnCoverClearPhoto.addEventListener("click", () => { state.coverPhotoImg = null; redrawCover(); });
  els.btnCoverDownload.addEventListener("click", async () => { try { const f = await canvasToPngFile(els.coverCanvas, `articler-cover-${els.coverSizeSelect.value}.png`); const url = URL.createObjectURL(f); const a = document.createElement("a"); a.href = url; a.download = f.name; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000); showToast("PNG скачан"); } catch (e) { showToast(e.message, true); } });
  els.btnCoverInsert.addEventListener("click", async () => {
    if (!state.activeArticle) return; els.btnCoverInsert.disabled = true;
    try {
      const f = await canvasToPngFile(els.coverCanvas, `cover-${Date.now()}.png`);
      const res = await api.uploadMedia(f, `Обложка: ${els.coverTitleInput.value.trim().slice(0, 60)}`);
      state.media.unshift(res.item); pushUndoSnapshot();
      const blocks = state.activeArticle.blocks;
      blocks.splice(blocks[0]?.type === "heading" && Number(blocks[0].level) === 1 ? 1 : 0, 0, { type: "photo", media_id: res.item.id, url: "", caption: "", credit: "", spoiler: false });
      scheduleAutosave(); renderBlocks(); closeCoverModal(); switchView("editor"); haptic("medium"); showToast("Обложка вставлена");
    } catch (e) { showToast(e.message, true); } finally { els.btnCoverInsert.disabled = false; }
  });

  els.btnCloseTemplates.addEventListener("click", closeTemplatesModal);
  els.templatesTabGroup.addEventListener("click", (e) => { const b = e.target.closest(".segmented__btn"); if (!b) return; state.templatesTab = b.dataset.libTab; syncSegmented(els.templatesTabGroup, "libTab", state.templatesTab); renderTemplatesList(); });
  els.btnTemplatesSaveCurrent.addEventListener("click", async () => {
    if (!state.activeArticle || !(await saveActiveArticle({ silent: true }))) return;
    const title = prompt("Название шаблона:", state.activeArticle.title); if (!title || !title.trim()) return;
    try { const r = await api.createSnippet({ kind: "template", title: title.trim(), description: `Блоков: ${state.activeArticle.blocks.length}`, blocks: state.activeArticle.blocks }); state.snippets.unshift(r.item); state.templatesTab = "templates"; syncSegmented(els.templatesTabGroup, "libTab", "templates"); renderTemplatesList(); showToast("Шаблон сохранён"); }
    catch (e) { showToast(e.message, true); }
  });

  els.btnCloseSnippetEdit.addEventListener("click", closeSnippetEditModal);
  els.btnCancelSnippetEdit.addEventListener("click", closeSnippetEditModal);
  els.btnSaveSnippetEdit.addEventListener("click", async () => {
    const sn = state.editingSnippet; if (!sn) return;
    const next = JSON.parse(JSON.stringify(sn.blocks || []));
    if (!els.snippetEditTextWrap.classList.contains("hidden") && next[0]) next[0].text = els.snippetEditText.value;
    els.btnSaveSnippetEdit.disabled = true;
    try {
      const r = await api.updateSnippet(sn.id, { title: els.snippetEditTitle.value.trim() || sn.title, description: els.snippetEditDesc.value.trim(), blocks: next, propagate: els.snippetEditPropagate.checked });
      const idx = state.snippets.findIndex((x) => x.id === sn.id); if (idx >= 0) state.snippets[idx] = r.item;
      if (state.activeArticle && r.propagated_articles > 0) { state.activeArticle = (await api.getArticle(state.activeArticle.id)).article; state.editVersion = 0; state.savedVersion = 0; state.dirty = false; renderBlocks(); }
      closeSnippetEditModal(); renderTemplatesList();
      if (r.propagated_count > 0) showToast(`Обновлено: статей — ${r.propagated_articles}, шаблонов — ${r.propagated_templates}`);
      else showToast("Сниппет обновлён");
    } catch (e) { showToast(e.message, true); } finally { els.btnSaveSnippetEdit.disabled = false; }
  });

  [
    [els.teamsModal, "teams", closeTeamsModal],
    [els.commentsModal, "comments", closeCommentsModal],
    [els.shareModal, "share", closeShareModal],
    [els.analyticsModal, "analytics", closeAnalyticsModal],
    [els.calendarModal, "calendar", closeCalendarModal],
    [els.settingsModal, "settings", closeSettingsModal],
    [els.addBlockModal, "add-block", closeAddBlockModal],
    [els.importModal, "import", closeImportModal],
    [els.revisionsModal, "revisions", closeRevisionsModal],
    [els.coverModal, "cover", closeCoverModal],
    [els.templatesModal, "templates", closeTemplatesModal],
    [els.snippetEditModal, "snippet-edit", closeSnippetEditModal],
  ].forEach(([el, k, fn]) => el.addEventListener("click", (e) => { if (e.target.dataset?.closeModal === k) fn(); }));

  els.articlesFilters.addEventListener("click", (e) => {
    const b = e.target.closest(".filter-tab"); if (!b) return; state.articlesFilter = b.dataset.status;
    els.articlesFilters.querySelectorAll(".filter-tab").forEach((el) => { const a = el.dataset.status === state.articlesFilter; el.classList.toggle("active", a); el.setAttribute("aria-selected", String(a)); });
    reloadArticlesList();
  });
  els.articlesSearch.addEventListener("input", () => { state.articlesSearch = els.articlesSearch.value; clearTimeout(state.searchTimer); state.searchTimer = setTimeout(reloadArticlesList, SEARCH_MS); });
  els.deliveryModeGroup.addEventListener("click", (e) => {
    const b = e.target.closest(".segmented__btn"); if (!b) return; state.deliveryMode = b.dataset.delivery; syncSegmented(els.deliveryModeGroup, "delivery", state.deliveryMode);
    els.deliveryModeHint.textContent = state.deliveryMode === "forward" ? "Бот отправит статью вам в личку (с премиум-эмодзи) и перешлёт в канал. Пересланные посты нельзя редактировать." : "Прямая отправка позволяет потом редактировать пост в канале.";
  });

  els.btnCloseImport.addEventListener("click", closeImportModal);
  els.btnCancelImport.addEventListener("click", closeImportModal);
  els.btnSubmitImport.addEventListener("click", submitImport);
  els.importFormatGroup.addEventListener("click", (e) => { const b = e.target.closest(".segmented__btn"); if (!b) return; state.importFormat = b.dataset.format; syncSegmented(els.importFormatGroup, "format", state.importFormat); });
  els.importModeGroup.addEventListener("click", (e) => { const b = e.target.closest(".segmented__btn"); if (!b) return; state.importMode = b.dataset.mode; syncSegmented(els.importModeGroup, "mode", state.importMode); });
  els.importFileInput.addEventListener("change", async () => {
    const f = els.importFileInput.files?.[0]; if (!f) return;
    try {
      els.importTextarea.value = await f.text(); const ln = f.name.toLowerCase();
      state.importFormat = /\.html?$/.test(ln) ? "html" : (/\.m(d|arkdown)$/.test(ln) ? "markdown" : "auto");
      syncSegmented(els.importFormatGroup, "format", state.importFormat);
      if (state.importTarget === "new" && !els.importTitleInput.value.trim()) els.importTitleInput.value = f.name.replace(/\.(md|markdown|txt|html|htm)$/i, "");
      els.importError.classList.add("hidden");
    } catch { showToast("Не удалось прочитать файл", true); } finally { els.importFileInput.value = ""; }
  });
  els.importTextarea.addEventListener("keydown", (e) => { if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); submitImport(); } });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (isFaqModalOpen()) closeFaqModal();
      else if (isModalOpen(els.snippetEditModal)) closeSnippetEditModal();
      else if (isModalOpen(els.templatesModal)) closeTemplatesModal();
      else if (isModalOpen(els.coverModal)) closeCoverModal();
      else if (isModalOpen(els.shareModal)) closeShareModal();
      else if (isModalOpen(els.commentsModal)) closeCommentsModal();
      else if (isModalOpen(els.teamsModal)) closeTeamsModal();
      else if (isModalOpen(els.analyticsModal)) closeAnalyticsModal();
      else if (isModalOpen(els.revisionsModal)) closeRevisionsModal();
      else if (isModalOpen(els.addBlockModal)) closeAddBlockModal();
      else if (isModalOpen(els.calendarModal)) closeCalendarModal();
      else if (isModalOpen(els.settingsModal)) closeSettingsModal();
      else if (isModalOpen(els.importModal)) closeImportModal();
      return;
    }
    const inEd = e.target.matches?.("input, textarea, [contenteditable='true']");
    if (!inEd && state.activeArticle && state.activeTab === "editor" && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") { e.preventDefault(); if (e.shiftKey) performRedo(); else performUndo(); }
    else if (!inEd && state.activeArticle && state.activeTab === "editor" && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") { e.preventDefault(); performRedo(); }
  });

  els.tabs.addEventListener("click", (e) => { const b = e.target.closest(".studio-nav__item"); if (b) { haptic("light"); switchView(b.dataset.tab); } });
  els.articleTitle.addEventListener("input", () => { if (state.activeArticle) { state.activeArticle.title = els.articleTitle.value; scheduleAutosave(); } });
  els.settingRtl.addEventListener("change", () => { if (state.activeArticle) { state.activeArticle.settings.is_rtl = els.settingRtl.checked; scheduleAutosave(); } });
  els.settingSkipEntities.addEventListener("change", () => { if (state.activeArticle) { state.activeArticle.settings.skip_entity_detection = els.settingSkipEntities.checked; scheduleAutosave(); } });
  els.btnRefreshPreview.addEventListener("click", refreshPreview);
  els.btnCopyHtml.addEventListener("click", () => { if (state.lastCompiledHtml) copyToClipboard(state.lastCompiledHtml); });
  els.btnSendPreview.addEventListener("click", async () => {
    if (!state.activeArticle || !(await saveActiveArticle({ silent: true }))) return; els.btnSendPreview.disabled = true;
    try { await api.sendPreview(state.activeArticle.id); haptic("medium"); showToast("Превью отправлено"); } catch (e) { showToast(e.message, true); } finally { els.btnSendPreview.disabled = false; }
  });
  els.btnPublishNew.addEventListener("click", async () => {
    if (!state.activeArticle) return; const chId = Number(els.publishChannelSelect.value);
    if (!chId) { showToast("Выберите канал", true); return; }
    if (!(await saveActiveArticle({ silent: true }))) return; els.btnPublishNew.disabled = true;
    try {
      const r = await api.publishArticle(state.activeArticle.id, { mode: "new", channel_id: chId, disable_notification: els.optSilent.checked, protect_content: els.optProtect.checked, delivery_mode: state.deliveryMode });
      mergeArticleMetadata(r.article); renderPublishView(); haptic("heavy"); showToast("Опубликовано");
    } catch (e) { showToast(e.message, true); } finally { els.btnPublishNew.disabled = false; }
  });
  els.btnScheduleSubmit.addEventListener("click", async () => {
    if (!state.activeArticle) return; const chId = Number(els.publishChannelSelect.value);
    if (!chId) { showToast("Выберите канал", true); return; }
    const val = els.scheduleDatetime.value; if (!val) { showToast("Выберите дату и время", true); return; }
    const utcIso = zonedLocalToUtcIso(val, activeTz());
    if (!utcIso || new Date(utcIso) <= new Date()) { showToast("Выберите время в будущем", true); return; }
    if (!(await saveActiveArticle({ silent: true }))) return; els.btnScheduleSubmit.disabled = true;
    try {
      const r = await api.scheduleArticle(state.activeArticle.id, { channel_id: chId, scheduled_for: utcIso, disable_notification: els.optSilent.checked, protect_content: els.optProtect.checked, delivery_mode: state.deliveryMode });
      mergeArticleMetadata(r.article); els.scheduleDatetime.value = ""; renderPublishView(); showToast("Запланировано");
    } catch (e) { showToast(e.message, true); } finally { els.btnScheduleSubmit.disabled = false; }
  });
  els.btnConnectChannel.addEventListener("click", async () => {
    const id = els.connectChannelInput.value.trim(); if (!id) return; els.btnConnectChannel.disabled = true;
    try { const r = await api.connectChannel(id); const i = state.channels.findIndex((c) => c.chat_id === r.channel.chat_id); if (i >= 0) state.channels[i] = r.channel; else state.channels.unshift(r.channel); els.connectChannelInput.value = ""; renderPublishView(); showToast("Канал подключён"); }
    catch (e) { showToast(e.message, true); } finally { els.btnConnectChannel.disabled = false; }
  });
  els.mediaFileInput.addEventListener("change", async () => {
    const f = els.mediaFileInput.files?.[0]; if (!f) return;
    try { const r = await uploadOptimizedFile(f); state.media.unshift(r.item); renderMediaLibrary(); showToast("Файл загружен"); }
    catch (e) { showToast(e.message, true); } finally { els.mediaFileInput.value = ""; }
  });

  if (tg?.BackButton) {
    tg.BackButton.onClick(async () => {
      if (isFaqModalOpen()) { closeFaqModal(); return; }
      if (isModalOpen(els.snippetEditModal)) { closeSnippetEditModal(); return; }
      if (isModalOpen(els.templatesModal)) { closeTemplatesModal(); return; }
      if (isModalOpen(els.coverModal)) { closeCoverModal(); return; }
      if (isModalOpen(els.shareModal)) { closeShareModal(); return; }
      if (isModalOpen(els.commentsModal)) { closeCommentsModal(); return; }
      if (isModalOpen(els.teamsModal)) { closeTeamsModal(); return; }
      if (isModalOpen(els.analyticsModal)) { closeAnalyticsModal(); return; }
      if (isModalOpen(els.revisionsModal)) { closeRevisionsModal(); return; }
      if (isModalOpen(els.addBlockModal)) { closeAddBlockModal(); return; }
      if (isModalOpen(els.calendarModal)) { closeCalendarModal(); return; }
      if (isModalOpen(els.settingsModal)) { closeSettingsModal(); return; }
      if (isEmojiPickerOpen()) { closeEmojiPicker(); return; }
      if (isModalOpen(els.importModal)) { closeImportModal(); return; }
      await saveActiveArticle({ silent: true }); state.activeArticle = null; updateUsagePill(); switchView("articles"); await reloadArticlesList();
    });
  }
}

async function bootstrap() {
  initTheme(); initUiMode(); initCoverSelects();
  initFaqModal({ onStateChange: () => { syncBodyModalState(); syncBackButton(); } });
  initSelectionMenu({ onOpenEmojiPicker: toggleEmojiPicker });
  initEmojiPicker({
    onSelect: (item) => { if (!insertCustomEmojiAtCaret(item)) showToast("Поставьте курсор в текстовый блок", true); else haptic("light"); },
    onPacksChanged: (_packs, msg) => { if (msg) showToast(msg); if (state.activeArticle && state.activeTab === "editor" && !state.savePromise) renderBlocks(); else if (state.activeTab === "preview") refreshPreview(); },
  });
  if (tg) {
    tg.ready(); tg.expand(); applySafeAreas();
    tg.onEvent?.("safeAreaChanged", applySafeAreas); tg.onEvent?.("contentSafeAreaChanged", applySafeAreas);
    tg.onEvent?.("fullscreenChanged", applySafeAreas); tg.onEvent?.("fullscreenFailed", () => { tg.expand?.(); applySafeAreas(); });
    requestDesktopFullscreen();
  }
  renderPalette(); bindEvents();
  try {
    const [meRes, articlesRes, channelsRes, mediaRes, emojiRes, snipRes, teamsRes] = await Promise.all([
      api.getMe(), api.listArticles({ status: state.articlesFilter, search: state.articlesSearch }),
      api.listChannels(), api.listMedia(),
      api.listEmojiPacks().catch(() => ({ items: [] })),
      api.listSnippets().catch(() => ({ items: [] })),
      api.listTeams().catch(() => ({ items: [] })),
    ]);
    state.user = meRes.user; state.limits = meRes.limits;
    if (meRes.settings?.timezone) state.userSettings = meRes.settings;
    if (meRes.settings?.ui_mode) {
      applyUiMode(meRes.settings.ui_mode, { persistLocal: true, syncServer: false, silent: true });
    }
    els.scheduleTzHint.textContent = activeTz();
    state.articles = articlesRes.items; state.channels = channelsRes.items; state.media = mediaRes.items;
    setEmojiPacks(emojiRes.items || []); state.snippets = snipRes.items || []; state.teams = teamsRes.items || [];
    renderArticlesList(); updateUsagePill();
    const requestedArticleId = consumeRequestedArticleId();
    if (requestedArticleId) {
      const opened = await openArticle(requestedArticleId);
      if (!opened) switchView("articles");
    } else {
      switchView("articles");
    }
  } catch (err) {
    els.saveStatus.classList.remove("hidden"); setStatus("Нет доступа"); showToast(err.message, true);
    els.articlesList.innerHTML = "";
    const empty = document.createElement("div"); empty.className = "empty-state";
    const h = document.createElement("h2"); h.className = "empty-state__title"; h.textContent = "Требуется запуск из Telegram";
    const p = document.createElement("p"); p.className = "empty-state__text"; p.textContent = "Откройте бота и нажмите кнопку запуска редактора, чтобы авторизоваться.";
    empty.append(h, p); els.articlesList.appendChild(empty);
  }
}

bootstrap();