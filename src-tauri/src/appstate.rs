//! What the running app keeps: the settings (`config.json`, the same file as 1.x), the engine, the use counts,
//! the popups and the update. Every change the window must see bumps `rev`; the emitter (lib.rs) sends the new state.
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Mutex, MutexGuard, OnceLock};
use std::time::Duration;

use chrono::Utc;
use fk_core::config::Settings;
use fk_core::records::{ExpansionRecord, HotkeyRecord};
use fk_core::usage::{Kind, Usage};
use fk_engine::{Engine, HotkeyState, Options, Status};
use fk_win::dpapi::Dpapi;
use fk_win::settings_io::{self, Store, Unavailable, Warning};
use serde::Serialize;
use serde_json::{Value, json};

use app_shell::update::Updates;
use crate::sync::{self, Sync};
use crate::{popup, tray};

/// Seals and opens secret values (DPAPI, the current Windows account).
pub static CODEC: Dpapi = Dpapi;

/// The user was active this recently: an automatic update install waits (updatestate.rs `Moment.window`).
pub const ACTIVE_FOR: Duration = Duration::from_secs(120);

/// A text shown on list cards instead of a secret value.
pub const MASK: &str = "••••••••";

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

pub struct AppState {
    settings: Mutex<Settings>,
    store: Mutex<Store<'static>>,
    /// What the load found (a broken file restored, secrets of another account...): the window shows it once.
    warnings: Mutex<Vec<Warning>>,
    /// The settings file did not exist at start (first run: Start at Login goes on, the window opens).
    pub first_run: bool,
    /// Bumped by every change the window shows (settings, registration, pause, usage).
    pub rev: AtomicU64,
    /// Bumped by window shows, so the state goes out right away.
    pub kick: AtomicU64,
    pub quitting: AtomicBool,
    pub engine: OnceLock<Engine>,
    usage: Mutex<Usage>,
    usage_dirty: AtomicBool,
    /// The external change last seen as corrupt (warned once per state).
    external_bad: Mutex<Option<Unavailable>>,
    /// The update on offer and what is happening to it.
    pub update: Updates,
    /// The app folder (`%APPDATA%\FlexiKey`): settings, usage, the log, the update check's time stamp.
    pub dir: PathBuf,
    /// The desktop notices (app_shell::toast).
    pub toasts: app_shell::toast::Toasts,
    /// Quick Search, fill-in forms and confirmations (popup.rs).
    pub popups: popup::Popups,
    /// The same items on the user's other PCs (sync.rs).
    pub sync: Sync,
}

/// A warning for the window: a key of the UI's dictionary and its argument.
#[derive(Serialize, Clone, Debug, PartialEq)]
pub struct WarningView {
    pub key: &'static str,
    pub arg: String,
}

/// Items may be missing after this load: they were not deleted by the user.
fn may_miss_items(w: &Warning) -> bool {
    !matches!(w, Warning::SecretLocked(_))
}

pub fn warning_view(w: &Warning) -> WarningView {
    let (key, arg) = match w {
        Warning::ReadFailedBackup(p) => ("settings_read_failed_backup", p.clone()),
        Warning::ReadFailedDefaults(p) => ("settings_read_failed_defaults", p.clone()),
        Warning::CorruptRestored(p) => ("settings_corrupt_restored", p.clone()),
        Warning::CorruptDefaults(p) => ("settings_corrupt_defaults", p.clone()),
        Warning::SecretLocked(n) => ("secret_locked_warning", n.to_string()),
        Warning::InvalidRecords(n, p) => ("invalid_records_warning", format!("{n}|{p}")),
    };
    WarningView { key, arg }
}

impl AppState {
    /// Loads the settings (never fails: a broken file is set aside and the backup or the defaults are used).
    pub fn load(dir: PathBuf, update: Updates) -> AppState {
        AppState::load_from(settings_io::config_path(), dir, update)
    }

    fn load_from(path: PathBuf, dir: PathBuf, update: Updates) -> AppState {
        let first_run = !path.exists();
        let mut store = Store::new(path, &CODEC);
        let (settings, warnings) = store.load();
        crate::lang::set_turkish(crate::lang::ui_turkish(&settings.language()));
        let sync = Sync::load(&dir);
        sync.rejoin.store(first_run || warnings.iter().any(may_miss_items), Ordering::SeqCst);
        let usage = std::fs::read(dir.join("usage.json")).map(|b| Usage::parse(&b)).unwrap_or_default();
        AppState {
            settings: Mutex::new(settings),
            store: Mutex::new(store),
            warnings: Mutex::new(warnings),
            first_run,
            rev: AtomicU64::new(1),
            kick: AtomicU64::new(0),
            quitting: AtomicBool::new(false),
            engine: OnceLock::new(),
            usage: Mutex::new(usage),
            usage_dirty: AtomicBool::new(false),
            external_bad: Mutex::new(None),
            update,
            dir,
            toasts: app_shell::toast::Toasts::new(),
            popups: popup::Popups::new(),
            sync,
        }
    }

    pub fn bump(&self) {
        self.rev.fetch_add(1, Ordering::Relaxed);
    }

    /// A copy of the settings now.
    pub fn settings(&self) -> Settings {
        lock(&self.settings).clone()
    }

    pub fn with_settings<R>(&self, f: impl FnOnce(&Settings) -> R) -> R {
        f(&lock(&self.settings))
    }

    pub fn status(&self) -> Status {
        self.engine.get().map(Engine::status).unwrap_or_default()
    }

    pub fn paused(&self) -> bool {
        self.status().paused
    }

    pub fn menu_state(&self, window_visible: bool) -> tray::MenuState {
        let offer = self.update.offer().map(|o| o.version);
        let paused = self.paused();
        self.with_settings(|s| tray::menu_state(s, paused, window_visible, offer))
    }

    /// The engine gets the items and options of `s`.
    fn apply_to_engine(&self, s: &Settings) {
        if let Some(e) = self.engine.get() {
            let mut opts = Options::from_settings(s, !crate::lang::turkish());
            opts.ask_first = self.sync.asks(s);
            e.apply(s.hotkeys.clone(), s.expansions.clone(), opts);
        }
    }

    /// Starts the engine with the loaded settings.
    pub fn start_engine(&self, host: std::sync::Arc<dyn fk_engine::Host>) {
        let engine = Engine::start(host);
        let _ = self.engine.set(engine);
        let s = self.settings();
        self.apply_to_engine(&s);
    }

    /// Changes the settings: `f` edits a copy, which is saved; only a save that worked replaces what the app uses.
    /// The engine, the language and the window follow. Returns `f`'s value.
    pub fn change<R>(&self, f: impl FnOnce(&mut Settings) -> Result<R, String>) -> Result<R, String> {
        // the command line may have written a moment ago (the watcher looks once a second): its change stays
        let _ = self.reload_external();
        let mut guard = lock(&self.settings);
        let mut next = guard.clone();
        let out = f(&mut next)?;
        if let Err(e) = lock(&self.store).save(&next, false) {
            crate::log_tagged(&self.dir, "settings", &format!("save failed: {e}"));
            return Err(match e {
                settings_io::SaveError::Busy => "settings_busy".into(),
                settings_io::SaveError::Seal(_) => "encryption_failed".into(),
                settings_io::SaveError::Io(_) => "save_failed".into(),
            });
        }
        let language_changed = guard.language() != next.language();
        *guard = next.clone();
        drop(guard);
        if language_changed {
            crate::lang::set_turkish(crate::lang::ui_turkish(&next.language()));
        }
        self.apply_to_engine(&next);
        self.prune_usage(&next);
        self.bump();
        Ok(out)
    }

    /// The settings as the file has them now. `incomplete`: what is missing was not deleted by the user (told to the sync
    /// under the same lock, so that no round sees the one without the other).
    fn replace_settings(&self, s: &Settings, incomplete: bool) {
        let mut guard = lock(&self.settings);
        if incomplete {
            self.sync.rejoin.store(true, Ordering::SeqCst);
        }
        *guard = s.clone();
    }

    /// The settings file changed outside the app (the CLI, an editor): read strictly and used silently. A broken or
    /// unreadable file is never repaired from here; it is reported once per state (`Err`).
    pub fn reload_external(&self) -> Option<Result<(), Unavailable>> {
        let changed = lock(&self.store).read_external_change()?;
        match changed {
            Ok((s, report)) => {
                *lock(&self.external_bad) = None;
                let language_changed = self.with_settings(|old| old.language() != s.language());
                self.replace_settings(&s, !report.invalid.is_empty());
                if language_changed {
                    crate::lang::set_turkish(crate::lang::ui_turkish(&s.language()));
                }
                self.apply_to_engine(&s);
                self.bump();
                Some(Ok(()))
            }
            Err(e) => {
                let mut bad = lock(&self.external_bad);
                if *bad == Some(e) {
                    return None;
                }
                *bad = Some(e);
                Some(Err(e))
            }
        }
    }

    /// "Yapılandırmayı Yeniden Yükle": the file as it is now (a broken one is set aside like at start), then the hook
    /// and every hotkey again.
    pub fn reload(&self) -> Vec<Warning> {
        let (s, warnings) = lock(&self.store).load();
        crate::lang::set_turkish(crate::lang::ui_turkish(&s.language()));
        self.replace_settings(&s, warnings.iter().any(may_miss_items));
        self.apply_to_engine(&s);
        if let Some(e) = self.engine.get() {
            e.refresh();
        }
        if !warnings.is_empty() {
            *lock(&self.warnings) = warnings.clone();
        }
        self.bump();
        warnings
    }

    /// The warnings of the load, once (the window shows them).
    pub fn take_warnings(&self) -> Vec<WarningView> {
        std::mem::take(&mut *lock(&self.warnings)).iter().map(warning_view).collect()
    }

    pub fn backups(&self) -> Vec<(chrono::NaiveDateTime, PathBuf)> {
        lock(&self.store).backups()
    }

    pub fn backup_now(&self) {
        lock(&self.store).backup_now();
    }

    /// Everything is about to be replaced: what is here now goes to the backups (whenever the last one was).
    pub fn replace_all<R>(&self, f: impl FnOnce(&mut Settings) -> R) -> Result<R, String> {
        self.backup_now();
        self.change(|s| {
            let before = s.clone();
            let out = f(s);
            if self.sync.is_on() {
                fk_core::sync::keep_secrets(&before, s);
            }
            Ok(out)
        })
    }

    /// Restores a backup: its items and settings replace the current ones.
    pub fn restore_backup(&self, path: &std::path::Path) -> Result<(), String> {
        let data = settings_io::read_with_retry(path).map_err(|_| "read_failed".to_string())?;
        let (restored, _) = Settings::parse(&data, &CODEC).map_err(|_| "invalid_file".to_string())?;
        self.replace_all(|s| *s = restored)
    }

    // ---------------------------------------------------------------- use counts (usage.json)

    pub fn record_use(&self, kind: Kind, id: &str) {
        lock(&self.usage).record(kind, id, Utc::now());
        self.usage_dirty.store(true, Ordering::Relaxed);
        self.bump();
    }

    pub fn rename_use(&self, kind: Kind, old: &str, new: &str) {
        lock(&self.usage).rename(kind, old, new);
        self.usage_dirty.store(true, Ordering::Relaxed);
    }

    fn prune_usage(&self, s: &Settings) {
        let exps: Vec<String> = s.expansions.iter().map(ExpansionRecord::identity).collect();
        let hks: Vec<String> = s.hotkeys.iter().map(HotkeyRecord::identity).collect();
        if lock(&self.usage).prune(&exps, &hks) {
            self.usage_dirty.store(true, Ordering::Relaxed);
        }
    }

    pub fn reset_usage(&self) {
        lock(&self.usage).reset();
        self.usage_dirty.store(true, Ordering::Relaxed);
        self.flush_usage();
        self.bump();
    }

    /// Writes `usage.json` when something changed (the watcher calls this every few seconds, and at exit).
    pub fn flush_usage(&self) {
        if !self.usage_dirty.swap(false, Ordering::Relaxed) {
            return;
        }
        let bytes = lock(&self.usage).to_bytes();
        if settings_io::atomic_write(&self.dir.join("usage.json"), &bytes, None).is_err() {
            self.usage_dirty.store(true, Ordering::Relaxed);
        }
    }

    pub fn usage(&self) -> Usage {
        lock(&self.usage).clone()
    }

    // ---------------------------------------------------------------- the window's view

    /// Everything the window shows (`AppView` in src/lib/api.ts).
    pub fn view(&self, autostart: bool) -> Value {
        let s = self.settings();
        let status = self.status();
        let usage = self.usage();
        let lang = if crate::lang::turkish() { "tr" } else { "en" };
        let states: std::collections::HashMap<&str, HotkeyState> =
            status.registration.hotkeys.iter().map(|(id, st)| (id.as_str(), *st)).collect();
        let hotkeys: Vec<Value> = s
            .hotkeys
            .iter()
            .enumerate()
            .map(|(i, r)| {
                let id = r.identity();
                let c = usage.get(Kind::Hotkey, &id);
                hotkey_view(i, r, states.get(id.as_str()).copied().unwrap_or_default(), c, lang)
            })
            .collect();
        let expansions: Vec<Value> = s
            .expansions
            .iter()
            .enumerate()
            .map(|(i, r)| expansion_view(i, r, usage.get(Kind::Expansion, &r.identity())))
            .collect();
        let notice = crate::updater::last_notice()
            .and_then(|n| crate::remote_notice::parse_notice(&n, lang, Utc::now().timestamp()))
            .filter(|n| n.id != s.str_of("dismissed_notice"));
        json!({
            "rev": self.rev.load(Ordering::Relaxed),
            "version": env!("CARGO_PKG_VERSION"),
            "lang": lang,
            "settings": {
                "language": match s.language().as_str() { "tr" => "tr", "en" => "en", _ => "auto" },
                "theme": s.theme(),
                "accent": s.accent(),
                "design": s.design(),
                "startMinimized": s.bool_of("start_minimized"),
                "showNotifications": s.bool_of("show_notifications"),
                "expandInRemote": s.bool_of("expand_in_remote_windows"),
                "excludedApps": s.excluded_apps(),
                "searchHotkey": s.search_hotkey(),
                "pauseHotkey": s.pause_hotkey(),
                "undoBackspace": s.bool_of("undo_backspace"),
                "sort": if s.str_of("sort") == "usage" { "usage" } else { "manual" },
                "autoUpdateCheck": s.bool_of("auto_update_check"),
                "autoUpdateInstall": s.bool_of("auto_update_install"),
                "autostart": autostart,
            },
            "status": {
                "paused": status.paused,
                "hook": status.hook,
                "search": status.registration.search,
                "pause": status.registration.pause,
            },
            "hotkeys": hotkeys,
            "expansions": expansions,
            "notice": notice,
            "secretsAvailable": fk_win::dpapi::protect("x").is_some(),
            "dataDir": self.dir.display().to_string(),
            "sync": sync_view(&self.sync.view()),
        })
    }
}

fn sync_view(v: &sync::View) -> Value {
    json!({
        "state": v.state.word(),
        "folder": v.folder.as_ref().map(|f| f.display().to_string()),
        "hotkeys": v.hotkeys,
        "devices": v.devices.iter().map(|(name, at)| json!({ "name": name, "at": at })).collect::<Vec<_>>(),
        "tooNew": v.too_new,
    })
}

/// The value as the list shows it: secrets masked, rich text as plain text, a command by its name.
pub fn shown_value(action_type: &str, value: &str, rich: bool, secret: bool, lang: &str) -> String {
    if secret {
        return MASK.into();
    }
    match action_type {
        "command" => fk_core::commands::label(value, lang),
        _ if rich => fk_core::html::to_plain(value),
        _ => value.into(),
    }
}

fn hotkey_view(index: usize, r: &HotkeyRecord, state: HotkeyState, c: fk_core::usage::Counter, lang: &str) -> Value {
    let secret = r.is_secret_slot();
    let risk = match fk_core::commands::classify(&r.action_type, &r.action_value) {
        fk_core::commands::Risk::Normal => "normal",
        fk_core::commands::Risk::Destructive => "destructive",
        fk_core::commands::Risk::Launch => "launch",
        fk_core::commands::Risk::Custom => "custom",
        fk_core::commands::Risk::Invalid => "invalid",
    };
    json!({
        "index": index,
        "id": r.identity(),
        "shortcut": r.shortcut,
        "keys": fk_core::shortcut::display_parts(&r.shortcut),
        "action": r.action_type,
        "value": if secret || r.is_locked() { String::new() } else { r.action_value.clone() },
        "shown": if r.is_locked() { String::new() } else { shown_value(&r.action_type, &r.action_value, r.is_rich, secret, lang) },
        "enabled": r.enabled,
        "rich": r.is_rich,
        "secret": secret,
        "locked": r.is_locked(),
        "dynamic": r.fills_variables(),
        "risk": risk,
        "state": if r.enabled { state } else { HotkeyState::Disabled },
        "uses": c.count,
        "lastUsed": c.last,
    })
}

fn expansion_view(index: usize, r: &ExpansionRecord, c: fk_core::usage::Counter) -> Value {
    let secret = r.is_secret_slot();
    json!({
        "index": index,
        "id": r.identity(),
        "trigger": r.trigger,
        "value": if secret || r.is_locked() { String::new() } else { r.replacement.clone() },
        "shown": if r.is_locked() { String::new() } else { shown_value("text", &r.replacement, r.is_rich, secret, "") },
        "enabled": r.enabled,
        "rich": r.is_rich,
        "secret": secret,
        "locked": r.is_locked(),
        "caseAdapt": r.adapts_case(),
        "caseAsked": r.case_adapt,
        "immediate": r.immediate,
        "dynamic": r.fills_variables(),
        "uses": c.count,
        "lastUsed": c.last,
    })
}

#[cfg(test)]
impl AppState {
    /// A whole PC in a folder of its own, for the tests of sync.rs.
    pub fn in_folder(dir: &std::path::Path, pc: &str) -> AppState {
        std::fs::create_dir_all(dir).unwrap();
        let mut state = AppState::load_from(dir.join("config.json"), dir.into(), Updates::restore(dir, dir));
        let rejoin = state.sync.rejoin.load(Ordering::SeqCst);
        state.sync = Sync::load_as(dir, pc);
        state.sync.rejoin.store(rejoin, Ordering::SeqCst);
        state
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn secrets_and_rich_text_are_shown_safely() {
        assert_eq!(shown_value("text", "parola123", false, true, "tr"), MASK);
        assert_eq!(shown_value("text", "<b>Merhaba</b> dünya", true, false, "tr"), "Merhaba dünya");
        assert_eq!(shown_value("command", "kilitle", false, false, "tr"), fk_core::commands::label("kilitle", "tr"));
        assert_eq!(shown_value("open_url", "https://macik.com.tr", false, false, "en"), "https://macik.com.tr");
    }

    #[test]
    fn a_secret_hotkey_never_carries_its_value_to_the_window() {
        let mut r = HotkeyRecord::new("ctrl+alt+p", "text", "gizli-deger");
        r.is_secret = true;
        let v = hotkey_view(0, &r, HotkeyState::Ok, Default::default(), "tr");
        assert_eq!(v["value"], "");
        assert_eq!(v["shown"], MASK);
        assert!(!v.to_string().contains("gizli-deger"));
        assert_eq!(v["keys"], json!(["Ctrl", "Alt", "P"]));
        // a disabled hotkey says so, whatever the registration said
        r.enabled = false;
        assert_eq!(hotkey_view(0, &r, HotkeyState::Ok, Default::default(), "tr")["state"], "disabled");
    }

    #[test]
    fn a_secret_expansion_never_carries_its_value_to_the_window() {
        let r = ExpansionRecord::new("pp", "gizli-deger", false, true, true, false, None);
        let v = expansion_view(3, &r, fk_core::usage::Counter { count: 4, last: 10 });
        assert!(!v.to_string().contains("gizli-deger"));
        assert_eq!((v["uses"].as_u64(), v["index"].as_u64()), (Some(4), Some(3)));
    }
}
