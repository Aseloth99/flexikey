//! Synthetic input with SendInput. Every event FlexiKey sends carries `TAG` in `dwExtraInfo`, so its own hook skips
//! it (typed text never re-triggers expansions). Text is sent as Unicode packets (layout-independent, like 1.x), except
//! line breaks (Enter) and backspaces (Backspace key).

use std::time::Duration;

use fk_core::shortcut::{self, Shortcut};
use windows::Win32::UI::Input::KeyboardAndMouse::{
    HKL, INPUT, INPUT_0, INPUT_KEYBOARD, KEYBD_EVENT_FLAGS, KEYBDINPUT, KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP,
    KEYEVENTF_UNICODE, MAPVK_VK_TO_VSC, MapVirtualKeyW, SendInput, VIRTUAL_KEY, VkKeyScanExW,
};

use crate::keys::{VK_BACK, VK_LEFT, VK_LSHIFT, VK_LWIN, VK_PROBE, VK_RETURN};

/// "FKEY": marks FlexiKey's own input.
pub const TAG: usize = 0x464B_4559;
/// The watchdog's probe (seen by the hook, not typed).
pub const PROBE_TAG: usize = 0x464B_5052;

/// Events per SendInput call; a target's message queue holds 10 000 messages, so long texts go in pieces.
const CHUNK: usize = 400;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum InjectError {
    /// Windows refused the input (the target runs elevated, or the secure desktop is up).
    Blocked,
}

fn is_extended(vk: u16) -> bool {
    matches!(vk, 0x21..=0x28 | 0x2C | 0x2D | 0x2E | 0x5B | 0x5C | 0x5D | 0x6F | 0x90 | 0xA3 | 0xA5)
}

fn key(vk: u16, up: bool, tag: usize) -> INPUT {
    // SAFETY: plain query.
    let scan = unsafe { MapVirtualKeyW(vk as u32, MAPVK_VK_TO_VSC) } as u16;
    let mut flags = KEYBD_EVENT_FLAGS(0);
    if is_extended(vk) {
        flags |= KEYEVENTF_EXTENDEDKEY;
    }
    if up {
        flags |= KEYEVENTF_KEYUP;
    }
    INPUT {
        r#type: INPUT_KEYBOARD,
        Anonymous: INPUT_0 {
            ki: KEYBDINPUT { wVk: VIRTUAL_KEY(vk), wScan: scan, dwFlags: flags, time: 0, dwExtraInfo: tag },
        },
    }
}

fn unit(code: u16, up: bool) -> INPUT {
    let mut flags = KEYEVENTF_UNICODE;
    if up {
        flags |= KEYEVENTF_KEYUP;
    }
    INPUT {
        r#type: INPUT_KEYBOARD,
        Anonymous: INPUT_0 {
            ki: KEYBDINPUT { wVk: VIRTUAL_KEY(0), wScan: code, dwFlags: flags, time: 0, dwExtraInfo: TAG },
        },
    }
}

/// A list of input events built step by step and sent in one go (no user key can fall in between).
#[derive(Default)]
pub struct Plan {
    inputs: Vec<INPUT>,
}

impl Plan {
    pub fn new() -> Plan {
        Plan::default()
    }

    pub fn len(&self) -> usize {
        self.inputs.len()
    }

    pub fn is_empty(&self) -> bool {
        self.inputs.is_empty()
    }

    pub fn tap(mut self, vk: u16, times: usize) -> Plan {
        for _ in 0..times {
            self.inputs.push(key(vk, false, TAG));
            self.inputs.push(key(vk, true, TAG));
        }
        self
    }

    pub fn down(mut self, vks: &[u16]) -> Plan {
        self.inputs.extend(vks.iter().map(|vk| key(*vk, false, TAG)));
        self
    }

    pub fn up(mut self, vks: &[u16]) -> Plan {
        self.inputs.extend(vks.iter().rev().map(|vk| key(*vk, true, TAG)));
        self
    }

    pub fn backspaces(self, n: usize) -> Plan {
        self.tap(VK_BACK, n)
    }

    pub fn left(self, n: usize) -> Plan {
        self.tap(VK_LEFT, n)
    }

    /// Text as Unicode packets; `\n` presses Enter, `\r` is dropped, `\b` presses Backspace.
    pub fn text(mut self, text: &str) -> Plan {
        let mut buf = [0u16; 2];
        for c in text.chars() {
            match c {
                '\r' => {}
                '\n' => self = self.tap(VK_RETURN, 1),
                '\u{8}' => self = self.tap(VK_BACK, 1),
                _ => {
                    let units = c.encode_utf16(&mut buf);
                    for u in units.iter() {
                        self.inputs.push(unit(*u, false));
                    }
                    for u in units.iter() {
                        self.inputs.push(unit(*u, true));
                    }
                }
            }
        }
        self
    }

    /// Sends everything (in pieces for long plans, a short pause between them).
    pub fn send(self) -> Result<(), InjectError> {
        let total = self.inputs.len();
        for (i, chunk) in self.inputs.chunks(CHUNK).enumerate() {
            // SAFETY: the slice holds valid INPUT structures.
            let sent = unsafe { SendInput(chunk, size_of::<INPUT>() as i32) } as usize;
            if sent < chunk.len() {
                return Err(InjectError::Blocked);
            }
            if (i + 1) * CHUNK < total {
                std::thread::sleep(Duration::from_millis(8));
            }
        }
        Ok(())
    }
}

/// The virtual key (and the extra modifiers it needs) for a shortcut's main key under `layout`.
pub fn resolve_key(name: &str, layout: HKL) -> Option<(u16, Vec<u16>)> {
    if let Some(vk) = shortcut::special_vk(name) {
        // a layout character key (ö, ç, punctuation) may sit elsewhere: ask the layout first
        if !shortcut::is_layout_char(name) {
            return Some((vk, Vec::new()));
        }
    }
    let c = name.chars().next()?;
    if name.chars().count() != 1 {
        return None;
    }
    let mut units = [0u16; 2];
    if c.encode_utf16(&mut units).len() != 1 {
        return None;
    }
    // SAFETY: plain query.
    let code = unsafe { VkKeyScanExW(units[0], layout) };
    if code == -1 {
        return shortcut::special_vk(name).map(|vk| (vk, Vec::new()));
    }
    let vk = (code & 0xFF) as u16;
    let shift = (code >> 8) & 0xFF;
    let mut extra = Vec::new();
    if shift & 1 != 0 {
        extra.push(VK_LSHIFT);
    }
    Some((vk, extra))
}

pub fn modifier_vks(s: &Shortcut) -> Vec<u16> {
    let mut out = Vec::new();
    if s.has("ctrl") {
        out.push(0xA2);
    }
    if s.has("alt") {
        out.push(0xA4);
    }
    if s.has("shift") {
        out.push(VK_LSHIFT);
    }
    if s.has("win") {
        out.push(VK_LWIN);
    }
    out
}

/// Presses a shortcut like a person would: modifiers, the key (held 20 ms), release, modifiers up in reverse.
pub fn press_shortcut(text: &str, layout: HKL, times: usize) -> Result<(), InjectError> {
    let Ok(parsed) = shortcut::parse(text) else { return Ok(()) };
    let Some(name) = parsed.key.as_deref() else { return Ok(()) };
    let Some((vk, extra)) = resolve_key(name, layout) else { return Ok(()) };
    let mut mods = modifier_vks(&parsed);
    for e in extra {
        if !mods.contains(&e) {
            mods.push(e);
        }
    }
    for _ in 0..times.max(1) {
        Plan::new().down(&mods).down(&[vk]).send()?;
        std::thread::sleep(Duration::from_millis(20));
        Plan::new().up(&[vk]).send()?;
        std::thread::sleep(Duration::from_millis(20));
        Plan::new().up(&mods).send()?;
    }
    Ok(())
}

/// The watchdog's probe: one VK_NONAME press only the hook notices.
pub fn probe() -> Result<(), InjectError> {
    let inputs = [key(VK_PROBE, false, PROBE_TAG), key(VK_PROBE, true, PROBE_TAG)];
    // SAFETY: valid INPUT structures.
    let sent = unsafe { SendInput(&inputs, size_of::<INPUT>() as i32) };
    if sent == 2 { Ok(()) } else { Err(InjectError::Blocked) }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn plans_count_events() {
        let p = Plan::new().backspaces(3).text("a\nş😀").left(2);
        // 3 backspaces (6) + a (2) + Enter (2) + ş (2) + 😀 surrogate pair (4) + 2 lefts (4)
        assert_eq!(p.len(), 6 + 2 + 2 + 2 + 4 + 4);
        assert!(Plan::new().text("\r").is_empty());
    }

    #[test]
    fn shortcut_keys_resolve_per_layout() {
        use windows::Win32::UI::Input::KeyboardAndMouse::{KLF_NOTELLSHELL, LoadKeyboardLayoutW};
        use windows::core::w;
        let Ok(us) = (unsafe { LoadKeyboardLayoutW(w!("00000409"), KLF_NOTELLSHELL) }) else { return };
        let Ok(tr) = (unsafe { LoadKeyboardLayoutW(w!("0000041F"), KLF_NOTELLSHELL) }) else { return };
        assert_eq!(resolve_key("m", us), Some((0x4D, vec![])));
        assert_eq!(resolve_key("f5", us), Some((0x74, vec![])));
        assert_eq!(resolve_key("page up", us), Some((0x21, vec![])));
        assert_eq!(resolve_key(".", us), Some((0xBE, vec![])));
        assert_eq!(resolve_key("ö", tr), Some((0xBF, vec![])));
        assert_eq!(resolve_key("ö", us), None);
        let s = shortcut::parse("ctrl+shift+t").unwrap();
        assert_eq!(modifier_vks(&s), vec![0xA2, VK_LSHIFT]);
    }
}
