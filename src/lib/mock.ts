/**
 * DEV ONLY: a fake app for the vite dev server (layout work and screenshots without Rust). backend.ts imports it
 * dynamically behind `import.meta.env.DEV`, so it never ships. Every item, path and name here is made up.
 *
 * The URL picks the scene: `?lang=tr|en&theme=dark|light&design=glass|neumorphic&accent=blue&sort=usage`, `&empty=1`
 * (no items), `&paused=1`, `&hook=failed`, `&notice=1`, `&fired=e2` (a card presses), `&toast=1` (the window's own
 * notice), `&update=offer|downloading|ready|failed|installing|updated|mandatory` (see UPDATE_SCENES; `&offer=1` is
 * "offer", `&busy=1` = a popup is open, which holds a downloaded update back). Other windows: popup
 * `?popup=search|fill|confirm`, toast `?toast=success|update|error`.
 */
import type {
  Accent,
  AppView,
  CaptureEvent,
  Design,
  ExpansionView,
  Fired,
  HotkeyView,
  LangPref,
  PopupRequest,
  SearchRow,
  SettingsView,
  SyncView,
  ThemeMode,
  Toast,
  TrayMenuState,
  UpdateStatus,
} from "./api";
import type { Backend, Command } from "./backend";
import { menuStateFrom } from "./traymenu";
import { keyParts } from "./keys";

type Lang = "tr" | "en";

const SNAKE: Record<string, keyof SettingsView> = {
  language: "language",
  theme: "theme",
  accent: "accent",
  design: "design",
  sort: "sort",
  start_minimized: "startMinimized",
  show_notifications: "showNotifications",
  expand_in_remote_windows: "expandInRemote",
  undo_backspace: "undoBackspace",
  auto_update_check: "autoUpdateCheck",
  auto_update_install: "autoUpdateInstall",
  search_hotkey: "searchHotkey",
  pause_hotkey: "pauseHotkey",
  excluded_apps: "excludedApps",
};

const MODS = new Set(["ctrl", "alt", "shift", "win"]);
const parts = (shortcut: string, _lang?: Lang): string[] => keyParts(shortcut);

function hotkeys(lang: Lang, paused: boolean): HotkeyView[] {
  const tr = lang === "tr";
  const now = Math.floor(Date.now() / 1000);
  const rows: Omit<HotkeyView, "index" | "keys" | "state">[] = [
    { id: "h1", shortcut: "ctrl+shift+m", action: "text", value: tr ? "Merhaba, kısa bir hatırlatma: toplantı saat 14.00'te." : "Hi, a quick reminder: the meeting is at 2 pm.", shown: "", enabled: true, rich: false, secret: false, locked: false, dynamic: false, risk: "normal", uses: 42, lastUsed: now - 3600 },
    { id: "h2", shortcut: "ctrl+alt+t", action: "command", value: "gorev_yoneticisi", shown: tr ? "Görev Yöneticisi" : "Task Manager", enabled: true, rich: false, secret: false, locked: false, dynamic: false, risk: "normal", uses: 17, lastUsed: now - 86400 },
    { id: "h3", shortcut: "win+shift+e", action: "open_url", value: "https://example.com", shown: "", enabled: true, rich: false, secret: false, locked: false, dynamic: false, risk: "normal", uses: 9, lastUsed: now - 7200 },
    { id: "h4", shortcut: "ctrl+alt+n", action: "run_program", value: "C:\\Windows\\notepad.exe", shown: "", enabled: true, rich: false, secret: false, locked: false, dynamic: false, risk: "launch", uses: 5, lastUsed: now - 3 * 86400 },
    { id: "h5", shortcut: "ctrl+alt+d", action: "text", value: "{{tarih:d MMMM yyyy}}", shown: "", enabled: true, rich: false, secret: false, locked: false, dynamic: true, risk: "normal", uses: 23, lastUsed: now - 600 },
    { id: "h6", shortcut: "ctrl+shift+end", action: "command", value: "bilgisayari_kapat", shown: tr ? "Bilgisayarı Kapat" : "Shut Down", enabled: false, rich: false, secret: false, locked: false, dynamic: false, risk: "destructive", uses: 0, lastUsed: 0 },
    { id: "h7", shortcut: "ctrl+alt+v", action: "shortcut", value: "ctrl+shift+v", shown: "Ctrl + Shift + V", enabled: true, rich: false, secret: false, locked: false, dynamic: false, risk: "normal", uses: 31, lastUsed: now - 1800 },
  ];
  return rows.map((r, index) => ({
    ...r,
    index,
    keys: parts(r.shortcut, lang),
    shown: r.shown || r.value,
    state: paused ? "paused" : !r.enabled ? "disabled" : r.id === "h3" ? "fallback" : "ok",
  }));
}

function expansions(lang: Lang): ExpansionView[] {
  const tr = lang === "tr";
  const now = Math.floor(Date.now() / 1000);
  const rows: Omit<ExpansionView, "index" | "caseAdapt">[] = [
    { id: "@@", trigger: "@@", value: "ornek.kullanici@posta.com", shown: "", enabled: true, rich: false, secret: false, locked: false, caseAsked: false, immediate: true, dynamic: false, uses: 128, lastUsed: now - 300 },
    { id: ";imza", trigger: ";imza", value: tr ? "<b>Saygılarımla,</b><br>Deniz Kaya<br><i>Proje Ekibi</i>" : "<b>Kind regards,</b><br>Alex Morgan<br><i>Project Team</i>", shown: tr ? "Saygılarımla, Deniz Kaya Proje Ekibi" : "Kind regards, Alex Morgan Project Team", enabled: true, rich: true, secret: false, locked: false, caseAsked: false, immediate: false, dynamic: false, uses: 64, lastUsed: now - 5400 },
    { id: ";adres", trigger: ";adres", value: tr ? "Örnek Mah. Çınar Sok. No: 12, Çankaya / Ankara" : "12 Example Street, Springfield", shown: "", enabled: true, rich: false, secret: false, locked: false, caseAsked: false, immediate: false, dynamic: false, uses: 21, lastUsed: now - 2 * 86400 },
    { id: "tşk", trigger: tr ? "tşk" : "ty", value: tr ? "teşekkürler" : "thank you", shown: "", enabled: true, rich: false, secret: false, locked: false, caseAsked: true, immediate: false, dynamic: false, uses: 97, lastUsed: now - 900 },
    { id: ";top", trigger: ";top", value: tr ? "{{alan:Gün}} günü saat {{alan:Saat}} toplantısına katılımım: {{alan:Katılım=Evet|Hayır}}" : "My answer for the {{field:Day}} meeting at {{field:Time}}: {{field:Attending=Yes|No}}", shown: "", enabled: true, rich: false, secret: false, locked: false, caseAsked: false, immediate: false, dynamic: true, uses: 12, lastUsed: now - 4 * 86400 },
    { id: ";wifi", trigger: ";wifi", value: "", shown: "••••••••", enabled: true, rich: false, secret: true, locked: false, caseAsked: false, immediate: false, dynamic: false, uses: 8, lastUsed: now - 6 * 86400 },
    { id: ";tarih", trigger: ";tarih", value: tr ? "{{tarih:d MMMM yyyy dddd}}" : "{{date:dddd, MMMM d, yyyy}}", shown: "", enabled: true, rich: false, secret: false, locked: false, caseAsked: false, immediate: false, dynamic: true, uses: 45, lastUsed: now - 1200 },
    { id: ";eski", trigger: ";eski", value: tr ? "Eski bir not (kapalı)" : "An old note (off)", shown: "", enabled: false, rich: false, secret: false, locked: false, caseAsked: false, immediate: false, dynamic: false, uses: 2, lastUsed: now - 40 * 86400 },
  ];
  return rows.map((r, index) => ({ ...r, index, shown: r.shown || r.value, caseAdapt: r.caseAsked && !r.rich && !r.secret }));
}

const CATALOG = (lang: Lang) => {
  const tr = lang === "tr";
  const g = (id: string, trL: string, enL: string, glyph: string, cmds: [string, string, string][]) => ({
    id,
    label: tr ? trL : enL,
    glyph,
    commands: cmds.map(([cid, a, b]) => ({ id: cid, label: tr ? a : b, destructive: ["bilgisayari_kapat", "yeniden_basla", "oturumu_kapat", "cop_kutusunu_bosalt"].includes(cid) })),
  });
  return [
    g("power", "Sistem Gücü", "System Power", "power", [["bilgisayari_kapat", "Bilgisayarı Kapat", "Shut Down"], ["yeniden_basla", "Yeniden Başlat", "Restart"], ["uyku_modu", "Uyku Modu", "Sleep Mode"], ["ekrani_kilitle", "Ekranı Kilitle", "Lock Screen"]]),
    g("screen", "Ekran & Araçlar", "Screen & Tools", "camera", [["ekran_goruntusu", "Ekran Görüntüsü", "Screenshot"], ["ekran_alintisi", "Ekran Alıntısı Aracı", "Snipping Tool"], ["pano_gecmisi", "Pano Geçmişi", "Clipboard History"]]),
    g("apps", "Uygulamalar & Araçlar", "Apps & Tools", "apps", [["gorev_yoneticisi", "Görev Yöneticisi", "Task Manager"], ["calistir", "Çalıştır Diyalogu", "Run Dialog"], ["komut_istemi", "Komut İstemi", "Command Prompt"]]),
    g("media", "Medya", "Media", "music", [["oynat_duraklat", "Oynat / Duraklat", "Play / Pause"], ["sonraki_sarki", "Sonraki Şarkı", "Next Track"]]),
    g("volume", "Ses", "Volume", "volume", [["ses_ac", "Ses Aç", "Volume Up"], ["ses_kis", "Ses Kıs", "Volume Down"], ["sesi_kapat", "Sesi Kapat", "Mute Volume"]]),
    g("browsers", "Tarayıcılar", "Browsers", "globe", [["chrome", "Chrome", "Chrome"], ["firefox", "Firefox", "Firefox"], ["edge", "Edge", "Edge"]]),
  ];
};

export const UPDATE_SCENES = ["none", "offer", "downloading", "ready", "failed", "installing", "updated", "mandatory"] as const;
export type UpdateScene = (typeof UPDATE_SCENES)[number];

/** Made-up notes of three versions in the server's "version\nnote" block form (2.0.0 is the running one: left out). */
const NOTES = [
  "2.0.2",
  "- Hızlı Arama ilk açılışta daha hızlı.",
  "- Zengin metinde yapıştırılan tablolar korunuyor.",
  "",
  "2.0.1",
  "- Uzak masaüstü pencerelerinde çift genişletme engellendi.",
  "",
  "2.0.0",
  "- Yeni tasarım.",
].join("\n");

/** The update status of a scene; `busy` = a popup is open (what a downloaded update then waits for). */
export function updateState(scene: UpdateScene, busy: boolean): UpdateStatus {
  const u: UpdateStatus = {
    current: "2.0.0",
    offer: { version: "2.0.2", notes: NOTES, size: 6_291_456, mandatory: scene === "mandatory" },
    phase: { state: "idle" },
    done: 0,
    total: 0,
    waitingFor: "",
    updatedFrom: "",
    dev: false,
  };
  switch (scene) {
    case "none":
      u.offer = null;
      break;
    case "updated":
      u.offer = null;
      u.current = "2.0.2";
      u.updatedFrom = "2.0.0";
      break;
    case "downloading":
      u.phase = { state: "downloading" };
      u.done = 2_621_440;
      u.total = 6_291_456;
      u.waitingFor = busy ? "session" : "";
      break;
    case "ready":
      u.phase = { state: "ready" };
      u.done = u.total = 6_291_456;
      u.waitingFor = busy ? "session" : "window";
      break;
    case "failed":
      u.phase = { state: "failed", error: "checksum" };
      break;
    case "installing":
      u.phase = { state: "installing" };
      break;
  }
  return u;
}

const pick = <T extends string>(v: string | null, allowed: readonly T[], fallback: T): T => (v !== null && (allowed as readonly string[]).includes(v) ? (v as T) : fallback);

export function createMock(search: string): Backend {
  const q = new URLSearchParams(search);
  const lang: Lang = q.get("lang") === "en" ? "en" : "tr";
  const settings: SettingsView = {
    language: pick<LangPref>(q.get("lang"), ["auto", "tr", "en"], "tr"),
    theme: pick<ThemeMode>(q.get("theme"), ["system", "dark", "light"], "light"),
    accent: pick<Accent>(q.get("accent"), ["cyan", "blue", "teal", "indigo", "violet", "rose", "orange", "red", "green", "yellow"], "cyan"),
    design: pick<Design>(q.get("design"), ["neumorphic", "glass"], "neumorphic"),
    startMinimized: true,
    showNotifications: true,
    expandInRemote: false,
    excludedApps: ["keepass.exe", "mstsc.exe"],
    searchHotkey: "ctrl+shift+space",
    pauseHotkey: "ctrl+alt+p",
    undoBackspace: true,
    sort: q.get("sort") === "usage" ? "usage" : "manual",
    autoUpdateCheck: true,
    autoUpdateInstall: true,
    autostart: true,
  };
  let paused = q.get("paused") === "1";
  const empty = q.get("empty") === "1";
  let hk = empty ? [] : hotkeys(lang, paused);
  let ex = empty ? [] : expansions(lang);
  let rev = 1;

  const listeners = { state: [] as ((s: AppView) => void)[], notify: [] as ((t: Toast) => void)[], fired: [] as ((f: Fired) => void)[], capture: [] as ((c: CaptureEvent) => void)[] };
  const syncScene = q.get("sync") ?? "off";
  let sync: SyncView = {
    state: syncScene === "missing" ? "folder_missing" : syncScene === "off" ? "off" : "ok",
    folder: syncScene === "off" ? null : "C:\\Users\\Kullanici\\OneDrive",
    hotkeys: false,
    devices: syncScene === "off" || syncScene === "alone" ? [] : [{ name: "DIZUSTU", at: Date.now() - 12 * 60_000 }, { name: "OKUL-PC", at: Date.now() - 26 * 3600_000 }],
    tooNew: syncScene === "new",
  };
  const view = (): AppView => ({
    rev,
    version: "2.0.0",
    lang,
    settings: { ...settings, excludedApps: [...settings.excludedApps] },
    status: { paused, hook: q.get("hook") === "failed" ? "failed" : "ok", search: paused ? "paused" : "ok", pause: "ok" },
    hotkeys: hk,
    expansions: ex,
    notice: q.get("notice") === "1" ? { id: "n1", text: lang === "tr" ? "Yeni sürümde Hızlı Arama değişkenleri de gösteriyor." : "Quick Search now shows variables too.", url: "https://macik.com.tr", level: "info" } : null,
    secretsAvailable: true,
    dataDir: "C:\\Users\\Kullanici\\AppData\\Roaming\\FlexiKey",
    sync: { ...sync },
  });
  const changed = () => {
    rev++;
    const v = view();
    listeners.state.forEach((cb) => cb(v));
    return v;
  };

  const busy = q.get("busy") === "1";
  const updScene = q.get("offer") === "1" ? "offer" : pick<UpdateScene>(q.get("update"), UPDATE_SCENES, "none");
  let update: UpdateStatus = updateState(updScene, busy);
  const updListeners: ((u: UpdateStatus) => void)[] = [];
  const emitUpdate = () => updListeners.forEach((cb) => cb(structuredClone(update)));

  // a card presses a moment after the page drew (the keycap / trigger animation)
  const firedId = q.get("fired");
  if (firedId) {
    setTimeout(() => listeners.fired.forEach((cb) => cb({ kind: firedId.startsWith("h") ? "hotkey" : "expansion", id: firedId })), 900);
  }
  if (q.get("toast") === "1") {
    setTimeout(() => listeners.notify.forEach((cb) => cb({ seq: 1, kind: "success", key: "config_reloaded", arg: "", action: "", ms: 600000 })), 700);
  }

  /** Like the app's variables preview: today's date and time filled in, fields as [Name], the cursor mark dropped. */
  const fillPreview = (text: string) =>
    text
      .replace(/\{\{(tarih|date)[^}]*\}\}/g, lang === "tr" ? "21 Aralık 2026" : "December 21, 2026")
      .replace(/\{\{(saat|time)[^}]*\}\}/g, "14:05")
      .replace(/\{\{(pano|clipboard)\}\}/g, lang === "tr" ? "[pano]" : "[clipboard]")
      .replace(/\{\{(imleç|cursor)\}\}/g, "")
      .replace(/\{\{(alan|field):([^}=]+)[^}]*\}\}/g, "[$2]");

  const searchRows = (query: string): SearchRow[] =>
    ex
      .filter((e) => !query || (e.trigger + " " + e.shown).toLocaleLowerCase(lang).includes(query.toLocaleLowerCase(lang)))
      .map((e) => ({ trigger: e.trigger, line: e.dynamic && !e.secret ? fillPreview(e.shown) : e.shown, rich: e.rich, secret: e.secret, dynamic: e.dynamic, enabled: e.enabled, uses: e.uses }));

  const popup = (): PopupRequest | null => {
    switch (q.get("popup")) {
      case "search":
        return { kind: "search", target: 1 };
      case "fill":
        return {
          kind: "fill",
          req: {
            id: 1,
            title: ";top",
            fromSearch: false,
            fromHotkey: false,
            fields: lang === "tr"
              ? [
                  { key: "Gün", label: "Gün", choices: [], default: "Salı" },
                  { key: "Saat", label: "Saat", choices: [], default: "14.00" },
                  { key: "Katılım", label: "Katılım", choices: ["Evet", "Hayır"], default: "Evet" },
                ]
              : [
                  { key: "Day", label: "Day", choices: [], default: "Tuesday" },
                  { key: "Time", label: "Time", choices: [], default: "2 pm" },
                  { key: "Attending", label: "Attending", choices: ["Yes", "No"], default: "Yes" },
                ],
          },
        };
      case "confirm":
        return { kind: "confirm", id: 2, command: "bilgisayari_kapat", label: lang === "tr" ? "Bilgisayarı Kapat" : "Shut Down", fromSync: null };
      case "allow":
        return { kind: "confirm", id: 3, command: "C:\\Program Files\\Muhasebe\\muhasebe.exe", label: "Ctrl + Alt + M", fromSync: "ctrl+alt+m" };
      default:
        return null;
    }
  };
  const toast = (): Toast | null => {
    switch (q.get("toast")) {
      case "success":
        return { seq: 1, kind: "success", key: "notif_executed", arg: lang === "tr" ? "Görev Yöneticisi" : "Task Manager", action: "", ms: 600000 };
      case "update":
        return { seq: 2, kind: "info", key: "updated_to", arg: "2.0.1", action: "show", ms: 600000 };
      case "error":
        return { seq: 3, kind: "error", key: "launch_not_found", arg: "C:\\Araclar\\ornek.exe", action: "", ms: 600000 };
      default:
        return null;
    }
  };
  const menu = (): TrayMenuState => menuStateFrom(view(), q.get("visible") !== "0", update.offer?.version ?? null);

  let trash: { kind: string; items: (HotkeyView | ExpansionView)[] } | null = null;

  async function call(cmd: Command, args: Record<string, unknown> = {}): Promise<unknown> {
    await new Promise((r) => setTimeout(r, 20));
    const kind = args.kind as string;
    const list = () => (kind === "hotkey" ? hk : ex) as (HotkeyView | ExpansionView)[];
    switch (cmd) {
      case "get_state":
        return view();
      case "take_warnings":
        return [];
      case "set_setting": {
        const field = SNAKE[args.key as string];
        if (field) (settings as unknown as Record<string, unknown>)[field] = args.value;
        return changed();
      }
      case "set_autostart":
        settings.autostart = !!args.enabled;
        changed();
        return true;
      case "set_paused":
        paused = !!args.paused;
        hk = empty ? [] : hotkeys(lang, paused);
        changed();
        return null;
      case "save_hotkey":
      case "save_expansion":
        changed();
        return "x";
      case "delete_items": {
        const ids = args.ids as string[];
        const gone = list().filter((i) => ids.includes(i.id));
        trash = { kind, items: gone };
        if (kind === "hotkey") hk = hk.filter((i) => !ids.includes(i.id));
        else ex = ex.filter((i) => !ids.includes(i.id));
        changed();
        return { token: 1, count: gone.length };
      }
      case "undo_delete": {
        if (!trash) return 0;
        if (trash.kind === "hotkey") hk = [...hk, ...(trash.items as HotkeyView[])].sort((a, b) => a.index - b.index);
        else ex = [...ex, ...(trash.items as ExpansionView[])].sort((a, b) => a.index - b.index);
        const n = trash.items.length;
        trash = null;
        changed();
        return n;
      }
      case "set_enabled": {
        const ids = args.ids as string[];
        for (const i of list()) if (ids.includes(i.id)) i.enabled = !!args.enabled;
        changed();
        return ids.length;
      }
      case "move_item": {
        const l = list();
        const from = l.findIndex((i) => i.id === args.id);
        if (from < 0) throw "item_gone";
        const [it] = l.splice(from, 1);
        l.splice(args.to as number, 0, it);
        l.forEach((i, n) => (i.index = n));
        changed();
        return null;
      }
      case "item_value": {
        const it = list().find((i) => i.id === args.id);
        return it ? (it.secret ? "gizli-ornek-deger" : it.value) : "";
      }
      case "copy_item":
        return list().find((i) => i.id === args.id)?.secret ?? false;
      case "capture":
        if (args.on) {
          setTimeout(() => listeners.capture.forEach((cb) => cb({ modifiers: ["ctrl", "shift"] })), 500);
          setTimeout(() => listeners.capture.forEach((cb) => cb({ done: "ctrl+shift+j", keys: parts("ctrl+shift+j", lang) })), 1400);
        }
        return null;
      case "check_shortcut": {
        const s = String(args.shortcut ?? "");
        if (!s) return { ok: false };
        const purpose = args.purpose as string;
        const clash = purpose === "hotkey" && hk.some((h) => h.shortcut === s && h.id !== args.original && h.shortcut !== args.original);
        const mods = s.split("+").filter((p) => MODS.has(p));
        return { ok: true, canonical: s, keys: parts(s, lang), conflict: clash ? "hotkey" : "", ctrlAlt: mods.includes("ctrl") && mods.includes("alt"), noModifier: mods.length === 0 };
      }
      case "commands_catalog":
        return CATALOG(lang);
      case "open_programs":
        return [
          { exe: "notepad.exe", title: lang === "tr" ? "Adsız - Not Defteri" : "Untitled - Notepad" },
          { exe: "explorer.exe", title: lang === "tr" ? "Belgeler" : "Documents" },
          { exe: "code.exe", title: "notes.md - Visual Studio Code" },
        ];
      case "pick_path":
        return null;
      case "export_secret_count":
        return ex.filter((e) => e.secret).length;
      case "export_settings":
        return { file: "C:\\Users\\Kullanici\\Documents\\FlexiKey Ayarları.json", hotkeys: hk.length, expansions: ex.length };
      case "import_open":
        return {
          file: "C:\\Users\\Kullanici\\Documents\\FlexiKey Ayarları.json",
          has: { hotkeys: true, expansions: true, appearance: true, behavior: true, update: false },
          hotkeys: 3,
          expansions: 12,
          risky: 1,
          lines: [
            { risky: false, text: "Ctrl + Shift + M → " + (lang === "tr" ? "Metin" : "Text") },
            { risky: true, text: "Ctrl + Alt + R → C:\\Araclar\\yedekle.bat" },
            { risky: false, text: "Ctrl + Alt + T → " + (lang === "tr" ? "Görev Yöneticisi" : "Task Manager") },
          ],
          invalid: 0,
          foreignSecrets: 1,
          rejected: [],
          updateUrl: false,
        };
      case "import_apply":
        return { addedHotkeys: 3, addedExpansions: 12, replaced: !args.merge, settings: 4, skipped: 1 };
      case "list_backups": {
        const d = (h: number) => {
          const t = new Date(Date.now() - h * 3600_000);
          const p = (n: number) => String(n).padStart(2, "0");
          return `${t.getFullYear()}-${p(t.getMonth() + 1)}-${p(t.getDate())}T${p(t.getHours())}:${p(t.getMinutes())}:00`;
        };
        return [1, 26, 74].map((h, i) => ({ at: d(h), path: `C:\\backup\\${i}.json` }));
      }
      case "variables_preview": {
        const text = String(args.text ?? "");
        const has = /\{\{[^}]+\}\}/.test(text);
        return { has, preview: has ? fillPreview(text) : "" };
      }
      case "search_query":
        return searchRows(String(args.query ?? ""));
      case "popup_state":
        return popup();
      case "toast_state":
        return toast();
      case "get_update":
        return structuredClone(update);
      case "check_update_now":
        await new Promise((r) => setTimeout(r, 600));
        return update.offer ? `offer:${update.offer.version}` : "up_to_date";
      case "start_update":
        if (!update.offer) throw "no_offer";
        update = update.phase.state === "ready" && !busy ? { ...update, phase: { state: "installing" }, waitingFor: "" } : { ...update, phase: { state: "downloading" }, done: 0, total: update.offer.size ?? 0 };
        queueMicrotask(emitUpdate);
        return null;
      case "install_update_now":
        if (update.phase.state !== "ready") return false;
        update = { ...update, phase: { state: "installing" }, waitingFor: "" };
        queueMicrotask(emitUpdate);
        return true;
      case "cancel_update":
        if (update.phase.state !== "downloading") return false;
        update = { ...update, phase: { state: "idle" }, done: 0, total: 0, waitingFor: "" };
        queueMicrotask(emitUpdate);
        return true;
      case "decline_update":
        return !!update.offer;
      case "tray_menu_state":
        return menu();
      case "sync_suggestions":
        return q.get("onedrive") === "0" ? [] : ["C:\\Users\\Kullanici\\OneDrive"];
      case "sync_choose":
        sync = { ...sync, state: "ok", folder: String(args.path), devices: [{ name: "DIZUSTU", at: Date.now() - 12 * 60_000 }] };
        changed();
        return { added: 7, updated: 1, removed: 0, devices: 1 };
      case "sync_stop":
        sync = { ...sync, state: "off", folder: null, devices: [] };
        changed();
        return null;
      case "sync_hotkeys":
        sync = { ...sync, hotkeys: args.on === true };
        changed();
        return null;
      case "reset_settings":
        Object.assign(settings, {
          language: "auto", theme: "system", accent: "cyan", design: "neumorphic", sort: "manual", startMinimized: true,
          showNotifications: true, expandInRemote: false, undoBackspace: true, autoUpdateCheck: true, autoUpdateInstall: true,
        } satisfies Partial<SettingsView>);
        changed();
        return null;
      case "restore_backup":
      case "reset_usage":
      case "reload_settings":
        changed();
        return null;
      default:
        return null;
    }
  }

  const noop = async () => () => {};
  return {
    call,
    onState: async (cb) => {
      listeners.state.push(cb);
      return () => (listeners.state = listeners.state.filter((x) => x !== cb));
    },
    onUpdate: async (cb) => {
      updListeners.push(cb);
      return () => {};
    },
    onOpenUpdate: noop,
    onOpenSettings: noop,
    onNotify: async (cb) => {
      listeners.notify.push(cb);
      return () => {};
    },
    onFired: async (cb) => {
      listeners.fired.push(cb);
      return () => {};
    },
    onCapture: async (cb) => {
      listeners.capture.push(cb);
      return () => (listeners.capture = listeners.capture.filter((x) => x !== cb));
    },
    onPopup: noop,
    onToast: noop,
    onMenu: noop,
  };
}
