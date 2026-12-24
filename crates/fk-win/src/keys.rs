//! Key events → what they mean for the word tracker, with the keyboard layout of the foreground window (Turkish Q and
//! US typed into the same session give the right characters). `ToUnicodeEx` gets flag 0x4, so dead keys (^ ´ ¨) are
//! not consumed.

use fk_core::tracker::KeyKind;
use windows::Win32::UI::Input::KeyboardAndMouse::{GetAsyncKeyState, GetKeyState, GetKeyboardLayout, HKL, ToUnicodeEx};
use windows::Win32::UI::WindowsAndMessaging::{GetForegroundWindow, GetWindowThreadProcessId};

pub const VK_BACK: u16 = 0x08;
pub const VK_TAB: u16 = 0x09;
pub const VK_RETURN: u16 = 0x0D;
pub const VK_SHIFT: u16 = 0x10;
pub const VK_CONTROL: u16 = 0x11;
pub const VK_MENU: u16 = 0x12;
pub const VK_CAPITAL: u16 = 0x14;
pub const VK_SPACE: u16 = 0x20;
pub const VK_LEFT: u16 = 0x25;
pub const VK_LWIN: u16 = 0x5B;
pub const VK_RWIN: u16 = 0x5C;
pub const VK_NUMLOCK: u16 = 0x90;
pub const VK_SCROLL: u16 = 0x91;
pub const VK_LSHIFT: u16 = 0xA0;
pub const VK_RSHIFT: u16 = 0xA1;
pub const VK_LCONTROL: u16 = 0xA2;
pub const VK_RCONTROL: u16 = 0xA3;
pub const VK_LMENU: u16 = 0xA4;
pub const VK_RMENU: u16 = 0xA5;
pub const VK_PACKET: u16 = 0xE7;
/// VK_NONAME: the watchdog's probe key (no program reacts to it).
pub const VK_PROBE: u16 = 0xFC;

/// Modifier keys held down, as the hook saw them (physical presses only).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Mods {
    pub lshift: bool,
    pub rshift: bool,
    pub lctrl: bool,
    pub rctrl: bool,
    pub lalt: bool,
    pub ralt: bool,
    pub lwin: bool,
    pub rwin: bool,
    /// The fake left-Ctrl Windows sends with AltGr (scan 0x21D) is down.
    pub altgr_ctrl: bool,
}

impl Mods {
    pub fn shift(&self) -> bool {
        self.lshift || self.rshift
    }

    /// AltGr = right Alt (+ its fake left Ctrl), without left Alt, right Ctrl or Win.
    pub fn altgr(&self) -> bool {
        self.ralt && !self.lalt && !self.rctrl && !self.win()
    }

    pub fn ctrl(&self) -> bool {
        (self.lctrl && !self.altgr_ctrl) || self.rctrl
    }

    pub fn alt(&self) -> bool {
        self.lalt || (self.ralt && !self.altgr())
    }

    pub fn win(&self) -> bool {
        self.lwin || self.rwin
    }

    /// Ctrl, Alt or Win held (AltGr typing does not count).
    pub fn shortcut(&self) -> bool {
        if self.altgr() {
            // AltGr itself is typing; a real Ctrl/Alt/Win on top of it is not
            return (self.lctrl && !self.altgr_ctrl) || self.lalt || self.rctrl || self.win();
        }
        self.ctrl() || self.alt() || self.win()
    }

    pub fn any(&self) -> bool {
        self.shift() || self.lctrl || self.rctrl || self.lalt || self.ralt || self.win()
    }

    /// Updates the state from a key event. Returns true when the key was a modifier.
    pub fn update(&mut self, vk: u16, scan: u16, down: bool) -> bool {
        match vk {
            VK_LSHIFT => self.lshift = down,
            VK_RSHIFT => self.rshift = down,
            VK_SHIFT => {
                // generic shift: scan 0x36 is the right one
                if scan == 0x36 {
                    self.rshift = down
                } else {
                    self.lshift = down
                }
            }
            VK_LCONTROL | VK_CONTROL => {
                if scan == 0x21D {
                    self.altgr_ctrl = down;
                }
                self.lctrl = down;
                if !down {
                    self.altgr_ctrl = false;
                }
            }
            VK_RCONTROL => self.rctrl = down,
            VK_LMENU | VK_MENU => self.lalt = down,
            VK_RMENU => self.ralt = down,
            VK_LWIN => self.lwin = down,
            VK_RWIN => self.rwin = down,
            _ => return false,
        }
        true
    }

    /// The modifiers Windows says are down right now (a hook installed while a key is held starts from these).
    pub fn current(is_down: impl Fn(u16) -> bool) -> Mods {
        let mut m = Mods {
            lshift: is_down(VK_LSHIFT),
            rshift: is_down(VK_RSHIFT),
            lctrl: is_down(VK_LCONTROL),
            rctrl: is_down(VK_RCONTROL),
            lalt: is_down(VK_LMENU),
            ralt: is_down(VK_RMENU),
            lwin: is_down(VK_LWIN),
            rwin: is_down(VK_RWIN),
            altgr_ctrl: false,
        };
        m.altgr_ctrl = m.ralt && m.lctrl;
        m
    }

    /// Lets go of the modifiers Windows says are up. The hook never sees a key released on the lock screen (Win+L)
    /// or the Ctrl+Alt+Del screen: without this the key would count as held until it is pressed again, and every
    /// word typed after unlocking would look like a shortcut.
    pub fn released(mut self, is_down: impl Fn(u16) -> bool) -> Mods {
        for (on, vk) in [
            (&mut self.lshift, VK_LSHIFT),
            (&mut self.rshift, VK_RSHIFT),
            (&mut self.lctrl, VK_LCONTROL),
            (&mut self.rctrl, VK_RCONTROL),
            (&mut self.lalt, VK_LMENU),
            (&mut self.ralt, VK_RMENU),
            (&mut self.lwin, VK_LWIN),
            (&mut self.rwin, VK_RWIN),
        ] {
            *on = *on && is_down(vk);
        }
        self.altgr_ctrl &= self.lctrl;
        self
    }

    /// Modifier VKs to release before typing (and press again afterwards when still held).
    pub fn held_vks(&self) -> Vec<u16> {
        let mut out = Vec::new();
        for (on, vk) in [
            (self.lshift, VK_LSHIFT),
            (self.rshift, VK_RSHIFT),
            (self.lctrl && !self.altgr_ctrl, VK_LCONTROL),
            (self.rctrl, VK_RCONTROL),
            (self.lalt, VK_LMENU),
            (self.ralt, VK_RMENU),
            (self.lwin, VK_LWIN),
            (self.rwin, VK_RWIN),
        ] {
            if on {
                out.push(vk);
            }
        }
        out
    }
}

/// Windows says this key is down right now.
pub fn is_down(vk: u16) -> bool {
    // SAFETY: plain Win32 query.
    unsafe { GetAsyncKeyState(vk as i32) < 0 }
}

pub fn is_modifier(vk: u16) -> bool {
    matches!(vk, VK_SHIFT | VK_CONTROL | VK_MENU | VK_LWIN | VK_RWIN | 0xA0..=0xA5)
}

pub fn is_lock(vk: u16) -> bool {
    matches!(vk, VK_CAPITAL | VK_NUMLOCK | VK_SCROLL)
}

/// The keyboard layout of the foreground window (or this thread's).
pub fn foreground_layout() -> HKL {
    // SAFETY: plain Win32 queries.
    unsafe {
        let hwnd = GetForegroundWindow();
        let thread = if hwnd.0.is_null() { 0 } else { GetWindowThreadProcessId(hwnd, None) };
        GetKeyboardLayout(thread)
    }
}

/// Caps Lock / Num Lock toggles (GetKeyState's toggle bit is reliable in the hook thread; 1.x read it the same way).
pub fn toggles() -> (bool, bool) {
    // SAFETY: plain Win32 queries.
    unsafe { (GetKeyState(VK_CAPITAL as i32) & 1 != 0, GetKeyState(VK_NUMLOCK as i32) & 1 != 0) }
}

/// What a key produces under `layout` with the given state: Some(text) for characters, None for no character (or a
/// dead key, which only changes the next key).
pub fn key_text(vk: u16, scan: u16, mods: &Mods, caps: bool, numlock: bool, layout: HKL) -> Option<String> {
    let mut state = [0u8; 256];
    if mods.shift() {
        state[VK_SHIFT as usize] = 0x80;
    }
    if mods.altgr() {
        state[VK_CONTROL as usize] = 0x80;
        state[VK_MENU as usize] = 0x80;
    }
    if caps {
        state[VK_CAPITAL as usize] = 0x01;
    }
    if numlock {
        state[VK_NUMLOCK as usize] = 0x01;
    }
    let mut buf = [0u16; 16];
    // SAFETY: buffers live for the call; flag 0x4 keeps the kernel's dead-key state untouched.
    let n = unsafe { ToUnicodeEx(vk as u32, scan as u32, &state, &mut buf, 0x4, Some(layout)) };
    if n <= 0 {
        return None;
    }
    let text = String::from_utf16_lossy(&buf[..n as usize]);
    if text.chars().all(|c| c.is_control()) { None } else { Some(text) }
}

/// The tracker's meaning of a key-down (`text` is what `key_text` gave).
pub fn classify(vk: u16, text: Option<String>) -> KeyKind {
    match vk {
        VK_SPACE => KeyKind::Space,
        VK_BACK => KeyKind::Backspace,
        VK_RETURN | VK_TAB => KeyKind::Boundary,
        _ if is_modifier(vk) || is_lock(vk) => KeyKind::Ignore,
        _ => match text {
            Some(t) => KeyKind::Text(t),
            None => KeyKind::Other,
        },
    }
}

/// A dead key (^ ´ ¨ on some layouts) has no text of its own and must not end the word.
pub fn is_dead_key(vk: u16, scan: u16, mods: &Mods, caps: bool, layout: HKL) -> bool {
    let mut state = [0u8; 256];
    if mods.shift() {
        state[VK_SHIFT as usize] = 0x80;
    }
    if mods.altgr() {
        state[VK_CONTROL as usize] = 0x80;
        state[VK_MENU as usize] = 0x80;
    }
    if caps {
        state[VK_CAPITAL as usize] = 0x01;
    }
    let mut buf = [0u16; 16];
    // SAFETY: as in key_text.
    let n = unsafe { ToUnicodeEx(vk as u32, scan as u32, &state, &mut buf, 0x4, Some(layout)) };
    n < 0
}

/// The name a recorded shortcut stores for a key: named keys from the table, characters from the layout without
/// modifiers (Turkish Q: "ö", "ç", "."), lowercase.
pub fn record_name(vk: u16, scan: u16, layout: HKL) -> Option<String> {
    if let Some(name) = fk_core::shortcut::name_for_vk(vk) {
        return Some(name);
    }
    let text = key_text(vk, scan, &Mods::default(), false, true, layout)?;
    let text = text.trim().to_lowercase();
    (text.chars().count() == 1).then_some(text)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn altgr_is_typing_not_a_shortcut() {
        let mut m = Mods::default();
        m.update(VK_LCONTROL, 0x21D, true); // fake ctrl of AltGr
        m.update(VK_RMENU, 0x38, true);
        assert!(m.altgr());
        assert!(!m.shortcut());
        assert!(!m.ctrl());
        assert!(m.held_vks() == vec![VK_RMENU]);
        m.update(VK_LMENU, 0x38, true);
        assert!(!m.altgr());
        assert!(m.shortcut());
    }

    #[test]
    fn ctrl_alt_win_are_shortcuts_shift_is_not() {
        let mut m = Mods::default();
        m.update(VK_LSHIFT, 0x2A, true);
        assert!(!m.shortcut());
        assert!(m.shift());
        m.update(VK_LCONTROL, 0x1D, true);
        assert!(m.shortcut());
        m.update(VK_LCONTROL, 0x1D, false);
        m.update(VK_RWIN, 0x5C, true);
        assert!(m.shortcut());
        assert_eq!(m.held_vks(), vec![VK_LSHIFT, VK_RWIN]);
    }

    #[test]
    fn classification() {
        assert_eq!(classify(VK_SPACE, Some(" ".into())), KeyKind::Space);
        assert_eq!(classify(VK_RETURN, Some("\r".into())), KeyKind::Boundary);
        assert_eq!(classify(VK_LSHIFT, None), KeyKind::Ignore);
        assert_eq!(classify(VK_CAPITAL, None), KeyKind::Ignore);
        assert_eq!(classify(0x24, None), KeyKind::Other); // Home
        assert_eq!(classify(0x41, Some("a".into())), KeyKind::Text("a".into()));
    }

    #[test]
    fn real_layouts_turkish_q_and_us() {
        use windows::Win32::UI::Input::KeyboardAndMouse::{KLF_NOTELLSHELL, LoadKeyboardLayoutW};
        use windows::core::w;
        // SAFETY: loading a layout handle; KLF_NOTELLSHELL keeps the user's language bar unchanged.
        let tr = unsafe { LoadKeyboardLayoutW(w!("0000041F"), KLF_NOTELLSHELL) };
        let us = unsafe { LoadKeyboardLayoutW(w!("00000409"), KLF_NOTELLSHELL) };
        let (Ok(tr), Ok(us)) = (tr, us) else { return };
        let none = Mods::default();
        let mut shift = Mods::default();
        shift.update(VK_LSHIFT, 0x2A, true);
        let mut altgr = Mods::default();
        altgr.update(VK_LCONTROL, 0x21D, true);
        altgr.update(VK_RMENU, 0x38, true);
        // VK_OEM_7 (0xDE, scan 0x28) is "i" on Turkish Q and "'" on US
        assert_eq!(key_text(0xDE, 0x28, &none, false, true, tr).as_deref(), Some("i"));
        assert_eq!(key_text(0xDE, 0x28, &shift, false, true, tr).as_deref(), Some("İ"));
        assert_eq!(key_text(0xDE, 0x28, &none, false, true, us).as_deref(), Some("'"));
        assert_eq!(key_text(0x49, 0x17, &none, false, true, tr).as_deref(), Some("ı"));
        assert_eq!(key_text(0x49, 0x17, &none, true, true, tr).as_deref(), Some("I"));
        assert_eq!(key_text(0x51, 0x10, &altgr, false, true, tr).as_deref(), Some("@"));
        assert_eq!(key_text(0x24, 0x47, &none, false, true, tr), None); // Home
        assert_eq!(key_text(0x65, 0x4C, &none, false, true, us).as_deref(), Some("5")); // numpad 5
        assert_eq!(record_name(0x4D, 0x32, tr).as_deref(), Some("m"));
        assert_eq!(record_name(0xBF, 0x34, tr).as_deref(), Some("ö")); // Turkish Q: VK_OEM_2 is "ö"
        assert_eq!(record_name(0x70, 0x3B, tr).as_deref(), Some("f1"));
    }
}
