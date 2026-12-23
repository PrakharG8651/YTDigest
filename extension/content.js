// Content script: detects YouTube video ID across SPA navigation, seeks player timestamps,
// and mounts the existing extension UI inside an isolated Shadow-DOM host (docked in #secondary
// over "Up Next" suggested videos, or detached as a draggable/resizable floating window).

(() => {
  const HOST_ID = "yt-lecture-notes-host";
  const SPACER_ID = "yt-lecture-notes-spacer";
  const STATE_KEY = "ytln_overlay_state";
  const THEME_KEY = "ytln_theme";
  const EXT_ORIGIN = chrome.runtime.getURL("").replace(/\/$/, "");
  const IFRAME_SRC = chrome.runtime.getURL("sidepanel.html?embed=1");
  const LOGO_SRC = chrome.runtime.getURL("icons/icon48.png");

  // Clean up any stale instance after an extension reload / lazy re-injection.
  const previousHost = document.getElementById(HOST_ID);
  if (previousHost) {
    previousHost.remove();
  }
  const previousSpacer = document.getElementById(SPACER_ID);
  if (previousSpacer) {
    previousSpacer.remove();
  }

  let lastVideoId = null;
  let hostEl = null;
  let spacerEl = null;
  let shadowRoot = null;
  let containerEl = null;
  let pillEl = null;
  let iframeEl = null;
  let iframeReady = false;
  let dockBtnEl = null;
  let modeBadgeEl = null;
  let theaterObserver = null;
  let railResizeObserver = null;
  let mountRetryTimer = null;
  let dockRafId = null;

  const DEFAULT_OVERLAY = {
    open: false,
    mode: "docked", // "docked" | "floating"
    left: null,
    top: 76,
    width: 400,
    height: 620,
  };

  let overlayState = { ...DEFAULT_OVERLAY };
  let effectiveTheme = "dark";
  let isInteracting = false;

  // ------------------------------------------------------------------
  // YouTube Video Detection & Seeking
  // ------------------------------------------------------------------

  function parseVideoIdFromLocation() {
    try {
      const url = new URL(window.location.href);
      if (url.pathname === "/watch") {
        return url.searchParams.get("v");
      }
      const shortsMatch = url.pathname.match(/^\/shorts\/([A-Za-z0-9_-]{11})/);
      if (shortsMatch) return shortsMatch[1];
      const liveMatch = url.pathname.match(/^\/live\/([A-Za-z0-9_-]{11})/);
      if (liveMatch) return liveMatch[1];
      return null;
    } catch (_e) {
      return null;
    }
  }

  function isWatchPage() {
    return window.location.pathname === "/watch" && Boolean(parseVideoIdFromLocation());
  }

  function isTheaterMode() {
    const flexy = document.querySelector("ytd-watch-flexy");
    return Boolean(flexy && flexy.hasAttribute("theater"));
  }

  function readVideoInfo() {
    const videoId = parseVideoIdFromLocation();
    if (!videoId) {
      return { videoId: null, url: window.location.href, title: "", channel: "" };
    }
    const titleEl =
      document.querySelector("h1.ytd-watch-metadata yt-formatted-string") ||
      document.querySelector("#title h1 yt-formatted-string") ||
      document.querySelector("h1.title");
    const channelEl =
      document.querySelector("ytd-channel-name a") ||
      document.querySelector("#owner #channel-name a");
    const rawTitle = (titleEl && titleEl.textContent ? titleEl.textContent : document.title)
      .replace(/\s*-\s*YouTube$/i, "")
      .trim();
    const channel = channelEl && channelEl.textContent ? channelEl.textContent.trim() : "";

    return {
      videoId,
      url: `https://www.youtube.com/watch?v=${videoId}`,
      title: rawTitle || `YouTube Video (${videoId})`,
      channel,
      thumbnailUrl: `https://i.ytimg.com/vi/${videoId}/hqdefault.jpg`,
    };
  }

  function postToIframe(payload) {
    if (!iframeEl || !iframeReady || !iframeEl.contentWindow) return;
    try {
      iframeEl.contentWindow.postMessage({ source: "ytln-host", ...payload }, EXT_ORIGIN);
    } catch (_err) {
      // Ignore transient navigation errors.
    }
  }

  function notifyVideoChanged(force = false) {
    const info = readVideoInfo();
    if (force || info.videoId !== lastVideoId) {
      lastVideoId = info.videoId;
      postToIframe({ type: "VIDEO_CHANGED", video: info });
      try {
        chrome.runtime.sendMessage({ type: "VIDEO_CHANGED", video: info });
      } catch (_err) {
        // Side panel / background listener may be closed; ignore cleanly.
      }
    }
  }

  function showSeekToast(label) {
    const existing = document.getElementById("yt-lecture-notes-toast");
    if (existing) existing.remove();
    const toast = document.createElement("div");
    toast.id = "yt-lecture-notes-toast";
    toast.textContent = `Jumped to ${label}`;
    Object.assign(toast.style, {
      position: "fixed",
      bottom: "84px",
      right: "28px",
      zIndex: "2147483647",
      background: "rgba(13, 14, 19, 0.94)",
      color: "#f5f6fa",
      padding: "8px 14px",
      borderRadius: "999px",
      fontSize: "13px",
      fontWeight: "600",
      fontFamily: "system-ui, -apple-system, sans-serif",
      boxShadow: "0 10px 28px rgba(211, 49, 132, 0.28)",
      border: "1px solid rgba(211, 49, 132, 0.55)",
      pointerEvents: "none",
      transition: "opacity 0.25s ease",
    });
    document.body.appendChild(toast);
    setTimeout(() => {
      toast.style.opacity = "0";
      setTimeout(() => toast.remove(), 260);
    }, 1500);
  }

  function formatSeconds(sec) {
    const total = Math.max(0, Math.floor(sec));
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    if (h > 0) {
      return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
    }
    return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  }

  // ------------------------------------------------------------------
  // Persistence & Theme Sync
  // ------------------------------------------------------------------

  function resolveTheme(mode) {
    if (mode === "light" || mode === "dark") return mode;
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches
      ? "dark"
      : "light";
  }

  function applyHostTheme(themeName) {
    effectiveTheme = themeName === "light" ? "light" : "dark";
    if (hostEl) {
      hostEl.setAttribute("data-theme", effectiveTheme);
    }
  }

  function saveOverlayState() {
    try {
      chrome.storage.local.set({ [STATE_KEY]: overlayState });
    } catch (_err) {}
  }

  function loadInitialPrefs() {
    return new Promise((resolve) => {
      try {
        chrome.storage.local.get([STATE_KEY, THEME_KEY], (res) => {
          if (res && res[STATE_KEY] && typeof res[STATE_KEY] === "object") {
            overlayState = { ...DEFAULT_OVERLAY, ...res[STATE_KEY] };
          }
          effectiveTheme = resolveTheme((res && res[THEME_KEY]) || "system");
          resolve();
        });
      } catch (_err) {
        resolve();
      }
    });
  }

  // ------------------------------------------------------------------
  // Shadow-DOM Docked / Floating Overlay
  // ------------------------------------------------------------------

  function findSecondaryRail() {
    const candidates = [
      document.querySelector("ytd-watch-flexy #secondary-inner"),
      document.querySelector("ytd-watch-flexy #secondary"),
      document.querySelector("#secondary-inner"),
      document.querySelector("#secondary"),
    ];
    for (const el of candidates) {
      if (!el) continue;
      const rect = el.getBoundingClientRect();
      const style = window.getComputedStyle(el);
      if (style.display !== "none" && style.visibility !== "hidden" && rect.width >= 260) {
        return el;
      }
    }
    return null;
  }

  function shouldFloatNow() {
    if (overlayState.mode === "floating") return true;
    if (!isWatchPage()) return true;
    if (isTheaterMode()) return true;
    return !findSecondaryRail();
  }

  function clampBounds(left, top, width, height) {
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const margin = 12;
    const safeW = Math.max(320, Math.min(Math.round(width), vw - margin * 2, 720));
    const safeH = Math.max(380, Math.min(Math.round(height), vh - margin * 2, 920));
    const rawLeft = left === null || Number.isNaN(left) ? vw - safeW - 20 : left;
    const safeLeft = Math.max(margin, Math.min(Math.round(rawLeft), vw - safeW - margin));
    const safeTop = Math.max(margin, Math.min(Math.round(top), vh - safeH - margin));
    return { left: safeLeft, top: safeTop, width: safeW, height: safeH };
  }

  function buildStyles() {
    return `
      :host {
        --bg: #0d0e13;
        --bar: #161920;
        --text: #f5f6fa;
        --muted: #a8aebe;
        --border: rgba(255, 255, 255, 0.12);
        --hover: rgba(255, 255, 255, 0.08);
        --accent: #d33184;
        --accent-grad: linear-gradient(135deg, #fc3548 0%, #d33184 52%, #cc5bdf 100%);
        --shadow: 0 18px 48px rgba(0, 0, 0, 0.52), 0 0 0 1px rgba(211, 49, 132, 0.25);
        all: initial;
        font-family: "Inter", "Segoe UI", system-ui, -apple-system, sans-serif;
      }

      :host([data-theme="light"]) {
        --bg: #ffffff;
        --bar: #f8f7fa;
        --text: #14161d;
        --muted: #55596a;
        --border: #e5e0ec;
        --hover: rgba(20, 22, 29, 0.06);
        --shadow: 0 18px 48px rgba(20, 22, 29, 0.2), 0 0 0 1px rgba(211, 49, 132, 0.22);
      }

      .hidden {
        display: none !important;
      }

      /* Compact floating launcher pill when collapsed */
      .pill {
        position: fixed;
        right: 20px;
        bottom: 20px;
        z-index: 2147483646;
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 7px 13px 7px 7px;
        border-radius: 999px;
        border: 1px solid rgba(211, 49, 132, 0.45);
        background: var(--bar);
        color: var(--text);
        cursor: pointer;
        box-shadow: 0 10px 28px rgba(0, 0, 0, 0.35), 0 0 18px rgba(211, 49, 132, 0.2);
        transition: transform 0.16s ease, box-shadow 0.16s ease;
        user-select: none;
        font-size: 12.5px;
        font-weight: 600;
        letter-spacing: -0.01em;
      }

      .pill:hover {
        transform: translateY(-2px);
        box-shadow: 0 14px 34px rgba(0, 0, 0, 0.4), 0 0 24px rgba(211, 49, 132, 0.35);
      }

      .pill img {
        width: 24px;
        height: 24px;
        border-radius: 7px;
        display: block;
      }

      /* Panel container (shared base) */
      .panel {
        display: flex;
        flex-direction: column;
        background: var(--bg);
        border: 1px solid var(--border);
        border-radius: 14px;
        overflow: hidden;
        box-sizing: border-box;
      }

      .panel.docked {
        position: fixed;
        z-index: 2147483645;
        box-shadow: 0 6px 24px rgba(0, 0, 0, 0.22);
      }

      .panel.floating {
        position: fixed;
        z-index: 2147483646;
        box-shadow: var(--shadow);
      }

      .accent-line {
        height: 2.5px;
        width: 100%;
        background: var(--accent-grad);
        flex-shrink: 0;
      }

      .chrome-bar {
        height: 36px;
        background: var(--bar);
        border-bottom: 1px solid var(--border);
        display: flex;
        align-items: center;
        justify-content: space-between;
        padding: 0 8px 0 10px;
        gap: 8px;
        user-select: none;
        flex-shrink: 0;
      }

      .panel.floating .chrome-bar {
        cursor: grab;
      }

      .panel.floating.interacting .chrome-bar {
        cursor: grabbing;
      }

      .brand {
        display: flex;
        align-items: center;
        gap: 7px;
        min-width: 0;
      }

      .brand img {
        width: 18px;
        height: 18px;
        border-radius: 5px;
        flex-shrink: 0;
      }

      .brand-name {
        color: var(--text);
        font-size: 12px;
        font-weight: 700;
        letter-spacing: -0.01em;
        white-space: nowrap;
      }

      .mode-badge {
        font-size: 10px;
        font-weight: 600;
        color: var(--muted);
        background: var(--hover);
        padding: 2px 6px;
        border-radius: 999px;
        white-space: nowrap;
      }

      .actions {
        display: flex;
        align-items: center;
        gap: 4px;
        flex-shrink: 0;
      }

      .icon-btn {
        appearance: none;
        border: none;
        background: transparent;
        color: var(--muted);
        width: 26px;
        height: 26px;
        border-radius: 7px;
        display: inline-flex;
        align-items: center;
        justify-content: center;
        cursor: pointer;
        transition: background 0.14s ease, color 0.14s ease;
      }

      .icon-btn:hover {
        background: var(--hover);
        color: var(--text);
      }

      .iframe-wrap {
        position: relative;
        flex: 1;
        min-height: 0;
        width: 100%;
        background: var(--bg);
      }

      iframe {
        width: 100%;
        height: 100%;
        border: 0;
        display: block;
        background: var(--bg);
      }

      .panel.interacting iframe {
        pointer-events: none;
      }

      /* Bottom-left resize grip for floating mode (natural for right-aligned overlay) */
      .resize-grip {
        display: none;
        position: absolute;
        left: 2px;
        bottom: 2px;
        width: 18px;
        height: 18px;
        cursor: nesw-resize;
        z-index: 5;
        align-items: center;
        justify-content: center;
        color: var(--muted);
        opacity: 0.7;
      }

      .resize-grip:hover {
        opacity: 1;
        color: #ea4c9a;
      }

      .panel.floating .resize-grip {
        display: inline-flex;
      }
    `;
  }

  function ensureHostCreated() {
    if (hostEl && shadowRoot) return;

    hostEl = document.createElement("div");
    hostEl.id = HOST_ID;
    hostEl.setAttribute("data-theme", effectiveTheme);
    shadowRoot = hostEl.attachShadow({ mode: "open" });

    const style = document.createElement("style");
    style.textContent = buildStyles();
    shadowRoot.appendChild(style);

    // Floating brand pill shown when panel is collapsed
    pillEl = document.createElement("button");
    pillEl.type = "button";
    pillEl.className = "pill";
    pillEl.title = "Open Lecture Notes Panel (Alt+L)";
    pillEl.innerHTML = `<img src="${LOGO_SRC}" alt="" /><span>Notes</span>`;
    pillEl.addEventListener("click", () => setOpen(true));
    shadowRoot.appendChild(pillEl);

    // Main panel container
    containerEl = document.createElement("section");
    containerEl.className = "panel docked hidden";
    containerEl.setAttribute("aria-label", "YouTube Lecture Notes Panel");

    const accent = document.createElement("div");
    accent.className = "accent-line";
    containerEl.appendChild(accent);

    const bar = document.createElement("div");
    bar.className = "chrome-bar";
    bar.innerHTML = `
      <div class="brand">
        <img src="${LOGO_SRC}" alt="" />
        <span class="brand-name">Lecture Notes</span>
        <span class="mode-badge" id="mode-badge">Docked</span>
      </div>
      <div class="actions">
        <button type="button" class="icon-btn" id="dock-toggle-btn" title="Float / Dock panel"></button>
        <button type="button" class="icon-btn" id="close-btn" title="Close panel (Alt+L)">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round">
            <path d="M18 6L6 18M6 6l12 12"/>
          </svg>
        </button>
      </div>
    `;
    containerEl.appendChild(bar);

    const iframeWrap = document.createElement("div");
    iframeWrap.className = "iframe-wrap";

    const grip = document.createElement("div");
    grip.className = "resize-grip";
    grip.title = "Drag to resize";
    grip.innerHTML = `
      <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round">
        <path d="M2 10L10 2M2 6L6 2"/>
      </svg>
    `;

    iframeWrap.appendChild(grip);
    containerEl.appendChild(iframeWrap);
    shadowRoot.appendChild(containerEl);

    dockBtnEl = bar.querySelector("#dock-toggle-btn");
    modeBadgeEl = bar.querySelector("#mode-badge");
    const closeBtn = bar.querySelector("#close-btn");

    dockBtnEl.addEventListener("click", (e) => {
      e.stopPropagation();
      const floatingNow = shouldFloatNow();
      overlayState.mode = floatingNow ? "docked" : "floating";
      // If user asks to dock while in Theater Mode, stay honest and keep floating until rail exists.
      if (overlayState.mode === "docked" && !findSecondaryRail()) {
        showSeekToast("Floating (exit Theater Mode to dock)");
      }
      saveOverlayState();
      renderOverlay();
    });

    closeBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      setOpen(false);
    });

    bindDragAndResize(bar, grip);

    (document.body || document.documentElement).appendChild(hostEl);
  }

  function ensureIframeMounted() {
    if (iframeEl) return;
    const wrap = containerEl.querySelector(".iframe-wrap");
    iframeReady = false;
    iframeEl = document.createElement("iframe");
    iframeEl.src = IFRAME_SRC;
    iframeEl.allow = "clipboard-write";
    iframeEl.setAttribute("title", "YouTube Lecture Notes Companion");
    wrap.insertBefore(iframeEl, wrap.firstChild);
  }

  function updateDockButton(floating) {
    if (!dockBtnEl || !modeBadgeEl) return;
    if (floating) {
      dockBtnEl.title = "Dock over Up Next column";
      dockBtnEl.innerHTML = `
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <rect x="3" y="4" width="18" height="16" rx="2"/>
          <path d="M14 4v16"/>
        </svg>
      `;
      modeBadgeEl.textContent = overlayState.mode === "docked" && isTheaterMode() ? "Auto-Float" : "Floating";
    } else {
      dockBtnEl.title = "Detach as floating window";
      dockBtnEl.innerHTML = `
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>
        </svg>
      `;
      modeBadgeEl.textContent = "Docked";
    }
  }

  function removeSpacer() {
    if (spacerEl && spacerEl.parentElement) {
      spacerEl.remove();
    }
    spacerEl = null;
    if (railResizeObserver) {
      railResizeObserver.disconnect();
      railResizeObserver = null;
    }
  }

  function ensureSpacer(rail, heightPx) {
    if (!spacerEl) {
      spacerEl = document.createElement("div");
      spacerEl.id = SPACER_ID;
      spacerEl.style.width = "100%";
      spacerEl.style.flexShrink = "0";
      spacerEl.style.pointerEvents = "none";
    }
    spacerEl.style.height = `${heightPx}px`;
    spacerEl.style.marginBottom = "16px";
    if (spacerEl.parentElement !== rail || rail.firstChild !== spacerEl) {
      rail.insertBefore(spacerEl, rail.firstChild);
    }
    if (typeof ResizeObserver !== "undefined" && !railResizeObserver) {
      railResizeObserver = new ResizeObserver(() => scheduleDockSync());
      railResizeObserver.observe(rail);
    }
  }

  function syncDockedPosition() {
    dockRafId = null;
    if (!overlayState.open || shouldFloatNow() || document.fullscreenElement) return;
    const rail = findSecondaryRail();
    if (!rail) {
      renderOverlay();
      return;
    }
    const headerH = 68;
    const panelH = Math.max(420, Math.min(window.innerHeight - headerH - 20, 780));
    ensureSpacer(rail, panelH);

    // Align the fixed panel cleanly over the spacer without ever reparenting the iframe.
    const anchorRect = spacerEl.getBoundingClientRect();
    const topPx = Math.max(headerH, Math.round(anchorRect.top));
    const widthPx = Math.round(anchorRect.width);
    const leftPx = Math.round(anchorRect.left);

    containerEl.style.left = `${leftPx}px`;
    containerEl.style.top = `${topPx}px`;
    containerEl.style.width = `${widthPx}px`;
    containerEl.style.height = `${panelH}px`;
  }

  function scheduleDockSync() {
    if (dockRafId !== null) return;
    dockRafId = window.requestAnimationFrame(syncDockedPosition);
  }

  function renderOverlay() {
    ensureHostCreated();

    // Always hide cleanly in native browser fullscreen.
    if (document.fullscreenElement) {
      hostEl.style.display = "none";
      removeSpacer();
      return;
    }
    hostEl.style.display = "";

    const showPill = !overlayState.open && (isWatchPage() || window.location.pathname === "/watch");
    pillEl.classList.toggle("hidden", !showPill);

    if (!overlayState.open) {
      containerEl.classList.add("hidden");
      removeSpacer();
      return;
    }

    ensureIframeMounted();
    containerEl.classList.remove("hidden");

    const floating = shouldFloatNow();
    updateDockButton(floating);

    if (floating) {
      removeSpacer();
      containerEl.classList.remove("docked");
      containerEl.classList.add("floating");
      const b = clampBounds(overlayState.left, overlayState.top, overlayState.width, overlayState.height);
      overlayState.left = b.left;
      overlayState.top = b.top;
      overlayState.width = b.width;
      overlayState.height = b.height;
      containerEl.style.left = `${b.left}px`;
      containerEl.style.top = `${b.top}px`;
      containerEl.style.width = `${b.width}px`;
      containerEl.style.height = `${b.height}px`;
    } else {
      containerEl.classList.remove("floating");
      containerEl.classList.add("docked");
      syncDockedPosition();
    }
  }

  function setOpen(nextOpen) {
    overlayState.open = Boolean(nextOpen);
    saveOverlayState();
    renderOverlay();
    if (overlayState.open) {
      notifyVideoChanged(true);
    }
  }

  function toggleOverlay() {
    setOpen(!overlayState.open);
    return { ok: true, open: overlayState.open, mode: shouldFloatNow() ? "floating" : "docked" };
  }

  function bindDragAndResize(barEl, gripEl) {
    barEl.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      if (e.target.closest("button")) return;
      if (!shouldFloatNow()) return;

      isInteracting = true;
      containerEl.classList.add("interacting");
      const startX = e.clientX;
      const startY = e.clientY;
      const startLeft = overlayState.left ?? (window.innerWidth - overlayState.width - 20);
      const startTop = overlayState.top ?? 76;

      const onMove = (ev) => {
        if (!isInteracting) return;
        const b = clampBounds(
          startLeft + (ev.clientX - startX),
          startTop + (ev.clientY - startY),
          overlayState.width,
          overlayState.height
        );
        overlayState.left = b.left;
        overlayState.top = b.top;
        containerEl.style.left = `${b.left}px`;
        containerEl.style.top = `${b.top}px`;
      };

      const onUp = () => {
        isInteracting = false;
        containerEl.classList.remove("interacting");
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        saveOverlayState();
      };

      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    });

    gripEl.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || !shouldFloatNow()) return;
      e.stopPropagation();
      e.preventDefault();

      isInteracting = true;
      containerEl.classList.add("interacting");
      const startX = e.clientX;
      const startY = e.clientY;
      const startRight = (overlayState.left ?? (window.innerWidth - overlayState.width - 20)) + overlayState.width;
      const startTop = overlayState.top ?? 76;
      const startW = overlayState.width;
      const startH = overlayState.height;

      const onMove = (ev) => {
        if (!isInteracting) return;
        const nextW = startW - (ev.clientX - startX);
        const nextH = startH + (ev.clientY - startY);
        const b = clampBounds(startRight - nextW, startTop, nextW, nextH);
        overlayState.left = b.left;
        overlayState.top = b.top;
        overlayState.width = b.width;
        overlayState.height = b.height;
        containerEl.style.left = `${b.left}px`;
        containerEl.style.top = `${b.top}px`;
        containerEl.style.width = `${b.width}px`;
        containerEl.style.height = `${b.height}px`;
      };

      const onUp = () => {
        isInteracting = false;
        containerEl.classList.remove("interacting");
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        saveOverlayState();
      };

      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    });
  }

  function observeTheaterMode() {
    if (theaterObserver) theaterObserver.disconnect();
    const flexy = document.querySelector("ytd-watch-flexy");
    if (!flexy) return;
    theaterObserver = new MutationObserver(() => {
      renderOverlay();
    });
    theaterObserver.observe(flexy, { attributes: true, attributeFilter: ["theater", "fullscreen"] });
  }

  function scheduleMountRetry() {
    clearTimeout(mountRetryTimer);
    let attempts = 0;
    const tick = () => {
      renderOverlay();
      observeTheaterMode();
      attempts += 1;
      if (isWatchPage() && !findSecondaryRail() && attempts < 10) {
        mountRetryTimer = setTimeout(tick, 350);
      }
    };
    tick();
  }

  // ------------------------------------------------------------------
  // Event & Message Listeners
  // ------------------------------------------------------------------

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || typeof message !== "object") return false;

    if (message.type === "GET_VIDEO_INFO") {
      sendResponse(readVideoInfo());
      return true;
    }

    if (message.type === "TOGGLE_OVERLAY") {
      sendResponse(toggleOverlay());
      return true;
    }

    if (message.type === "SEEK_VIDEO") {
      const targetSeconds = Math.max(0, Number(message.seconds) || 0);
      const currentId = parseVideoIdFromLocation();

      if (message.videoId && currentId && message.videoId !== currentId) {
        const jumpUrl = `https://www.youtube.com/watch?v=${encodeURIComponent(message.videoId)}&t=${Math.floor(targetSeconds)}s`;
        window.location.href = jumpUrl;
        sendResponse({ ok: true, navigated: true });
        return true;
      }

      const video = document.querySelector("video.html5-main-video") || document.querySelector("video");
      if (!video) {
        sendResponse({ ok: false, error: "No HTML5 video element found on this page." });
        return true;
      }
      video.currentTime = targetSeconds;
      const playPromise = video.play();
      if (playPromise && typeof playPromise.catch === "function") {
        playPromise.catch(() => {});
      }
      showSeekToast(formatSeconds(targetSeconds));
      sendResponse({ ok: true, seconds: targetSeconds });
      return true;
    }

    return false;
  });

  // Sync messages coming straight from the embedded iframe (guaranteed chrome-extension:// origin).
  window.addEventListener("message", (event) => {
    if (!iframeEl || event.source !== iframeEl.contentWindow || event.origin !== EXT_ORIGIN) return;
    const data = event.data;
    if (!data || data.source !== "ytln-panel") return;
    if (data.type === "PANEL_READY") {
      iframeReady = true;
      postToIframe({ type: "VIDEO_CHANGED", video: readVideoInfo() });
    } else if (data.type === "THEME_CHANGED") {
      applyHostTheme(data.effective);
    }
  });

  if (chrome.storage && chrome.storage.onChanged) {
    chrome.storage.onChanged.addListener((changes, area) => {
      if (area === "local" && changes[THEME_KEY]) {
        applyHostTheme(resolveTheme(changes[THEME_KEY].newValue || "system"));
      }
    });
  }

  // Fallback Alt+L listener directly inside the YouTube page (ignoring text inputs).
  window.addEventListener("keydown", (e) => {
    if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    if ((e.key || "").toLowerCase() !== "l") return;
    const tag = e.target && e.target.tagName ? e.target.tagName.toLowerCase() : "";
    if (tag === "input" || tag === "textarea" || (e.target && e.target.isContentEditable)) return;
    e.preventDefault();
    toggleOverlay();
  });

  document.addEventListener("fullscreenchange", renderOverlay);
  window.addEventListener("scroll", scheduleDockSync, { passive: true });
  window.addEventListener("resize", () => {
    if (overlayState.open) renderOverlay();
  });

  window.addEventListener("yt-navigate-finish", () => {
    setTimeout(() => {
      notifyVideoChanged();
      scheduleMountRetry();
    }, 250);
  });

  window.addEventListener("popstate", () => {
    setTimeout(() => {
      notifyVideoChanged();
      scheduleMountRetry();
    }, 250);
  });

  loadInitialPrefs().then(() => {
    ensureHostCreated();
    notifyVideoChanged();
    scheduleMountRetry();
  });
})();
