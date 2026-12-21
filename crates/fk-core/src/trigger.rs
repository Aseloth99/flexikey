//! Typed word → expansion. First the exact trigger, then the capitalised spellings of case-adapting records (the
//! Turkish-rule or rule-neutral spelling before the US-rule one; ties go to the earlier record).
//!
//! Space-triggered records match the WHOLE word ("(mail1" does not expand). Immediate records match the END of the
//! typed characters; a trigger that starts with a letter, digit or underscore does not match when one of those comes
//! right before it (no expansion mid-word). A trigger that starts with a mark (";imza") carries its own boundary and
//! expands anywhere. When the text before the caret is unknown the caller prefixes the word with `_`.

use std::collections::HashMap;

use crate::casing::{CaseForm, case_variants};
use crate::text::{char_len, is_word_char};

/// What a typed word matched.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Hit {
    /// Index of the record in the list the index was built from.
    pub record: usize,
    /// The record's trigger.
    pub trigger: String,
    /// What the user typed (erased before the text is written).
    pub typed: String,
    /// Case adaptation (None when typed exactly).
    pub form: Option<CaseForm>,
}

/// One record as the index sees it.
#[derive(Debug, Clone)]
pub struct Entry {
    pub trigger: String,
    pub adapt_case: bool,
    pub immediate: bool,
}

#[derive(Debug, Default, Clone)]
pub struct TriggerIndex {
    on_space: HashMap<String, (Hit, (u8, usize))>,
    immediate: HashMap<String, (Hit, (u8, usize))>,
    longest_immediate: usize,
    longest_any: usize,
}

impl TriggerIndex {
    pub fn new(entries: &[Entry]) -> TriggerIndex {
        let mut index = TriggerIndex::default();
        for (order, entry) in entries.iter().enumerate() {
            if entry.trigger.is_empty() {
                continue;
            }
            let table = if entry.immediate { &mut index.immediate } else { &mut index.on_space };
            let exact = Hit { record: order, trigger: entry.trigger.clone(), typed: entry.trigger.clone(), form: None };
            put(table, entry.trigger.clone(), exact, (0, order));
            if entry.adapt_case {
                for (typed, form) in case_variants(&entry.trigger) {
                    let rank = if form.turkish == Some(false) { 2 } else { 1 };
                    let hit = Hit { record: order, trigger: entry.trigger.clone(), typed: typed.clone(), form: Some(form) };
                    put(table, typed, hit, (rank, order));
                }
            }
        }
        index.longest_immediate = index.immediate.keys().map(|k| char_len(k)).max().unwrap_or(0);
        let longest_space = index.on_space.keys().map(|k| char_len(k)).max().unwrap_or(0);
        index.longest_any = index.longest_immediate.max(longest_space);
        index
    }

    pub fn is_empty(&self) -> bool {
        self.on_space.is_empty() && self.immediate.is_empty()
    }

    /// The longest spelling of any trigger (the word tracker keeps no more than this, plus one).
    pub fn longest(&self) -> usize {
        self.longest_any
    }

    /// Space pressed: is the whole word a trigger?
    pub fn match_word(&self, word: &str) -> Option<&Hit> {
        self.on_space.get(word).map(|(hit, _)| hit)
    }

    /// A character typed: is the end of the typed run an immediate trigger? (longest match wins)
    pub fn match_suffix(&self, typed: &str) -> Option<&Hit> {
        if self.longest_immediate == 0 || typed.is_empty() {
            return None;
        }
        let chars: Vec<char> = typed.chars().collect();
        let max = chars.len().min(self.longest_immediate);
        for size in (1..=max).rev() {
            let start = chars.len() - size;
            let key: String = chars[start..].iter().collect();
            let Some((hit, _)) = self.immediate.get(&key) else { continue };
            let before = if start > 0 { Some(chars[start - 1]) } else { None };
            if is_word_char(chars[start]) && before.is_some_and(is_word_char) {
                continue;
            }
            return Some(hit);
        }
        None
    }
}

fn put(table: &mut HashMap<String, (Hit, (u8, usize))>, key: String, hit: Hit, rank: (u8, usize)) {
    match table.get(&key) {
        Some((_, existing)) if *existing <= rank => {}
        _ => {
            table.insert(key, (hit, rank));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn e(trigger: &str, adapt: bool, immediate: bool) -> Entry {
        Entry { trigger: trigger.into(), adapt_case: adapt, immediate }
    }

    #[test]
    fn whole_word_on_space() {
        let idx = TriggerIndex::new(&[e("imza", false, false), e("mail1", false, false)]);
        assert_eq!(idx.match_word("imza").unwrap().record, 0);
        assert!(idx.match_word("ximza").is_none());
        assert!(idx.match_word("(mail1").is_none());
        assert!(idx.match_word("İmza").is_none());
    }

    #[test]
    fn case_variants_rank_after_exact_triggers() {
        // a record whose exact trigger is "İmza"-like cannot exist (uppercase triggers do not adapt), but an exact
        // trigger always beats another record's variant
        let idx = TriggerIndex::new(&[e("imza", true, false), e("sig", true, false)]);
        let hit = idx.match_word("İMZA").unwrap();
        assert_eq!(hit.trigger, "imza");
        assert_eq!(hit.typed, "İMZA");
        assert!(hit.form.is_some());
        assert!(idx.match_word("iMza").is_none());
        let idx = TriggerIndex::new(&[e("ab", true, false), e("Ab", false, false)]);
        assert_eq!(idx.match_word("Ab").unwrap().record, 1);
    }

    #[test]
    fn earlier_record_wins_a_tie() {
        let idx = TriggerIndex::new(&[e("x1", false, false), e("x1", false, false)]);
        assert_eq!(idx.match_word("x1").unwrap().record, 0);
    }

    #[test]
    fn immediate_needs_a_boundary_unless_it_starts_with_a_mark() {
        let idx = TriggerIndex::new(&[e("blok", false, true), e(":tr", false, true)]);
        assert!(idx.match_suffix(" blok").is_some());
        assert!(idx.match_suffix("blok").is_some()); // start of a known-bounded word
        assert!(idx.match_suffix("_blok").is_none()); // unknown text before the caret
        assert!(idx.match_suffix("ablok").is_none());
        assert!(idx.match_suffix("a:tr").is_some());
        assert!(idx.match_suffix("(:tr").is_some());
        assert!(idx.match_suffix("_:tr").is_some());
    }

    #[test]
    fn longest_suffix_wins() {
        let idx = TriggerIndex::new(&[e(";a", false, true), e(";ab", false, true), e("b", false, true)]);
        assert_eq!(idx.match_suffix("x;ab").unwrap().trigger, ";ab");
        assert_eq!(idx.longest(), 3);
    }
}
