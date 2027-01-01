/** Модульный контроллер FAQ для Mini App: ленивая загрузка из /api/faq, поиск, фильтры разделов и аккордеон. */

import { api } from "./api.js?v=13";

let categoriesCache = null;
let loadPromise = null;
let activeCategoryId = "all";
let searchQuery = "";
let initialized = false;
let onModalStateChange = null;

const el = {
  modal: null,
  closeBtn: null,
  searchInput: null,
  tabs: null,
  content: null,
};

function appendFormattedText(parent, rawText) {
  const lines = String(rawText ?? "").split("\n");
  lines.forEach((line, lineIdx) => {
    if (lineIdx > 0) parent.appendChild(document.createElement("br"));
    const parts = line.split(/(`[^`\n]+`)/g);
    for (const part of parts) {
      if (!part) continue;
      if (part.startsWith("`") && part.endsWith("`") && part.length >= 3) {
        const code = document.createElement("code");
        code.textContent = part.slice(1, -1);
        parent.appendChild(code);
      } else {
        parent.appendChild(document.createTextNode(part));
      }
    }
  });
}

function filterCategories(categories, catId, query) {
  const terms = String(query || "")
    .toLowerCase()
    .trim()
    .split(/\s+/)
    .filter((t) => t.length >= 2);

  const result = [];
  for (const cat of categories) {
    if (catId !== "all" && cat.id !== catId) continue;
    const catMeta = `${cat.title} ${cat.description}`.toLowerCase();
    const matchedItems = terms.length
      ? cat.items.filter((it) => {
          const haystack = `${catMeta} ${it.q} ${it.a}`.toLowerCase();
          return terms.every((term) => haystack.includes(term));
        })
      : cat.items;
    if (matchedItems.length) {
      result.push({ ...cat, items: matchedItems });
    }
  }
  return { result, isSearching: terms.length > 0 };
}

function renderTabs(categories) {
  el.tabs.innerHTML = "";
  const allCats = [{ id: "all", short_title: "Все" }, ...categories];
  for (const cat of allCats) {
    const btn = document.createElement("button");
    btn.type = "button";
    const active = cat.id === activeCategoryId;
    btn.className = `faq-tab${active ? " active" : ""}`;
    btn.setAttribute("role", "tab");
    btn.setAttribute("aria-selected", String(active));
    btn.textContent = cat.short_title || cat.title;
    btn.addEventListener("click", () => {
      activeCategoryId = cat.id;
      renderTabs(categories);
      renderBody(categories);
    });
    el.tabs.appendChild(btn);
  }
}

function renderBody(categories) {
  el.content.innerHTML = "";
  const { result, isSearching } = filterCategories(categories, activeCategoryId, searchQuery);

  if (!result.length) {
    const empty = document.createElement("p");
    empty.className = "section-hint";
    empty.style.margin = "8px 0 0";
    empty.textContent = "По вашему запросу ничего не найдено. Попробуйте другое слово.";
    el.content.appendChild(empty);
    return;
  }

  for (const cat of result) {
    const group = document.createElement("section");
    group.className = "faq-group";

    const head = document.createElement("div");
    head.className = "faq-group__head";
    const title = document.createElement("h3");
    title.className = "faq-group__title";
    title.textContent = cat.title;
    head.appendChild(title);
    if (cat.description) {
      const desc = document.createElement("p");
      desc.className = "faq-group__desc";
      desc.textContent = cat.description;
      head.appendChild(desc);
    }
    group.appendChild(head);

    for (const item of cat.items) {
      const details = document.createElement("details");
      details.className = "faq-item";
      if (isSearching) details.open = true;

      const summary = document.createElement("summary");
      summary.className = "faq-item__q";
      summary.textContent = item.q;

      const answer = document.createElement("div");
      answer.className = "faq-item__a";
      appendFormattedText(answer, item.a);

      details.append(summary, answer);
      group.appendChild(details);
    }
    el.content.appendChild(group);
  }
}

async function ensureLoaded() {
  if (categoriesCache) return categoriesCache;
  if (!loadPromise) {
    el.content.innerHTML = "";
    const loading = document.createElement("p");
    loading.className = "section-hint";
    loading.textContent = "Загружаем справку…";
    el.content.appendChild(loading);

    loadPromise = api
      .getFaq()
      .then((res) => {
        categoriesCache = Array.isArray(res.categories) ? res.categories : [];
        return categoriesCache;
      })
      .finally(() => {
        loadPromise = null;
      });
  }
  return loadPromise;
}

export function initFaqModal({ onStateChange } = {}) {
  if (initialized) return;
  initialized = true;
  onModalStateChange = onStateChange || null;

  el.modal = document.getElementById("faq-modal");
  el.closeBtn = document.getElementById("btn-close-faq");
  el.searchInput = document.getElementById("faq-search-input");
  el.tabs = document.getElementById("faq-category-tabs");
  el.content = document.getElementById("faq-content");
  if (!el.modal) return;

  el.closeBtn?.addEventListener("click", closeFaqModal);
  el.modal.addEventListener("click", (e) => {
    if (e.target.dataset?.closeModal === "faq") closeFaqModal();
  });
  el.searchInput?.addEventListener("input", () => {
    searchQuery = el.searchInput.value;
    if (categoriesCache) renderBody(categoriesCache);
  });
}

export function isFaqModalOpen() {
  return Boolean(el.modal && !el.modal.classList.contains("hidden"));
}

export async function openFaqModal() {
  if (!el.modal) return;
  el.modal.classList.remove("hidden");
  onModalStateChange?.(true);
  try {
    const categories = await ensureLoaded();
    if (!categories.some((c) => c.id === activeCategoryId)) activeCategoryId = "all";
    renderTabs(categories);
    renderBody(categories);
  } catch (err) {
    el.content.innerHTML = "";
    const p = document.createElement("p");
    p.className = "section-hint";
    p.textContent = err.message || "Не удалось загрузить FAQ.";
    el.content.appendChild(p);
  }
}

export function closeFaqModal() {
  if (!el.modal) return;
  el.modal.classList.add("hidden");
  onModalStateChange?.(false);
}