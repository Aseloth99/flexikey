<script lang="ts">
  /**
   * A new or an existing hotkey: the keys (recorded by KeyCapture; conflicts and the AltGr trap are said at once), what
   * it does (six kinds, as 1.x), and the value of that kind. Ctrl+Enter saves from anywhere; Esc goes back; what is not
   * saved is asked about first (store.go).
   */
  import { onMount, tick } from "svelte";
  import Icon from "./Icon.svelte";
  import Switch from "./Switch.svelte";
  import KeyCapture from "./KeyCapture.svelte";
  import CommandPicker from "./CommandPicker.svelte";
  import TextEditor, { type Mode } from "./TextEditor.svelte";
  import { tr, trf, tx } from "./tr";
  import { store } from "./store.svelte";
  import { call, errorKey } from "./backend";
  import type { ActionType, HotkeyInput, HotkeyView, ShortcutCheck } from "./api";

  const original = store.editing;
  const item: HotkeyView | undefined = original ? store.app?.hotkeys.find((h) => h.id === original) : undefined;

  const ACTIONS: { id: ActionType; icon: string; title: "actionText" | "actionCommand" | "actionUrl" | "actionFile" | "actionProgram" | "actionShortcut"; desc: "actionTextDesc" | "actionCommandDesc" | "actionUrlDesc" | "actionFileDesc" | "actionProgramDesc" | "actionShortcutDesc" }[] = [
    { id: "text", icon: "text", title: "actionText", desc: "actionTextDesc" },
    { id: "command", icon: "command", title: "actionCommand", desc: "actionCommandDesc" },
    { id: "open_url", icon: "globe", title: "actionUrl", desc: "actionUrlDesc" },
    { id: "open_file", icon: "folder", title: "actionFile", desc: "actionFileDesc" },
    { id: "run_program", icon: "app", title: "actionProgram", desc: "actionProgramDesc" },
    { id: "shortcut", icon: "keyboard", title: "actionShortcut", desc: "actionShortcutDesc" },
  ];

  let shortcut = $state(item?.shortcut ?? "");
  let keys = $state<string[]>(item?.keys ?? []);
  let check = $state<ShortcutCheck | null>(null);
  let enabled = $state(item?.enabled ?? true);
  let action = $state<ActionType>(item?.action ?? "text");
  /** The value of each kind, kept while switching between them. */
  let values = $state<Record<ActionType, string>>({ text: "", command: "", open_url: "", open_file: "", run_program: "", shortcut: "" });
  let sendKeys = $state<string[]>([]);
  let mode = $state<Mode>(item?.secret ? "secret" : item?.rich ? "rich" : "plain");
  let fillVars = $state(item ? item.dynamic : true);
  let hasVars = $state(false);
  let textValue = $state<string | null>(null);
  let locked = $state(item?.locked ?? false);
  let saving = $state(false);
  let dirty = $state(false);
  let error = $state<{ where: "keys" | "value"; key: string } | null>(null);
  let editor = $state<TextEditor>();

  onMount(async () => {
    let v = item?.value ?? "";
    if (item && (item.secret || item.rich) && !item.locked) {
      try {
        v = await call<string>("item_value", { kind: "hotkey", id: item.id });
      } catch (e) {
        if (errorKey(e) === "secret_locked") locked = true;
      }
    }
    if (item) {
      values[item.action] = v;
      if (item.action === "shortcut" && v) {
        const c = await call<ShortcutCheck>("check_shortcut", { shortcut: v, original: null, purpose: "send" }).catch(() => null);
        sendKeys = c?.keys ?? [v];
      }
      if (item.shortcut) check = await call<ShortcutCheck>("check_shortcut", { shortcut: item.shortcut, original, purpose: "hotkey" }).catch(() => null);
    }
    textValue = item?.action === "text" ? v : "";
    await tick();
  });

  function edited() {
    dirty = true;
    error = null;
  }
  function setKeys(canonical: string, c: ShortcutCheck) {
    shortcut = canonical;
    keys = c.keys ?? [];
    check = c;
    edited();
  }
  function setSend(canonical: string, c: ShortcutCheck) {
    values.shortcut = canonical;
    sendKeys = c.keys ?? [];
    edited();
  }
  async function browse(what: "file" | "folder" | "program") {
    const path = await store.run<string | null>("pick_path", { what });
    if (!path) return;
    if (what === "program") values.run_program = path;
    else values.open_file = path;
    edited();
  }

  const conflict = $derived(
    check?.conflict === "hotkey" ? "conflictHotkey" : check?.conflict === "search" ? "conflictSearch" : check?.conflict === "pause" ? "conflictPause" : null,
  );

  async function save() {
    if (saving) return;
    error = null;
    if (!shortcut) return void (error = { where: "keys", key: "shortcut_required" });
    let value = values[action];
    if (action === "text") {
      if (!editor) return;
      if (!editor.plain().trim()) return void (error = { where: "value", key: "fill_all_fields" });
      value = editor.value();
    } else if (!value.trim()) {
      return void (error = { where: "value", key: action === "shortcut" ? "send_keys_invalid" : action === "command" ? "command_invalid" : "fill_all_fields" });
    }
    const input: HotkeyInput = {
      shortcut,
      action,
      value: action === "text" ? value : value.trim(),
      rich: action === "text" && mode === "rich",
      secret: action === "text" && mode === "secret",
      dynamic: action === "text" && mode !== "secret" && hasVars && fillVars,
      enabled,
    };
    saving = true;
    try {
      await call<string>("save_hotkey", { original, input });
      await store.refresh();
      store.say("success", trf(original ? "hotkeyUpdated" : "hotkeyAdded", { name: keys.join(" + ") }));
      store.draft = null;
      store.view = "main";
    } catch (e) {
      const key = errorKey(e);
      error = { where: key.startsWith("shortcut") || key === "hotkey_exists" ? "keys" : "value", key };
    } finally {
      saving = false;
    }
  }

  function keydown(e: KeyboardEvent) {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      e.preventDefault();
      void save();
    } else if (e.key === "Escape") {
      store.go("main");
    }
  }
  $effect(() => {
    store.draft = dirty ? save : null;
    return () => (store.draft = null);
  });
</script>

<svelte:window onkeydown={keydown} />

<div class="page">
  <section class="card">
    <div class="head">
      <h3 class="card-title"><Icon name="keyboard" size={15} />{tr("shortcutLabel")}</h3>
      <span class="grow"></span>
      <Switch inline checked={enabled} label={tr("optEnabled")} onchange={(v) => ((enabled = v), edited())} />
    </div>
    <div class="cap">
      <KeyCapture value={shortcut} {keys} purpose="hotkey" {original} bad={error?.where === "keys" || !!conflict} onChange={setKeys} />
    </div>
    {#if error?.where === "keys"}
      <p class="hint tone-bad" role="alert">{tx(error.key)}</p>
    {:else if conflict}
      <p class="hint tone-bad" role="alert"><Icon name="warning" size={13} /> {tr(conflict)}</p>
    {:else if check?.ctrlAlt}
      <p class="hint tone-warn"><Icon name="warning" size={13} /> {tr("altGrWarn")}</p>
    {:else if check?.noModifier}
      <p class="hint tone-warn"><Icon name="warning" size={13} /> {tr("noModifierWarn")}</p>
    {/if}
  </section>

  <section class="card grow-card">
    <h3 class="card-title"><Icon name="bolt" size={15} />{tr("actionLabel")}</h3>
    <div class="actions" role="radiogroup" aria-label={tr("actionLabel")}>
      {#each ACTIONS as a (a.id)}
        <button class={["act", { on: action === a.id }]} role="radio" aria-checked={action === a.id} onclick={() => ((action = a.id), edited())}>
          <span class="aico"><Icon name={a.icon} size={18} /></span>
          <span class="atext">
            <b>{tr(a.title)}</b>
            <small>{tr(a.desc)}</small>
          </span>
        </button>
      {/each}
    </div>

    <div class="value">
      <!-- kept while another kind is picked, so switching back does not lose the text -->
      <div class="textbox" hidden={action !== "text"}>
        {#if textValue !== null}
          <TextEditor bind:this={editor} bind:mode bind:fillVars bind:hasVars initialValue={textValue} {locked} bad={error?.where === "value"} onedit={edited} />
        {/if}
      </div>
      {#if action === "command"}
        <CommandPicker bind:value={values.command} bad={error?.where === "value"} onedit={edited} />
      {:else if action === "open_url"}
        <label class="lbl" for="hk-url">{tr("urlLabel")}</label>
        <input id="hk-url" class={["field wide", { bad: error?.where === "value" }]} type="url" spellcheck="false" placeholder={tr("urlPlaceholder")} bind:value={values.open_url} oninput={edited} />
      {:else if action === "open_file"}
        <label class="lbl" for="hk-file">{tr("fileLabel")}</label>
        <div class="pathrow">
          <input id="hk-file" class={["field mono wide", { bad: error?.where === "value" }]} type="text" spellcheck="false" placeholder={tr("filePlaceholder")} bind:value={values.open_file} oninput={edited} />
          <button class="btn" onclick={() => browse("file")}><Icon name="file" size={15} />{tr("pickFile")}</button>
          <button class="btn" onclick={() => browse("folder")}><Icon name="folder" size={15} />{tr("pickFolder")}</button>
        </div>
      {:else if action === "run_program"}
        <label class="lbl" for="hk-prog">{tr("programLabel")}</label>
        <div class="pathrow">
          <input id="hk-prog" class={["field mono wide", { bad: error?.where === "value" }]} type="text" spellcheck="false" placeholder={tr("programPlaceholder")} bind:value={values.run_program} oninput={edited} />
          <button class="btn" onclick={() => browse("program")}><Icon name="app" size={15} />{tr("browse")}</button>
        </div>
      {:else if action === "shortcut"}
        <span class="lbl">{tr("sendKeysLabel")}</span>
        <div class="cap">
          <KeyCapture value={values.shortcut} keys={sendKeys} purpose="send" bad={error?.where === "value"} onChange={setSend} />
        </div>
      {/if}
      {#if error?.where === "value"}
        <p class="hint tone-bad" role="alert">{tx(error.key)}</p>
      {/if}
    </div>
  </section>
</div>

<footer class="foot">
  <span class="hint">{tr("saveHint")}</span>
  <span class="grow"></span>
  <button class="btn" onclick={() => (store.view = "main")}>{tr("cancel")}</button>
  <button class="btn primary" disabled={saving} onclick={save}><Icon name="check" size={15} />{tr("save")}</button>
</footer>

<style>
  .page {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding: 6px 22px 16px;
    display: flex;
    flex-direction: column;
    gap: 18px;
  }
  .head {
    display: flex;
    align-items: center;
    gap: 10px;
    min-height: 32px;
  }
  .grow {
    flex: 1;
  }
  .grow-card {
    flex: 1 0 auto;
  }
  .cap {
    max-width: 440px;
  }
  .hint :global(svg) {
    vertical-align: -2px;
  }
  .actions {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 10px;
  }
  @container main (width < 820px) {
    .actions {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
  }
  .act {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 10px 12px;
    border-radius: 13px;
    box-shadow: var(--raised-sm);
    text-align: left;
    min-width: 0;
    transition:
      box-shadow 0.15s,
      color 0.15s;
  }
  .act:hover .aico {
    color: var(--accent-text);
  }
  .act.on {
    box-shadow:
      var(--inset-sm),
      inset 0 0 0 2px color-mix(in srgb, var(--accent) 60%, transparent);
  }
  .aico {
    width: 34px;
    height: 34px;
    border-radius: 10px;
    display: grid;
    place-items: center;
    flex: none;
    color: var(--muted);
    box-shadow: var(--inset-sm);
  }
  .act.on .aico {
    color: var(--on-accent);
    background: var(--accent-fill);
    box-shadow: none;
  }
  .atext {
    display: flex;
    flex-direction: column;
    gap: 1px;
    min-width: 0;
  }
  .atext b {
    font-size: 13px;
    font-weight: 650;
  }
  .atext small {
    font-size: 11.5px;
    color: var(--muted);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .value {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin-top: 6px;
    flex: 1 0 auto;
  }
  .textbox:not([hidden]) {
    display: flex;
    flex-direction: column;
    flex: 1 0 auto;
  }
  .lbl {
    font-size: 12px;
    font-weight: 700;
    color: var(--muted);
  }
  .wide {
    width: 100%;
  }
  .pathrow {
    display: flex;
    gap: 8px;
    align-items: center;
  }
  .pathrow .field {
    flex: 1;
  }
  .foot {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 12px 22px 16px;
    flex: none;
  }
</style>
