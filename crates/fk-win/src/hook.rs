//! The low-level keyboard hook (WH_KEYBOARD_LL) on its own thread. The callback only classifies keys and forwards
//! them over a channel; it never waits on the engine (Windows silently drops hooks that are slow). It also serves
//! shortcut recording and the hotkeys Windows would not register (another program holds them).

use std::cell::RefCell;
use std::sync::atomic::{AtomicBool, AtomicIsize, AtomicU32, AtomicU64, Ordering};
use std::sync::mpsc::{Sender, channel};
use std::sync::{Arc, Mutex, OnceLock, RwLock};
use std::thread::JoinHandle;
use std::time::Instant;

use fk_core::tracker::{KeyKind, KeyPress};
use windows::Win32::Foundation::{LPARAM, LRESULT, WPARAM};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::Threading::GetCurrentThreadId;
use windows::Win32::UI::WindowsAndMessaging::{
    CallNextHookEx, DispatchMessageW, GetMessageW, HC_ACTION, HHOOK, KBDLLHOOKSTRUCT, KillTimer, LLKHF_INJECTED, MSG,
    PostThreadMessageW, SetTimer, SetWindowsHookExW, TranslateMessage, UnhookWindowsHookEx, WH_KEYBOARD_LL,
    WH_MOUSE_LL, WM_APP, WM_KEYDOWN, WM_LBUTTONDOWN, WM_MBUTTONDOWN, WM_QUIT, WM_RBUTTONDOWN, WM_SYSKEYDOWN, WM_TIMER,
    WM_XBUTTONDOWN,
};

use crate::inject::{PROBE_TAG, TAG};
use crate::keys::{self, Mods, VK_PACKET, VK_PROBE};

static START: OnceLock<Instant> = OnceLock::new();

/// To the hook thread: an undo was armed, watch for mouse clicks until it is over.
const WM_WATCH_CLICKS: u32 = WM_APP + 1;
/// How often the hook thread checks whether the undo is over (milliseconds).
const CLICK_WATCH_TICK_MS: u32 = 250;

/// The longest a shortcut recording may run (the editor asks again for each new recording).
pub const CAPTURE_LIMIT_MS: u64 = 30_000;

/// Seconds since the process started using the hook (monotonic).
pub fn now() -> f64 {
    START.get_or_init(Instant::now).elapsed().as_secs_f64()
}

#[derive(Debug, Clone, PartialEq)]
pub enum Capture {
    /// Only modifiers are down: the live hint ("Ctrl + Alt + ...").
    Modifiers(Vec<&'static str>),
    /// A complete shortcut in the stored form ("ctrl+shift+k").
    Done(String),
}

#[derive(Debug, Clone, PartialEq)]
pub enum HookEvent {
    Key(KeyPress),
    /// A hotkey that lives in the hook (RegisterHotKey failed for it).
    Fallback(u32),
    Capture(Capture),
    /// A plain Backspace the hook kept from the program because an expansion's undo was armed there (seconds, as
    /// `KeyPress::time`): the engine takes the expansion back, erasing all of it, or gives the key back.
    TakenBackspace(f64),
    /// A mouse button went down while an undo was armed: the caret may be somewhere else now.
    Click,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Fallback {
    pub id: u32,
    /// MOD_* flags.
    pub mods: u32,
    pub vk: u16,
    /// Swallow the key (a lone Caps/Num/Scroll Lock hotkey must not toggle the lock).
    pub suppress: bool,
}

/// State shared between the hook thread and the rest of the app.
pub struct Shared {
    sink: Box<dyn Fn(HookEvent) + Send + Sync>,
    /// Milliseconds (since start) of the last key event the hook saw.
    pub last_event_ms: AtomicU64,
    /// Probes seen so far.
    pub probes_seen: AtomicU64,
    /// Recording a shortcut: keys are reported as `Capture` and swallowed. Use `start_capture` / `capturing`: a
    /// capture ends by itself with the first complete shortcut, and after `CAPTURE_LIMIT_MS` at the latest, so a
    /// window that died while recording can never leave the keyboard swallowed.
    pub capture: AtomicBool,
    /// When the capture started (milliseconds since start).
    capture_since_ms: AtomicU64,
    pub fallbacks: RwLock<Vec<Fallback>>,
    /// Physical modifier state (for releasing and re-pressing around typed text).
    pub mods: Mutex<Mods>,
    /// An expansion's undo is armed until this time (milliseconds since start; 0: not armed) in `undo_window`.
    undo_until_ms: AtomicU64,
    undo_window: AtomicIsize,
    /// The typing thread is at work: it lifted the held modifiers itself, so Windows' key state says nothing about
    /// the fingers now.
    pub typing: AtomicBool,
    /// The hook thread's id (0: no hook).
    hook_thread: AtomicU32,
}

impl Shared {
    /// Events go into a channel.
    pub fn new(sender: Sender<HookEvent>) -> Arc<Shared> {
        Shared::with_sink(move |e| {
            let _ = sender.send(e);
        })
    }

    /// Events go to a function (called on the hook thread: it must return at once).
    pub fn with_sink(sink: impl Fn(HookEvent) + Send + Sync + 'static) -> Arc<Shared> {
        Arc::new(Shared {
            sink: Box::new(sink),
            last_event_ms: AtomicU64::new(0),
            probes_seen: AtomicU64::new(0),
            capture: AtomicBool::new(false),
            capture_since_ms: AtomicU64::new(0),
            fallbacks: RwLock::new(Vec::new()),
            mods: Mutex::new(Mods::default()),
            undo_until_ms: AtomicU64::new(0),
            undo_window: AtomicIsize::new(0),
            typing: AtomicBool::new(false),
            hook_thread: AtomicU32::new(0),
        })
    }

    /// The next plain Backspace in `window` within `for_ms` undoes the expansion just written there. The hook keeps
    /// that key from the program: had it passed, the program would delete one character on its own, racing the
    /// engine's backspaces (over a remote desktop the order is not guaranteed; one character was left over).
    /// A click disarms it: the caret may be in another place of the same window, where the backspaces would eat the
    /// user's own text.
    pub fn arm_undo(&self, window: isize, for_ms: u64) {
        self.undo_window.store(window, Ordering::Relaxed);
        self.undo_until_ms.store((now() * 1000.0) as u64 + for_ms, Ordering::Relaxed);
        let thread = self.hook_thread.load(Ordering::Relaxed);
        if thread != 0 {
            // SAFETY: a message without pointers to our own hook thread.
            unsafe {
                let _ = PostThreadMessageW(thread, WM_WATCH_CLICKS, WPARAM(0), LPARAM(0));
            }
        }
    }

    fn undo_armed(&self) -> bool {
        let until = self.undo_until_ms.load(Ordering::Relaxed);
        until != 0 && (now() * 1000.0) as u64 <= until
    }

    pub fn disarm_undo(&self) {
        self.undo_until_ms.store(0, Ordering::Relaxed);
    }

    /// Takes the armed undo for a Backspace in `foreground` at `now_ms` (once; any answer disarms it).
    fn take_undo(&self, foreground: isize, now_ms: u64) -> bool {
        let until = self.undo_until_ms.swap(0, Ordering::Relaxed);
        until != 0 && now_ms <= until && foreground == self.undo_window.load(Ordering::Relaxed)
    }

    fn send(&self, event: HookEvent) {
        (self.sink)(event);
    }

    /// Start (or stop) recording a shortcut.
    pub fn start_capture(&self, on: bool) {
        self.capture_since_ms.store((now() * 1000.0) as u64, Ordering::Relaxed);
        self.capture.store(on, Ordering::Relaxed);
    }

    /// A capture is on and not older than `CAPTURE_LIMIT_MS` (an expired one is switched off here).
    pub fn capturing(&self) -> bool {
        self.capturing_at((now() * 1000.0) as u64)
    }

    fn capturing_at(&self, now_ms: u64) -> bool {
        if !self.capture.load(Ordering::Relaxed) {
            return false;
        }
        let age = now_ms.saturating_sub(self.capture_since_ms.load(Ordering::Relaxed));
        if age > CAPTURE_LIMIT_MS {
            self.capture.store(false, Ordering::Relaxed);
            return false;
        }
        true
    }

    pub fn physical_mods(&self) -> Mods {
        self.mods.lock().map(|m| *m).unwrap_or_default()
    }
}

struct Ctx {
    shared: Arc<Shared>,
    mods: Mods,
    /// The key that completed a capture: its key-up is swallowed too.
    captured_vk: Option<u16>,
    /// Fallback keys swallowed on key-down: their key-ups are swallowed too.
    suppressed_vk: Option<u16>,
    /// The key of a fallback hotkey that fired and is still down (its auto-repeat fires nothing).
    fallback_vk: Option<u16>,
    /// Is a key down according to Windows (the tests answer themselves).
    is_down: fn(u16) -> bool,
}

impl Ctx {
    fn new(shared: Arc<Shared>, mods: Mods, is_down: fn(u16) -> bool) -> Ctx {
        Ctx { shared, mods, captured_vk: None, suppressed_vk: None, fallback_vk: None, is_down }
    }
}

thread_local! {
    static CTX: RefCell<Option<Ctx>> = const { RefCell::new(None) };
}

fn mod_flags(m: &Mods) -> u32 {
    let mut f = 0;
    if m.lctrl || m.rctrl {
        f |= fk_core::shortcut::MOD_CONTROL;
    }
    if m.lalt || m.ralt {
        f |= fk_core::shortcut::MOD_ALT;
    }
    if m.shift() {
        f |= fk_core::shortcut::MOD_SHIFT;
    }
    if m.win() {
        f |= fk_core::shortcut::MOD_WIN;
    }
    f
}

fn mod_names(m: &Mods) -> Vec<&'static str> {
    let mut out = Vec::new();
    if (m.lctrl && !m.altgr_ctrl) || m.rctrl || m.altgr() {
        out.push("ctrl");
    }
    if m.lalt || m.ralt {
        out.push("alt");
    }
    if m.shift() {
        out.push("shift");
    }
    if m.win() {
        out.push("win");
    }
    out
}

/// Returns true to swallow the key.
fn handle(ctx: &mut Ctx, info: &KBDLLHOOKSTRUCT, down: bool) -> bool {
    let vk = info.vkCode as u16;
    let scan = info.scanCode as u16;
    let shared = &ctx.shared;
    shared.last_event_ms.store((now() * 1000.0) as u64, Ordering::Relaxed);

    if vk == VK_PROBE {
        if info.dwExtraInfo == PROBE_TAG && down {
            shared.probes_seen.fetch_add(1, Ordering::Relaxed);
        }
        return false;
    }
    if info.dwExtraInfo == TAG {
        return false; // FlexiKey's own typing
    }
    if vk == VK_PACKET {
        // Unicode text another program sends (a remote desktop, dictation, an emoji panel): never a trigger, but the
        // word being typed and an armed undo no longer match what is in front of the caret
        if down {
            shared.disarm_undo();
            shared.send(HookEvent::Key(KeyPress { kind: KeyKind::Other, time: now(), shortcut: false }));
        }
        return false;
    }
    let injected = info.flags.0 & LLKHF_INJECTED.0 != 0;
    if injected && info.flags.0 & 0x20 != 0 && keys::is_modifier(vk) {
        return false; // the doubled Alt some systems inject
    }

    if !down {
        let was_mod = ctx.mods.update(vk, scan, false);
        if was_mod && let Ok(mut m) = shared.mods.lock() {
            *m = ctx.mods;
        }
        if ctx.fallback_vk == Some(vk) {
            ctx.fallback_vk = None;
        }
        if ctx.captured_vk == Some(vk) {
            ctx.captured_vk = None;
            return true;
        }
        if ctx.suppressed_vk == Some(vk) {
            ctx.suppressed_vk = None;
            return true;
        }
        return false;
    }

    if ctx.mods.update(vk, scan, true) {
        if let Ok(mut m) = shared.mods.lock() {
            *m = ctx.mods;
        }
        if shared.capturing() {
            shared.send(HookEvent::Capture(Capture::Modifiers(mod_names(&ctx.mods))));
        }
        return false;
    }

    // a modifier released where the hook could not see it (the lock screen) is let go now
    if ctx.mods.any() && !shared.typing.load(Ordering::Relaxed) {
        let real = ctx.mods.released(ctx.is_down);
        if real != ctx.mods {
            ctx.mods = real;
            if let Ok(mut m) = shared.mods.lock() {
                *m = real;
            }
        }
    }

    if shared.capturing() {
        let layout = keys::foreground_layout();
        if let Some(name) = keys::record_name(vk, scan, layout) {
            let mut parts: Vec<String> = mod_names(&ctx.mods).into_iter().map(String::from).collect();
            parts.push(name);
            // one recording = one shortcut: the next key goes to the programs again
            shared.capture.store(false, Ordering::Relaxed);
            shared.send(HookEvent::Capture(Capture::Done(parts.join("+"))));
            ctx.captured_vk = Some(vk);
            return true;
        }
        return false;
    }

    let flags = mod_flags(&ctx.mods);
    if let Ok(list) = shared.fallbacks.try_read()
        && let Some(f) = list.iter().find(|f| f.vk == vk && f.mods == flags)
    {
        // one press fires once, however long it is held
        if ctx.fallback_vk != Some(vk) {
            ctx.fallback_vk = Some(vk);
            shared.send(HookEvent::Fallback(f.id));
        }
        if f.suppress {
            ctx.suppressed_vk = Some(vk);
            return true;
        }
    }

    if vk == keys::VK_BACK
        && !ctx.mods.shortcut()
        && shared.take_undo(crate::foreground::foreground(), (now() * 1000.0) as u64)
    {
        ctx.suppressed_vk = Some(vk);
        shared.send(HookEvent::TakenBackspace(now()));
        return true;
    }
    // any other key: the expansion stays
    shared.disarm_undo();
    if ctx.suppressed_vk == Some(vk) {
        ctx.suppressed_vk = None; // a held key repeats: the program got this press, so it gets the release too
    }

    let kind = match vk {
        keys::VK_SPACE | keys::VK_BACK | keys::VK_RETURN | keys::VK_TAB => keys::classify(vk, None),
        _ if keys::is_lock(vk) => return false,
        _ => {
            let layout = keys::foreground_layout();
            let (caps, numlock) = keys::toggles();
            match keys::key_text(vk, scan, &ctx.mods, caps, numlock, layout) {
                Some(text) => KeyKind::Text(text),
                None if keys::is_dead_key(vk, scan, &ctx.mods, caps, layout) => return false,
                None => KeyKind::Other,
            }
        }
    };
    shared.send(HookEvent::Key(KeyPress { kind, time: now(), shortcut: ctx.mods.shortcut() }));
    false
}

unsafe extern "system" fn hook_proc(code: i32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    if code == HC_ACTION as i32 {
        // SAFETY: for WH_KEYBOARD_LL with HC_ACTION, lParam points at a KBDLLHOOKSTRUCT.
        let info = unsafe { &*(lparam.0 as *const KBDLLHOOKSTRUCT) };
        let down = wparam.0 as u32 == WM_KEYDOWN || wparam.0 as u32 == WM_SYSKEYDOWN;
        let swallow = CTX.with(|c| match c.try_borrow_mut() {
            Ok(mut guard) => match guard.as_mut() {
                Some(ctx) => std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| handle(ctx, info, down)))
                    .unwrap_or(false),
                None => false,
            },
            Err(_) => false,
        });
        if swallow {
            return LRESULT(1);
        }
    }
    // SAFETY: passing the event on is always valid.
    unsafe { CallNextHookEx(None, code, wparam, lparam) }
}

/// Installed only while an undo is armed (at most a few seconds after an expansion): a button press ends it.
unsafe extern "system" fn mouse_proc(code: i32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    if code == HC_ACTION as i32
        && matches!(wparam.0 as u32, WM_LBUTTONDOWN | WM_RBUTTONDOWN | WM_MBUTTONDOWN | WM_XBUTTONDOWN)
    {
        CTX.with(|c| {
            if let Ok(guard) = c.try_borrow()
                && let Some(ctx) = guard.as_ref()
                && ctx.shared.undo_armed()
            {
                ctx.shared.disarm_undo();
                ctx.shared.send(HookEvent::Click);
            }
        });
    }
    // SAFETY: passing the event on is always valid.
    unsafe { CallNextHookEx(None, code, wparam, lparam) }
}

/// The mouse hook of an armed undo and its timer, on the hook thread.
#[derive(Default)]
struct ClickWatch {
    hook: Option<HHOOK>,
    timer: usize,
}

impl ClickWatch {
    fn start(&mut self) {
        // SAFETY: a low-level hook and a thread timer of this thread; both end in `stop`.
        unsafe {
            if self.hook.is_none() {
                let module = GetModuleHandleW(None).ok();
                self.hook = SetWindowsHookExW(WH_MOUSE_LL, Some(mouse_proc), module.map(Into::into), 0).ok();
            }
            if self.timer == 0 {
                self.timer = SetTimer(None, 0, CLICK_WATCH_TICK_MS, None);
            }
        }
    }

    fn stop(&mut self) {
        // SAFETY: ends what `start` made.
        unsafe {
            if let Some(h) = self.hook.take() {
                let _ = UnhookWindowsHookEx(h);
            }
            if self.timer != 0 {
                let _ = KillTimer(None, self.timer);
                self.timer = 0;
            }
        }
    }
}

/// A running hook thread. Dropping it (or `retire`) removes the hook and ends the thread.
pub struct Hook {
    thread_id: u32,
    join: Option<JoinHandle<()>>,
    pub shared: Arc<Shared>,
}

impl Hook {
    /// Installs the hook on a new thread. Fails when Windows refuses the hook.
    pub fn install(shared: Arc<Shared>) -> Result<Hook, String> {
        let _ = now();
        let (tx, rx) = channel::<Result<u32, String>>();
        let thread_shared = shared.clone();
        let join = std::thread::Builder::new()
            .name("FlexiKey-hook".into())
            .spawn(move || {
                crate::first_of_all();
                // a hook installed while a key is held (it is renewed every few minutes) knows about it
                let mods = Mods::current(keys::is_down);
                if let Ok(mut m) = thread_shared.mods.lock() {
                    *m = mods;
                }
                let shared = thread_shared.clone();
                CTX.with(|c| *c.borrow_mut() = Some(Ctx::new(thread_shared, mods, keys::is_down)));
                // SAFETY: standard hook installation; the hook is removed on this thread before it ends.
                let module = unsafe { GetModuleHandleW(None) }.ok();
                let hook = unsafe { SetWindowsHookExW(WH_KEYBOARD_LL, Some(hook_proc), module.map(Into::into), 0) };
                let hook = match hook {
                    Ok(h) => h,
                    Err(e) => {
                        let _ = tx.send(Err(e.to_string()));
                        return;
                    }
                };
                let id = unsafe { GetCurrentThreadId() };
                shared.hook_thread.store(id, Ordering::Relaxed);
                let _ = tx.send(Ok(id));
                let mut clicks = ClickWatch::default();
                if shared.undo_armed() {
                    clicks.start();
                }
                let mut msg = MSG::default();
                // SAFETY: a plain message loop for this thread.
                unsafe {
                    while GetMessageW(&mut msg, None, 0, 0).as_bool() {
                        if msg.hwnd.0.is_null() && msg.message == WM_WATCH_CLICKS {
                            clicks.start();
                            continue;
                        }
                        if msg.hwnd.0.is_null() && msg.message == WM_TIMER && msg.wParam.0 == clicks.timer {
                            if !shared.undo_armed() {
                                clicks.stop();
                            }
                            continue;
                        }
                        let _ = TranslateMessage(&msg);
                        DispatchMessageW(&msg);
                    }
                    let _ = UnhookWindowsHookEx(hook);
                }
                clicks.stop();
                let _ = shared.hook_thread.compare_exchange(id, 0, Ordering::Relaxed, Ordering::Relaxed);
                CTX.with(|c| *c.borrow_mut() = None);
            })
            .map_err(|e| e.to_string())?;
        match rx.recv() {
            Ok(Ok(thread_id)) => Ok(Hook { thread_id, join: Some(join), shared }),
            Ok(Err(e)) => Err(e),
            Err(_) => Err("hook thread ended".into()),
        }
    }

    /// Removes the hook and ends its thread (waits at most a moment; a stuck thread is left behind).
    pub fn retire(&mut self) {
        if let Some(join) = self.join.take() {
            // SAFETY: posting WM_QUIT to our own hook thread.
            unsafe {
                let _ = PostThreadMessageW(self.thread_id, WM_QUIT, WPARAM(0), LPARAM(0));
            }
            let deadline = Instant::now() + std::time::Duration::from_millis(500);
            while !join.is_finished() && Instant::now() < deadline {
                std::thread::sleep(std::time::Duration::from_millis(10));
            }
            if join.is_finished() {
                let _ = join.join();
            }
        }
    }
}

impl Drop for Hook {
    fn drop(&mut self) {
        self.retire();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    /// The undo takes exactly one Backspace, only in its window and only in time; disarming wins.
    #[test]
    fn an_armed_undo_takes_one_backspace_in_its_window_in_time() {
        let shared = Shared::with_sink(|_| {});
        let at = (now() * 1000.0) as u64;
        assert!(!shared.take_undo(7, at), "nothing armed");
        shared.arm_undo(7, 5000);
        assert!(!shared.take_undo(8, at), "another window");
        assert!(!shared.take_undo(7, at), "the miss above disarmed it");
        shared.arm_undo(7, 5000);
        assert!(shared.take_undo(7, at));
        assert!(!shared.take_undo(7, at), "only once");
        shared.arm_undo(7, 5000);
        assert!(!shared.take_undo(7, at + 60_000), "too late");
        shared.arm_undo(7, 5000);
        shared.disarm_undo();
        assert!(!shared.take_undo(7, at));
    }

    fn event(vk: u16) -> KBDLLHOOKSTRUCT {
        KBDLLHOOKSTRUCT { vkCode: vk as u32, ..Default::default() }
    }

    fn ctx(is_down: fn(u16) -> bool) -> (Ctx, std::sync::mpsc::Receiver<HookEvent>) {
        let (tx, rx) = channel();
        (Ctx::new(Shared::new(tx), Mods::default(), is_down), rx)
    }

    fn keys_of(rx: &std::sync::mpsc::Receiver<HookEvent>) -> Vec<bool> {
        rx.try_iter().filter_map(|e| if let HookEvent::Key(k) = e { Some(k.shortcut) } else { None }).collect()
    }

    /// Win+L: Win goes down, the lock screen takes the key-up. The first key after unlocking is typing again.
    #[test]
    fn a_modifier_released_on_the_lock_screen_is_let_go() {
        let (mut c, rx) = ctx(|_| false);
        handle(&mut c, &event(keys::VK_LWIN), true);
        assert!(c.mods.win());
        handle(&mut c, &event(0x4D), true);
        assert_eq!(keys_of(&rx), [false], "not a shortcut");
        assert!(!c.shared.physical_mods().any());
        // really held: a shortcut
        let (mut c, rx) = ctx(|_| true);
        handle(&mut c, &event(keys::VK_LWIN), true);
        handle(&mut c, &event(0x4D), true);
        assert_eq!(keys_of(&rx), [true]);
        // FlexiKey lifted the keys itself while typing: the fingers still hold them
        let (mut c, rx) = ctx(|_| false);
        handle(&mut c, &event(keys::VK_LCONTROL), true);
        c.shared.typing.store(true, Ordering::Relaxed);
        handle(&mut c, &event(0x4D), true);
        assert_eq!(keys_of(&rx), [true]);
        assert!(c.shared.physical_mods().ctrl());
    }

    /// A hotkey caught by the hook fires once per press; its auto-repeat is still swallowed for a lock key.
    #[test]
    fn a_held_fallback_hotkey_fires_once() {
        let (mut c, rx) = ctx(|_| true);
        *c.shared.fallbacks.write().unwrap() = vec![Fallback { id: 3, mods: 0, vk: keys::VK_CAPITAL, suppress: true }];
        for _ in 0..5 {
            assert!(handle(&mut c, &event(keys::VK_CAPITAL), true), "swallowed");
        }
        assert!(handle(&mut c, &event(keys::VK_CAPITAL), false), "and its release");
        handle(&mut c, &event(keys::VK_CAPITAL), true);
        let fired = rx.try_iter().filter(|e| matches!(e, HookEvent::Fallback(3))).count();
        assert_eq!(fired, 2, "two presses");
    }

    /// A click while an undo is armed ends it (the caret may be elsewhere); other mouse events change nothing.
    #[test]
    fn a_click_ends_an_armed_undo() {
        let (c, rx) = ctx(|_| true);
        let shared = c.shared.clone();
        CTX.with(|slot| *slot.borrow_mut() = Some(c));
        const WM_MOUSEMOVE: u32 = 0x200;
        // SAFETY: the procedure reads only the message number.
        let mouse = |m: u32| unsafe { mouse_proc(HC_ACTION as i32, WPARAM(m as usize), LPARAM(0)) };
        mouse(WM_LBUTTONDOWN);
        assert_eq!(rx.try_iter().count(), 0, "nothing armed: nothing to say");
        shared.arm_undo(7, 5000);
        mouse(WM_MOUSEMOVE);
        assert!(shared.undo_armed(), "moving the mouse keeps it");
        mouse(WM_RBUTTONDOWN);
        assert!(!shared.undo_armed());
        assert_eq!(rx.try_iter().collect::<Vec<_>>(), [HookEvent::Click]);
        CTX.with(|slot| *slot.borrow_mut() = None);
    }

    /// Text another program inserts ends the word and the undo.
    #[test]
    fn a_unicode_packet_forgets_the_word_and_the_undo() {
        let (mut c, rx) = ctx(|_| true);
        c.shared.arm_undo(7, 5000);
        assert!(!handle(&mut c, &event(VK_PACKET), true));
        assert!(!c.shared.undo_armed());
        assert!(rx.try_iter().any(|e| matches!(e, HookEvent::Key(k) if k.kind == KeyKind::Other)));
    }

    /// A recording can never outlive its limit: a window that died while recording leaves the keyboard working.
    #[test]
    fn a_capture_ends_by_itself_after_its_limit() {
        let shared = Shared::with_sink(|_| {});
        assert!(!shared.capturing());
        shared.start_capture(true);
        assert!(shared.capturing());
        let since = shared.capture_since_ms.load(Ordering::Relaxed);
        assert!(shared.capturing_at(since + CAPTURE_LIMIT_MS), "still on at the limit");
        assert!(!shared.capturing_at(since + CAPTURE_LIMIT_MS + 1), "over the limit");
        assert!(!shared.capture.load(Ordering::Relaxed), "the expired capture is switched off");
        shared.start_capture(true);
        assert!(shared.capturing());
        shared.start_capture(false);
        assert!(!shared.capturing());
    }

    /// SendInput reaches only the input desktop of an active session: a disconnected or locked session has none
    /// (OpenInputDesktop is denied), so a test that types is skipped there instead of failing.
    fn input_desktop() -> bool {
        use windows::Win32::System::StationsAndDesktops::{CloseDesktop, DESKTOP_CONTROL_FLAGS, DESKTOP_READOBJECTS, OpenInputDesktop};
        // SAFETY: plain query; a desktop handle that opened is closed again.
        match unsafe { OpenInputDesktop(DESKTOP_CONTROL_FLAGS(0), false, DESKTOP_READOBJECTS) } {
            Ok(h) => {
                let _ = unsafe { CloseDesktop(h) };
                true
            }
            Err(_) => false,
        }
    }

    /// Installs a real hook and sees FlexiKey's own probe (the watchdog's health check) but not tagged typing.
    #[test]
    fn real_hook_sees_probes_and_skips_own_typing() {
        if !input_desktop() {
            eprintln!("skipped: this session has no input desktop (disconnected or locked)");
            return;
        }
        let (tx, rx) = channel();
        let shared = Shared::new(tx);
        let mut hook = Hook::install(shared.clone()).expect("hook");
        std::thread::sleep(Duration::from_millis(50));
        crate::inject::probe().unwrap();
        let deadline = Instant::now() + Duration::from_secs(2);
        while shared.probes_seen.load(Ordering::Relaxed) == 0 && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(10));
        }
        assert_eq!(shared.probes_seen.load(Ordering::Relaxed), 1);
        // a tagged key (0x88: an unassigned virtual key, nothing reacts to it) is not forwarded
        crate::inject::Plan::new().tap(0x88, 2).send().unwrap();
        std::thread::sleep(Duration::from_millis(150));
        let others = rx.try_iter().filter(|e| matches!(e, HookEvent::Key(k) if k.kind == KeyKind::Other)).count();
        assert_eq!(others, 0);
        hook.retire();
        assert!(hook.join.is_none());
    }
}
