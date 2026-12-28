<script lang="ts">
  import { onMount } from "svelte";
  import "../app.css";
  import "../glass.css";
  import TitleBar from "#lib/TitleBar.svelte";
  import Dialog from "#lib/Dialog.svelte";
  import Icon from "#lib/Icon.svelte";
  import ItemList from "#lib/ItemList.svelte";
  import ExpansionEditor from "#lib/ExpansionEditor.svelte";
  import HotkeyEditor from "#lib/HotkeyEditor.svelte";
  import SettingsView from "#lib/SettingsView.svelte";
  import WindowToast from "#lib/WindowToast.svelte";
  import Tooltip from "#lib/Tooltip.svelte";
  import { store, SECTIONS, type Section } from "#lib/store.svelte.ts";
  import { update, type CheckResult } from "#lib/update.svelte.ts";
  import { tr } from "#lib/tr.ts";
  import { applyLook } from "#lib/prefs.ts";
  import { mouseBack, noBrowserMenu } from "#lib/pagekeys.ts";

  onMount(() => {
    noBrowserMenu();
    mouseBack();
    // Dev only (vite + mock, for screenshots): open a view / section straight from the URL.
    if (import.meta.env.DEV && !("__TAURI_INTERNALS__" in window)) {
      const q = new URLSearchParams(window.location.search);
      const view = q.get("view");
      if (view === "settings") store.view = "settings";
      if (view === "hotkeys") store.tab = "hotkeys";
      const sec = q.get("section");
      if (sec && (SECTIONS as readonly string[]).includes(sec)) store.section = sec as Section;
      const check = q.get("check");
      if (check === "upToDate" || check === "failed" || check === "dev") update.check = check as CheckResult;
      const edit = q.get("edit");
      // ?edit=hotkey (new) or ?edit=expansion:;imza (that item)
      if (edit) {
        const [k, ...id] = edit.split(":");
        setTimeout(() => store.edit(k === "hotkey" ? "hotkey" : "expansion", id.length ? id.join(":") : null), 300);
      }
    }
    void store.init();
    // The update on offer and how it is going; the tray's "Güncelle · vX" opens Settings > Updates.
    void update.start(() => {
      store.go("settings");
      store.section = "update";
    });
  });

  $effect(() => {
    applyLook(document.documentElement, store.theme, store.design, store.accent);
    document.documentElement.lang = store.lang;
  });

  /** The window fills the height of the screen (maximised or snapped to a side): square corners, no shadow margin. */
  let docked = $state(false);
  function measure() {
    docked = window.innerHeight >= window.screen.availHeight - 2;
  }
  onMount(measure);

  const app = $derived(store.app);
  const editorTitle = $derived(
    store.view === "expansion"
      ? tr(store.editing ? "expEditTitle" : "expNewTitle")
      : store.view === "hotkey"
        ? tr(store.editing ? "hkEditTitle" : "hkNewTitle")
        : tr("settings"),
  );
</script>

<svelte:window onresize={measure} />

<div class={["shell", "main-window", { docked }]}>
  {#if store.view === "main"}
    <TitleBar />
  {:else}
    <TitleBar title={editorTitle} onBack={() => store.go("main")} />
  {/if}
  <main>
    {#if !app || !store.settings}
      <div class="loading"><span class="spin"></span></div>
    {:else if store.view === "settings"}
      <SettingsView />
    {:else if store.view === "expansion"}
      {#key store.editing}
        <ExpansionEditor />
      {/key}
    {:else if store.view === "hotkey"}
      {#key store.editing}
        <HotkeyEditor />
      {/key}
    {:else}
      <ItemList />
    {/if}
  </main>
  {#if store.asked}
    <Dialog title={tr("draftTitle")} icon="edit" onClose={() => (store.asked = null)}>
      <p>{tr("draftText")}</p>
      {#snippet actions()}
        <button class="btn" onclick={() => (store.asked = null)}>{tr("draftStay")}</button>
        <button class="btn danger" onclick={() => store.leaveDraft(false)}>{tr("draftDrop")}</button>
        <button class="btn primary" onclick={() => store.leaveDraft(true)}><Icon name="check" size={15} />{tr("save")}</button>
      {/snippet}
    </Dialog>
  {/if}
  <WindowToast />
</div>
<Tooltip />

<style>
  /* A transparent window: the page draws the rounded corners and the shadow itself (Windows 10 has neither for a
     frameless window). The margin is where the window is resized, like the invisible border of a normal window. */
  :global(html),
  :global(body) {
    background: transparent !important;
  }
  .shell {
    position: relative;
    margin: var(--win-margin);
    height: calc(100vh - 2 * var(--win-margin));
    display: flex;
    flex-direction: column;
    overflow: hidden;
    background: var(--bg);
    border-radius: var(--win-radius);
    box-shadow:
      inset 0 0 0 1px color-mix(in srgb, var(--lo) 70%, transparent),
      var(--win-shadow);
  }
  main {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
    container: main / inline-size;
  }
  .loading {
    display: grid;
    place-items: center;
    height: 60%;
  }
  .spin {
    width: 22px;
    height: 22px;
    border-radius: 50%;
    border: 3px solid color-mix(in srgb, var(--accent) 25%, transparent);
    border-top-color: var(--accent);
    animation: spin 0.9s linear infinite;
  }
  @keyframes spin {
    to {
      transform: rotate(360deg);
    }
  }
</style>
