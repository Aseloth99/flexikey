//! The engine's threads: "FlexiKey-engine" owns the decisions (decide.rs), the keyboard hook and the hotkey thread;
//! "FlexiKey-input" types (deliver.rs); "FlexiKey-watchdog" keeps the hook alive (probe, reinstall after 3 misses,
//! a fresh start after the PC slept, re-registration every 10 minutes).

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{Receiver, Sender, channel};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, SystemTime};

use fk_core::records::{ExpansionRecord, HotkeyRecord};
use fk_core::shortcut::{MOD_SHIFT, Shortcut};
use fk_win::foreground;
use fk_win::hook::{self, Fallback, Hook, HookEvent, Shared};
use fk_win::hotkeys::Hotkeys;
use fk_win::inject;
use fk_win::keys::{self, VK_LSHIFT};
use fk_win::watchdog::{REFRESH_EVERY, Sample, Step, Watchdog};
use serde::Serialize;
use windows::Win32::UI::Input::KeyboardAndMouse::HKL;

use crate::decide::{Core, Env, Event, HotkeyState, Job, Options, Out, PAUSE_ID, Registration, SEARCH_ID, UNDO_WINDOW};
use crate::deliver::{self, Done};

/// Where the engine's events go (the app shows popups, toasts, counts usage). Called on the engine thread: it must
/// return quickly.
pub trait Host: Send + Sync + 'static {
    fn event(&self, e: Event);
}

#[derive(Debug, Clone, Default, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Status {
    pub paused: bool,
    /// The keyboard hook is installed (expansions work).
    pub hook: bool,
    pub registration: Registration,
}

enum Msg {
    Hook(HookEvent),
    Hotkey(u32),
    Apply(Box<(Vec<HotkeyRecord>, Vec<ExpansionRecord>, Options)>),
    Pause(bool),
    Popup(bool),
    Capture(bool),
    Fill(u64, Option<Vec<(String, String)>>),
    Confirm(u64, bool),
    Search(String, isize),
    Done(Done),
    Reinstall(&'static str),
    /// The hook reinstalled and everything registered again (the reason goes out as `Event::Hook`).
    Refresh(&'static str),
    Stop,
}

/// The running engine. Cheap to share; every call returns at once (the work happens on the engine thread).
pub struct Engine {
    tx: Sender<Msg>,
    status: Arc<Mutex<Status>>,
    thread: Mutex<Option<JoinHandle<()>>>,
}

impl Engine {
    pub fn start(host: Arc<dyn Host>) -> Engine {
        let (tx, rx) = channel();
        let status = Arc::new(Mutex::new(Status::default()));
        let (tx2, st2) = (tx.clone(), status.clone());
        let thread = std::thread::Builder::new()
            .name("FlexiKey-engine".into())
            .spawn(move || {
                fk_win::go_ahead();
                run(rx, tx2, host, st2)
            })
            .ok();
        Engine { tx, status, thread: Mutex::new(thread) }
    }

    fn send(&self, m: Msg) {
        let _ = self.tx.send(m);
    }

    /// New items and settings: everything is registered again.
    pub fn apply(&self, hotkeys: Vec<HotkeyRecord>, expansions: Vec<ExpansionRecord>, opts: Options) {
        self.send(Msg::Apply(Box::new((hotkeys, expansions, opts))));
    }

    /// "Tümünü Duraklat" / "Devam Et": hotkeys and expansions stop (the pause hotkey keeps working).
    pub fn set_paused(&self, paused: bool) {
        self.send(Msg::Pause(paused));
    }

    /// A FlexiKey popup (Quick Search) is open: nothing expands meanwhile.
    pub fn set_popup(&self, open: bool) {
        self.send(Msg::Popup(open));
    }

    /// Recording a shortcut in the editor: keys come as `Event::Capture` and reach no program.
    pub fn capture(&self, on: bool) {
        self.send(Msg::Capture(on));
    }

    pub fn fill_done(&self, id: u64, values: Option<Vec<(String, String)>>) {
        self.send(Msg::Fill(id, values));
    }

    pub fn confirm_done(&self, id: u64, yes: bool) {
        self.send(Msg::Confirm(id, yes));
    }

    /// Quick Search chose an expansion for `target` (the window it was opened over).
    pub fn search_insert(&self, trigger: &str, target: isize) {
        self.send(Msg::Search(trigger.to_string(), target));
    }

    /// "Yapılandırmayı Yeniden Yükle": the hook is reinstalled and everything registered again.
    pub fn refresh(&self) {
        self.send(Msg::Refresh("refresh"));
    }

    pub fn status(&self) -> Status {
        self.status.lock().map(|s| s.clone()).unwrap_or_default()
    }

    /// Unregisters everything and removes the hook (waits for the engine thread).
    pub fn stop(&self) {
        self.send(Msg::Stop);
        if let Some(t) = self.thread.lock().ok().and_then(|mut t| t.take()) {
            let _ = t.join();
        }
    }
}

impl Drop for Engine {
    fn drop(&mut self) {
        self.stop();
    }
}

struct Desktop {
    shared: Arc<Shared>,
    own_pid: u32,
}

impl Env for Desktop {
    fn foreground(&self) -> isize {
        foreground::foreground()
    }
    fn exe_path(&self, w: isize) -> String {
        foreground::process_path(foreground::pid_of(w))
    }
    fn is_own(&self, w: isize) -> bool {
        w != 0 && foreground::pid_of(w) == self.own_pid
    }
    fn altgr_held(&self) -> bool {
        self.shared.physical_mods().altgr()
    }
}

/// (MOD_* flags, virtual key) of a shortcut on this keyboard layout.
fn resolve(s: &Shortcut, layout: HKL) -> Option<(u32, u16)> {
    let name = s.key.as_deref()?;
    let (vk, extra) = inject::resolve_key(name, layout)?;
    let mut mods = s.mod_flags();
    if extra.contains(&VK_LSHIFT) {
        mods |= MOD_SHIFT;
    }
    Some((mods, vk))
}

struct Registrar {
    hotkeys: Option<Hotkeys>,
    registered: Vec<u32>,
}

impl Registrar {
    fn register(&mut self, core: &Core, shared: &Shared) -> Registration {
        if let Some(hk) = &self.hotkeys {
            for id in self.registered.drain(..) {
                hk.unregister(id);
            }
        }
        let plan = core.plan();
        let layout = keys::foreground_layout();
        let mut reg = Registration {
            hotkeys: core.hotkeys().iter().map(|h| h.identity()).zip(plan.states.iter().copied()).collect(),
            search: None,
            pause: None,
        };
        let mut fallbacks = Vec::new();
        for (id, s) in &plan.user {
            let state = match resolve(s, layout) {
                None => HotkeyState::Invalid,
                Some((mods, vk)) => {
                    if self.hotkeys.as_ref().is_some_and(|hk| hk.register(*id, mods, vk)) {
                        self.registered.push(*id);
                        HotkeyState::Ok
                    } else {
                        // taken by another program: the hook catches it (a lone lock key is swallowed so the lock
                        // does not toggle)
                        fallbacks.push(Fallback { id: *id, mods, vk, suppress: mods == 0 && keys::is_lock(vk) });
                        HotkeyState::Fallback
                    }
                }
            };
            if let Some(slot) = reg.hotkeys.get_mut(*id as usize - 1) {
                slot.1 = state;
            }
        }
        for (id, wanted) in [(SEARCH_ID, &plan.search), (PAUSE_ID, &plan.pause)] {
            let state = match wanted {
                Err(state) => *state,
                Ok(s) => match resolve(s, layout) {
                    None => HotkeyState::Invalid,
                    Some((mods, vk)) => {
                        if self.hotkeys.as_ref().is_some_and(|hk| hk.register(id, mods, vk)) {
                            self.registered.push(id);
                            HotkeyState::Ok
                        } else {
                            HotkeyState::Taken
                        }
                    }
                },
            };
            if id == SEARCH_ID {
                reg.search = Some(state);
            } else {
                reg.pause = Some(state);
            }
        }
        if let Ok(mut f) = shared.fallbacks.write() {
            *f = fallbacks;
        }
        reg
    }
}

fn install(shared: &Arc<Shared>, host: &Arc<dyn Host>) -> Option<Hook> {
    match Hook::install(shared.clone()) {
        Ok(h) => Some(h),
        Err(e) => {
            host.event(Event::Log(format!("keyboard hook failed: {e}")));
            host.event(Event::Hook("failed"));
            None
        }
    }
}

fn run(rx: Receiver<Msg>, tx: Sender<Msg>, host: Arc<dyn Host>, status: Arc<Mutex<Status>>) {
    let mut core = Core::new();
    let hook_tx = tx.clone();
    let shared = Shared::with_sink(move |e| {
        let _ = hook_tx.send(Msg::Hook(e));
    });
    let mut hook = install(&shared, &host);
    let hk_tx = tx.clone();
    let hotkeys = match Hotkeys::start(move |id| {
        let _ = hk_tx.send(Msg::Hotkey(id));
    }) {
        Ok(h) => Some(h),
        Err(e) => {
            host.event(Event::Log(format!("hotkey thread failed: {e}")));
            None
        }
    };
    let mut registrar = Registrar { hotkeys, registered: Vec::new() };
    let done_tx = tx.clone();
    let jobs = deliver::spawn(shared.clone(), move |d| {
        let _ = done_tx.send(Msg::Done(d));
    });
    let stop = Arc::new(AtomicBool::new(false));
    spawn_watchdog(shared.clone(), tx.clone(), stop.clone());
    drop(tx);
    let env = Desktop { shared: shared.clone(), own_pid: foreground::own_pid() };

    let publish = |core: &Core, hook_ok: bool, reg: Option<Registration>| {
        if let Ok(mut s) = status.lock() {
            s.paused = core.paused();
            s.hook = hook_ok;
            if let Some(r) = reg {
                s.registration = r;
            }
        }
    };
    fn carry_out(outs: Vec<Out>, host: &Arc<dyn Host>, jobs: &Sender<Job>) {
        for o in outs {
            match o {
                Out::Job(j) => {
                    let _ = jobs.send(j);
                }
                Out::Event(e) => host.event(e),
            }
        }
    }
    publish(&core, hook.is_some(), None);

    for msg in rx {
        match msg {
            Msg::Hook(HookEvent::Key(k)) => carry_out(core.on_key(&k, &env), &host, &jobs),
            Msg::Hook(HookEvent::TakenBackspace(t)) => carry_out(core.on_taken_backspace(t, &env), &host, &jobs),
            Msg::Hook(HookEvent::Fallback(id)) | Msg::Hotkey(id) => {
                let was = core.paused();
                carry_out(core.on_hotkey(id, hook::now(), &env), &host, &jobs);
                if core.paused() != was {
                    let reg = registrar.register(&core, &shared);
                    host.event(Event::Registered(reg.clone()));
                    publish(&core, hook.is_some(), Some(reg));
                }
            }
            Msg::Hook(HookEvent::Capture(c)) => host.event(Event::Capture(c)),
            Msg::Hook(HookEvent::Click) => core.on_click(),
            Msg::Apply(a) => {
                let (hotkeys, expansions, opts) = *a;
                core.apply(hotkeys, expansions, opts);
                let reg = registrar.register(&core, &shared);
                host.event(Event::Registered(reg.clone()));
                publish(&core, hook.is_some(), Some(reg));
            }
            Msg::Pause(p) => {
                if core.set_paused(p) {
                    host.event(Event::Paused(p));
                    let reg = registrar.register(&core, &shared);
                    host.event(Event::Registered(reg.clone()));
                    publish(&core, hook.is_some(), Some(reg));
                }
            }
            Msg::Popup(open) => core.set_popup(open),
            Msg::Capture(on) => shared.start_capture(on),
            Msg::Fill(id, values) => carry_out(core.fill_done(id, values), &host, &jobs),
            Msg::Confirm(id, yes) => carry_out(core.confirm_done(id, yes), &host, &jobs),
            Msg::Search(trigger, target) => carry_out(core.search_insert(&trigger, target), &host, &jobs),
            Msg::Done(Done::Delivered { armed, seq }) => {
                core.delivered(armed, seq, hook::now());
                if let Some(window) = core.undo_window() {
                    shared.arm_undo(window, (UNDO_WINDOW * 1000.0) as u64);
                }
            }
            Msg::Done(Done::Notice(n)) => host.event(Event::Notice(n)),
            Msg::Reinstall(why) => {
                // the old hook goes first: two live hooks would see every key twice
                drop(hook.take());
                hook = install(&shared, &host);
                if hook.is_some() {
                    host.event(Event::Hook(why));
                }
                publish(&core, hook.is_some(), None);
            }
            Msg::Refresh(why) => {
                drop(hook.take());
                hook = install(&shared, &host);
                if hook.is_some() {
                    host.event(Event::Hook(why));
                }
                let reg = registrar.register(&core, &shared);
                host.event(Event::Registered(reg.clone()));
                publish(&core, hook.is_some(), Some(reg));
            }
            Msg::Stop => break,
        }
        // the engine dropped the undo (a hotkey, a pause, new settings…): the hook lets the next Backspace through
        if core.undo_window().is_none() {
            shared.disarm_undo();
        }
    }
    stop.store(true, Ordering::Relaxed);
    if let Some(hk) = &registrar.hotkeys {
        for id in registrar.registered.drain(..) {
            hk.unregister(id);
        }
    }
    drop(registrar);
    drop(hook);
    drop(jobs);
}

/// The regular refresh waits for a pause in the input, but not for ever.
fn refresh_due(age: f64, idle: f64) -> bool {
    age >= REFRESH_EVERY && (idle >= 2.0 || age >= REFRESH_EVERY * 1.5)
}

/// Seconds between watchdog looks.
const TICK: Duration = Duration::from_millis(250);

fn spawn_watchdog(shared: Arc<Shared>, tx: Sender<Msg>, stop: Arc<AtomicBool>) {
    let _ = std::thread::Builder::new().name("FlexiKey-watchdog".into()).spawn(move || {
        let mut wd = Watchdog::new(hook::now());
        let mut last_refresh = hook::now();
        let (mut last_wall, mut last_mono) = (SystemTime::now(), hook::now());
        let mut resumed_at: Option<f64> = None;
        while !stop.load(Ordering::Relaxed) {
            std::thread::sleep(TICK);
            let now = hook::now();
            let wall = SystemTime::now();
            let wall_gap = wall.duration_since(last_wall).map(|d| d.as_secs_f64()).unwrap_or(0.0);
            let mono_gap = now - last_mono;
            (last_wall, last_mono) = (wall, now);
            // the PC slept (the wall clock ran on, or this thread was frozen for long): start fresh a second later
            if wall_gap - mono_gap > 10.0 || mono_gap > 10.0 {
                resumed_at = Some(now + 1.0);
            }
            if resumed_at.is_some_and(|t| now >= t) {
                resumed_at = None;
                wd = Watchdog::new(now);
                last_refresh = now;
                if tx.send(Msg::Refresh("resume")).is_err() {
                    break;
                }
                continue;
            }
            let sample = Sample {
                now,
                last_event: shared.last_event_ms.load(Ordering::Relaxed) as f64 / 1000.0,
                idle: foreground::idle_seconds(),
                probes_seen: shared.probes_seen.load(Ordering::Relaxed),
            };
            match wd.tick(sample) {
                Step::SendProbe => {
                    let _ = inject::probe();
                }
                Step::Reinstall => {
                    if tx.send(Msg::Reinstall("watchdog")).is_err() {
                        break;
                    }
                }
                Step::Nothing => {}
            }
            // while nobody types, if possible: a key pressed in the moment between the old and the new hook is not seen
            if refresh_due(now - last_refresh, sample.idle) {
                last_refresh = now;
                if tx.send(Msg::Refresh("refresh")).is_err() {
                    break;
                }
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_regular_refresh_waits_for_a_pause_but_not_for_ever() {
        assert!(!refresh_due(REFRESH_EVERY - 1.0, 60.0), "not yet");
        assert!(refresh_due(REFRESH_EVERY, 2.0));
        assert!(!refresh_due(REFRESH_EVERY + 1.0, 0.3), "someone is typing");
        assert!(refresh_due(REFRESH_EVERY * 1.5, 0.0), "long overdue");
    }
}
