import { api, getBackendUrl, setBackendUrl } from "./api.js";
import { renderMarkdown } from "./markdown.js";
import { bindSystemThemeWatcher, loadTheme, saveTheme } from "./theme.js";

const FILE_META = {
  "notes.pdf": { label: "Study Notes (A4 PDF)", desc: "Book-style layout with clickable TOC & bookmarks" },
  "lecture.pdf": { label: "Lecture Slides (16:9 PDF)", desc: "PPT-style deck with key takeaways & visuals" },
  "notes.md": { label: "Markdown Notes", desc: "Portable textbook notes (notes.md)" },
  "image_prompts.md": { label: "Diagram Prompts", desc: "Visual prompt cards (image_prompts.md)" },
};

const state = {
  activeVideo: null,
  indexedIds: new Set(),
  videos: [],
  health: null,
  activeJobId: null,
  pollTimer: null,
  themeMode: "system",
  isSending: false,
};

const $ = (id) => document.getElementById(id);

let toastTimer = null;
function showToast(message, kind = "info") {
  const el = $("toast-banner");
  el.textContent = message;
  el.className = `toast-banner ${kind}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.classList.add("hidden");
  }, kind === "error" ? 5500 : 3600);
}

function escapeText(value) {
  return String(value || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

const IS_EMBEDDED = new URLSearchParams(window.location.search).get("embed") === "1";

function notifyHostTheme(effective) {
  if (!IS_EMBEDDED || !window.parent || window.parent === window) return;
  try {
    window.parent.postMessage(
      { source: "ytln-panel", type: "THEME_CHANGED", effective },
      "https://www.youtube.com"
    );
  } catch (_err) {}
}

function updateThemeControls(mode, effective) {
  state.themeMode = mode;
  notifyHostTheme(effective);
  document.querySelectorAll("[data-theme-choice]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.themeChoice === mode);
  });
  const icon = $("theme-icon");
  if (icon) {
    if (effective === "dark") {
      icon.innerHTML = '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>';
    } else {
      icon.innerHTML =
        '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>';
    }
  }
}

function switchTab(tabName) {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    const active = btn.dataset.tab === tabName;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `panel-${tabName}`);
  });
  if (tabName === "library") refreshLibrary();
  if (tabName === "settings") refreshHealthAndSettings();
}

function setActiveVideo(video) {
  state.activeVideo = video && video.videoId ? video : null;
  const titleEl = $("video-title");
  const subEl = $("video-sub");
  const thumbEl = $("video-thumb");
  const indexBtn = $("index-btn");
  const genBadge = $("gen-index-badge");

  if (!state.activeVideo) {
    titleEl.textContent = "No YouTube lecture detected";
    subEl.textContent = "Open a YouTube video or paste a link in Generate";
    thumbEl.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>';
    indexBtn.textContent = "Index";
    indexBtn.classList.remove("indexed");
    indexBtn.disabled = true;
    genBadge.textContent = "No video";
    genBadge.className = "badge subtle";
    return;
  }

  const { videoId, title, channel, thumbnailUrl } = state.activeVideo;
  titleEl.textContent = title || `YouTube Video (${videoId})`;
  subEl.textContent = channel || videoId;
  if (thumbnailUrl) {
    thumbEl.innerHTML = `<img src="${escapeText(thumbnailUrl)}" alt="" />`;
  }
  $("manual-url-input").value = state.activeVideo.url || `https://www.youtube.com/watch?v=${videoId}`;

  const isIndexed = state.indexedIds.has(videoId);
  indexBtn.disabled = false;
  indexBtn.textContent = isIndexed ? "Indexed" : "Index";
  indexBtn.classList.toggle("indexed", isIndexed);
  genBadge.textContent = isIndexed ? "Indexed & ready" : "Not indexed";
  genBadge.className = isIndexed ? "badge ok" : "badge subtle";
}

async function detectActiveTabVideo() {
  if (typeof chrome === "undefined" || !chrome.runtime || !chrome.runtime.sendMessage) {
    return;
  }
  try {
    const res = await chrome.runtime.sendMessage({ type: "GET_ACTIVE_VIDEO" });
    if (res && res.ok && res.video && res.video.videoId) {
      setActiveVideo(res.video);
      await loadChatForActiveVideo();
      await hydrateArtifactsForActiveVideo();
    } else if (!state.activeVideo) {
      setActiveVideo(null);
    }
  } catch (_err) {
    if (!state.activeVideo) setActiveVideo(null);
  }
}

async function refreshHealthAndSettings() {
  const dot = $("connection-dot");
  const text = $("connection-text");
  const grid = $("health-grid");
  $("backend-url-input").value = await getBackendUrl();

  try {
    const h = await api.health();
    state.health = h;
    dot.className = "status-dot online";
    text.textContent = h.gemini_configured ? `Online · ${h.gemini_model}` : "Online · Local Qwen fallback";

    const pills = [
      ["API", "OK", "ok"],
      ["Gemini", h.gemini_configured ? "Ready" : "No Key", h.gemini_configured ? "ok" : "warn"],
      ["Qwen Local", h.local_qwen_available ? "Found" : "Missing", h.local_qwen_available ? "ok" : "err"],
      ["CUDA GPU", h.cuda_available ? "Enabled" : "CPU", h.cuda_available ? "ok" : "warn"],
      ["Chrome PDF", h.chrome_pdf_available ? "Ready" : "Missing", h.chrome_pdf_available ? "ok" : "err"],
      ["Search", h.ddgs_available ? "ddgs" : "DDG HTTP", h.ddgs_available ? "ok" : "warn"],
    ];
    grid.innerHTML = pills
      .map(
        ([label, val, cls]) =>
          `<div class="health-pill"><strong>${escapeText(label)}</strong><span class="health-val ${cls}">${escapeText(val)}</span></div>`
      )
      .join("");

    const s = await api.getSettings();
    $("cfg-chunk-size").value = s.retrieval_chunk_size;
    $("cfg-chunk-overlap").value = s.retrieval_chunk_overlap;
    $("cfg-top-k").value = s.retrieval_top_k;
    $("cfg-gemini-budget").value = s.gemini_section_char_budget;
    $("cfg-qwen-budget").value = s.qwen_section_char_budget;
  } catch (_err) {
    dot.className = "status-dot offline";
    text.textContent = "Backend offline (127.0.0.1:8765)";
    grid.innerHTML =
      '<div class="health-pill"><strong>API</strong><span class="health-val err">Offline</span></div>';
  }
}

async function refreshLibrary() {
  const listEl = $("library-list");
  try {
    const data = await api.listVideos();
    state.videos = data.videos || [];
    state.indexedIds = new Set(state.videos.map((v) => v.video_id));
    if (state.activeVideo) setActiveVideo(state.activeVideo);
    renderLibraryList();
  } catch (err) {
    listEl.innerHTML = `<div class="card helper-text">Could not load library: ${escapeText(err.message)}</div>`;
  }
}

function renderLibraryList() {
  const listEl = $("library-list");
  const filter = ($("library-search").value || "").trim().toLowerCase();
  const filtered = state.videos.filter((v) => {
    if (!filter) return true;
    return (
      (v.title || "").toLowerCase().includes(filter) ||
      (v.author_name || "").toLowerCase().includes(filter) ||
      (v.video_id || "").toLowerCase().includes(filter)
    );
  });

  if (!filtered.length) {
    listEl.innerHTML =
      '<div class="card"><div class="helper-text">No indexed lectures yet. Click <strong>Index</strong> on any YouTube lecture to build your library.</div></div>';
    return;
  }

  listEl.innerHTML = "";
  for (const v of filtered) {
    const card = document.createElement("div");
    card.className = "lib-card";
    const files = v.available_files || [];
    const modelChip = v.last_model_used ? ` · ${escapeText(v.last_model_used)}` : "";
    card.innerHTML = `
      <div class="lib-top">
        <img class="lib-thumb" src="${escapeText(v.thumbnail_url || `https://i.ytimg.com/vi/${v.video_id}/hqdefault.jpg`)}" alt="" />
        <div class="lib-meta">
          <div class="lib-title">${escapeText(v.title)}</div>
          <div class="lib-sub">${escapeText(v.author_name)} · ${v.chunk_count || 0} chunks${modelChip}</div>
        </div>
      </div>
      <div class="lib-actions">
        <button type="button" class="mini-btn" data-switch-id="${escapeText(v.video_id)}">Open in Chat</button>
        ${files
          .filter((f) => FILE_META[f])
          .map(
            (f) =>
              `<button type="button" class="mini-btn" data-open-video="${escapeText(v.video_id)}" data-open-file="${escapeText(f)}">${escapeText(f)}</button>`
          )
          .join("")}
      </div>
    `;
    listEl.appendChild(card);
  }

  listEl.querySelectorAll("[data-switch-id]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const target = state.videos.find((item) => item.video_id === btn.dataset.switchId);
      if (!target) return;
      setActiveVideo({
        videoId: target.video_id,
        url: target.url,
        title: target.title,
        channel: target.author_name,
        thumbnailUrl: target.thumbnail_url,
      });
      await loadChatForActiveVideo();
      await hydrateArtifactsForActiveVideo();
      switchTab("chat");
    });
  });

  listEl.querySelectorAll("[data-open-file]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const url = await api.fileUrl(btn.dataset.openVideo, btn.dataset.openFile, false);
      openUrl(url);
    });
  });
}

function openUrl(url) {
  if (typeof chrome !== "undefined" && chrome.tabs && chrome.tabs.create) {
    chrome.tabs.create({ url });
  } else {
    window.open(url, "_blank", "noopener");
  }
}

async function indexVideoByUrl(rawUrl, { silent = false } = {}) {
  const url = (rawUrl || (state.activeVideo && state.activeVideo.url) || "").trim();
  if (!url) {
    showToast("Open a YouTube lecture or paste a URL first.", "error");
    return null;
  }

  const indexBtn = $("index-btn");
  const manualBtn = $("manual-index-btn");
  indexBtn.disabled = true;
  manualBtn.disabled = true;
  indexBtn.textContent = "Indexing...";

  try {
    const res = await api.indexVideo(url, false);
    state.indexedIds.add(res.video_id);
    setActiveVideo({
      videoId: res.video_id,
      url: res.metadata.url,
      title: res.metadata.title,
      channel: res.metadata.author_name,
      thumbnailUrl: res.metadata.thumbnail_url,
    });
    if (!silent) {
      showToast(res.message || "Video indexed!", "ok");
    }
    await refreshLibrary();
    await loadChatForActiveVideo();
    await hydrateArtifactsForActiveVideo();
    return res.metadata;
  } catch (err) {
    const msg = err.message || "Failed to index video.";
    showToast(msg, "error");
    if (/no captions/i.test(msg)) {
      const genBadge = $("gen-index-badge");
      genBadge.textContent = "No captions";
      genBadge.className = "badge subtle";
      indexBtn.textContent = "No captions";
    } else {
      indexBtn.textContent = "Index";
    }
    return null;
  } finally {
    indexBtn.disabled = false;
    manualBtn.disabled = false;
  }
}

// ---------------------------------------------------------------------------
// Chat UI
// ---------------------------------------------------------------------------

function appendMessage(msg) {
  const container = $("chat-messages");
  const empty = $("chat-empty");
  if (empty) empty.classList.add("hidden");

  const wrapper = document.createElement("div");
  wrapper.className = `msg ${msg.role}`;

  if (msg.role === "user") {
    wrapper.innerHTML = `<div class="msg-bubble">${escapeText(msg.content)}</div>`;
  } else {
    const isLocal = (msg.model_used || "").toLowerCase().includes("qwen");
    const citationsHtml =
      msg.citations && msg.citations.length
        ? `<details class="citations-box">
            <summary>${msg.citations.length} transcript citations</summary>
            ${msg.citations
              .slice(0, 5)
              .map(
                (c) =>
                  `<div class="citation-item"><button type="button" class="ts-pill" data-seek-seconds="${Number(c.start_time) || 0}">${escapeText(c.timestamp_label)}</button> ${escapeText((c.text || "").slice(0, 170))}...</div>`
              )
              .join("")}
          </details>`
        : "";
    wrapper.innerHTML = `
      <div class="msg-bubble">
        <div class="md-body">${renderMarkdown(msg.content)}</div>
        ${citationsHtml}
      </div>
      <div class="msg-meta">
        <span class="model-badge ${isLocal ? "local" : ""}">${escapeText(msg.model_used || "AI")}</span>
        <button type="button" class="copy-btn" title="Copy reply">Copy</button>
      </div>
    `;

    const copyBtn = wrapper.querySelector(".copy-btn");
    copyBtn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(msg.content);
        copyBtn.textContent = "Copied!";
        setTimeout(() => (copyBtn.textContent = "Copy"), 1300);
      } catch (_err) {
        showToast("Clipboard permission unavailable.", "error");
      }
    });
  }

  // Bind clickable timestamp seek pills
  wrapper.querySelectorAll("[data-seek-seconds]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const seconds = Number(btn.dataset.seekSeconds) || 0;
      await seekYouTube(seconds);
    });
  });

  container.appendChild(wrapper);
  container.scrollTop = container.scrollHeight;
}

async function seekYouTube(seconds) {
  if (typeof chrome === "undefined" || !chrome.runtime || !chrome.runtime.sendMessage) {
    showToast(`Timestamp: ${Math.floor(seconds)}s`, "info");
    return;
  }
  try {
    const res = await chrome.runtime.sendMessage({
      type: "SEEK_ACTIVE_VIDEO",
      seconds,
      videoId: state.activeVideo ? state.activeVideo.videoId : null,
    });
    if (!res || !res.ok) {
      showToast((res && res.error) || "Open the lecture tab on YouTube to jump.", "error");
    }
  } catch (err) {
    showToast(err.message || "Could not seek YouTube player.", "error");
  }
}

async function loadChatForActiveVideo() {
  const container = $("chat-messages");
  const statusEl = $("chat-status");
  container.querySelectorAll(".msg").forEach((el) => el.remove());

  if (!state.activeVideo || !state.indexedIds.has(state.activeVideo.videoId)) {
    $("chat-empty").classList.remove("hidden");
    statusEl.textContent = state.activeVideo ? "Click Index to enable Q&A" : "No active video";
    return;
  }

  statusEl.textContent = `Indexed · ${state.activeVideo.videoId}`;
  try {
    const data = await api.getChat(state.activeVideo.videoId);
    const messages = data.messages || [];
    if (!messages.length) {
      $("chat-empty").classList.remove("hidden");
      return;
    }
    $("chat-empty").classList.add("hidden");
    messages.forEach((m) => appendMessage(m));
  } catch (_err) {
    $("chat-empty").classList.remove("hidden");
  }
}

async function handleSendQuestion(questionText) {
  if (state.isSending) return;
  const question = (questionText || "").trim();
  if (!question) return;

  if (!state.activeVideo) {
    showToast("Open a YouTube lecture first.", "error");
    return;
  }
  if (!state.indexedIds.has(state.activeVideo.videoId)) {
    const indexed = await indexVideoByUrl(state.activeVideo.url, { silent: true });
    if (!indexed) return;
  }

  state.isSending = true;
  $("chat-send-btn").disabled = true;
  $("chat-input").value = "";
  $("chat-input").style.height = "auto";
  appendMessage({ role: "user", content: question });

  const typingEl = document.createElement("div");
  typingEl.className = "msg assistant";
  typingEl.innerHTML =
    '<div class="msg-bubble"><div class="typing-dots"><span></span><span></span><span></span></div></div>';
  $("chat-messages").appendChild(typingEl);
  $("chat-messages").scrollTop = $("chat-messages").scrollHeight;

  try {
    const forceLocal = $("chat-force-local").checked;
    const res = await api.sendChat(state.activeVideo.videoId, question, forceLocal);
    typingEl.remove();
    appendMessage({
      role: "assistant",
      content: res.answer,
      model_used: res.fallback_used ? `${res.model_used} (fallback)` : res.model_used,
      citations: res.citations || [],
    });
  } catch (err) {
    typingEl.remove();
    showToast(err.message || "Chat request failed.", "error");
  } finally {
    state.isSending = false;
    $("chat-send-btn").disabled = false;
  }
}

// ---------------------------------------------------------------------------
// Generate Tab & Live Progress Polling
// ---------------------------------------------------------------------------

function renderProgress(job) {
  $("progress-card").classList.remove("hidden");
  $("progress-title").textContent =
    job.status === "completed"
      ? "Study materials ready!"
      : job.status === "failed"
        ? "Generation failed"
        : job.message || "Generating...";
  $("progress-pct").textContent = `${job.progress || 0}%`;
  $("progress-fill").style.width = `${job.progress || 0}%`;

  const stepper = $("progress-stepper");
  stepper.innerHTML = (job.stages || [])
    .map((st) => {
      const symbol = st.status === "done" ? "✓" : st.status === "error" ? "!" : "";
      return `<div class="step-item ${escapeText(st.status)}"><span class="step-dot">${symbol}</span><span>${escapeText(st.label)}</span></div>`;
    })
    .join("");

  const logsBox = $("progress-logs");
  logsBox.innerHTML = (job.logs || []).map((ln) => `<div>&rsaquo; ${escapeText(ln)}</div>`).join("");
  logsBox.scrollTop = logsBox.scrollHeight;
}

async function renderArtifacts(videoId, filenames, modelLabel = "") {
  const card = $("artifacts-card");
  const list = $("artifact-list");
  const visible = (filenames || []).filter((f) => FILE_META[f]);
  if (!visible.length) {
    card.classList.add("hidden");
    return;
  }
  card.classList.remove("hidden");
  $("artifacts-model-badge").textContent = modelLabel || "Ready";
  list.innerHTML = "";

  for (const fname of visible) {
    const meta = FILE_META[fname];
    const openLink = await api.fileUrl(videoId, fname, false);
    const dlLink = await api.fileUrl(videoId, fname, true);
    const row = document.createElement("div");
    row.className = "artifact-row";
    row.innerHTML = `
      <div class="artifact-info">
        <div class="artifact-name">${escapeText(meta.label)}</div>
        <div class="artifact-desc">${escapeText(meta.desc)}</div>
      </div>
      <div class="artifact-actions">
        <button type="button" class="mini-btn" data-open="${escapeText(openLink)}">Open</button>
        <a class="mini-btn" href="${escapeText(dlLink)}" download>Save</a>
      </div>
    `;
    row.querySelector("[data-open]").addEventListener("click", () => openUrl(openLink));
    list.appendChild(row);
  }
}

async function hydrateArtifactsForActiveVideo() {
  if (!state.activeVideo) {
    $("artifacts-card").classList.add("hidden");
    return;
  }
  const match = state.videos.find((v) => v.video_id === state.activeVideo.videoId);
  if (match && match.available_files && match.available_files.length) {
    await renderArtifacts(match.video_id, match.available_files, match.last_model_used || "Ready");
  } else {
    $("artifacts-card").classList.add("hidden");
  }
}

async function pollJob(jobId, videoId) {
  clearInterval(state.pollTimer);
  const check = async () => {
    try {
      const job = await api.getJob(jobId);
      renderProgress(job);
      if (job.status === "completed") {
        clearInterval(state.pollTimer);
        state.activeJobId = null;
        $("generate-btn").disabled = false;
        showToast(`Done with ${job.model_used || "AI"}!`, "ok");
        await refreshLibrary();
        await renderArtifacts(videoId, Object.keys(job.files || {}), job.model_used || "Ready");
      } else if (job.status === "failed") {
        clearInterval(state.pollTimer);
        state.activeJobId = null;
        $("generate-btn").disabled = false;
        showToast(job.error || "Generation failed.", "error");
      }
    } catch (err) {
      clearInterval(state.pollTimer);
      $("generate-btn").disabled = false;
      showToast(err.message || "Lost connection while polling job.", "error");
    }
  };
  await check();
  state.pollTimer = setInterval(check, 1200);
}

async function handleGenerate() {
  const manualUrl = ($("manual-url-input").value || "").trim();
  let targetId = state.activeVideo ? state.activeVideo.videoId : null;

  if (!targetId || (manualUrl && !manualUrl.includes(targetId))) {
    const indexed = await indexVideoByUrl(manualUrl, { silent: true });
    if (!indexed) return;
    targetId = indexed.video_id;
  } else if (!state.indexedIds.has(targetId)) {
    const indexed = await indexVideoByUrl(state.activeVideo.url, { silent: true });
    if (!indexed) return;
    targetId = indexed.video_id;
  }

  $("generate-btn").disabled = true;
  try {
    const start = await api.startGenerate(targetId, {
      include_web_search: $("opt-web-search").checked,
      include_images: $("opt-images").checked,
      force_local: $("opt-force-local").checked,
      pdf_theme: $("opt-pdf-theme").value,
    });
    state.activeJobId = start.job_id;
    await pollJob(start.job_id, targetId);
  } catch (err) {
    $("generate-btn").disabled = false;
    showToast(err.message || "Could not start generation job.", "error");
  }
}

// ---------------------------------------------------------------------------
// Initialization & Event Listeners
// ---------------------------------------------------------------------------

function bindEvents() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  $("refresh-video-btn").addEventListener("click", async () => {
    await refreshHealthAndSettings();
    await refreshLibrary();
    await detectActiveTabVideo();
  });

  $("theme-cycle-btn").addEventListener("click", async () => {
    const order = ["system", "light", "dark"];
    const next = order[(order.indexOf(state.themeMode) + 1) % order.length];
    const applied = await saveTheme(next);
    updateThemeControls(applied.mode, applied.effective);
  });

  document.querySelectorAll("[data-theme-choice]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const applied = await saveTheme(btn.dataset.themeChoice);
      updateThemeControls(applied.mode, applied.effective);
    });
  });

  $("index-btn").addEventListener("click", () => indexVideoByUrl());
  $("manual-index-btn").addEventListener("click", () => indexVideoByUrl($("manual-url-input").value));
  $("generate-btn").addEventListener("click", handleGenerate);

  $("chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    handleSendQuestion($("chat-input").value);
  });

  $("chat-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSendQuestion($("chat-input").value);
    }
  });

  $("chat-input").addEventListener("input", () => {
    const ta = $("chat-input");
    ta.style.height = "auto";
    ta.style.height = `${Math.min(ta.scrollHeight, 96)}px`;
  });

  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => handleSendQuestion(chip.dataset.prompt));
  });

  $("clear-chat-btn").addEventListener("click", async () => {
    if (!state.activeVideo) return;
    try {
      await api.clearChat(state.activeVideo.videoId);
      await loadChatForActiveVideo();
      showToast("Chat history cleared.", "ok");
    } catch (err) {
      showToast(err.message || "Could not clear chat.", "error");
    }
  });

  $("library-search").addEventListener("input", renderLibraryList);
  $("library-refresh-btn").addEventListener("click", refreshLibrary);

  $("save-backend-btn").addEventListener("click", async () => {
    await setBackendUrl($("backend-url-input").value);
    await refreshHealthAndSettings();
    await refreshLibrary();
    showToast("Backend URL updated.", "ok");
  });

  $("save-settings-btn").addEventListener("click", async () => {
    try {
      await api.updateSettings({
        retrieval_chunk_size: Number($("cfg-chunk-size").value),
        retrieval_chunk_overlap: Number($("cfg-chunk-overlap").value),
        retrieval_top_k: Number($("cfg-top-k").value),
        gemini_section_char_budget: Number($("cfg-gemini-budget").value),
        qwen_section_char_budget: Number($("cfg-qwen-budget").value),
      });
      showToast("Settings saved to backend!", "ok");
    } catch (err) {
      showToast(err.message || "Failed to save settings.", "error");
    }
  });

  if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.onMessage) {
    chrome.runtime.onMessage.addListener((message) => {
      if (message && message.type === "VIDEO_CHANGED" && message.video) {
        setActiveVideo(message.video);
        loadChatForActiveVideo();
        hydrateArtifactsForActiveVideo();
      }
    });
  }

  // Receive SPA video updates relayed from the parent YouTube host when embedded.
  window.addEventListener("message", (event) => {
    if (!IS_EMBEDDED || event.source !== window.parent) return;
    const data = event.data;
    if (data && data.source === "ytln-host" && data.type === "VIDEO_CHANGED" && data.video) {
      setActiveVideo(data.video);
      loadChatForActiveVideo();
      hydrateArtifactsForActiveVideo();
    }
  });
}

async function init() {
  const theme = await loadTheme();
  updateThemeControls(theme.mode, theme.effective);
  bindSystemThemeWatcher((applied) => updateThemeControls(applied.mode, applied.effective));
  bindEvents();
  if (IS_EMBEDDED && window.parent && window.parent !== window) {
    try {
      window.parent.postMessage({ source: "ytln-panel", type: "PANEL_READY" }, "https://www.youtube.com");
    } catch (_err) {}
  }
  await refreshHealthAndSettings();
  await refreshLibrary();
  await detectActiveTabVideo();
}

init();
