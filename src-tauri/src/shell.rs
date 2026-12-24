//! The app's answers to app-shell (the tray, the window, the update).
use std::path::Path;
use std::sync::atomic::Ordering;

use app_kit::updatestate::Moment;
use app_shell::{Shell, tray, update::Updates};
use tauri::{AppHandle, Manager};

use crate::AppState;

impl Shell for AppState {
    fn dir(&self) -> &Path {
        &self.dir
    }

    fn updates(&self) -> &Updates {
        &self.update
    }

    fn quitting(&self) -> bool {
        self.quitting.load(Ordering::Relaxed)
    }

    fn flag(&self, setting: &str) -> bool {
        self.with_settings(|s| s.bool_of(setting))
    }

    /// Never while a popup is open (a form, a question, Quick Search), and the automatic mode waits for a quiet moment
    /// (window hidden, no input for 2 minutes).
    fn moment(&self, window: bool) -> Moment {
        let idle = fk_win::foreground::idle_seconds();
        Moment { session: self.popups.is_open(), window: window || idle < crate::appstate::ACTIVE_FOR.as_secs_f64() }
    }

    fn quit(&self, app: &AppHandle) {
        crate::quit(app);
    }

    fn look(&self, window_visible: bool) -> tray::Look {
        crate::tray::look(self.menu_state(window_visible))
    }

    fn act(&self, app: &AppHandle, id: &str, native: bool) {
        match id {
            "show" | "hide" if native => crate::toggle_window(app),
            "show" => crate::show_window(app),
            "hide" => {
                if let Some(w) = app.get_webview_window("main") {
                    crate::hide_window(&w);
                }
            }
            "settings" => crate::open_settings(app),
            "update" => crate::open_update(app),
            "pause" => crate::set_paused(app, !self.paused()),
            "search" => crate::open_search(app),
            "reload" => crate::reload(app),
            "quit" => crate::quit(app),
            other => {
                if let Some(theme) = tray::theme_from_menu_id(other) {
                    crate::set_setting(app, "theme", serde_json::json!(theme));
                }
            }
        }
    }

    fn kick(&self) {
        self.kick.fetch_add(1, Ordering::Relaxed);
    }

    fn went_to_tray(&self, app: &AppHandle) {
        crate::notify(app, "info", "running_in_tray", "", "", false);
    }

    fn update_answered(&self, _app: &AppHandle) {
        self.bump(); // the announcement of the reply goes to the window too
    }
}
