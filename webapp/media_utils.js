/** Клиентская оптимизация изображений перед загрузкой на сервер (ускоряет работу с телефона). */

const COMPRESSIBLE_MIME_TYPES = new Set(["image/jpeg", "image/png", "image/webp"]);
const MAX_DIMENSION_PX = 2048;
const SIZE_THRESHOLD_BYTES = 1.5 * 1024 * 1024;
const OUTPUT_QUALITY = 0.86;

function loadImageFromFile(file) {
  return new Promise((resolve, reject) => {
    const objectUrl = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(objectUrl);
      resolve(img);
    };
    img.onerror = (err) => {
      URL.revokeObjectURL(objectUrl);
      reject(err);
    };
    img.src = objectUrl;
  });
}

function canvasToBlob(canvas, mimeType, quality) {
  return new Promise((resolve) => {
    canvas.toBlob((blob) => resolve(blob), mimeType, quality);
  });
}

/**
 * Сжимает тяжёлые или слишком крупные изображения в WebP/JPEG.
 * Для видео, аудио, документов и небольших оптимизированных фото возвращает исходный файл.
 */
export async function optimizeImageForUpload(file) {
  if (!file || !COMPRESSIBLE_MIME_TYPES.has(file.type)) {
    return file;
  }

  let img;
  try {
    img = await loadImageFromFile(file);
  } catch {
    return file;
  }

  const needsResize = img.naturalWidth > MAX_DIMENSION_PX || img.naturalHeight > MAX_DIMENSION_PX;
  if (!needsResize && file.size <= SIZE_THRESHOLD_BYTES) {
    return file;
  }

  const scale = needsResize
    ? Math.min(MAX_DIMENSION_PX / img.naturalWidth, MAX_DIMENSION_PX / img.naturalHeight)
    : 1;
  const targetWidth = Math.max(1, Math.round(img.naturalWidth * scale));
  const targetHeight = Math.max(1, Math.round(img.naturalHeight * scale));

  const canvas = document.createElement("canvas");
  canvas.width = targetWidth;
  canvas.height = targetHeight;
  const ctx = canvas.getContext("2d");
  if (!ctx) return file;

  ctx.drawImage(img, 0, 0, targetWidth, targetHeight);

  // Для PNG сохраняем прозрачность через WebP; fallback на JPEG для старых WebView
  const preferredMime = file.type === "image/png" ? "image/webp" : "image/jpeg";
  let blob = await canvasToBlob(canvas, preferredMime, OUTPUT_QUALITY);
  if (!blob || blob.size >= file.size) {
    if (preferredMime !== "image/jpeg") {
      blob = await canvasToBlob(canvas, "image/jpeg", OUTPUT_QUALITY);
    }
  }
  if (!blob || blob.size >= file.size) {
    return file;
  }

  const ext = blob.type === "image/webp" ? ".webp" : ".jpg";
  const baseName = file.name.replace(/\.(jpe?g|png|webp)$/i, "") || "image";
  return new File([blob], `${baseName}${ext}`, { type: blob.type, lastModified: Date.now() });
}