//! The window's commands for items and settings (contract: `src/lib/api.ts`). Every change goes through
//! `AppState::change`: a copy is edited and saved, and only a save that worked is used. Items are addressed by
//! identity (the trigger, or the shortcut's folded form), never by row number: a list that changed meanwhile (the CLI,
//! another window) cannot make an action hit the wrong item (1.x's rule).
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use fk_core::config::{ACCENTS, Settings, pretty};
use fk_core::import_export::{self, Categories, MAX_IMPORT_BYTES, Mode};
use fk_core::records::{ACTION_TYPES, ExpansionRecord, HotkeyRecord};
use fk_core::shortcut;
use fk_core::usage::Kind;
use serde::Deserialize;
use serde_json::{Value, json};
use tauri::{AppHandle, State, WebviewWindow};

use crate::appstate::AppState;
use crate::{autostart, dialogs, lang};

type S<'a> = State<'a, Arc<AppState>>;

/// How long a copied secret stays on the clipboard (1.x: 30 s, and only if it is still ours).
const SECRET_CLIPBOARD: Duration = Duration::from_secs(30);

fn yes() -> bool {
    true
}

#[derive(Deserialize, Debug, Clone, Default)]
#[serde(rename_all = "camelCase")]
pub struct HotkeyInput {
    pub shortcut: String,
    pub action: String,
    pub value: String,
    #[serde(default)]
    pub rich: bool,
    #[serde(default)]
    pub secret: bool,
    #[serde(default)]
    pub dynamic: bool,
    #[serde(default = "yes")]
    pub enabled: bool,
}

#[derive(Deserialize, Debug, Clone, Default)]
#[serde(rename_all = "camelCase")]
pub struct ExpansionInput {
    pub trigger: String,
    pub text: String,
    #[serde(default)]
    pub rich: bool,
    #[serde(default)]
    pub secret: bool,
    #[serde(default = "yes")]
    pub case_adapt: bool,
    #[serde(default)]
    pub immediate: bool,
    /// None: on when the text has variables.
    #[serde(default)]
    pub dynamic: Option<bool>,
    #[serde(default = "yes")]
    pub enabled: bool,
}

fn hotkey_index(s: &Settings, id: &str) -> Option<usize> {
    s.find_hotkey(&shortcut::identity(id))
}

/// Validates the editor's hotkey and builds the record (keeping what the window does not edit: unknown keys of the
/// file). `original`: the identity of the hotkey being edited (None: a new one). Errors are UI dictionary keys.
pub fn build_hotkey(input: &HotkeyInput, s: &Settings, original: Option<&str>) -> Result<HotkeyRecord, &'static str> {
    let before = match original {
        Some(id) => Some(&s.hotkeys[hotkey_index(s, id).ok_or("item_gone")?]),
        None => None,
    };
    let parsed = shortcut::parse(&input.shortcut).map_err(|_| "shortcut_required")?;
    if parsed.key.is_none() {
        return Err("shortcut_invalid");
    }
    let canonical = parsed.canonical();
    let identity = shortcut::identity(&canonical);
    if s.hotkeys.iter().any(|r| r.identity() == identity && before.is_none_or(|b| b.identity() != identity)) {
        return Err("hotkey_exists");
    }
    if !ACTION_TYPES.contains(&input.action.as_str()) {
        return Err("action_invalid");
    }
    let text_action = input.action == "text";
    let secret = input.secret && text_action && !input.rich;
    let value = match input.action.as_str() {
        "text" if secret => input.value.replace(['\r', '\n'], ""),
        "text" => input.value.trim().to_string(),
        "open_url" => fk_win::system_cmds::normalize_url(&input.value).ok_or("url_invalid")?,
        "command" => {
            let v = input.value.trim();
            if fk_core::commands::find(v).is_some() {
                v.to_string()
            } else {
                fk_core::commands::validate_user_command(v).map_err(|_| "command_invalid")?.to_string()
            }
        }
        "shortcut" => match shortcut::parse(&input.value) {
            Ok(k) if k.key.is_some() => k.canonical(),
            _ => return Err("send_keys_invalid"),
        },
        _ => input.value.trim().to_string(),
    };
    if value.is_empty() {
        return Err("fill_all_fields");
    }
    let mut r = HotkeyRecord::new(&canonical, &input.action, &value);
    r.enabled = input.enabled;
    r.is_rich = text_action && input.rich;
    r.is_secret = secret;
    r.dynamic = text_action && !secret && input.dynamic;
    if let Some(b) = before {
        r.extra = b.extra.clone();
    }
    Ok(r)
}

/// Validates the editor's expansion and builds the record. `original`: the trigger being edited.
pub fn build_expansion(input: &ExpansionInput, s: &Settings, original: Option<&str>) -> Result<ExpansionRecord, &'static str> {
    let before = match original {
        Some(t) => Some(&s.expansions[s.find_expansion(t).ok_or("item_gone")?]),
        None => None,
    };
    let trigger = input.trigger.trim();
    if trigger.is_empty() {
        return Err("trigger_required");
    }
    let renamed = before.is_none_or(|b| b.trigger != trigger);
    // a trigger is one word: a space would end it before it is complete (an old one is kept as it is)
    if renamed && trigger.chars().any(char::is_whitespace) {
        return Err("trigger_space");
    }
    if renamed && s.find_expansion(trigger).is_some() {
        return Err("trigger_exists");
    }
    let secret = input.secret && !input.rich;
    let text = if secret { input.text.replace(['\r', '\n'], "") } else { input.text.trim().to_string() };
    if text.is_empty() {
        return Err("fill_all_fields");
    }
    let dynamic = if secret { Some(false) } else { input.dynamic };
    let mut r = ExpansionRecord::new(trigger, &text, input.rich, secret, input.case_adapt, input.immediate, dynamic);
    r.enabled = input.enabled;
    if let Some(b) = before {
        r.extra = b.extra.clone();
    }
    Ok(r)
}

// ------------------------------------------------------------------ state and settings

#[tauri::command(async)]
pub fn get_state(state: S) -> Value {
    state.view(autostart::is_enabled())
}

/// What the load found (shown once in the window).
#[tauri::command]
pub fn take_warnings(state: S) -> Vec<crate::appstate::WarningView> {
    state.take_warnings()
}

/// The value for `key` if it is a valid one (None: refused).
pub fn setting_value(key: &str, value: &Value) -> Option<Value> {
    let choice = |allowed: &[&str]| value.as_str().filter(|v| allowed.contains(v)).map(|v| json!(v));
    match key {
        "language" => choice(&["auto", "tr", "en"]),
        "theme" => choice(&["system", "dark", "light"]),
        "accent" => choice(&ACCENTS),
        "design" => choice(&["neumorphic", "glass"]),
        "sort" => choice(&["manual", "usage"]),
        "start_minimized" | "show_notifications" | "expand_in_remote_windows" | "undo_backspace" | "auto_update_check"
        | "auto_update_install" => value.as_bool().map(Value::Bool),
        "search_hotkey" | "pause_hotkey" => {
            let s = value.as_str()?.trim();
            if s.is_empty() {
                return Some(json!(""));
            }
            if !shortcut::valid_search_hotkey(s) {
                return None;
            }
            Some(json!(shortcut::parse(s).ok()?.canonical()))
        }
        "excluded_apps" => Some(json!(fk_core::config::normalize_excluded_apps(value))),
        "dismissed_notice" => value.as_str().map(|s| json!(s.chars().take(64).collect::<String>())),
        _ => None,
    }
}

/// One setting changed in the window (saved at once, like the rest of the family's settings).
#[tauri::command(async)]
pub fn set_setting(app: AppHandle, state: S, key: String, value: Value) -> Result<Value, String> {
    let v = setting_value(&key, &value).ok_or_else(|| "invalid_value".to_string())?;
    state.change(|s| {
        s.set(&key, v.clone());
        Ok(())
    })?;
    // "Simge Durumunda Başlat" is part of the Run value: rewrite it while Start at Login is on
    if key == "start_minimized" && autostart::is_enabled() {
        let _ = autostart::set_enabled(true, v.as_bool().unwrap_or(true));
    }
    app_shell::tray::update(&app);
    Ok(state.view(autostart::is_enabled()))
}

/// "Varsayılanlara Sıfırla" (what stays: `Settings::reset` in fk-core; start at login is a setting of Windows).
#[tauri::command(async)]
pub fn reset_settings(app: AppHandle, state: S) -> Result<Value, String> {
    state.change(|s| {
        s.reset();
        Ok(())
    })?;
    if autostart::is_enabled() {
        let _ = autostart::set_enabled(true, state.with_settings(|s| s.bool_of("start_minimized"))); // part of the Run value
    }
    app_shell::tray::update(&app);
    Ok(state.view(autostart::is_enabled()))
}

#[tauri::command(async)]
pub fn set_autostart(state: S, enabled: bool) -> Result<bool, String> {
    let minimized = state.with_settings(|s| s.bool_of("start_minimized"));
    autostart::set_enabled(enabled, minimized)
}

// ------------------------------------------------------------------ items

#[tauri::command(async)]
pub fn save_hotkey(state: S, original: Option<String>, input: HotkeyInput) -> Result<String, String> {
    let record = state.change(|s| {
        let r = build_hotkey(&input, s, original.as_deref()).map_err(str::to_string)?;
        match original.as_deref().and_then(|o| hotkey_index(s, o)) {
            Some(i) => s.hotkeys[i] = r.clone(),
            None => s.hotkeys.push(r.clone()),
        }
        Ok(r)
    })?;
    if let Some(o) = &original {
        state.rename_use(Kind::Hotkey, &shortcut::identity(o), &record.identity());
    }
    Ok(record.identity())
}

#[tauri::command(async)]
pub fn save_expansion(state: S, original: Option<String>, input: ExpansionInput) -> Result<String, String> {
    let record = state.change(|s| {
        let r = build_expansion(&input, s, original.as_deref()).map_err(str::to_string)?;
        match original.as_deref().and_then(|o| s.find_expansion(o)) {
            Some(i) => s.expansions[i] = r.clone(),
            None => s.expansions.push(r.clone()),
        }
        Ok(r)
    })?;
    if let Some(o) = &original {
        state.rename_use(Kind::Expansion, o, &record.trigger);
    }
    Ok(record.trigger)
}

/// What a delete took away (for "Geri Al" within the toast's few seconds; kept in memory only).
enum Deleted {
    Hotkey(usize, HotkeyRecord),
    Expansion(usize, ExpansionRecord),
}

static TRASH: Mutex<Option<(u64, Vec<Deleted>)>> = Mutex::new(None);
static TRASH_SEQ: AtomicU64 = AtomicU64::new(0);

/// Deletes at once (no question, 1.x's rule): the toast offers "Geri Al". Returns the undo token and the count.
#[tauri::command(async)]
pub fn delete_items(state: S, kind: String, ids: Vec<String>) -> Result<Value, String> {
    let gone = state.change(|s| {
        let mut gone = Vec::new();
        for id in &ids {
            if kind == "hotkey" {
                if let Some(i) = hotkey_index(s, id) {
                    gone.push(Deleted::Hotkey(i, s.hotkeys.remove(i)));
                }
            } else if let Some(i) = s.find_expansion(id) {
                gone.push(Deleted::Expansion(i, s.expansions.remove(i)));
            }
        }
        if gone.is_empty() { Err("item_gone".to_string()) } else { Ok(gone) }
    })?;
    let count = gone.len();
    let token = TRASH_SEQ.fetch_add(1, Ordering::Relaxed) + 1;
    *TRASH.lock().unwrap_or_else(|e| e.into_inner()) = Some((token, gone));
    Ok(json!({ "token": token, "count": count }))
}

/// "Geri Al": the deleted items come back where they were, unless the same shortcut or trigger was added since.
#[tauri::command(async)]
pub fn undo_delete(state: S, token: u64) -> Result<usize, String> {
    let taken = {
        let mut trash = TRASH.lock().unwrap_or_else(|e| e.into_inner());
        match trash.take() {
            Some((t, items)) if t == token => items,
            other => {
                *trash = other;
                return Err("undo_expired".into());
            }
        }
    };
    state.change(move |s| {
        let mut back = 0;
        // in reverse, so the earlier positions are still right
        for item in taken.into_iter().rev() {
            match item {
                Deleted::Hotkey(i, r) => {
                    if s.find_hotkey(&r.identity()).is_some() {
                        return Err("restore_conflict".into());
                    }
                    s.hotkeys.insert(i.min(s.hotkeys.len()), r);
                }
                Deleted::Expansion(i, r) => {
                    if s.find_expansion(&r.trigger).is_some() {
                        return Err("restore_conflict".into());
                    }
                    s.expansions.insert(i.min(s.expansions.len()), r);
                }
            }
            back += 1;
        }
        Ok(back)
    })
}

#[tauri::command(async)]
pub fn set_enabled(state: S, kind: String, ids: Vec<String>, enabled: bool) -> Result<usize, String> {
    state.change(|s| {
        let mut n = 0;
        for id in &ids {
            if kind == "hotkey" {
                if let Some(i) = hotkey_index(s, id) {
                    s.hotkeys[i].enabled = enabled;
                    n += 1;
                }
            } else if let Some(i) = s.find_expansion(id) {
                s.expansions[i].enabled = enabled;
                n += 1;
            }
        }
        if n == 0 { Err("item_gone".into()) } else { Ok(n) }
    })
}

/// Drag to reorder: `id` goes to position `to`. `expect` is the order the window showed (identities): if the file
/// changed meanwhile, nothing moves (`list_changed`).
#[tauri::command(async)]
pub fn move_item(state: S, kind: String, id: String, to: usize, expect: Vec<String>) -> Result<(), String> {
    state.change(|s| {
        if kind == "hotkey" {
            let now: Vec<String> = s.hotkeys.iter().map(HotkeyRecord::identity).collect();
            if now != expect {
                return Err("list_changed".into());
            }
            let from = hotkey_index(s, &id).ok_or("item_gone")?;
            let r = s.hotkeys.remove(from);
            s.hotkeys.insert(to.min(s.hotkeys.len()), r);
        } else {
            let now: Vec<String> = s.expansions.iter().map(ExpansionRecord::identity).collect();
            if now != expect {
                return Err("list_changed".into());
            }
            let from = s.find_expansion(&id).ok_or("item_gone")?;
            let r = s.expansions.remove(from);
            s.expansions.insert(to.min(s.expansions.len()), r);
        }
        Ok(())
    })
}

/// The full value of an item, for its editor (a secret too: the editor opens it hidden).
#[tauri::command(async)]
pub fn item_value(state: S, kind: String, id: String) -> Result<String, String> {
    state.with_settings(|s| {
        if kind == "hotkey" {
            let r = &s.hotkeys[hotkey_index(s, &id).ok_or("item_gone")?];
            if r.is_locked() { Err("secret_locked".into()) } else { Ok(r.action_value.clone()) }
        } else {
            let r = &s.expansions[s.find_expansion(&id).ok_or("item_gone")?];
            if r.is_locked() { Err("secret_locked".into()) } else { Ok(r.replacement.clone()) }
        }
    })
}

/// "Kopyala": the item's content on the clipboard (rich text as HTML and plain text, a command by its name). A secret
/// goes with the privacy marks (no history, no cloud) and is cleared after 30 s if it is still the one we put there.
#[tauri::command(async)]
pub fn copy_item(state: S, kind: String, id: String) -> Result<bool, String> {
    let lang = if lang::turkish() { "tr" } else { "en" };
    let (value, rich, secret, action) = state.with_settings(|s| -> Result<_, String> {
        if kind == "hotkey" {
            let r = &s.hotkeys[hotkey_index(s, &id).ok_or("item_gone")?];
            if r.is_locked() {
                return Err("secret_locked".into());
            }
            Ok((r.action_value.clone(), r.is_rich, r.is_secret_slot(), r.action_type.clone()))
        } else {
            let r = &s.expansions[s.find_expansion(&id).ok_or("item_gone")?];
            if r.is_locked() {
                return Err("secret_locked".into());
            }
            Ok((r.replacement.clone(), r.is_rich, r.is_secret_slot(), "text".to_string()))
        }
    })?;
    use fk_win::clipboard;
    let written = if rich {
        clipboard::set_rich(&value, &fk_core::html::to_plain(&value))
    } else if action == "command" {
        clipboard::set_text(&fk_core::commands::label(&value, lang), false)
    } else {
        clipboard::set_text(&value, secret)
    }
    .map_err(|_| "clipboard_busy".to_string())?;
    if secret {
        std::thread::spawn(move || {
            std::thread::sleep(SECRET_CLIPBOARD);
            if clipboard::sequence() == written {
                let _ = clipboard::set_formats(&[], true);
            }
        });
    }
    Ok(secret)
}

#[tauri::command]
pub fn set_paused(app: AppHandle, paused: bool) {
    crate::set_paused(&app, paused);
}

/// Recording a shortcut in an editor: keys come as `fk://capture` and reach no other program meanwhile.
#[tauri::command]
pub fn capture(state: S, on: bool) {
    if let Some(e) = state.engine.get() {
        e.capture(on);
    }
}

/// What the editor says under a shortcut while it is typed: valid? taken by another item? Ctrl+Alt (AltGr) warning.
#[tauri::command(async)]
pub fn check_shortcut(state: S, shortcut: String, original: Option<String>, purpose: String) -> Value {
    let parsed = shortcut::parse(&shortcut).ok().filter(|p| p.key.is_some());
    let Some(p) = parsed else { return json!({ "ok": false }) };
    let canonical = p.canonical();
    let identity = shortcut::identity(&canonical);
    let own = original.as_deref().map(shortcut::identity);
    let conflict = state.with_settings(|s| {
        let hotkey = s.hotkeys.iter().any(|r| r.identity() == identity && own.as_deref() != Some(identity.as_str()));
        if hotkey && purpose != "send" {
            "hotkey"
        } else if purpose != "search" && purpose != "send" && shortcut::same_keys(&s.search_hotkey(), &canonical) {
            "search"
        } else if purpose != "pause" && purpose != "send" && shortcut::same_keys(&s.pause_hotkey(), &canonical) {
            "pause"
        } else {
            ""
        }
    });
    json!({
        "ok": true,
        "canonical": canonical,
        "keys": shortcut::display_parts(&canonical),
        "conflict": conflict,
        "ctrlAlt": shortcut::uses_ctrl_alt(&canonical),
        "noModifier": p.modifiers.is_empty(),
    })
}

/// The built-in commands, grouped, for the command picker.
#[tauri::command]
pub fn commands_catalog() -> Value {
    let lang = if lang::turkish() { "tr" } else { "en" };
    let groups: Vec<Value> = fk_core::commands::GROUPS
        .iter()
        .map(|g| {
            json!({
                "id": g.id,
                "label": if lang == "tr" { g.tr } else { g.en },
                "glyph": g.glyph,
                "commands": g.commands.iter().map(|c| json!({
                    "id": c.id,
                    "label": if lang == "tr" { c.tr } else { c.en },
                    "destructive": fk_core::commands::is_destructive(c.id),
                })).collect::<Vec<_>>(),
            })
        })
        .collect();
    json!(groups)
}

/// Programs with open windows (the excluded programs' "Ekle" menu): exe name and a window title.
#[tauri::command(async)]
pub fn open_programs() -> Vec<Value> {
    fk_win::foreground::open_programs(30).into_iter().map(|(exe, title)| json!({ "exe": exe, "title": title })).collect()
}

fn owner(window: &WebviewWindow) -> isize {
    window.hwnd().map(|h| h.0 as isize).unwrap_or(0)
}

/// "Gözat…": a program, a file or a folder (`what`: "program", "file", "folder", "exe" = only the exe name).
#[tauri::command(async)]
pub fn pick_path(window: WebviewWindow, what: String) -> Option<String> {
    let tr = lang::turkish();
    let title = match what.as_str() {
        "folder" => if tr { "Klasör Seç" } else { "Choose a Folder" },
        "program" | "exe" => if tr { "Program Seç" } else { "Choose a Program" },
        _ => if tr { "Dosya Seç" } else { "Choose a File" },
    };
    let programs: &[(&str, &str)] =
        &[(if tr { "Programlar" } else { "Programs" }, "*.exe;*.bat;*.cmd;*.lnk;*.msc"), (if tr { "Tüm dosyalar" } else { "All files" }, "*.*")];
    let all: &[(&str, &str)] = &[(if tr { "Tüm dosyalar" } else { "All files" }, "*.*")];
    let filters = if matches!(what.as_str(), "program" | "exe") { programs } else { all };
    let path = dialogs::open(title, filters, owner(&window), what == "folder")?;
    if what == "exe" {
        return path.file_name().map(|n| n.to_string_lossy().to_lowercase());
    }
    Some(path.display().to_string())
}

// ------------------------------------------------------------------ export and import

#[derive(Deserialize, Debug, Clone, Copy)]
#[serde(rename_all = "camelCase")]
pub struct CategoriesInput {
    pub hotkeys: bool,
    pub expansions: bool,
    pub appearance: bool,
    pub behavior: bool,
    pub update: bool,
}

impl From<CategoriesInput> for Categories {
    fn from(c: CategoriesInput) -> Self {
        Categories { hotkeys: c.hotkeys, expansions: c.expansions, appearance: c.appearance, behavior: c.behavior, update: c.update }
    }
}

/// How many secrets the chosen categories hold (the window asks before writing them in plain text).
#[tauri::command]
pub fn export_secret_count(state: S, what: CategoriesInput) -> usize {
    state.with_settings(|s| {
        let h = if what.hotkeys { s.hotkeys.iter().filter(|r| r.is_secret_slot() && !r.is_locked()).count() } else { 0 };
        let e = if what.expansions { s.expansions.iter().filter(|r| r.is_secret_slot() && !r.is_locked()).count() } else { 0 };
        h + e
    })
}

/// "Dışa Aktar": Windows' Save As, then the file is written whole (atomically). None = cancelled.
#[tauri::command(async)]
pub fn export_settings(window: WebviewWindow, state: S, what: CategoriesInput, include_secrets: bool) -> Result<Option<Value>, String> {
    let tr = lang::turkish();
    let now = chrono::Local::now().naive_local();
    let name = import_export::export_filename(if tr { "tr" } else { "en" }, &now);
    let Some(path) = dialogs::save(
        if tr { "Ayarları Dışa Aktar" } else { "Export Settings" },
        &name,
        &[(if tr { "JSON dosyaları" } else { "JSON files" }, "*.json")],
        dialogs::documents_dir().as_deref(),
        owner(&window),
    ) else {
        return Ok(None);
    };
    let doc = state.with_settings(|s| import_export::export_document(s, what.into(), include_secrets));
    let counts = (
        doc["hotkeys"].as_array().map_or(0, Vec::len),
        doc["expansions"].as_array().map_or(0, Vec::len),
    );
    fk_win::settings_io::atomic_write(&path, &pretty(&doc), None).map_err(|_| "export_error".to_string())?;
    Ok(Some(json!({ "file": path.display().to_string(), "hotkeys": counts.0, "expansions": counts.1 })))
}

/// "Klasörü Aç" after an export: Explorer with the file selected.
#[tauri::command]
pub fn show_in_folder(path: String) {
    let p = PathBuf::from(&path);
    if p.is_file() {
        let _ = crate::spawn_quiet("explorer.exe", &[&format!("/select,{}", p.display())]);
    } else if p.is_dir() {
        let _ = crate::spawn_quiet("explorer.exe", &[&p.display().to_string()]);
    }
}

/// The file chosen for import, kept between the preview and "İçe Aktar".
static PENDING_IMPORT: Mutex<Option<(PathBuf, Value)>> = Mutex::new(None);

/// Reads an import file: ≤ 20 MB, UTF-8 (a BOM is fine), a JSON object.
pub fn read_import_file(path: &std::path::Path) -> Result<Value, &'static str> {
    let meta = std::fs::metadata(path).map_err(|_| "path_not_found")?;
    if !meta.is_file() {
        return Err("path_not_found");
    }
    if meta.len() > MAX_IMPORT_BYTES {
        return Err("invalid_file");
    }
    let bytes = std::fs::read(path).map_err(|_| "read_failed")?;
    let bytes = bytes.strip_prefix(b"\xEF\xBB\xBF").unwrap_or(&bytes);
    let v: Value = serde_json::from_slice(bytes).map_err(|_| "invalid_json")?;
    if !v.is_object() {
        return Err("invalid_file");
    }
    Ok(v)
}

fn preview(plan: &import_export::ImportPlan, file: &Value, lang: &str) -> Value {
    let type_label = |t: &str| -> String {
        let tr = lang == "tr";
        match t {
            "text" => if tr { "Metin" } else { "Text" },
            "command" => if tr { "Sistem Komutu" } else { "System Command" },
            "open_url" => if tr { "Web Sitesi" } else { "Website" },
            "open_file" => if tr { "Dosya Aç" } else { "Open File" },
            "run_program" => if tr { "Program Çalıştır" } else { "Run Program" },
            "shortcut" => if tr { "Kısayol Gönder" } else { "Send Keys" },
            other => other,
        }
        .to_string()
    };
    let lines: Vec<Value> = plan
        .hotkeys
        .iter()
        .flatten()
        .map(|r| {
            let shown = if r.is_secret_slot() { crate::appstate::MASK.to_string() } else { r.action_value.clone() };
            let (risk, text) = fk_core::commands::describe(&r.shortcut, &r.action_type, &shown, &type_label(&r.action_type), lang);
            json!({ "risky": risk != fk_core::commands::Risk::Normal, "text": text })
        })
        .collect();
    let has = |k: &str| file.get(k).is_some();
    let any = |keys: &[&str]| keys.iter().any(|k| has(k));
    let appearance = any(&["theme", "accent", "language", "design"]);
    let behavior = any(&["start_minimized", "show_notifications", "expand_in_remote_windows", "excluded_apps", "search_hotkey", "undo_backspace", "pause_hotkey", "sort"]);
    let update = any(&["update_url", "auto_update_check", "auto_update_install"]);
    json!({
        "has": {
            "hotkeys": has("hotkeys"),
            "expansions": has("expansions"),
            "appearance": appearance,
            "behavior": behavior,
            "update": update,
        },
        "hotkeys": plan.hotkeys.as_ref().map_or(0, Vec::len),
        "expansions": plan.expansions.as_ref().map_or(0, Vec::len),
        "risky": lines.iter().filter(|l| l["risky"] == true).count(),
        "lines": lines,
        "invalid": plan.dropped_hotkeys.len() + plan.dropped_expansions.len(),
        "foreignSecrets": plan.dropped_secrets.len(),
        "rejected": plan.rejected,
        "updateUrl": plan.updates.get("update_url").and_then(Value::as_str).is_some_and(|u| !u.is_empty()),
    })
}

/// "İçe Aktar", step 1: the file (Windows' Open dialog), read and checked; nothing changes yet. None = cancelled.
#[tauri::command(async)]
pub fn import_open(window: WebviewWindow) -> Result<Option<Value>, String> {
    let tr = lang::turkish();
    let Some(path) = dialogs::open(
        if tr { "Ayarları İçe Aktar" } else { "Import Settings" },
        &[(if tr { "JSON dosyaları" } else { "JSON files" }, "*.json"), (if tr { "Tüm dosyalar" } else { "All files" }, "*.*")],
        owner(&window),
        false,
    ) else {
        return Ok(None);
    };
    let file = read_import_file(&path).map_err(|e| e.to_string())?;
    let plan = import_export::prepare_import(&file, Categories::all(), &crate::appstate::CODEC).map_err(|e| e.to_string())?;
    let mut out = preview(&plan, &file, if tr { "tr" } else { "en" });
    out["file"] = json!(path.display().to_string());
    *PENDING_IMPORT.lock().unwrap_or_else(|e| e.into_inner()) = Some((path, file));
    Ok(Some(out))
}

/// "İçe Aktar", step 2: the chosen parts go in (`merge`: new items are added; otherwise the lists are replaced).
#[tauri::command(async)]
pub fn import_apply(state: S, what: CategoriesInput, merge: bool) -> Result<Value, String> {
    let Some((_, file)) = PENDING_IMPORT.lock().unwrap_or_else(|e| e.into_inner()).take() else {
        return Err("import_error".into());
    };
    let plan = import_export::prepare_import(&file, what.into(), &crate::appstate::CODEC).map_err(str::to_string)?;
    // the window showed every risky action and the user said yes
    let report = state.replace_all(|s| import_export::apply_import(s, plan, if merge { Mode::Merge } else { Mode::Replace }, true))?;
    Ok(json!({
        "addedHotkeys": report.added_hotkeys,
        "addedExpansions": report.added_expansions,
        "replaced": report.replaced_hotkeys || report.replaced_expansions,
        "settings": report.settings_changed,
        "skipped": report.skipped.len(),
    }))
}

/// The automatic backups (newest first): when, and the file.
#[tauri::command(async)]
pub fn list_backups(state: S) -> Vec<Value> {
    state
        .backups()
        .into_iter()
        .map(|(at, path)| json!({ "at": at.format("%Y-%m-%dT%H:%M:%S").to_string(), "path": path.display().to_string() }))
        .collect()
}

/// Restores a backup (only one of the app's own backup files).
#[tauri::command(async)]
pub fn restore_backup(state: S, path: String) -> Result<(), String> {
    let p = PathBuf::from(&path);
    if !state.backups().iter().any(|(_, b)| *b == p) {
        return Err("item_gone".into());
    }
    state.restore_backup(&p)
}

#[tauri::command(async)]
pub fn reset_usage(state: S) {
    state.reset_usage();
}

// ------------------------------------------------------------------ the same items on other PCs (sync.rs)

/// Folders worth offering (the OneDrive of this PC).
#[tauri::command(async)]
pub fn sync_suggestions() -> Vec<String> {
    crate::sync::suggestions().iter().map(|p| p.display().to_string()).collect()
}

/// Begins to sync through this folder. What the first round brought: `{ added, updated, removed, devices }`.
#[tauri::command(async)]
pub fn sync_choose(state: S, path: String) -> Result<Value, String> {
    let changes = state.sync.choose(&state, &PathBuf::from(path))?;
    Ok(json!({
        "added": changes.added, "updated": changes.updated, "removed": changes.removed, "devices": state.sync.view().devices.len(),
    }))
}

#[tauri::command(async)]
pub fn sync_stop(state: S) {
    state.sync.stop(&state);
}

#[tauri::command(async)]
pub fn sync_hotkeys(state: S, on: bool) {
    state.sync.set_hotkeys(&state, on);
}

#[tauri::command(async)]
pub fn sync_open_folder(state: S) {
    if let Some(folder) = state.sync.view().folder {
        let _ = crate::spawn_quiet("explorer.exe", &[&folder.display().to_string()]);
    }
}

/// The app folder in Explorer (settings, backups, log).
#[tauri::command]
pub fn open_data_folder(state: S) {
    let _ = crate::spawn_quiet("explorer.exe", &[&state.dir.display().to_string()]);
}

/// The notice bar's link: only an https link on macik.com.tr ever opens.
#[tauri::command]
pub fn open_link(url: String) -> bool {
    crate::updater::validate_url(&url) && fk_win::system_cmds::open_url(&url).is_ok()
}

#[tauri::command(async)]
pub fn reload_settings(app: AppHandle) {
    crate::reload(&app);
}

// ------------------------------------------------------------------ the popup (popup.rs)

#[tauri::command]
pub fn popup_state(state: S) -> Option<crate::popup::Request> {
    state.popups.current()
}

#[tauri::command]
pub fn popup_size(app: AppHandle, window: WebviewWindow, width: u32, height: u32) {
    if window.label() == crate::popup::POPUP_LABEL {
        crate::popup::set_size(&app, width, height);
    }
}

#[tauri::command]
pub fn popup_close(app: AppHandle, window: WebviewWindow) {
    if window.label() == crate::popup::POPUP_LABEL {
        crate::popup::close(&app);
    }
}

/// The form's answers (field key → value), or cancel.
#[tauri::command]
pub fn popup_fill_done(app: AppHandle, state: S, window: WebviewWindow, id: u64, values: Option<Vec<(String, String)>>) {
    if window.label() != crate::popup::POPUP_LABEL {
        return;
    }
    let current = state.popups.current();
    if !matches!(&current, Some(crate::popup::Request::Fill { req }) if req.id == id) {
        return;
    }
    if let Some(e) = state.engine.get() {
        e.fill_done(id, values);
    }
    crate::popup::done(&app);
}

#[tauri::command]
pub fn popup_confirm_done(app: AppHandle, state: S, window: WebviewWindow, id: u64, yes: bool) {
    if window.label() != crate::popup::POPUP_LABEL {
        return;
    }
    let (command, from_sync) = match state.popups.current() {
        Some(crate::popup::Request::Confirm { id: i, command, from_sync, .. }) if i == id => (command, from_sync),
        _ => return,
    };
    if let Some(hotkey) = from_sync.filter(|_| yes) {
        // a round may be going on over a slow network
        let state = state.inner().clone();
        std::thread::spawn(move || state.sync.allow(&hotkey, &command));
    }
    if let Some(e) = state.engine.get() {
        e.confirm_done(id, yes);
    }
    crate::popup::done(&app);
}

/// The expansion editor's variables line: whether the text has `{{…}}` variables, and a one-line preview with today's
/// values (the clipboard and fields by bracketed names; the clipboard itself is never read).
#[tauri::command(async)]
pub fn variables_preview(text: String) -> Value {
    let lang = if lang::turkish() { fk_core::variables::Lang::Tr } else { fk_core::variables::Lang::En };
    let now = chrono::Local::now().naive_local();
    let has = fk_core::variables::has_placeholders(&text);
    let preview = if has { fk_core::variables::preview(&text, lang, &now) } else { String::new() };
    json!({ "has": has, "preview": preview })
}

/// Quick Search's list for `query`, best first (at most 60 rows).
#[tauri::command(async)]
pub fn search_query(state: S, query: String) -> Vec<Value> {
    let lang = if lang::turkish() { fk_core::variables::Lang::Tr } else { fk_core::variables::Lang::En };
    let now = chrono::Local::now().naive_local();
    let (entries, by_use) = state.with_settings(|s| (fk_core::search::build_entries(&s.expansions, lang, &now), s.str_of("sort") == "usage"));
    let usage = state.usage();
    let mut ranked: Vec<&fk_core::search::SearchEntry> = fk_core::search::rank(&entries, &query);
    if by_use && query.trim().is_empty() {
        let ids: Vec<String> = ranked.iter().map(|e| e.trigger.clone()).collect();
        let order = usage.order_by_use(Kind::Expansion, &ids);
        ranked = order.into_iter().map(|i| ranked[i]).collect();
    }
    ranked
        .into_iter()
        .take(60)
        .map(|e| {
            json!({
                "trigger": e.trigger,
                "line": fk_core::search::summary_line(e),
                "rich": e.rich,
                "secret": e.secret,
                "dynamic": e.dynamic,
                "enabled": e.enabled,
                "uses": usage.get(Kind::Expansion, &e.trigger).count,
            })
        })
        .collect()
}

/// Quick Search chose `trigger`: the popup closes and the engine types it into the window it was opened over.
#[tauri::command]
pub fn search_pick(app: AppHandle, state: S, window: WebviewWindow, trigger: String) {
    if window.label() != crate::popup::POPUP_LABEL {
        return;
    }
    let Some(crate::popup::Request::Search { target }) = state.popups.current() else { return };
    crate::popup::done(&app);
    if let Some(e) = state.engine.get() {
        e.search_insert(&trigger, target);
    }
}

// ------------------------------------------------------------------ the notice window (app_shell::toast)

#[tauri::command]
pub fn toast_state(state: S) -> Option<app_shell::toast::Toast> {
    state.toasts.current()
}

#[tauri::command]
pub fn toast_hide(app: AppHandle, state: S, window: WebviewWindow) {
    if window.label() == app_shell::toast::TOAST_LABEL {
        state.toasts.clear();
        app_shell::toast::hide(&app);
    }
}

/// The notice's button: "update" opens the update, "show" the window.
#[tauri::command]
pub fn toast_action(app: AppHandle, state: S, window: WebviewWindow, action: String) {
    if window.label() != app_shell::toast::TOAST_LABEL {
        return;
    }
    state.toasts.clear();
    app_shell::toast::hide(&app);
    match action.as_str() {
        "update" => crate::open_update(&app),
        "show" => crate::show_window(&app),
        _ => {}
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn settings() -> Settings {
        let mut s = Settings::default();
        s.hotkeys.push(HotkeyRecord::new("ctrl+alt+m", "open_url", "https://macik.com.tr"));
        s.expansions.push(ExpansionRecord::new("mrb", "Merhaba", false, false, true, false, None));
        s
    }

    fn hk(shortcut: &str, action: &str, value: &str) -> HotkeyInput {
        HotkeyInput { shortcut: shortcut.into(), action: action.into(), value: value.into(), enabled: true, ..Default::default() }
    }

    #[test]
    fn a_new_hotkey_is_checked_and_stored_canonically() {
        let s = settings();
        let r = build_hotkey(&hk("Shift+Ctrl+K", "text", "  selam  "), &s, None).unwrap();
        assert_eq!((r.shortcut.as_str(), r.action_value.as_str()), ("ctrl+shift+k", "selam"));
        assert_eq!(build_hotkey(&hk("Ctrl+Alt+M", "text", "x"), &s, None), Err("hotkey_exists"));
        assert_eq!(build_hotkey(&hk("", "text", "x"), &s, None), Err("shortcut_required"));
        assert_eq!(build_hotkey(&hk("ctrl+alt", "text", "x"), &s, None), Err("shortcut_invalid"));
        assert_eq!(build_hotkey(&hk("ctrl+k", "text", "   "), &s, None), Err("fill_all_fields"));
        assert_eq!(build_hotkey(&hk("ctrl+k", "nope", "x"), &s, None), Err("action_invalid"));
        assert_eq!(build_hotkey(&hk("ctrl+k", "shortcut", "ctrl"), &s, None), Err("send_keys_invalid"));
        assert_eq!(build_hotkey(&hk("ctrl+k", "shortcut", "Win+D"), &s, None).unwrap().action_value, "win+d");
        assert_eq!(build_hotkey(&hk("ctrl+k", "command", "kilitle"), &s, None).unwrap().action_value, "kilitle");
        assert_eq!(build_hotkey(&hk("ctrl+k", "command", "a\nb"), &s, None), Err("command_invalid"));
        // editing keeps its own shortcut, and a vanished item saves nothing
        assert!(build_hotkey(&hk("ctrl+alt+m", "open_url", "macik.com.tr"), &s, Some("Ctrl + Alt + M")).is_ok());
        assert_eq!(build_hotkey(&hk("ctrl+j", "text", "x"), &s, Some("ctrl+q")), Err("item_gone"));
    }

    #[test]
    fn only_a_plain_text_hotkey_can_be_secret_and_it_keeps_its_spaces() {
        let s = settings();
        let mut input = hk("ctrl+p", "text", " şifre 12\n");
        input.secret = true;
        input.dynamic = true;
        let r = build_hotkey(&input, &s, None).unwrap();
        assert!(r.is_secret_slot() && !r.dynamic);
        assert_eq!(r.action_value, " şifre 12");
        input.rich = true;
        assert!(!build_hotkey(&input, &s, None).unwrap().is_secret);
        input.action = "open_file".into();
        input.value = r"C:\a.txt".into();
        assert!(!build_hotkey(&input, &s, None).unwrap().is_secret);
    }

    #[test]
    fn expansions_are_one_word_and_unique() {
        let s = settings();
        let e = |t: &str, x: &str| ExpansionInput { trigger: t.into(), text: x.into(), case_adapt: true, enabled: true, ..Default::default() };
        assert_eq!(build_expansion(&e("mrb", "x"), &s, None), Err("trigger_exists"));
        assert_eq!(build_expansion(&e("a b", "x"), &s, None), Err("trigger_space"));
        assert_eq!(build_expansion(&e("  ", "x"), &s, None), Err("trigger_required"));
        assert_eq!(build_expansion(&e("tt", "  "), &s, None), Err("fill_all_fields"));
        let r = build_expansion(&e(" tsk ", "Teşekkürler {{tarih}}"), &s, None).unwrap();
        assert_eq!(r.trigger, "tsk");
        assert!(r.dynamic, "variables on by default when the text has some");
        // editing: the same trigger is fine, renaming onto another is not
        assert!(build_expansion(&e("mrb", "Selam"), &s, Some("mrb")).is_ok());
        let mut s2 = s.clone();
        s2.expansions.push(ExpansionRecord::new("tsk", "x", false, false, true, false, None));
        assert_eq!(build_expansion(&e("mrb", "x"), &s2, Some("tsk")), Err("trigger_exists"));
        let mut secret = e("pp", "gizli\r\n");
        secret.secret = true;
        secret.dynamic = Some(true);
        let r = build_expansion(&secret, &s, None).unwrap();
        assert!(r.is_secret_slot() && !r.fills_variables());
        assert_eq!(r.replacement, "gizli");
    }

    #[test]
    fn settings_values_are_checked() {
        assert_eq!(setting_value("theme", &json!("dark")), Some(json!("dark")));
        assert_eq!(setting_value("theme", &json!("blue")), None);
        assert_eq!(setting_value("accent", &json!("violet")), Some(json!("violet")));
        assert_eq!(setting_value("design", &json!("glass")), Some(json!("glass")));
        assert_eq!(setting_value("show_notifications", &json!("yes")), None);
        assert_eq!(setting_value("search_hotkey", &json!("Shift+Ctrl+Space")), Some(json!("ctrl+shift+space")));
        assert_eq!(setting_value("search_hotkey", &json!("k")), None, "a modifier is needed");
        assert_eq!(setting_value("search_hotkey", &json!("")), Some(json!("")));
        assert_eq!(setting_value("excluded_apps", &json!([r"C:\x\Notepad.EXE", "notepad.exe"])), Some(json!(["notepad.exe"])));
        assert_eq!(setting_value("update_url", &json!("https://evil")), None, "not settable from the window");
    }

    #[test]
    fn an_import_file_must_be_a_json_object() {
        let dir = std::env::temp_dir().join(format!("fk2-import-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let p = dir.join("a.json");
        std::fs::write(&p, "\u{feff}{\"expansions\": []}").unwrap();
        assert!(read_import_file(&p).is_ok());
        std::fs::write(&p, "[1]").unwrap();
        assert_eq!(read_import_file(&p), Err("invalid_file"));
        std::fs::write(&p, "{nope").unwrap();
        assert_eq!(read_import_file(&p), Err("invalid_json"));
        assert_eq!(read_import_file(&dir.join("none.json")), Err("path_not_found"));
        let _ = std::fs::remove_dir_all(&dir);
    }
}
