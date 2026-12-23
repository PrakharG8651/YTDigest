// Background service worker: toggles in-page YouTube overlay (or native Side Panel off-YouTube)
// and relays video info / timestamp seek messages scoped to the sender tab when embedded.

async function disableAutoSidePanel() {
  if (chrome.sidePanel && chrome.sidePanel.setPanelBehavior) {
    try {
      await chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: false });
    } catch (err) {
      console.warn("setPanelBehavior failed:", err);
    }
  }
}

chrome.runtime.onInstalled.addListener(disableAutoSidePanel);
chrome.runtime.onStartup.addListener(disableAutoSidePanel);
disableAutoSidePanel();

function isYouTubeUrl(url) {
  return Boolean(url && /^https:\/\/([a-z0-9-]+\.)?youtube\.com\//i.test(url));
}

async function getActiveYouTubeTab(sender) {
  // When called from an embedded iframe on a YouTube tab, scope strictly to that tab.
  if (sender && sender.tab && sender.tab.id && isYouTubeUrl(sender.tab.url)) {
    return sender.tab;
  }
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  const active = tabs[0];
  if (active && isYouTubeUrl(active.url)) {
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

async function toggleOverlayOnTab(tab) {
  if (!tab || !tab.id) return;
  if (isYouTubeUrl(tab.url)) {
    const res = await sendToTabWithFallback(tab.id, { type: "TOGGLE_OVERLAY" });
    if (res && res.ok) return;
  }
  // Fallback off-YouTube (or if injection fails): open native Chrome Side Panel.
  if (chrome.sidePanel && chrome.sidePanel.open && tab.windowId !== undefined) {
    try {
      await chrome.sidePanel.open({ windowId: tab.windowId });
    } catch (err) {
      console.warn("sidePanel.open failed:", err);
    }
  }
}

chrome.action.onClicked.addListener((tab) => {
  toggleOverlayOnTab(tab);
});

if (chrome.commands && chrome.commands.onCommand) {
  chrome.commands.onCommand.addListener(async (command) => {
    if (command !== "toggle-overlay") return;
    const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
    await toggleOverlayOnTab(tabs[0]);
  });
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || typeof message !== "object") {
    return false;
  }

  if (message.type === "GET_ACTIVE_VIDEO") {
    (async () => {
      const tab = await getActiveYouTubeTab(sender);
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
      const tab = await getActiveYouTubeTab(sender);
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
