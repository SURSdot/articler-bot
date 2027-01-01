/** Генератор нативного авто-оглавления (<a name="..."> + <a href="#...">) для лонгридов. */

const CYRILLIC_MAP = {
  а: "a", б: "b", в: "v", г: "g", д: "d", е: "e", ё: "yo", ж: "zh", з: "z",
  и: "i", й: "y", к: "k", л: "l", м: "m", н: "n", о: "o", п: "p", р: "r",
  с: "s", т: "t", у: "u", ф: "f", х: "h", ц: "ts", ч: "ch", ш: "sh", щ: "sch",
  ъ: "", ы: "y", ь: "", э: "e", ю: "yu", я: "ya",
};

const VALID_ANCHOR_RE = /^[A-Za-z0-9_-]{1,64}$/;
const MAX_SLUG_LEN = 48;

function stripHtmlTags(rawHtml) {
  const doc = new DOMParser().parseFromString(`<div>${rawHtml || ""}</div>`, "text/html");
  return (doc.body.textContent || "").replace(/\s+/g, " ").trim();
}

function escapeHtmlText(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

function slugifyHeading(plainText, usedSlugs) {
  const lower = String(plainText || "").toLowerCase();
  let translit = "";
  for (const ch of lower) {
    translit += Object.prototype.hasOwnProperty.call(CYRILLIC_MAP, ch) ? CYRILLIC_MAP[ch] : ch;
  }
  let base = translit
    .replace(/[^a-z0-9_-]+/g, "-")
    .replace(/-+/g, "-")
    .replace(/^[-_]+|[-_]+$/g, "")
    .slice(0, MAX_SLUG_LEN);

  if (!base || !VALID_ANCHOR_RE.test(base)) {
    base = "section";
  }

  let candidate = base;
  let counter = 2;
  while (usedSlugs.has(candidate)) {
    const suffix = `-${counter}`;
    candidate = `${base.slice(0, 64 - suffix.length)}${suffix}`;
    counter += 1;
  }
  usedSlugs.add(candidate);
  return candidate;
}

/**
 * Проставляет якоря всем заголовкам H2/H3 (исключая сам блок оглавления)
 * и вставляет или обновляет блок «Содержание» сразу после заголовка/обложки/лида.
 * Возвращает { blocks, count }.
 */
export function buildOrUpdateTableOfContents(sourceBlocks) {
  const blocks = sourceBlocks.filter(
    (b) => b?.role !== "toc_heading" && b?.role !== "toc_list"
  );

  const usedAnchors = new Set();
  for (const b of blocks) {
    if (b?.type === "heading" && b.anchor && VALID_ANCHOR_RE.test(b.anchor)) {
      usedAnchors.add(b.anchor);
    }
  }

  const entries = [];
  for (const b of blocks) {
    if (b?.type !== "heading") continue;
    const level = Number(b.level || 2);
    if (level !== 2 && level !== 3) continue;
    const plainTitle = stripHtmlTags(b.text);
    if (!plainTitle) continue;

    let anchor = String(b.anchor || "").trim();
    if (!VALID_ANCHOR_RE.test(anchor)) {
      anchor = slugifyHeading(plainTitle, usedAnchors);
      b.anchor = anchor;
    }

    const prefix = level === 3 ? "— " : "";
    entries.push(`${prefix}<a href="#${anchor}">${escapeHtmlText(plainTitle)}</a>`);
  }

  if (!entries.length) {
    return { blocks: sourceBlocks, count: 0 };
  }

  const tocHeading = {
    type: "heading",
    level: 2,
    text: "Содержание",
    anchor: "",
    role: "toc_heading",
  };
  const tocList = {
    type: "bullet_list",
    items: entries,
    role: "toc_list",
  };

  // Вставляем сразу после открывающих H1, обложки (photo) и первого лид-абзаца
  let insertAt = 0;
  if (blocks[insertAt]?.type === "heading" && Number(blocks[insertAt].level) === 1) {
    insertAt += 1;
  }
  if (blocks[insertAt]?.type === "photo") {
    insertAt += 1;
  }
  if (blocks[insertAt]?.type === "paragraph") {
    insertAt += 1;
  }

  const nextBlocks = [
    ...blocks.slice(0, insertAt),
    tocHeading,
    tocList,
    ...blocks.slice(insertAt),
  ];

  return { blocks: nextBlocks, count: entries.length };
}