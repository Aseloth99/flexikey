/**
 * Number and time formatting for the UI (pure; tested with node --test). The percent sign goes in front in Turkish
 * ("%45") and behind in English ("45%"), decimals have a comma in Turkish, as in the family's other apps.
 */
import { fill, t, type Lang } from "./i18n";

/** The percent sign around a number that is already written out. */
export function pctText(value: number | string, lang: Lang): string {
  return lang === "tr" ? `%${value}` : `${value}%`;
}

/** "800 B", "512 KB", "10,4 MB" / "10.4 MB". */
export function size(bytes: number, lang: Lang): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "—";
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  const mb = bytes / (1024 * 1024);
  const n = mb.toFixed(mb < 100 ? 1 : 0);
  return `${lang === "tr" ? n.replace(".", ",") : n} MB`;
}

/** "2,1 MB/sn" / "2.1 MB/s". */
export function rate(bytesPerSecond: number, lang: Lang): string {
  return `${size(bytesPerSecond, lang)}/${lang === "tr" ? "sn" : "s"}`;
}

/** "az önce", "5 dk önce", "3 sa önce", "dün", "2 gün önce", "11 Ara tarihinde" (a week and more). `unixSec` 0 = never. */
export function ago(unixSec: number, nowMs: number, lang: Lang): string {
  if (!unixSec) return "";
  const s = Math.max(0, Math.floor(nowMs / 1000) - unixSec);
  if (s < 60) return t(lang, "ago_now");
  if (s < 3600) return fill(t(lang, "ago_min"), { n: Math.floor(s / 60) });
  if (s < 86400) return fill(t(lang, "ago_hour"), { n: Math.floor(s / 3600) });
  if (s < 2 * 86400) return t(lang, "ago_yesterday");
  if (s < 7 * 86400) return fill(t(lang, "ago_day"), { n: Math.floor(s / 86400) });
  const d = new Intl.DateTimeFormat(lang === "tr" ? "tr-TR" : "en-GB", { day: "numeric", month: "short" }).format(new Date(unixSec * 1000));
  return fill(t(lang, "ago_date"), { d });
}

/** A backup's time ("2026-12-21T14:05:00", local) as "21 Ara 2026 14:05". */
export function backupTime(at: string, lang: Lang): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(at);
  if (!m) return at;
  const d = new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]);
  const day = new Intl.DateTimeFormat(lang === "tr" ? "tr-TR" : "en-GB", { day: "numeric", month: "short", year: "numeric" }).format(d);
  return `${day} ${m[4]}:${m[5]}`;
}

/** The file name of a path ("C:\\a\\b.json" → "b.json"). */
export function baseName(path: string): string {
  return path.split(/[\\/]/).pop() ?? path;
}
