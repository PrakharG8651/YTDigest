// Background service worker: side panel activation + YouTube tab message relay.

chrome.runtime.onInstalled.addListener(async () => {
  if (chrome.sidePanel && chrome.sidePanel.setPanelBehavior) {
    try {
      await chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true });
    } catch (err) {
      console.warn("setPanelBehavior failed:", err);
    }
  }
});

async function getActiveYouTubeTab() {
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  const active = tabs[0];
  if (active && active.url && active.url.includes("youtube.com")) {
    return active;
  }
  const ytTabs = await chrome.tabs.query({ url: "https://www.youtube.com/watch*" });
  return ytTabs[0] || active || null;
}

async function sendToTabWithFallback(tabId, message) {
  try {
    return await chrome.tabs.sendMessage(tabId, message);
  } catch (_err) {
    // Inject content script lazily if the tab existed before extension reload.
    try {
      await chrome.scripting.executeScript({
        target: { tabId },
        files: ["content.js"],
      });
      return await chrome.tabs.sendMessage(tabId, message);
    } catch (injectErr) {
      return { ok: false, error: injectErr.message || "Could not reach YouTube tab." };
    }
  }
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || typeof message !== "object") {
    return false;
  }

  if (message.type === "GET_ACTIVE_VIDEO") {
    (async () => {
      const tab = await getActiveYouTubeTab();
      if (!tab || !tab.id) {
        sendResponse({ ok: false, video: null });
        return;
      }
      const res = await sendToTabWithFallback(tab.id, { type: "GET_VIDEO_INFO" });
      sendResponse({
        ok: Boolean(res && res.videoId),
        tabId: tab.id,
        url: tab.url || "",
        video: res || null,
      });
    })();
    return true;
  }

  if (message.type === "SEEK_ACTIVE_VIDEO") {
    (async () => {
      const tab = await getActiveYouTubeTab();
      if (!tab || !tab.id) {
        sendResponse({ ok: false, error: "No active YouTube tab found." });
        return;
      }
      const res = await sendToTabWithFallback(tab.id, {
        type: "SEEK_VIDEO",
        seconds: Number(message.seconds) || 0,
        videoId: message.videoId || null,
      });
      sendResponse(res || { ok: false });
    })();
    return true;
  }

  return false;
});
