//! `config.json`: the whole settings document of FlexiKey 1.x, read and written compatibly.
//!
//! The file is a JSON object written UTF-8 without BOM with 4-space indent and raw (not escaped) non-ASCII; a BOM is
//! tolerated on read. The file is merged over the defaults, so unknown keys survive and are written back in place.
//! Secret values are sealed on save and opened on load by a [`SecretCodec`] (DPAPI on Windows).

use serde_json::{Map, Value, json};

use crate::records::{ExpansionRecord, HotkeyRecord, SECRET_PREFIX, SecretState, split_expansions, split_hotkeys};
use crate::shortcut::valid_search_hotkey;

pub const MAX_EXCLUDED_APPS: usize = 200;
pub const ACCENTS: [&str; 10] = ["cyan", "blue", "teal", "indigo", "violet", "rose", "orange", "red", "green", "yellow"];

/// The defaults, in the key order of 1.x (then the keys new in 2.0).
pub fn defaults() -> Map<String, Value> {
    let mut m = Map::new();
    m.insert("language".into(), json!("auto"));
    m.insert("theme".into(), json!("system"));
    m.insert("accent".into(), json!("cyan"));
    m.insert("start_minimized".into(), json!(true));
    m.insert("show_notifications".into(), json!(true));
    m.insert("expand_in_remote_windows".into(), json!(false));
    m.insert("excluded_apps".into(), json!([]));
    m.insert("search_hotkey".into(), json!(""));
    m.insert("hotkeys".into(), json!([]));
    m.insert("expansions".into(), json!([]));
    m.insert("update_url".into(), json!(""));
    m.insert("auto_update_check".into(), json!(true));
    m.insert("auto_update_install".into(), json!(true));
    m.insert("last_update_check".into(), Value::Null);
    m.insert("declined_update_version".into(), Value::Null);
    m.insert("dismissed_notice".into(), json!(""));
    // 2.0
    m.insert("design".into(), json!("neumorphic"));
    m.insert("undo_backspace".into(), json!(true));
    m.insert("pause_hotkey".into(), json!(""));
    m.insert("sort".into(), json!("manual"));
    m
}

/// What "Varsayılanlara Sıfırla" puts back. Nothing the user typed is among them: the items, the keys of Quick Search
/// and Pause All and the list of programs stay, and so does what the app notes for itself (ids, dates, answers).
const RESETTABLE: [&str; 11] = [
    "language",
    "theme",
    "accent",
    "design",
    "sort",
    "start_minimized",
    "show_notifications",
    "expand_in_remote_windows",
    "undo_backspace",
    "auto_update_check",
    "auto_update_install",
];

/// Opens and seals secret values (DPAPI on Windows).
pub trait SecretCodec {
    /// Plain text → sealed token (`dpapi1:…`). None when it cannot be sealed.
    fn seal(&self, plain: &str) -> Option<String>;
    /// Sealed token → plain text. None when this account cannot open it.
    fn open(&self, token: &str) -> Option<String>;
    /// Is there a store at all? (false: values stay plain but keep their secret flag)
    fn available(&self) -> bool;
}

/// A codec that never seals (tests, or a system without a store).
pub struct NoCodec;
impl SecretCodec for NoCodec {
    fn seal(&self, _plain: &str) -> Option<String> {
        None
    }
    fn open(&self, _token: &str) -> Option<String> {
        None
    }
    fn available(&self) -> bool {
        false
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct Settings {
    /// Every key except the record lists, in file order (unknown keys included).
    pub doc: Map<String, Value>,
    pub hotkeys: Vec<HotkeyRecord>,
    pub expansions: Vec<ExpansionRecord>,
}

/// What loading found besides the settings themselves.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct LoadReport {
    /// (list name, index, reason) of records that were dropped.
    pub invalid: Vec<(&'static str, i64, String)>,
    /// Secrets this account cannot open.
    pub locked: usize,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ParseError {
    /// Not JSON, or the root is not an object.
    Corrupt(String),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SealError {
    pub failed: usize,
}

impl Default for Settings {
    fn default() -> Self {
        Settings::from_map(defaults(), &NoCodec).0
    }
}

pub fn normalize_excluded_apps(value: &Value) -> Vec<String> {
    let Value::Array(items) = value else {
        return Vec::new();
    };
    let mut out: Vec<String> = Vec::new();
    for item in items {
        let Value::String(s) = item else { continue };
        let s = s.replace('/', "\\");
        let name = s.rsplit('\\').next().unwrap_or("").trim().to_lowercase();
        if name.is_empty()
            || name.chars().count() > 260
            || name.chars().any(|c| "<>:\"|?*\0".contains(c))
            || out.contains(&name)
        {
            continue;
        }
        out.push(name);
        if out.len() >= MAX_EXCLUDED_APPS {
            break;
        }
    }
    out
}

impl Settings {
    /// Parses file bytes (BOM tolerated). The records are opened with `codec`.
    pub fn parse(bytes: &[u8], codec: &dyn SecretCodec) -> Result<(Settings, LoadReport), ParseError> {
        let bytes = bytes.strip_prefix(b"\xEF\xBB\xBF").unwrap_or(bytes);
        let text = std::str::from_utf8(bytes).map_err(|e| ParseError::Corrupt(e.to_string()))?;
        let value: Value = serde_json::from_str(text).map_err(|e| ParseError::Corrupt(e.to_string()))?;
        let Value::Object(file) = value else {
            return Err(ParseError::Corrupt("root is not an object".into()));
        };
        let mut merged = defaults();
        for (k, v) in file {
            merged.insert(k, v);
        }
        Ok(Settings::from_map(merged, codec))
    }

    /// Builds settings from an already merged map: normalises, validates records leniently and opens secrets.
    pub fn from_map(mut merged: Map<String, Value>, codec: &dyn SecretCodec) -> (Settings, LoadReport) {
        let mut report = LoadReport::default();
        let excluded = normalize_excluded_apps(merged.get("excluded_apps").unwrap_or(&Value::Null));
        merged.insert("excluded_apps".into(), json!(excluded));
        let search_ok = matches!(merged.get("search_hotkey"), Some(Value::String(s)) if valid_search_hotkey(s));
        if !search_ok {
            merged.insert("search_hotkey".into(), json!(""));
        }
        let (mut hotkeys, dropped_h) = split_hotkeys(merged.get("hotkeys"), false);
        let (mut expansions, dropped_e) = split_expansions(merged.get("expansions"), false);
        report.invalid.extend(dropped_h.into_iter().map(|(i, r)| ("hotkeys", i, r)));
        report.invalid.extend(dropped_e.into_iter().map(|(i, r)| ("expansions", i, r)));
        // keep the keys' places in the document; the lists themselves live in the vectors
        merged.insert("hotkeys".into(), json!([]));
        merged.insert("expansions".into(), json!([]));
        for record in &mut hotkeys {
            if record.is_secret_slot() {
                report.locked += open_slot(&mut record.action_value, &mut record.secret, codec);
            }
        }
        for record in &mut expansions {
            if record.is_secret_slot() {
                report.locked += open_slot(&mut record.replacement, &mut record.secret, codec);
            }
        }
        (Settings { doc: merged, hotkeys, expansions }, report)
    }

    /// The document to write. Secrets are sealed; a value that cannot be sealed is written plain when `strict` is
    /// false (the record must not be lost) and fails the whole save when it is true (CLI).
    pub fn to_value(&self, codec: &dyn SecretCodec, strict: bool) -> Result<Value, SealError> {
        let mut failed = 0;
        let mut seal = |value: &str, secret: &SecretState| -> String {
            if let SecretState::Locked(blob) = secret
                && value.is_empty()
            {
                return blob.clone();
            }
            if value.is_empty() {
                return String::new();
            }
            match codec.seal(value) {
                Some(token) => token,
                None => {
                    if codec.available() {
                        failed += 1;
                    }
                    value.to_string()
                }
            }
        };
        let hotkeys: Vec<Value> = self
            .hotkeys
            .iter()
            .map(|r| {
                let v = if r.is_secret_slot() { seal(&r.action_value, &r.secret) } else { r.action_value.clone() };
                r.to_value_with(&v)
            })
            .collect();
        let expansions: Vec<Value> = self
            .expansions
            .iter()
            .map(|r| {
                let v = if r.is_secret_slot() { seal(&r.replacement, &r.secret) } else { r.replacement.clone() };
                r.to_value_with(&v)
            })
            .collect();
        if failed > 0 && strict {
            return Err(SealError { failed });
        }
        let mut out = self.doc.clone();
        out.insert("hotkeys".into(), Value::Array(hotkeys));
        out.insert("expansions".into(), Value::Array(expansions));
        Ok(Value::Object(out))
    }

    /// The bytes 1.x writes: `json.dumps(indent=4, ensure_ascii=False)`, UTF-8, no BOM, no trailing newline.
    pub fn to_bytes(&self, codec: &dyn SecretCodec, strict: bool) -> Result<Vec<u8>, SealError> {
        let value = self.to_value(codec, strict)?;
        Ok(pretty(&value))
    }

    // ------------------------------------------------------------------ typed accessors
    pub fn str_of(&self, key: &str) -> String {
        match self.doc.get(key) {
            Some(Value::String(s)) => s.clone(),
            _ => defaults().get(key).and_then(|v| v.as_str()).unwrap_or("").to_string(),
        }
    }

    pub fn bool_of(&self, key: &str) -> bool {
        match self.doc.get(key) {
            Some(Value::Bool(b)) => *b,
            _ => defaults().get(key).and_then(Value::as_bool).unwrap_or(false),
        }
    }

    pub fn set(&mut self, key: &str, value: Value) {
        self.doc.insert(key.to_string(), value);
    }

    /// "Varsayılanlara Sıfırla" (`RESETTABLE`).
    pub fn reset(&mut self) {
        let mut first_day = defaults();
        for key in RESETTABLE {
            if let Some(v) = first_day.remove(key) {
                self.set(key, v);
            }
        }
    }

    pub fn language(&self) -> String {
        self.str_of("language")
    }

    /// "system" | "dark" | "light"; legacy values with "dark"/"light" in them map by substring.
    pub fn theme(&self) -> &'static str {
        let t = self.str_of("theme").to_lowercase();
        if t.contains("dark") {
            "dark"
        } else if t.contains("light") {
            "light"
        } else {
            "system"
        }
    }

    pub fn accent(&self) -> &'static str {
        let a = self.str_of("accent").to_lowercase();
        let a = match a.as_str() {
            "purple" => "violet",
            "emerald" => "teal",
            "amber" => "orange",
            "crimson" => "red",
            other => other,
        };
        ACCENTS.iter().copied().find(|k| *k == a).unwrap_or("cyan")
    }

    pub fn design(&self) -> &'static str {
        if self.str_of("design") == "glass" { "glass" } else { "neumorphic" }
    }

    pub fn excluded_apps(&self) -> Vec<String> {
        normalize_excluded_apps(self.doc.get("excluded_apps").unwrap_or(&Value::Null))
    }

    pub fn search_hotkey(&self) -> String {
        let s = self.str_of("search_hotkey");
        if valid_search_hotkey(&s) { s } else { String::new() }
    }

    pub fn pause_hotkey(&self) -> String {
        let s = self.str_of("pause_hotkey");
        if valid_search_hotkey(&s) { s } else { String::new() }
    }

    pub fn find_hotkey(&self, identity: &str) -> Option<usize> {
        self.hotkeys.iter().position(|r| r.identity() == identity)
    }

    pub fn find_expansion(&self, trigger: &str) -> Option<usize> {
        self.expansions.iter().position(|r| r.trigger == trigger)
    }

    pub fn secrets(&self) -> usize {
        self.hotkeys.iter().filter(|r| r.is_secret_slot()).count()
            + self.expansions.iter().filter(|r| r.is_secret_slot()).count()
    }

    pub fn locked_secrets(&self) -> usize {
        self.hotkeys.iter().filter(|r| r.is_locked()).count() + self.expansions.iter().filter(|r| r.is_locked()).count()
    }
}

fn open_slot(value: &mut String, state: &mut SecretState, codec: &dyn SecretCodec) -> usize {
    if !value.starts_with(SECRET_PREFIX) {
        return 0; // not sealed yet (plain): sealed on the next save
    }
    match codec.open(value) {
        Some(plain) => {
            *value = plain;
            0
        }
        None => {
            *state = SecretState::Locked(std::mem::take(value));
            1
        }
    }
}

/// `json.dumps(value, indent=4, ensure_ascii=False)`.
pub fn pretty(value: &Value) -> Vec<u8> {
    let mut out = Vec::new();
    let formatter = serde_json::ser::PrettyFormatter::with_indent(b"    ");
    let mut ser = serde_json::Serializer::with_formatter(&mut out, formatter);
    serde::Serialize::serialize(value, &mut ser).expect("serialising a JSON value cannot fail");
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Rot;
    impl SecretCodec for Rot {
        fn seal(&self, plain: &str) -> Option<String> {
            Some(format!("{SECRET_PREFIX}{}", plain.chars().rev().collect::<String>()))
        }
        fn open(&self, token: &str) -> Option<String> {
            let body = token.strip_prefix(SECRET_PREFIX)?;
            if body == "FOREIGN" { None } else { Some(body.chars().rev().collect()) }
        }
        fn available(&self) -> bool {
            true
        }
    }

    struct Broken;
    impl SecretCodec for Broken {
        fn seal(&self, _p: &str) -> Option<String> {
            None
        }
        fn open(&self, _t: &str) -> Option<String> {
            None
        }
        fn available(&self) -> bool {
            true
        }
    }

    const SAMPLE: &str = r#"{
    "theme": "neumorphic_dark",
    "accent": "purple",
    "start_minimized": true,
    "show_notifications": false,
    "hotkeys": [
        {
            "shortcut": "Ctrl+M",
            "action_type": "open_url",
            "action_value": "https://macik.com.tr",
            "enabled": true,
            "is_rich": false
        }
    ],
    "expansions": [
        {
            "trigger": "pw",
            "replacement": "dpapi1:tlas",
            "enabled": true,
            "is_rich": false,
            "is_secret": true
        },
        {
            "trigger": "old",
            "replacement": "dpapi1:FOREIGN",
            "enabled": true,
            "is_rich": false,
            "is_secret": true
        },
        {
            "trigger": "ş",
            "replacement": "çalışma \"tırnak\"\n",
            "enabled": false,
            "is_rich": false
        },
        "broken"
    ],
    "unknown_future_key": {"a": [1, 2]}
}"#;

    #[test]
    fn a_reset_puts_the_settings_back_and_keeps_everything_the_user_typed() {
        let mut m = defaults();
        for (key, v) in [
            ("language", json!("en")),
            ("theme", json!("dark")),
            ("accent", json!("rose")),
            ("design", json!("glass")),
            ("sort", json!("usage")),
            ("start_minimized", json!(false)),
            ("show_notifications", json!(false)),
            ("expand_in_remote_windows", json!(true)),
            ("undo_backspace", json!(false)),
            ("auto_update_check", json!(false)),
            ("auto_update_install", json!(false)),
            ("excluded_apps", json!(["game.exe"])),
            ("search_hotkey", json!("ctrl+alt+space")),
            ("pause_hotkey", json!("ctrl+alt+p")),
            ("declined_update_version", json!("9.9.9")),
            ("dismissed_notice", json!("n1")),
            ("something_newer", json!(5)),
            ("expansions", json!([{ "trigger": ";a", "replacement": "x" }])),
        ] {
            m.insert(key.into(), v);
        }
        let mut s = Settings::from_map(m, &NoCodec).0;
        let before = s.clone();
        assert_eq!(s.expansions.len(), 1);
        s.reset();
        let d = defaults();
        for (key, v) in &s.doc {
            let was = before.doc.get(key);
            if RESETTABLE.contains(&key.as_str()) {
                assert_eq!(Some(v), d.get(key), "{key} is back");
                assert_ne!(Some(v), was, "{key} was changed in this test");
            } else {
                assert_eq!(Some(v), was, "{key} stays");
            }
        }
        assert_eq!((&s.hotkeys, &s.expansions), (&before.hotkeys, &before.expansions));
    }

    #[test]
    fn loads_1x_files_with_legacy_values_and_secrets() {
        let mut bytes = b"\xEF\xBB\xBF".to_vec();
        bytes.extend_from_slice(SAMPLE.as_bytes());
        let (s, report) = Settings::parse(&bytes, &Rot).unwrap();
        assert_eq!(s.theme(), "dark");
        assert_eq!(s.accent(), "violet");
        assert_eq!(s.language(), "auto");
        assert!(!s.bool_of("show_notifications"));
        assert!(s.bool_of("auto_update_check"));
        assert_eq!(s.expansions[0].replacement, "salt");
        assert!(s.expansions[1].is_locked());
        assert_eq!(s.expansions[1].replacement, "");
        assert_eq!(report.locked, 1);
        assert_eq!(report.invalid, vec![("expansions", 3, "kayıt bir sözlük değil".to_string())]);
        assert_eq!(s.doc.get("unknown_future_key"), Some(&json!({"a": [1, 2]})));
    }

    #[test]
    fn save_seals_keeps_locked_blobs_and_unknown_keys() {
        let (s, _) = Settings::parse(SAMPLE.as_bytes(), &Rot).unwrap();
        let out = String::from_utf8(s.to_bytes(&Rot, true).unwrap()).unwrap();
        assert!(out.contains("\"replacement\": \"dpapi1:tlas\""));
        assert!(out.contains("\"replacement\": \"dpapi1:FOREIGN\""));
        assert!(out.contains("\"trigger\": \"ş\"")); // raw non-ASCII like ensure_ascii=False
        assert!(out.contains("çalışma \\\"tırnak\\\"\\n"));
        assert!(out.contains("\"unknown_future_key\": {\n        \"a\": [\n            1,"));
        assert!(!out.contains("broken"));
        // key order: defaults first (with the file's values), then unknown keys
        let lang = out.find("\"language\"").unwrap();
        let unknown = out.find("unknown_future_key").unwrap();
        assert!(lang < unknown);
        assert!(out.starts_with("{\n    \"language\": \"auto\",\n"));
    }

    #[test]
    fn a_failed_seal_writes_plain_in_the_window_and_fails_the_cli() {
        let (s, _) = Settings::parse(SAMPLE.as_bytes(), &Rot).unwrap();
        assert_eq!(s.to_value(&Broken, true), Err(SealError { failed: 1 }));
        let v = s.to_value(&Broken, false).unwrap();
        assert_eq!(v["expansions"][0]["replacement"], json!("salt"));
        assert_eq!(v["expansions"][0]["is_secret"], json!(true));
        // without a store values stay plain but flagged, no failure
        assert!(s.to_value(&NoCodec, true).is_ok());
    }

    #[test]
    fn normalisation_of_settings() {
        let bytes = br#"{"excluded_apps": ["C:\\Games\\Game.EXE", "game.exe", "", "a|b", 5, "code.exe"],
                         "search_hotkey": "space", "accent": "nope"}"#;
        let (s, _) = Settings::parse(bytes, &NoCodec).unwrap();
        assert_eq!(s.excluded_apps(), vec!["game.exe".to_string(), "code.exe".to_string()]);
        assert_eq!(s.search_hotkey(), "");
        assert_eq!(s.accent(), "cyan");
        assert_eq!(s.design(), "neumorphic");
        assert!(Settings::parse(b"[1]", &NoCodec).is_err());
        assert!(Settings::parse(b"{nope", &NoCodec).is_err());
    }

    #[test]
    fn default_document_round_trips() {
        let s = Settings::default();
        let bytes = s.to_bytes(&NoCodec, true).unwrap();
        let (back, report) = Settings::parse(&bytes, &NoCodec).unwrap();
        assert_eq!(back, s);
        assert!(report.invalid.is_empty());
        assert!(String::from_utf8(bytes).unwrap().contains("\"hotkeys\": [],"));
    }
}
