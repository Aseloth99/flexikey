//! Rotating backups of `config.json` (new in 2.0): a copy is taken before a save changes the file, at most one per
//! `MIN_GAP_SECS`; the newest `KEEP_RECENT` copies stay, plus the newest copy of each of the last `KEEP_DAYS` days.
//! Restoring is offered from Settings → Yedekler.

use chrono::{NaiveDate, NaiveDateTime};

pub const KEEP_RECENT: usize = 10;
pub const KEEP_DAYS: usize = 30;
pub const MIN_GAP_SECS: i64 = 10 * 60;
const PREFIX: &str = "config-";
const SUFFIX: &str = ".json";

/// `config-20261221-093000.json`
pub fn file_name(at: &NaiveDateTime) -> String {
    format!("{PREFIX}{}{SUFFIX}", at.format("%Y%m%d-%H%M%S"))
}

/// The time of a backup file name, None for other files.
pub fn parse_name(name: &str) -> Option<NaiveDateTime> {
    let stamp = name.strip_prefix(PREFIX)?.strip_suffix(SUFFIX)?;
    NaiveDateTime::parse_from_str(stamp, "%Y%m%d-%H%M%S").ok()
}

/// Is a new backup due? (no backup yet, or the newest is older than the gap)
pub fn due(names: &[String], now: &NaiveDateTime) -> bool {
    match names.iter().filter_map(|n| parse_name(n)).max() {
        None => true,
        Some(newest) => (*now - newest).num_seconds() >= MIN_GAP_SECS || newest > *now,
    }
}

/// The backup files to delete.
pub fn to_delete(names: &[String]) -> Vec<String> {
    let mut dated: Vec<(NaiveDateTime, &String)> = names.iter().filter_map(|n| parse_name(n).map(|t| (t, n))).collect();
    dated.sort_by_key(|d| std::cmp::Reverse(d.0)); // newest first
    let mut keep: Vec<&String> = dated.iter().take(KEEP_RECENT).map(|(_, n)| *n).collect();
    let mut days: Vec<NaiveDate> = Vec::new();
    for (t, n) in &dated {
        if days.len() >= KEEP_DAYS {
            break;
        }
        if !days.contains(&t.date()) {
            days.push(t.date());
            keep.push(n);
        }
    }
    dated.iter().filter(|(_, n)| !keep.contains(n)).map(|(_, n)| (*n).clone()).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::Duration;

    fn t(day: u32, h: u32, m: u32) -> NaiveDateTime {
        NaiveDate::from_ymd_opt(2026, 12, day).unwrap().and_hms_opt(h, m, 0).unwrap()
    }

    #[test]
    fn names_round_trip() {
        let name = file_name(&t(21, 9, 30));
        assert_eq!(name, "config-20261221-093000.json");
        assert_eq!(parse_name(&name), Some(t(21, 9, 30)));
        assert_eq!(parse_name("config.json"), None);
        assert_eq!(parse_name("config-2026.json"), None);
    }

    #[test]
    fn gap_between_backups() {
        let names = vec![file_name(&t(21, 9, 0))];
        assert!(!due(&names, &t(21, 9, 5)));
        assert!(due(&names, &t(21, 9, 10)));
        assert!(due(&[], &t(21, 9, 0)));
        assert!(due(&names, &t(20, 9, 0))); // clock went back
    }

    #[test]
    fn keeps_recent_and_one_per_day() {
        let mut names: Vec<String> = Vec::new();
        // 20 backups today, one hour apart... plus 40 older days
        for i in 0..20 {
            names.push(file_name(&(t(21, 0, 0) + Duration::minutes(i * 15))));
        }
        for d in 1..=40 {
            names.push(file_name(&(t(21, 0, 0) - Duration::days(d))));
        }
        names.push("notes.txt".into());
        let gone = to_delete(&names);
        let kept: Vec<&String> = names.iter().filter(|n| !gone.contains(n) && parse_name(n).is_some()).collect();
        // 10 newest of today + 29 older days (today is one of the 30 days)
        assert_eq!(kept.len(), 10 + 29);
        assert!(!gone.contains(&"notes.txt".to_string()));
        assert!(gone.contains(&file_name(&(t(21, 0, 0) - Duration::days(35)))));
        assert!(!gone.contains(&file_name(&(t(21, 0, 0) - Duration::days(29)))));
    }
}
