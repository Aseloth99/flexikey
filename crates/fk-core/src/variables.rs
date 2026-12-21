//! Variables in expansion texts (same grammar as FlexiKey 1.x):
//!
//! ```text
//! {{tarih}}  {{tarih:d MMMM yyyy}}  {{tarih+1}}  {{tarih-1a}}     today / tomorrow / a month ago
//! {{saat}}   {{saat:HH:mm:ss}}                                   the time now
//! {{pano}}                                                       the clipboard's plain text
//! {{imleç}}                                                      the caret goes back here after typing
//! {{alan:Ad}}  {{alan:Şehir=Ankara}}  {{alan:Ünvan=Bay|Bayan}}    asked in a small window while expanding
//! ```
//!
//! English names: date, time, clipboard, cursor, field (input too). A date written with the Turkish name gives Turkish
//! month/day names, the English name English ones. Format letters are Qt's (d dd ddd dddd M MM MMM MMMM yy yyyy H HH
//! h hh m mm s ss AP ap); text in single quotes is literal ('' is a quote). A number added to a date counts days; a
//! letter makes it weeks (h/w), months (a/m) or years (y). An unknown `{{...}}` stays as it is.

use chrono::{Datelike, Duration, NaiveDate, NaiveDateTime, Timelike};

use crate::text::{cluster_count, fold, lower_text, normalize_newlines};

/// Private-use marker for the caret position (never typed).
pub const CURSOR_MARK: char = '\u{E000}';
/// `{{pano}}` is cut to this many chars.
pub const MAX_CLIPBOARD_CHARS: usize = 10_000;
pub const MAX_FIELD_LABEL: usize = 60;
pub const MAX_CHOICES: usize = 30;
const MAX_TOKEN_BODY: usize = 200;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Lang {
    Tr,
    En,
}

impl Lang {
    pub fn from_code(code: &str) -> Lang {
        if code == "en" { Lang::En } else { Lang::Tr }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Unit {
    Day,
    Week,
    Month,
    Year,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Token {
    /// Date and time share one kind: a format plus an optional offset.
    Date { lang: Lang, fmt: String, amount: i64, unit: Unit },
    Clipboard { lang: Lang },
    Cursor { lang: Lang },
    Field { lang: Lang, label: String, default: String, choices: Vec<String> },
}

/// A field to fill in: asked once even when its label occurs several times.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Field {
    pub label: String,
    pub default: String,
    pub choices: Vec<String>,
}

impl Field {
    pub fn key(&self) -> String {
        fold(&self.label)
    }
}

/// One `{{...}}` occurrence in a text: byte range of the whole token and its body.
#[derive(Debug, Clone, Copy)]
struct Span<'a> {
    start: usize,
    end: usize,
    body: &'a str,
}

/// Every `{{body}}` with 1..=200 chars of body free of `{`, `}`, CR and LF (the regex of 1.x, leftmost first).
fn spans(text: &str) -> Vec<Span<'_>> {
    let bytes = text.as_bytes();
    let mut out = Vec::new();
    let mut i = 0;
    while i + 1 < bytes.len() {
        if bytes[i] == b'{' && bytes[i + 1] == b'{' {
            let body_start = i + 2;
            let mut j = body_start;
            let mut count = 0usize;
            let mut ok = false;
            while j < bytes.len() {
                let b = bytes[j];
                if b == b'}' {
                    ok = count >= 1 && j + 1 < bytes.len() && bytes[j + 1] == b'}';
                    break;
                }
                if b == b'{' || b == b'\r' || b == b'\n' {
                    break;
                }
                // count chars, not bytes (continuation bytes are 10xxxxxx)
                if b & 0xC0 != 0x80 {
                    count += 1;
                    if count > MAX_TOKEN_BODY {
                        break;
                    }
                }
                j += 1;
            }
            if ok {
                out.push(Span { start: i, end: j + 2, body: &text[body_start..j] });
                i = j + 2;
                continue;
            }
        }
        i += 1;
    }
    out
}

/// A token head: the name and an optional (sign, amount, unit) shift.
type Head = (String, Option<(char, u32, String)>);

/// `name [+|- digits [unit]]` with free spaces around, as 1.x's `_HEAD_RE`.
fn parse_head(head: &str) -> Option<Head> {
    let chars: Vec<char> = head.chars().collect();
    let mut i = 0;
    let skip_ws = |i: &mut usize| {
        while *i < chars.len() && chars[*i].is_whitespace() {
            *i += 1;
        }
    };
    skip_ws(&mut i);
    let start = i;
    while i < chars.len() && chars[i].is_alphabetic() {
        i += 1;
    }
    if i == start {
        return None;
    }
    let name: String = chars[start..i].iter().collect();
    skip_ws(&mut i);
    if i == chars.len() {
        return Some((name, None));
    }
    let sign = chars[i];
    if sign != '+' && sign != '-' {
        return None;
    }
    i += 1;
    skip_ws(&mut i);
    let digits_start = i;
    while i < chars.len() && chars[i].is_ascii_digit() {
        i += 1;
    }
    let ndig = i - digits_start;
    if ndig == 0 || ndig > 5 {
        return None;
    }
    let amount: u32 = chars[digits_start..i].iter().collect::<String>().parse().ok()?;
    skip_ws(&mut i);
    let unit_start = i;
    while i < chars.len() && chars[i].is_alphabetic() {
        i += 1;
    }
    let unit: String = chars[unit_start..i].iter().collect();
    skip_ws(&mut i);
    if i != chars.len() {
        return None;
    }
    Some((name, Some((sign, amount, unit))))
}

fn unit_of(text: &str) -> Option<Unit> {
    Some(match fold(text).as_str() {
        "" | "g" | "gun" | "d" | "day" | "days" => Unit::Day,
        "h" | "hafta" | "w" | "week" | "weeks" => Unit::Week,
        "a" | "ay" | "m" | "month" | "months" => Unit::Month,
        "y" | "yil" | "year" | "years" => Unit::Year,
        _ => return None,
    })
}

pub fn default_date_format(lang: Lang) -> &'static str {
    match lang {
        Lang::Tr => "dd.MM.yyyy",
        Lang::En => "yyyy-MM-dd",
    }
}
pub const DEFAULT_TIME_FORMAT: &str = "HH:mm";

fn field_token(lang: Lang, arg: &str) -> Option<Token> {
    let (label, sep, default) = match arg.split_once('=') {
        Some((l, d)) => (l, true, d),
        None => (arg, false, ""),
    };
    let label = label.trim();
    if label.is_empty() || label.chars().count() > MAX_FIELD_LABEL {
        return None;
    }
    let mut choices: Vec<String> = Vec::new();
    if sep && default.contains('|') {
        for part in default.split('|') {
            let part = part.trim();
            if !part.is_empty() && !choices.iter().any(|c| c == part) {
                choices.push(part.to_string());
            }
        }
        choices.truncate(MAX_CHOICES);
        let first = choices.first().cloned().unwrap_or_default();
        return Some(Token::Field { lang, label: label.to_string(), default: first, choices });
    }
    Some(Token::Field { lang, label: label.to_string(), default: default.trim().to_string(), choices })
}

/// The text inside `{{...}}` → a token, or None (the text then stays as it is).
pub fn parse_token(body: &str) -> Option<Token> {
    let (head, sep, arg) = match body.split_once(':') {
        Some((h, a)) => (h, true, a),
        None => (body, false, ""),
    };
    let (name, offset) = parse_head(head)?;
    let name = fold(&name);
    let lang_of = |tr: &str, en: &[&str]| -> Option<Lang> {
        if name == tr {
            Some(Lang::Tr)
        } else if en.contains(&name.as_str()) {
            Some(Lang::En)
        } else {
            None
        }
    };
    if let Some(lang) = lang_of("alan", &["field", "input"]) {
        return if offset.is_some() || !sep { None } else { field_token(lang, arg) };
    }
    if let Some(lang) = lang_of("tarih", &["date"]) {
        let (amount, unit) = match offset {
            Some((sign, amount, unit)) => {
                let unit = unit_of(&unit)?;
                let amount = i64::from(amount) * if sign == '-' { -1 } else { 1 };
                (amount, unit)
            }
            None => (0, Unit::Day),
        };
        let fmt = if sep && !arg.trim().is_empty() { arg.to_string() } else { default_date_format(lang).to_string() };
        return Some(Token::Date { lang, fmt, amount, unit });
    }
    if offset.is_some() {
        return None;
    }
    if let Some(lang) = lang_of("saat", &["time"]) {
        let fmt = if sep && !arg.trim().is_empty() { arg.to_string() } else { DEFAULT_TIME_FORMAT.to_string() };
        return Some(Token::Date { lang, fmt, amount: 0, unit: Unit::Day });
    }
    if sep {
        return None; // clipboard and cursor take no argument
    }
    if let Some(lang) = lang_of("pano", &["clipboard"]) {
        return Some(Token::Clipboard { lang });
    }
    if let Some(lang) = lang_of("imlec", &["cursor"]) {
        return Some(Token::Cursor { lang });
    }
    None
}

fn tokens(text: &str) -> impl Iterator<Item = (Span<'_>, Token)> {
    spans(text).into_iter().filter_map(|span| parse_token(span.body).map(|t| (span, t)))
}

/// Does the text hold at least one known variable? (decides the `dynamic` mark when saving)
pub fn has_placeholders(text: &str) -> bool {
    tokens(text).next().is_some()
}

/// Fields to ask, in order of first occurrence (the first occurrence defines default and choices).
pub fn fields_of(text: &str) -> Vec<Field> {
    let mut out: Vec<Field> = Vec::new();
    for (_, token) in tokens(text) {
        if let Token::Field { label, default, choices, .. } = token {
            let field = Field { label, default, choices };
            if !out.iter().any(|f| f.key() == field.key()) {
                out.push(field);
            }
        }
    }
    out
}

pub fn uses_clipboard(text: &str) -> bool {
    tokens(text).any(|(_, t)| matches!(t, Token::Clipboard { .. }))
}

// ------------------------------------------------------------------------------------------------ date formats
const MONTHS_TR: [&str; 12] =
    ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"];
const MONTHS_EN: [&str; 12] = [
    "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
    "December",
];
const MONTHS_SHORT_TR: [&str; 12] = ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"];
const MONTHS_SHORT_EN: [&str; 12] = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DAYS_TR: [&str; 7] = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"];
const DAYS_EN: [&str; 7] = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const DAYS_SHORT_TR: [&str; 7] = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"];
const DAYS_SHORT_EN: [&str; 7] = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

fn ampm(lang: Lang, pm: bool) -> &'static str {
    match (lang, pm) {
        (Lang::Tr, false) => "ÖÖ",
        (Lang::Tr, true) => "ÖS",
        (Lang::En, false) => "AM",
        (Lang::En, true) => "PM",
    }
}

fn strip_quoted(fmt: &str) -> String {
    // re.sub(r"'[^']*'?", "", fmt)
    let mut out = String::new();
    let mut chars = fmt.chars().peekable();
    while let Some(ch) = chars.next() {
        if ch == '\'' {
            for c in chars.by_ref() {
                if c == '\'' {
                    break;
                }
            }
        } else {
            out.push(ch);
        }
    }
    out
}

fn date_part(moment: &NaiveDateTime, ch: char, run: usize, lang: Lang, twelve: bool) -> String {
    let weekday = moment.weekday().num_days_from_monday() as usize;
    let month0 = moment.month0() as usize;
    match ch {
        'd' => match run {
            r if r >= 4 => (if lang == Lang::En { DAYS_EN } else { DAYS_TR })[weekday].to_string(),
            3 => (if lang == Lang::En { DAYS_SHORT_EN } else { DAYS_SHORT_TR })[weekday].to_string(),
            2 => format!("{:02}", moment.day()),
            _ => moment.day().to_string(),
        },
        'M' => match run {
            r if r >= 4 => (if lang == Lang::En { MONTHS_EN } else { MONTHS_TR })[month0].to_string(),
            3 => (if lang == Lang::En { MONTHS_SHORT_EN } else { MONTHS_SHORT_TR })[month0].to_string(),
            2 => format!("{:02}", moment.month()),
            _ => moment.month().to_string(),
        },
        'y' => {
            if run == 2 {
                format!("{:02}", moment.year().rem_euclid(100))
            } else {
                format!("{:04}", moment.year())
            }
        }
        'H' | 'h' => {
            let mut hour = moment.hour();
            if ch == 'h' && twelve {
                hour %= 12;
                if hour == 0 {
                    hour = 12;
                }
            }
            if run >= 2 { format!("{hour:02}") } else { hour.to_string() }
        }
        _ => {
            let value = if ch == 'm' { moment.minute() } else { moment.second() };
            if run >= 2 { format!("{value:02}") } else { value.to_string() }
        }
    }
}

/// Date/time with Qt format letters; month and day names in `lang`.
pub fn format_datetime(moment: &NaiveDateTime, fmt: &str, lang: Lang) -> String {
    let stripped = strip_quoted(fmt);
    let twelve = stripped.contains("AP") || stripped.contains("ap");
    let chars: Vec<char> = fmt.chars().collect();
    let n = chars.len();
    let mut out = String::new();
    let mut i = 0;
    while i < n {
        let ch = chars[i];
        if ch == '\'' {
            match chars[i + 1..].iter().position(|&c| c == '\'') {
                Some(0) => {
                    out.push('\'');
                    i += 2;
                }
                Some(off) => {
                    out.extend(&chars[i + 1..i + 1 + off]);
                    i = i + 1 + off + 1;
                }
                None => {
                    out.extend(&chars[i + 1..]);
                    break;
                }
            }
            continue;
        }
        if i + 1 < n && ((ch == 'A' && chars[i + 1] == 'P') || (ch == 'a' && chars[i + 1] == 'p')) {
            let marker = ampm(lang, moment.hour() >= 12);
            if ch == 'A' {
                out.push_str(marker);
            } else {
                out.push_str(&lower_text(marker, lang == Lang::Tr));
            }
            i += 2;
            continue;
        }
        if "dMyHhms".contains(ch) {
            let mut end = i;
            while end < n && chars[end] == ch {
                end += 1;
            }
            out.push_str(&date_part(moment, ch, end - i, lang, twelve));
            i = end;
            continue;
        }
        out.push(ch);
        i += 1;
    }
    out
}

fn days_in_month(year: i32, month: u32) -> u32 {
    let (ny, nm) = if month == 12 { (year + 1, 1) } else { (year, month + 1) };
    NaiveDate::from_ymd_opt(ny, nm, 1)
        .and_then(|d| d.pred_opt())
        .map(|d| d.day())
        .unwrap_or(28)
}

/// Adds days/weeks/months/years; the end of the month never overflows (31 Jan + 1 month = 28/29 Feb). Years outside
/// 1..=9999 are an error (the token then stays as text, as in 1.x).
pub fn shift_date(moment: &NaiveDateTime, amount: i64, unit: Unit) -> Option<NaiveDateTime> {
    let result = if amount == 0 {
        *moment
    } else {
        match unit {
            Unit::Day => moment.checked_add_signed(Duration::try_days(amount)?)?,
            Unit::Week => moment.checked_add_signed(Duration::try_weeks(amount)?)?,
            Unit::Month | Unit::Year => {
                let months = amount * if unit == Unit::Year { 12 } else { 1 };
                let total = i64::from(moment.year()) * 12 + i64::from(moment.month0()) + months;
                let year = total.div_euclid(12);
                let month = (total.rem_euclid(12) + 1) as u32;
                if !(1..=9999).contains(&year) {
                    return None;
                }
                let year = year as i32;
                let day = moment.day().min(days_in_month(year, month));
                NaiveDate::from_ymd_opt(year, month, day)?.and_time(moment.time())
            }
        }
    };
    if (1..=9999).contains(&result.year()) { Some(result) } else { None }
}

// ------------------------------------------------------------------------------------------------ rendering
fn html_escape(value: &str) -> String {
    value.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;").replace('\n', "<br>")
}

/// Fills in the variables. The caret place stays as `CURSOR_MARK` (at most one; see `split_cursor`).
///
/// `clipboard`: gives the clipboard's plain text; called once, only when the text has `{{pano}}`.
/// `values`: field key (`Field::key`) → typed value; a field without a value gets its default.
/// `rich`: the text is HTML; filled values are escaped and line breaks become `<br>`.
pub fn render(
    text: &str,
    now: &NaiveDateTime,
    clipboard: &mut dyn FnMut() -> Option<String>,
    values: &[(String, String)],
    rich: bool,
) -> String {
    let text: String = text.chars().filter(|&c| c != CURSOR_MARK).collect();
    let fields = fields_of(&text);
    let mut clip_cache: Option<String> = None;
    let mut cursor_used = false;
    let escape = |value: &str| if rich { html_escape(value) } else { value.to_string() };
    let mut out = String::with_capacity(text.len());
    let mut last = 0;
    for span in spans(&text) {
        out.push_str(&text[last..span.start]);
        last = span.end;
        let whole = &text[span.start..span.end];
        let Some(token) = parse_token(span.body) else {
            out.push_str(whole);
            continue;
        };
        match token {
            Token::Date { lang, fmt, amount, unit } => match shift_date(now, amount, unit) {
                Some(moment) => out.push_str(&escape(&format_datetime(&moment, &fmt, lang))),
                None => out.push_str(whole),
            },
            Token::Clipboard { .. } => {
                if clip_cache.is_none() {
                    let raw = clipboard().unwrap_or_default();
                    let value: String =
                        normalize_newlines(&raw).chars().filter(|&c| c != CURSOR_MARK).take(MAX_CLIPBOARD_CHARS).collect();
                    clip_cache = Some(value);
                }
                out.push_str(&escape(clip_cache.as_deref().unwrap_or("")));
            }
            Token::Cursor { .. } => {
                if !cursor_used {
                    cursor_used = true;
                    out.push(CURSOR_MARK);
                }
            }
            Token::Field { label, default, .. } => {
                let key = fold(&label);
                let value = match values.iter().find(|(k, _)| *k == key) {
                    Some((_, v)) => normalize_newlines(v),
                    None => fields.iter().find(|f| f.key() == key).map(|f| f.default.clone()).unwrap_or(default),
                };
                let value: String = value.chars().filter(|&c| c != CURSOR_MARK).collect();
                out.push_str(&escape(&value));
            }
        }
    }
    out.push_str(&text[last..]);
    out
}

/// Takes the caret mark out: (text, how many steps left the caret goes after typing). A line break is one step.
pub fn split_cursor(text: &str) -> (String, usize) {
    match text.split_once(CURSOR_MARK) {
        None => (text.to_string(), 0),
        Some((head, tail)) => {
            let tail: String = tail.chars().filter(|&c| c != CURSOR_MARK).collect();
            let steps = cluster_count(&tail);
            (format!("{head}{tail}"), steps)
        }
    }
}

/// The editor's preview: dates with the current value, clipboard and fields by bracketed names, the caret as "│"
/// (the clipboard itself is never read).
pub fn preview(text: &str, lang: Lang, now: &NaiveDateTime) -> String {
    let clip_label = if lang == Lang::En { "[Clipboard]" } else { "[Pano]" };
    let filled: Vec<(String, String)> =
        fields_of(text).iter().map(|f| (f.key(), format!("[{}]", f.label))).collect();
    let mut clip = || Some(clip_label.to_string());
    render(text, now, &mut clip, &filled, false).replace(CURSOR_MARK, "│")
}

/// One piece of a text for the editor's coloured token view: plain text or a recognised variable.
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize)]
pub struct Piece {
    pub text: String,
    /// "" for plain text, else "date" | "time" | "clipboard" | "cursor" | "field"
    pub kind: &'static str,
}

/// Splits a text into plain runs and recognised variables (for colouring tokens in the editor).
pub fn pieces(text: &str) -> Vec<Piece> {
    let mut out = Vec::new();
    let mut last = 0;
    for span in spans(text) {
        let Some(token) = parse_token(span.body) else { continue };
        if span.start > last {
            out.push(Piece { text: text[last..span.start].to_string(), kind: "" });
        }
        let kind = match token {
            Token::Date { ref fmt, .. } if !fmt.contains(['d', 'M', 'y']) => "time",
            Token::Date { .. } => "date",
            Token::Clipboard { .. } => "clipboard",
            Token::Cursor { .. } => "cursor",
            Token::Field { .. } => "field",
        };
        out.push(Piece { text: text[span.start..span.end].to_string(), kind });
        last = span.end;
    }
    if last < text.len() {
        out.push(Piece { text: text[last..].to_string(), kind: "" });
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn at(y: i32, mo: u32, d: u32, h: u32, mi: u32, s: u32) -> NaiveDateTime {
        NaiveDate::from_ymd_opt(y, mo, d).unwrap().and_hms_opt(h, mi, s).unwrap()
    }

    fn r(text: &str, now: &NaiveDateTime) -> String {
        render(text, now, &mut || Some("PANO".into()), &[], false)
    }

    #[test]
    fn dates_default_formats_follow_the_name_language() {
        let now = at(2026, 12, 21, 9, 5, 7);
        assert_eq!(r("{{tarih}}", &now), "21.12.2026");
        assert_eq!(r("{{date}}", &now), "2026-12-21");
        assert_eq!(r("{{saat}}", &now), "09:05");
        assert_eq!(r("{{TARİH}}", &now), "21.12.2026");
    }

    #[test]
    fn date_formats_and_names() {
        let now = at(2026, 12, 21, 21, 5, 7);
        assert_eq!(r("{{tarih:d MMMM yyyy dddd}}", &now), "21 Aralık 2026 Pazartesi");
        assert_eq!(r("{{date:MMMM d, yyyy}}", &now), "December 21, 2026");
        assert_eq!(r("{{tarih:ddd MMM yy}}", &now), "Pzt Ara 26");
        assert_eq!(r("{{saat:hh:mm AP}}", &now), "09:05 ÖS");
        assert_eq!(r("{{time:h:mm ap}}", &now), "9:05 pm");
        assert_eq!(r("{{saat:H:m:s}}", &now), "21:5:7");
        assert_eq!(r("{{tarih:'Bugün' d}}", &now), "Bugün 21");
        assert_eq!(r("{{tarih:d''M}}", &now), "21'12");
    }

    #[test]
    fn offsets_and_month_ends() {
        let now = at(2027, 1, 31, 10, 0, 0);
        assert_eq!(r("{{tarih+1}}", &now), "01.02.2027");
        assert_eq!(r("{{tarih + 1 a}}", &now), "28.02.2027");
        assert_eq!(r("{{tarih-1y}}", &now), "31.01.2026");
        assert_eq!(r("{{tarih+2h}}", &now), "14.02.2027");
        assert_eq!(r("{{date+1month:yyyy-MM-dd}}", &now), "2027-02-28");
        assert_eq!(r("{{tarih+1x}}", &now), "{{tarih+1x}}");
        assert_eq!(r("{{tarih+99999y}}", &now), "{{tarih+99999y}}");
        assert_eq!(r("{{saat+1}}", &now), "{{saat+1}}");
    }

    #[test]
    fn unknown_or_malformed_tokens_stay() {
        let now = at(2026, 1, 1, 0, 0, 0);
        assert_eq!(r("{{bilinmeyen}}", &now), "{{bilinmeyen}}");
        assert_eq!(r("{{pano:x}}", &now), "{{pano:x}}");
        assert_eq!(r("{ {tarih}}", &now), "{ {tarih}}");
        assert_eq!(r("{{{tarih}}", &now), "{01.01.2026");
        assert_eq!(r("{{}}", &now), "{{}}");
        assert_eq!(r("{{alan}}", &now), "{{alan}}");
    }

    #[test]
    fn clipboard_is_read_once_and_cut() {
        let now = at(2026, 1, 1, 0, 0, 0);
        let mut calls = 0;
        let out = render(
            "{{pano}}-{{clipboard}}",
            &now,
            &mut || {
                calls += 1;
                Some("a\r\nb".into())
            },
            &[],
            false,
        );
        assert_eq!(out, "a\nb-a\nb");
        assert_eq!(calls, 1);
        let long = "x".repeat(MAX_CLIPBOARD_CHARS + 50);
        let out = render("{{pano}}", &now, &mut || Some(long.clone()), &[], false);
        assert_eq!(out.chars().count(), MAX_CLIPBOARD_CHARS);
        let mut never = || -> Option<String> { panic!("must not read the clipboard") };
        assert_eq!(render("no tokens", &now, &mut never, &[], false), "no tokens");
    }

    #[test]
    fn fields_defaults_choices_and_values() {
        let text = "{{alan:Ad}} {{alan:Ünvan=Bay|Bayan|Bay}} {{alan:ünvan}} {{field:City=Ankara}}";
        let fields = fields_of(text);
        assert_eq!(fields.len(), 3);
        assert_eq!(fields[1].choices, vec!["Bay".to_string(), "Bayan".to_string()]);
        assert_eq!(fields[1].default, "Bay");
        assert_eq!(fields[2].default, "Ankara");
        let now = at(2026, 1, 1, 0, 0, 0);
        let out = render(text, &now, &mut || None, &[("unvan".into(), "Bayan".into())], false);
        assert_eq!(out, " Bayan Bayan Ankara");
    }

    #[test]
    fn rich_values_are_escaped() {
        let now = at(2026, 1, 1, 0, 0, 0);
        let out = render("<b>{{pano}}</b>", &now, &mut || Some("a<b>\n&".into()), &[], true);
        assert_eq!(out, "<b>a&lt;b&gt;<br>&amp;</b>");
    }

    #[test]
    fn cursor_first_only_and_split() {
        let now = at(2026, 1, 1, 0, 0, 0);
        let out = r("Merhaba {{imleç}} dünya{{cursor}}", &now);
        let (text, left) = split_cursor(&out);
        assert_eq!(text, "Merhaba  dünya");
        assert_eq!(left, 6);
        // a stray mark in the clipboard never moves the cursor
        let out = render("{{pano}}x", &now, &mut || Some("a\u{E000}b".into()), &[], false);
        assert_eq!(split_cursor(&out), ("abx".to_string(), 0));
    }

    #[test]
    fn preview_never_reads_the_clipboard() {
        let now = at(2026, 12, 21, 0, 0, 0);
        assert_eq!(preview("{{tarih}} {{pano}} {{alan:Ad}}{{imleç}}", Lang::Tr, &now), "21.12.2026 [Pano] [Ad]│");
        assert_eq!(preview("{{clipboard}}", Lang::En, &now), "[Clipboard]");
    }

    #[test]
    fn placeholders_detection_and_pieces() {
        assert!(has_placeholders("a {{tarih}}"));
        assert!(!has_placeholders("a {{x}} {b}"));
        assert!(uses_clipboard("{{Pano}}"));
        let p = pieces("Tarih: {{tarih}} saat {{saat}} {{x}}");
        let kinds: Vec<_> = p.iter().map(|x| x.kind).collect();
        assert_eq!(kinds, vec!["", "date", "", "time", ""]);
        assert_eq!(p.iter().map(|x| x.text.as_str()).collect::<String>(), "Tarih: {{tarih}} saat {{saat}} {{x}}");
    }

    #[test]
    fn body_length_limit() {
        let now = at(2026, 1, 1, 0, 0, 0);
        let long = format!("{{{{alan:{}}}}}", "a".repeat(195));
        assert_eq!(r(&long, &now), long); // label > 60
        let too_long = format!("{{{{{}}}}}", "a".repeat(201));
        assert!(spans(&too_long).is_empty());
    }
}
