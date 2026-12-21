import test from "node:test";
import assert from "node:assert/strict";
import { lib, read } from "./load.mjs";

const { menuRows, menuStateFrom } = await lib("traymenu");
const { dict, t, fill } = await lib("i18n");
const backend = await lib("backend");
const mock = await lib("mock");

/** A menu state with everything at its everyday value; `over` changes what a test is about. */
const state = (over = {}) => ({
  windowVisible: true,
  paused: false,
  pauseKeys: "Ctrl + Alt + P",
  searchKeys: "Ctrl + Shift + Space",
  offer: null,
  theme: "system",
  style: "neumorphic",
  lang: "tr",
  accent: "cyan",
  ...over,
});

/** The rows in a short form: "--" for a separator, the id with "(off)" when disabled and "+keys" with a shortcut. */
const ids = (rows) => rows.map((r) => (r.kind === "sep" ? "--" : `${r.id}${r.disabled ? "(off)" : ""}${r.keys ? "+keys" : ""}`));
const labels = (rows, lang = "tr") =>
  rows.filter((r) => r.kind === "item").map((r) => (r.version ? fill(t(lang, r.key), { v: r.version }) : t(lang, r.key)));

test("the entries in the family's order: Gizle, Ayarlar, Tümünü Duraklat, Hızlı Arama, Yeniden Yükle, Tema, Çıkış", () => {
  const open = menuRows(state(), false);
  assert.deepEqual(ids(open), ["hide", "settings", "--", "pause+keys", "search+keys", "reload", "--", "theme", "--", "quit"]);
  assert.deepEqual(labels(open), ["Gizle", "Ayarlar", "Tümünü Duraklat", "Hızlı Arama", "Yeniden Yükle", "Tema", "Çıkış"]);
  assert.deepEqual(labels(open, "en"), ["Hide", "Settings", "Pause All", "Quick Search", "Reload", "Theme", "Exit"]);
  assert.equal(open.find((r) => r.id === "pause").keys, "Ctrl + Alt + P");
  assert.equal(open.find((r) => r.id === "search").keys, "Ctrl + Shift + Space");
  const hidden = menuRows(state({ windowVisible: false }), false);
  assert.equal(hidden[0].id, "show");
  assert.equal(labels(hidden)[0], "Göster");
});

test("paused: the entry says Devam Et, Quick Search is greyed; a shortcut that is off shows no keys", () => {
  const rows = menuRows(state({ paused: true }), false);
  assert.deepEqual(ids(rows).slice(3, 6), ["pause+keys", "search(off)+keys", "reload"]);
  assert.deepEqual(labels(rows).slice(2, 4), ["Devam Et", "Hızlı Arama"]);
  assert.equal(rows.find((r) => r.id === "pause").icon, "play");
  const noKeys = menuRows(state({ pauseKeys: "", searchKeys: "" }), false);
  assert.deepEqual(ids(noKeys).slice(3, 5), ["pause", "search"]);
});

test("an update on offer comes first, highlighted and with its own separator", () => {
  const rows = menuRows(state({ offer: "2.0.1" }), false);
  assert.deepEqual(ids(rows).slice(0, 3), ["update", "--", "hide"]);
  assert.equal(labels(rows)[0], "Güncelle · v2.0.1");
  assert.equal(labels(rows, "en")[0], "Update · v2.0.1");
  assert.equal(rows[0].strong, true);
});

test("Tema opens in place with Sistem, Koyu, Açık; the one in use is checked", () => {
  const closed = menuRows(state({ theme: "dark" }), false);
  assert.equal(closed.find((r) => r.id === "theme").expanded, false);
  const open = menuRows(state({ theme: "dark" }), true);
  assert.deepEqual(ids(open).slice(7, 11), ["theme", "theme:system", "theme:dark", "theme:light"]);
  assert.deepEqual(labels(open).slice(6, 9), ["Sistem", "Koyu", "Açık"]);
  assert.deepEqual(open.filter((r) => r.sub).map((r) => r.check), [false, true, false]);
  assert.equal(open.find((r) => r.id === "theme").expanded, true);
  assert.ok(open.filter((r) => r.sub).every((r) => r.tone === undefined), "the theme rows stay neutral");
});

test("Çıkış is the red entry at the bottom; every icon exists", () => {
  const rows = menuRows(state({ offer: "2.0.1", paused: true }), true);
  const quit = rows.at(-1);
  assert.equal(quit.id, "quit");
  assert.equal(quit.danger, true);
  const icon = read("src/lib/Icon.svelte");
  for (const r of [...rows, ...menuRows(state(), true)]) if (r.kind === "item") assert.match(icon, new RegExp(`\\b${r.icon}: '`), `icon ${r.icon}`);
  assert.match(icon, /\bnext: '/, "the theme row's arrow");
});

test("the page and the native fallback (tray.rs) say the same words in both languages and list the same entries", () => {
  const rust = read("src-tauri/src/tray.rs");
  for (const k of ["menuShow", "menuHide", "menuSettings", "menuPause", "menuResume", "menuSearch", "menuReload", "menuQuit", "theme", "themeSystem", "themeDark", "themeLight"]) {
    assert.ok(rust.includes(`t("${dict.tr[k]}", "${dict.en[k]}")`), `tray.rs has t("${dict.tr[k]}", "${dict.en[k]}")`);
  }
  assert.ok(rust.includes('tf!("Güncelle · v{}", "Update · v{}"'), "the update entry");
  assert.equal(dict.tr.menuUpdate, "Güncelle · v{v}");
  // tray.rs `rows`: the same order of ids
  const body = rust.slice(rust.indexOf("pub fn rows("), rust.indexOf("\n}\n", rust.indexOf("pub fn rows(")));
  const order = [...body.matchAll(/Row::(Sep|Theme)|id: (?:if ms\.window_visible \{ "hide" \} else \{ "show" \}|"(\w+)")/g)].map((m) =>
    m[1] === "Sep" ? "--" : m[1] === "Theme" ? "theme" : m[2] ?? "hide",
  );
  const page = ids(menuRows(state({ offer: "2.0.1" }), false)).map((x) => x.replace(/\(off\)|\+keys/g, ""));
  assert.deepEqual(order, page);
  // every id the page sends is one tray.rs runs
  for (const id of ["show", "hide", "settings", "update", "pause", "search", "reload", "quit"]) assert.ok(rust.includes(`"${id}" =>`) || rust.includes(`"${id}" |`), id);
  assert.match(rust, /pub const THEMES: \[\(&str, &str\); 3\] = \[\("theme:system", "system"\), \("theme:dark", "dark"\), \("theme:light", "light"\)\];/);
});

test("the menu's state is built like the backend builds it (tray.rs menu_state)", () => {
  const app = (over = {}, status = {}) => ({
    settings: { theme: "light", design: "glass", language: "en", accent: "violet", pauseHotkey: "ctrl+alt+p", searchHotkey: "ctrl+shift+space", ...over },
    status: { paused: false, ...status },
  });
  assert.deepEqual(menuStateFrom(app(), true, null), state({ theme: "light", style: "glass", lang: "en", accent: "violet" }));
  assert.equal(menuStateFrom(app({}, { paused: true }), true, null).paused, true);
  assert.equal(menuStateFrom(app({ pauseHotkey: "" }), true, null).pauseKeys, "", "no shortcut, no keys");
  assert.equal(menuStateFrom(app(), false, "").offer, null, "an empty version is no offer");
  assert.equal(menuStateFrom(app(), false, "2.0.1").offer, "2.0.1");
  assert.equal(menuStateFrom(app({ design: "paper" }), true, null).style, "neumorphic");
  const rust = read("src-tauri/src/tray.rs");
  assert.match(rust, /pause_keys: fk_core::shortcut::display\(&settings\.pause_hotkey\(\)\)/);
  assert.match(rust, /offer: offer\.filter\(\|v\| !v\.is_empty\(\)\)/);
});

/** Field names of a Rust struct (serde camelCase) and of a TypeScript interface. */
function rustFields(rel, name) {
  const m = read(rel).match(new RegExp(`pub struct ${name} \\{([\\s\\S]*?)\\n\\}`));
  assert.ok(m, `${rel}: struct ${name}`);
  return [...m[1].matchAll(/^\s*pub (\w+):/gm)].map((x) => x[1].replace(/_(\w)/g, (_, c) => c.toUpperCase())).sort();
}
function tsFields(name) {
  const m = read("src/lib/api.ts").match(new RegExp(`export interface ${name} \\{([\\s\\S]*?)\\n\\}`));
  assert.ok(m, `api.ts: interface ${name}`);
  return [...m[1].matchAll(/^ {2}(\w+)\??:/gm)].map((x) => x[1]).sort();
}

test("the menu state has the same fields in Rust, api.ts, traymenu.ts and the mock", async () => {
  const fields = rustFields("src-tauri/src/tray.rs", "MenuState");
  assert.deepEqual(tsFields("TrayMenuState"), fields);
  assert.deepEqual(Object.keys(state()).sort(), fields);
  const m = mock.createMock("?theme=dark&design=glass&visible=0&offer=1&paused=1&accent=rose");
  const s = await m.call("tray_menu_state");
  assert.deepEqual(Object.keys(s).sort(), fields);
  assert.equal(s.windowVisible, false);
  assert.equal(s.paused, true);
  assert.equal(s.theme, "dark");
  assert.equal(s.style, "glass");
  assert.equal(s.accent, "rose");
  assert.equal(s.offer, "2.0.2", "the mock's offer reaches the menu");
});

test("the menu's events are the ones tray.rs sends", () => {
  const rust = read("src-tauri/src/tray.rs");
  assert.ok(rust.includes(`pub const MENU_STATE_EVENT: &str = "${backend.MENU_STATE_EVENT}";`));
  assert.ok(rust.includes(`pub const MENU_SHOWN_EVENT: &str = "${backend.MENU_SHOWN_EVENT}";`));
  for (const e of [backend.MENU_STATE_EVENT, backend.MENU_SHOWN_EVENT]) assert.ok(read("src/lib/api.ts").includes(`"${e}"`), `api.ts documents ${e}`);
  assert.ok(rust.includes('pub const MENU_LABEL: &str = "traymenu";'));
});

test("the menu window: transparent, frameless, off the taskbar, on top, hidden until a right click", () => {
  const conf = JSON.parse(read("src-tauri/tauri.conf.json"));
  const [main, menu] = ["main", "traymenu"].map((l) => conf.app.windows.find((w) => w.label === l));
  assert.ok(menu, "the traymenu window is declared");
  assert.equal(menu.url, "menu");
  for (const [k, v] of Object.entries({ create: false, visible: false, decorations: false, transparent: true, shadow: false, resizable: false, skipTaskbar: true, alwaysOnTop: true, focus: false })) {
    assert.equal(menu[k], v, k);
  }
  // one WebView2 environment for the app: a window with other browser arguments would fail to be created
  assert.equal(menu.additionalBrowserArgs, main.additionalBrowserArgs);
  const cap = JSON.parse(read("src-tauri/capabilities/default.json"));
  assert.ok(cap.windows.includes("traymenu"), "the menu may call the app's commands and hear its events");
});

test("the card's transparent frame is the same size in the page, its CSS and tray.rs", () => {
  const page = read("src/routes/menu/+page.svelte");
  assert.match(page, /const PAD = 12;/);
  assert.match(page, /margin: 12px; \/\* PAD \*\//);
  assert.match(read("src-tauri/src/tray.rs"), /pub const MENU_PAD: f64 = 12\.0;/);
});

test("a hidden menu costs nothing: its web view stops drawing whenever it is hidden, and starts before it is shown", () => {
  const rust = read("src-tauri/src/tray.rs");
  const body = (name) => {
    const i = rust.indexOf(`fn ${name}(`);
    assert.ok(i >= 0, name);
    return rust.slice(i, rust.indexOf("\n}\n", i));
  };
  assert.match(body("setup_menu_window"), /set_webview_visible\(window, false\)/, "created hidden: nothing drawn");
  assert.match(body("hide_menu"), /w\.hide\(\);\s*set_webview_visible\(&w, false\)/);
  const show = body("show_menu");
  assert.ok(show.indexOf("set_webview_visible(&w, true)") < show.indexOf("w.show()"), "drawing starts before the window appears");
  // waking it up on the pointer's arrival only gives the memory back, it never starts the drawing of a hidden window
  assert.doesNotMatch(body("warm_up"), /set_webview_visible/);
  assert.doesNotMatch(body("menu_tick"), /set_webview_visible\([^)]*true/);
});

test("the menu page stands alone: it never loads the main window's store, and dresses in theme, design and colour", () => {
  const page = read("src/routes/menu/+page.svelte");
  assert.doesNotMatch(page, /store\.svelte|#lib\/tr\.ts/);
  assert.ok(page.indexOf('import "../../app.css"') < page.indexOf('import "../../glass.css"'));
  assert.match(page, /applyLook\(document\.documentElement, theme, resolveDesign\(ms\?\.style\), resolveAccent\(ms\?\.accent\)\)/);
});
