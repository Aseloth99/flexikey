//! FlexiKey 2.0: the window, the tray, the popups and the update around the engine (fk-engine). The UI (Svelte, `src/`)
//! talks to the app through the commands below and in commands.rs (contract: `src/lib/api.ts`).
//!
//! Compatible with 1.x: the same settings file (`%APPDATA%\FlexiKey\config.json`, secrets sealed with DPAPI the same
//! way), the same autostart value, the same update probation folder, the same flags (`--minimized`, `--show-window`,
//! `--wait-pid`, `--updated`, `--kaldir [--sessiz]`, `--cli …`) and the same AppUserModelID.
mod appstate;
mod autostart;
mod cli;
// The family's shared command line I/O (the same file as the other apps'): not every part of it is used here.
#[allow(dead_code)]
mod cli_io;
mod commands;
mod dialogs;
mod host;
pub mod lang;
mod popup;
mod procs;
mod remote_notice;
mod tektik;
mod toast;
mod tray;
mod updater;
mod updatestate;

use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant};

use serde_json::Value;
use tauri::{AppHandle, Emitter, Manager, State, WebviewWindow};
use updatestate::{Moment, UpdateState, UpdateStatus};

pub use appstate::AppState;

/// tauri.conf.json's identifier (the single instance, the web view's data folder, the autostart value's name).
pub const IDENTIFIER: &str = "com.flexikey.app";
/// The window's state (`AppView` in api.ts), whenever it changed.
pub const STATE_EVENT: &str = "fk://state";
/// Everything about updates (`UpdateStatus`), whenever it changed.
pub const UPDATE_EVENT: &str = "fk://update";
/// The tray's "Güncelle · vX": the window opens on Settings > Updates.
pub const OPEN_UPDATE_EVENT: &str = "fk://open-update";
/// The tray's "Ayarlar".
pub const OPEN_SETTINGS_EVENT: &str = "fk://open-settings";
/// A message for the window's own toast (payload: `toast::Toast`).
pub const NOTIFY_EVENT: &str = "fk://notify";

type S<'a> = State<'a, Arc<AppState>>;

/// When this process started (a clean exit after a while proves an updated version works).
static STARTED: OnceLock<Instant> = OnceLock::new();
/// The app is exiting to install an update: the exe on disk is already the NEW one, so this exit must not "confirm" it.
static EXITING_FOR_UPDATE: AtomicBool = AtomicBool::new(false);

// ------------------------------------------------------------------ windows

#[tauri::command]
fn window_minimize(window: WebviewWindow) {
    let _ = window.minimize();
    set_webview_visible(&window, false);
}

#[tauri::command]
fn window_toggle_maximize(window: WebviewWindow) {
    if window.is_maximized().unwrap_or(false) {
        let _ = window.unmaximize();
    } else {
        let _ = window.maximize();
    }
}

#[tauri::command]
fn window_hide(app: AppHandle, window: WebviewWindow) {
    hide_window(&window);
    if window.label() == "main" {
        tray_hint(&app);
    }
}

#[tauri::command]
fn window_start_drag(window: WebviewWindow) {
    let _ = window.start_dragging();
}

#[tauri::command]
fn quit_app(app: AppHandle) {
    quit(&app);
}

/// Tells the window's WebView2 whether anyone can see it. Marked invisible, Chromium stops drawing the page: CSS
/// animations and requestAnimationFrame pause and the WebView2 GPU process idles; events and timers still run, so the
/// page is up to date when it comes back (a hidden page that keeps drawing burns a core).
pub(crate) fn set_webview_visible(window: &WebviewWindow, visible: bool) {
    let _ = window.with_webview(move |wv| unsafe {
        let _ = wv.controller().SetIsVisible(visible);
    });
}

pub(crate) fn hide_window(window: &WebviewWindow) {
    let _ = window.hide();
    set_webview_visible(window, false);
    // a shortcut being recorded in the hidden window ends: the keys go to the programs again
    if window.label() == "main"
        && let Some(state) = window.app_handle().try_state::<Arc<AppState>>()
        && let Some(e) = state.engine.get()
    {
        e.capture(false);
    }
}

pub fn window_visible(app: &AppHandle) -> bool {
    app.get_webview_window("main").map(|w| w.is_visible().unwrap_or(false) && !w.is_minimized().unwrap_or(false)).unwrap_or(false)
}

/// Shows the window (restoring a minimised one, keeping it maximised if it was) and brings it to the front.
pub fn show_window(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        set_webview_visible(&w, true);
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
    }
    if let Some(s) = app.try_state::<Arc<AppState>>() {
        s.kick.fetch_add(1, Ordering::Relaxed);
    }
}

pub fn toggle_window(app: &AppHandle) {
    match app.get_webview_window("main") {
        Some(w) if w.is_visible().unwrap_or(false) && !w.is_minimized().unwrap_or(false) => hide_window(&w),
        _ => show_window(app),
    }
}

/// The first close to the tray in a run says where FlexiKey went (1.x's rule: once per run).
fn tray_hint(app: &AppHandle) {
    if let Some(s) = app.try_state::<Arc<AppState>>()
        && !s.tray_hint_shown.swap(true, Ordering::Relaxed) {
            notify(app, "info", "running_in_tray", "", "", false);
        }
}

/// The tray's "Güncelle · vX": the window, on Settings > Updates. Nothing is installed by the click itself.
pub fn open_update(app: &AppHandle) {
    show_window(app);
    let _ = app.emit(OPEN_UPDATE_EVENT, ());
}

pub fn open_settings(app: &AppHandle) {
    show_window(app);
    let _ = app.emit(OPEN_SETTINGS_EVENT, ());
}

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
    tray::update(app);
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
            tray::update(app);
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
        toast::show(app, &state.toasts, t);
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

// ------------------------------------------------------------------ the tray's menu window (tray.rs)

#[tauri::command(async)]
fn tray_menu_state(app: AppHandle) -> Option<tray::MenuState> {
    tray::menu_state_now(&app)
}

#[tauri::command]
fn tray_menu_action(app: AppHandle, window: WebviewWindow, id: String) {
    if window.label() == tray::MENU_LABEL {
        tray::menu_action(&app, &id);
    }
}

#[tauri::command]
fn tray_menu_size(app: AppHandle, window: WebviewWindow, width: u32, height: u32) {
    if window.label() == tray::MENU_LABEL {
        tray::set_menu_size(&app, width, height);
    }
}

#[tauri::command]
fn tray_menu_hide(app: AppHandle, window: WebviewWindow) {
    if window.label() == tray::MENU_LABEL {
        tray::hide_menu(&app);
    }
}

// ------------------------------------------------------------------ logging

/// Writes panics to `flexikey.log` in the app folder (the default hook still prints them). Never any typed text.
fn install_panic_log(dir: std::path::PathBuf) {
    let default = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        use std::io::Write;
        let thread = std::thread::current().name().unwrap_or("?").to_string();
        let line = format!("{} [panic] in {thread}: {info}\n", updater::now_secs());
        if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(dir.join("flexikey.log")) {
            let _ = f.write_all(line.as_bytes());
        }
        default(info);
    }));
}

/// Largest log before it starts again (the old one is kept as `flexikey.log.old`).
const LOG_MAX: u64 = 512 * 1024;
static LOG_LOCK: Mutex<()> = Mutex::new(());

/// One line in `flexikey.log` (rare events: updates, hook reinstalls, saves that failed). Never typed text.
pub(crate) fn log_tagged(dir: &Path, tag: &str, text: &str) {
    use std::io::Write;
    let _one = LOG_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let file = dir.join("flexikey.log");
    if std::fs::metadata(&file).is_ok_and(|m| m.len() > LOG_MAX) {
        let _ = std::fs::rename(&file, dir.join("flexikey.log.old"));
    }
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(&file) {
        let _ = writeln!(f, "{} [{tag}] {text}", updater::now_secs());
    }
}

fn log_line(dir: &Path, text: &str) {
    log_tagged(dir, "updater", text);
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
        tray::menu_tick(&app, &state);
        let v = (state.rev.load(Ordering::Relaxed), state.kick.load(Ordering::Relaxed));
        let visible = window_visible(&app);
        let offer = state.update.offer().map(|o| o.version);
        if v != last || offer != last_offer || visible != last_visible {
            tray::update(&app);
            if visible && (v != last || !last_visible) {
                let _ = app.emit_to("main", STATE_EVENT, state.view(autostart::RegistryAutostart { identifier: IDENTIFIER.into() }.is_enabled()));
            }
            if v.1 != last.1 || visible != last_visible {
                last_update = None; // a window show sends the update status again too
            }
            last = v;
            last_offer = offer;
            last_visible = visible;
        }
        let up = serde_json::to_value(update_status(&state, visible)).ok();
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

// ------------------------------------------------------------------ self-update
//
// Like the family's other apps (updater.rs, updatestate.rs): the periodic check only OFFERS an update (the indicator
// in the title bar, the tray entry, Settings > Updates); the download starts when the user presses "Güncelle" or,
// with "Install Updates Automatically" on, by itself in the background; the install replaces the exe and restarts
// the app with the same arguments. FlexiKey's own rules: never while a popup is open (a form, a question, Quick
// Search), and the automatic mode waits for a quiet moment (window hidden, no input for 2 minutes).

fn moment(state: &AppState, window: bool) -> Moment {
    let idle = fk_win::foreground::idle_seconds();
    Moment { session: state.popups.is_open(), window: window || idle < appstate::ACTIVE_FOR.as_secs_f64() }
}

fn update_status(state: &AppState, window: bool) -> UpdateStatus {
    state.update.status(moment(state, window), env!("CARGO_PKG_VERSION"), &state.updated_from, cfg!(debug_assertions))
}

/// Does an offer download and install by itself? Only with both "Check for Updates Automatically" and "Install
/// Updates Automatically" on, or when the server calls the update mandatory. Never without a checksum to verify
/// against, and not the version the user said "Later" to (unless it is mandatory).
fn automatic_install(auto_check: bool, auto_install: bool, mandatory: bool, has_checksum: bool, declined: bool) -> bool {
    ((auto_check && auto_install && !declined) || mandatory) && has_checksum
}

/// The first automatic check after start-up (the network may still be coming up at login).
const UPDATE_FIRST_CHECK: Duration = Duration::from_secs(45);
/// How often the background check asks the server.
const UPDATE_CHECK_EVERY: u64 = 4 * 3600;
/// After a check that failed, the next try comes this much later.
const UPDATE_CHECK_RETRY: u64 = 3600;

fn periodic_check_due(auto_check: bool, last: u64, now: u64) -> bool {
    auto_check && now.saturating_sub(last) >= UPDATE_CHECK_EVERY
}

fn check_stamp(ok: bool, now: u64) -> u64 {
    if ok { now } else { now.saturating_sub(UPDATE_CHECK_EVERY - UPDATE_CHECK_RETRY) }
}

fn apply_offer(app: &AppHandle, state: &AppState, offer: Option<updater::Offer>) -> Option<String> {
    let version = offer.as_ref().map(|o| o.version.clone());
    let (auto_check, auto_install) = state.with_settings(|s| (s.bool_of("auto_update_check"), s.bool_of("auto_update_install")));
    // A development build never replaces itself.
    let automatic = !cfg!(debug_assertions)
        && offer.as_ref().is_some_and(|o| {
            automatic_install(auto_check, auto_install, o.mandatory, o.sha256.is_some(), state.update.is_declined(&o.version, o.mandatory))
        });
    state.update.set_offer(offer);
    state.bump(); // the notice of the reply goes to the window too
    if automatic && state.update.start(false) == updatestate::Start::Spawn {
        spawn_update_job(app.clone());
    }
    version
}

/// One check at a time: a manual check during the periodic one would otherwise ask twice at once.
static UPDATE_CHECK: Mutex<()> = Mutex::new(());

fn run_update_check(app: &AppHandle) -> Result<Option<String>, String> {
    let _one_at_a_time = UPDATE_CHECK.lock().unwrap_or_else(|e| e.into_inner());
    let state = app.state::<Arc<AppState>>().inner().clone();
    let offer = updater::check(env!("CARGO_PKG_VERSION"))?;
    Ok(apply_offer(app, &state, offer))
}

fn fetch_update(state: &AppState, offer: &updater::Offer) -> Result<updater::Downloaded, updater::UpdErr> {
    if let Ok(exe) = std::env::current_exe() {
        updater::check_writable(&exe)?;
    }
    let cancel = state.update.cancel_flag();
    let mut throttle = updater::Throttle::new(Duration::from_millis(200));
    updater::download(offer, &cancel, |done, total| {
        if (total > 0 && done >= total) || throttle.due(Instant::now()) {
            state.update.set_progress(done, total);
        }
    })
}

fn spawn_update_job(app: AppHandle) {
    let _ = std::thread::Builder::new().name("FlexiKey-update-job".into()).spawn(move || run_update_job(&app));
}

/// The worker behind "Güncelle" and the automatic mode: download if there is no file for the offered version yet,
/// then install at the right moment. Only one runs at a time; the state machine says what to do next.
fn run_update_job(app: &AppHandle) {
    use updatestate::{Outcome, Step};
    let state = app.state::<Arc<AppState>>().inner().clone();
    loop {
        if state.quitting.load(Ordering::Relaxed) {
            return;
        }
        match state.update.next_step(moment(&state, window_visible(app))) {
            Step::Stop => {
                state.update.end_job();
                return;
            }
            Step::Wait => std::thread::sleep(Duration::from_millis(500)),
            Step::Download => {
                let Some(offer) = state.update.begin_download() else { continue };
                let result = fetch_update(&state, &offer);
                if let Err(e) = &result
                    && *e != updater::UpdErr::Cancelled {
                        log_line(&state.dir, &format!("download of {} failed: {e}", offer.version));
                    }
                if matches!(state.update.finish_download(result), Outcome::Cancelled | Outcome::Failed) {
                    return;
                }
            }
            Step::Install => {
                let Some(pkg) = state.update.begin_install() else { continue };
                match install_and_exit(app, &state, &pkg) {
                    Ok(()) => return,
                    Err(e) => {
                        log_line(&state.dir, &format!("install of {} failed: {e}", pkg.version));
                        state.update.install_failed(e.ui());
                        return;
                    }
                }
            }
        }
    }
}

fn install_and_exit(app: &AppHandle, state: &AppState, pkg: &updater::Downloaded) -> Result<(), updater::UpdErr> {
    log_line(&state.dir, &format!("installing {} over {}", pkg.version, env!("CARGO_PKG_VERSION")));
    EXITING_FOR_UPDATE.store(true, Ordering::SeqCst);
    // A hidden window comes back hidden (`--minimized`), an open one open.
    if let Err(e) = updater::install_and_relaunch(pkg, env!("CARGO_PKG_VERSION"), !window_visible(app)) {
        EXITING_FOR_UPDATE.store(false, Ordering::SeqCst);
        return Err(e);
    }
    quit(app);
    Ok(())
}

#[tauri::command]
fn get_update(app: AppHandle, state: S) -> UpdateStatus {
    update_status(&state, window_visible(&app))
}

/// "Güncellemeleri Denetle". Returns "up_to_date", "offer:<version>" or "dev" (a development build never updates).
#[tauri::command(async)]
fn check_update_now(app: AppHandle) -> Result<String, String> {
    if cfg!(debug_assertions) {
        return Ok("dev".into());
    }
    Ok(match run_update_check(&app)? {
        Some(v) => format!("offer:{v}"),
        None => "up_to_date".into(),
    })
}

/// "Güncelle": download (or join the download that is already running), then install and restart, as soon as no
/// popup is open. A user's update does not wait for a quiet moment.
#[tauri::command]
fn start_update(app: AppHandle, state: S) -> Result<(), String> {
    match state.update.start(true) {
        updatestate::Start::NoOffer => return Err("no_offer".into()),
        updatestate::Start::Spawn => spawn_update_job(app.clone()),
        updatestate::Start::Joined | updatestate::Start::Installing | updatestate::Start::Declined => {}
    }
    updater::write_declined(&state.declined_file, None);
    Ok(())
}

#[tauri::command]
fn install_update_now(state: S) -> bool {
    let forced = state.update.force_install();
    if forced {
        updater::write_declined(&state.declined_file, None);
    }
    forced
}

#[tauri::command]
fn cancel_update(state: S) -> bool {
    state.update.cancel()
}

#[tauri::command]
fn decline_update(state: S) -> bool {
    let declined = state.update.decline();
    if let Some(version) = &declined {
        updater::write_declined(&state.declined_file, Some(version));
    }
    declined.is_some()
}

fn spawn_update_loop(app: AppHandle, state: Arc<AppState>) {
    if cfg!(debug_assertions) {
        return;
    }
    let stamp = state.dir.join("update_check.txt");
    let _ = std::thread::Builder::new().name("FlexiKey-update-check".into()).spawn(move || {
        std::thread::sleep(UPDATE_FIRST_CHECK);
        let mut first = true;
        while !state.quitting.load(Ordering::Relaxed) {
            let last = std::fs::read_to_string(&stamp).ok().and_then(|t| t.trim().parse::<u64>().ok()).unwrap_or(0);
            let now = updater::now_secs();
            let auto = state.with_settings(|s| s.bool_of("auto_update_check"));
            if (first && auto) || periodic_check_due(auto, last, now) {
                let record = match run_update_check(&app) {
                    Ok(_) => check_stamp(true, now),
                    Err(e) => {
                        log_line(&state.dir, &format!("check failed: {e}"));
                        check_stamp(false, now)
                    }
                };
                let _ = std::fs::write(&stamp, record.to_string());
            }
            first = false;
            std::thread::sleep(Duration::from_secs(3600));
        }
    });
}

/// After an update the new exe is started with `--wait-pid <old pid>`: let the old process finish exiting first,
/// otherwise the single-instance guard would send our launch to it and quit.
fn wait_for_previous_instance() {
    let args: Vec<String> = std::env::args().collect();
    let Some(pid) = updater::arg_value(&args, "--wait-pid").and_then(|p| p.parse::<u32>().ok()) else {
        return;
    };
    // SAFETY: a handle we open and close here.
    unsafe {
        use windows::Win32::Foundation::CloseHandle;
        use windows::Win32::System::Threading::{OpenProcess, PROCESS_SYNCHRONIZE, WaitForSingleObject};
        if let Ok(h) = OpenProcess(PROCESS_SYNCHRONIZE, false, pid) {
            WaitForSingleObject(h, 15_000);
            let _ = CloseHandle(h);
        }
    }
}

/// The taskbar id of the app's windows (1.x's: a pinned icon and the installed shortcuts keep merging with them).
fn set_app_id() {
    use windows::Win32::UI::Shell::SetCurrentProcessExplicitAppUserModelID;
    use windows::core::w;
    // SAFETY: a constant string.
    let _ = unsafe { SetCurrentProcessExplicitAppUserModelID(w!("FlexiKey.App")) };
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
    STARTED.get_or_init(Instant::now);
    wait_for_previous_instance();
    let args: Vec<String> = std::env::args().collect();
    let minimized = args.iter().any(|a| a == "--minimized");
    // At sign-in (the Run value) the desktop is busy for a moment: 1.x waited 2 s too (not after an update).
    if minimized && updater::updated_from(&args).is_none() {
        std::thread::sleep(Duration::from_secs(2));
    }
    if !cfg!(debug_assertions) && updater::startup_guard(&identifier()) {
        return;
    }
    set_app_id();
    let mut context = tauri::generate_context!();
    let dir = fk_win::settings_io::config_dir();
    context.config_mut().identifier = identifier();
    let _ = std::fs::create_dir_all(&dir);
    install_panic_log(dir.clone());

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
            window_minimize,
            window_toggle_maximize,
            window_hide,
            window_start_drag,
            quit_app,
            get_update,
            check_update_now,
            start_update,
            install_update_now,
            cancel_update,
            decline_update,
            tray_menu_state,
            tray_menu_action,
            tray_menu_size,
            tray_menu_hide
        ])
        .setup(move |app| {
            let declined_file = dir.join(updater::DECLINED_FILE);
            let update = UpdateState::new();
            update.set_declined(updater::read_declined(&declined_file, env!("CARGO_PKG_VERSION")));
            let updated_from = updater::updated_from(&std::env::args().collect::<Vec<_>>())
                .filter(|v| v != env!("CARGO_PKG_VERSION"))
                .unwrap_or_default();
            if !updated_from.is_empty() {
                log_line(&dir, &format!("updated from {updated_from} to {}", env!("CARGO_PKG_VERSION")));
            }
            let state = Arc::new(AppState::load(dir.clone(), update, declined_file, updated_from.clone()));
            app.manage(state.clone());
            // the windows are created only now (`"create": false`): their first commands find the state managed
            for cfg in app.config().app.windows.clone() {
                match cfg.label.as_str() {
                    // the tray's menu (hidden until a right click); without it the tray falls back to the native menu
                    tray::MENU_LABEL => match tauri::WebviewWindowBuilder::from_config(app.handle(), &cfg).and_then(|b| b.build()) {
                        Ok(w) => tray::setup_menu_window(&w),
                        Err(e) => log_tagged(&dir, "tray", &format!("menu window failed, using the native menu: {e}")),
                    },
                    popup::POPUP_LABEL => match tauri::WebviewWindowBuilder::from_config(app.handle(), &cfg).and_then(|b| b.build()) {
                        Ok(w) => popup::setup_window(&w),
                        Err(e) => log_tagged(&dir, "popup", &format!("popup window failed: {e}")),
                    },
                    // the desktop notice is made only when there is something to say (toast.rs)
                    toast::TOAST_LABEL => {}
                    _ => {
                        tauri::WebviewWindowBuilder::from_config(app.handle(), &cfg)?.build()?;
                    }
                }
            }
            if let Some(w) = app.get_webview_window("main") {
                // the X (and Alt+F4) hides to the tray; "Çıkış" ends the app
                let w2 = w.clone();
                w.on_window_event(move |e| match e {
                    tauri::WindowEvent::CloseRequested { api, .. } => {
                        api.prevent_close();
                        hide_window(&w2);
                        tray_hint(w2.app_handle());
                    }
                    tauri::WindowEvent::Resized(_) => {
                        set_webview_visible(&w2, w2.is_visible().unwrap_or(false) && !w2.is_minimized().unwrap_or(false));
                    }
                    _ => {}
                });
            }
            // the engine: hook, hotkeys, expansions
            state.start_engine(Arc::new(host::Bridge { app: app.handle().clone() }));
            tray::create(app.handle())?;

            // First run of a released build: Start at Login on (1.x's default), `--minimized` per its setting.
            let auto = autostart::RegistryAutostart { identifier: IDENTIFIER.into() };
            if state.first_run && !cfg!(debug_assertions) {
                let _ = auto.set_enabled(true, state.with_settings(|s| s.bool_of("start_minimized")));
            }
            // A Run value that points at another exe (moved, or installed by Katılımsız) follows this one (a development
            // build never touches it).
            if !cfg!(debug_assertions) {
                auto.repair();
            }

            // Hidden only with `--minimized` (1.x's rule); a first run or `--show-window` always shows the window.
            if state.first_run || !minimized || args.iter().any(|a| a == "--show-window") {
                show_window(app.handle());
            } else if let Some(w) = app.get_webview_window("main") {
                set_webview_visible(&w, false);
            }
            if !updated_from.is_empty() {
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

            std::thread::spawn(updater::remove_stale_download);
            if !cfg!(debug_assertions) {
                // What the last update left behind is kept until this one has run for a minute.
                std::thread::spawn(|| {
                    std::thread::sleep(Duration::from_secs(60));
                    for _ in 0..30 {
                        if updater::confirm_healthy() {
                            break;
                        }
                        std::thread::sleep(Duration::from_secs(60));
                    }
                });
            }
            spawn_update_loop(app.handle().clone(), state);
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
            let up = STARTED.get().map(|t| t.elapsed()).unwrap_or_default();
            if !cfg!(debug_assertions) && updater::healthy_on_exit(up, EXITING_FOR_UPDATE.load(Ordering::SeqCst)) {
                updater::confirm_healthy();
            }
        }
        _ => {}
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_automatic_install_needs_both_settings_and_a_checksum() {
        assert!(automatic_install(true, true, false, true, false));
        assert!(!automatic_install(true, false, false, true, false));
        assert!(!automatic_install(false, true, false, true, false));
        assert!(!automatic_install(true, true, false, false, false), "nothing to verify against");
        assert!(!automatic_install(true, true, false, true, true), "the user said Later");
        assert!(automatic_install(false, false, true, true, true), "mandatory");
        assert!(!automatic_install(false, false, true, false, false));
    }

    #[test]
    fn the_periodic_check_and_its_retry() {
        assert!(periodic_check_due(true, 0, UPDATE_CHECK_EVERY));
        assert!(!periodic_check_due(false, 0, UPDATE_CHECK_EVERY * 9));
        assert!(!periodic_check_due(true, 100, 100 + UPDATE_CHECK_EVERY - 1));
        let now = 1_000_000;
        assert_eq!(check_stamp(true, now), now);
        assert!(periodic_check_due(true, check_stamp(false, now), now + UPDATE_CHECK_RETRY));
        assert!(!periodic_check_due(true, check_stamp(false, now), now + UPDATE_CHECK_RETRY - 1));
    }
}
