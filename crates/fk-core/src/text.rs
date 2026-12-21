//! Small text helpers shared by variables, casing, triggers and search: name folding, Turkish-aware case mapping,
//! newline normalisation and the "user-perceived character" count used to move the caret.

use unicode_segmentation::UnicodeSegmentation;

/// Folds a name for comparison: no case and no Turkish-letter difference ("İmleç" = "imlec" = "IMLEC").
pub fn fold(text: &str) -> String {
    let trimmed = text.trim();
    let mut out = String::with_capacity(trimmed.len());
    for ch in trimmed.chars() {
        let ch = if ch == 'İ' || ch == 'I' { 'i' } else { ch };
        for low in ch.to_lowercase() {
            out.push(match low {
                'ı' => 'i',
                'ç' => 'c',
                'ş' => 's',
                'ğ' => 'g',
                'ö' => 'o',
                'ü' => 'u',
                'â' => 'a',
                'î' => 'i',
                'û' => 'u',
                other => other,
            });
        }
    }
    out
}

/// `\r\n` and lone `\r` become `\n`.
pub fn normalize_newlines(text: &str) -> String {
    text.replace("\r\n", "\n").replace('\r', "\n")
}

/// Part of a word (letter, digit, underscore)? An immediate trigger does not fire right after one of these.
pub fn is_word_char(ch: char) -> bool {
    ch.is_alphanumeric() || ch == '_'
}

/// User-perceived characters: how many Left presses take the caret over `text`. Combining marks, variation selectors,
/// skin tones, ZWJ emoji and flag pairs are one step each; a line break is one step.
pub fn cluster_count(text: &str) -> usize {
    normalize_newlines(text).graphemes(true).count()
}

fn has_case(ch: char) -> bool {
    let lower: String = ch.to_lowercase().collect();
    let upper: String = ch.to_uppercase().collect();
    lower != upper
}

/// Index (in chars) of the first letter that has an upper and a lower form.
pub fn first_cased(text: &str) -> Option<usize> {
    text.chars().position(has_case)
}

/// Upper-cases; with Turkish rules i → İ and ı → I.
pub fn upper_text(text: &str, turkish: bool) -> String {
    let mut out = String::with_capacity(text.len());
    for ch in text.chars() {
        match ch {
            'i' if turkish => out.push('İ'),
            'ı' if turkish => out.push('I'),
            _ => out.extend(ch.to_uppercase()),
        }
    }
    out
}

/// Lower-cases; with Turkish rules I → ı. İ is always i (never "i̇").
pub fn lower_text(text: &str, turkish: bool) -> String {
    let mut out = String::with_capacity(text.len());
    for ch in text.chars() {
        match ch {
            'I' if turkish => out.push('ı'),
            'İ' => out.push('i'),
            _ => out.extend(ch.to_lowercase()),
        }
    }
    out
}

/// Upper-cases the first cased letter (leading spaces and marks are skipped); the rest stays as it is.
pub fn capitalize_first(text: &str, turkish: bool) -> String {
    let Some(index) = first_cased(text) else {
        return text.to_string();
    };
    let mut out = String::with_capacity(text.len() + 2);
    for (i, ch) in text.chars().enumerate() {
        if i == index {
            out.push_str(&upper_text(&ch.to_string(), turkish));
        } else {
            out.push(ch);
        }
    }
    out
}

/// Number of chars (code points), the unit of trigger lengths and erase counts.
pub fn char_len(text: &str) -> usize {
    text.chars().count()
}

/// The last `n` chars of `text` (all of it when shorter).
pub fn last_chars(text: &str, n: usize) -> &str {
    let total = char_len(text);
    if n >= total {
        return text;
    }
    let skip = total - n;
    let start = text.char_indices().nth(skip).map(|(i, _)| i).unwrap_or(text.len());
    &text[start..]
}

/// First `max` chars of `text`.
pub fn first_chars(text: &str, max: usize) -> &str {
    match text.char_indices().nth(max) {
        Some((i, _)) => &text[..i],
        None => text,
    }
}

/// Shortens to `max` chars with an ellipsis (for list details and notifications).
pub fn shorten(text: &str, max: usize) -> String {
    if char_len(text) <= max {
        return text.to_string();
    }
    let mut out: String = first_chars(text, max.saturating_sub(1)).trim_end().to_string();
    out.push('…');
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fold_ignores_case_and_turkish_letters() {
        assert_eq!(fold("İmleç"), "imlec");
        assert_eq!(fold("IMLEC"), "imlec");
        assert_eq!(fold("  Şehir "), "sehir");
        assert_eq!(fold("ÜNVAN"), "unvan");
    }

    #[test]
    fn turkish_case_mapping() {
        assert_eq!(upper_text("iyi çalışmalar", true), "İYİ ÇALIŞMALAR");
        assert_eq!(upper_text("with kind regards", false), "WITH KIND REGARDS");
        assert_eq!(lower_text("IŞIK", true), "ışık");
        assert_eq!(lower_text("İSTANBUL", false), "istanbul");
        assert_eq!(capitalize_first("  imza", true), "  İmza");
        assert_eq!(capitalize_first("imza", false), "Imza");
        assert_eq!(capitalize_first("123", true), "123");
    }

    #[test]
    fn cluster_count_counts_what_the_eye_sees() {
        assert_eq!(cluster_count("abc"), 3);
        assert_eq!(cluster_count("a\r\nb"), 3);
        assert_eq!(cluster_count("e\u{301}"), 1); // combining accent
        assert_eq!(cluster_count("👍🏽"), 1); // skin tone
        assert_eq!(cluster_count("👨‍👩‍👧"), 1); // ZWJ family
        assert_eq!(cluster_count("🇹🇷🇺🇸"), 2); // two flags
        assert_eq!(cluster_count("❤️"), 1); // variation selector
    }

    #[test]
    fn char_slicing() {
        assert_eq!(last_chars("çalış", 3), "lış");
        assert_eq!(last_chars("ab", 5), "ab");
        assert_eq!(first_chars("çalış", 2), "ça");
        assert_eq!(shorten("abcdef", 4), "abc…");
        assert_eq!(shorten("abc", 4), "abc");
    }
}
