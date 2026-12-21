//! Case adaptation (`case: "adapt"`): a lowercase trigger ("imza") typed with a capital first letter ("İmza") or all
//! capitals ("İMZA") gives the text in that form too. Turkish i/İ and ı/I are mapped correctly; which rule applies is
//! decided by the text itself, then by how the trigger was typed, then by the UI language.

use crate::text::{capitalize_first, first_cased, upper_text};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CaseMode {
    /// First letter upper-case.
    Cap,
    /// All upper-case.
    Upper,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CaseForm {
    pub mode: CaseMode,
    /// Was this form typed with the Turkish rule? None when both rules give the same spelling.
    pub turkish: Option<bool>,
}

/// Case adaptation only makes sense for a lowercase trigger with at least one letter.
pub fn is_case_adaptable(trigger: &str) -> bool {
    first_cased(trigger).is_some() && !trigger.chars().any(char::is_uppercase)
}

/// The capitalised spellings of a trigger → their form, first spelling wins. "imza": İmza/Imza (cap), İMZA/IMZA (upper).
pub fn case_variants(trigger: &str) -> Vec<(String, CaseForm)> {
    let mut out: Vec<(String, CaseForm)> = Vec::new();
    if !is_case_adaptable(trigger) {
        return out;
    }
    let mut put = |value: String, form: CaseForm| {
        if value != trigger && !out.iter().any(|(v, _)| *v == value) {
            out.push((value, form));
        }
    };
    for mode in [CaseMode::Cap, CaseMode::Upper] {
        let make = |turkish: bool| match mode {
            CaseMode::Cap => capitalize_first(trigger, turkish),
            CaseMode::Upper => upper_text(trigger, turkish),
        };
        let (turkish_form, plain_form) = (make(true), make(false));
        if turkish_form == plain_form {
            put(turkish_form, CaseForm { mode, turkish: None });
            continue;
        }
        put(turkish_form, CaseForm { mode, turkish: Some(true) });
        put(plain_form, CaseForm { mode, turkish: Some(false) });
    }
    out
}

const TR_SPECIFIC: &str = "ğĞşŞıİçÇöÖüÜ";
const NOT_TURKISH: &str = "qwxQWX";

/// Turkish rule (i → İ) when upper-casing? First the text itself: a Turkish-only letter means Turkish, a letter the
/// Turkish alphabet lacks (q, w, x) means not. Then the typed spelling ("İMZA" on a Turkish keyboard, "IMZA" on a US
/// one). Then the UI language.
pub fn turkish_rules(form: CaseForm, text: &str, default_turkish: bool) -> bool {
    if text.chars().any(|c| TR_SPECIFIC.contains(c)) {
        return true;
    }
    if text.chars().any(|c| NOT_TURKISH.contains(c)) {
        return false;
    }
    form.turkish.unwrap_or(default_turkish)
}

/// Is the text a single e-mail or web address? Its letters are never changed (the address would break).
pub fn looks_like_address(text: &str) -> bool {
    let s = text.trim();
    if s.is_empty() || s.chars().any(char::is_whitespace) {
        return false;
    }
    let lower = s.to_lowercase();
    for scheme in ["http://", "https://", "ftp://"] {
        if let Some(rest) = lower.strip_prefix(scheme) {
            return !rest.is_empty();
        }
    }
    if let Some(rest) = lower.strip_prefix("www.") {
        return !rest.is_empty();
    }
    // [^\s@]+@[^\s@]+\.[^\s@]+
    let mut parts = s.split('@');
    let (Some(local), Some(domain), None) = (parts.next(), parts.next(), parts.next()) else {
        return false;
    };
    if local.is_empty() {
        return false;
    }
    let chars: Vec<char> = domain.chars().collect();
    (1..chars.len().saturating_sub(1)).any(|i| chars[i] == '.')
}

/// Fits the text to the typed trigger's form (None: unchanged). E-mail and web addresses stay as they are.
pub fn adapt_case(text: &str, form: Option<CaseForm>, default_turkish: bool) -> String {
    let Some(form) = form else {
        return text.to_string();
    };
    if looks_like_address(text) {
        return text.to_string();
    }
    let turkish = turkish_rules(form, text, default_turkish);
    match form.mode {
        CaseMode::Upper => upper_text(text, turkish),
        CaseMode::Cap => capitalize_first(text, turkish),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn adaptable_triggers() {
        assert!(is_case_adaptable("imza"));
        assert!(is_case_adaptable(";tr"));
        assert!(!is_case_adaptable("Imza"));
        assert!(!is_case_adaptable("123"));
        assert!(!is_case_adaptable(""));
    }

    #[test]
    fn variants_of_a_turkish_trigger() {
        let v = case_variants("imza");
        let names: Vec<&str> = v.iter().map(|(s, _)| s.as_str()).collect();
        assert_eq!(names, vec!["İmza", "Imza", "İMZA", "IMZA"]);
        assert_eq!(v[0].1, CaseForm { mode: CaseMode::Cap, turkish: Some(true) });
        assert_eq!(v[3].1, CaseForm { mode: CaseMode::Upper, turkish: Some(false) });
        let v = case_variants("sig");
        assert_eq!(v[0].0, "Sig");
        assert_eq!(v[0].1.turkish, None);
        assert_eq!(v[1].0, "SİG");
    }

    #[test]
    fn rules_follow_the_text_first() {
        let upper_us = CaseForm { mode: CaseMode::Upper, turkish: Some(false) };
        // IMZA typed on a US keyboard, Turkish text → Turkish rule
        assert_eq!(adapt_case("iyi çalışmalar", Some(upper_us), true), "İYİ ÇALIŞMALAR");
        let upper_tr = CaseForm { mode: CaseMode::Upper, turkish: Some(true) };
        // SİG typed with Turkish rule, English text with w → plain rule
        assert_eq!(adapt_case("with kind regards", Some(upper_tr), true), "WITH KIND REGARDS");
        // text says nothing → the typed spelling decides
        assert_eq!(adapt_case("iyi", Some(upper_us), true), "IYI");
        assert_eq!(adapt_case("iyi", Some(upper_tr), false), "İYİ");
        // neither → the UI language
        let neutral = CaseForm { mode: CaseMode::Cap, turkish: None };
        assert_eq!(adapt_case("iyi", Some(neutral), true), "İyi");
        assert_eq!(adapt_case("iyi", Some(neutral), false), "Iyi");
    }

    #[test]
    fn addresses_are_never_changed() {
        let up = CaseForm { mode: CaseMode::Upper, turkish: None };
        for a in ["mail@example.com", "https://macik.com.tr/x", "www.macik.com.tr", "FTP://host"] {
            assert!(looks_like_address(a), "{a}");
            assert_eq!(adapt_case(a, Some(up), true), a);
        }
        for a in ["a@b", "@b.c", "a@.c", "a b@c.d", "merhaba"] {
            assert!(!looks_like_address(a), "{a}");
        }
        assert!(looks_like_address("a@b..c"));
    }
}
