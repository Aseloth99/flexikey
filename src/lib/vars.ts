/**
 * The expansion editor's "Değişken Ekle" menu: the tokens in the language of the UI (Turkish names in Turkish,
 * English in English, as 1.x), and where the caret goes after inserting one (the label part is selected so it can
 * be typed over). Pure; tested with node --test.
 */
import { t, type Key, type Lang } from "./i18n";

export interface VarItem {
  /** The menu label (a dictionary key). */
  label: Key;
  icon: string;
  token: (lang: Lang) => string;
  /** The part of the token to select after inserting it ("" = put the caret after it). */
  select: (lang: Lang) => string;
}

const tr = (lang: Lang) => lang === "tr";

export const VAR_GROUPS: VarItem[][] = [
  [
    { label: "varDate", icon: "calendar", token: (l) => (tr(l) ? "{{tarih}}" : "{{date}}"), select: () => "" },
    {
      label: "varDateLong",
      icon: "calendar",
      token: (l) => (tr(l) ? "{{tarih:d MMMM yyyy dddd}}" : "{{date:MMMM d, yyyy}}"),
      select: () => "",
    },
    { label: "varTomorrow", icon: "calendar", token: (l) => (tr(l) ? "{{tarih+1}}" : "{{date+1}}"), select: () => "" },
    { label: "varTime", icon: "clock", token: (l) => (tr(l) ? "{{saat}}" : "{{time}}"), select: () => "" },
  ],
  [
    { label: "varClipboard", icon: "clipboard", token: (l) => (tr(l) ? "{{pano}}" : "{{clipboard}}"), select: () => "" },
    { label: "varCursor", icon: "cursor", token: (l) => (tr(l) ? "{{imleç}}" : "{{cursor}}"), select: () => "" },
  ],
  [
    {
      label: "varField",
      icon: "field",
      token: (l) => `{{${tr(l) ? "alan" : "field"}:${t(l, "varFieldLabel")}}}`,
      select: (l) => t(l, "varFieldLabel"),
    },
    {
      label: "varChoice",
      icon: "list",
      token: (l) => `{{${tr(l) ? "alan" : "field"}:${t(l, "varChoiceDefault")}}}`,
      select: (l) => t(l, "varChoiceDefault").split("=")[0],
    },
  ],
];

/**
 * Insert `token` into `text` in place of [start, end): the new text and the selection to make (the label part of a
 * field, else an empty selection after the token).
 */
export function insertToken(
  text: string,
  start: number,
  end: number,
  token: string,
  select: string,
): { text: string; selStart: number; selEnd: number } {
  const out = text.slice(0, start) + token + text.slice(end);
  const at = select ? token.indexOf(select) : -1;
  if (at >= 0) return { text: out, selStart: start + at, selEnd: start + at + select.length };
  return { text: out, selStart: start + token.length, selEnd: start + token.length };
}

/** A trigger can adapt its case (fk-core casing::is_case_adaptable): a cased letter, and no capital. */
export function caseAdaptable(trigger: string): boolean {
  const chars = [...trigger];
  const cased = chars.some((c) => c.toLowerCase() !== c.toUpperCase());
  const upper = chars.some((c) => c !== c.toLowerCase() && c === c.toUpperCase());
  return cased && !upper;
}

/** A text cut into plain parts and {{variables}} (the card draws a variable as a small tag: "tarih", "alan:Ad"). */
export function splitTokens(text: string): { text: string; token: boolean }[] {
  const out: { text: string; token: boolean }[] = [];
  let at = 0;
  for (const m of text.matchAll(/\{\{([^{}]+)\}\}/g)) {
    if (m.index > at) out.push({ text: text.slice(at, m.index), token: false });
    out.push({ text: m[1].trim(), token: true });
    at = m.index + m[0].length;
  }
  if (at < text.length) out.push({ text: text.slice(at), token: false });
  return out;
}

/** A variable's short name on a card: a field's name ("alan:Katılım=Evet|Hayır" → "Katılım"), else the variable
 * without its format ("tarih:d MMMM" → "tarih", "tarih+1" stays). */
export function tokenLabel(inner: string): string {
  const field = /^(?:alan|field)\s*:\s*([^=]+)/i.exec(inner);
  if (field) return field[1].trim();
  return inner.split(":")[0].trim();
}
