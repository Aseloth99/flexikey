//! The same items on several PCs, through a folder they all see (OneDrive, Google Drive, a network share).
//!
//! Every PC writes one file, its own, and only reads the others': no file has two writers, so a cloud drive never makes
//! conflict copies. A file holds everything its PC knows (the items of other PCs too), so two PCs that are never on at
//! the same time still meet through a third or through the folder. Per item the latest change wins.
//!
//! Secret values never leave the PC. An item that becomes secret is announced as such, without its value: the other PCs
//! seal their own copy and take the text out of their files. A secret item is never touched by what others say.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use serde_json::{Map, Value, json};

use crate::commands::{Risk, classify};
use crate::config::Settings;
use crate::records::{ExpansionRecord, HotkeyRecord, SECRET_PREFIX};

pub const FORMAT: &str = "flexikey-sync";
pub const VERSION: u64 = 1;
/// A larger file is not ours.
pub const MAX_FILE_BYTES: u64 = 20 * 1024 * 1024;
/// A deletion is remembered this long: a PC that was off meanwhile does not bring the item back.
const KEEP_DELETED_MS: i64 = 365 * 24 * 3600 * 1000;
/// A change dated further ahead than this comes from a clock that is wrong by years.
const AHEAD_MS: i64 = KEEP_DELETED_MS;
/// No clock can be before this program was written (August 2026).
const BUILT: i64 = 1_785_500_000_000;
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
    /// The last change of another PC (or the secret) this one was made on top of, its time and PC: whoever still has
    /// that one loses nothing.
    pub over: Option<(i64, String)>,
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
    /// When the PC was last there, give or take a month (ms).
    pub alive: i64,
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
            if let Some((at, by)) = &e.over {
                o.insert("over".into(), json!([at, by]));
            }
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
            let over = v.get("over").and_then(|o| Some((o.get(0)?.as_i64()?, o.get(1)?.as_str()?.to_string())));
            (key.starts_with("e:") || key.starts_with("h:")).then(|| (key.clone(), Entry { at, by, what, over }))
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
            "alive": self.alive,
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
            alive: v.get("alive").and_then(Value::as_i64).unwrap_or(0),
            items: read_items(v.get("items")),
        })
    }
}

// ------------------------------------------------------------------ one round

/// What this PC knows, between two rounds.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Known {
    pub items: Items,
    /// The expansions joined: from then on, one that is gone here was deleted here.
    pub joined: bool,
    /// The same for the hotkeys (they may join later).
    pub hotkeys_joined: bool,
    /// Items that were here before joining and have not met the folder yet: there the folder's version counts.
    pub fresh: BTreeSet<String>,
    /// What was secret here in the last round (never written into the shared file).
    pub secret: BTreeSet<String>,
    /// Hotkeys from the folder that start a program: key → what they start. The first press asks.
    pub ask: BTreeMap<String, String>,
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Changes {
    pub added: usize,
    pub updated: usize,
    pub removed: usize,
    /// Changed here and elsewhere, neither knowing of the other, and the one elsewhere is newer (triggers and keys).
    pub lost: Vec<String>,
}

impl Changes {
    pub fn total(&self) -> usize {
        self.added + self.updated + self.removed
    }
}

/// What a hotkey that starts a program would start (None: it does nothing of the kind).
pub fn starts(r: &HotkeyRecord) -> Option<String> {
    matches!(classify(&r.action_type, &r.action_value), Risk::Launch | Risk::Custom).then(|| format!("{}: {}", r.action_type, r.action_value))
}

/// Everything is replaced by a file (a backup, an import): what is secret now stays so, or an old open copy of it would
/// go to the other PCs.
pub fn keep_secrets(before: &Settings, after: &mut Settings) {
    let secret: HashSet<String> = before.expansions.iter().filter(|r| r.is_secret_slot()).map(expansion_key).collect();
    for r in after.expansions.iter_mut().filter(|r| !r.is_secret_slot() && secret.contains(&expansion_key(r))) {
        seal_expansion(r);
    }
    let secret: HashSet<String> = before.hotkeys.iter().filter(|r| r.is_secret_slot()).map(hotkey_key).collect();
    for r in after.hotkeys.iter_mut().filter(|r| !r.is_secret_slot() && secret.contains(&hotkey_key(r))) {
        seal_hotkey(r);
    }
}

/// The newest word on every item in these files.
fn newest<'a>(files: &[&'a Shared], joined: bool, now_ms: i64, limit: i64) -> BTreeMap<&'a str, &'a Entry> {
    // The file of a PC that has not been on for a year still holds what was deleted since, and nobody remembers the
    // deletions any more. A PC that joins takes even that, when there is nothing else.
    // (a PC whose clock is years behind still dates its changes after those it knows)
    let alive = |f: &Shared| f.items.values().map(|e| e.at).max().unwrap_or(0).max(f.alive).max(f.written) > now_ms - KEEP_DELETED_MS;
    let all = !joined && !files.iter().any(|f| alive(f));
    let mut out: BTreeMap<&str, &Entry> = BTreeMap::new();
    for (key, e) in files.iter().filter(|f| all || alive(f)).flat_map(|f| &f.items).filter(|(_, e)| e.at <= limit) {
        match out.get(key.as_str()) {
            Some(old) if !e.newer_than(old) => {}
            _ => drop(out.insert(key, e)),
        }
    }
    out
}

/// One round: notes what changed here since the last one, takes what is newer elsewhere, and brings `settings` in step.
/// Afterwards `known.items` is what this PC's file should say. `files`: what the folder holds, the own file included
/// (a PC set back to an older state finds there what it knew); None when the folder is away: then only what changed here
/// is noted, with the time it happened.
pub fn round(settings: &mut Settings, known: &mut Known, files: Option<&[&Shared]>, me: &str, hotkeys: bool, now_ms: i64) -> Changes {
    let wanted = |key: &str| hotkeys || key.starts_with("e:");
    known.items.retain(|key, _| wanted(key));
    known.fresh.retain(|key| wanted(key));
    known.hotkeys_joined &= hotkeys;
    let joined = |known: &Known, key: &str| if key.starts_with("e:") { known.joined } else { known.hotkeys_joined };

    // A date far ahead (a clock that was wrong by years) would win for years: it does not count. Only a clock that is
    // itself impossible has no say in that.
    let limit = if now_ms < BUILT { LATEST } else { now_ms + AHEAD_MS };
    known.items.values_mut().filter(|e| e.at > limit).for_each(|e| e.at = now_ms);
    let theirs: BTreeMap<&str, &Entry> = newest(files.unwrap_or_default(), known.joined, now_ms, limit).into_iter().filter(|(k, _)| wanted(k)).collect();

    let latest = theirs.values().map(|e| e.at).chain(known.items.values().map(|e| e.at)).max().unwrap_or(0);
    let now = now_ms.max(latest + 1).min(LATEST - 1);
    let mine = |at: i64, old: Option<&Entry>, what: What| {
        let over = old.and_then(|e| if e.by == me && e.what != What::Secret { e.over.clone() } else { Some((e.at, e.by.clone())) });
        Entry { at, by: me.to_string(), what, over }
    };

    // ---- what changed here
    let mut here: Vec<(String, Option<Value>)> = settings
        .expansions
        .iter()
        .map(|r| (expansion_key(r), (!r.is_secret_slot()).then(|| r.to_value_with(&r.replacement))))
        .collect();
    if hotkeys {
        here.extend(settings.hotkeys.iter().map(|r| (hotkey_key(r), (!r.is_secret_slot()).then(|| r.to_value_with(&r.action_value)))));
    }
    let mut secret: BTreeSet<String> = here.iter().filter(|(_, v)| v.is_none()).map(|(k, _)| k.clone()).collect();
    let mut present: HashSet<String> = HashSet::new();
    for (key, value) in here {
        // the same trigger twice (an edited file): the first one counts, like in the engine
        if !present.insert(key.clone()) {
            continue;
        }
        let old = known.items.get(&key);
        let entry = match (value, old.map(|e| &e.what)) {
            // made secret here just now; an old secret says nothing when another PC opened its own copy again
            (None, Some(What::Record(_))) if !known.secret.contains(&key) => mine(now, old, What::Secret),
            // a secret nobody else knows is not even named
            (None, _) => continue,
            (Some(value), None) if joined(known, &key) => mine(now, None, What::Record(value)),
            (Some(value), None) => {
                known.items.insert(key.clone(), mine(UNDATED, None, What::Record(value)));
                known.fresh.insert(key);
                continue;
            }
            // rejoining (the settings file was damaged): what was known is right, not what is here
            (_, Some(_)) if !joined(known, &key) => continue,
            (Some(value), Some(What::Record(old))) if *old == value => continue,
            (Some(value), Some(_)) => mine(now, old, What::Record(value)),
        };
        known.fresh.remove(&key);
        known.items.insert(key, entry);
    }
    let gone: Vec<String> = known
        .items
        .iter()
        .filter(|(key, e)| matches!(e.what, What::Record(_)) && !present.contains(*key) && joined(known, key))
        .map(|(key, _)| key.clone())
        .collect();
    for key in gone {
        let entry = mine(now, known.items.get(&key), What::Deleted);
        known.fresh.remove(&key);
        known.items.insert(key, entry);
    }
    known.joined = true;
    known.hotkeys_joined = hotkeys;

    // ---- what is newer elsewhere
    let mut changes = Changes::default();
    let mut taken: HashSet<&str> = HashSet::new();
    for (key, theirs) in theirs {
        if secret.contains(key) && !known.items.contains_key(key) {
            continue; // ours stays unnamed
        }
        let Some(ours) = known.items.get_mut(key) else {
            known.items.insert(key.to_string(), theirs.clone());
            taken.insert(key);
            continue;
        };
        let knew = theirs.over.as_ref().is_some_and(|(at, by)| (*at, by) == (ours.at, &ours.by));
        let fresh = known.fresh.contains(key);
        if fresh && theirs.what == What::Deleted {
            ours.at = now; // never deleted by someone who did not know it: this PC had it before it joined
        } else if ours.what == What::Secret && matches!(theirs.what, What::Record(_)) && !knew && theirs.newer_than(ours) {
            // edited by someone who did not know that it is secret by now: said again, or the text would stay in the folder
            *ours = mine(now, Some(theirs), What::Secret);
        } else if fresh || theirs.newer_than(ours) {
            if ours.by == me && theirs.by != me && !knew && matches!(ours.what, What::Record(_)) && ours.what != theirs.what && theirs.what != What::Secret {
                changes.lost.push(key[2..].to_string());
            }
            *ours = theirs.clone();
            taken.insert(key);
        }
    }
    if files.is_some() {
        known.fresh.clear();
    }

    // ---- the settings follow
    let mut expansions = Slots::new(std::mem::take(&mut settings.expansions), expansion_key);
    let mut keys = Slots::new(std::mem::take(&mut settings.hotkeys), hotkey_key);
    for (key, e) in &known.items {
        if secret.contains(key) {
            continue;
        }
        let step = if key.starts_with("e:") {
            expansions.follow(key, e, |i| if let Item::Expansion(r) = i { Some(r) } else { None }, |r| r.to_value_with(&r.replacement), seal_expansion)
        } else {
            let before = keys.get(key).and_then(starts);
            let step = keys.follow(key, e, |i| if let Item::Hotkey(r) = i { Some(r) } else { None }, |r| r.to_value_with(&r.action_value), seal_hotkey);
            // whatever the file says about who made it
            let foreign = e.by != me || taken.contains(key.as_str());
            if let (true, Some(new)) = (step.is_some() && foreign, keys.get(key).and_then(starts).filter(|new| Some(new) != before.as_ref())) {
                known.ask.insert(key.clone(), new);
            }
            step
        };
        match step {
            Some(Step::Added) => changes.added += 1,
            Some(Step::Updated) => changes.updated += 1,
            Some(Step::Removed) => changes.removed += 1,
            None => {}
        }
        if e.what == What::Secret && step.is_some() {
            secret.insert(key.clone());
        }
    }
    // changed or deleted here: nothing to ask any more
    known.ask.retain(|key, what| keys.get(key).and_then(starts).as_ref() == Some(what));
    settings.expansions = expansions.into_list();
    settings.hotkeys = keys.into_list();
    known.items.retain(|_, e| e.what != What::Deleted || e.at > now_ms - KEEP_DELETED_MS);
    known.secret = secret;
    changes
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Step {
    Added,
    Updated,
    Removed,
}

/// Formatted text cannot be secret: it becomes plain first (a picture alone keeps its code), or it would stay open.
fn sealable(text: &mut String, is_rich: &mut bool) {
    if std::mem::take(is_rich) {
        let plain = crate::html::to_plain(text);
        if !plain.trim().is_empty() {
            *text = plain;
        }
    }
}

fn seal_expansion(r: &mut ExpansionRecord) -> bool {
    sealable(&mut r.replacement, &mut r.is_rich);
    r.is_secret = true;
    true
}

/// Only a text can be secret; another action under the same keys is something of this PC's own.
fn seal_hotkey(r: &mut HotkeyRecord) -> bool {
    if r.action_type != "text" {
        return false;
    }
    sealable(&mut r.action_value, &mut r.is_rich);
    r.is_secret = true;
    true
}

/// A list while it follows: found by key at once (thousands of items, every few seconds).
struct Slots<R> {
    list: Vec<Option<R>>,
    at: HashMap<String, Vec<usize>>,
}

impl<R> Slots<R> {
    fn new(list: Vec<R>, key: impl Fn(&R) -> String) -> Slots<R> {
        let mut at: HashMap<String, Vec<usize>> = HashMap::with_capacity(list.len());
        for (i, r) in list.iter().enumerate() {
            at.entry(key(r)).or_default().push(i);
        }
        Slots { list: list.into_iter().map(Some).collect(), at }
    }

    fn get(&self, key: &str) -> Option<&R> {
        self.at.get(key).and_then(|at| self.list[at[0]].as_ref())
    }

    fn into_list(self) -> Vec<R> {
        self.list.into_iter().flatten().collect()
    }

    /// Brings one item in step with its entry. An item keeps its place; a new one goes to the end.
    fn follow(
        &mut self,
        key: &str,
        entry: &Entry,
        own_kind: impl Fn(Item) -> Option<R>,
        value_of: impl Fn(&R) -> Value,
        seal: impl Fn(&mut R) -> bool,
    ) -> Option<Step> {
        let at = self.at.get(key).map(|at| at[0]);
        match (&entry.what, at.and_then(|i| self.list[i].as_mut())) {
            (What::Record(value), Some(r)) if value_of(r) == *value => None,
            (What::Record(value), Some(r)) => {
                *r = read_item(key, value).and_then(own_kind)?;
                Some(Step::Updated)
            }
            (What::Record(value), None) => {
                self.list.push(Some(read_item(key, value).and_then(own_kind)?));
                self.at.insert(key.to_string(), vec![self.list.len() - 1]);
                Some(Step::Added)
            }
            (What::Deleted, Some(_)) => {
                // a second one with the same trigger would bring it back everywhere
                for i in self.at.remove(key).unwrap_or_default() {
                    self.list[i] = None;
                }
                Some(Step::Removed)
            }
            (What::Secret, Some(r)) => seal(r).then_some(Step::Updated),
            (What::Deleted | What::Secret, None) => None,
        }
    }
}

impl Known {
    /// `sync.json`'s part about the items.
    pub fn to_value(&self) -> Value {
        json!({
            "joined": self.joined,
            "hotkeys_joined": self.hotkeys_joined,
            "fresh": self.fresh,
            "secret": self.secret,
            "ask": self.ask,
            "items": items_value(&self.items),
        })
    }

    pub fn read(v: &Value) -> Known {
        let names = |key: &str| v.get(key).and_then(Value::as_array).into_iter().flatten().filter_map(|k| k.as_str().map(str::to_string)).collect();
        let joined = v.get("joined") == Some(&Value::Bool(true));
        Known {
            items: read_items(v.get("items")),
            joined,
            // 2.1.0 had one mark for both
            hotkeys_joined: v.get("hotkeys_joined").and_then(Value::as_bool).unwrap_or(joined),
            fresh: names("fresh"),
            secret: names("secret"),
            ask: v
                .get("ask")
                .and_then(Value::as_object)
                .into_iter()
                .flatten()
                .filter_map(|(k, what)| Some((k.clone(), what.as_str()?.to_string())))
                .collect(),
        }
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
            let file = Shared { device: id.into(), name: id.to_uppercase(), written: 0, alive: 0, items: Items::new() };
            Pc { id, settings, known: Known::default(), file }
        }

        /// A round against these files, through the file format like in real life.
        fn round(&mut self, others: &[&Shared], now: i64) -> Changes {
            self.round_in(Some(others), now)
        }

        /// None: the folder is away.
        fn round_in(&mut self, others: Option<&[&Shared]>, now: i64) -> Changes {
            assert_eq!(Known::read(&self.known.to_value()), self.known, "what sync.json keeps is all there is");
            let read: Vec<Shared> =
                others.unwrap_or_default().iter().map(|s| Shared::parse(&serde_json::to_vec(&s.to_value()).unwrap()).unwrap()).collect();
            let mut files: Vec<&Shared> = read.iter().collect();
            let own = self.file.clone();
            files.push(&own);
            let changes = round(&mut self.settings, &mut self.known, others.map(|_| files.as_slice()), self.id, true, now);
            if others.is_some() {
                self.file = Shared { device: self.id.into(), name: self.id.to_uppercase(), written: now, alive: now, items: self.known.items.clone() };
            }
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
        assert_eq!(b.round(&[&a.file], 2000), Changes { added: 1, updated: 1, removed: 0, lost: vec!["imza".into()] });
        assert_eq!(b.get("imza"), Some("Ev imzası"), "joining: the folder's text stays, whichever PC has the higher id");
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
        // one that was on a before joining and was never touched since is deleted on b: gone on both
        let (mut a, mut b) = (Pc::new("a", &[("eski", "1"), ("kalan", "2")]), Pc::new("b", &[]));
        settle(&mut a, &mut b, 1000);
        b.remove("eski");
        settle(&mut a, &mut b, 2000);
        assert_eq!((a.triggers(), b.triggers()), (vec!["kalan"], vec!["kalan"]));
    }

    #[test]
    fn changes_made_while_the_folder_is_away_keep_their_time() {
        let (mut a, mut b) = (Pc::new("a", &[("x", "0"), ("y", "0")]), Pc::new("b", &[]));
        settle(&mut a, &mut b, 1000);
        // a changes x on Monday without the folder, b on Tuesday; a comes back on Wednesday
        a.set("x", "pazartesi");
        a.remove("y");
        assert_eq!(a.round_in(None, 2000).total(), 0);
        b.set("x", "salı");
        b.round(&[&a.file], 3000);
        let back = a.round(&[&b.file], 4000);
        assert_eq!((back.updated, back.lost), (1, vec!["x".to_string()]), "a's own text goes: the user is told");
        settle(&mut a, &mut b, 4001);
        assert_eq!((a.get("x"), b.get("x"), b.get("y")), (Some("salı"), Some("salı"), None));
        // the settings were damaged and came back older, all while the folder was away
        a.set("x", "eski kopya");
        a.known.joined = false;
        assert_eq!(a.round_in(None, 5000).updated, 1);
        assert_eq!(a.get("x"), Some("salı"));
        // made secret at the same moment: still leaves every file
        a.settings.expansions[0].is_secret = true;
        a.known.joined = false;
        settle(&mut a, &mut b, 6000);
        assert!(b.settings.expansions[0].is_secret_slot() && !format!("{}{}", a.file.to_value(), b.file.to_value()).contains("salı"));
    }

    #[test]
    fn a_change_that_was_seen_is_no_loss() {
        let (mut a, mut b) = (Pc::new("a", &[("x", "0")]), Pc::new("b", &[]));
        settle(&mut a, &mut b, 1000);
        a.set("x", "1");
        settle(&mut a, &mut b, 2000);
        b.set("x", "2");
        b.round(&[&a.file], 3000);
        // changed twice more there before this PC looks
        b.set("x", "3");
        b.round(&[&a.file], 3001);
        b.set("x", "4");
        b.round(&[&a.file], 3002);
        assert_eq!(a.round(&[&b.file], 3003), Changes { updated: 1, ..Changes::default() });
        // both now: the later one stays, the other PC says so
        a.set("x", "a'nın");
        b.set("x", "b'nin");
        let seen = a.file.clone();
        a.round(&[], 4000);
        b.round(&[&seen], 4001);
        assert_eq!(a.round(&[&b.file], 4002).lost, ["x"]);
        assert!(b.round(&[&a.file], 4003).lost.is_empty());
    }

    #[test]
    fn a_formatted_text_made_secret_is_sealed_as_plain_text_elsewhere() {
        let (mut a, mut b) = (Pc::new("a", &[("iban", "<b>TR 12</b> 34")]), Pc::new("b", &[]));
        a.settings.expansions[0].is_rich = true;
        a.settings.hotkeys.push(HotkeyRecord { is_rich: true, ..HotkeyRecord::new("ctrl+alt+i", "text", "<i>TR 12 34</i>") });
        settle(&mut a, &mut b, 1000);
        assert!(b.settings.expansions[0].is_rich);
        // one save makes both plain and secret
        let (e, h) = (&mut a.settings.expansions[0], &mut a.settings.hotkeys[0]);
        (e.is_rich, e.is_secret, e.replacement) = (false, true, "TR 12 34".into());
        (h.is_rich, h.is_secret, h.action_value) = (false, true, "TR 12 34".into());
        settle(&mut a, &mut b, 2000);
        settle(&mut a, &mut b, 3000);
        let theirs = &b.settings;
        assert!(theirs.expansions[0].is_secret_slot() && theirs.hotkeys[0].is_secret_slot());
        assert_eq!((b.get("iban"), theirs.hotkeys[0].action_value.as_str()), (Some("TR 12 34"), "TR 12 34"));
        assert!(!format!("{}{}", a.file.to_value(), b.file.to_value()).contains("TR"));
        // another action under the same keys is not the secret: it stays
        let mut c = Pc::new("c", &[]);
        c.settings.hotkeys.push(HotkeyRecord::new("ctrl+alt+i", "open_url", "https://c.example"));
        settle(&mut c, &mut b, 4000);
        assert_eq!(c.settings.hotkeys[0].action_value, "https://c.example");
        assert!(b.settings.hotkeys[0].is_secret_slot());
    }

    #[test]
    fn what_is_secret_now_stays_secret_when_a_backup_comes_back() {
        let mut now = Pc::new("a", &[("pp", "yeni parola"), ("not", "düz")]).settings;
        now.expansions[0].is_secret = true;
        let mut backup = Pc::new("a", &[("pp", "eski parola"), ("not", "eski")]).settings;
        backup.expansions[0].is_rich = true;
        keep_secrets(&now, &mut backup);
        assert_eq!(backup.expansions.iter().map(|r| r.is_secret_slot()).collect::<Vec<_>>(), [true, false]);
    }

    #[test]
    fn a_hotkey_from_the_folder_that_starts_a_program_is_asked_about() {
        let (mut a, mut b) = (Pc::new("a", &[]), Pc::new("b", &[]));
        for (key, kind, value) in [("ctrl+alt+1", "run_program", "calc.exe"), ("ctrl+alt+2", "open_url", "macik.com.tr"), ("ctrl+alt+3", "command", "dir /s")] {
            a.settings.hotkeys.push(HotkeyRecord::new(key, kind, value));
        }
        b.settings.hotkeys.push(HotkeyRecord::new("ctrl+alt+9", "run_program", "own.exe"));
        settle(&mut a, &mut b, 1000);
        assert_eq!(b.known.ask.keys().collect::<Vec<_>>(), ["h:ctrl+alt+1", "h:ctrl+alt+3"], "neither its own nor an address");
        assert_eq!(a.known.ask.len(), 1);
        // a file that claims to repeat what c itself made is asked about too
        let (mut c, mut forged) = (Pc::new("c", &[]), a.file.clone());
        let e = forged.items.get_mut("h:ctrl+alt+1").unwrap();
        (e.at, e.by) = (1500, "c".into());
        c.round(&[&forged], 1600);
        assert_eq!(c.known.ask["h:ctrl+alt+1"], "run_program: calc.exe");
        // allowed: it does not come back, whatever else changes on it; another program is asked about again
        b.known.ask.clear();
        a.settings.hotkeys[0].enabled = false;
        settle(&mut a, &mut b, 2000);
        assert!(!b.settings.hotkeys.iter().find(|h| h.shortcut == "ctrl+alt+1").unwrap().enabled && b.known.ask.is_empty());
        a.settings.hotkeys[0].action_value = "other.exe".into();
        settle(&mut a, &mut b, 3000);
        assert_eq!(b.known.ask["h:ctrl+alt+1"], "run_program: other.exe");
        // changed here: the user's own word
        b.settings.hotkeys.iter_mut().find(|h| h.shortcut == "ctrl+alt+1").unwrap().action_value = "mine.exe".into();
        b.round(&[&a.file], 4000);
        assert!(b.known.ask.is_empty());
    }

    #[test]
    fn a_clock_wrong_by_years_and_an_old_disk_image_lose_nothing() {
        const T: i64 = 1_798_000_000_000;
        const DAY: i64 = 24 * 3600 * 1000;
        let (mut a, mut b) = (Pc::new("a", &[("x", "0")]), Pc::new("b", &[]));
        settle(&mut a, &mut b, T);
        // a's clock is ten years ahead for a while: what it says then waits, and counts once the clock is right
        a.set("x", "2036");
        a.round(&[&b.file], T + 3650 * DAY);
        assert_eq!(b.round(&[&a.file], T + DAY).total(), 0);
        settle(&mut a, &mut b, T + 2 * DAY);
        assert_eq!(b.get("x"), Some("2036"));
        b.set("x", "sonra");
        settle(&mut a, &mut b, T + 3 * DAY);
        assert_eq!(a.get("x"), Some("sonra"));
        // a is set back to what it was: its own file in the folder still knows better
        let (settings, known) = (a.settings.clone(), a.known.clone());
        a.set("yeni", "1");
        a.round(&[], T + 4 * DAY);
        (a.settings, a.known) = (settings, known);
        assert_eq!(a.round(&[], T + 5 * DAY).added, 1);
    }

    #[test]
    fn the_file_of_a_pc_long_gone_brings_nothing_back() {
        const T: i64 = 1_798_000_000_000;
        let (mut a, mut b) = (Pc::new("a", &[("x", "1")]), Pc::new("b", &[]));
        settle(&mut a, &mut b, T);
        let retired = b.file.clone();
        a.remove("x");
        a.round(&[&retired], T + 1000);
        let later = T + KEEP_DELETED_MS + 2000;
        assert_eq!(a.round(&[&retired], later).total() + a.round(&[&retired], later + 1).total(), 0);
        assert!(a.known.items.is_empty() && a.triggers().is_empty());
        // for a new PC it is better than nothing
        let mut c = Pc::new("c", &[]);
        c.file.alive = i64::MIN + KEEP_DELETED_MS;
        assert_eq!(c.round(&[&retired], later).added, 1);
        assert_eq!(Pc::new("d", &[]).round(&[&retired, &a.file], later).added, 0);
    }

    #[test]
    fn thousands_of_items_take_no_time() {
        let texts: Vec<(String, String)> = (0..20_000).map(|i| (format!("k{i}"), format!("metin {i}"))).collect();
        let items: Vec<(&str, &str)> = texts.iter().map(|(k, t)| (k.as_str(), t.as_str())).collect();
        let (mut a, mut b) = (Pc::new("a", &items), Pc::new("b", &[]));
        a.round(&[], 1000);
        let t = std::time::Instant::now();
        assert_eq!(b.round(&[&a.file], 2000).added, items.len());
        assert_eq!(b.round(&[&a.file], 3000).total(), 0);
        assert!(t.elapsed().as_secs() < 20, "{:?}", t.elapsed());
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
        // someone who had not seen that goes on writing in it: it is taken out again, there and in every file
        let mut c = Pc::new("c", &[]);
        a.settings.expansions[1].is_secret = false;
        settle(&mut a, &mut c, 2100);
        settle(&mut a, &mut b, 2200);
        assert_eq!(c.get("not"), Some("düz"));
        a.settings.expansions[1].is_secret = true;
        a.round(&[&c.file], 2300);
        c.set("not", "düz ve uzun");
        c.round(&[], 2400);
        settle(&mut a, &mut c, 2500);
        assert!(c.settings.expansions[0].is_secret_slot() && !format!("{}{}", a.file.to_value(), c.file.to_value()).contains("düz"));
        settle(&mut a, &mut b, 2600);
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
        round(&mut settings, &mut known, Some(&[]), "a", true, 1000);
        assert_eq!(known.items.keys().collect::<Vec<_>>(), ["h:ctrl+alt+m"]);
        let file = Shared { device: "a".into(), name: "A".into(), written: 1, alive: 1, items: known.items.clone() };
        let (mut other, mut theirs) = (Settings::default(), Known::default());
        assert_eq!(round(&mut other, &mut theirs, Some(&[&file]), "b", false, 2000).total(), 0);
        assert!(theirs.items.is_empty());
        // they join when they are switched on, even while the folder is away: what was here before comes second
        other.hotkeys.push(HotkeyRecord::new("ctrl+alt+m", "open_url", "https://b.example"));
        other.hotkeys.push(HotkeyRecord::new("ctrl+alt+b", "open_url", "https://b.example"));
        assert_eq!(round(&mut other, &mut theirs, None, "b", true, 2000).total(), 0);
        assert_eq!(round(&mut other, &mut theirs, Some(&[&file]), "b", true, 2001).updated, 1);
        assert_eq!((&other.hotkeys[0], other.hotkeys.len()), (&settings.hotkeys[0], 2));
        // switched off: they stay on this PC and only leave its file
        assert_eq!(round(&mut settings, &mut known, Some(&[]), "a", false, 3000).total(), 0);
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
