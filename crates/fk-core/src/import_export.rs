//! Import and export files: the export document, the strict validation of an imported file (an export of any
//! FlexiKey version or a raw `config.json`) and merging it into the settings.

use chrono::NaiveDateTime;
use serde_json::{Map, Value, json};

use crate::commands::{Risk, classify};
use crate::config::{SecretCodec, Settings, normalize_excluded_apps};
use crate::records::{ExpansionRecord, HotkeyRecord, SECRET_PREFIX, split_expansions, split_hotkeys};
use crate::shortcut::valid_search_hotkey;

pub const SECRET_FROM_OTHER_ACCOUNT: &str = "secret_from_another_account";
/// Largest file the import reads.
pub const MAX_IMPORT_BYTES: u64 = 20 * 1024 * 1024;

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Categories {
    pub hotkeys: bool,
    pub expansions: bool,
    /// Theme, accent, language and design (1.x exported the theme only).
    pub appearance: bool,
    pub behavior: bool,
    pub update: bool,
}

impl Categories {
    pub fn all() -> Categories {
        Categories { hotkeys: true, expansions: true, appearance: true, behavior: true, update: true }
    }
}

const APPEARANCE_KEYS: [&str; 4] = ["theme", "accent", "language", "design"];
const BEHAVIOR_KEYS: [&str; 7] = [
    "start_minimized",
    "show_notifications",
    "expand_in_remote_windows",
    "excluded_apps",
    "search_hotkey",
    "undo_backspace",
    "pause_hotkey",
];
const UPDATE_KEYS: [&str; 4] = ["update_url", "auto_update_check", "auto_update_install", "last_update_check"];

/// `FlexiKey_Ayarlar_20261221_093000.json` / `FlexiKey_Settings_…`.
pub fn export_filename(lang: &str, now: &NaiveDateTime) -> String {
    let word = if lang == "tr" { "Ayarlar" } else { "Settings" };
    format!("FlexiKey_{word}_{}.json", now.format("%Y%m%d_%H%M%S"))
}

/// The export document. Secret values are written as plain text, and only when `include_secrets` (the user said
/// yes); secrets this account cannot open are never written.
pub fn export_document(settings: &Settings, what: Categories, include_secrets: bool) -> Value {
    let mut out = Map::new();
    if what.hotkeys {
        let list: Vec<Value> = settings
            .hotkeys
            .iter()
            .filter(|r| !(r.is_secret_slot() && (!include_secrets || r.is_locked())))
            .map(|r| r.to_value_with(&r.action_value))
            .collect();
        out.insert("hotkeys".into(), Value::Array(list));
    }
    if what.expansions {
        let list: Vec<Value> = settings
            .expansions
            .iter()
            .filter(|r| !(r.is_secret_slot() && (!include_secrets || r.is_locked())))
            .map(|r| r.to_value_with(&r.replacement))
            .collect();
        out.insert("expansions".into(), Value::Array(list));
    }
    let mut copy = |keys: &[&str]| {
        for key in keys {
            if let Some(v) = settings.doc.get(*key) {
                out.insert((*key).into(), v.clone());
            }
        }
    };
    if what.appearance {
        copy(&APPEARANCE_KEYS);
    }
    if what.behavior {
        copy(&BEHAVIOR_KEYS);
    }
    if what.update {
        copy(&UPDATE_KEYS);
    }
    Value::Object(out)
}

/// The CLI export: the records only, never secrets.
pub fn cli_export_document(settings: &Settings) -> Value {
    export_document(settings, Categories { hotkeys: true, expansions: true, ..Default::default() }, false)
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DroppedSecret {
    pub kind: &'static str,
    pub index: usize,
    pub name: String,
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct ImportPlan {
    /// Settings to apply (valid values only).
    pub updates: Map<String, Value>,
    /// Some when the file has the list and the category was chosen.
    pub hotkeys: Option<Vec<HotkeyRecord>>,
    pub expansions: Option<Vec<ExpansionRecord>>,
    pub dropped_hotkeys: Vec<(i64, String)>,
    pub dropped_expansions: Vec<(i64, String)>,
    /// Secrets sealed by another Windows account or PC (raw config.json).
    pub dropped_secrets: Vec<DroppedSecret>,
    /// Setting keys whose value was not valid.
    pub rejected: Vec<String>,
    /// Top-level keys of the file that are neither records nor chosen settings.
    pub ignored_keys: Vec<String>,
}

fn is_bool(v: &Value) -> bool {
    v.is_boolean()
}

fn short_string(max: usize) -> impl Fn(&Value) -> bool {
    move |v| matches!(v, Value::String(s) if !s.is_empty() && s.chars().count() <= max)
}

/// Validates a parsed file strictly; nothing is written. A root that is not an object is an error.
pub fn prepare_import(file: &Value, what: Categories, codec: &dyn SecretCodec) -> Result<ImportPlan, &'static str> {
    let Value::Object(file) = file else {
        return Err("the file is not a JSON object");
    };
    let mut plan = ImportPlan::default();

    if what.hotkeys && file.contains_key("hotkeys") {
        let (records, dropped) = split_hotkeys(file.get("hotkeys"), true);
        plan.dropped_hotkeys = dropped;
        let mut kept = Vec::new();
        for (index, mut r) in records.into_iter().enumerate() {
            r.shortcut = r.shortcut.trim().to_string();
            r.extra = Map::new();
            if r.is_secret_slot() && r.action_value.starts_with(SECRET_PREFIX) {
                match codec.open(&r.action_value).filter(|p| !p.is_empty()) {
                    Some(plain) => r.action_value = plain,
                    None => {
                        plan.dropped_secrets.push(DroppedSecret { kind: "hotkeys", index, name: r.shortcut.clone() });
                        continue;
                    }
                }
            }
            kept.push(r);
        }
        plan.hotkeys = Some(kept);
    }
    if what.expansions && file.contains_key("expansions") {
        let (records, dropped) = split_expansions(file.get("expansions"), true);
        plan.dropped_expansions = dropped;
        let mut kept = Vec::new();
        for (index, mut r) in records.into_iter().enumerate() {
            r.trigger = r.trigger.trim().to_string();
            r.extra = Map::new();
            if r.is_secret_slot() && r.replacement.starts_with(SECRET_PREFIX) {
                match codec.open(&r.replacement).filter(|p| !p.is_empty()) {
                    Some(plain) => r.replacement = plain,
                    None => {
                        plan.dropped_secrets.push(DroppedSecret {
                            kind: "expansions",
                            index,
                            name: r.trigger.clone(),
                        });
                        continue;
                    }
                }
            }
            kept.push(r);
        }
        plan.expansions = Some(kept);
    }

    let accept = |key: &str, check: &dyn Fn(&Value) -> bool, plan: &mut ImportPlan| {
        if let Some(v) = file.get(key) {
            if check(v) {
                plan.updates.insert(key.into(), v.clone());
            } else {
                plan.rejected.push(key.into());
            }
        }
    };
    if what.appearance {
        accept("theme", &short_string(32), &mut plan);
        accept("accent", &short_string(32), &mut plan);
        accept("language", &short_string(16), &mut plan);
        accept("design", &|v| v == "neumorphic" || v == "glass", &mut plan);
    }
    if what.behavior {
        accept("start_minimized", &is_bool, &mut plan);
        accept("show_notifications", &is_bool, &mut plan);
        accept("expand_in_remote_windows", &is_bool, &mut plan);
        accept("undo_backspace", &is_bool, &mut plan);
        if let Some(v) = file.get("excluded_apps") {
            if v.is_array() {
                plan.updates.insert("excluded_apps".into(), json!(normalize_excluded_apps(v)));
            } else {
                plan.rejected.push("excluded_apps".into());
            }
        }
        let hotkey = |v: &Value| matches!(v, Value::String(s) if valid_search_hotkey(s));
        accept("search_hotkey", &hotkey, &mut plan);
        accept("pause_hotkey", &hotkey, &mut plan);
    }
    if what.update {
        accept(
            "update_url",
            &|v| matches!(v, Value::String(s) if s.is_empty() || s.to_lowercase().starts_with("https://")),
            &mut plan,
        );
        accept("auto_update_check", &is_bool, &mut plan);
        accept("auto_update_install", &is_bool, &mut plan);
        accept("last_update_check", &|v| v.is_null() || v.is_string(), &mut plan);
    }
    for key in file.keys() {
        if key != "hotkeys" && key != "expansions" && !plan.updates.contains_key(key) && !plan.rejected.contains(key) {
            plan.ignored_keys.push(key.clone());
        }
    }
    Ok(plan)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    /// Add what is new, keep everything (default in the window; the only mode of the CLI).
    Merge,
    /// The imported lists replace the saved ones.
    Replace,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Skipped {
    pub kind: &'static str,
    pub id: String,
    pub action: Option<String>,
    /// `exists`, `duplicate`, `risky_action`.
    pub reason: &'static str,
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ApplyReport {
    pub added_hotkeys: usize,
    pub added_expansions: usize,
    pub replaced_hotkeys: bool,
    pub replaced_expansions: bool,
    pub settings_changed: usize,
    pub skipped: Vec<Skipped>,
}

impl ApplyReport {
    pub fn changed(&self) -> bool {
        self.added_hotkeys + self.added_expansions + self.settings_changed > 0
            || self.replaced_hotkeys
            || self.replaced_expansions
    }
}

/// Applies a plan. Duplicates inside the file keep the first one; in Merge mode records whose shortcut or trigger
/// already exists are skipped. Without `allow_risky`, hotkeys whose action is not plain (power, programs, files,
/// free command lines) are skipped (the CLI's rule; the window shows the risks and asks first).
pub fn apply_import(settings: &mut Settings, plan: ImportPlan, mode: Mode, allow_risky: bool) -> ApplyReport {
    let mut report = ApplyReport::default();
    if let Some(hotkeys) = plan.hotkeys {
        let mut seen: Vec<String> = Vec::new();
        let mut incoming = Vec::new();
        for r in hotkeys {
            let id = r.identity();
            let skip = |reason| Skipped { kind: "hotkeys", id: r.shortcut.clone(), action: Some(r.action_type.clone()), reason };
            if seen.contains(&id) {
                report.skipped.push(skip("duplicate"));
                continue;
            }
            seen.push(id.clone());
            if mode == Mode::Merge && settings.find_hotkey(&id).is_some() {
                report.skipped.push(skip("exists"));
                continue;
            }
            if !allow_risky && classify(&r.action_type, &r.action_value) != Risk::Normal {
                report.skipped.push(skip("risky_action"));
                continue;
            }
            incoming.push(r);
        }
        report.added_hotkeys = incoming.len();
        match mode {
            Mode::Merge => settings.hotkeys.extend(incoming),
            Mode::Replace => {
                settings.hotkeys = incoming;
                report.replaced_hotkeys = true;
            }
        }
    }
    if let Some(expansions) = plan.expansions {
        let mut seen: Vec<String> = Vec::new();
        let mut incoming = Vec::new();
        for r in expansions {
            let skip = |reason| Skipped { kind: "expansions", id: r.trigger.clone(), action: None, reason };
            if seen.contains(&r.trigger) {
                report.skipped.push(skip("duplicate"));
                continue;
            }
            seen.push(r.trigger.clone());
            if mode == Mode::Merge && settings.find_expansion(&r.trigger).is_some() {
                report.skipped.push(skip("exists"));
                continue;
            }
            incoming.push(r);
        }
        report.added_expansions = incoming.len();
        match mode {
            Mode::Merge => settings.expansions.extend(incoming),
            Mode::Replace => {
                settings.expansions = incoming;
                report.replaced_expansions = true;
            }
        }
    }
    for (key, value) in plan.updates {
        if settings.doc.get(&key) != Some(&value) {
            settings.doc.insert(key, value);
            report.settings_changed += 1;
        }
    }
    report
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::NoCodec;
    use chrono::NaiveDate;

    struct Opener;
    impl SecretCodec for Opener {
        fn seal(&self, p: &str) -> Option<String> {
            Some(format!("dpapi1:{p}"))
        }
        fn open(&self, t: &str) -> Option<String> {
            t.strip_prefix("dpapi1:").filter(|b| *b != "FOREIGN").map(str::to_string)
        }
        fn available(&self) -> bool {
            true
        }
    }

    fn settings() -> Settings {
        let mut s = Settings::default();
        s.expansions.push(ExpansionRecord::new("imza", "Saygılarımla", false, false, false, false, None));
        s.expansions.push(ExpansionRecord::new("pw", "parola", false, true, false, false, None));
        s.hotkeys.push(HotkeyRecord::new("ctrl+m", "open_url", "https://macik.com.tr"));
        s
    }

    #[test]
    fn export_leaves_secrets_out_unless_asked() {
        let s = settings();
        let doc = export_document(&s, Categories::all(), false);
        assert_eq!(doc["expansions"].as_array().unwrap().len(), 1);
        let doc = export_document(&s, Categories::all(), true);
        assert_eq!(doc["expansions"][1]["replacement"], json!("parola"));
        assert_eq!(doc["expansions"][1]["is_secret"], json!(true));
        assert_eq!(doc["accent"], json!("cyan"));
        assert_eq!(doc["design"], json!("neumorphic"));
        let cli = cli_export_document(&s);
        assert_eq!(cli.as_object().unwrap().len(), 2);
        assert_eq!(cli["expansions"].as_array().unwrap().len(), 1);
        let when = NaiveDate::from_ymd_opt(2026, 12, 21).unwrap().and_hms_opt(9, 30, 0).unwrap();
        assert_eq!(export_filename("tr", &when), "FlexiKey_Ayarlar_20261221_093000.json");
        assert_eq!(export_filename("en", &when), "FlexiKey_Settings_20261221_093000.json");
    }

    #[test]
    fn strict_import_validation_and_raw_config_secrets() {
        let file = json!({
            "hotkeys": [
                {"shortcut": " ctrl+k ", "action_type": "text", "action_value": "x", "junk": 1},
                {"shortcut": "ctrl+j", "action_type": "teleport", "action_value": "x"}
            ],
            "expansions": [
                {"trigger": "a", "replacement": "dpapi1:mine", "is_secret": true},
                {"trigger": "b", "replacement": "dpapi1:FOREIGN", "is_secret": true},
                {"trigger": "c", "replacement": "", "enabled": true}
            ],
            "theme": "dark", "update_url": "http://insecure", "search_hotkey": "ctrl+shift+space",
            "window_state": "abc"
        });
        let plan = prepare_import(&file, Categories::all(), &Opener).unwrap();
        let hk = plan.hotkeys.as_ref().unwrap();
        assert_eq!(hk.len(), 1);
        assert_eq!(hk[0].shortcut, "ctrl+k");
        assert!(hk[0].extra.is_empty());
        assert_eq!(plan.dropped_hotkeys, vec![(1, "bilinmeyen eylem türü: 'teleport'".to_string())]);
        let ex = plan.expansions.as_ref().unwrap();
        assert_eq!(ex.len(), 1);
        assert_eq!(ex[0].replacement, "mine");
        assert_eq!(plan.dropped_secrets, vec![DroppedSecret { kind: "expansions", index: 1, name: "b".into() }]);
        assert_eq!(plan.dropped_expansions, vec![(2, "'replacement' boş".to_string())]);
        assert_eq!(plan.rejected, vec!["update_url".to_string()]);
        assert_eq!(plan.updates.get("theme"), Some(&json!("dark")));
        assert_eq!(plan.ignored_keys, vec!["window_state".to_string()]);
        assert!(prepare_import(&json!([1]), Categories::all(), &NoCodec).is_err());
    }

    #[test]
    fn merge_skips_existing_duplicates_and_risky() {
        let mut s = settings();
        let file = json!({
            "hotkeys": [
                {"shortcut": "Ctrl+M", "action_type": "text", "action_value": "x"},
                {"shortcut": "ctrl+q", "action_type": "command", "action_value": "bilgisayari_kapat"},
                {"shortcut": "ctrl+e", "action_type": "command", "action_value": "kopyala"}
            ],
            "expansions": [
                {"trigger": "imza", "replacement": "yeni"},
                {"trigger": "yeni", "replacement": "1"},
                {"trigger": "yeni", "replacement": "2"}
            ]
        });
        let plan = prepare_import(&file, Categories::all(), &NoCodec).unwrap();
        let report = apply_import(&mut s, plan, Mode::Merge, false);
        assert_eq!((report.added_hotkeys, report.added_expansions), (1, 1));
        let reasons: Vec<(&str, &str)> = report.skipped.iter().map(|k| (k.id.as_str(), k.reason)).collect();
        assert_eq!(
            reasons,
            vec![("Ctrl+M", "exists"), ("ctrl+q", "risky_action"), ("imza", "exists"), ("yeni", "duplicate")]
        );
        assert_eq!(s.expansions.len(), 3);
        assert_eq!(s.expansions[2].replacement, "1");
        assert!(report.changed());
    }

    #[test]
    fn replace_mode_swaps_the_lists() {
        let mut s = settings();
        let file = json!({"expansions": [{"trigger": "z", "replacement": "son"}], "show_notifications": false});
        let plan = prepare_import(&file, Categories::all(), &NoCodec).unwrap();
        let report = apply_import(&mut s, plan, Mode::Replace, true);
        assert!(report.replaced_expansions && !report.replaced_hotkeys);
        assert_eq!(s.expansions.len(), 1);
        assert_eq!(s.hotkeys.len(), 1);
        assert!(!s.bool_of("show_notifications"));
        assert_eq!(report.settings_changed, 1);
    }
}
