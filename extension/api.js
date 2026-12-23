// Thin HTTP client wrapping the local FastAPI backend.

const BACKEND_URL_KEY = "ytln_backend_url";
export const DEFAULT_BACKEND_URL = "http://127.0.0.1:8765";

export async function getBackendUrl() {
  try {
    if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
      const stored = await chrome.storage.local.get(BACKEND_URL_KEY);
      const raw = (stored[BACKEND_URL_KEY] || DEFAULT_BACKEND_URL).trim();
      return raw.replace(/\/+$/, "");
    }
  } catch (_err) {}
  return DEFAULT_BACKEND_URL;
}

export async function setBackendUrl(url) {
  const normalized = (url || DEFAULT_BACKEND_URL).trim().replace(/\/+$/, "");
  if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
    await chrome.storage.local.set({ [BACKEND_URL_KEY]: normalized });
  }
  return normalized;
}

async function request(path, options = {}) {
  const base = await getBackendUrl();
  const url = `${base}${path}`;
  const controller = new AbortController();
  const timeoutMs = options.timeoutMs || 60000;
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const headers = { ...(options.headers || {}) };
    if (options.body && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    const resp = await fetch(url, {
      method: options.method || "GET",
      headers,
      body: options.body ? JSON.stringify(options.body) : undefined,
      signal: controller.signal,
    });
    const contentType = resp.headers.get("content-type") || "";
    const data = contentType.includes("application/json")
      ? await resp.json()
      : await resp.text();
    if (!resp.ok) {
      const detail =
        data && typeof data === "object" && data.detail
          ? data.detail
          : `Request failed (${resp.status})`;
      throw new Error(detail);
    }
    return data;
  } catch (err) {
    if (err.name === "AbortError") {
      throw new Error("Request timed out. Is the local backend busy?");
    }
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

export const api = {
  health: () => request("/api/health", { timeoutMs: 6000 }),
  getSettings: () => request("/api/settings", { timeoutMs: 6000 }),
  updateSettings: (payload) =>
    request("/api/settings", { method: "POST", body: payload, timeoutMs: 8000 }),
  listVideos: () => request("/api/videos", { timeoutMs: 8000 }),
  indexVideo: (url, forceReindex = false) =>
    request("/api/videos/index", {
      method: "POST",
      body: { url, force_reindex: forceReindex },
      timeoutMs: 120000,
    }),
  startGenerate: (videoId, payload) =>
    request(`/api/videos/${encodeURIComponent(videoId)}/generate`, {
      method: "POST",
      body: payload,
      timeoutMs: 15000,
    }),
  getJob: (jobId) => request(`/api/jobs/${encodeURIComponent(jobId)}`, { timeoutMs: 8000 }),
  getChat: (videoId) =>
    request(`/api/videos/${encodeURIComponent(videoId)}/chat`, { timeoutMs: 10000 }),
  clearChat: (videoId) =>
    request(`/api/videos/${encodeURIComponent(videoId)}/chat`, {
      method: "DELETE",
      timeoutMs: 8000,
    }),
  sendChat: (videoId, question, forceLocal = false) =>
    request(`/api/videos/${encodeURIComponent(videoId)}/chat`, {
      method: "POST",
      body: { question, force_local: forceLocal },
      timeoutMs: 180000,
    }),
  fileUrl: async (videoId, filename, download = false) => {
    const base = await getBackendUrl();
    const qs = download ? "?download=true" : "";
    return `${base}/api/videos/${encodeURIComponent(videoId)}/files/${encodeURIComponent(filename)}${qs}`;
  },
};
