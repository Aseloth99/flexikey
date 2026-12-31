//! Global hotkeys with RegisterHotKey on a thread of their own (a message-only window receives WM_HOTKEY).
//! Registration calls are sent to that thread, because Windows ties a hotkey to the thread that registered it.

use std::sync::mpsc::{Receiver, Sender, channel};
use std::thread::JoinHandle;

use windows::Win32::Foundation::{LPARAM, WPARAM};
use windows::Win32::System::Threading::GetCurrentThreadId;
use windows::Win32::UI::Input::KeyboardAndMouse::{
    HOT_KEY_MODIFIERS, MOD_NOREPEAT, RegisterHotKey, UnregisterHotKey,
};
use windows::Win32::UI::WindowsAndMessaging::{
    DispatchMessageW, GetMessageW, MSG, PeekMessageW, PM_NOREMOVE, PostThreadMessageW, TranslateMessage, WM_APP,
    WM_HOTKEY, WM_QUIT,
};

const WM_COMMANDS: u32 = WM_APP + 1;

enum Cmd {
    Register { id: i32, mods: u32, vk: u32, reply: Sender<bool> },
    Unregister { id: i32 },
}

/// The hotkey thread. Hotkeys are registered on its message queue (no window needed: `hwnd = NULL`).
pub struct Hotkeys {
    thread_id: u32,
    commands: Sender<Cmd>,
    join: Option<JoinHandle<()>>,
}

impl Hotkeys {
    /// Starts the thread; each WM_HOTKEY calls `fired` with its id (on the hotkey thread).
    pub fn start(fired: impl Fn(u32) + Send + 'static) -> Result<Hotkeys, String> {
        let (cmd_tx, cmd_rx): (Sender<Cmd>, Receiver<Cmd>) = channel();
        let (ready_tx, ready_rx) = channel();
        let join = std::thread::Builder::new()
            .name("FlexiKey-hotkeys".into())
            .spawn(move || {
                crate::go_ahead();
                let mut msg = MSG::default();
                // SAFETY: creates this thread's message queue before anyone posts to it.
                unsafe {
                    let _ = PeekMessageW(&mut msg, None, 0, 0, PM_NOREMOVE);
                    let _ = ready_tx.send(GetCurrentThreadId());
                }
                let mut registered: Vec<i32> = Vec::new();
                // SAFETY: a plain message loop; hotkeys are registered and removed on this thread.
                unsafe {
                    while GetMessageW(&mut msg, None, 0, 0).as_bool() {
                        match msg.message {
                            WM_HOTKEY => {
                                fired(msg.wParam.0 as u32);
                            }
                            WM_COMMANDS => {
                                while let Ok(cmd) = cmd_rx.try_recv() {
                                    match cmd {
                                        Cmd::Register { id, mods, vk, reply } => {
                                            let _ = UnregisterHotKey(None, id);
                                            let with = HOT_KEY_MODIFIERS(mods | MOD_NOREPEAT.0);
                                            let ok = RegisterHotKey(None, id, with, vk).is_ok()
                                                || RegisterHotKey(None, id, HOT_KEY_MODIFIERS(mods), vk).is_ok();
                                            if ok && !registered.contains(&id) {
                                                registered.push(id);
                                            }
                                            let _ = reply.send(ok);
                                        }
                                        Cmd::Unregister { id } => {
                                            let _ = UnregisterHotKey(None, id);
                                            registered.retain(|r| *r != id);
                                        }
                                    }
                                }
                            }
                            _ => {
                                let _ = TranslateMessage(&msg);
                                DispatchMessageW(&msg);
                            }
                        }
                    }
                    for id in registered {
                        let _ = UnregisterHotKey(None, id);
                    }
                }
            })
            .map_err(|e| e.to_string())?;
        let thread_id = ready_rx.recv().map_err(|_| "hotkey thread ended".to_string())?;
        Ok(Hotkeys { thread_id, commands: cmd_tx, join: Some(join) })
    }

    fn wake(&self) {
        // SAFETY: posting to our own thread's queue.
        unsafe {
            let _ = PostThreadMessageW(self.thread_id, WM_COMMANDS, WPARAM(0), LPARAM(0));
        }
    }

    /// Registers (or re-registers) a hotkey. False: the keys are taken by another program or cannot be used.
    pub fn register(&self, id: u32, mods: u32, vk: u16) -> bool {
        let (reply, answer) = channel();
        if self.commands.send(Cmd::Register { id: id as i32, mods, vk: vk as u32, reply }).is_err() {
            return false;
        }
        self.wake();
        answer.recv_timeout(std::time::Duration::from_secs(2)).unwrap_or(false)
    }

    pub fn unregister(&self, id: u32) {
        if self.commands.send(Cmd::Unregister { id: id as i32 }).is_ok() {
            self.wake();
        }
    }
}

impl Drop for Hotkeys {
    fn drop(&mut self) {
        // SAFETY: ends our own thread's loop; it unregisters everything before it ends.
        unsafe {
            let _ = PostThreadMessageW(self.thread_id, WM_QUIT, WPARAM(0), LPARAM(0));
        }
        if let Some(j) = self.join.take() {
            let _ = j.join();
        }
    }
}


#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn registers_and_releases_an_unusual_hotkey() {
        let hk = Hotkeys::start(|_| {}).unwrap();
        // Ctrl+Alt+Shift+Win+F23: nobody uses it
        let mods = fk_core::shortcut::MOD_CONTROL
            | fk_core::shortcut::MOD_ALT
            | fk_core::shortcut::MOD_SHIFT
            | fk_core::shortcut::MOD_WIN;
        assert!(hk.register(7, mods, 0x86));
        // a second registration of the same keys from another thread's queue fails
        let other = Hotkeys::start(|_| {}).unwrap();
        assert!(!other.register(1, mods, 0x86));
        hk.unregister(7);
        std::thread::sleep(std::time::Duration::from_millis(50));
        assert!(other.register(1, mods, 0x86));
    }
}
