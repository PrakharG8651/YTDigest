// Theme manager supporting Light, Dark, and System modes persisted in chrome.storage.local.

const THEME_STORAGE_KEY = "ytln_theme";
const VALID_THEMES = new Set(["system", "light", "dark"]);
const mediaQuery = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;

export function resolveEffectiveTheme(mode) {
  if (mode === "light" || mode === "dark") return mode;
  return mediaQuery && mediaQuery.matches ? "dark" : "light";
}

export function applyTheme(mode) {
  const safeMode = VALID_THEMES.has(mode) ? mode : "system";
  const effective = resolveEffectiveTheme(safeMode);
  document.documentElement.setAttribute("data-theme", effective);
  document.documentElement.setAttribute("data-theme-mode", safeMode);
  return { mode: safeMode, effective };
}

export async function loadTheme() {
  try {
    if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
      const result = await chrome.storage.local.get(THEME_STORAGE_KEY);
      return applyTheme(result[THEME_STORAGE_KEY] || "system");
    }
  } catch (_err) {
    // Fallback to localStorage if previewed standalone.
  }
  const saved = window.localStorage ? window.localStorage.getItem(THEME_STORAGE_KEY) : null;
  return applyTheme(saved || "system");
}

export async function saveTheme(mode) {
  const safeMode = VALID_THEMES.has(mode) ? mode : "system";
  try {
    if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
      await chrome.storage.local.set({ [THEME_STORAGE_KEY]: safeMode });
    } else if (window.localStorage) {
      window.localStorage.setItem(THEME_STORAGE_KEY, safeMode);
    }
  } catch (_err) {
    // Ignore storage quota errors cleanly.
  }
  return applyTheme(safeMode);
}

export function bindSystemThemeWatcher(onChange) {
  if (!mediaQuery) return;
  const handler = () => {
    const mode = document.documentElement.getAttribute("data-theme-mode") || "system";
    if (mode === "system") {
      const applied = applyTheme("system");
      if (onChange) onChange(applied);
    }
  };
  if (mediaQuery.addEventListener) {
    mediaQuery.addEventListener("change", handler);
  }
}
