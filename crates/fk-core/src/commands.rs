//! The built-in system commands (75 ids, the same as 1.x), their names and groups, and the risk rules of actions.

use crate::text::shorten;

/// How a command runs. The Windows layer turns this into calls; the core only describes it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Impl {
    /// Start a program with fixed arguments, no shell.
    Run(&'static str, &'static [&'static str]),
    /// ShellExecute a target (program, shell: folder, URI) with optional parameters.
    Open(&'static str, &'static str),
    /// Press a shortcut (portable form) n times.
    Keys(&'static str, u8),
    /// Press a virtual key n times (media/volume keys).
    Vk(u16, u8),
    Sleep,
    Lock,
    MonitorOff,
    EmptyRecycleBin,
}

#[derive(Debug, PartialEq, Eq)]
pub struct Command {
    pub id: &'static str,
    pub tr: &'static str,
    pub en: &'static str,
    pub action: Impl,
}

#[derive(Debug)]
pub struct Group {
    pub id: &'static str,
    pub tr: &'static str,
    pub en: &'static str,
    /// Icon name the UI draws.
    pub glyph: &'static str,
    pub commands: &'static [Command],
}

include!("commands_table.rs");

/// Shut down, restart, sign out and emptying the Recycle Bin ask before they run.
pub const DESTRUCTIVE: [&str; 4] = ["bilgisayari_kapat", "yeniden_basla", "oturumu_kapat", "cop_kutusunu_bosalt"];

pub fn all() -> impl Iterator<Item = &'static Command> {
    GROUPS.iter().flat_map(|g| g.commands.iter())
}

pub fn find(id: &str) -> Option<&'static Command> {
    all().find(|c| c.id == id)
}

pub fn group_of(id: &str) -> Option<&'static Group> {
    GROUPS.iter().find(|g| g.commands.iter().any(|c| c.id == id))
}

pub fn is_destructive(id: &str) -> bool {
    DESTRUCTIVE.contains(&id)
}

/// The command's name in `lang` ("tr" or anything else = English); an unknown id is shown as typed (a custom
/// command line).
pub fn label(id: &str, lang: &str) -> String {
    match find(id) {
        Some(c) if lang == "tr" => c.tr.to_string(),
        Some(c) => c.en.to_string(),
        None => id.to_string(),
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Risk {
    Normal,
    /// Power, session or deleting: confirmed before it runs.
    Destructive,
    /// Starts a user-chosen program or file.
    Launch,
    /// An unknown "system command" value: a free command line.
    Custom,
    /// Unknown action type.
    Invalid,
}

pub fn classify(action_type: &str, value: &str) -> Risk {
    match action_type {
        "command" if is_destructive(value) => Risk::Destructive,
        "command" if find(value).is_some() => Risk::Normal,
        "command" => Risk::Custom,
        "open_file" | "run_program" => Risk::Launch,
        "text" | "shortcut" | "open_url" => Risk::Normal,
        _ => Risk::Invalid,
    }
}

pub const MAX_COMMAND_LENGTH: usize = 8192;

/// A user command line: trimmed, ≤ 8192 chars, no NUL or line breaks. (Environment variables are expanded by the
/// Windows layer.)
pub fn validate_user_command(target: &str) -> Result<&str, &'static str> {
    let target = target.trim();
    if target.is_empty() {
        return Err("empty");
    }
    if target.chars().count() > MAX_COMMAND_LENGTH {
        return Err("too long");
    }
    if target.contains(['\0', '\r', '\n']) {
        return Err("invalid character");
    }
    Ok(target)
}

/// cmd.exe characters that chain or redirect.
pub const SHELL_METACHARS: &str = "&|<>^%`;()\r\n\0";

/// The cmd.exe fallback is only for the `start` built-in without any chaining character.
pub fn shell_fallback_allowed(command_line: &str) -> bool {
    if command_line.chars().any(|c| SHELL_METACHARS.contains(c)) {
        return false;
    }
    command_line.split_whitespace().next().is_some_and(|w| w.eq_ignore_ascii_case("start"))
}

/// One line describing a hotkey action for the import preview: (risk, "ctrl+m  →  Open Website: https://…").
/// `type_label` names the action type in the UI language.
pub fn describe(shortcut: &str, action_type: &str, value: &str, type_label: &str, lang: &str) -> (Risk, String) {
    let risk = classify(action_type, value);
    let type_label = if risk == Risk::Invalid { action_type } else { type_label };
    let shown = if action_type == "command" && is_destructive(value) {
        label(value, lang)
    } else {
        shorten(&value.split_whitespace().collect::<Vec<_>>().join(" "), 60)
    };
    let shortcut = if shortcut.is_empty() { "?" } else { shortcut };
    (risk, format!("{shortcut}  →  {type_label}: {shown}"))
}

pub fn risk_mark(risk: Risk) -> &'static str {
    match risk {
        Risk::Destructive | Risk::Launch | Risk::Custom => "⚠ ",
        Risk::Invalid => "✖ ",
        Risk::Normal => "• ",
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashSet;

    #[test]
    fn the_75_ids_of_1x_unique() {
        let ids: Vec<&str> = all().map(|c| c.id).collect();
        assert_eq!(ids.len(), 75);
        assert_eq!(ids.iter().collect::<HashSet<_>>().len(), 75);
        for id in DESTRUCTIVE {
            assert!(find(id).is_some(), "{id}");
        }
        assert_eq!(GROUPS.len(), 10);
    }

    #[test]
    fn every_keys_action_parses() {
        for c in all() {
            if let Impl::Keys(k, _) = c.action {
                let s = crate::shortcut::parse(k).unwrap();
                assert!(s.key.is_some(), "{}", c.id);
                let key = s.key.unwrap();
                assert!(crate::shortcut::special_vk(&key).is_some(), "{} {key}", c.id);
            }
        }
    }

    #[test]
    fn labels_and_risks() {
        assert_eq!(label("kilitle", "tr"), "Kilitle");
        assert_eq!(label("kilitle", "en"), "Lock");
        assert_eq!(label("notepad C:\\x.txt", "tr"), "notepad C:\\x.txt");
        assert_eq!(classify("command", "bilgisayari_kapat"), Risk::Destructive);
        assert_eq!(classify("command", "kopyala"), Risk::Normal);
        assert_eq!(classify("command", "del /q x"), Risk::Custom);
        assert_eq!(classify("run_program", "x.exe"), Risk::Launch);
        assert_eq!(classify("teleport", "x"), Risk::Invalid);
        let (risk, line) = describe("ctrl+q", "command", "bilgisayari_kapat", "Sistem Komutu", "tr");
        assert_eq!(risk, Risk::Destructive);
        assert_eq!(line, "ctrl+q  →  Sistem Komutu: Bilgisayarı Kapat");
        assert_eq!(describe("", "teleport", "a\n  b", "?", "en").1, "?  →  teleport: a b");
    }

    #[test]
    fn command_line_rules() {
        assert_eq!(validate_user_command("  notepad  "), Ok("notepad"));
        assert!(validate_user_command(" ").is_err());
        assert!(validate_user_command("a\nb").is_err());
        assert!(shell_fallback_allowed("start https://x"));
        assert!(shell_fallback_allowed("START x"));
        assert!(!shell_fallback_allowed("start x & del y"));
        assert!(!shell_fallback_allowed("dir"));
    }
}
