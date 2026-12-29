/** Обёртка над fetch для общения с API с заголовком X-Telegram-Init-Data. */

const tg = window.Telegram?.WebApp;

function getInitData() {
  return tg?.initData || "";
}

async function request(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  headers["X-Telegram-Init-Data"] = getInitData();
  if (!(options.body instanceof FormData) && options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  const response = await fetch(path, { ...options, headers });
  let payload = {};
  try {
    payload = await response.json();
  } catch {
    payload = { ok: false, message: `Ошибка сервера (${response.status})` };
  }

  if (!response.ok || payload.ok === false) {
    const err = new Error(payload.message || `HTTP ${response.status}`);
    err.status = response.status;
    err.code = payload.error || "request_failed";
    throw err;
  }
  return payload;
}

export const api = {
  getMe: () => request("/api/me"),
  listArticles: (limit = 50, offset = 0) => request(`/api/articles?limit=${limit}&offset=${offset}`),
  createArticle: (data) => request("/api/articles", { method: "POST", body: JSON.stringify(data) }),
  importNewArticle: (data) => request("/api/articles/import", { method: "POST", body: JSON.stringify(data) }),
  importIntoArticle: (id, data) =>
    request(`/api/articles/${encodeURIComponent(id)}/import`, { method: "POST", body: JSON.stringify(data) }),
  getArticle: (id) => request(`/api/articles/${encodeURIComponent(id)}`),
  updateArticle: (id, data) =>
    request(`/api/articles/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify(data) }),
  deleteArticle: (id) => request(`/api/articles/${encodeURIComponent(id)}`, { method: "DELETE" }),
  duplicateArticle: (id) => request(`/api/articles/${encodeURIComponent(id)}/duplicate`, { method: "POST" }),
  compileArticle: (id, target = "channel") =>
    request(`/api/articles/${encodeURIComponent(id)}/compile`, {
      method: "POST",
      body: JSON.stringify({ target }),
    }),
  sendPreview: (id) => request(`/api/articles/${encodeURIComponent(id)}/preview`, { method: "POST" }),
  publishArticle: (id, payload) =>
    request(`/api/articles/${encodeURIComponent(id)}/publish`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listChannels: () => request("/api/channels"),
  connectChannel: (identifier) =>
    request("/api/channels", { method: "POST", body: JSON.stringify({ identifier }) }),
  deleteChannel: (chatId) => request(`/api/channels/${encodeURIComponent(chatId)}`, { method: "DELETE" }),
  listMedia: (limit = 50, offset = 0) => request(`/api/media?limit=${limit}&offset=${offset}`),
  uploadMedia: (file, title = "") => {
    const formData = new FormData();
    formData.append("file", file);
    formData.append("title", title);
    return request("/api/media/upload", { method: "POST", body: formData });
  },
  deleteMedia: (id) => request(`/api/media/${encodeURIComponent(id)}`, { method: "DELETE" }),
  listEmojiPacks: () => request("/api/emoji/packs"),
  addEmojiPack: (url) =>
    request("/api/emoji/packs", { method: "POST", body: JSON.stringify({ url }) }),
  deleteEmojiPack: (shortName) =>
    request(`/api/emoji/packs/${encodeURIComponent(shortName)}`, { method: "DELETE" }),
};