//! Hotkey and expansion records: the JSON shape of FlexiKey 1.x (kept byte-compatible both ways), validation,
//! identities and the option fields of expansions.
//!
//! Unknown fields of a record are kept and written back, so a newer or older FlexiKey never loses data.

use serde_json::{Map, Value, json};

use crate::casing::is_case_adaptable;
use crate::shortcut;
use crate::variables::has_placeholders;

pub const ACTION_TYPES: [&str; 6] = ["text", "command", "shortcut", "open_url", "open_file", "run_program"];

/// Secret values as they sit on disk (`dpapi1:` + base64). Decrypting is the platform layer's job.
pub const SECRET_PREFIX: &str = "dpapi1:";

/// A secret slot's value in memory.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SecretState {
    /// Not a secret (or a secret that is not sealed yet): the value field holds the text.
    Plain,
    /// A sealed value this account cannot open (another Windows account or PC, or broken): the blob is kept and
    /// written back untouched; the record cannot be used.
    Locked(String),
}

#[derive(Debug, Clone, PartialEq)]
pub struct HotkeyRecord {
    pub shortcut: String,
    pub action_type: String,
    pub action_value: String,
    pub enabled: bool,
    pub is_rich: bool,
    pub is_secret: bool,
    /// For a text action: fill in `{{…}}` variables (new in 2.0, written only when on).
    pub dynamic: bool,
    pub secret: SecretState,
    pub extra: Map<String, Value>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct ExpansionRecord {
    pub trigger: String,
    pub replacement: String,
    pub enabled: bool,
    pub is_rich: bool,
    pub is_secret: bool,
    /// `case: "adapt"` as stored (use `adapts_case()` for the effective value).
    pub case_adapt: bool,
    pub immediate: bool,
    /// `dynamic: true` as stored (use `fills_variables()`).
    pub dynamic: bool,
    pub secret: SecretState,
    pub extra: Map<String, Value>,
}

const HOTKEY_KEYS: [&str; 7] = ["shortcut", "action_type", "action_value", "enabled", "is_rich", "is_secret", "dynamic"];
const EXPANSION_KEYS: [&str; 8] =
    ["trigger", "replacement", "enabled", "is_rich", "is_secret", "case", "immediate", "dynamic"];

fn require_str<'a>(obj: &'a Map<String, Value>, key: &str) -> Result<&'a str, String> {
    match obj.get(key) {
        None => Err(format!("'{key}' anahtarı eksik")),
        Some(Value::String(s)) => Ok(s),
        Some(_) => Err(format!("'{key}' metin değil")),
    }
}

fn extras(obj: &Map<String, Value>, known: &[&str]) -> Map<String, Value> {
    obj.iter().filter(|(k, _)| !known.contains(&k.as_str())).map(|(k, v)| (k.clone(), v.clone())).collect()
}

/// `enabled`: a missing value counts as on; anything but `false` is on (1.x reads `record.get('enabled', True)`).
fn enabled_of(obj: &Map<String, Value>) -> bool {
    !matches!(obj.get("enabled"), Some(Value::Bool(false)) | Some(Value::Null))
}

fn flag(obj: &Map<String, Value>, key: &str) -> bool {
    obj.get(key) == Some(&Value::Bool(true))
}

/// Python truthiness of `is_rich` (1.x uses `bool(record.get('is_rich'))`).
fn truthy(obj: &Map<String, Value>, key: &str) -> bool {
    match obj.get(key) {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => n.as_f64().is_some_and(|f| f != 0.0),
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
    }
}

impl HotkeyRecord {
    pub fn new(shortcut: &str, action_type: &str, action_value: &str) -> HotkeyRecord {
        HotkeyRecord {
            shortcut: shortcut.to_string(),
            action_type: action_type.to_string(),
            action_value: action_value.to_string(),
            enabled: true,
            is_rich: false,
            is_secret: false,
            dynamic: false,
            secret: SecretState::Plain,
            extra: Map::new(),
        }
    }

    /// Validates (lenient: structure only, unknown action types kept; strict: imports) and builds the record. The
    /// value of a secret slot is taken as is: the caller opens a sealed value.
    pub fn from_value(value: &Value, strict: bool) -> Result<HotkeyRecord, String> {
        let Value::Object(obj) = value else {
            return Err("kayıt bir sözlük değil".into());
        };
        let shortcut = require_str(obj, "shortcut")?;
        let action_type = require_str(obj, "action_type")?;
        let action_value = require_str(obj, "action_value")?;
        if shortcut.trim().is_empty() {
            return Err("'shortcut' boş".into());
        }
        if strict {
            if !ACTION_TYPES.contains(&action_type) {
                return Err(format!("bilinmeyen eylem türü: '{action_type}'"));
            }
            if action_value.trim().is_empty() {
                return Err("'action_value' boş".into());
            }
        }
        let is_rich = truthy(obj, "is_rich");
        Ok(HotkeyRecord {
            shortcut: shortcut.to_string(),
            action_type: action_type.to_string(),
            action_value: action_value.to_string(),
            enabled: enabled_of(obj),
            is_rich,
            is_secret: flag(obj, "is_secret"),
            dynamic: flag(obj, "dynamic"),
            secret: SecretState::Plain,
            extra: extras(obj, &HOTKEY_KEYS),
        })
    }

    /// The JSON object (field order of 1.x). `value` is what goes into `action_value` (sealed or plain).
    pub fn to_value_with(&self, value: &str) -> Value {
        let mut obj = Map::new();
        obj.insert("shortcut".into(), json!(self.shortcut));
        obj.insert("action_type".into(), json!(self.action_type));
        obj.insert("action_value".into(), json!(value));
        obj.insert("enabled".into(), json!(self.enabled));
        obj.insert("is_rich".into(), json!(self.is_rich));
        if self.is_secret && self.secret_slot_kind() {
            obj.insert("is_secret".into(), json!(true));
        }
        if self.fills_variables() {
            obj.insert("dynamic".into(), json!(true));
        }
        for (k, v) in &self.extra {
            obj.insert(k.clone(), v.clone());
        }
        Value::Object(obj)
    }

    /// Only a plain (not rich) text action can be secret.
    fn secret_slot_kind(&self) -> bool {
        self.action_type == "text" && !self.is_rich
    }

    /// Is the value a secret (masked everywhere, sealed on disk)?
    pub fn is_secret_slot(&self) -> bool {
        self.is_secret && self.secret_slot_kind()
    }

    pub fn is_locked(&self) -> bool {
        matches!(self.secret, SecretState::Locked(_))
    }

    /// Text actions fill in variables when marked dynamic (never for secrets).
    pub fn fills_variables(&self) -> bool {
        self.dynamic && self.action_type == "text" && !self.is_secret_slot()
    }

    pub fn identity(&self) -> String {
        shortcut::identity(&self.shortcut)
    }
}

impl ExpansionRecord {
    /// A new record the way the window and the CLI build it: case adaptation as asked when possible, `dynamic` on
    /// when the text has a variable (`dynamic: None`), never for secrets.
    pub fn new(
        trigger: &str,
        replacement: &str,
        is_rich: bool,
        is_secret: bool,
        adapt_case: bool,
        immediate: bool,
        dynamic: Option<bool>,
    ) -> ExpansionRecord {
        let dynamic = dynamic.unwrap_or_else(|| has_placeholders(replacement));
        ExpansionRecord {
            trigger: trigger.to_string(),
            replacement: replacement.to_string(),
            enabled: true,
            is_rich,
            is_secret: is_secret && !is_rich,
            case_adapt: adapt_case,
            immediate,
            dynamic,
            secret: SecretState::Plain,
            extra: Map::new(),
        }
    }

    pub fn from_value(value: &Value, strict: bool) -> Result<ExpansionRecord, String> {
        let Value::Object(obj) = value else {
            return Err("kayıt bir sözlük değil".into());
        };
        let trigger = require_str(obj, "trigger")?;
        let replacement = require_str(obj, "replacement")?;
        if trigger.trim().is_empty() {
            return Err("'trigger' boş".into());
        }
        if strict && replacement.is_empty() {
            return Err("'replacement' boş".into());
        }
        Ok(ExpansionRecord {
            trigger: trigger.to_string(),
            replacement: replacement.to_string(),
            enabled: enabled_of(obj),
            is_rich: truthy(obj, "is_rich"),
            is_secret: flag(obj, "is_secret"),
            case_adapt: obj.get("case") == Some(&json!("adapt")),
            immediate: flag(obj, "immediate"),
            dynamic: flag(obj, "dynamic"),
            secret: SecretState::Plain,
            extra: extras(obj, &EXPANSION_KEYS),
        })
    }

    pub fn to_value_with(&self, value: &str) -> Value {
        let mut obj = Map::new();
        obj.insert("trigger".into(), json!(self.trigger));
        obj.insert("replacement".into(), json!(value));
        obj.insert("enabled".into(), json!(self.enabled));
        obj.insert("is_rich".into(), json!(self.is_rich));
        if self.is_secret_slot() {
            obj.insert("is_secret".into(), json!(true));
        }
        if self.adapts_case() {
            obj.insert("case".into(), json!("adapt"));
        }
        if self.immediate {
            obj.insert("immediate".into(), json!(true));
        }
        if self.fills_variables() {
            obj.insert("dynamic".into(), json!(true));
        }
        for (k, v) in &self.extra {
            obj.insert(k.clone(), v.clone());
        }
        Value::Object(obj)
    }

    pub fn is_secret_slot(&self) -> bool {
        self.is_secret && !self.is_rich
    }

    pub fn is_locked(&self) -> bool {
        matches!(self.secret, SecretState::Locked(_))
    }

    /// Case adaptation only for plain, non-secret records with a lowercase trigger.
    pub fn adapts_case(&self) -> bool {
        self.case_adapt && !self.is_rich && !self.is_secret_slot() && is_case_adaptable(&self.trigger)
    }

    pub fn fills_variables(&self) -> bool {
        self.dynamic && !self.is_secret_slot()
    }

    /// Identity: the trigger, case-sensitive.
    pub fn identity(&self) -> String {
        self.trigger.clone()
    }
}

/// Splits a JSON list into valid records and `(index, reason)` for the dropped ones. A value that is not a list
/// gives no records and the reason "liste değil" at index -1.
pub fn split_hotkeys(value: Option<&Value>, strict: bool) -> (Vec<HotkeyRecord>, Vec<(i64, String)>) {
    split(value, |v| HotkeyRecord::from_value(v, strict))
}

pub fn split_expansions(value: Option<&Value>, strict: bool) -> (Vec<ExpansionRecord>, Vec<(i64, String)>) {
    split(value, |v| ExpansionRecord::from_value(v, strict))
}

fn split<T>(value: Option<&Value>, make: impl Fn(&Value) -> Result<T, String>) -> (Vec<T>, Vec<(i64, String)>) {
    let Some(value) = value else {
        return (Vec::new(), Vec::new());
    };
    let Value::Array(items) = value else {
        return (Vec::new(), vec![(-1, "liste değil".into())]);
    };
    let mut valid = Vec::new();
    let mut dropped = Vec::new();
    for (index, item) in items.iter().enumerate() {
        match make(item) {
            Ok(record) => valid.push(record),
            Err(reason) => dropped.push((index as i64, reason)),
        }
    }
    (valid, dropped)
}

/// The Turkish validation reasons in English (CLI output).
pub fn reason_in_english(reason: &str) -> String {
    if reason == "kayıt bir sözlük değil" {
        return "the entry is not a JSON object".into();
    }
    if reason == "liste değil" {
        return "not a list".into();
    }
    if let Some(rest) = reason.strip_prefix("bilinmeyen eylem türü: ") {
        return format!("unknown action type: {rest}");
    }
    for (tr, en) in [(" anahtarı eksik", " is missing"), (" metin değil", " is not text"), (" boş", " is empty")] {
        if let Some(key) = reason.strip_suffix(tr) {
            return format!("{key}{en}");
        }
    }
    reason.to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hotkey_round_trip_keeps_order_and_extras() {
        let v = json!({"shortcut": "Ctrl+M", "action_type": "open_url", "action_value": "https://macik.com.tr",
                       "enabled": true, "is_rich": false, "future": {"x": 1}});
        let r = HotkeyRecord::from_value(&v, false).unwrap();
        assert_eq!(r.extra.get("future"), Some(&json!({"x": 1})));
        let out = r.to_value_with(&r.action_value);
        assert_eq!(serde_json::to_string(&out).unwrap(), serde_json::to_string(&v).unwrap());
    }

    #[test]
    fn expansion_option_fields_written_only_when_on() {
        let r = ExpansionRecord::new("imza", "Saygılarımla {{tarih}}", false, false, true, true, None);
        let out = r.to_value_with(&r.replacement);
        assert_eq!(out["case"], json!("adapt"));
        assert_eq!(out["immediate"], json!(true));
        assert_eq!(out["dynamic"], json!(true));
        let plain = ExpansionRecord::new("x", "y", false, false, false, false, None);
        let out = plain.to_value_with("y");
        assert_eq!(out.as_object().unwrap().keys().collect::<Vec<_>>(), vec!["trigger", "replacement", "enabled", "is_rich"]);
    }

    #[test]
    fn case_adaptation_needs_a_plain_lowercase_trigger() {
        let mut r = ExpansionRecord::new("Imza", "x", false, false, true, false, None);
        assert!(!r.adapts_case());
        r.trigger = "imza".into();
        assert!(r.adapts_case());
        r.is_rich = true;
        assert!(!r.adapts_case());
        let s = ExpansionRecord::new("pw", "x", false, true, true, false, Some(true));
        assert!(!s.adapts_case());
        assert!(!s.fills_variables());
        assert!(s.is_secret_slot());
        let rich_secret = ExpansionRecord::new("pw", "x", true, true, false, false, None);
        assert!(!rich_secret.is_secret_slot());
    }

    #[test]
    fn validation_reasons() {
        assert_eq!(HotkeyRecord::from_value(&json!([1]), false).unwrap_err(), "kayıt bir sözlük değil");
        assert_eq!(
            HotkeyRecord::from_value(&json!({"shortcut": "a", "action_type": "text"}), false).unwrap_err(),
            "'action_value' anahtarı eksik"
        );
        assert_eq!(
            HotkeyRecord::from_value(&json!({"shortcut": " ", "action_type": "text", "action_value": "x"}), false)
                .unwrap_err(),
            "'shortcut' boş"
        );
        let weird = json!({"shortcut": "a", "action_type": "teleport", "action_value": "x"});
        assert!(HotkeyRecord::from_value(&weird, false).is_ok());
        assert_eq!(HotkeyRecord::from_value(&weird, true).unwrap_err(), "bilinmeyen eylem türü: 'teleport'");
        assert_eq!(
            ExpansionRecord::from_value(&json!({"trigger": "a", "replacement": ""}), true).unwrap_err(),
            "'replacement' boş"
        );
        assert_eq!(reason_in_english("'trigger' boş"), "'trigger' is empty");
        assert_eq!(reason_in_english("'x' anahtarı eksik"), "'x' is missing");
        assert_eq!(reason_in_english("bilinmeyen eylem türü: 'q'"), "unknown action type: 'q'");
    }

    #[test]
    fn enabled_defaults_on_and_split_reports_drops() {
        let list = json!([{"trigger": "a", "replacement": "b"}, 5, {"trigger": "c", "replacement": "d", "enabled": false}]);
        let (ok, dropped) = split_expansions(Some(&list), false);
        assert_eq!(ok.len(), 2);
        assert!(ok[0].enabled);
        assert!(!ok[1].enabled);
        assert_eq!(dropped, vec![(1, "kayıt bir sözlük değil".to_string())]);
        let (ok, dropped) = split_expansions(Some(&json!("x")), false);
        assert!(ok.is_empty());
        assert_eq!(dropped[0].0, -1);
    }
}
