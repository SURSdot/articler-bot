/** Главный контроллер Telegram Mini App: состояние, редактор блоков, надёжное автосохранение, превью и публикация. */

import { api } from "./api.js?v=2";
import {
  BLOCK_CATALOG,
  CODE_LANGUAGES,
  INLINE_TOOLS,
  createDefaultBlock,
  getBlockLabel,
  renderSafePreviewHtml,
} from "./blocks.js?v=2";

const tg = window.Telegram?.WebApp;

const AUTOSAVE_DELAY_MS = 1000;
const TOAST_DURATION_MS = 2800;

const state = {
  user: null,
  limits: { max_chars: 32768, max_blocks: 500, max_media: 50, max_upload_size_mb: 20 },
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
};

const els = {
  saveStatus: document.getElementById("save-status"),
  btnSaveNow: document.getElementById("btn-save-now"),
  usagePill: document.getElementById("usage-pill"),
  tabs: document.getElementById("tabs"),
  views: {
    articles: document.getElementById("view-articles"),
    editor: document.getElementById("view-editor"),
    preview: document.getElementById("view-preview"),
    publish: document.getElementById("view-publish"),
    media: document.getElementById("view-media"),
  },
  articlesList: document.getElementById("articles-list"),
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
  toast: document.getElementById("toast"),
};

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

function estimateArticleChars() {
  if (!state.activeArticle) return 0;
  let total = 0;
  for (const block of state.activeArticle.blocks || []) {
    if (typeof block.text === "string") total += block.text.length;
    if (typeof block.summary === "string") total += block.summary.length;
    if (typeof block.credit === "string") total += block.credit.length;
    if (typeof block.caption === "string") total += block.caption.length;
    if (typeof block.code === "string") total += block.code.length;
    if (typeof block.expression === "string") total += block.expression.length;
    if (Array.isArray(block.items)) {
      for (const item of block.items) {
        if (typeof item === "string") total += item.length;
        else if (item && typeof item.text === "string") total += item.text.length;
      }
    }
    if (Array.isArray(block.rows)) {
      for (const row of block.rows) {
        if (Array.isArray(row)) {
          for (const cell of row) total += String(cell ?? "").length;
        }
      }
    }
  }
  return total;
}

function updateUsagePill(exactChars = null) {
  const value = exactChars !== null ? exactChars : estimateArticleChars();
  const max = state.limits.max_chars;
  els.usagePill.textContent = `${value.toLocaleString("ru-RU")} / ${max.toLocaleString("ru-RU")}`;
  els.usagePill.classList.toggle("warn", value > max * 0.8 && value <= max);
  els.usagePill.classList.toggle("danger", value > max);
}

function syncBackButton() {
  if (!tg?.BackButton) return;
  if (state.activeArticle) {
    tg.BackButton.show();
  } else {
    tg.BackButton.hide();
  }
}

function switchView(viewName) {
  state.activeTab = viewName;
  const isArticles = viewName === "articles";
  els.tabs.classList.toggle("hidden", isArticles);
  els.btnSaveNow.classList.toggle("hidden", isArticles);

  Object.entries(els.views).forEach(([key, node]) => {
    node.classList.toggle("hidden", key !== viewName);
  });

  els.tabs.querySelectorAll(".tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === viewName);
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

function scheduleAutosave() {
  if (!state.activeArticle) return;
  state.editVersion += 1;
  state.dirty = true;
  setStatus("Изменено…");
  updateUsagePill();
  clearTimeout(state.saveTimer);
  state.saveTimer = setTimeout(() => {
    saveActiveArticle({ silent: true });
  }, AUTOSAVE_DELAY_MS);
}

/**
 * Надёжное последовательное сохранение:
 * - НИКОГДА не перезаписывает state.activeArticle.blocks, чтобы не отсоединять DOM-обработчики.
 * - Дожидается текущего запроса и отправляет повторный, если пользователь успел внести правки во время PUT.
 */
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

      setStatus("Сохранение…");
      try {
        const res = await api.updateArticle(targetArticle.id, {
          title: (targetArticle.title || "").trim() || "Без названия",
          blocks: targetArticle.blocks || [],
          settings: targetArticle.settings || { is_rtl: false, skip_entity_detection: false },
        });

        // Обновляем ТОЛЬКО серверные метаданные, сохраняя живые ссылки на массивы и объекты блоков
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
        setStatus("Ошибка сохранения");
        showToast(err.message, true);
        return false;
      }
    }

    if (!state.dirty) {
      setStatus("Сохранено");
      if (!silent) showToast("Черновик сохранён");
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
        { type: "paragraph", text: "Начните писать текст здесь. Используйте панель ниже для добавления блоков." },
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
    empty.className = "card hint";
    empty.textContent = "У вас пока нет статей. Нажмите «+ Новая», чтобы создать первый нативный пост.";
    els.articlesList.appendChild(empty);
    return;
  }

  for (const article of state.articles) {
    const card = document.createElement("div");
    card.className = "article-card";

    const title = document.createElement("div");
    title.className = "article-card-title";
    title.textContent = article.title;
    title.addEventListener("click", () => openArticle(article.id));

    const meta = document.createElement("div");
    meta.className = "article-card-meta";
    const dt = new Date(article.updated_at).toLocaleString("ru-RU");
    const status = article.published_message_id ? " · Опубликована" : " · Черновик";
    meta.textContent = `${(article.blocks || []).length} блоков · ${dt}${status}`;

    const actions = document.createElement("div");
    actions.className = "article-card-actions";

    const btnOpen = makeBtn("Открыть", "btn btn-primary btn-sm", () => openArticle(article.id));
    const btnDup = makeBtn("Копировать", "btn btn-secondary btn-sm", async () => {
      try {
        const res = await api.duplicateArticle(article.id);
        state.articles.unshift(res.article);
        renderArticlesList();
        showToast("Создана копия");
      } catch (err) {
        showToast(err.message, true);
      }
    });
    const btnDel = makeBtn("Удалить", "btn btn-danger btn-sm", async () => {
      if (!confirm(`Удалить «${article.title}»?`)) return;
      try {
        await api.deleteArticle(article.id);
        state.articles = state.articles.filter((a) => a.id !== article.id);
        renderArticlesList();
        showToast("Статья удалена");
      } catch (err) {
        showToast(err.message, true);
      }
    });

    actions.append(btnOpen, btnDup, btnDel);
    card.append(title, meta, actions);
    els.articlesList.appendChild(card);
  }
}

function makeBtn(label, className, onClick) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = className;
  btn.textContent = label;
  btn.addEventListener("click", onClick);
  return btn;
}

function insertTagIntoInput(inputEl, openTag, closeTag, onChange) {
  const start = inputEl.selectionStart ?? inputEl.value.length;
  const end = inputEl.selectionEnd ?? inputEl.value.length;
  const selected = inputEl.value.slice(start, end);
  inputEl.value = inputEl.value.slice(0, start) + openTag + selected + closeTag + inputEl.value.slice(end);
  inputEl.focus();
  const cursor = start + openTag.length + selected.length;
  inputEl.setSelectionRange(cursor, cursor);
  onChange(inputEl.value);
}

function buildInlineToolbar(inputEl, onChange) {
  const bar = document.createElement("div");
  bar.className = "inline-toolbar";
  for (const tool of INLINE_TOOLS) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tool-btn";
    btn.textContent = tool.label;
    btn.title = tool.title;
    btn.addEventListener("click", () => insertTagIntoInput(inputEl, tool.open, tool.close, onChange));
    bar.appendChild(btn);
  }
  return bar;
}

function makeField(labelText, inputEl) {
  const wrap = document.createElement("div");
  const label = document.createElement("label");
  label.className = "field-label";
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

function makeTextarea(value, placeholder, onInput, { withToolbar = false, isCode = false } = {}) {
  const frag = document.createDocumentFragment();
  const ta = document.createElement("textarea");
  ta.className = `textarea${isCode ? " code-input" : ""}`;
  ta.value = value ?? "";
  ta.placeholder = placeholder;
  const sync = () => {
    onInput(ta.value);
    scheduleAutosave();
  };
  ta.addEventListener("input", sync);
  ta.addEventListener("change", sync);
  if (withToolbar) {
    frag.appendChild(
      buildInlineToolbar(ta, (nextVal) => {
        onInput(nextVal);
        scheduleAutosave();
      })
    );
  }
  frag.appendChild(ta);
  return frag;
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
  const options = [{ value: "", label: "— из медиатеки (не выбрано) —" }];
  for (const item of filtered) {
    options.push({ value: item.id, label: `[${item.media_kind}] ${item.title}` });
  }
  return makeSelect(options, currentId || "", onPick);
}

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
      makeField("Якорь (необяз.)", makeInput(block.anchor, "intro", (v) => (block.anchor = v)))
    );
    bodyEl.append(row, makeInput(block.text, "Текст заголовка", (v) => (block.text = v)));
    return;
  }

  if (t === "paragraph") {
    bodyEl.append(makeTextarea(block.text, "Текст абзаца…", (v) => (block.text = v), { withToolbar: true }));
    return;
  }

  if (t === "blockquote" || t === "expandable_blockquote" || t === "pullquote") {
    bodyEl.append(
      makeTextarea(block.text, "Текст цитаты…", (v) => (block.text = v), { withToolbar: true }),
      makeField("Автор / источник", makeInput(block.credit, "Необязательно", (v) => (block.credit = v)))
    );
    return;
  }

  if (t === "details") {
    const cbLabel = document.createElement("label");
    cbLabel.className = "toggle";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = Boolean(block.is_open);
    cb.addEventListener("change", () => {
      block.is_open = cb.checked;
      scheduleAutosave();
    });
    cbLabel.append(cb, "Открыт по умолчанию");
    bodyEl.append(
      makeField("Заголовок спойлера", makeInput(block.summary, "Подробности", (v) => (block.summary = v))),
      makeTextarea(block.text, "Скрытый текст…", (v) => (block.text = v), { withToolbar: true }),
      cbLabel
    );
    return;
  }

  if (t === "bullet_list" || t === "ordered_list" || t === "checklist") {
    if (t === "ordered_list") {
      const row = document.createElement("div");
      row.className = "row-2";
      row.append(
        makeField("Старт", makeInput(block.start || 1, "1", (v) => (block.start = v || 1), "number")),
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
      row.className = t === "checklist" ? "item-row" : "item-row simple";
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
      const inp = makeInput(val, `Пункт ${idx + 1}`, (v) => {
        if (t === "checklist") block.items[idx].text = v;
        else block.items[idx] = v;
      });
      const del = makeBtn("✕", "icon-btn danger", () => {
        block.items.splice(idx, 1);
        scheduleAutosave();
        renderBlocks();
      });
      row.append(inp, del);
      bodyEl.appendChild(row);
    });

    bodyEl.appendChild(
      makeBtn("+ Добавить пункт", "btn btn-secondary btn-sm", () => {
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
          CODE_LANGUAGES.map((lang) => ({ value: lang, label: lang || "без подсветки" })),
          block.language || "",
          (v) => (block.language = v)
        )
      ),
      makeTextarea(block.code, "Вставьте код…", (v) => (block.code = v), { isCode: true })
    );
    return;
  }

  if (t === "math") {
    bodyEl.append(
      makeField(
        "LaTeX-выражение",
        makeTextarea(block.expression, "\\int_0^1 x^2 dx", (v) => (block.expression = v), { isCode: true })
      )
    );
    return;
  }

  if (t === "table") {
    block.rows = Array.isArray(block.rows) && block.rows.length ? block.rows : [["Колонка 1", "Колонка 2"]];
    bodyEl.appendChild(makeField("Подпись таблицы", makeInput(block.caption, "Необязательно", (v) => (block.caption = v))));

    const toggles = document.createElement("div");
    toggles.className = "toggles-row";
    [
      ["has_header", "Шапка"],
      ["bordered", "Рамки"],
      ["striped", "Зебра"],
      ["compact", "Компактная"],
    ].forEach(([key, label]) => {
      const lbl = document.createElement("label");
      lbl.className = "toggle";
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
          makeInput(cellVal, rIdx === 0 && block.has_header ? "Заголовок" : "Ячейка", (v) => {
            block.rows[rIdx][cIdx] = v;
          })
        );
        tr.appendChild(td);
      });
      tbl.appendChild(tr);
    });
    wrap.appendChild(tbl);
    bodyEl.appendChild(wrap);

    const controls = document.createElement("div");
    controls.className = "inline-toolbar";
    controls.append(
      makeBtn("+ Строка", "btn btn-secondary btn-sm", () => {
        const cols = block.rows[0]?.length || 2;
        block.rows.push(Array(cols).fill(""));
        scheduleAutosave();
        renderBlocks();
      }),
      makeBtn("+ Столбец", "btn btn-secondary btn-sm", () => {
        block.rows.forEach((r) => r.push(""));
        scheduleAutosave();
        renderBlocks();
      }),
      makeBtn("- Строка", "btn btn-secondary btn-sm", () => {
        if (block.rows.length > 1) {
          block.rows.pop();
          scheduleAutosave();
          renderBlocks();
        }
      }),
      makeBtn("- Столбец", "btn btn-secondary btn-sm", () => {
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
    bodyEl.append(
      makeField("Файл из медиатеки", makeMediaPicker(t, block.media_id, (v) => (block.media_id = v))),
      makeField("Или HTTPS URL", makeInput(block.url, "https://...", (v) => (block.url = v))),
      makeField("Подпись", makeInput(block.caption, "Необязательно", (v) => (block.caption = v))),
      makeField("Источник / автор", makeInput(block.credit, "Необязательно", (v) => (block.credit = v)))
    );
    if (t === "photo" || t === "video") {
      const lbl = document.createElement("label");
      lbl.className = "toggle";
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
      sub.className = "card";
      sub.style.marginBottom = "4px";
      const row = document.createElement("div");
      row.className = "row-2";
      const allowedKinds = t === "slideshow" ? ["photo", "video"] : ["photo", "video", "audio", "document"];
      row.append(
        makeField(
          "Тип",
          makeSelect(
            allowedKinds.map((k) => ({ value: k, label: k })),
            item.kind || "photo",
            (v) => {
              item.kind = v;
              item.media_id = "";
              renderBlocks();
            }
          )
        ),
        makeField("Медиатека", makeMediaPicker(item.kind || "photo", item.media_id, (v) => (item.media_id = v)))
      );
      sub.append(
        row,
        makeField("Или HTTPS URL", makeInput(item.url, "https://...", (v) => (item.url = v))),
        makeBtn("Убрать элемент", "btn btn-danger btn-sm", () => {
          block.items.splice(idx, 1);
          scheduleAutosave();
          renderBlocks();
        })
      );
      bodyEl.appendChild(sub);
    });
    bodyEl.append(
      makeBtn("+ Добавить медиа", "btn btn-secondary btn-sm", () => {
        block.items.push({ kind: "photo", media_id: "", url: "", spoiler: false });
        scheduleAutosave();
        renderBlocks();
      }),
      makeField("Общая подпись", makeInput(block.caption, "Необязательно", (v) => (block.caption = v))),
      makeField("Автор", makeInput(block.credit, "Необязательно", (v) => (block.credit = v)))
    );
    return;
  }

  if (t === "map") {
    const row = document.createElement("div");
    row.className = "row-3";
    row.append(
      makeField("Широта", makeInput(block.lat, "43.2389", (v) => (block.lat = v), "number")),
      makeField("Долгота", makeInput(block.long, "76.8897", (v) => (block.long = v), "number")),
      makeField("Zoom", makeInput(block.zoom, "14", (v) => (block.zoom = v), "number"))
    );
    bodyEl.appendChild(row);
    return;
  }

  if (t === "buttons") {
    bodyEl.appendChild(
      makeField(
        "Выравнивание ряда",
        makeSelect(
          [
            { value: "left", label: "Слева" },
            { value: "center", label: "По центру" },
            { value: "right", label: "Справа" },
          ],
          block.align || "center",
          (v) => (block.align = v)
        )
      )
    );
    block.buttons = Array.isArray(block.buttons) ? block.buttons : [];
    block.buttons.forEach((btnCfg, idx) => {
      const box = document.createElement("div");
      box.className = "card";
      box.style.marginBottom = "4px";
      const row = document.createElement("div");
      row.className = "row-2";
      row.append(
        makeField(
          "Тип",
          makeSelect(
            [
              { value: "url", label: "Ссылка (URL)" },
              { value: "copy_text", label: "Копировать текст" },
              { value: "web_app", label: "Mini App (только ЛС)" },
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
              { value: "default", label: "Обычный" },
              { value: "primary", label: "Основной" },
              { value: "success", label: "Успех" },
              { value: "danger", label: "Акцент/Опасн." },
              { value: "link", label: "Ссылка" },
            ],
            btnCfg.style || "default",
            (v) => (btnCfg.style = v)
          )
        )
      );
      box.append(
        makeField("Текст кнопки", makeInput(btnCfg.text, "Подробнее", (v) => (btnCfg.text = v))),
        row,
        makeField("URL / текст / запрос", makeInput(btnCfg.value, "https://...", (v) => (btnCfg.value = v))),
        makeBtn("Удалить кнопку", "btn btn-danger btn-sm", () => {
          block.buttons.splice(idx, 1);
          scheduleAutosave();
          renderBlocks();
        })
      );
      bodyEl.appendChild(box);
    });
    bodyEl.appendChild(
      makeBtn("+ Добавить кнопку", "btn btn-secondary btn-sm", () => {
        block.buttons.push({ text: "Кнопка", button_type: "url", style: "default", value: "https://" });
        scheduleAutosave();
        renderBlocks();
      })
    );
    return;
  }

  if (t === "divider") {
    const note = document.createElement("div");
    note.className = "hint";
    note.textContent = "Горизонтальная линия (<hr/>)";
    bodyEl.appendChild(note);
    return;
  }

  if (t === "footer") {
    bodyEl.append(makeTextarea(block.text, "Подпись, дата, дисклеймер…", (v) => (block.text = v), { withToolbar: true }));
  }
}

function renderBlocks() {
  els.blocksContainer.innerHTML = "";
  const blocks = state.activeArticle?.blocks || [];

  blocks.forEach((block, index) => {
    const card = document.createElement("section");
    card.className = "block-card";

    const head = document.createElement("div");
    head.className = "block-head";

    const badge = document.createElement("span");
    badge.className = "block-type-badge";
    badge.textContent = `${index + 1}. ${getBlockLabel(block.type)}`;

    const controls = document.createElement("div");
    controls.className = "block-controls";

    const up = makeBtn("↑", "icon-btn", () => {
      if (index === 0) return;
      [blocks[index - 1], blocks[index]] = [blocks[index], blocks[index - 1]];
      scheduleAutosave();
      renderBlocks();
    });
    const down = makeBtn("↓", "icon-btn", () => {
      if (index >= blocks.length - 1) return;
      [blocks[index + 1], blocks[index]] = [blocks[index], blocks[index + 1]];
      scheduleAutosave();
      renderBlocks();
    });
    const del = makeBtn("✕", "icon-btn danger", () => {
      blocks.splice(index, 1);
      scheduleAutosave();
      renderBlocks();
    });
    controls.append(up, down, del);
    head.append(badge, controls);

    const body = document.createElement("div");
    body.style.display = "flex";
    body.style.flexDirection = "column";
    body.style.gap = "8px";
    renderBlockBody(block, body);

    card.append(head, body);
    els.blocksContainer.appendChild(card);
  });
}

function renderPalette() {
  els.blockPalette.innerHTML = "";
  for (const item of BLOCK_CATALOG) {
    const btn = makeBtn(`+ ${item.label}`, "palette-btn", () => {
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

async function refreshPreview() {
  if (!state.activeArticle) return;

  els.previewSurface.innerHTML = "";
  els.previewMetrics.innerHTML = "";
  els.previewWarnings.classList.add("hidden");

  const savedOk = await saveActiveArticle({ silent: true });
  if (!savedOk) {
    els.previewWarnings.textContent = "Не удалось сохранить черновик перед предпросмотром.";
    els.previewWarnings.classList.remove("hidden");
    return;
  }

  try {
    const res = await api.compileArticle(state.activeArticle.id, "channel");
    state.lastCompiledHtml = res.html;
    updateUsagePill(res.plain_text_len);

    [
      `Символов: ${res.plain_text_len} / ${state.limits.max_chars}`,
      `Блоков: ${res.block_count} / ${state.limits.max_blocks}`,
      `Медиа: ${res.media_count} / ${state.limits.max_media}`,
    ].forEach((txt) => {
      const chip = document.createElement("span");
      chip.className = "metric-chip";
      chip.textContent = txt;
      els.previewMetrics.appendChild(chip);
    });

    if (res.warnings?.length) {
      els.previewWarnings.textContent = res.warnings.join(" ");
      els.previewWarnings.classList.remove("hidden");
    }

    els.previewSurface.appendChild(renderSafePreviewHtml(res.html, state.media));
    els.compiledHtmlView.textContent = res.html;
  } catch (err) {
    els.previewWarnings.textContent = err.message;
    els.previewWarnings.classList.remove("hidden");
    els.compiledHtmlView.textContent = "";
  }
}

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
    els.publishedMeta.textContent = `Последняя публикация: канал ${state.activeArticle.published_channel_id}, msg #${state.activeArticle.published_message_id} (${dt})`;
  }

  els.channelsList.innerHTML = "";
  for (const ch of state.channels) {
    const row = document.createElement("div");
    row.className = "mini-item";
    const info = document.createElement("span");
    info.textContent = ch.username ? `${ch.title} (@${ch.username})` : ch.title;
    const del = makeBtn("Убрать", "btn btn-danger btn-sm", async () => {
      try {
        await api.deleteChannel(ch.chat_id);
        state.channels = state.channels.filter((c) => c.chat_id !== ch.chat_id);
        renderPublishView();
      } catch (err) {
        showToast(err.message, true);
      }
    });
    row.append(info, del);
    els.channelsList.appendChild(row);
  }
}

function renderMediaLibrary() {
  els.mediaList.innerHTML = "";
  if (!state.media.length) {
    const empty = document.createElement("div");
    empty.className = "hint";
    empty.textContent = "Медиатека пуста.";
    els.mediaList.appendChild(empty);
    return;
  }

  for (const item of state.media) {
    const card = document.createElement("div");
    card.className = "media-card";

    if (item.media_kind === "photo" && item.preview_url) {
      const img = document.createElement("img");
      img.className = "media-thumb";
      img.src = item.preview_url;
      img.alt = item.title;
      card.appendChild(img);
    } else {
      const ph = document.createElement("div");
      ph.className = "media-placeholder";
      ph.textContent = item.has_telegram_file_id ? `${item.media_kind} (TG)` : item.media_kind;
      card.appendChild(ph);
    }

    const title = document.createElement("div");
    title.className = "media-title";
    title.textContent = item.title;

    const actions = document.createElement("div");
    actions.style.display = "flex";
    actions.style.gap = "4px";
    actions.append(
      makeBtn("Вставить", "btn btn-primary btn-sm", () => {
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
        showToast("Медиаблок добавлен");
      }),
      makeBtn("✕", "btn btn-danger btn-sm", async () => {
        try {
          await api.deleteMedia(item.id);
          state.media = state.media.filter((m) => m.id !== item.id);
          renderMediaLibrary();
        } catch (err) {
          showToast(err.message, true);
        }
      })
    );
    card.append(title, actions);
    els.mediaList.appendChild(card);
  }
}

function bindEvents() {
  els.btnCreateArticle.addEventListener("click", createNewArticle);
  els.btnSaveNow.addEventListener("click", () => saveActiveArticle({ silent: false, force: true }));

  els.tabs.addEventListener("click", (e) => {
    const btn = e.target.closest(".tab");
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
      showToast("Rich HTML скопирован");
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
      showToast("Превью отправлено в личный чат с ботом");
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
      showToast("Статья опубликована в канал!");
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
      showToast("Опубликованный пост обновлён");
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
      showToast(`Канал «${res.channel.title}» подключён`);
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
      showToast("Файл загружен в медиатеку");
    } catch (err) {
      showToast(err.message, true);
    } finally {
      els.mediaFileInput.value = "";
    }
  });

  if (tg?.BackButton) {
    tg.BackButton.onClick(async () => {
      await saveActiveArticle({ silent: true });
      state.activeArticle = null;
      renderArticlesList();
      switchView("articles");
    });
  }
}

async function bootstrap() {
  if (tg) {
    tg.ready();
    tg.expand();
    applySafeAreas();
    tg.onEvent?.("safeAreaChanged", applySafeAreas);
    tg.onEvent?.("contentSafeAreaChanged", applySafeAreas);
  }

  renderPalette();
  bindEvents();

  try {
    const [meRes, articlesRes, channelsRes, mediaRes] = await Promise.all([
      api.getMe(),
      api.listArticles(),
      api.listChannels(),
      api.listMedia(),
    ]);
    state.user = meRes.user;
    state.limits = meRes.limits;
    state.articles = articlesRes.items;
    state.channels = channelsRes.items;
    state.media = mediaRes.items;
    renderArticlesList();
    updateUsagePill(0);
    switchView("articles");
  } catch (err) {
    setStatus("Ошибка авторизации");
    showToast(err.message, true);
    els.articlesList.innerHTML = "";
    const card = document.createElement("div");
    card.className = "card hint";
    card.textContent = "Откройте редактор внутри Telegram через кнопку бота.";
    els.articlesList.appendChild(card);
  }
}

bootstrap();