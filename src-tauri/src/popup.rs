//! FlexiKey's popup: Quick Search, the fill-in form of an expansion with `{{fields}}`, and the question before a
//! destructive command ("Bilgisayar kapatılsın mı?"). One web view window (`popup`, `src/routes/popup/+page.svelte`)
//! made hidden at start-up and kept, so it opens at once; only one request is on screen, the others wait in order.
//! While it is open nothing expands (the engine knows, `set_popup`); when it closes the engine types into the window
//! that was in front before (it brings that window back itself).
//!
//! Quick Search closes when it loses the focus (1.x's rule); a form or a question stays until it is answered or
//! cancelled (Esc).
use std::collections::VecDeque;
use std::sync::atomic::Ordering;
use std::sync::{Arc, Mutex, MutexGuard};

use fk_engine::FillRequest;
use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, PhysicalPosition, PhysicalSize, WebviewWindow};

use crate::{AppState, set_webview_visible};

pub const POPUP_LABEL: &str = "popup";
/// The popup shows a (new) request; payload: the `Request`.
pub const POPUP_EVENT: &str = "fk://popup";
/// Default size before the page measured its card (logical px, the shadow frame included).
const DEFAULT_W: u32 = 600;
const DEFAULT_H: u32 = 460;

/// What the popup shows.
#[derive(Serialize, Clone, Debug, PartialEq)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum Request {
    /// A fill-in form (the engine's request).
    #[serde(rename_all = "camelCase")]
    Fill { req: FillRequest },
    /// "Bilgisayar kapatılsın mı?": `command` is the built-in id, `label` its name in the UI language.
    #[serde(rename_all = "camelCase")]
    /// `from_sync`: a hotkey (its id) of another PC that starts `command`; allowed once, it is not asked about again.
    Confirm { id: u64, command: String, label: String, from_sync: Option<String> },
    /// Quick Search over `target` (0: there was no program window; the chosen text is copied instead).
    #[serde(rename_all = "camelCase")]
    Search { target: isize },
}

impl Request {
    fn is_search(&self) -> bool {
        matches!(self, Request::Search { .. })
    }
}

/// The requests: the one on screen and the ones waiting.
pub struct Popups {
    current: Mutex<Option<Request>>,
    queue: Mutex<VecDeque<Request>>,
    size: Mutex<(u32, u32)>,
}

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

impl Default for Popups {
    fn default() -> Self {
        Self::new()
    }
}

impl Popups {
    pub fn new() -> Self {
        Self { current: Mutex::new(None), queue: Mutex::new(VecDeque::new()), size: Mutex::new((DEFAULT_W, DEFAULT_H)) }
    }

    /// A new request. Returns true when it goes on screen now (nothing else was open). A second Quick Search while
    /// one is open just brings the open one forward (no queue of searches).
    pub fn push(&self, r: Request) -> Push {
        let mut current = lock(&self.current);
        match current.as_ref() {
            None => {
                *current = Some(r);
                Push::Show
            }
            Some(open) if r.is_search() && open.is_search() => Push::Focus,
            Some(_) if r.is_search() => Push::Ignored,
            Some(_) => {
                lock(&self.queue).push_back(r);
                Push::Queued
            }
        }
    }

    pub fn current(&self) -> Option<Request> {
        lock(&self.current).clone()
    }

    /// The request on screen is done: the next waiting one (if any) takes its place.
    pub fn finish(&self) -> Option<Request> {
        let next = lock(&self.queue).pop_front();
        *lock(&self.current) = next.clone();
        next
    }

    /// Everything open or waiting (at exit: forms are cancelled, so nothing is typed later).
    pub fn drain(&self) -> Vec<Request> {
        let mut out: Vec<Request> = lock(&self.current).take().into_iter().collect();
        out.extend(lock(&self.queue).drain(..));
        out
    }

    pub fn is_open(&self) -> bool {
        lock(&self.current).is_some()
    }
}

#[derive(Debug, PartialEq, Eq)]
pub enum Push {
    Show,
    Focus,
    Queued,
    Ignored,
}

/// The size the page reports, kept sane (logical px).
pub fn clamp_size(width: u32, height: u32) -> (u32, u32) {
    (width.clamp(280, 900), height.clamp(120, 760))
}

/// Called once, right after the popup window was built (hidden): it draws nothing until it is shown, a Quick Search
/// closes when it loses the focus, and its X cancels.
pub fn setup_window(window: &WebviewWindow) {
    set_webview_visible(window, false);
    let app = window.app_handle().clone();
    window.on_window_event(move |e| match e {
        tauri::WindowEvent::Focused(false) => {
            if app.try_state::<Arc<AppState>>().is_some_and(|s| s.popups.current().is_some_and(|r| r.is_search())) {
                close(&app);
            }
        }
        tauri::WindowEvent::CloseRequested { api, .. } => {
            api.prevent_close();
            close(&app);
        }
        _ => {}
    });
}

/// An engine request (or the tray's Quick Search).
pub fn request(app: &AppHandle, r: Request) {
    let Some(state) = app.try_state::<Arc<AppState>>() else { return };
    match state.popups.push(r) {
        Push::Show => show(app),
        Push::Focus => focus(app),
        Push::Queued | Push::Ignored => {}
    }
}

/// Places the popup (centred on the monitor under the pointer, a third of the way down) and shows it with the focus.
fn show(app: &AppHandle) {
    app_shell::quick::for_a_moment(app);
    let (Some(w), Some(state)) = (app.get_webview_window(POPUP_LABEL), app.try_state::<Arc<AppState>>()) else { return };
    let Some(current) = state.popups.current() else { return };
    if let Some(e) = state.engine.get() {
        e.set_popup(true);
    }
    let _ = app.emit_to(POPUP_LABEL, POPUP_EVENT, &current);
    set_webview_visible(&w, true);
    place(&w, *lock(&state.popups.size));
    let _ = w.show();
    focus(app);
    state.kick.fetch_add(1, Ordering::Relaxed);
}

/// Brings the popup to the front with the keyboard focus (FlexiKey just got a hotkey, so Windows lets it).
fn focus(app: &AppHandle) {
    let Some(w) = app.get_webview_window(POPUP_LABEL) else { return };
    let _ = w.set_focus();
    if let Ok(h) = w.hwnd() {
        let _ = fk_win::foreground::bring_to_front(h.0 as isize, true);
    }
}

fn place(w: &WebviewWindow, (width, height): (u32, u32)) {
    let app = w.app_handle();
    let cursor = app.cursor_position().ok();
    let mon = cursor
        .and_then(|c| app.monitor_from_point(c.x, c.y).ok().flatten())
        .or_else(|| app.primary_monitor().ok().flatten());
    let Some(mon) = mon else { return };
    let scale = mon.scale_factor();
    let wa = mon.work_area();
    let (w_px, h_px) = ((width as f64 * scale).round(), (height as f64 * scale).round());
    let x = wa.position.x as f64 + (wa.size.width as f64 - w_px) / 2.0;
    let y = wa.position.y as f64 + ((wa.size.height as f64 - h_px) / 3.0).max(0.0);
    let pos = PhysicalPosition::new(x.round() as i32, y.round() as i32);
    let _ = w.set_position(pos);
    let _ = w.set_size(PhysicalSize::new(w_px as u32, h_px as u32));
    let _ = w.set_position(pos);
}

/// The page measured its card: the popup takes that size (placed again while it is open).
pub fn set_size(app: &AppHandle, width: u32, height: u32) {
    let Some(state) = app.try_state::<Arc<AppState>>() else { return };
    let size = clamp_size(width, height);
    let old = std::mem::replace(&mut *lock(&state.popups.size), size);
    if old != size && state.popups.is_open()
        && let Some(w) = app.get_webview_window(POPUP_LABEL) {
            place(&w, size);
        }
}

/// The request on screen is answered (or cancelled): the window hides, and the next waiting request (if any) shows.
/// The engine learns that the popup is gone only now, then types (it brings the earlier window back itself).
pub fn done(app: &AppHandle) {
    let Some(state) = app.try_state::<Arc<AppState>>() else { return };
    if let Some(w) = app.get_webview_window(POPUP_LABEL) {
        let _ = w.hide();
        set_webview_visible(&w, false);
    }
    if state.popups.finish().is_some() {
        show(app);
        return;
    }
    if let Some(e) = state.engine.get() {
        e.set_popup(false);
    }
    state.kick.fetch_add(1, Ordering::Relaxed);
}

/// Esc, the X, or a Quick Search that lost the focus: a form is cancelled (the typed abbreviation comes back), a
/// question answered "No".
pub fn close(app: &AppHandle) {
    let Some(state) = app.try_state::<Arc<AppState>>() else { return };
    let Some(current) = state.popups.current() else { return };
    if let Some(e) = state.engine.get() {
        match &current {
            Request::Fill { req } => e.fill_done(req.id, None),
            Request::Confirm { id, .. } => e.confirm_done(*id, false),
            Request::Search { .. } => {}
        }
    }
    done(app);
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fill(id: u64) -> Request {
        Request::Fill {
            req: FillRequest { id, title: "imza".into(), fields: vec![], from_search: false, from_hotkey: false },
        }
    }

    #[test]
    fn one_request_at_a_time_in_order() {
        let p = Popups::new();
        assert_eq!(p.push(fill(1)), Push::Show);
        assert_eq!(p.push(Request::Confirm { id: 2, command: "yeniden_basla".into(), label: "x".into(), from_sync: None }), Push::Queued);
        assert_eq!(p.push(fill(3)), Push::Queued);
        // a Quick Search while a form is open is not queued (it would pop up much later, out of place)
        assert_eq!(p.push(Request::Search { target: 5 }), Push::Ignored);
        assert_eq!(p.current(), Some(fill(1)));
        assert!(matches!(p.finish(), Some(Request::Confirm { id: 2, .. })));
        assert_eq!(p.finish(), Some(fill(3)));
        assert_eq!(p.finish(), None);
        assert!(!p.is_open());
    }

    #[test]
    fn a_second_search_brings_the_open_one_forward() {
        let p = Popups::new();
        assert_eq!(p.push(Request::Search { target: 1 }), Push::Show);
        assert_eq!(p.push(Request::Search { target: 2 }), Push::Focus);
        assert_eq!(p.current(), Some(Request::Search { target: 1 }));
        // a form that comes while searching waits for the search to end
        assert_eq!(p.push(fill(7)), Push::Queued);
        assert_eq!(p.drain().len(), 2);
        assert!(!p.is_open());
    }

    #[test]
    fn the_page_gets_a_tagged_object() {
        let v = serde_json::to_value(Request::Confirm { id: 4, command: "oturumu_kapat".into(), label: "Oturumu Kapat".into(), from_sync: None }).unwrap();
        assert_eq!(v["kind"], "confirm");
        assert_eq!(v["command"], "oturumu_kapat");
        let v = serde_json::to_value(fill(9)).unwrap();
        assert_eq!((v["kind"].as_str(), v["req"]["id"].as_u64()), (Some("fill"), Some(9)));
        assert_eq!(serde_json::to_value(Request::Search { target: 3 }).unwrap()["target"], 3);
        assert_eq!(clamp_size(10, 10_000), (280, 760));
    }
}
