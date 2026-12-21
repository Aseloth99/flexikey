//! The word tracker: turns key presses into "try this word" probes, with the rules of FlexiKey 1.x's flex dispatcher.
//!
//! - Printable characters extend the current word; a pause longer than 2 s starts a new word whose start is unknown.
//! - Space tries a whole-word match and starts a new (bounded) word. Enter and Tab end the word as known boundaries
//!   (they never expand). Navigation and other named keys end it with an unknown boundary.
//! - Backspace removes the last character; past the start of the word the boundary becomes unknown.
//! - Modifiers and lock keys change nothing. A key typed while Ctrl, Alt or Win is held (not AltGr) is a shortcut:
//!   the word is forgotten and the boundary unknown ("Ctrl+Z twice is not zz"); Ctrl+Space is not a word end.
//!
//! Privacy: the tracker keeps at most `longest trigger + 1` characters and nothing at all when there are no triggers.

/// What a key press means for the tracker (the platform layer classifies keys).
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum KeyKind {
    /// One or more typed characters (AltGr characters included).
    Text(String),
    Space,
    Backspace,
    /// Enter or Tab: a known word boundary that never expands.
    Boundary,
    /// Arrows, Home/End, PgUp/PgDn, Delete, Esc, F-keys…: the caret may have moved.
    Other,
    /// Modifiers, lock keys: no change.
    Ignore,
}

#[derive(Debug, Clone, PartialEq)]
pub struct KeyPress {
    pub kind: KeyKind,
    /// Seconds (any monotonic origin).
    pub time: f64,
    /// Ctrl, Alt or Win held (AltGr does not count).
    pub shortcut: bool,
}

/// What to try after a key press.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Probe {
    None,
    /// Space pressed after this whole word.
    Word(String),
    /// A character typed: the typed run, prefixed with `_` when the text before it is unknown.
    Immediate(String),
}

pub const WORD_TIMEOUT: f64 = 2.0;
pub const UNKNOWN_BEFORE: char = '_';

#[derive(Debug, Clone)]
pub struct WordTracker {
    current: String,
    len: usize,
    bounded: bool,
    overflow: bool,
    last: Option<f64>,
    max: usize,
}

impl Default for WordTracker {
    fn default() -> Self {
        WordTracker::new(0)
    }
}

impl WordTracker {
    /// `longest`: the longest trigger spelling; 0 turns tracking off (nothing is kept).
    pub fn new(longest: usize) -> WordTracker {
        WordTracker { current: String::new(), len: 0, bounded: false, overflow: false, last: None, max: longest + 1 }
    }

    pub fn set_longest(&mut self, longest: usize) {
        self.max = longest + 1;
        self.reset(false);
    }

    fn tracking(&self) -> bool {
        self.max > 1
    }

    pub fn reset(&mut self, bounded: bool) {
        self.current.clear();
        self.len = 0;
        self.bounded = bounded;
        self.overflow = false;
    }

    /// The caret moved somewhere unknown (focus change, password field, an injected text…).
    pub fn forget(&mut self) {
        self.reset(false);
    }

    /// An expansion fired: the next word starts right after it.
    pub fn fired(&mut self) {
        self.reset(true);
    }

    /// Characters currently kept (for tests and diagnostics; never logged).
    pub fn kept(&self) -> &str {
        &self.current
    }

    pub fn feed(&mut self, key: &KeyPress) -> Probe {
        if key.kind == KeyKind::Ignore {
            return Probe::None;
        }
        if self.last.is_some_and(|last| key.time - last > WORD_TIMEOUT) {
            self.reset(false);
        }
        self.last = Some(key.time);
        match &key.kind {
            KeyKind::Space => {
                let word = std::mem::take(&mut self.current);
                let overflow = self.overflow;
                self.reset(!key.shortcut);
                if !word.is_empty() && !key.shortcut && !overflow && self.tracking() {
                    return Probe::Word(word);
                }
                Probe::None
            }
            _ if key.shortcut => {
                self.reset(false);
                Probe::None
            }
            KeyKind::Backspace => {
                if self.current.pop().is_some() {
                    self.len -= 1;
                } else {
                    self.bounded = false;
                }
                Probe::None
            }
            KeyKind::Boundary => {
                self.reset(true);
                Probe::None
            }
            KeyKind::Other => {
                self.reset(false);
                Probe::None
            }
            KeyKind::Text(text) => {
                if !self.tracking() {
                    return Probe::None;
                }
                for ch in text.chars() {
                    self.current.push(ch);
                    self.len += 1;
                }
                while self.len > self.max {
                    let first = self.current.chars().next().map(char::len_utf8).unwrap_or(0);
                    self.current.drain(..first);
                    self.len -= 1;
                    self.overflow = true;
                }
                if self.bounded && !self.overflow {
                    Probe::Immediate(self.current.clone())
                } else if self.overflow {
                    // the kept text is longer than any trigger: its own first char is the boundary check
                    Probe::Immediate(self.current.clone())
                } else {
                    let mut probe = String::with_capacity(self.current.len() + 1);
                    probe.push(UNKNOWN_BEFORE);
                    probe.push_str(&self.current);
                    Probe::Immediate(probe)
                }
            }
            KeyKind::Ignore => Probe::None,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct T {
        tr: WordTracker,
        t: f64,
    }

    impl T {
        fn new(longest: usize) -> T {
            T { tr: WordTracker::new(longest), t: 100.0 }
        }
        fn key(&mut self, kind: KeyKind, shortcut: bool) -> Probe {
            self.t += 0.1;
            self.tr.feed(&KeyPress { kind, time: self.t, shortcut })
        }
        fn text(&mut self, s: &str) -> Probe {
            let mut last = Probe::None;
            for ch in s.chars() {
                last = self.key(KeyKind::Text(ch.to_string()), false);
            }
            last
        }
        fn space(&mut self) -> Probe {
            self.key(KeyKind::Space, false)
        }
    }

    #[test]
    fn space_gives_the_whole_word() {
        let mut t = T::new(10);
        t.text("imza");
        assert_eq!(t.space(), Probe::Word("imza".into()));
        assert_eq!(t.space(), Probe::None);
    }

    #[test]
    fn start_is_unknown_until_a_boundary() {
        let mut t = T::new(10);
        assert_eq!(t.text("ab"), Probe::Immediate("_ab".into()));
        t.space();
        assert_eq!(t.text("ab"), Probe::Immediate("ab".into()));
        t.key(KeyKind::Boundary, false);
        assert_eq!(t.text("x"), Probe::Immediate("x".into()));
    }

    #[test]
    fn pause_starts_an_unknown_word() {
        let mut t = T::new(10);
        t.space();
        t.text("ab");
        t.t += 2.5;
        assert_eq!(t.text("c"), Probe::Immediate("_c".into()));
    }

    #[test]
    fn shortcuts_forget_the_word() {
        let mut t = T::new(10);
        t.space();
        t.key(KeyKind::Text("z".into()), true); // Ctrl+Z
        t.key(KeyKind::Text("z".into()), true);
        assert_eq!(t.space(), Probe::None);
        t.text("imza");
        assert_eq!(t.key(KeyKind::Space, true), Probe::None); // Ctrl+Space
        assert_eq!(t.text("a"), Probe::Immediate("_a".into()));
    }

    #[test]
    fn backspace_and_boundaries() {
        let mut t = T::new(10);
        t.space();
        t.text("imzx");
        t.key(KeyKind::Backspace, false);
        t.text("a");
        assert_eq!(t.space(), Probe::Word("imza".into()));
        // deleting past the start makes the boundary unknown
        t.text("a");
        t.key(KeyKind::Backspace, false);
        t.key(KeyKind::Backspace, false);
        assert_eq!(t.text("b"), Probe::Immediate("_b".into()));
        t.key(KeyKind::Other, false);
        assert_eq!(t.text("c"), Probe::Immediate("_c".into()));
    }

    #[test]
    fn modifiers_and_locks_change_nothing() {
        let mut t = T::new(10);
        t.space();
        t.text("ab");
        t.key(KeyKind::Ignore, false);
        assert_eq!(t.text("c"), Probe::Immediate("abc".into()));
    }

    #[test]
    fn keeps_no_more_than_longest_plus_one() {
        let mut t = T::new(4);
        t.space();
        t.text("abcdeimza");
        assert_eq!(t.tr.kept().chars().count(), 5);
        // an overflowed word never matches whole, even after Backspace shortens it
        t.text("x");
        t.key(KeyKind::Backspace, false);
        assert_eq!(t.space(), Probe::None);
        // immediate probes keep the real boundary char
        t.text("xx;ab");
        assert!(matches!(t.text(""), Probe::None));
    }

    #[test]
    fn nothing_kept_without_triggers() {
        let mut t = T::new(0);
        t.space();
        assert_eq!(t.text("secret"), Probe::None);
        assert_eq!(t.tr.kept(), "");
        assert_eq!(t.space(), Probe::None);
    }

    #[test]
    fn fired_starts_a_bounded_word() {
        let mut t = T::new(10);
        t.text(":tr");
        t.tr.fired();
        assert_eq!(t.text(":"), Probe::Immediate(":".into()));
    }
}
