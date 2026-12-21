//! What an expansion (or a hotkey's text) writes: variables filled in, the case adapted to how the trigger was typed,
//! the caret mark taken out (how far the caret steps back), and whether the text must be pasted instead of typed.

use chrono::NaiveDateTime;

use crate::casing::{CaseForm, adapt_case};
use crate::html;
use crate::text::cluster_count;
use crate::variables::{CURSOR_MARK, render, split_cursor};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Composed {
    /// Plain text, or HTML when `rich`.
    pub text: String,
    /// Steps left after writing (the `{{imleç}}` position).
    pub left: usize,
    pub rich: bool,
    /// Plain text that must be pasted: a multi-line clipboard value went into it (typing it would press Enter for
    /// every line break, which sends forms and chat messages).
    pub paste: bool,
}

/// Builds the text. `dynamic`: fill in variables (`clipboard` is asked once, only when the text uses it; `values` are
/// the fill-in answers). `form`: how the trigger was typed (case adaptation, plain text only).
#[allow(clippy::too_many_arguments)]
pub fn compose(
    source: &str,
    rich: bool,
    dynamic: bool,
    form: Option<CaseForm>,
    default_turkish: bool,
    now: &NaiveDateTime,
    clipboard: &mut dyn FnMut() -> Option<String>,
    values: &[(String, String)],
) -> Composed {
    let mut multi_line_clip = false;
    let text = if dynamic {
        let mut clip = || {
            let value = clipboard();
            if value.as_deref().is_some_and(|v| v.contains('\n')) {
                multi_line_clip = true;
            }
            value
        };
        render(source, now, &mut clip, values, rich)
    } else {
        source.to_string()
    };
    if rich {
        let left = if text.contains(CURSOR_MARK) { split_cursor(&html::to_plain(&text)).1 } else { 0 };
        let html: String = text.chars().filter(|&c| c != CURSOR_MARK).collect();
        return Composed { text: html, left, rich: true, paste: false };
    }
    let adapted = adapt_case(&text, form, default_turkish);
    let (plain, left) = split_cursor(&adapted);
    let paste = multi_line_clip && plain.contains('\n');
    Composed { text: plain, left, rich: false, paste }
}

/// Can a Backspace right after this expansion undo it? Only typed plain text without the caret moved, line breaks
/// or multi-code-point characters (where one Backspace would not remove exactly one character everywhere).
pub fn undoable(c: &Composed) -> bool {
    !c.rich && !c.paste && c.left == 0 && !c.text.is_empty() && !c.text.contains('\n') && !c.text.contains('\t')
        && c.text.chars().count() == cluster_count(&c.text)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::casing::CaseMode;
    use chrono::NaiveDate;

    fn now() -> NaiveDateTime {
        NaiveDate::from_ymd_opt(2026, 12, 21).unwrap().and_hms_opt(14, 30, 0).unwrap()
    }

    fn none() -> Option<String> {
        None
    }

    #[test]
    fn plain_text_with_case_and_caret() {
        let cap = Some(CaseForm { mode: CaseMode::Cap, turkish: Some(true) });
        let c = compose("iyi çalışmalar", false, false, cap, true, &now(), &mut none, &[]);
        assert_eq!(c.text, "İyi çalışmalar");
        let c = compose("Merhaba {{imleç}}, nasılsın?", false, true, None, true, &now(), &mut none, &[]);
        assert_eq!((c.text.as_str(), c.left), ("Merhaba , nasılsın?", 11));
        // without "dynamic" the braces stay as typed
        let c = compose("{{tarih}}", false, false, None, true, &now(), &mut none, &[]);
        assert_eq!(c.text, "{{tarih}}");
        let upper = Some(CaseForm { mode: CaseMode::Upper, turkish: None });
        let c = compose("{{tarih}} imza", false, true, upper, true, &now(), &mut none, &[]);
        assert_eq!(c.text, "21.12.2026 İMZA");
    }

    #[test]
    fn multi_line_clipboard_is_pasted() {
        let mut clip = || Some("satır 1\nsatır 2".to_string());
        let c = compose("Not: {{pano}}", false, true, None, true, &now(), &mut clip, &[]);
        assert!(c.paste);
        assert_eq!(c.text, "Not: satır 1\nsatır 2");
        let mut one = || Some("tek".to_string());
        let c = compose("Not:\n{{pano}}", false, true, None, true, &now(), &mut one, &[]);
        assert!(!c.paste); // the record's own line breaks are typed as before
    }

    #[test]
    fn rich_text_keeps_html_and_counts_the_caret_on_plain_text() {
        let src = "<p><b>Ad:</b> {{alan:Ad}}{{imleç}} son</p>";
        let values = vec![("ad".to_string(), "Ali <x>".to_string())];
        let c = compose(src, true, true, None, true, &now(), &mut none, &values);
        assert!(c.rich);
        assert_eq!(c.text, "<p><b>Ad:</b> Ali &lt;x&gt; son</p>");
        assert_eq!(c.left, 4);
    }

    #[test]
    fn undo_rules() {
        let typed = Composed { text: "Saygılarımla".into(), left: 0, rich: false, paste: false };
        assert!(undoable(&typed));
        assert!(!undoable(&Composed { left: 2, ..typed.clone() }));
        assert!(!undoable(&Composed { text: "a\nb".into(), ..typed.clone() }));
        assert!(!undoable(&Composed { text: "👍🏽".into(), ..typed.clone() }));
        assert!(!undoable(&Composed { rich: true, ..typed }));
    }
}
