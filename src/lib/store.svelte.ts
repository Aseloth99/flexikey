/**
 * The UI's copy of the app's state. The app owns everything (settings file, engine, popups); the window shows the last
 * AppView it got and sends changes back. A changed setting shows at once and is saved at once (set_setting); until the
 * app has answered for it, the states that arrive meanwhile do not overwrite it (every other field follows the app).
 */
import type { AppView, ItemKind, SettingsView, Toast } from "./api";
import type { Lang } from "./i18n";
import { call, errorKey, onFired, onNotify, onOpenSettings, onState, type Command } from "./backend";
import { detectSystemLang, resolveAccent, resolveDesign, resolveLang, resolveTheme } from "./prefs";

export type View = "main" | "settings" | "expansion" | "hotkey";
export type Section = "general" | "typing" | "sync" | "backup" | "update" | "about";
export const SECTIONS: readonly Section[] = ["general", "typing", "sync", "backup", "update", "about"];
export type Tab = "expansions" | "hotkeys";

/** The setting keys of set_setting, by the field of SettingsView they change. */
export const SETTING_KEYS: Partial<Record<keyof SettingsView, string>> = {
  language: "language",
  theme: "theme",
  accent: "accent",
  design: "design",
  sort: "sort",
  startMinimized: "start_minimized",
  showNotifications: "show_notifications",
  expandInRemote: "expand_in_remote_windows",
  undoBackspace: "undo_backspace",
  autoUpdateCheck: "auto_update_check",
  autoUpdateInstall: "auto_update_install",
  searchHotkey: "search_hotkey",
  pauseHotkey: "pause_hotkey",
  excludedApps: "excluded_apps",
};

/** A notice at the bottom of the window. `undo` is a local action (the undo of a delete). */
export interface WindowToast {
  seq: number;
  kind: Toast["kind"];
  /** A dictionary key (filled with `arg`) or a ready sentence. */
  text: string;
  arg: string;
  /** "" | "update" | "show" | "undo" | "open_folder" */
  action: string;
  actionLabel: string;
  ms: number;
  run?: () => void;
}

/** How long a fired item's keycaps stay pressed. */
export const PRESS_MS = 650;

let toastSeq = 1;

class Store {
  app = $state<AppView | null>(null);
  /** The settings as shown (may be ahead of `app.settings` while a save is on its way). */
  settings = $state<SettingsView | null>(null);
  systemDark = $state(false);
  systemLang: Lang = detectSystemLang(typeof navigator !== "undefined" ? navigator.language : "");
  view = $state<View>("main");
  /** Saves what is open in the editor, as long as something there is not saved yet. */
  draft = $state.raw<(() => Promise<void>) | null>(null);
  /** The page to go to once the user has said what becomes of it. */
  asked = $state<View | null>(null);
  section = $state<Section>("general");
  tab = $state<Tab>("expansions");
  /** The list filter (Ctrl+F). */
  filter = $state("");
  /** What the editor opened: null = a new item; the id of the item otherwise. */
  editing = $state<string | null>(null);
  /** Ids of the items picked with Ctrl / Shift + click, per list. */
  selected = $state<string[]>([]);
  /** id -> when it fired (performance.now()): its keycaps press for PRESS_MS. */
  fired = $state<Record<string, number>>({});
  /** Ticks every 30 s: the "5 min ago" texts follow it. */
  now = $state(Date.now());
  toast = $state<WindowToast | null>(null);

  lang = $derived<Lang>(this.app?.lang ?? resolveLang(this.settings?.language ?? "auto", this.systemLang));
  theme = $derived<"dark" | "light">(resolveTheme(this.settings?.theme ?? "system", this.systemDark));
  design = $derived(resolveDesign(this.settings?.design));
  accent = $derived(resolveAccent(this.settings?.accent));

  /** Sent, the app has not answered yet. */
  #sending: Partial<SettingsView> = {};
  #toastTimer: ReturnType<typeof setTimeout> | null = null;

  async init(): Promise<void> {
    if (typeof window !== "undefined" && window.matchMedia) {
      const mq = window.matchMedia("(prefers-color-scheme: dark)");
      this.systemDark = mq.matches;
      mq.addEventListener("change", (e) => (this.systemDark = e.matches));
    }
    setInterval(() => (this.now = Date.now()), 30_000);
    await onState((s) => this.apply(s));
    await onNotify((t) => this.showToast(t));
    await onFired((f) => this.press(f.id));
    await onOpenSettings(() => {
      this.go("settings");
      this.section = "general";
    });
    try {
      this.apply(await call<AppView>("get_state"));
    } catch (e) {
      this.say("error", errorKey(e));
    }
  }

  apply(s: AppView): void {
    this.app = s;
    this.settings = { ...s.settings, ...this.#sending };
    // a picked item that is gone is no longer picked
    const ids = new Set([...s.hotkeys.map((h) => h.id), ...s.expansions.map((e) => e.id)]);
    if (this.selected.some((id) => !ids.has(id))) this.selected = this.selected.filter((id) => ids.has(id));
  }

  /** Change one setting: shown at once, saved at once. */
  async set<K extends keyof SettingsView>(field: K, value: SettingsView[K]): Promise<boolean> {
    if (!this.settings) return false;
    this.settings = { ...this.settings, [field]: value };
    this.#sending = { ...this.#sending, [field]: value };
    let ok = true;
    try {
      if (field === "autostart") {
        await call<boolean>("set_autostart", { enabled: value });
        this.apply(await call<AppView>("get_state"));
      } else {
        const key = SETTING_KEYS[field];
        if (!key) throw new Error("invalid_value");
        this.apply(await call<AppView>("set_setting", { key, value }));
      }
    } catch (e) {
      ok = false;
      this.say("error", errorKey(e));
    }
    if (this.#sending[field] === value) {
      const rest = { ...this.#sending };
      delete rest[field];
      this.#sending = rest;
    }
    if (this.app) this.apply(this.app);
    return ok;
  }

  /** Run a command; a failure becomes a notice. Returns undefined on failure. */
  async run<T>(cmd: Command, args?: Record<string, unknown>): Promise<T | undefined> {
    try {
      return await call<T>(cmd, args);
    } catch (e) {
      this.say("error", errorKey(e));
      return undefined;
    }
  }

  /** Another page, by whatever way (the arrow, the mouse's back button, Esc, the tray): never past an unsaved text. */
  go(view: View): void {
    if (this.draft && view !== this.view) this.asked = view;
    else this.view = view;
  }

  /** The answer. With an error in it the text stays open; the editor says what is wrong. */
  async leaveDraft(save: boolean): Promise<void> {
    const [to, draft] = [this.asked, this.draft];
    this.asked = null;
    if (!to) return;
    if (save && draft) {
      await draft();
      if (this.draft) return;
    }
    this.draft = null;
    this.view = to;
  }

  /** Reread the state (after a command that changed it while the window is visible: the event comes too). */
  async refresh(): Promise<void> {
    try {
      this.apply(await call<AppView>("get_state"));
    } catch {
      /* the next event brings it */
    }
  }

  // ---------------------------------------------------------------- notices

  /** A notice from the app (a dictionary key with its argument). */
  showToast(t: Toast): void {
    this.toast = { seq: toastSeq++, kind: t.kind, text: t.key, arg: t.arg, action: t.action, actionLabel: "", ms: t.ms || 4000 };
    this.#arm();
  }

  /** A notice of the window itself; `text` is a key or a ready sentence. */
  say(kind: Toast["kind"], text: string, extra: Partial<WindowToast> = {}): void {
    this.toast = { seq: toastSeq++, kind, text, arg: "", action: "", actionLabel: "", ms: kind === "error" ? 6000 : 3500, ...extra };
    this.#arm();
  }

  hideToast(): void {
    if (this.#toastTimer !== null) clearTimeout(this.#toastTimer);
    this.#toastTimer = null;
    this.toast = null;
  }

  /** Hovering a notice holds it; leaving it starts its time again. */
  holdToast(hold: boolean): void {
    if (hold) {
      if (this.#toastTimer !== null) clearTimeout(this.#toastTimer);
      this.#toastTimer = null;
    } else this.#arm();
  }

  #arm(): void {
    if (this.#toastTimer !== null) clearTimeout(this.#toastTimer);
    const seq = this.toast?.seq;
    this.#toastTimer = setTimeout(() => {
      if (this.toast?.seq === seq) this.toast = null;
    }, this.toast?.ms ?? 4000);
  }

  // ---------------------------------------------------------------- the keycaps

  press(id: string): void {
    const at = typeof performance !== "undefined" ? performance.now() : Date.now();
    this.fired = { ...this.fired, [id]: at };
    setTimeout(() => {
      if (this.fired[id] === at) {
        const rest = { ...this.fired };
        delete rest[id];
        this.fired = rest;
      }
    }, PRESS_MS);
  }

  // ---------------------------------------------------------------- views

  edit(kind: ItemKind, id: string | null): void {
    this.editing = id;
    this.view = kind;
  }

  /** Window commands answer with nothing. */
  async win(cmd: "window_minimize" | "window_toggle_maximize" | "window_hide" | "window_start_drag" | "quit_app"): Promise<void> {
    try {
      await call(cmd);
    } catch {
      /* the window commands are best effort */
    }
  }
}

export const store = new Store();
