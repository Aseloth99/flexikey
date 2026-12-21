//! Quick Search: the list of expansions to pick from and its ranking (the same rules as 1.x), plus usage-aware
//! ordering new in 2.0 (most used first among equal matches when the list is sorted by use).

use chrono::NaiveDateTime;

use crate::html;
use crate::records::ExpansionRecord;
use crate::text::fold;
use crate::variables::{Lang, preview};

#[derive(Debug, Clone, PartialEq)]
pub struct SearchEntry {
    /// Index into the saved expansions.
    pub index: usize,
    pub trigger: String,
    pub rich: bool,
    pub enabled: bool,
    pub secret: bool,
    pub dynamic: bool,
    /// Plain text (rich records converted); empty for secrets.
    pub plain: String,
    /// Variables filled in for display (dynamic records); empty otherwise.
    pub preview: String,
}

/// Every expansion in saved order, disabled ones too (they can still be inserted). Locked secrets and records with
/// an empty trigger or text are left out.
pub fn build_entries(records: &[ExpansionRecord], lang: Lang, now: &NaiveDateTime) -> Vec<SearchEntry> {
    let mut out = Vec::new();
    for (index, r) in records.iter().enumerate() {
        if r.is_locked() || r.trigger.is_empty() || r.replacement.is_empty() {
            continue;
        }
        let secret = r.is_secret_slot();
        let plain = if secret {
            String::new()
        } else if r.is_rich {
            html::to_plain(&r.replacement)
        } else {
            r.replacement.clone()
        };
        let dynamic = r.fills_variables();
        let preview = if dynamic && !secret { preview(&plain, lang, now) } else { String::new() };
        out.push(SearchEntry {
            index,
            trigger: r.trigger.clone(),
            rich: r.is_rich,
            enabled: r.enabled,
            secret,
            dynamic,
            plain,
            preview,
        });
    }
    out
}

/// Matches, best first: the trigger starts with the query (shorter first) > the query is inside the trigger (earlier
/// first) > inside the text (earlier first) > every word of a multi-word query somewhere. Case and Turkish letters
/// are ignored. The text of secrets is never searched. Ties keep the given order. An empty query keeps everything.
pub fn rank<'a>(entries: &'a [SearchEntry], query: &str) -> Vec<&'a SearchEntry> {
    let query = fold(query);
    let query = query.trim();
    if query.is_empty() {
        return entries.iter().collect();
    }
    let words: Vec<&str> = query.split_whitespace().collect();
    let mut ranked: Vec<((u8, usize), usize, &SearchEntry)> = Vec::new();
    for (order, entry) in entries.iter().enumerate() {
        let trigger = fold(&entry.trigger);
        let text = if entry.secret { String::new() } else { fold(&format!("{} {}", entry.plain, entry.preview)) };
        let rank = if trigger.starts_with(query) {
            (0, trigger.chars().count())
        } else if let Some(at) = trigger.find(query) {
            (1, trigger[..at].chars().count())
        } else if let Some(at) = text.find(query) {
            (2, text[..at].chars().count())
        } else if words.len() > 1 && words.iter().all(|w| trigger.contains(w) || text.contains(w)) {
            (3, 0)
        } else {
            continue;
        };
        ranked.push((rank, order, entry));
    }
    ranked.sort_by_key(|(rank, order, _)| (*rank, *order));
    ranked.into_iter().map(|(_, _, e)| e).collect()
}

/// The second line of a row: the first line of the text, at most 200 characters; secrets are masked.
pub fn summary_line(entry: &SearchEntry) -> String {
    if entry.secret {
        return "••••••••".into();
    }
    let source = if entry.dynamic && !entry.preview.is_empty() { &entry.preview } else { &entry.plain };
    let line = source.lines().find(|l| !l.trim().is_empty()).unwrap_or("").trim();
    crate::text::shorten(line, 200)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::records::SecretState;
    use chrono::NaiveDate;

    fn now() -> NaiveDateTime {
        NaiveDate::from_ymd_opt(2026, 12, 21).unwrap().and_hms_opt(9, 5, 0).unwrap()
    }

    fn rec(t: &str, r: &str) -> ExpansionRecord {
        ExpansionRecord::new(t, r, false, false, false, false, Some(false))
    }

    #[test]
    fn entries_skip_locked_and_empty_and_convert_rich() {
        let mut locked = rec("pw", "");
        locked.is_secret = true;
        locked.secret = SecretState::Locked("dpapi1:x".into());
        let mut off = rec("kapali", "metin");
        off.enabled = false;
        let mut rich = rec("zengin", "<p><b>Kalın</b></p>");
        rich.is_rich = true;
        let dynamic = ExpansionRecord::new("tarih", "Bugün {{tarih}}", false, false, false, false, None);
        let list = vec![locked, rec("", "x"), rec("bos", ""), off, rich, dynamic];
        let e = build_entries(&list, Lang::Tr, &now());
        assert_eq!(e.iter().map(|x| x.trigger.as_str()).collect::<Vec<_>>(), vec!["kapali", "zengin", "tarih"]);
        assert!(!e[0].enabled);
        assert_eq!(e[0].index, 3);
        assert_eq!(e[1].plain, "Kalın");
        assert_eq!(e[2].preview, "Bugün 21.12.2026");
        assert_eq!(summary_line(&e[2]), "Bugün 21.12.2026");
    }

    #[test]
    fn ranking_order_and_turkish_folding() {
        let mut secret = rec("gizli", "imza içinde ama gizli");
        secret.is_secret = true;
        let list = vec![
            rec("xximza", "a"),
            rec("imzauzun", "b"),
            rec("imza", "c"),
            rec("not", "İMZA burada"),
            rec("adres", "Ankara merkez"),
            secret,
        ];
        let e = build_entries(&list, Lang::Tr, &now());
        let names = |q: &str| rank(&e, q).iter().map(|x| x.trigger.clone()).collect::<Vec<_>>();
        assert_eq!(names("İMZA"), vec!["imza", "imzauzun", "xximza", "not"]);
        assert_eq!(names("merkez ankara"), vec!["adres"]);
        assert_eq!(names("ankara"), vec!["adres"]);
        assert_eq!(names("gizli"), vec!["gizli"]);
        assert!(names("içinde").is_empty());
        assert_eq!(names("  ").len(), 6);
        assert_eq!(summary_line(&e[5]), "••••••••");
    }
}
