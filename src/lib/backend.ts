/**
 * The only door to the Rust app. Inside the app it is Tauri's `invoke` and the "fk://..." events; in the vite dev
 * server without Tauri (screenshots, layout work) a mock answers instead. The mock is imported dynamically behind
 * `import.meta.env.DEV`, so a production build does not contain it.
 */
import type { AppView, CaptureEvent, Fired, Toast, TrayMenuState, UpdateStatus } from "./api";

/** Every command the app offers (api.ts lists them with their arguments; tests check both sides agree). */
export const COMMANDS = [
  "get_state",
  "take_warnings",
  "set_setting",
  "set_autostart",
  "save_hotkey",
  "save_expansion",
  "delete_items",
  "undo_delete",
  "set_enabled",
  "move_item",
  "item_value",
  "copy_item",
  "set_paused",
  "capture",
  "check_shortcut",
  "commands_catalog",
  "open_programs",
  "pick_path",
  "export_secret_count",
  "export_settings",
  "show_in_folder",
  "import_open",
  "import_apply",
  "list_backups",
  "restore_backup",
  "sync_suggestions",
  "sync_choose",
  "sync_stop",
  "sync_hotkeys",
  "sync_open_folder",
  "reset_usage",
  "reset_settings",
  "open_data_folder",
  "open_link",
  "reload_settings",
  "popup_state",
  "popup_size",
  "popup_close",
  "popup_fill_done",
  "popup_confirm_done",
  "variables_preview",
  "search_query",
  "search_pick",
  "toast_state",
  "toast_hide",
  "toast_action",
  "window_minimize",
  "window_toggle_maximize",
  "window_hide",
  "window_start_drag",
  "quit_app",
  "get_update",
  "check_update_now",
  "start_update",
  "install_update_now",
  "cancel_update",
  "decline_update",
  "tray_menu_state",
  "tray_menu_action",
  "tray_menu_size",
  "tray_menu_hide",
] as const;
export type Command = (typeof COMMANDS)[number];

export const STATE_EVENT = "fk://state";
export const UPDATE_EVENT = "fk://update";
export const OPEN_UPDATE_EVENT = "fk://open-update";
export const OPEN_SETTINGS_EVENT = "fk://open-settings";
export const NOTIFY_EVENT = "fk://notify";
export const FIRED_EVENT = "fk://fired";
export const CAPTURE_EVENT = "fk://capture";
export const POPUP_EVENT = "fk://popup";
export const TOAST_EVENT = "fk://toast";
export const MENU_STATE_EVENT = "fk://menu-state";
export const MENU_SHOWN_EVENT = "fk://menu-shown";

type Off = () => void;

export interface Backend {
  call(cmd: Command, args?: Record<string, unknown>): Promise<unknown>;
  onState(cb: (s: AppView) => void): Promise<Off>;
  onUpdate(cb: (u: UpdateStatus) => void): Promise<Off>;
  onOpenUpdate(cb: () => void): Promise<Off>;
  onOpenSettings(cb: () => void): Promise<Off>;
  onNotify(cb: (t: Toast) => void): Promise<Off>;
  onFired(cb: (f: Fired) => void): Promise<Off>;
  onCapture(cb: (c: CaptureEvent) => void): Promise<Off>;
  /** The popup window: a new request is waiting (read popup_state). */
  onPopup(cb: () => void): Promise<Off>;
  /** The notice window: a new notice is waiting (read toast_state). */
  onToast(cb: () => void): Promise<Off>;
  /** The tray menu window: its state changed (`shown` false) or it is being shown (`shown` true). */
  onMenu(cb: (state: TrayMenuState, shown: boolean) => void): Promise<Off>;
}

const inTauri = (): boolean => typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

let chosen: Promise<Backend> | null = null;

function backend(): Promise<Backend> {
  if (chosen) return chosen;
  if (inTauri()) {
    chosen = (async () => {
      const { invoke } = await import("@tauri-apps/api/core");
      const { listen } = await import("@tauri-apps/api/event");
      const on =
        <T>(name: string) =>
        async (cb: (p: T) => void): Promise<Off> =>
          listen<T>(name, (e) => cb(e.payload));
      return {
        call: (cmd, args) => invoke(cmd, args ?? {}),
        onState: on<AppView>(STATE_EVENT),
        onUpdate: on<UpdateStatus>(UPDATE_EVENT),
        onOpenUpdate: async (cb) => listen(OPEN_UPDATE_EVENT, () => cb()),
        onOpenSettings: async (cb) => listen(OPEN_SETTINGS_EVENT, () => cb()),
        onNotify: on<Toast>(NOTIFY_EVENT),
        onFired: on<Fired>(FIRED_EVENT),
        onCapture: on<CaptureEvent>(CAPTURE_EVENT),
        onPopup: async (cb) => listen(POPUP_EVENT, () => cb()),
        onToast: async (cb) => listen(TOAST_EVENT, () => cb()),
        onMenu: async (cb) => {
          const offs = await Promise.all([
            listen<TrayMenuState>(MENU_STATE_EVENT, (e) => cb(e.payload, false)),
            listen<TrayMenuState>(MENU_SHOWN_EVENT, (e) => cb(e.payload, true)),
          ]);
          return () => offs.forEach((off) => off());
        },
      } satisfies Backend;
    })();
  } else if (import.meta.env.DEV) {
    chosen = import("./mock").then((m) => m.createMock(window.location.search));
  } else {
    chosen = Promise.reject(new Error("The FlexiKey UI runs inside the FlexiKey app only"));
  }
  return chosen;
}

/** Run a command of the app. */
export async function call<T = unknown>(cmd: Command, args?: Record<string, unknown>): Promise<T> {
  return (await (await backend()).call(cmd, args)) as T;
}

export const onState = async (cb: (s: AppView) => void): Promise<Off> => (await backend()).onState(cb);
export const onUpdate = async (cb: (u: UpdateStatus) => void): Promise<Off> => (await backend()).onUpdate(cb);
export const onOpenUpdate = async (cb: () => void): Promise<Off> => (await backend()).onOpenUpdate(cb);
export const onOpenSettings = async (cb: () => void): Promise<Off> => (await backend()).onOpenSettings(cb);
export const onNotify = async (cb: (t: Toast) => void): Promise<Off> => (await backend()).onNotify(cb);
export const onFired = async (cb: (f: Fired) => void): Promise<Off> => (await backend()).onFired(cb);
export const onCapture = async (cb: (c: CaptureEvent) => void): Promise<Off> => (await backend()).onCapture(cb);
export const onPopup = async (cb: () => void): Promise<Off> => (await backend()).onPopup(cb);
export const onToast = async (cb: () => void): Promise<Off> => (await backend()).onToast(cb);
export const onMenu = async (cb: (state: TrayMenuState, shown: boolean) => void): Promise<Off> => (await backend()).onMenu(cb);

/** The error key a failed command threw (the app throws dictionary keys as strings). */
export function errorKey(e: unknown): string {
  return typeof e === "string" ? e : e instanceof Error ? e.message : String(e);
}
