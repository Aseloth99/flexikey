/**
 * The tray icon's right-click menu as data (routes/menu/+page.svelte draws it, tests/traymenu.test.mjs checks it).
 *
 * The same entries, in the same order, as the native menu FlexiKey falls back to (src-tauri/src/tray.rs `rows`), in
 * the family's skeleton:
 *   [Güncelle · vX  ·  --]  ·  Göster / Gizle  ·  Ayarlar  ·  --  ·  Tümünü Duraklat / Devam Et  ·  Hızlı Arama  ·
 *   Yeniden Yükle  ·  --  ·  Tema ▸  ·  --  ·  Çıkış
 * The theme list (Sistem, Koyu, Açık) opens in place: this menu is a small page of its own, not a native menu with
 * sub-menus.
 */
import type { Key } from "./i18n";
import type { AppView, ThemeMode, TrayMenuState } from "./api";
import { THEME_MODES } from "./prefs";
import { keysText } from "./keys";

export type MenuAction = "update" | "show" | "hide" | "settings" | "pause" | "search" | "reload" | "theme" | `theme:${ThemeMode}` | "quit";

/** The colour an entry's icon has (a CSS variable of app.css), as in the family's menus. */
export type Tone = "ok" | "accent" | "accent-2" | "warn" | "bad";

export type MenuRow =
  | { kind: "sep" }
  | {
      kind: "item";
      id: MenuAction;
      icon: string;
      key: Key;
      /** The update entry: the version that goes into its label ("Güncelle · v1.2.3"). */
      version?: string;
      /** The shortcut shown at the right ("Ctrl + Shift + Space"). */
      keys?: string;
      /** Highlighted (the update entry). */
      strong?: boolean;
      /** The theme in use. */
      check?: boolean;
      danger?: boolean;
      disabled?: boolean;
      tone?: Tone;
      /** The Theme row: a click opens / closes the list instead of choosing something. */
      expandable?: boolean;
      expanded?: boolean;
      /** One of the theme choices under the Theme row. */
      sub?: boolean;
    };

const THEME_KEY: Record<ThemeMode, Key> = { system: "themeSystem", dark: "themeDark", light: "themeLight" };
const THEME_ICON: Record<ThemeMode, string> = { system: "monitor", dark: "moon", light: "sun" };

export function menuRows(s: TrayMenuState, themeOpen: boolean): MenuRow[] {
  const rows: MenuRow[] = [];
  if (s.offer) {
    rows.push({ kind: "item", id: "update", icon: "update", key: "menuUpdate", version: s.offer, strong: true, tone: "ok" });
    rows.push({ kind: "sep" });
  }
  rows.push(
    s.windowVisible
      ? { kind: "item", id: "hide", icon: "panel", key: "menuHide", tone: "accent-2" }
      : { kind: "item", id: "show", icon: "panel", key: "menuShow", tone: "accent-2" },
  );
  rows.push({ kind: "item", id: "settings", icon: "gear", key: "menuSettings", tone: "accent-2" });
  rows.push({ kind: "sep" });
  rows.push(
    s.paused
      ? { kind: "item", id: "pause", icon: "play", key: "menuResume", keys: s.pauseKeys || undefined, tone: "ok" }
      : { kind: "item", id: "pause", icon: "pause", key: "menuPause", keys: s.pauseKeys || undefined, tone: "warn" },
  );
  rows.push({ kind: "item", id: "search", icon: "search", key: "menuSearch", keys: s.searchKeys || undefined, tone: "accent", disabled: s.paused });
  rows.push({ kind: "item", id: "reload", icon: "refresh", key: "menuReload", tone: "accent-2" });
  rows.push({ kind: "sep" });
  rows.push({ kind: "item", id: "theme", icon: "contrast", key: "theme", expandable: true, expanded: themeOpen });
  if (themeOpen) {
    for (const mode of THEME_MODES) {
      rows.push({ kind: "item", id: `theme:${mode}`, icon: THEME_ICON[mode], key: THEME_KEY[mode], check: s.theme === mode, sub: true });
    }
  }
  rows.push({ kind: "sep" });
  rows.push({ kind: "item", id: "quit", icon: "power", key: "menuQuit", danger: true, tone: "bad" });
  return rows;
}

/**
 * The menu's state from the app state, the way the backend builds it (tray.rs `menu_state`). The backend sends it
 * ready made; this copy feeds the mock (screenshots) and the tests.
 */
export function menuStateFrom(app: AppView, windowVisible: boolean, offer: string | null): TrayMenuState {
  return {
    windowVisible,
    paused: app.status.paused,
    pauseKeys: keysText(app.settings.pauseHotkey),
    searchKeys: keysText(app.settings.searchHotkey),
    offer: offer || null,
    theme: app.settings.theme,
    style: app.settings.design === "glass" ? "glass" : "neumorphic",
    lang: app.settings.language,
    accent: app.settings.accent,
  };
}
