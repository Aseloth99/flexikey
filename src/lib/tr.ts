import { t, fill, isKey, type Key } from "./i18n";
import { store } from "./store.svelte";

/** Translate in the language shown now (reactive inside components). */
export const tr = (key: Key): string => t(store.lang, key);

/** Translate and fill placeholders: trf("deletedOne", { name }). */
export const trf = (key: Key, vars: Record<string, string | number>): string => fill(t(store.lang, key), vars);

/** A key the app sent (a notice, an error): translated when known, else shown as it came. `{arg}` is filled. */
export const tx = (keyOrText: string, arg = ""): string =>
  keyOrText && isKey(keyOrText) ? fill(t(store.lang, keyOrText), { arg }) : keyOrText;
