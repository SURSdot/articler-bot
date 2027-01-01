/** Генератор обложек на Canvas: швейцарские сетки, blur-фон фото и кастомное название канала/бренда. */

export const COVER_TEMPLATES = [
  { id: "monochrome-light", label: "Светлая бумага" },
  { id: "monochrome-dark", label: "Чёрный негатив" },
  { id: "split-grid", label: "Асимметрия 1/3" },
  { id: "photo-overlay", label: "Поверх фото" },
];

export const COVER_SIZES = [
  { id: "1280x720", label: "1280×720 (Статья 16:9)", width: 1280, height: 720 },
  { id: "960x540", label: "960×540 (BotFather)", width: 960, height: 540 },
  { id: "1080x1080", label: "1080×1080 (Квадрат)", width: 1080, height: 1080 },
];

const LOGO_URL = "Articler_Logo.svg?v=14";
const FONT_FAMILY = '"Articulat CF", "Helvetica Neue", Arial, sans-serif';
const LOGO_FONT_FAMILY = '"Akrobat", "Helvetica Neue", Arial, sans-serif';

let cachedLogoImg = null;

function loadImage(src) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => resolve(img);
    img.onerror = reject;
    img.src = src;
  });
}

async function getLogoImage() {
  if (cachedLogoImg) return cachedLogoImg;
  try {
    cachedLogoImg = await loadImage(LOGO_URL);
    return cachedLogoImg;
  } catch {
    return null;
  }
}

function drawTintedLogo(ctx, logoImg, x, y, size, tintColor) {
  if (!logoImg) return;
  const off = document.createElement("canvas");
  off.width = Math.max(1, Math.round(size));
  off.height = Math.max(1, Math.round(size));
  const octx = off.getContext("2d");
  if (!octx) return;
  octx.drawImage(logoImg, 0, 0, off.width, off.height);
  octx.globalCompositeOperation = "source-in";
  octx.fillStyle = tintColor;
  octx.fillRect(0, 0, off.width, off.height);
  ctx.drawImage(off, x, y, size, size);
}

function drawCoverBackgroundPhoto(ctx, photoImg, width, height, blurPx = 0) {
  const safeBlur = Math.max(0, Math.min(24, Number(blurPx) || 0));
  // Overscan компенсирует затемнение краёв при Gaussian blur
  const overscan = safeBlur * 2;
  const targetW = width + overscan * 2;
  const targetH = height + overscan * 2;

  const imgRatio = photoImg.naturalWidth / photoImg.naturalHeight;
  const targetRatio = targetW / targetH;
  let drawW = targetW;
  let drawH = targetH;
  let offsetX = -overscan;
  let offsetY = -overscan;
  if (imgRatio > targetRatio) {
    drawH = targetH;
    drawW = targetH * imgRatio;
    offsetX = -overscan + (targetW - drawW) / 2;
  } else {
    drawW = targetW;
    drawH = targetW / imgRatio;
    offsetY = -overscan + (targetH - drawH) / 2;
  }

  ctx.save();
  if (safeBlur > 0 && "filter" in ctx) {
    ctx.filter = `blur(${safeBlur}px)`;
  }
  ctx.drawImage(photoImg, offsetX, offsetY, drawW, drawH);
  ctx.restore();
}

function wrapTextLines(ctx, text, maxWidth) {
  const words = String(text || "").trim().split(/\s+/).filter(Boolean);
  if (!words.length) return [""];
  const lines = [];
  let current = words[0];
  for (let i = 1; i < words.length; i += 1) {
    const candidate = `${current} ${words[i]}`;
    if (ctx.measureText(candidate).width <= maxWidth) {
      current = candidate;
    } else {
      lines.push(current);
      current = words[i];
    }
  }
  lines.push(current);
  return lines;
}

function fitHeadline(ctx, text, maxWidth, maxHeight, initialSize, minSize, lineHeightRatio = 1.08) {
  let size = initialSize;
  while (size >= minSize) {
    ctx.font = `700 ${size}px ${FONT_FAMILY}`;
    const lines = wrapTextLines(ctx, text, maxWidth);
    const totalH = lines.length * size * lineHeightRatio;
    if (totalH <= maxHeight && lines.length <= 5) {
      return { size, lines, lineHeight: size * lineHeightRatio };
    }
    size -= 4;
  }
  ctx.font = `700 ${minSize}px ${FONT_FAMILY}`;
  return { size: minSize, lines: wrapTextLines(ctx, text, maxWidth).slice(0, 5), lineHeight: minSize * lineHeightRatio };
}

function drawBrandMark(ctx, { brandMode, brandText, logoImg, x, y, size, color, scale }) {
  if (brandMode === "none") return;
  if (brandMode === "custom") {
    const label = String(brandText || "").trim();
    if (!label) return;
    ctx.fillStyle = color;
    ctx.font = `700 ${Math.round(28 * scale)}px ${FONT_FAMILY}`;
    ctx.textBaseline = "middle";
    ctx.fillText(label, x, y + size / 2);
    return;
  }
  if (logoImg) {
    drawTintedLogo(ctx, logoImg, x, y, size, color);
  }
  ctx.fillStyle = color;
  ctx.font = `800 ${Math.round(32 * scale)}px ${LOGO_FONT_FAMILY}`;
  ctx.textBaseline = "middle";
  ctx.fillText("Articler", x + (logoImg ? size + Math.round(14 * scale) : 0), y + size / 2);
}

/** Отрисовывает обложку на canvas с поддержкой blur и кастомного бренда/канала. */
export async function renderCoverCanvas(canvas, options) {
  const {
    template = "monochrome-light",
    sizeId = "1280x720",
    title = "Заголовок статьи",
    rubric = "",
    meta = "",
    brandMode = "articler",
    brandText = "",
    blurPx = 0,
    photoImg = null,
  } = options || {};

  if (document.fonts?.ready) {
    await document.fonts.ready;
  }

  const sizeSpec = COVER_SIZES.find((s) => s.id === sizeId) || COVER_SIZES[0];
  const { width, height } = sizeSpec;
  canvas.width = width;
  canvas.height = height;

  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const scale = width / 1280;
  const pad = Math.round(72 * scale);
  const logoImg = brandMode === "articler" ? await getLogoImage() : null;
  const isSplit = template === "split-grid";
  const isDark = template === "monochrome-dark" || template === "photo-overlay";

  if (template === "photo-overlay") {
    ctx.fillStyle = "#121212";
    ctx.fillRect(0, 0, width, height);
    if (photoImg) {
      drawCoverBackgroundPhoto(ctx, photoImg, width, height, blurPx * scale);
      const grad = ctx.createLinearGradient(0, 0, 0, height);
      grad.addColorStop(0, "rgba(0,0,0,0.46)");
      grad.addColorStop(1, "rgba(0,0,0,0.84)");
      ctx.fillStyle = grad;
      ctx.fillRect(0, 0, width, height);
    }
  } else if (isSplit) {
    const leftW = Math.round(width * 0.32);
    ctx.fillStyle = "#000000";
    ctx.fillRect(0, 0, leftW, height);
    ctx.fillStyle = "#FFFFFF";
    ctx.fillRect(leftW, 0, width - leftW, height);

    drawBrandMark(ctx, {
      brandMode,
      brandText,
      logoImg,
      x: Math.round(pad * 0.8),
      y: pad,
      size: Math.round(36 * scale),
      color: "#FFFFFF",
      scale,
    });

    if (rubric.trim()) {
      ctx.fillStyle = "#FFFFFF";
      ctx.font = `600 ${Math.round(28 * scale)}px ${FONT_FAMILY}`;
      ctx.textBaseline = "top";
      wrapTextLines(ctx, rubric.trim(), leftW - Math.round(pad * 1.4)).slice(0, 3).forEach((ln, i) => {
        ctx.fillText(ln, Math.round(pad * 0.8), height - pad - Math.round(140 * scale) + i * Math.round(36 * scale));
      });
    }
    if (meta.trim()) {
      ctx.fillStyle = "#B3B3B3";
      ctx.font = `400 ${Math.round(20 * scale)}px ${FONT_FAMILY}`;
      ctx.textBaseline = "bottom";
      ctx.fillText(meta.trim(), Math.round(pad * 0.8), height - pad);
    }

    const rx = leftW + Math.round(pad * 0.85);
    const rw = width - rx - Math.round(pad * 0.85);
    ctx.fillStyle = "#000000";
    ctx.fillRect(rx, pad, rw, Math.max(2, Math.round(3 * scale)));

    const fitted = fitHeadline(ctx, title || "Заголовок статьи", rw, height - pad * 2 - Math.round(48 * scale), Math.round(92 * scale), Math.round(34 * scale));
    ctx.fillStyle = "#000000";
    ctx.textBaseline = "top";
    const startY = pad + Math.round(36 * scale);
    fitted.lines.forEach((ln, i) => ctx.fillText(ln, rx, startY + i * fitted.lineHeight));
    ctx.fillRect(rx, height - pad - Math.round(2 * scale), rw, Math.max(1, Math.round(2 * scale)));
    return;
  } else {
    ctx.fillStyle = isDark ? "#000000" : "#F7F7F7";
    ctx.fillRect(0, 0, width, height);
  }

  const fg = isDark ? "#FFFFFF" : "#000000";
  const fgMuted = isDark ? "#B8B8B8" : "#525252";
  const ruleColor = isDark ? "rgba(255,255,255,0.28)" : "rgba(0,0,0,0.2)";

  const logoSize = Math.round(36 * scale);
  drawBrandMark(ctx, { brandMode, brandText, logoImg, x: pad, y: pad, size: logoSize, color: fg, scale });

  if (rubric.trim()) {
    ctx.fillStyle = fgMuted;
    ctx.font = `600 ${Math.round(22 * scale)}px ${FONT_FAMILY}`;
    ctx.textBaseline = "middle";
    ctx.textAlign = "right";
    ctx.fillText(rubric.trim(), width - pad, pad + logoSize / 2);
    ctx.textAlign = "left";
  }

  const topRuleY = pad + logoSize + Math.round(24 * scale);
  ctx.fillStyle = fg;
  ctx.fillRect(pad, topRuleY, width - pad * 2, Math.max(2, Math.round(2 * scale)));

  const bottomZoneH = Math.round(68 * scale);
  const availH = height - topRuleY - pad - bottomZoneH - Math.round(36 * scale);
  const fitted = fitHeadline(ctx, title || "Заголовок статьи", width - pad * 2, availH, Math.round(98 * scale), Math.round(36 * scale));
  ctx.fillStyle = fg;
  ctx.textBaseline = "top";
  const textStartY = topRuleY + Math.round(42 * scale);
  fitted.lines.forEach((ln, i) => ctx.fillText(ln, pad, textStartY + i * fitted.lineHeight));

  const bottomRuleY = height - pad - Math.round(38 * scale);
  ctx.fillStyle = ruleColor;
  ctx.fillRect(pad, bottomRuleY, width - pad * 2, Math.max(1, Math.round(1.5 * scale)));

  if (meta.trim()) {
    ctx.fillStyle = fgMuted;
    ctx.font = `500 ${Math.round(22 * scale)}px ${FONT_FAMILY}`;
    ctx.textBaseline = "bottom";
    ctx.fillText(meta.trim(), pad, height - pad);
  }
}

export function canvasToPngFile(canvas, filename = "articler-cover.png") {
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => {
      if (!blob) { reject(new Error("Не удалось сформировать PNG обложки")); return; }
      resolve(new File([blob], filename, { type: "image/png", lastModified: Date.now() }));
    }, "image/png");
  });
}

export function loadPhotoFileForCover(file) {
  return new Promise((resolve, reject) => {
    const objectUrl = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => { URL.revokeObjectURL(objectUrl); resolve(img); };
    img.onerror = (err) => { URL.revokeObjectURL(objectUrl); reject(err); };
    img.src = objectUrl;
  });
}