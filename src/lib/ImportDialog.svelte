<script lang="ts">
  /**
   * "İçe Aktar", after the file was picked (import_open read and checked it): what is in it, what will be skipped,
   * every hotkey that runs something (marked "Riskli": import only files you trust), the parts to take, and whether
   * the new items are added to yours or take the place of your lists.
   */
  import { untrack } from "svelte";
  import Dialog from "./Dialog.svelte";
  import Checks from "./Checks.svelte";
  import Icon from "./Icon.svelte";
  import { tr, trf } from "./tr";
  import { store } from "./store.svelte";
  import { call, errorKey } from "./backend";
  import { baseName } from "./format";
  import type { Categories, ImportPreview, ImportReport } from "./api";

  let { preview, onClose }: { preview: ImportPreview; onClose: () => void } = $props();

  // starts as "everything the file has"; the dialog is made anew for every file
  let what = $state<Categories>(untrack(() => ({ ...preview.has })));
  let merge = $state(true);
  let busy = $state(false);
  const any = $derived((Object.keys(what) as (keyof Categories)[]).some((k) => what[k] && preview.has[k]));

  async function apply() {
    if (!any || busy) return;
    busy = true;
    try {
      const pick: Categories = { hotkeys: what.hotkeys && preview.has.hotkeys, expansions: what.expansions && preview.has.expansions, appearance: what.appearance && preview.has.appearance, behavior: what.behavior && preview.has.behavior, update: what.update && preview.has.update };
      const r = await call<ImportReport>("import_apply", { what: pick, merge });
      await store.refresh();
      onClose();
      let text = r.replaced ? tr("importDoneReplaced") : trf("importDone", { h: r.addedHotkeys, e: r.addedExpansions });
      if (r.skipped) text += " " + trf("importSkipped", { n: r.skipped });
      store.say("success", text);
    } catch (e) {
      store.say("error", errorKey(e));
    } finally {
      busy = false;
    }
  }
</script>

<Dialog title={tr("importDialogTitle")} icon="download" size="wide" {onClose}>
  <div class="file well">
    <Icon name="file" size={18} />
    <div>
      <b class="mono">{baseName(preview.file)}</b>
      <small class="muted">{trf("importSummary", { h: preview.hotkeys, e: preview.expansions })}</small>
    </div>
  </div>
  {#if preview.invalid}<p class="hint tone-warn"><Icon name="warning" size={13} /> {trf("importInvalid", { n: preview.invalid })}</p>{/if}
  {#if preview.foreignSecrets}<p class="hint tone-warn"><Icon name="lock" size={13} /> {trf("importForeign", { n: preview.foreignSecrets })}</p>{/if}
  {#if preview.rejected.length}<p class="hint tone-warn"><Icon name="warning" size={13} /> {trf("importRejected", { keys: preview.rejected.join(", ") })}</p>{/if}
  {#if preview.updateUrl}<p class="hint tone-warn"><Icon name="warning" size={13} /> {tr("importUpdateUrl")}</p>{/if}
  {#if preview.risky}
    <p class="hint tone-bad"><Icon name="shield" size={13} /> {trf("importRisky", { n: preview.risky })}</p>
    <ul class="lines well">
      {#each preview.lines as l, i (i)}
        <li class={{ risky: l.risky }}>{#if l.risky}<span class="badge warn">{tr("riskMark")}</span>{/if}<span class="mono">{l.text}</span></li>
      {/each}
    </ul>
  {/if}
  <p class="muted">{tr("chooseWhat")}</p>
  <Checks bind:value={what} has={preview.has} />
  <div class="modes" role="radiogroup">
    <button class={["mode", { on: merge }]} role="radio" aria-checked={merge} onclick={() => (merge = true)}>
      <b>{tr("importModeMerge")}</b><small>{tr("importModeMergeHint")}</small>
    </button>
    <button class={["mode", { on: !merge }]} role="radio" aria-checked={!merge} onclick={() => (merge = false)}>
      <b>{tr("importModeReplace")}</b><small>{tr("importModeReplaceHint")}</small>
    </button>
  </div>
  {#if !merge && store.app?.sync.state !== "off"}<p class="hint tone-warn"><Icon name="warning" size={13} /> {tr("replaceSynced")}</p>{/if}
  {#snippet actions()}
    <button class="btn" onclick={onClose}>{tr("cancel")}</button>
    <button class="btn primary" disabled={!any || busy} onclick={apply}>{tr("importApply")}</button>
  {/snippet}
</Dialog>

<style>
  .file {
    display: flex;
    align-items: center;
    gap: 12px;
  }
  .file :global(svg) {
    color: var(--accent-text);
    flex: none;
  }
  .file div {
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
  }
  .file b {
    overflow-wrap: anywhere;
  }
  .hint :global(svg) {
    vertical-align: -2px;
  }
  .lines {
    list-style: none;
    margin: 0;
    max-height: 150px;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 4px;
    font-size: 12px;
  }
  .lines li {
    display: flex;
    gap: 8px;
    align-items: center;
    min-width: 0;
  }
  .lines .mono {
    overflow-wrap: anywhere;
    font-size: 12px;
    font-weight: 500;
  }
  .modes {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 10px;
  }
  .mode {
    display: flex;
    flex-direction: column;
    gap: 3px;
    padding: 10px 12px;
    border-radius: 12px;
    box-shadow: var(--raised-sm);
    text-align: left;
  }
  .mode small {
    font-size: 11.5px;
    color: var(--muted);
    line-height: 1.35;
  }
  .mode.on {
    box-shadow:
      var(--inset-sm),
      inset 0 0 0 2px color-mix(in srgb, var(--accent) 60%, transparent);
  }
  .mode.on b {
    color: var(--accent-text);
  }
</style>
