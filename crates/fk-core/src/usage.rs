//! Use counts (new in 2.0): how often each expansion and hotkey fired and when it last did. Kept in
//! `usage.json` beside `config.json`, so 1.x never sees an unknown key and the settings file is not rewritten on every
//! expansion. Only counts and times are stored, never typed text.

use std::collections::BTreeMap;

use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Counter {
    pub count: u64,
    /// Unix seconds of the last use.
    pub last: i64,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Usage {
    #[serde(default)]
    pub expansions: BTreeMap<String, Counter>,
    #[serde(default)]
    pub hotkeys: BTreeMap<String, Counter>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Expansion,
    Hotkey,
}

pub const MAX_COUNT: u64 = 10_000_000;

impl Usage {
    /// Reads `usage.json`; anything unreadable starts empty (it is only a convenience).
    pub fn parse(bytes: &[u8]) -> Usage {
        let bytes = bytes.strip_prefix(b"\xEF\xBB\xBF").unwrap_or(bytes);
        serde_json::from_slice(bytes).unwrap_or_default()
    }

    pub fn to_bytes(&self) -> Vec<u8> {
        serde_json::to_vec(self).expect("usage serialises")
    }

    fn map(&self, kind: Kind) -> &BTreeMap<String, Counter> {
        match kind {
            Kind::Expansion => &self.expansions,
            Kind::Hotkey => &self.hotkeys,
        }
    }

    fn map_mut(&mut self, kind: Kind) -> &mut BTreeMap<String, Counter> {
        match kind {
            Kind::Expansion => &mut self.expansions,
            Kind::Hotkey => &mut self.hotkeys,
        }
    }

    pub fn record(&mut self, kind: Kind, id: &str, now: DateTime<Utc>) {
        let c = self.map_mut(kind).entry(id.to_string()).or_default();
        c.count = (c.count + 1).min(MAX_COUNT);
        c.last = now.timestamp();
    }

    pub fn get(&self, kind: Kind, id: &str) -> Counter {
        self.map(kind).get(id).copied().unwrap_or_default()
    }

    /// A record was renamed (its trigger or shortcut changed): the counter moves with it.
    pub fn rename(&mut self, kind: Kind, old: &str, new: &str) {
        if old == new {
            return;
        }
        if let Some(c) = self.map_mut(kind).remove(old) {
            let target = self.map_mut(kind).entry(new.to_string()).or_default();
            target.count = (target.count + c.count).min(MAX_COUNT);
            target.last = target.last.max(c.last);
        }
    }

    /// Drops counters of records that no longer exist. Returns whether anything changed.
    pub fn prune(&mut self, expansions: &[String], hotkeys: &[String]) -> bool {
        let before = self.expansions.len() + self.hotkeys.len();
        self.expansions.retain(|k, _| expansions.contains(k));
        self.hotkeys.retain(|k, _| hotkeys.contains(k));
        before != self.expansions.len() + self.hotkeys.len()
    }

    pub fn reset(&mut self) {
        self.expansions.clear();
        self.hotkeys.clear();
    }

    /// Saved positions sorted by use: most used first, then most recent, then saved order.
    pub fn order_by_use(&self, kind: Kind, ids: &[String]) -> Vec<usize> {
        let mut order: Vec<usize> = (0..ids.len()).collect();
        order.sort_by(|&a, &b| {
            let (ca, cb) = (self.get(kind, &ids[a]), self.get(kind, &ids[b]));
            cb.count.cmp(&ca.count).then(cb.last.cmp(&ca.last)).then(a.cmp(&b))
        });
        order
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::TimeZone;

    fn at(s: i64) -> DateTime<Utc> {
        Utc.timestamp_opt(1_800_000_000 + s, 0).unwrap()
    }

    #[test]
    fn counting_renaming_and_ordering() {
        let mut u = Usage::default();
        u.record(Kind::Expansion, "imza", at(1));
        u.record(Kind::Expansion, "imza", at(2));
        u.record(Kind::Expansion, "adres", at(5));
        u.record(Kind::Expansion, "tel", at(3));
        u.record(Kind::Hotkey, "ctrl+m", at(4));
        assert_eq!(u.get(Kind::Expansion, "imza"), Counter { count: 2, last: 1_800_000_002 });
        let ids: Vec<String> = ["yok", "tel", "imza", "adres"].map(String::from).to_vec();
        assert_eq!(u.order_by_use(Kind::Expansion, &ids), vec![2, 3, 1, 0]);
        u.rename(Kind::Expansion, "imza", "imz");
        assert_eq!(u.get(Kind::Expansion, "imz").count, 2);
        assert_eq!(u.get(Kind::Expansion, "imza").count, 0);
        assert!(u.prune(&["imz".into()], &[]));
        assert_eq!(u.expansions.len(), 1);
        assert!(u.hotkeys.is_empty());
    }

    #[test]
    fn file_round_trip_and_bad_files() {
        let mut u = Usage::default();
        u.record(Kind::Hotkey, "ctrl+ş", at(0));
        let back = Usage::parse(&u.to_bytes());
        assert_eq!(back, u);
        assert_eq!(Usage::parse(b"{broken"), Usage::default());
        assert_eq!(Usage::parse(b"{\"expansions\": {\"a\": {\"count\": 3, \"last\": 1}}}").get(Kind::Expansion, "a").count, 3);
    }
}
