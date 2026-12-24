//! The same items on several PCs, through a folder they all see (OneDrive, Google Drive, a network share).
//!
//! Every PC writes one file, its own, and only reads the others': no file has two writers, so a cloud drive never makes
//! conflict copies. A file holds everything its PC knows (the items of other PCs too), so two PCs that are never on at
//! the same time still meet through a third or through the folder. Per item the latest change wins.
//!
//! Secret values never leave the PC. An item that becomes secret is announced as such, without its value: the other PCs
//! seal their own copy and take the text out of their files. A secret item is never touched by what others say.

use std::collections::{BTreeMap, BTreeSet, HashSet};

use serde_json::{Map, Value, json};

use crate::config::Settings;
use crate::records::{ExpansionRecord, HotkeyRecord, SECRET_PREFIX};

pub const FORMAT: &str = "flexikey-sync";
pub const VERSION: u64 = 1;
/// A larger file is not ours.
pub const MAX_FILE_BYTES: u64 = 20 * 1024 * 1024;
/// A deletion is remembered this long: a PC that was off meanwhile does not bring the item back.
const KEEP_DELETED_MS: i64 = 365 * 24 * 3600 * 1000;
/// The time of an item that was there before syncing began: any dated change is newer.
const UNDATED: i64 = 1;
/// Times beyond this are nonsense (the year 5138) and would block every later change.
const LATEST: i64 = 100_000_000_000_000;

#[derive(Debug, Clone, PartialEq)]
pub enum What {
    Record(Value),
    Deleted,
    /// Secret on the PC that says so; its value is not here.
    Secret,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Entry {
    /// Milliseconds since 1970, but always later than every change known when it was made (clocks differ).
    pub at: i64,
    /// The PC that made the change.
    pub by: String,
    pub what: What,
}

impl Entry {
    fn newer_than(&self, other: &Entry) -> bool {
        (self.at, &self.by) > (other.at, &other.by)
    }
}

/// "e:<trigger>" or "h:<shortcut identity>" → what is known.
pub type Items = BTreeMap<String, Entry>;

/// What one PC wrote.
#[derive(Debug, Clone, PartialEq)]
pub struct Shared {
    pub device: String,
    pub name: String,
    /// When its items last changed (ms).
    pub written: i64,
    pub items: Items,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Unusable {
    /// Not one of ours, or only half there yet.
    NotOurs,
    /// Written by a newer FlexiKey.
    TooNew,
}

fn expansion_key(r: &ExpansionRecord) -> String {
    format!("e:{}", r.identity())
}

fn hotkey_key(r: &HotkeyRecord) -> String {
    format!("h:{}", r.identity())
}

/// A record of either list, checked like an imported one and in the form this version writes.
enum Item {
    Expansion(ExpansionRecord),
    Hotkey(HotkeyRecord),
}

fn read_item(key: &str, value: &Value) -> Option<Item> {
    if key.starts_with("e:") {
        let r = ExpansionRecord::from_value(value, true).ok()?;
        (expansion_key(&r) == key && !r.is_secret_slot() && !r.replacement.starts_with(SECRET_PREFIX)).then_some(Item::Expansion(r))
    } else {
        let r = HotkeyRecord::from_value(value, true).ok()?;
        (hotkey_key(&r) == key && !r.is_secret_slot() && !r.action_value.starts_with(SECRET_PREFIX)).then_some(Item::Hotkey(r))
    }
}

impl Item {
    fn value(&self) -> Value {
        match self {
            Item::Expansion(r) => r.to_value_with(&r.replacement),
            Item::Hotkey(r) => r.to_value_with(&r.action_value),
        }
    }
}

// ------------------------------------------------------------------ files

pub fn items_value(items: &Items) -> Value {
    let map: Map<String, Value> = items
        .iter()
        .map(|(key, e)| {
            let mut o = Map::new();
            o.insert("at".into(), json!(e.at));
            o.insert("by".into(), json!(e.by));
            match &e.what {
                What::Record(r) => o.insert("record".into(), r.clone()),
                What::Deleted => o.insert("deleted".into(), json!(true)),
                What::Secret => o.insert("secret".into(), json!(true)),
            };
            (key.clone(), Value::Object(o))
        })
        .collect();
    Value::Object(map)
}

/// Entries that make no sense are left out: the rest of the file still counts.
pub fn read_items(value: Option<&Value>) -> Items {
    let Some(Value::Object(map)) = value else { return Items::new() };
    map.iter()
        .filter_map(|(key, v)| {
            let at = v.get("at")?.as_i64().filter(|a| (UNDATED..LATEST).contains(a))?;
            let by = v.get("by")?.as_str().filter(|b| !b.is_empty() && b.len() <= 64)?.to_string();
            let is = |name: &str| v.get(name) == Some(&Value::Bool(true));
            let what = if is("deleted") {
                What::Deleted
            } else if is("secret") {
                What::Secret
            } else {
                What::Record(read_item(key, v.get("record")?)?.value())
            };
            (key.starts_with("e:") || key.starts_with("h:")).then(|| (key.clone(), Entry { at, by, what }))
        })
        .collect()
}

impl Shared {
    pub fn to_value(&self) -> Value {
        json!({
            "format": FORMAT,
            "version": VERSION,
            "device": self.device,
            "name": self.name,
            "written": self.written,
            "items": items_value(&self.items),
        })
    }

    pub fn parse(bytes: &[u8]) -> Result<Shared, Unusable> {
        let bytes = bytes.strip_prefix(b"\xEF\xBB\xBF").unwrap_or(bytes);
        let v: Value = serde_json::from_slice(bytes).map_err(|_| Unusable::NotOurs)?;
        if v.get("format").and_then(Value::as_str) != Some(FORMAT) {
            return Err(Unusable::NotOurs);
        }
        if v.get("version").and_then(Value::as_u64).is_none_or(|n| n > VERSION) {
            return Err(Unusable::TooNew);
        }
        let text = |key: &str| v.get(key).and_then(Value::as_str).filter(|s| !s.is_empty() && s.len() <= 256).map(str::to_string);
        Ok(Shared {
            device: text("device").ok_or(Unusable::NotOurs)?,
            name: text("name").unwrap_or_default(),
            written: v.get("written").and_then(Value::as_i64).unwrap_or(0),
            items: read_items(v.get("items")),
        })
    }
}

// ------------------------------------------------------------------ one round

/// What this PC knows, between two rounds.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Known {
    pub items: Items,
    /// The first round is over. Until then nothing counts as deleted here: the items of the folder come first.
    pub joined: bool,
    /// What was secret here in the last round (never written into the shared file).
    pub secret: BTreeSet<String>,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Changes {
    pub added: usize,
    pub updated: usize,
    pub removed: usize,
}

impl Changes {
    pub fn total(&self) -> usize {
        self.added + self.updated + self.removed
    }
}

/// One round: notes what changed here since the last one, takes what is newer elsewhere, and brings `settings` in step.
/// Afterwards `known.items` is what this PC's file should say.
pub fn round(settings: &mut Settings, known: &mut Known, others: &[Shared], me: &str, hotkeys: bool, now_ms: i64) -> Changes {
    let wanted = |key: &str| hotkeys || key.starts_with("e:");
    known.items.retain(|key, _| wanted(key));

    let latest = others.iter().flat_map(|o| o.items.values()).chain(known.items.values()).map(|e| e.at).max().unwrap_or(0);
    let now = now_ms.max(latest + 1).min(LATEST - 1);
    let mine = |at: i64, what: What| Entry { at, by: me.to_string(), what };

    // ---- what changed here
    let mut here: Vec<(String, Option<Value>)> = settings
        .expansions
        .iter()
        .map(|r| (expansion_key(r), (!r.is_secret_slot()).then(|| r.to_value_with(&r.replacement))))
        .collect();
    if hotkeys {
        here.extend(settings.hotkeys.iter().map(|r| (hotkey_key(r), (!r.is_secret_slot()).then(|| r.to_value_with(&r.action_value)))));
    }
    let secret: BTreeSet<String> = here.iter().filter(|(_, v)| v.is_none()).map(|(k, _)| k.clone()).collect();
    let mut present: HashSet<String> = HashSet::new();
    for (key, value) in here {
        // the same trigger twice (an edited file): the first one counts, like in the engine
        if !present.insert(key.clone()) {
            continue;
        }
        let old = known.items.get(&key).map(|e| &e.what);
        let entry = match (value, old) {
            (Some(value), None) => mine(if known.joined { now } else { UNDATED }, What::Record(value)),
            // rejoining (the settings file was damaged): what was known is right, not what is here
            (_, Some(_)) if !known.joined => continue,
            (Some(value), Some(What::Record(old))) if *old == value => continue,
            (Some(value), Some(_)) => mine(now, What::Record(value)),
            // made secret here just now; an old secret says nothing when another PC opened its own copy again
            (None, Some(What::Record(_))) if !known.secret.contains(&key) => mine(now, What::Secret),
            // a secret nobody else knows is not even named
            (None, _) => continue,
        };
        known.items.insert(key, entry);
    }
    if known.joined {
        for (key, e) in known.items.iter_mut() {
            if matches!(e.what, What::Record(_)) && !present.contains(key) {
                *e = mine(now, What::Deleted);
            }
        }
    }
    known.joined = true;

    // ---- what is newer elsewhere
    for (key, theirs) in others.iter().flat_map(|o| &o.items).filter(|(k, _)| wanted(k)) {
        if secret.contains(key) && !known.items.contains_key(key) {
            continue; // ours stays unnamed
        }
        match known.items.get_mut(key) {
            // never deleted by someone who did not know it: this PC had it before syncing began
            Some(ours) if ours.at == UNDATED && ours.by == me && theirs.what == What::Deleted => ours.at = now,
            Some(ours) if theirs.newer_than(ours) => *ours = theirs.clone(),
            Some(_) => {}
            None => {
                known.items.insert(key.clone(), theirs.clone());
            }
        }
    }
    known.items.retain(|_, e| e.what != What::Deleted || e.at > now_ms - KEEP_DELETED_MS);

    // ---- the settings follow
    let mut changes = Changes::default();
    for (key, e) in &known.items {
        if secret.contains(key) {
            continue;
        }
        let changed = if key.starts_with("e:") {
            let at = settings.expansions.iter().position(|r| expansion_key(r) == *key);
            follow(&mut settings.expansions, at, e, key, |i| if let Item::Expansion(r) = i { Some(r) } else { None }, |r| r.to_value_with(&r.replacement), seal_expansion)
        } else {
            let at = settings.hotkeys.iter().position(|r| hotkey_key(r) == *key);
            follow(&mut settings.hotkeys, at, e, key, |i| if let Item::Hotkey(r) = i { Some(r) } else { None }, |r| r.to_value_with(&r.action_value), seal_hotkey)
        };
        match changed {
            Some(Step::Added) => changes.added += 1,
            Some(Step::Updated) => changes.updated += 1,
            Some(Step::Removed) => changes.removed += 1,
            None => {}
        }
    }
    known.secret = secret;
    changes
}

enum Step {
    Added,
    Updated,
    Removed,
}

fn seal_expansion(r: &mut ExpansionRecord) -> bool {
    r.is_secret = !r.is_rich;
    r.is_secret
}

fn seal_hotkey(r: &mut HotkeyRecord) -> bool {
    r.is_secret = true;
    r.is_secret_slot()
}

/// Brings one item of a list in step with its entry. An item keeps its place; a new one goes to the end.
fn follow<R>(
    list: &mut Vec<R>,
    at: Option<usize>,
    entry: &Entry,
    key: &str,
    own_kind: impl Fn(Item) -> Option<R>,
    value_of: impl Fn(&R) -> Value,
    seal: impl Fn(&mut R) -> bool,
) -> Option<Step> {
    match (&entry.what, at) {
        (What::Record(value), Some(i)) if value_of(&list[i]) == *value => None,
        (What::Record(value), at) => {
            let record = read_item(key, value).and_then(own_kind)?;
            match at {
                Some(i) => {
                    list[i] = record;
                    Some(Step::Updated)
                }
                None => {
                    list.push(record);
                    Some(Step::Added)
                }
            }
        }
        (What::Deleted, Some(i)) => {
            list.remove(i);
            Some(Step::Removed)
        }
        (What::Secret, Some(i)) => seal(&mut list[i]).then_some(Step::Updated),
        (What::Deleted | What::Secret, None) => None,
    }
}

impl Known {
    /// `sync.json`'s part about the items.
    pub fn to_value(&self) -> Value {
        json!({ "joined": self.joined, "secret": self.secret, "items": items_value(&self.items) })
    }

    pub fn read(v: &Value) -> Known {
        let secret = v.get("secret").and_then(Value::as_array).into_iter().flatten().filter_map(|k| k.as_str().map(str::to_string)).collect();
        Known { items: read_items(v.get("items")), joined: v.get("joined") == Some(&Value::Bool(true)), secret }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A PC: its settings, what it knows, and the file it wrote last.
    struct Pc {
        id: &'static str,
        settings: Settings,
        known: Known,
        file: Shared,
    }

    impl Pc {
        fn new(id: &'static str, items: &[(&str, &str)]) -> Pc {
            let mut settings = Settings::default();
            for (t, text) in items {
                settings.expansions.push(ExpansionRecord::new(t, text, false, false, false, false, None));
            }
            let file = Shared { device: id.into(), name: id.to_uppercase(), written: 0, items: Items::new() };
            Pc { id, settings, known: Known::default(), file }
        }

        /// A round against these files, through the file format like in real life.
        fn round(&mut self, others: &[&Shared], now: i64) -> Changes {
            assert_eq!(Known::read(&self.known.to_value()), self.known, "what sync.json keeps is all there is");
            let others: Vec<Shared> = others.iter().map(|s| Shared::parse(&serde_json::to_vec(&s.to_value()).unwrap()).unwrap()).collect();
            let changes = round(&mut self.settings, &mut self.known, &others, self.id, true, now);
            self.file = Shared { device: self.id.into(), name: self.id.to_uppercase(), written: now, items: self.known.items.clone() };
            changes
        }

        fn set(&mut self, trigger: &str, text: &str) {
            match self.settings.find_expansion(trigger) {
                Some(i) => self.settings.expansions[i].replacement = text.into(),
                None => self.settings.expansions.push(ExpansionRecord::new(trigger, text, false, false, false, false, None)),
            }
        }

        fn remove(&mut self, trigger: &str) {
            self.settings.expansions.retain(|r| r.trigger != trigger);
        }

        fn get(&self, trigger: &str) -> Option<&str> {
            self.settings.expansions.iter().find(|r| r.trigger == trigger).map(|r| r.replacement.as_str())
        }

        fn triggers(&self) -> Vec<&str> {
            self.settings.expansions.iter().map(|r| r.trigger.as_str()).collect()
        }
    }

    /// Both PCs, back and forth until nothing changes.
    fn settle(a: &mut Pc, b: &mut Pc, now: i64) {
        for i in 0..4 {
            let left = a.round(&[&b.file], now + i).total();
            if left + b.round(&[&a.file], now + i).total() == 0 && i > 0 {
                return;
            }
        }
        panic!("never settles");
    }

    #[test]
    fn two_pcs_bring_their_items_together_and_follow_each_other() {
        let (mut a, mut b) = (Pc::new("a", &[("mail1", "ev@x"), ("imza", "Ev imzası")]), Pc::new("b", &[("mail2", "okul@x"), ("imza", "Okul imzası")]));
        a.round(&[], 1000);
        assert_eq!(b.round(&[&a.file], 2000), Changes { added: 1, updated: 0, removed: 0 });
        settle(&mut a, &mut b, 3000);
        assert_eq!((a.get("mail2"), b.get("mail1")), (Some("okul@x"), Some("ev@x")));
        assert_eq!(a.get("imza"), b.get("imza"), "the same trigger with two texts: both end with the same one");
        // a change, a new one and a deletion go over; the order of the list stays
        let order: Vec<String> = b.triggers().iter().map(|t| t.to_string()).collect();
        a.set("imza", "Yeni imza");
        a.settings.expansions.iter_mut().find(|r| r.trigger == "mail1").unwrap().enabled = false;
        settle(&mut a, &mut b, 4000);
        assert_eq!((b.get("imza"), b.triggers()), (Some("Yeni imza"), order.iter().map(String::as_str).collect()));
        assert!(!b.settings.expansions[b.settings.find_expansion("mail1").unwrap()].enabled);
        b.remove("mail1");
        b.set("adres", "Karaman");
        settle(&mut a, &mut b, 5000);
        assert_eq!((a.get("mail1"), a.get("adres")), (None, Some("Karaman")));
        // deleted, then written again
        a.set("mail1", "yeni@x");
        settle(&mut a, &mut b, 6000);
        assert_eq!(b.get("mail1"), Some("yeni@x"));
    }

    #[test]
    fn the_last_change_wins_even_with_a_wrong_clock() {
        let (mut a, mut b) = (Pc::new("a", &[("x", "0")]), Pc::new("b", &[]));
        settle(&mut a, &mut b, 9_000_000);
        a.set("x", "saat ileri");
        a.round(&[&b.file], 9_000_100);
        // b's clock is hours behind, but its change comes after it saw a's
        b.round(&[&a.file], 5_000);
        b.set("x", "sonraki");
        b.round(&[&a.file], 5_001);
        a.round(&[&b.file], 9_000_200);
        assert_eq!((a.get("x"), b.get("x")), (Some("sonraki"), Some("sonraki")));
        // both changed without seeing each other: the later one stays on both
        a.set("x", "erken");
        b.set("x", "geç");
        let before = a.file.clone();
        a.round(&[], 9_001_000);
        b.round(&[&before], 9_002_000);
        settle(&mut a, &mut b, 9_003_000);
        assert_eq!((a.get("x"), b.get("x")), (Some("geç"), Some("geç")));
    }

    #[test]
    fn pcs_that_never_meet_are_joined_by_a_third_file() {
        let (mut a, mut b, mut c) = (Pc::new("a", &[("a1", "1")]), Pc::new("b", &[]), Pc::new("c", &[]));
        a.round(&[], 1000);
        b.round(&[&a.file], 2000);
        c.round(&[&b.file], 3000); // a's file is not there any more
        assert_eq!(c.get("a1"), Some("1"));
    }

    #[test]
    fn joining_keeps_what_was_here_and_takes_the_folders_version_of_the_same_trigger() {
        let (mut a, mut b) = (Pc::new("a", &[("eski", "1"), ("ortak", "klasördeki")]), Pc::new("b", &[("eski", "bende de vardı"), ("ortak", "buradaki")]));
        a.round(&[], 1000);
        a.remove("eski");
        a.set("ortak", "klasördeki 2");
        a.round(&[], 2000);
        settle(&mut b, &mut a, 3000);
        assert_eq!(b.get("eski"), Some("bende de vardı"), "a deletion made before this PC joined does not reach its items");
        assert_eq!((a.get("eski"), b.get("ortak")), (Some("bende de vardı"), Some("klasördeki 2")));
    }

    #[test]
    fn a_damaged_settings_file_deletes_nothing_elsewhere() {
        let (mut a, mut b) = (Pc::new("a", &[("x", "1"), ("y", "2")]), Pc::new("b", &[]));
        settle(&mut a, &mut b, 1000);
        a.settings = Settings::default(); // the defaults after a file nobody could read
        a.known.joined = false;
        settle(&mut a, &mut b, 2000);
        assert_eq!((a.triggers().len(), b.triggers().len()), (2, 2));
        // an older copy came back: what was known is right
        a.set("x", "eski hâl");
        a.known.joined = false;
        settle(&mut a, &mut b, 3000);
        assert_eq!((a.get("x"), b.get("x")), (Some("1"), Some("1")));
    }

    #[test]
    fn secrets_stay_here_and_an_item_made_secret_leaves_every_file() {
        let (mut a, mut b) = (Pc::new("a", &[("pp", "parola-1"), ("not", "düz")]), Pc::new("b", &[]));
        a.settings.expansions[0].is_secret = true;
        settle(&mut a, &mut b, 1000);
        assert_eq!(b.triggers(), ["not"]);
        assert!(!a.file.to_value().to_string().contains("pp"), "not even its name");
        // "not" becomes secret on a: b seals its own copy, and no file holds the text any more
        a.settings.expansions[1].is_secret = true;
        settle(&mut a, &mut b, 2000);
        assert!(b.settings.expansions[0].is_secret_slot() && b.get("not") == Some("düz"));
        assert!(!format!("{}{}", a.file.to_value(), b.file.to_value()).contains("düz"));
        // a secret here is never touched: neither by a new text nor by a deletion elsewhere
        b.settings.expansions[0].is_secret = false;
        b.set("not", "b'nin yeni metni");
        settle(&mut a, &mut b, 3000);
        assert_eq!((a.get("not"), b.get("not")), (Some("düz"), Some("b'nin yeni metni")));
        assert!(a.settings.expansions[1].is_secret_slot() && !b.settings.expansions[0].is_secret, "each PC decides for itself");
        assert!(!format!("{}{}", a.file.to_value(), b.file.to_value()).contains("düz"));
        b.remove("not");
        settle(&mut a, &mut b, 4000);
        assert_eq!(a.get("not"), Some("düz"));
        // an own secret with the name of someone's plain item: both stay as they are
        let mut c = Pc::new("c", &[("adres", "gizli adres")]);
        c.settings.expansions[0].is_secret = true;
        a.set("adres", "açık adres");
        a.round(&[], 5000);
        c.round(&[&a.file], 5001);
        assert_eq!(c.get("adres"), Some("gizli adres"));
        assert!(!c.file.to_value().to_string().contains("adres"));
    }

    #[test]
    fn hotkeys_go_along_only_when_asked() {
        let mut settings = Settings::default();
        settings.hotkeys.push(HotkeyRecord::new("Ctrl+Alt+M", "open_url", "https://macik.com.tr"));
        let mut known = Known::default();
        round(&mut settings, &mut known, &[], "a", true, 1000);
        assert_eq!(known.items.keys().collect::<Vec<_>>(), ["h:ctrl+alt+m"]);
        let file = Shared { device: "a".into(), name: "A".into(), written: 1, items: known.items.clone() };
        let (mut other, mut theirs) = (Settings::default(), Known::default());
        assert_eq!(round(&mut other, &mut theirs, std::slice::from_ref(&file), "b", false, 2000).total(), 0);
        assert!(theirs.items.is_empty());
        assert_eq!(round(&mut other, &mut theirs, std::slice::from_ref(&file), "b", true, 2000).added, 1);
        assert_eq!(other.hotkeys, settings.hotkeys);
        // switched off: they stay on this PC and only leave its file
        assert_eq!(round(&mut settings, &mut known, &[], "a", false, 3000).total(), 0);
        assert!(known.items.is_empty() && settings.hotkeys.len() == 1);
    }

    #[test]
    fn files_that_are_not_ours_or_make_no_sense_do_no_harm() {
        assert_eq!(Shared::parse(b"{\"a\": 1"), Err(Unusable::NotOurs));
        assert_eq!(Shared::parse(b"{\"expansions\": []}"), Err(Unusable::NotOurs));
        assert_eq!(Shared::parse(br#"{"format":"flexikey-sync","version":2,"device":"x"}"#), Err(Unusable::TooNew));
        let file = Shared::parse(
            br#"{"format":"flexikey-sync","version":1,"device":"x","name":"X","written":5,"items":{
                "e:iyi": {"at": 5, "by": "x", "record": {"trigger": "iyi", "replacement": "tamam", "enabled": true, "is_rich": false}},
                "e:baska": {"at": 5, "by": "x", "record": {"trigger": "ad", "replacement": "uymuyor"}},
                "e:sealed": {"at": 5, "by": "x", "record": {"trigger": "sealed", "replacement": "dpapi1:AAAA"}},
                "e:gizli": {"at": 5, "by": "x", "record": {"trigger": "gizli", "replacement": "x", "is_secret": true}},
                "e:gelecek": {"at": 999999999999999999, "by": "x", "deleted": true},
                "h:f9": {"at": 5, "by": "x", "record": {"shortcut": "f9", "action_type": "hack", "action_value": "x"}},
                "z:ne": {"at": 5, "by": "x", "deleted": true},
                "e:bos": {"at": 5, "by": "x"}}}"#,
        )
        .unwrap();
        assert_eq!(file.items.keys().collect::<Vec<_>>(), ["e:iyi"]);
    }

    #[test]
    fn nothing_changes_when_nothing_changed() {
        let (mut a, mut b) = (Pc::new("a", &[("x", "{{tarih}} İĞÜ"), ("Büyük", "<b>k</b>")]), Pc::new("b", &[]));
        a.settings.expansions[1].is_rich = true;
        settle(&mut a, &mut b, 1000);
        let (fa, fb, sa, sb) = (a.file.items.clone(), b.file.items.clone(), a.settings.clone(), b.settings.clone());
        for i in 0..5 {
            assert_eq!(a.round(&[&b.file], 10_000 + i).total() + b.round(&[&a.file], 10_000 + i).total(), 0);
        }
        assert_eq!((a.file.items, b.file.items, a.settings, b.settings), (fa, fb, sa, sb));
    }

    #[test]
    fn deletions_are_forgotten_after_a_year() {
        let mut a = Pc::new("a", &[("x", "1")]);
        a.round(&[], 1000);
        a.remove("x");
        a.round(&[], 2000);
        assert_eq!(a.known.items["e:x"].what, What::Deleted);
        a.round(&[], 2000 + KEEP_DELETED_MS + 1);
        assert!(a.known.items.is_empty());
    }
}
