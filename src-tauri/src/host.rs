//! The engine's events, turned into what the user sees: use counts, the card that "presses", popups, notices,
//! the tray's pause state, the recorded shortcut in the editor. Called on the engine thread: everything here returns
//! quickly (windows are touched through Tauri, which hands the work to the main thread).
use std::sync::Arc;

use fk_core::usage::Kind;
use fk_engine::{Event, ItemKind};
use serde_json::json;
use tauri::{AppHandle, Emitter, Manager};

use crate::popup::{self, Request};
use crate::AppState;

/// An item fired (payload `{kind, id}`): its card "presses" in the window.
pub const FIRED_EVENT: &str = "fk://fired";
/// The shortcut being recorded in the editor (payload `{modifiers}` while only modifiers are down, then `{done}`).
pub const CAPTURE_EVENT: &str = "fk://capture";

pub struct Bridge {
    pub app: AppHandle,
}

impl fk_engine::Host for Bridge {
    fn event(&self, e: Event) {
        let app = &self.app;
        let Some(state) = app.try_state::<Arc<AppState>>() else { return };
        match e {
            Event::Fired { kind, id, .. } => {
                state.record_use(if kind == ItemKind::Expansion { Kind::Expansion } else { Kind::Hotkey }, &id);
                if crate::window_visible(app) {
                    let _ = app.emit_to("main", FIRED_EVENT, json!({ "kind": kind, "id": id }));
                }
            }
            Event::FillIn(req) => popup::request(app, Request::Fill { req }),
            Event::Confirm(c) => {
                let lang = if crate::lang::turkish() { "tr" } else { "en" };
                let label = match &c.from_sync {
                    Some(hotkey) => fk_core::shortcut::display(hotkey),
                    None => fk_core::commands::label(&c.command, lang),
                };
                popup::request(app, Request::Confirm { id: c.id, command: c.command, label, from_sync: c.from_sync });
            }
            Event::OpenSearch { target } => popup::request(app, Request::Search { target }),
            Event::Paused(_) | Event::Registered(_) => {
                state.bump();
                app_shell::tray::update(app);
            }
            Event::Blocked { exe, reason } => crate::log_tagged(&state.dir, "engine", &format!("not expanded in {exe}: {reason}")),
            Event::Notice(n) => {
                crate::notify(app, if n.error { "error" } else { "success" }, n.key, &n.arg, "", false);
            }
            Event::Capture(c) => {
                let payload = match c {
                    fk_win::hook::Capture::Modifiers(m) => json!({ "modifiers": m }),
                    fk_win::hook::Capture::Done(s) => json!({
                        "done": s,
                        "keys": fk_core::shortcut::display_parts(&s),
                    }),
                };
                let _ = app.emit(CAPTURE_EVENT, payload);
            }
            Event::Hook(reason) => {
                crate::log_tagged(&state.dir, "hook", reason);
                state.bump();
            }
            Event::Undone => {}
            Event::Log(line) => crate::log_tagged(&state.dir, "engine", &line),
        }
    }
}

