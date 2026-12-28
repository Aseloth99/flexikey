import test from "node:test";
import assert from "node:assert/strict";
import { readdirSync } from "node:fs";
import { lib, read, sentEvents, shared } from "./load.mjs";

const { dict, isKey, fill, t } = await lib("i18n");
const backend = await lib("backend");
const vars = await lib("vars");
const fmt = await lib("format");
const keys = await lib("keys");
const prefs = await lib("prefs");

/** Every Rust file of the app and its engine (the places that send keys to the UI). */
const rustFiles = (dir) =>
  readdirSync(new URL(`../${dir}`, import.meta.url))
    .filter((f) => f.endsWith(".rs"))
    .map((f) => [`${dir}/${f}`, read(`${dir}/${f}`)]);
const rust = [...rustFiles("src-tauri/src"), ...rustFiles("crates/fk-engine/src")];

// ---------------------------------------------------------------- the two sides of the bridge

test("the page offers exactly the commands lib.rs registers", () => {
  const lib = read("src-tauri/src/lib.rs");
  const block = lib.slice(lib.indexOf("generate_handler!["), lib.indexOf("])", lib.indexOf("generate_handler![")));
  const registered = [...block.matchAll(/(?:commands::)?(\w+),?\s*$/gm)].map((m) => m[1]).filter((n) => n !== "generate_handler");
  assert.deepEqual([...backend.COMMANDS].sort(), registered.sort());
});

test("the events the page listens to are the ones Rust sends", () => {
  const sent = sentEvents("fk");
  for (const name of ["STATE_EVENT", "UPDATE_EVENT", "OPEN_UPDATE_EVENT", "OPEN_SETTINGS_EVENT", "NOTIFY_EVENT", "FIRED_EVENT", "CAPTURE_EVENT", "POPUP_EVENT", "TOAST_EVENT"]) {
    assert.ok(sent.has(backend[name]), `${name} = ${backend[name]} is sent by Rust`);
  }
});

// ---------------------------------------------------------------- the dictionary

test("English and Turkish have the same keys, none empty, and the same {placeholders}", () => {
  assert.deepEqual(Object.keys(dict.tr).sort(), Object.keys(dict.en).sort());
  // {name} is filled in; {{tarih}} is a variable shown as it is
  const holes = (s) => [...s.replace(/\{\{[^}]*\}\}/g, "").matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
  for (const k of Object.keys(dict.en)) {
    assert.ok(dict.en[k].trim() && dict.tr[k].trim(), `${k} has text`);
    assert.deepEqual(holes(dict.tr[k]), holes(dict.en[k]), `${k}: same placeholders`);
  }
});

test("every key Rust sends to the UI (notices, errors) has a sentence in both languages", () => {
  const sent = new Set();
  for (const [file, src] of rust) {
    const body = src.split("#[cfg(test)]")[0];
    for (const re of [/\bnotice\("([a-z_]+)"/g, /\bErr\("([a-z_]+)"(?:\.into\(\)|\.to_string\(\)|\))/g, /\bkey: "([a-z_]+)"/g, /\bnotify\([^,]+, "\w+", "([a-z_]+)"/g]) {
      for (const m of body.matchAll(re)) sent.add(`${m[1]}\t${file}`);
    }
  }
  const missing = [...sent].filter((s) => !isKey(s.split("\t")[0]));
  assert.deepEqual(missing, []);
  assert.ok(sent.size > 25, `found ${sent.size}`);
});

test("the texts follow the family's rules: Title Case buttons stay short, no < or > in what users read", () => {
  for (const lang of ["en", "tr"]) {
    for (const [k, v] of Object.entries(dict[lang])) {
      assert.doesNotMatch(v, /[<>]/, `${lang}.${k} has no angle brackets`);
      assert.doesNotMatch(v, / {2}|\s$|^\s/, `${lang}.${k} has no stray spaces`);
    }
  }
  assert.equal(fill(t("tr", "menuUpdate"), { v: "2.0.1" }), "Güncelle · v2.0.1");
});

// ---------------------------------------------------------------- variables

test("the variable menu inserts tokens the engine knows, in the UI's language", () => {
  const engine = read("crates/fk-core/src/variables.rs");
  for (const group of vars.VAR_GROUPS) {
    for (const item of group) {
      assert.ok(isKey(item.label), item.label);
      for (const lang of ["tr", "en"]) {
        const tok = item.token(lang);
        // the engine reads the names without Turkish letters ("imleç" → "imlec")
        const name = tok.slice(2).split(/[:+}]/)[0].replace(/[çğıöşü]/g, (c) => ({ ç: "c", ğ: "g", ı: "i", ö: "o", ş: "s", ü: "u" })[c]);
        assert.ok(engine.includes(`"${name}"`), `${lang}: ${tok} (${name}) is a name the engine reads`);
      }
    }
  }
  assert.deepEqual(
    vars.VAR_GROUPS.flat().map((v) => v.token("tr")),
    ["{{tarih}}", "{{tarih:d MMMM yyyy dddd}}", "{{tarih+1}}", "{{saat}}", "{{pano}}", "{{imleç}}", "{{alan:Ad}}", "{{alan:Seçim=Evet|Hayır}}"],
  );
  assert.deepEqual(
    vars.VAR_GROUPS.flat().map((v) => v.token("en")),
    ["{{date}}", "{{date:MMMM d, yyyy}}", "{{date+1}}", "{{time}}", "{{clipboard}}", "{{cursor}}", "{{field:Name}}", "{{field:Choice=Yes|No}}"],
  );
});

test("inserting a token replaces the selection and selects the field's name for typing over", () => {
  const field = vars.VAR_GROUPS[2][0];
  const r = vars.insertToken("Merhaba X!", 8, 9, field.token("tr"), field.select("tr"));
  assert.equal(r.text, "Merhaba {{alan:Ad}}!");
  assert.equal(r.text.slice(r.selStart, r.selEnd), "Ad");
  const date = vars.VAR_GROUPS[0][0];
  const d = vars.insertToken("Bugün: ", 7, 7, date.token("tr"), date.select("tr"));
  assert.equal(d.text, "Bugün: {{tarih}}");
  assert.equal(d.selStart, d.text.length);
  assert.equal(d.selEnd, d.text.length);
  const choice = vars.VAR_GROUPS[2][1];
  const c = vars.insertToken("", 0, 0, choice.token("en"), choice.select("en"));
  assert.equal(c.text.slice(c.selStart, c.selEnd), "Choice");
});

test("case adaptation works only for a trigger with letters and no capital (fk-core casing::is_case_adaptable)", () => {
  assert.equal(vars.caseAdaptable("tşk"), true);
  assert.equal(vars.caseAdaptable(";adres"), true);
  assert.equal(vars.caseAdaptable("Tşk"), false);
  assert.equal(vars.caseAdaptable("@@"), false);
  assert.equal(vars.caseAdaptable(";;12"), false);
  assert.match(read("crates/fk-core/src/casing.rs"), /pub fn is_case_adaptable/);
});

// ---------------------------------------------------------------- small formatters

test("keycaps: the page draws them like fk-core shortcut::display_parts", () => {
  assert.deepEqual(keys.keyParts("shift+ctrl+k"), ["Ctrl", "Shift", "K"]);
  assert.deepEqual(keys.keyParts("ctrl+shift+space"), ["Ctrl", "Shift", "Space"]);
  assert.equal(keys.keysText("alt+win+f5"), "Alt + Win + F5");
  assert.equal(keys.keysText(""), "");
  assert.deepEqual(keys.modifierCaps(["win", "ctrl"]), ["Ctrl", "Win"]);
});

test("times: 'az önce', minutes, hours, days; backups in the local form of each language", () => {
  const now = Date.UTC(2026, 11, 21, 12, 0, 0);
  const s = now / 1000;
  assert.equal(fmt.ago(0, now, "tr"), "", "never used: nothing");
  assert.equal(fmt.ago(s - 20, now, "tr"), t("tr", "ago_now"));
  assert.equal(fmt.ago(s - 5 * 60, now, "tr"), fill(t("tr", "ago_min"), { n: 5 }));
  assert.equal(fmt.ago(s - 3 * 3600, now, "en"), fill(t("en", "ago_hour"), { n: 3 }));
  assert.equal(fmt.ago(s - 30 * 3600, now, "en"), "yesterday", "never '1 days ago'");
  assert.equal(fmt.ago(s - 30 * 3600, now, "tr"), "dün");
  assert.equal(fmt.ago(s - 2 * 86400, now, "en"), fill(t("en", "ago_day"), { n: 2 }));
  assert.equal(fmt.backupTime("2026-12-21T14:05:00", "tr"), "21 Ara 2026 14:05");
  assert.equal(fmt.backupTime("2026-12-21T14:05:00", "en"), "21 Dec 2026 14:05");
  assert.equal(fmt.backupTime("garbage", "en"), "garbage");
  assert.equal(fmt.baseName("C:\\Users\\Ad\\Belgeler\\ayarlar.json"), "ayarlar.json");
  assert.equal(fmt.baseName("/tmp/a.json"), "a.json");
});

test("the language: Turkish systems get Turkish, everything else English; 'auto' follows the system", () => {
  assert.equal(prefs.detectSystemLang("tr-TR"), "tr");
  assert.equal(prefs.detectSystemLang("en-GB"), "en");
  assert.equal(prefs.detectSystemLang("de-DE"), "en");
  assert.equal(prefs.resolveLang("auto", "tr"), "tr");
  assert.equal(prefs.resolveLang("en", "tr"), "en");
  assert.equal(prefs.resolveTheme("system", true), "dark");
  assert.equal(prefs.resolveTheme("light", true), "light");
});

// ---------------------------------------------------------------- the windows

test("every page sets the look and only the main window loads the store", () => {
  for (const page of ["src/routes/popup/+page.svelte", "src/routes/toast/+page.svelte", "src/routes/menu/+page.svelte"]) {
    const src = read(page);
    assert.doesNotMatch(src, /store\.svelte/, `${page} stands alone`);
    assert.match(src, /applyLook\(document\.documentElement,/, `${page} dresses itself`);
  }
});

test("the popup answers every request kind and cancels with Esc like popup.rs close", () => {
  const page = read("src/routes/popup/+page.svelte");
  for (const cmd of ["popup_state", "popup_size", "popup_fill_done", "popup_confirm_done", "popup_close", "search_query", "search_pick"]) {
    assert.ok(page.includes(`"${cmd}"`), cmd);
  }
  assert.match(page, /e\.key === "Escape"[\s\S]*cancel\(\)/);
  const rs = read("src-tauri/src/popup.rs");
  assert.match(rs, /Request::Fill \{ req \} => e\.fill_done\(req\.id, None\)/);
  assert.match(rs, /Request::Confirm \{ id, \.\. \} => e\.confirm_done\(\*id, false\)/);
  // the request's fields as the engine sends them (serde camelCase)
  const decide = read("crates/fk-engine/src/decide.rs");
  assert.match(decide, /pub struct FillRequest \{[\s\S]*pub from_search: bool,[\s\S]*pub from_hotkey: bool,/);
  assert.match(read("src/lib/api.ts"), /fromSearch: boolean;\s*fromHotkey: boolean;/);
});

test("the desktop notice: the page's size is the one app-shell's toast.rs places", () => {
  const rs = shared("app-shell/src/toast.rs");
  const conf = JSON.parse(read("src-tauri/tauri.conf.json")).app.windows.find((w) => w.label === "toast");
  assert.match(rs, new RegExp(`const TOAST_W: f64 = ${conf.width}\\.0;`));
  assert.match(rs, new RegExp(`const TOAST_H: f64 = ${conf.height}\\.0;`));
  const page = read("src/routes/toast/+page.svelte");
  for (const a of ["update", "show"]) assert.ok(page.includes(`toast?.action === "${a}"`), a);
  assert.match(rs, /"update" = open the update, "show" = open the window/);
});

test("the CSP lets the pages run and nothing else in", () => {
  const sec = JSON.parse(read("src-tauri/tauri.conf.json")).app.security;
  assert.match(sec.csp, /default-src 'self'/);
  assert.match(sec.csp, /script-src 'self';/);
  // 'self': SvelteKit fetches _app/version.json whenever the window gets focus (served from the app itself)
  assert.match(sec.csp, /connect-src 'self' ipc: http:\/\/ipc\.localhost;/);
  assert.doesNotMatch(sec.csp, /connect-src[^;]*https?:\/\/(?!ipc\.localhost)/);
  assert.match(sec.csp, /object-src 'none'/);
  assert.doesNotMatch(sec.csp, /unsafe-eval/);
});

test("a card cuts its text into plain parts and {{variables}} (drawn as tags)", () => {
  assert.deepEqual(vars.splitTokens("Merhaba {{alan:Ad}}, bugün {{tarih:d MMMM}}!"), [
    { text: "Merhaba ", token: false },
    { text: "alan:Ad", token: true },
    { text: ", bugün ", token: false },
    { text: "tarih:d MMMM", token: true },
    { text: "!", token: false },
  ]);
  assert.deepEqual(vars.splitTokens("{{saat}}"), [{ text: "saat", token: true }]);
  assert.deepEqual(vars.splitTokens("düz metin { } {{ yarım"), [{ text: "düz metin { } {{ yarım", token: false }]);
  assert.deepEqual(vars.splitTokens(""), []);
  assert.equal(vars.tokenLabel("alan:Katılım=Evet|Hayır"), "Katılım");
  assert.equal(vars.tokenLabel("field: Name"), "Name");
  assert.equal(vars.tokenLabel("tarih:d MMMM yyyy dddd"), "tarih");
  assert.equal(vars.tokenLabel("tarih+1"), "tarih+1");
  assert.equal(vars.tokenLabel("pano"), "pano");
});

test("no menu handler reads the menu after closing it (closing empties it: Düzenle did nothing in 2.0.0)", () => {
  const list = read("src/lib/ItemList.svelte");
  const handlers = [...list.matchAll(/onclick=\{\(\) => \{(.*?)\}\}/g)].map((m) => m[1]).filter((h) => h.includes("closeMenu()"));
  assert.ok(handlers.length >= 4, `found ${handlers.length}`);
  for (const h of handlers) assert.ok(!/\bmenu!/.test(h.slice(h.indexOf("closeMenu()"))), h);
});

test("the main window is transparent and draws its own round corners", () => {
  const main = JSON.parse(read("src-tauri/tauri.conf.json")).app.windows.find((w) => w.label === "main");
  assert.equal(main.transparent, true);
  assert.equal(main.shadow, false);
  assert.match(read("src/routes/+page.svelte"), /border-radius: var\(--win-radius\)/);
});

test("nothing leaves an editor past an unsaved text without asking", () => {
  const files = ["src/routes/+page.svelte", "src/lib/TitleBar.svelte", "src/lib/WindowToast.svelte", "src/lib/ExpansionEditor.svelte", "src/lib/HotkeyEditor.svelte", "src/lib/store.svelte.ts"];
  // straight to a page: only from a page without an editor, after saving, and by the editor's own "Cancel"
  const straight = files.flatMap((f) => [...read(f).matchAll(/^.*(?:store|this)\.view = .*$/gm)].map((m) => `${f.split("/").pop()}: ${m[0].trim()}`));
  assert.deepEqual(straight.map((l) => l.replace(/<button.*onclick=\{\(\) => \((.*?)\)\}.*/, "Cancel: $1")), [
    '+page.svelte: if (view === "settings") store.view = "settings";',
    'ExpansionEditor.svelte: store.view = "main";',
    'ExpansionEditor.svelte: Cancel: store.view = "main"',
    'HotkeyEditor.svelte: store.view = "main";',
    'HotkeyEditor.svelte: Cancel: store.view = "main"',
    "store.svelte.ts: else this.view = view;",
    "store.svelte.ts: this.view = to;",
    "store.svelte.ts: this.view = kind;",
  ]);
  for (const e of ["ExpansionEditor", "HotkeyEditor"]) assert.match(read(`src/lib/${e}.svelte`), /store\.draft = dirty \? save : null/);
});
