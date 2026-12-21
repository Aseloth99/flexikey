/**
 * Shortcut text for the UI: the same rules as the app's own (crates/fk-core/src/shortcut.rs `display_parts`), so a
 * keycap the page draws before the app has answered looks like the one it draws after. Stored form "ctrl+shift+k",
 * keycaps ["Ctrl", "Shift", "K"], text "Ctrl + Shift + K".
 */

const MODIFIERS: Record<string, string> = {
  ctrl: "ctrl",
  control: "ctrl",
  ctl: "ctrl",
  alt: "alt",
  option: "alt",
  opt: "alt",
  shift: "shift",
  win: "win",
  windows: "win",
  super: "win",
  meta: "win",
  cmd: "win",
  command: "win",
};
const ORDER = ["ctrl", "alt", "shift", "win"];
const MOD_LABEL: Record<string, string> = { ctrl: "Ctrl", alt: "Alt", shift: "Shift", win: "Win" };

const ALIASES: Record<string, string> = {
  scrolllock: "scroll lock",
  scroll_lock: "scroll lock",
  printscreen: "print screen",
  print_screen: "print screen",
  prtsc: "print screen",
  pageup: "page up",
  page_up: "page up",
  pgup: "page up",
  pagedown: "page down",
  page_down: "page down",
  pgdn: "page down",
  capslock: "caps lock",
  caps_lock: "caps lock",
  numlock: "num lock",
  num_lock: "num lock",
  return: "enter",
  escape: "esc",
  del: "delete",
  ins: "insert",
  spacebar: "space",
  back: "backspace",
  break: "pause",
  plus: "+",
  minus: "-",
  equal: "=",
  equals: "=",
  comma: ",",
  period: ".",
  slash: "/",
  backslash: "\\",
  semicolon: ";",
  quote: "'",
  bracketleft: "[",
  bracketright: "]",
  grave: "`",
};

const FIXED: Record<string, string> = {
  "scroll lock": "Scroll Lock",
  "print screen": "Print Screen",
  "page up": "Page Up",
  "page down": "Page Down",
  "caps lock": "Caps Lock",
  "num lock": "Num Lock",
  space: "Space",
  enter: "Enter",
  esc: "Esc",
  tab: "Tab",
  backspace: "Backspace",
  delete: "Delete",
  insert: "Insert",
  home: "Home",
  end: "End",
  pause: "Pause",
  up: "↑",
  down: "↓",
  left: "←",
  right: "→",
  apps: "Menu",
  menu: "Menu",
};

function keyName(part: string): string {
  const k = part.trim().toLowerCase();
  if (k in ALIASES) return ALIASES[k];
  const pad = /^numpad[ _]?(\d)$/.exec(k);
  return pad ? `numpad ${pad[1]}` : k;
}

function keyLabel(key: string): string {
  if (key in FIXED) return FIXED[key];
  if ([...key].length === 1) return key.toUpperCase();
  if (/^f\d+$/.test(key)) return key.toUpperCase();
  return key
    .split(" ")
    .map((w) => (w ? w[0].toUpperCase() + w.slice(1) : ""))
    .join(" ");
}

/** "ctrl+shift+k" → ["Ctrl", "Shift", "K"]; unreadable text comes back as one cap. */
export function keyParts(shortcut: string): string[] {
  let raw = shortcut.trim().toLowerCase();
  if (!raw) return [];
  if (raw === "+") raw = "plus";
  else if (raw.endsWith("++")) raw = raw.slice(0, -2) + "+plus";
  const mods = new Set<string>();
  let key: string | null = null;
  for (const part of raw.split("+").map((p) => p.trim()).filter(Boolean)) {
    const m = MODIFIERS[part];
    if (m) {
      mods.add(m);
      continue;
    }
    if (key !== null) return [shortcut.trim()];
    key = keyName(part);
  }
  const out = ORDER.filter((m) => mods.has(m)).map((m) => MOD_LABEL[m]);
  if (key !== null) out.push(keyLabel(key));
  return out;
}

/** "ctrl+shift+space" → "Ctrl + Shift + Space"; "" stays "". */
export function keysText(shortcut: string): string {
  return keyParts(shortcut).join(" + ");
}

/** Modifier names from the capture event ("ctrl") → their caps ("Ctrl"). */
export function modifierCaps(names: string[]): string[] {
  return ORDER.filter((m) => names.includes(m)).map((m) => MOD_LABEL[m]);
}
