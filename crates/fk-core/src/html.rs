//! Rich text (HTML) helpers: plain text of a rich record (what Qt's `QTextDocument::toPlainText` gave in 1.x, for the
//! HTML 1.x wrote and the simpler HTML the 2.0 editor writes), plain text → HTML, and the Windows CF_HTML clipboard
//! payload.

const BLOCK_TAGS: [&str; 22] = [
    "p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "td", "th", "table", "blockquote", "pre",
    "body", "section", "article", "header", "footer",
];
const SKIP_TAGS: [&str; 5] = ["head", "style", "script", "title", "template"];

fn decode_entity(name: &str) -> Option<char> {
    if let Some(num) = name.strip_prefix('#') {
        let code = match num.strip_prefix(['x', 'X']) {
            Some(hex) => u32::from_str_radix(hex, 16).ok()?,
            None => num.parse::<u32>().ok()?,
        };
        return char::from_u32(code);
    }
    Some(match name {
        "amp" => '&',
        "lt" => '<',
        "gt" => '>',
        "quot" => '"',
        "apos" => '\'',
        "nbsp" => '\u{A0}',
        "ndash" => '–',
        "mdash" => '—',
        "hellip" => '…',
        "laquo" => '«',
        "raquo" => '»',
        "copy" => '©',
        "reg" => '®',
        "trade" => '™',
        "euro" => '€',
        "bull" => '•',
        "middot" => '·',
        "lsquo" => '‘',
        "rsquo" => '’',
        "ldquo" => '“',
        "rdquo" => '”',
        _ => return None,
    })
}

/// Decodes `&…;` entities in text.
pub fn unescape(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    while let Some(pos) = rest.find('&') {
        out.push_str(&rest[..pos]);
        rest = &rest[pos..];
        let end = rest[1..].find(|c: char| c == ';' || c == '&' || c.is_whitespace() || c == '<').map(|i| i + 1);
        match end {
            Some(e) if rest.as_bytes()[e] == b';' && e <= 12 => match decode_entity(&rest[1..e]) {
                Some(c) => {
                    out.push(c);
                    rest = &rest[e + 1..];
                }
                None => {
                    out.push('&');
                    rest = &rest[1..];
                }
            },
            _ => {
                out.push('&');
                rest = &rest[1..];
            }
        }
    }
    out.push_str(rest);
    out
}

pub fn escape(text: &str) -> String {
    let mut out = String::with_capacity(text.len() + 8);
    for c in text.chars() {
        match c {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            _ => out.push(c),
        }
    }
    out
}

struct Tag<'a> {
    name: String,
    closing: bool,
    attrs: &'a str,
}

fn parse_tag(inner: &str) -> Tag<'_> {
    let inner = inner.trim();
    let (closing, body) = match inner.strip_prefix('/') {
        Some(b) => (true, b.trim_start()),
        None => (false, inner),
    };
    let end = body.find(|c: char| c.is_whitespace() || c == '/' || c == '>').unwrap_or(body.len());
    Tag { name: body[..end].to_ascii_lowercase(), closing, attrs: &body[end..] }
}

/// Plain text of HTML, the way Qt's `toPlainText` reads it: every block is a line, `<br>` breaks a line (a trailing one
/// in a block does not add a line), whitespace collapses unless the document says `white-space: pre-wrap` (Qt's own
/// HTML), entities are decoded and no-break spaces become spaces.
pub fn to_plain(html: &str) -> String {
    let preserve = html.contains("white-space: pre-wrap") || html.contains("white-space:pre-wrap");
    let mut blocks: Vec<String> = Vec::new();
    let mut current = String::new();
    // a block was opened (or text was seen) since the last flush
    let mut open = false;
    let mut pending_br = 0usize;
    let mut skip_depth: Vec<String> = Vec::new();
    let mut pre_depth = 0usize;

    let flush = |blocks: &mut Vec<String>, current: &mut String, open: &mut bool, pending_br: &mut usize| {
        if *open || !current.is_empty() {
            blocks.push(std::mem::take(current));
        }
        *open = false;
        *pending_br = 0; // a trailing <br> in a block adds nothing
    };

    let mut rest = html;
    while !rest.is_empty() {
        if let Some(stripped) = rest.strip_prefix("<!--") {
            rest = stripped.find("-->").map_or("", |i| &stripped[i + 3..]);
            continue;
        }
        if rest.starts_with('<')
            && let Some(close) = rest.find('>')
        {
            let inner = &rest[1..close];
            rest = &rest[close + 1..];
            if inner.starts_with('!') || inner.starts_with('?') {
                continue;
            }
            let tag = parse_tag(inner);
            if let Some(top) = skip_depth.last() {
                if tag.closing && *top == tag.name {
                    skip_depth.pop();
                }
                continue;
            }
            if SKIP_TAGS.contains(&tag.name.as_str()) {
                if !tag.closing && !tag.attrs.trim_end().ends_with('/') {
                    skip_depth.push(tag.name);
                }
                continue;
            }
            if tag.name == "br" {
                pending_br += 1;
                open = true;
                continue;
            }
            if tag.name == "img" {
                continue;
            }
            if tag.name == "pre" {
                pre_depth = if tag.closing { pre_depth.saturating_sub(1) } else { pre_depth + 1 };
            }
            if BLOCK_TAGS.contains(&tag.name.as_str()) {
                flush(&mut blocks, &mut current, &mut open, &mut pending_br);
                if !tag.closing && !matches!(tag.name.as_str(), "ul" | "ol" | "table" | "tr" | "body") {
                    open = true;
                }
            }
            continue;
        }
        // text up to the next tag
        let first = rest.chars().next().map_or(1, char::len_utf8);
        let end = rest[first..].find('<').map_or(rest.len(), |i| i + first);
        let raw = &rest[..end];
        rest = &rest[end..];
        if !skip_depth.is_empty() {
            continue;
        }
        let text = unescape(raw);
        let keep = preserve || pre_depth > 0;
        if keep {
            if !open && current.is_empty() && text.trim().is_empty() {
                continue; // whitespace between blocks
            }
        } else if text.trim().is_empty() && (current.is_empty() || current.ends_with(' ')) && pending_br == 0 {
            continue;
        }
        for _ in 0..std::mem::take(&mut pending_br) {
            current.push('\n');
        }
        if keep {
            current.push_str(&text.replace("\r\n", "\n"));
        } else {
            let mut last_space = current.is_empty() || current.ends_with(' ') || current.ends_with('\n');
            for c in text.chars() {
                if c.is_whitespace() && c != '\u{A0}' {
                    if !last_space {
                        current.push(' ');
                        last_space = true;
                    }
                } else {
                    current.push(c);
                    last_space = false;
                }
            }
        }
        open = true;
    }
    flush(&mut blocks, &mut current, &mut open, &mut pending_br);
    let blocks: Vec<String> = if preserve {
        blocks
    } else {
        blocks.into_iter().map(|b| b.trim_end_matches(' ').to_string()).collect()
    };
    blocks.join("\n").replace(['\u{A0}', '\u{2028}'], " ").replace('\u{2029}', "\n")
}

/// Plain text as simple HTML (one `<p>` per line, empty lines kept) for turning a plain record into a rich one.
pub fn from_plain(text: &str) -> String {
    text.split('\n')
        .map(|line| if line.is_empty() { "<p><br></p>".to_string() } else { format!("<p>{}</p>", escape(line)) })
        .collect()
}

const START_FRAGMENT: &str = "<!--StartFragment-->";
const END_FRAGMENT: &str = "<!--EndFragment-->";

/// The Windows "HTML Format" (CF_HTML) payload. The offsets are BYTE offsets of the UTF-8 data (ç ğ ı ö ş ü are two
/// bytes each; counting characters would cut the pasted text short).
pub fn cf_html(fragment: &str) -> Vec<u8> {
    let header = |a: usize, b: usize, c: usize, d: usize| {
        format!("Version:0.9\r\nStartHTML:{a:010}\r\nEndHTML:{b:010}\r\nStartFragment:{c:010}\r\nEndFragment:{d:010}\r\n")
    };
    let header_len = header(0, 0, 0, 0).len();
    let prefix = format!("<html><body>{START_FRAGMENT}");
    let suffix = format!("{END_FRAGMENT}</body></html>");
    let start_html = header_len;
    let start_fragment = start_html + prefix.len();
    let end_fragment = start_fragment + fragment.len();
    let end_html = end_fragment + suffix.len();
    let mut out = header(start_html, end_html, start_fragment, end_fragment).into_bytes();
    out.extend_from_slice(prefix.as_bytes());
    out.extend_from_slice(fragment.as_bytes());
    out.extend_from_slice(suffix.as_bytes());
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn qt_generated_html_matches_qt_plain_text() {
        let data: serde_json::Value =
            serde_json::from_str(include_str!("../tests/data/qt_html.json")).expect("test data");
        for case in data.as_array().unwrap() {
            let name = case["name"].as_str().unwrap();
            if name.starts_with("generic") {
                continue;
            }
            assert_eq!(to_plain(case["html"].as_str().unwrap()), case["plain"].as_str().unwrap(), "{name}");
        }
    }

    #[test]
    fn generic_html_reads_sensibly() {
        assert_eq!(
            to_plain(
                "<div>Bir&nbsp;iki <b>üç</b></div><ul><li>x</li><li>y</li></ul><p>son&#33;&#x41;</p>\
                 <table><tr><td>a</td><td>b</td></tr></table>"
            ),
            "Bir iki üç\nx\ny\nson!A\na\nb"
        );
        assert_eq!(to_plain("<p>a\n   b</p><p>c<br></p><script>x</script><style>p{}</style>d"), "a b\nc\nd");
        assert_eq!(to_plain("x<br>y<br><br>z"), "x\ny\n\nz");
        assert_eq!(to_plain("<p>a</p><p><br></p><p>b</p>"), "a\n\nb");
        assert_eq!(to_plain("<!-- c --><span>  a  &amp;  b </span>"), "a & b");
        assert_eq!(to_plain("a &unknown; & b &lt"), "a &unknown; & b &lt");
        assert_eq!(to_plain("<pre>a  b\n c</pre>"), "a  b\n c");
    }

    #[test]
    fn plain_to_html_round_trips() {
        let text = "Satır <1>\n\n  & son";
        let html = from_plain(text);
        assert_eq!(html, "<p>Satır &lt;1&gt;</p><p><br></p><p>  &amp; son</p>");
        assert_eq!(to_plain(&format!("<style>p {{ white-space: pre-wrap; }}</style>{html}")), text);
    }

    #[test]
    fn cf_html_offsets_are_bytes() {
        let fragment = "<b>çğış</b>";
        let data = cf_html(fragment);
        let text = String::from_utf8(data.clone()).unwrap();
        let field = |name: &str| -> usize {
            let at = text.find(name).unwrap() + name.len();
            text[at..at + 10].parse().unwrap()
        };
        let (sf, ef) = (field("StartFragment:"), field("EndFragment:"));
        assert_eq!(&data[sf..ef], fragment.as_bytes());
        assert_eq!(field("EndHTML:"), data.len());
        assert!(text[field("StartHTML:")..].starts_with("<html><body>"));
    }
}
