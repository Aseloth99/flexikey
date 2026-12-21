//! Shortcut strings: the portable stored form ("ctrl+shift+space"), aliases, display ("Ctrl + Shift + Space") and the
//! Windows virtual-key table for named keys. Stored values are never rewritten unless the user edits them, so older
//! spellings ("Ctrl+M", "ScrollLock", "windows+d") keep working.

pub const MODIFIER_ORDER: [&str; 4] = ["ctrl", "alt", "shift", "win"];

pub const MOD_ALT: u32 = 0x0001;
pub const MOD_CONTROL: u32 = 0x0002;
pub const MOD_SHIFT: u32 = 0x0004;
pub const MOD_WIN: u32 = 0x0008;

pub fn canonical_modifier(name: &str) -> Option<&'static str> {
    Some(match name.trim().to_lowercase().as_str() {
        "ctrl" | "control" | "ctl" => "ctrl",
        "alt" | "option" | "opt" => "alt",
        "shift" => "shift",
        "win" | "windows" | "super" | "meta" | "cmd" | "command" => "win",
        _ => return None,
    })
}

pub fn canonical_key_name(name: &str) -> String {
    let key = name.trim().to_lowercase();
    let alias = match key.as_str() {
        "scrolllock" | "scroll_lock" => "scroll lock",
        "printscreen" | "print_screen" | "prtsc" => "print screen",
        "pageup" | "page_up" | "pgup" => "page up",
        "pagedown" | "page_down" | "pgdn" => "page down",
        "capslock" | "caps_lock" => "caps lock",
        "numlock" | "num_lock" => "num lock",
        "return" => "enter",
        "escape" => "esc",
        "del" => "delete",
        "ins" => "insert",
        "spacebar" => "space",
        "back" => "backspace",
        "break" => "pause",
        "plus" => "+",
        "minus" => "-",
        "equal" | "equals" => "=",
        "comma" => ",",
        "period" => ".",
        "slash" => "/",
        "backslash" => "\\",
        "semicolon" => ";",
        "quote" => "'",
        "bracketleft" => "[",
        "bracketright" => "]",
        "grave" => "`",
        _ => return numpad_alias(&key).unwrap_or(key),
    };
    alias.to_string()
}

fn numpad_alias(key: &str) -> Option<String> {
    let digits = key.strip_prefix("numpad")?.trim_start_matches([' ', '_']);
    (digits.len() == 1 && digits.chars().all(|c| c.is_ascii_digit())).then(|| format!("numpad {digits}"))
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Shortcut {
    /// In `MODIFIER_ORDER`, no repeats.
    pub modifiers: Vec<&'static str>,
    /// Canonical key name; None when only modifiers were given.
    pub key: Option<String>,
}

impl Shortcut {
    /// The stored form: "ctrl+shift+k".
    pub fn canonical(&self) -> String {
        let mut parts: Vec<String> = self.modifiers.iter().map(|m| m.to_string()).collect();
        if let Some(key) = &self.key {
            parts.push(key.clone());
        }
        parts.join("+")
    }

    pub fn has(&self, modifier: &str) -> bool {
        self.modifiers.contains(&modifier)
    }

    /// RegisterHotKey modifier flags.
    pub fn mod_flags(&self) -> u32 {
        let mut flags = 0;
        if self.has("ctrl") {
            flags |= MOD_CONTROL;
        }
        if self.has("alt") {
            flags |= MOD_ALT;
        }
        if self.has("shift") {
            flags |= MOD_SHIFT;
        }
        if self.has("win") {
            flags |= MOD_WIN;
        }
        flags
    }
}

/// "Ctrl+Win+Page_Up" → (ctrl, win) + "page up". One main key at most; "ctrl++" and "+" mean the plus key.
pub fn parse(text: &str) -> Result<Shortcut, String> {
    let mut raw = text.trim().to_lowercase();
    if raw.is_empty() {
        return Err("empty".into());
    }
    if raw == "+" {
        raw = "plus".into();
    } else if raw.ends_with("++") {
        raw.truncate(raw.len() - 2);
        raw.push_str("+plus");
    }
    let mut mods: Vec<&'static str> = Vec::new();
    let mut key: Option<String> = None;
    for part in raw.split('+').map(str::trim).filter(|p| !p.is_empty()) {
        if let Some(m) = canonical_modifier(part) {
            if !mods.contains(&m) {
                mods.push(m);
            }
            continue;
        }
        if key.is_some() {
            return Err("more than one main key".into());
        }
        key = Some(canonical_key_name(part));
    }
    if key.is_none() && mods.is_empty() {
        return Err("empty".into());
    }
    let modifiers = MODIFIER_ORDER.iter().copied().filter(|m| mods.contains(m)).collect();
    Ok(Shortcut { modifiers, key })
}

/// Identity of a stored shortcut: whitespace removed, case folded.
pub fn identity(shortcut: &str) -> String {
    shortcut.chars().filter(|c| !c.is_whitespace()).collect::<String>().to_lowercase()
}

/// Same keys? ("Ctrl+M" = "ctrl+m", "windows+d" = "win+d")
pub fn same_keys(a: &str, b: &str) -> bool {
    match (parse(a), parse(b)) {
        (Ok(x), Ok(y)) => x == y,
        _ => identity(a) == identity(b),
    }
}

fn key_label(key: &str) -> String {
    let fixed = match key {
        "scroll lock" => "Scroll Lock",
        "print screen" => "Print Screen",
        "page up" => "Page Up",
        "page down" => "Page Down",
        "caps lock" => "Caps Lock",
        "num lock" => "Num Lock",
        "space" => "Space",
        "enter" => "Enter",
        "esc" => "Esc",
        "tab" => "Tab",
        "backspace" => "Backspace",
        "delete" => "Delete",
        "insert" => "Insert",
        "home" => "Home",
        "end" => "End",
        "pause" => "Pause",
        "up" => "↑",
        "down" => "↓",
        "left" => "←",
        "right" => "→",
        "apps" | "menu" => "Menu",
        _ => "",
    };
    if !fixed.is_empty() {
        return fixed.to_string();
    }
    let mut chars = key.chars();
    if let (Some(c), None) = (chars.next(), chars.next()) {
        return c.to_uppercase().collect();
    }
    if let Some(n) = key.strip_prefix('f')
        && !n.is_empty()
        && n.chars().all(|c| c.is_ascii_digit())
    {
        return key.to_uppercase();
    }
    // title case: "numpad 5" → "Numpad 5"
    key.split(' ')
        .map(|w| {
            let mut c = w.chars();
            match c.next() {
                Some(f) => f.to_uppercase().collect::<String>() + c.as_str(),
                None => String::new(),
            }
        })
        .collect::<Vec<_>>()
        .join(" ")
}

pub fn modifier_label(m: &str) -> &'static str {
    match m {
        "ctrl" => "Ctrl",
        "alt" => "Alt",
        "shift" => "Shift",
        _ => "Win",
    }
}

/// The keys one by one for keycap chips: ["Ctrl", "Shift", "K"].
pub fn display_parts(shortcut: &str) -> Vec<String> {
    match parse(shortcut) {
        Ok(s) => {
            let mut out: Vec<String> = s.modifiers.iter().map(|m| modifier_label(m).to_string()).collect();
            if let Some(k) = &s.key {
                out.push(key_label(k));
            }
            out
        }
        Err(_) => vec![shortcut.trim().to_string()],
    }
}

/// "ctrl+shift+k" → "Ctrl + Shift + K"; "scroll lock" → "Scroll Lock".
pub fn display(shortcut: &str) -> String {
    if shortcut.trim().is_empty() {
        return String::new();
    }
    display_parts(shortcut).join(" + ")
}

/// Windows virtual-key code of a named key (layout-independent ones). Single printable characters that are not
/// letters or digits are resolved by the Windows layer with VkKeyScanW first (layout-aware), then this table.
pub fn special_vk(key: &str) -> Option<u16> {
    let key = canonical_key_name(key);
    let vk = match key.as_str() {
        "scroll lock" => 0x91,
        "caps lock" => 0x14,
        "num lock" => 0x90,
        "pause" => 0x13,
        "print screen" => 0x2C,
        "insert" => 0x2D,
        "delete" => 0x2E,
        "home" => 0x24,
        "end" => 0x23,
        "page up" => 0x21,
        "page down" => 0x22,
        "left" => 0x25,
        "up" => 0x26,
        "right" => 0x27,
        "down" => 0x28,
        "space" => 0x20,
        "tab" => 0x09,
        "enter" => 0x0D,
        "esc" => 0x1B,
        "backspace" => 0x08,
        "apps" | "menu" => 0x5D,
        "+" | "=" => 0xBB,
        "-" => 0xBD,
        "," => 0xBC,
        "." => 0xBE,
        "/" => 0xBF,
        ";" => 0xBA,
        "'" => 0xDE,
        "\\" => 0xDC,
        "[" => 0xDB,
        "]" => 0xDD,
        "`" => 0xC0,
        "*" => 0x6A,
        _ => {
            if let Some(n) = key.strip_prefix("numpad ") {
                return n.parse::<u16>().ok().filter(|d| *d <= 9).map(|d| 0x60 + d);
            }
            if let Some(n) = key.strip_prefix('f')
                && let Ok(n) = n.parse::<u16>()
                && (1..=24).contains(&n)
            {
                return Some(0x70 + n - 1);
            }
            let mut chars = key.chars();
            return match (chars.next(), chars.next()) {
                (Some(c @ 'a'..='z'), None) => Some(c.to_ascii_uppercase() as u16),
                (Some(c @ '0'..='9'), None) => Some(c as u16),
                _ => None,
            };
        }
    };
    Some(vk)
}

/// Is `key` a single printable character that only the keyboard layout can map (ö, ç, ş, punctuation)?
pub fn is_layout_char(key: &str) -> bool {
    let mut chars = key.chars();
    matches!((chars.next(), chars.next()), (Some(c), None) if !c.is_ascii_alphanumeric() && !c.is_whitespace())
}

/// The preferred name for a virtual key when recording a shortcut (None: ask the keyboard layout for its character).
pub fn name_for_vk(vk: u16) -> Option<String> {
    let name = match vk {
        0x91 => "scroll lock",
        0x14 => "caps lock",
        0x90 => "num lock",
        0x13 => "pause",
        0x2C => "print screen",
        0x2D => "insert",
        0x2E => "delete",
        0x24 => "home",
        0x23 => "end",
        0x21 => "page up",
        0x22 => "page down",
        0x25 => "left",
        0x26 => "up",
        0x27 => "right",
        0x28 => "down",
        0x20 => "space",
        0x09 => "tab",
        0x0D => "enter",
        0x1B => "esc",
        0x08 => "backspace",
        0x5D => "apps",
        0x6A => "*",
        0x6B => "+",
        0x6D => "-",
        0x6E => ".",
        0x6F => "/",
        0x60..=0x69 => return Some(format!("numpad {}", vk - 0x60)),
        0x70..=0x87 => return Some(format!("f{}", vk - 0x70 + 1)),
        0x41..=0x5A => return Some(((vk as u8) as char).to_ascii_lowercase().to_string()),
        0x30..=0x39 => return Some(((vk as u8) as char).to_string()),
        _ => return None,
    };
    Some(name.to_string())
}

pub fn is_modifier_vk(vk: u16) -> bool {
    matches!(vk, 0x10 | 0x11 | 0x12 | 0x5B | 0x5C | 0xA0..=0xA5)
}

/// The Quick Search shortcut: "" (off) or ≤ 64 chars, one main key and at least one modifier.
pub fn valid_search_hotkey(text: &str) -> bool {
    if text.is_empty() {
        return true;
    }
    if text.chars().count() > 64 {
        return false;
    }
    matches!(parse(text), Ok(s) if s.key.is_some() && !s.modifiers.is_empty())
}

/// Ctrl+Alt shortcuts collide with AltGr characters on many layouts (the UI warns).
pub fn uses_ctrl_alt(text: &str) -> bool {
    matches!(parse(text), Ok(s) if s.has("ctrl") && s.has("alt"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_aliases_and_order() {
        let s = parse("Win+Ctrl+Page_Up").unwrap();
        assert_eq!(s.canonical(), "ctrl+win+page up");
        assert_eq!(parse("Control+Shift+Space").unwrap().canonical(), "ctrl+shift+space");
        assert_eq!(parse("ctrl++").unwrap().canonical(), "ctrl++");
        assert_eq!(parse("+").unwrap().key.as_deref(), Some("+"));
        assert_eq!(parse("ScrollLock").unwrap().canonical(), "scroll lock");
        assert_eq!(parse("cmd+numpad5").unwrap().canonical(), "win+numpad 5");
        assert!(parse("ctrl+a+b").is_err());
        assert!(parse("  ").is_err());
        assert_eq!(parse("ctrl+shift").unwrap().key, None);
    }

    #[test]
    fn display_forms() {
        assert_eq!(display("ctrl+shift+space"), "Ctrl + Shift + Space");
        assert_eq!(display("ScrollLock"), "Scroll Lock");
        assert_eq!(display("Ctrl+M"), "Ctrl + M");
        assert_eq!(display("win+/"), "Win + /");
        assert_eq!(display("alt+left"), "Alt + ←");
        assert_eq!(display("f12"), "F12");
        assert_eq!(display("numpad 5"), "Numpad 5");
        assert_eq!(display("ctrl++"), "Ctrl + +");
        assert_eq!(display_parts("ctrl+alt+ö"), vec!["Ctrl", "Alt", "Ö"]);
        assert_eq!(display(""), "");
    }

    #[test]
    fn identities() {
        assert_eq!(identity(" Ctrl + M "), "ctrl+m");
        assert!(same_keys("windows+d", "Win+D"));
        assert!(same_keys("ctrl+shift+k", "shift+ctrl+K"));
        assert!(!same_keys("ctrl+k", "ctrl+shift+k"));
    }

    #[test]
    fn virtual_keys() {
        assert_eq!(special_vk("scroll lock"), Some(0x91));
        assert_eq!(special_vk("ScrollLock"), Some(0x91));
        assert_eq!(special_vk("f1"), Some(0x70));
        assert_eq!(special_vk("f24"), Some(0x87));
        assert_eq!(special_vk("f25"), None);
        assert_eq!(special_vk("m"), Some(0x4D));
        assert_eq!(special_vk("7"), Some(0x37));
        assert_eq!(special_vk("numpad 3"), Some(0x63));
        assert_eq!(special_vk("ö"), None);
        assert!(is_layout_char("ö"));
        assert!(is_layout_char("."));
        assert!(!is_layout_char("a"));
        assert_eq!(name_for_vk(0x4D).as_deref(), Some("m"));
        assert_eq!(name_for_vk(0x7B).as_deref(), Some("f12"));
        assert_eq!(name_for_vk(0x63).as_deref(), Some("numpad 3"));
        assert_eq!(name_for_vk(0xBC), None);
    }

    #[test]
    fn search_hotkey_rules() {
        assert!(valid_search_hotkey(""));
        assert!(valid_search_hotkey("ctrl+shift+space"));
        assert!(!valid_search_hotkey("space"));
        assert!(!valid_search_hotkey("ctrl+shift"));
        assert!(uses_ctrl_alt("ctrl+alt+s"));
        assert!(!uses_ctrl_alt("ctrl+shift+s"));
    }
}
