//! FlexiKey 2.0: the window, the tray, the popups and the update around the engine (fk-engine). The UI (Svelte, `src/`)
//! talks to the app through the commands below and in commands.rs (contract: `src/lib/api.ts`).
//!
//! Compatible with 1.x: the same settings file (`%APPDATA%\FlexiKey\config.json`, secrets sealed with DPAPI the same
//! way), the same autostart value, the same update probation folder, the same flags (`--minimized`, `--show-window`,
//! `--wait-pid`, `--updated`, `--kaldir [--sessiz]`, `--cli …`) and the same AppUserModelID.
mod appstate;
mod cli;
mod commands;
mod host;
#[cfg(test)]
mod kit_tests;
mod popup;
mod shell;
mod sync;
mod tray;

use std::sync::atomic::Ordering;
use std::sync::Arc;
use std::time::{Duration, Instant};

use serde_json::Value;
use tauri::{AppHandle, Emitter, Manager};

pub use appstate::AppState;

/// tauri.conf.json's identifier (the single instance, the web view's data folder, the autostart value's name).
pub const IDENTIFIER: &str = "com.flexikey.app";

// The parts all the apps share: crates/app-kit, and what needs Tauri in crates/app-shell. The names are used as if they
// were this crate's own.
pub(crate) use app_kit::log::tagged as log_tagged;
pub(crate) use app_kit::{autostart, cli_io, dialogs, lang, remote_notice, tektik, tf, updater};
use app_shell::{start, toast, update, window};
pub(crate) use app_shell::window::{
    hide as hide_window, open_settings, open_update, set_webview_visible, show as show_window, toggle as toggle_window,
    visible as window_visible,
};

app_kit::app! {
    name: "FlexiKey",
    version: env!("CARGO_PKG_VERSION"),
    identifier: IDENTIFIER,
    shortcut_id: "FlexiKey.App",
    env: "FLEXIKEY",
    events: "fk",
    language: || app_kit::lang::setting_in(&fk_win::settings_io::config_dir().join("config.json"), &["language"]),
}

/// The window's state (`AppView` in api.ts), whenever it changed.
pub const STATE_EVENT: &str = "fk://state";
/// Everything about updates (`UpdateStatus`), whenever it changed.
pub const UPDATE_EVENT: &str = "fk://update";
/// A message for the window's own toast (payload: `toast::Toast`).
pub const NOTIFY_EVENT: &str = "fk://notify";

// ------------------------------------------------------------------ windows

/// "Tümünü Duraklat" / "Devam Et" (the tray, the window, or the pause hotkey through the engine).
pub fn set_paused(app: &AppHandle, paused: bool) {
    if let Some(e) = app.try_state::<Arc<AppState>>().and_then(|s| s.engine.get().map(|_| s.clone()))
        && let Some(engine) = e.engine.get() {
            engine.set_paused(paused);
        }
}

/// The tray's "Hızlı Arama": over the program window that is on top (the chosen text is typed there).
pub fn open_search(app: &AppHandle) {
    let target = fk_win::foreground::last_app_window();
    popup::request(app, popup::Request::Search { target });
}

/// "Yeniden Yükle": the settings file again, the keyboard hook again, every hotkey registered again.
pub fn reload(app: &AppHandle) {
    let Some(s) = app.try_state::<Arc<AppState>>() else { return };
    let warnings = s.reload();
    app_shell::tray::update(app);
    if warnings.is_empty() {
        notify(app, "success", "config_reloaded", "", "", false);
    } else {
        for w in warnings {
            let v = appstate::warning_view(&w);
            notify(app, "warn", v.key, &v.arg, "show", true);
        }
    }
}

/// One setting from outside the window (the tray's theme list).
pub fn set_setting(app: &AppHandle, key: &str, value: Value) {
    if let Some(s) = app.try_state::<Arc<AppState>>()
        && let Some(v) = commands::setting_value(key, &value) {
            let _ = s.change(|st| {
                st.set(key, v);
                Ok(())
            });
            app_shell::tray::update(app);
        }
}

/// A message for the user: in the window's own toast while the window is open, else the desktop notice (only with
/// "Masaüstü Bildirimleri" on, unless `force`: the settings file's problems always show). The same message twice in
/// a row shows once.
pub fn notify(app: &AppHandle, kind: &'static str, key: &str, arg: &str, action: &'static str, force: bool) {
    let Some(state) = app.try_state::<Arc<AppState>>() else { return };
    let Some(t) = state.toasts.make(kind, key, arg, action, Instant::now()) else { return };
    if window_visible(app) {
        let _ = app.emit_to("main", NOTIFY_EVENT, &t);
    } else if force || state.with_settings(|s| s.bool_of("show_notifications")) {
        toast::show(app, &serde_json::json!(t));
        state.toasts.set(Some(t));
    }
}

pub fn quit(app: &AppHandle) {
    let Some(s) = app.try_state::<Arc<AppState>>() else {
        app.exit(0);
        return;
    };
    if s.quitting.swap(true, Ordering::Relaxed) {
        return;
    }
    let (state, h) = (s.inner().clone(), app.clone());
    std::thread::spawn(move || {
        // a form still open is cancelled (nothing is typed later), then the hook and the hotkeys go
        for r in state.popups.drain() {
            if let (popup::Request::Fill { req }, Some(e)) = (&r, state.engine.get()) {
                e.fill_done(req.id, None);
            }
        }
        if let Some(e) = state.engine.get() {
            e.stop();
        }
        state.flush_usage();
        // if the event loop does not end (a stuck web view), the process still does
        std::thread::spawn(|| {
            std::thread::sleep(Duration::from_secs(8));
            std::process::exit(0);
        });
        h.exit(0);
    });
}

pub(crate) fn spawn_quiet(exe: &str, args: &[&str]) -> Result<(), String> {
    use std::os::windows::process::CommandExt;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    std::process::Command::new(exe).args(args).creation_flags(CREATE_NO_WINDOW).spawn().map(|_| ()).map_err(|e| e.to_string())
}

// ------------------------------------------------------------------ background loops

/// Sends the state to the window whenever it changed (and the update status whenever that changed); keeps the tray's
/// menu and icon current.
fn emitter(app: AppHandle, state: Arc<AppState>) {
    let mut last = (u64::MAX, u64::MAX);
    let mut last_update: Option<Value> = None;
    let mut last_offer: Option<String> = None;
    let mut last_visible = false;
    while !state.quitting.load(Ordering::Relaxed) {
        std::thread::sleep(Duration::from_millis(100));
        app_shell::tray::tick(&app);
        let v = (state.rev.load(Ordering::Relaxed), state.kick.load(Ordering::Relaxed));
        let visible = window_visible(&app);
        let offer = state.update.offer().map(|o| o.version);
        if v != last || offer != last_offer || visible != last_visible {
            app_shell::tray::update(&app);
            if visible && (v != last || !last_visible) {
                let _ = app.emit_to("main", STATE_EVENT, state.view(autostart::is_enabled()));
            }
            if v.1 != last.1 || visible != last_visible {
                last_update = None; // a window show sends the update status again too
            }
            last = v;
            last_offer = offer;
            last_visible = visible;
        }
        let up = serde_json::to_value(update::status(&*state, visible)).ok();
        if up != last_update {
            if let Some(u) = &up {
                let _ = app.emit(UPDATE_EVENT, u);
            }
            last_update = up;
        }
    }
}

/// Every second: a settings file changed outside the app (the CLI, an editor) is taken silently; a broken one is
/// reported once (never repaired from here). Every few seconds the use counts are written.
fn watcher(app: AppHandle, state: Arc<AppState>) {
    let mut ticks = 0u32;
    while !state.quitting.load(Ordering::Relaxed) {
        std::thread::sleep(Duration::from_secs(1));
        if let Some(Err(e)) = state.reload_external() {
            log_tagged(&state.dir, "settings", &format!("external change unusable: {e:?}"));
            if e == fk_win::settings_io::Unavailable::Corrupt {
                notify(&app, "warn", "external_corrupt", "", "", true);
            }
        }
        ticks += 1;
        if ticks.is_multiple_of(10) {
            state.flush_usage();
        }
    }
}

/// A copy with a folder of its own is another app: the single instance must not hand it to the installed one.
fn identifier() -> String {
    let own = std::env::var_os("FLEXIKEY_HOME").is_some_and(|h| !h.is_empty());
    if own { format!("{IDENTIFIER}.test") } else { IDENTIFIER.into() }
}

pub fn run() {
    if let Some(code) = cli::from_env() {
        std::process::exit(code);
    }
    // Unattended install: an exe named "...Katılımsız..." installs itself for this user and starts the installed copy;
    // `--kaldir` removes the installed copy (tektik.rs). Before the update probation and the single instance.
    if let Some(code) = tektik::handle() {
        std::process::exit(code);
    }
    start::begin();
    start::wait_for_previous_instance();
    let args: Vec<String> = std::env::args().collect();
    let minimized = args.iter().any(|a| a == "--minimized");
    // At sign-in (the Run value) the desktop is busy for a moment: 1.x waited 2 s too (not after an update).
    if minimized && updater::updated_from(&args).is_none() {
        std::thread::sleep(Duration::from_secs(2));
    }
    if !cfg!(debug_assertions) && updater::startup_guard(&identifier()) {
        return;
    }
    start::set_app_id();
    let mut context = tauri::generate_context!();
    let dir = fk_win::settings_io::config_dir();
    context.config_mut().identifier = identifier();
    let _ = std::fs::create_dir_all(&dir);
    app_kit::log::panics_go_to(&dir);

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, args, _cwd| {
            // a second start from the Run value stays quiet; any other start shows the window
            if !args.iter().any(|a| a == "--minimized") {
                show_window(app);
            }
        }))
        .invoke_handler(tauri::generate_handler![
            commands::get_state,
            commands::take_warnings,
            commands::set_setting,
            commands::set_autostart,
            commands::save_hotkey,
            commands::save_expansion,
            commands::delete_items,
            commands::undo_delete,
            commands::set_enabled,
            commands::move_item,
            commands::item_value,
            commands::copy_item,
            commands::set_paused,
            commands::capture,
            commands::check_shortcut,
            commands::commands_catalog,
            commands::open_programs,
            commands::pick_path,
            commands::export_secret_count,
            commands::export_settings,
            commands::show_in_folder,
            commands::import_open,
            commands::import_apply,
            commands::list_backups,
            commands::restore_backup,
            commands::reset_usage,
            commands::sync_suggestions,
            commands::sync_choose,
            commands::sync_stop,
            commands::sync_hotkeys,
            commands::sync_open_folder,
            commands::open_data_folder,
            commands::open_link,
            commands::reload_settings,
            commands::popup_state,
            commands::popup_size,
            commands::popup_close,
            commands::popup_fill_done,
            commands::popup_confirm_done,
            commands::variables_preview,
            commands::search_query,
            commands::search_pick,
            commands::toast_state,
            commands::toast_hide,
            commands::toast_action,
            window::window_minimize,
            window::window_toggle_maximize,
            window::window_hide,
            window::window_start_drag,
            window::quit_app,
            update::get_update,
            update::check_update_now,
            update::start_update,
            update::install_update_now,
            update::cancel_update,
            update::decline_update,
            app_shell::tray::tray_menu_state,
            app_shell::tray::tray_menu_action,
            app_shell::tray::tray_menu_size,
            app_shell::tray::tray_menu_hide
        ])
        .setup(move |app| {
            let update = update::Updates::restore(&dir, &dir);
            let updated = !update.updated_from.is_empty();
            let state = Arc::new(AppState::load(dir.clone(), update));
            app_shell::manage(app.handle(), &state);
            // the windows are created only now (`"create": false`): their first commands find the state managed
            for cfg in app.config().app.windows.clone() {
                match cfg.label.as_str() {
                    // the tray's menu (hidden until a right click); without it the tray falls back to the native menu
                    app_shell::tray::MENU_LABEL => app_shell::tray::make_menu_from(app.handle(), &cfg),
                    popup::POPUP_LABEL => match tauri::WebviewWindowBuilder::from_config(app.handle(), &cfg).and_then(|b| b.build()) {
                        Ok(w) => popup::setup_window(&w),
                        Err(e) => log_tagged(&dir, "popup", &format!("popup window failed: {e}")),
                    },
                    // the desktop notice is made only when there is something to say
                    toast::TOAST_LABEL => {}
                    _ => {
                        tauri::WebviewWindowBuilder::from_config(app.handle(), &cfg)?.build()?;
                    }
                }
            }
            if let Some(w) = app.get_webview_window("main") {
                window::stays_in_tray(&w);
            }
            // the engine: hook, hotkeys, expansions
            state.start_engine(Arc::new(host::Bridge { app: app.handle().clone() }));
            app_shell::tray::create(app.handle())?;

            // First run of a released build: Start at Login on (1.x's default), `--minimized` per its setting.
            if state.first_run && !cfg!(debug_assertions) {
                let _ = autostart::set_enabled(true, state.with_settings(|s| s.bool_of("start_minimized")));
            }
            // A Run value that points at another exe (moved, or installed by Katılımsız) follows this one (a development
            // build never touches it).
            if !cfg!(debug_assertions) {
                autostart::repair();
            }

            // Hidden only with `--minimized` (1.x's rule); a first run or `--show-window` always shows the window.
            if state.first_run || !minimized || args.iter().any(|a| a == "--show-window") {
                show_window(app.handle());
            } else if let Some(w) = app.get_webview_window("main") {
                set_webview_visible(&w, false);
            }
            if updated {
                let h = app.handle().clone();
                std::thread::spawn(move || {
                    std::thread::sleep(Duration::from_millis(2500));
                    notify(&h, "success", "updated_to", env!("CARGO_PKG_VERSION"), "", false);
                });
            }
            let (h, st) = (app.handle().clone(), state.clone());
            std::thread::Builder::new().name("FlexiKey-emitter".into()).spawn(move || emitter(h, st))?;
            let (h, st) = (app.handle().clone(), state.clone());
            std::thread::Builder::new().name("FlexiKey-settings".into()).spawn(move || watcher(h, st))?;

            sync::spawn(app.handle())?;

            std::thread::spawn(updater::remove_stale_download);
            start::confirm_after_a_minute();
            update::spawn_loop(app.handle());
            Ok(())
        })
        .build(context)
        .expect("FlexiKey could not start");
    app.run(|h, e| match e {
        tauri::RunEvent::ExitRequested { api, code, .. } => {
            // closing the last window must not end the app (it lives in the tray); `exit(0)` from quit() does
            if code.is_none() {
                api.prevent_exit();
            } else if let Some(s) = h.try_state::<Arc<AppState>>() {
                s.quitting.store(true, Ordering::Relaxed);
            }
        }
        tauri::RunEvent::Exit => {
            if let Some(s) = h.try_state::<Arc<AppState>>() {
                s.flush_usage();
            }
            start::confirm_on_exit();
        }
        _ => {}
    });
}

