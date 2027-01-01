/** Обёртка над fetch для общения с API (ui_mode, команды, ревью, комментарии, share-ссылки, FAQ, статьи, медиа). */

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
  getFaq: () => request("/api/faq"),
  getSettings: () => request("/api/settings"),
  updateSettings: (data) => request("/api/settings", { method: "PUT", body: JSON.stringify(data) }),
  setUiMode: (uiMode) => request("/api/ui-mode", { method: "PUT", body: JSON.stringify({ ui_mode: uiMode }) }),
  getCalendar: (startIso, endIso) => {
    const params = new URLSearchParams({ start: startIso, end: endIso });
    return request(`/api/calendar?${params.toString()}`);
  },
  listBookmarks: () => request("/api/bookmarks"),

  // Команды и роли
  listTeams: () => request("/api/teams"),
  createTeam: (title) => request("/api/teams", { method: "POST", body: JSON.stringify({ title }) }),
  getTeam: (teamId) => request(`/api/teams/${encodeURIComponent(teamId)}`),
  deleteTeam: (teamId) => request(`/api/teams/${encodeURIComponent(teamId)}`, { method: "DELETE" }),
  createTeamInvite: (teamId, role = "author") =>
    request(`/api/teams/${encodeURIComponent(teamId)}/invites`, { method: "POST", body: JSON.stringify({ role }) }),
  revokeTeamInvite: (token) => request(`/api/teams/invites/${encodeURIComponent(token)}`, { method: "DELETE" }),
  updateTeamMemberRole: (teamId, memberId, role) =>
    request(`/api/teams/${encodeURIComponent(teamId)}/members/${encodeURIComponent(memberId)}`, {
      method: "PUT",
      body: JSON.stringify({ role }),
    }),
  removeTeamMember: (teamId, memberId) =>
    request(`/api/teams/${encodeURIComponent(teamId)}/members/${encodeURIComponent(memberId)}`, { method: "DELETE" }),

  // Статьи, ревью, комментарии, share-превью
  listArticles: ({ limit = 50, offset = 0, status = "all", search = "", scope = "all", teamId = "" } = {}) => {
    const params = new URLSearchParams({ limit: String(limit), offset: String(offset), status, scope });
    if (search.trim()) params.set("search", search.trim());
    if (teamId) params.set("team_id", teamId);
    return request(`/api/articles?${params.toString()}`);
  },
  createArticle: (data) => request("/api/articles", { method: "POST", body: JSON.stringify(data) }),
  importNewArticle: (data) => request("/api/articles/import", { method: "POST", body: JSON.stringify(data) }),
  importIntoArticle: (id, data) =>
    request(`/api/articles/${encodeURIComponent(id)}/import`, { method: "POST", body: JSON.stringify(data) }),
  getArticle: (id) => request(`/api/articles/${encodeURIComponent(id)}`),
  getArticleAnalytics: (id) => request(`/api/articles/${encodeURIComponent(id)}/analytics`),
  updateArticle: (id, data) =>
    request(`/api/articles/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify(data) }),
  setArticleTeam: (id, teamId) =>
    request(`/api/articles/${encodeURIComponent(id)}/team`, {
      method: "PUT",
      body: JSON.stringify({ team_id: teamId || null }),
    }),
  submitReview: (id, payload = {}) =>
    request(`/api/articles/${encodeURIComponent(id)}/review/submit`, { method: "POST", body: JSON.stringify(payload) }),
  approveReview: (id) =>
    request(`/api/articles/${encodeURIComponent(id)}/review/approve`, { method: "POST" }),
  requestReviewChanges: (id, comment = "") =>
    request(`/api/articles/${encodeURIComponent(id)}/review/request-changes`, {
      method: "POST",
      body: JSON.stringify({ comment }),
    }),
  listComments: (id) => request(`/api/articles/${encodeURIComponent(id)}/comments`),
  createComment: (id, payload) =>
    request(`/api/articles/${encodeURIComponent(id)}/comments`, { method: "POST", body: JSON.stringify(payload) }),
  toggleCommentResolved: (commentId) =>
    request(`/api/comments/${encodeURIComponent(commentId)}/resolve`, { method: "POST" }),
  deleteComment: (commentId) =>
    request(`/api/comments/${encodeURIComponent(commentId)}`, { method: "DELETE" }),
  listShares: (id) => request(`/api/articles/${encodeURIComponent(id)}/shares`),
  createShare: (id, payload) =>
    request(`/api/articles/${encodeURIComponent(id)}/shares`, { method: "POST", body: JSON.stringify(payload) }),
  revokeShare: (token) => request(`/api/shares/${encodeURIComponent(token)}`, { method: "DELETE" }),

  deleteArticle: (id) => request(`/api/articles/${encodeURIComponent(id)}`, { method: "DELETE" }),
  restoreArticle: (id) => request(`/api/articles/${encodeURIComponent(id)}/restore`, { method: "POST" }),
  deleteArticlePermanent: (id) =>
    request(`/api/articles/${encodeURIComponent(id)}/permanent`, { method: "DELETE" }),
  duplicateArticle: (id) => request(`/api/articles/${encodeURIComponent(id)}/duplicate`, { method: "POST" }),
  listRevisions: (id) => request(`/api/articles/${encodeURIComponent(id)}/revisions`),
  createRevision: (id, reason = "manual") =>
    request(`/api/articles/${encodeURIComponent(id)}/revisions`, { method: "POST", body: JSON.stringify({ reason }) }),
  restoreRevision: (id, revId) =>
    request(`/api/articles/${encodeURIComponent(id)}/revisions/${encodeURIComponent(revId)}/restore`, { method: "POST" }),
  compileArticle: (id, target = "channel", channelId = null) =>
    request(`/api/articles/${encodeURIComponent(id)}/compile`, {
      method: "POST",
      body: JSON.stringify({ target, channel_id: channelId }),
    }),
  sendPreview: (id) => request(`/api/articles/${encodeURIComponent(id)}/preview`, { method: "POST" }),
  publishArticle: (id, payload) =>
    request(`/api/articles/${encodeURIComponent(id)}/publish`, { method: "POST", body: JSON.stringify(payload) }),
  unlinkPublication: (pubId) => request(`/api/publications/${encodeURIComponent(pubId)}`, { method: "DELETE" }),
  listScheduled: (articleId = "") => request(`/api/scheduled${articleId ? `?article_id=${encodeURIComponent(articleId)}` : ""}`),
  scheduleArticle: (id, payload) =>
    request(`/api/articles/${encodeURIComponent(id)}/schedule`, { method: "POST", body: JSON.stringify(payload) }),
  cancelScheduled: (scheduleId) => request(`/api/scheduled/${encodeURIComponent(scheduleId)}`, { method: "DELETE" }),
  listSnippets: (kind = "") => request(`/api/snippets${kind ? `?kind=${encodeURIComponent(kind)}` : ""}`),
  createSnippet: (data) => request("/api/snippets", { method: "POST", body: JSON.stringify(data) }),
  updateSnippet: (id, data) => request(`/api/snippets/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify(data) }),
  deleteSnippet: (id) => request(`/api/snippets/${encodeURIComponent(id)}`, { method: "DELETE" }),
  createArticleFromSnippet: (snippetId, title = "") =>
    request(`/api/articles/from-snippet/${encodeURIComponent(snippetId)}`, { method: "POST", body: JSON.stringify({ title }) }),
  listChannels: () => request("/api/channels"),
  connectChannel: (identifier) => request("/api/channels", { method: "POST", body: JSON.stringify({ identifier }) }),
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
  addEmojiPack: (url) => request("/api/emoji/packs", { method: "POST", body: JSON.stringify({ url }) }),
  deleteEmojiPack: (shortName) => request(`/api/emoji/packs/${encodeURIComponent(shortName)}`, { method: "DELETE" }),
};