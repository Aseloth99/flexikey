/**
 * The contract between the Svelte UI and the Rust app (src-tauri/src/commands.rs and lib.rs). Every type here is the
 * JSON the app sends. Errors are dictionary keys (i18n.ts), thrown as the rejected value of the call.
 *
 * Commands:
 *   get_state()                                   -> AppView
 *   take_warnings()                               -> Warning[]   what the load of the settings found (once)
 *   set_setting({ key, value })                   -> AppView     one setting, saved at once; keys: language, theme,
 *                                                              accent, design, sort, start_minimized,
 *                                                              show_notifications, expand_in_remote_windows,
 *                                                              undo_backspace, auto_update_check, auto_update_install,
 *                                                              search_hotkey, pause_hotkey ("" = off), excluded_apps,
 *                                                              dismissed_notice; refused = "invalid_value"
 *   set_autostart({ enabled })                    -> boolean     "Açılışta Başlat" (HKCU Run value)
 *   reset_settings()                              -> the state, every setting as on the first day; the items, the
 *                                                              app's two shortcuts, the list of programs and start at login stay
 *   save_hotkey({ original, input })              -> string      the hotkey's id; original null = a new one.
 *                                                              Errors: shortcut_required, shortcut_invalid,
 *                                                              hotkey_exists, action_invalid, url_invalid,
 *                                                              command_invalid, send_keys_invalid, fill_all_fields,
 *                                                              item_gone, settings_busy, encryption_failed, save_failed
 *   save_expansion({ original, input })           -> string      the trigger. Errors: trigger_required, trigger_space,
 *                                                              trigger_exists, fill_all_fields, item_gone, …
 *   delete_items({ kind, ids })                   -> { token, count }   deleted at once; undo_delete brings them back
 *   undo_delete({ token })                        -> number      Errors: undo_expired, restore_conflict
 *   set_enabled({ kind, ids, enabled })           -> number
 *   move_item({ kind, id, to, expect })           -> null        Errors: list_changed, item_gone
 *   item_value({ kind, id })                      -> string      the full value for the editor (a secret too)
 *   copy_item({ kind, id })                       -> boolean     true = a secret (cleared from the clipboard in 30 s)
 *   set_paused({ paused })                        -> null
 *   capture({ on })                               -> null        record a shortcut: keys arrive as CAPTURE_EVENT
 *   check_shortcut({ shortcut, original, purpose }) -> ShortcutCheck   purpose: "hotkey" | "search" | "pause" | "send"
 *   commands_catalog()                            -> CommandGroup[]
 *   open_programs()                               -> { exe, title }[]
 *   pick_path({ what })                           -> string | null   "program" | "file" | "folder" | "exe"
 *   export_secret_count({ what })                 -> number
 *   export_settings({ what, includeSecrets })     -> { file, hotkeys, expansions } | null (cancelled)
 *   show_in_folder({ path })                      -> null
 *   import_open()                                 -> ImportPreview | null (cancelled). Errors: invalid_json,
 *                                                              invalid_file, path_not_found, read_failed
 *   import_apply({ what, merge })                 -> ImportReport
 *   list_backups()                                -> Backup[]
 *   restore_backup({ path })                      -> null
 *   sync_suggestions()                            -> string[]    folders worth offering (this PC's OneDrive)
 *   sync_choose({ path })                         -> SyncResult  begins to sync. Errors: sync_bad_folder, sync_write_failed, …
 *   sync_stop()                                   -> null
 *   sync_hotkeys({ on })                          -> null
 *   sync_open_folder()                            -> null
 *   reset_usage() / open_data_folder() / reload_settings()   -> null
 *   open_link({ url })                            -> boolean     only https links on macik.com.tr open
 *   popup_state()                                 -> PopupRequest | null
 *   popup_size({ width, height }) / popup_close() -> null        the popup window only
 *   popup_fill_done({ id, values })               -> null        values null = cancelled
 *   popup_confirm_done({ id, yes })               -> null
 *   variables_preview({ text })                   -> { has, preview }   the editor's variables line
 *   search_query({ query })                       -> SearchRow[]
 *   search_pick({ trigger })                      -> null
 *   toast_state()                                 -> Toast | null    the notice window only
 *   toast_hide() / toast_action({ action })       -> null
 *   window_minimize() / window_toggle_maximize() / window_hide() / window_start_drag() / quit_app()   -> null
 *   get_update()                                  -> UpdateStatus
 *   check_update_now()                            -> string      "up_to_date" | "offer:<version>" | "dev"
 *   start_update() / install_update_now() / cancel_update() / decline_update()
 *   tray_menu_state() / tray_menu_action({ id }) / tray_menu_size({ width, height }) / tray_menu_hide()
 * Events:
 *   "fk://state"   AppView, whenever it changed (only while the window is visible)
 *   "fk://update"  UpdateStatus, whenever it changed
 *   "fk://open-update" / "fk://open-settings"   the tray asked for Settings (> Updates)
 *   "fk://notify"  Toast for the window's own notice
 *   "fk://fired"   Fired: an item just worked (its keycap presses)
 *   "fk://capture" CaptureEvent while recording a shortcut
 *   "fk://popup"   to the popup window: a new request (read popup_state)
 *   "fk://toast"   to the notice window: a new notice (read toast_state)
 *   "fk://menu-state" / "fk://menu-shown"   TrayMenuState to the tray menu window
 */

export type ThemeMode = "system" | "dark" | "light";
export type LangPref = "auto" | "tr" | "en";
export type Design = "neumorphic" | "glass";
export type Accent = "cyan" | "blue" | "teal" | "indigo" | "violet" | "rose" | "orange" | "red" | "green" | "yellow";
export type ItemKind = "hotkey" | "expansion";
export type ActionType = "text" | "command" | "open_url" | "open_file" | "run_program" | "shortcut";
/** How Windows took a hotkey: ok (RegisterHotKey), fallback (the keyboard hook), taken (another program has it),
 * invalid, conflict (two items), off/paused/disabled. */
export type HotkeyState = "ok" | "fallback" | "taken" | "invalid" | "conflict" | "off" | "paused" | "disabled";
export type Risk = "normal" | "destructive" | "launch" | "custom" | "invalid";

export interface SettingsView {
  language: LangPref;
  theme: ThemeMode;
  accent: Accent;
  design: Design;
  startMinimized: boolean;
  showNotifications: boolean;
  expandInRemote: boolean;
  excludedApps: string[];
  searchHotkey: string;
  pauseHotkey: string;
  undoBackspace: boolean;
  sort: "manual" | "usage";
  autoUpdateCheck: boolean;
  autoUpdateInstall: boolean;
  autostart: boolean;
}

export interface StatusView {
  paused: boolean;
  /** The keyboard hook: "ok", "starting", "failed", "off". */
  hook: string;
  search: HotkeyState;
  pause: HotkeyState;
}

export interface HotkeyView {
  index: number;
  id: string;
  shortcut: string;
  /** "Ctrl", "Shift", "K": one keycap each. */
  keys: string[];
  action: ActionType;
  /** "" for a secret or a locked item (item_value reads it for the editor). */
  value: string;
  /** What the card shows: masked, plain text or the command's name. */
  shown: string;
  enabled: boolean;
  rich: boolean;
  secret: boolean;
  locked: boolean;
  dynamic: boolean;
  risk: Risk;
  state: HotkeyState;
  uses: number;
  /** unix seconds, 0 = never */
  lastUsed: number;
}

export interface ExpansionView {
  index: number;
  id: string;
  trigger: string;
  value: string;
  shown: string;
  enabled: boolean;
  rich: boolean;
  secret: boolean;
  locked: boolean;
  /** Case adaptation really works (asked, plain text, lowercase trigger). */
  caseAdapt: boolean;
  /** Case adaptation was asked for. */
  caseAsked: boolean;
  immediate: boolean;
  dynamic: boolean;
  uses: number;
  lastUsed: number;
}

export interface Notice {
  id: string;
  text: string;
  url: string;
  level: "info" | "warn";
}

export interface AppView {
  rev: number;
  version: string;
  /** The language the app uses now (auto resolved). */
  lang: "tr" | "en";
  settings: SettingsView;
  status: StatusView;
  hotkeys: HotkeyView[];
  expansions: ExpansionView[];
  notice: Notice | null;
  secretsAvailable: boolean;
  dataDir: string;
  sync: SyncView;
}

/** The same items on other PCs, through a shared folder. */
export interface SyncView {
  state: "off" | "ok" | "folder_missing" | "write_failed" | "save_failed";
  folder: string | null;
  hotkeys: boolean;
  /** The other PCs; `at` = when their items last changed (ms). */
  devices: { name: string; at: number }[];
  /** Another PC runs a newer FlexiKey, whose file this one cannot read. */
  tooNew: boolean;
}

/** What the first round brought. */
export interface SyncResult {
  added: number;
  updated: number;
  removed: number;
  devices: number;
}

export interface Warning {
  key: string;
  arg: string;
}

export interface HotkeyInput {
  shortcut: string;
  action: ActionType;
  value: string;
  rich: boolean;
  secret: boolean;
  dynamic: boolean;
  enabled: boolean;
}

export interface ExpansionInput {
  trigger: string;
  text: string;
  rich: boolean;
  secret: boolean;
  caseAdapt: boolean;
  immediate: boolean;
  /** null = on when the text has variables */
  dynamic: boolean | null;
  enabled: boolean;
}

export interface ShortcutCheck {
  ok: boolean;
  canonical?: string;
  keys?: string[];
  /** "" | "hotkey" | "search" | "pause": another item or app shortcut has these keys */
  conflict?: string;
  /** Ctrl+Alt is AltGr on many layouts (it may type a character instead). */
  ctrlAlt?: boolean;
  noModifier?: boolean;
}

export interface CommandInfo {
  id: string;
  label: string;
  destructive: boolean;
}

export interface CommandGroup {
  id: string;
  label: string;
  glyph: string;
  commands: CommandInfo[];
}

export interface Categories {
  hotkeys: boolean;
  expansions: boolean;
  appearance: boolean;
  behavior: boolean;
  update: boolean;
}

export interface ImportPreview {
  file: string;
  has: Categories;
  hotkeys: number;
  expansions: number;
  risky: number;
  lines: { risky: boolean; text: string }[];
  invalid: number;
  foreignSecrets: number;
  rejected: string[];
  updateUrl: boolean;
}

export interface ImportReport {
  addedHotkeys: number;
  addedExpansions: number;
  replaced: boolean;
  settings: number;
  skipped: number;
}

export interface Backup {
  /** local time, "2026-12-21T14:05:00" */
  at: string;
  path: string;
}

export interface FormField {
  key: string;
  label: string;
  /** Choices ("a|b|c"); empty = free text. */
  choices: string[];
  default: string;
}

export interface FillRequest {
  id: number;
  title: string;
  fields: FormField[];
  fromSearch: boolean;
  fromHotkey: boolean;
}

export type PopupRequest =
  | { kind: "fill"; req: FillRequest }
  | { kind: "confirm"; id: number; command: string; label: string; fromSync: string | null }
  | { kind: "search"; target: number };

export interface SearchRow {
  trigger: string;
  line: string;
  rich: boolean;
  secret: boolean;
  dynamic: boolean;
  enabled: boolean;
  uses: number;
}

export interface Toast {
  seq: number;
  kind: "info" | "success" | "warn" | "error";
  /** dictionary key */
  key: string;
  arg: string;
  /** "" | "update" | "show" | "undo" | "open_folder" */
  action: string;
  ms: number;
}

export interface Fired {
  kind: ItemKind;
  id: string;
}

/** While only modifiers are held: their names ("ctrl", "alt"); then the complete shortcut ("ctrl+shift+k") and its
 * keycaps. */
export type CaptureEvent = { modifiers: string[] } | { done: string; keys: string[] };

export interface TrayMenuState {
  windowVisible: boolean;
  paused: boolean;
  pauseKeys: string;
  searchKeys: string;
  offer: string | null;
  theme: ThemeMode;
  style: Design;
  lang: LangPref;
  accent: Accent;
}

export interface UpdateOffer {
  version: string;
  /** Plain text as the server wrote it; may hold several versions as "version\nnote" blocks (updates.ts splitNotes). */
  notes: string;
  /** Download size in bytes, null = not known. */
  size: number | null;
  /** The server wants it installed (it goes in by itself even with the switches off; never while a popup is open). */
  mandatory: boolean;
}

export type UpdatePhaseState = "idle" | "downloading" | "ready" | "installing" | "failed";

/** Everything about updates (app-kit's updatestate.rs `UpdateStatus`, the family's shape). */
export interface UpdateStatus {
  current: string;
  offer: UpdateOffer | null;
  /** `error` (only when failed) is a code: "checksum", "network: <detail>", "http: 503"... (updates.ts errorKey). */
  phase: { state: UpdatePhaseState; error?: string };
  done: number;
  total: number;
  /** What the install waits for: "session" (a form, a question or Quick Search is open), "window" (the automatic
   *  install waits for a quiet moment: window hidden, no typing for 2 minutes), "" (nothing). */
  waitingFor: "" | "session" | "window";
  updatedFrom: string;
  dev: boolean;
}
