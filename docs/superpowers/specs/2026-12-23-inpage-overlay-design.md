# In-Page Docked & Floating YouTube Panel — Design

**Date:** 2026-12-23  
**Approach:** Option 1 — Docked over YouTube's right "Up Next" column (`#secondary`) with a Float / Dock toggle.

## Intent & Why
Chrome's native Side Panel shrinks the YouTube video player horizontally. Mounting our existing extension UI inside YouTube's right-rail suggested-videos area keeps the **video player at 100% full width**, while still letting the user collapse it to view suggested videos or detach it into a floating window.

## Goals
- Zero UI duplication: reuse `sidepanel.html` (Chat, Generate, Library, Settings, Light/Dark/System theme) inside an isolated extension `<iframe>`.
- Default **Docked mode**: mounts at the top of YouTube's `#secondary` column (sticky, rounded obsidian/light frame with coral→magenta→violet accent border, matching height cleanly with viewport) so the video never shrinks.
- **Float / Dock toggle**: switches into a `position: fixed` draggable & resizable window; remembers preferred mode, float position, and size in `chrome.storage.local`.
- **Auto-float fallback**: automatically floats when YouTube is in Theater Mode (`ytd-watch-flexy[theater]`) or if `#secondary` is missing/hidden/narrow.
- **Multiple quick toggles**:
  - Clicking the Chrome toolbar icon toggles the panel open/closed on the active YouTube tab.
  - Compact floating brand pill (using `icons/icon48.png`) pinned at bottom-right when the panel is closed (can be dismissed/re-opened via toolbar icon or `Alt+L`).
  - Keyboard shortcut `Alt+L` (via `commands` in `manifest.json` + key listener fallback inside `content.js`).
- **Seamless SPA & messaging**: closing/reopening or navigating between YouTube videos (`yt-navigate-finish`) keeps the panel in sync without duplicating frames; `[MM:SS]` timestamp seeking works directly on the same page.
- Update the existing `"Jumped to MM:SS"` seek toast border in `content.js` from old indigo to the brand rose-magenta glow (`rgba(211, 49, 132, 0.5)`).

## Non-Goals
- No changes to the FastAPI backend or Docker container.
- No separate duplicate React/HTML UI codebase.
- Chrome native Side Panel stays untouched as a file (`sidepanel.html`), just no longer auto-opened by default on icon click when on YouTube (we switch `openPanelOnActionClick` to `false` so `chrome.action.onClicked` cleanly toggles the in-page panel on YouTube!).

## Anti-Goals
- Never break YouTube's native scrolling, player controls, or Fullscreen mode (hide overlay automatically while `document.fullscreenElement` is active).
- Never inject global CSS rules that alter YouTube's own typography or layout outside `#yt-lecture-notes-host`.

## Architecture & Files Touched
- `extension/manifest.json`:
  - Add `web_accessible_resources` exposing `sidepanel.html`, `styles.css`, `app.js`, `api.js`, `markdown.js`, `theme.js`, and `icons/*` to `https://www.youtube.com/*`.
  - Add `commands.toggle-overlay` bound to `Alt+L`.
  - Keep `side_panel` entry so users can still open it manually if desired, while `action.onClicked` drives the in-page toggle.
- `extension/background.js`:
  - Set `openPanelOnActionClick: false`.
  - On `chrome.action.onClicked` (or `commands.onCommand` `"toggle-overlay"`): send `TOGGLE_OVERLAY` to the active YouTube tab (lazy-injecting `content.js` if needed). On non-YouTube tabs, open the native Chrome Side Panel as a graceful fallback (`chrome.sidePanel.open({ windowId })`).
  - Route `GET_ACTIVE_VIDEO` / `SEEK_ACTIVE_VIDEO` directly to the sender's tab (`sender.tab.id`) when called from the embedded YouTube iframe, so multiple YouTube tabs never cross-talk!
- `extension/content.js`:
  - Build a Shadow-DOM-isolated host (`#yt-lecture-notes-host`) so YouTube CSS never leaks into our chrome header/drag bar/floating pill, and our styles never leak onto YouTube.
  - Host header bar (`[logo] LectureLens · [Float/Dock] [×]`) acts as drag handle in floating mode, with a clean bottom-left resize handle (or CSS resize) and persisted bounds/mode in `chrome.storage.local`.
  - Docked mount: inserts at the top of `#secondary-inner` / `#secondary`, pushing suggested videos cleanly downward (with a toggleable hide/show of the panel; closing reveals suggested videos right back).
  - Fullscreen & Theater mode observers (`fullscreenchange` + `MutationObserver` on `ytd-watch-flexy[theater]` + `yt-navigate-finish`).
  - Relay `VIDEO_CHANGED` to the iframe via `postMessage` (origin-verified) so Chat/Generate updates immediately when clicking another lecture.
  - Update seek toast border to rose-magenta (`rgba(211, 49, 132, 0.5)`).
- `extension/app.js` & `extension/styles.css`:
  - Detect embedded iframe mode (`?embed=1`) so the panel drops any redundant outer padding/radius if needed and responds to `VIDEO_CHANGED` `postMessage` from the parent YouTube page (checking `event.source === window.parent`).

## Calls Made (Check While Reviewing)
1. **Default state on page load:** Starts **collapsed** with the compact floating logo pill visible (so YouTube looks normal until you click the toolbar icon, pill, or `Alt+L`), and remembers if you left it open across navigation on the same session.
2. **Docked placement:** Sits **sticky at the top of `#secondary`** (replacing the top of "Up Next" with full panel height `calc(100vh - 96px)`), pushing suggested videos down so nothing is permanently hidden.
3. **Non-YouTube toolbar click:** Opens the native Chrome Side Panel so your Library & Settings stay accessible on any tab.
4. **Iframe multi-tab safety:** `background.js` scopes `GET_ACTIVE_VIDEO` and `SEEK_ACTIVE_VIDEO` to `sender.tab.id` when triggered from an embedded iframe.
5. **Fullscreen safety:** Automatically hides the panel & pill while watching in fullscreen so it never blocks video controls.

## Verification Plan
- Validate `extension/manifest.json` JSON and `node --check` on all JS files (`background.js`, `content.js`, `app.js`).
- Run `python -m unittest discover -s tests -v` (confirm all 24 existing tests stay green).
- Confirm manual reload checklist for Chrome (Docked over `#secondary`, Float/Dock drag & resize, Theater mode auto-float, Fullscreen auto-hide, `Alt+L` toggle, SPA video switch, timestamp seeking, Light/Dark mode sync).
