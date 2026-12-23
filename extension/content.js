// Content script: detects YouTube video ID across SPA navigation and seeks player timestamps.

(() => {
  let lastVideoId = null;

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

  function notifyVideoChanged() {
    const info = readVideoInfo();
    if (info.videoId !== lastVideoId) {
      lastVideoId = info.videoId;
      try {
        chrome.runtime.sendMessage({ type: "VIDEO_CHANGED", video: info });
      } catch (_err) {
        // Side panel may be closed; ignore cleanly.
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
      zIndex: "999999",
      background: "rgba(15, 23, 42, 0.92)",
      color: "#f8fafc",
      padding: "8px 14px",
      borderRadius: "999px",
      fontSize: "13px",
      fontWeight: "600",
      fontFamily: "system-ui, -apple-system, sans-serif",
      boxShadow: "0 8px 24px rgba(0, 0, 0, 0.28)",
      border: "1px solid rgba(129, 140, 248, 0.45)",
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

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || typeof message !== "object") return false;

    if (message.type === "GET_VIDEO_INFO") {
      sendResponse(readVideoInfo());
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

  window.addEventListener("yt-navigate-finish", () => {
    setTimeout(notifyVideoChanged, 250);
  });
  window.addEventListener("popstate", () => {
    setTimeout(notifyVideoChanged, 250);
  });
  notifyVideoChanged();
})();
