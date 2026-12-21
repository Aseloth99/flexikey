/**
 * Rich text in the editor. A stored rich value is HTML (1.x wrote Qt's toHtml(), 2.0 the editor's own markup), and it
 * may come from an imported file: before it goes into the editor it is rebuilt from an allow-list (formatting tags,
 * a few style properties, http/https/mailto links), so no script, event handler, frame, form or remote resource of a
 * file can ever reach the page. Parsing happens in an inert DOMParser document (nothing in it runs or loads).
 */

const BLOCK = new Set(["p", "div", "br", "ul", "ol", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "hr"]);
const INLINE = new Set(["span", "b", "strong", "i", "em", "u", "s", "strike", "del", "sub", "sup", "code", "font", "a", "small", "big", "mark"]);
const TABLE = new Set(["table", "thead", "tbody", "tr", "td", "th"]);
/** Elements dropped with everything inside them. */
const DROP = new Set(["script", "style", "head", "title", "meta", "link", "iframe", "frame", "frameset", "object", "embed", "svg", "math", "template", "noscript", "form", "input", "button", "textarea", "select", "img", "video", "audio", "source", "canvas", "base"]);
/** Style properties kept (values must not hold url(), expression() or similar). */
const STYLE_PROPS = new Set(["font-weight", "font-style", "text-decoration", "text-decoration-line", "color", "background-color", "font-size", "font-family", "text-align", "vertical-align"]);

/** A style attribute with only the allowed properties and plain values. */
export function cleanStyle(style: string): string {
  const out: string[] = [];
  for (const decl of style.split(";")) {
    const at = decl.indexOf(":");
    if (at < 0) continue;
    const prop = decl.slice(0, at).trim().toLowerCase();
    const value = decl.slice(at + 1).trim();
    if (!STYLE_PROPS.has(prop) || !value) continue;
    if (/url\s*\(|expression|javascript:|[<>\\]|@import|var\s*\(/i.test(value)) continue;
    out.push(`${prop}: ${value}`);
  }
  return out.join("; ");
}

/** A link target that may stay: http(s) and mailto only. */
export function safeHref(href: string): string | null {
  const h = href.trim();
  return /^(https?:\/\/|mailto:)/i.test(h) ? h : null;
}

/** The allowed copy of an HTML fragment, as markup for the editor. `doc` makes the elements (the page's document). */
export function sanitize(html: string, doc: Document): string {
  const parsed = new DOMParser().parseFromString(html, "text/html");
  const box = doc.createElement("div");
  copyChildren(parsed.body, box, doc);
  return box.innerHTML;
}

function copyChildren(from: Node, to: Node, doc: Document): void {
  for (const node of Array.from(from.childNodes)) {
    if (node.nodeType === Node.TEXT_NODE) {
      to.appendChild(doc.createTextNode(node.textContent ?? ""));
      continue;
    }
    if (node.nodeType !== Node.ELEMENT_NODE) continue;
    const el = node as Element;
    const tag = el.tagName.toLowerCase();
    if (DROP.has(tag)) continue;
    if (!BLOCK.has(tag) && !INLINE.has(tag) && !TABLE.has(tag)) {
      // an unknown wrapper (html, body, center, …): keep what is inside it
      copyChildren(el, to, doc);
      continue;
    }
    const copy = doc.createElement(tag);
    const style = el.getAttribute("style");
    if (style) {
      const clean = cleanStyle(style);
      if (clean) copy.setAttribute("style", clean);
    }
    if (tag === "font") {
      const color = el.getAttribute("color");
      if (color && /^#?[0-9a-z]{1,20}$/i.test(color)) copy.setAttribute("color", color);
    }
    if (tag === "a") {
      const href = safeHref(el.getAttribute("href") ?? "");
      if (href) copy.setAttribute("href", href);
    }
    copyChildren(el, copy, doc);
    to.appendChild(copy);
  }
}

/** HTML for a plain text (pasted plain, or the plain text taken over when Rich is switched on). */
export function plainToHtml(text: string): string {
  const esc = text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  return esc.replace(/\r\n|\r|\n/g, "<br>");
}
