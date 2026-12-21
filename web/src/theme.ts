import { DEFAULT_THEME, themeById } from "./themes";

// A theme id from themes.ts, or "system" (follow the OS). Every choice is written as data-theme; a page with no
// data-theme (before the app has run, or the landing page) shows the light default.
export type ThemeMode = string;
const KEY = "lore-theme-v3";
// v2 stored "system" on every first visit, so it is no sign of a choice: only a real theme carries over.
const OLDER = ["lore-theme-v2", "lore-theme"];

const known = (v: string | null): v is string => v === "system" || (!!v && !!themeById(v));

export function applyTheme(mode: ThemeMode): void {
  document.documentElement.setAttribute("data-theme", known(mode) ? mode : DEFAULT_THEME);
}

export function saveTheme(mode: ThemeMode): void {
  applyTheme(mode);
  try { localStorage.setItem(KEY, known(mode) ? mode : DEFAULT_THEME); } catch { /* storage blocked: the choice lasts this visit */ }
}

export function loadTheme(): ThemeMode {
  try {
    const v = localStorage.getItem(KEY);
    if (v !== null) return known(v) ? v : DEFAULT_THEME;
    for (const k of OLDER) {
      const old = localStorage.getItem(k);
      if (known(old) && old !== "system") { localStorage.setItem(KEY, old); return old; }
    }
  } catch { /* blocked */ }
  return DEFAULT_THEME;
}
