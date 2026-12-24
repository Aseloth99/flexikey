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
import type { AppView, TrayMenuState } from "./api";
import { firstRows, quitRow, type Row, SEP, settingsRow, themeRows } from "./menurows";
import { keysText } from "./keys";

export type MenuRow = Row<"pause" | "search" | "reload">;

export function menuRows(s: TrayMenuState, themeOpen: boolean): MenuRow[] {
  const rows: MenuRow[] = firstRows(s);
  rows.push(settingsRow("menuSettings"));
  rows.push(SEP);
  rows.push(
    s.paused
      ? { kind: "item", id: "pause", icon: "play", key: "menuResume", keys: s.pauseKeys || undefined, tone: "ok" }
      : { kind: "item", id: "pause", icon: "pause", key: "menuPause", keys: s.pauseKeys || undefined, tone: "warn" },
  );
  rows.push({ kind: "item", id: "search", icon: "search", key: "menuSearch", keys: s.searchKeys || undefined, tone: "accent", disabled: s.paused });
  rows.push({ kind: "item", id: "reload", icon: "refresh", key: "menuReload", tone: "accent-2" });
  rows.push(SEP);
  rows.push(...themeRows(s.theme, themeOpen), SEP, quitRow);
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
