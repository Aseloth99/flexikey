<script lang="ts">
  /**
   * "Dışa Aktar": choose the parts, then (only when secret items are chosen) whether their values go into the file as
   * plain text, then the save dialog. The notice that follows can show the file in Explorer.
   */
  import Dialog from "./Dialog.svelte";
  import Checks from "./Checks.svelte";
  import Icon from "./Icon.svelte";
  import { tr, trf } from "./tr";
  import { store } from "./store.svelte";
  import { call, errorKey } from "./backend";
  import type { Categories } from "./api";

  let { onClose }: { onClose: () => void } = $props();

  let what = $state<Categories>({ hotkeys: true, expansions: true, appearance: true, behavior: true, update: true });
  let secrets = $state(0);
  let step = $state<"parts" | "secrets">("parts");
  let busy = $state(false);
  const any = $derived(Object.values(what).some(Boolean));

  async function next() {
    if (!any || busy) return;
    secrets = (await store.run<number>("export_secret_count", { what })) ?? 0;
    if (secrets > 0) step = "secrets";
    else await run(false);
  }
  async function run(includeSecrets: boolean) {
    busy = true;
    try {
      const r = await call<{ file: string; hotkeys: number; expansions: number } | null>("export_settings", { what, includeSecrets });
      if (r) {
        onClose();
        store.say("success", trf("exportDone", { h: r.hotkeys, e: r.expansions }), {
          action: "open_folder",
          actionLabel: tr("openFolder"),
          run: () => void store.run("show_in_folder", { path: r.file }),
        });
      }
    } catch (e) {
      store.say("error", errorKey(e));
    } finally {
      busy = false;
    }
  }
</script>

<Dialog title={tr("exportDialogTitle")} icon="upload" {onClose}>
  {#if step === "parts"}
    <p class="muted">{tr("chooseWhat")}</p>
    <Checks bind:value={what} />
  {:else}
    <p class="ask"><Icon name="lock" size={16} /><span>{trf("exportSecretAsk", { n: secrets })}</span></p>
    <p class="hint tone-warn">{tr("exportSecretWarn")}</p>
  {/if}
  {#snippet actions()}
    {#if step === "parts"}
      <button class="btn" onclick={onClose}>{tr("cancel")}</button>
      <button class="btn primary" disabled={!any || busy} onclick={next}>{tr("continue")}</button>
    {:else}
      <button class="btn" disabled={busy} onclick={() => run(true)}>{tr("exportSecretsWrite")}</button>
      <button class="btn primary" disabled={busy} onclick={() => run(false)}>{tr("exportSecretsSkip")}</button>
    {/if}
  {/snippet}
</Dialog>

<style>
  .ask {
    display: flex;
    gap: 10px;
    align-items: flex-start;
    line-height: 1.45;
  }
  .ask :global(svg) {
    flex: none;
    margin-top: 2px;
    color: var(--accent-text);
  }
</style>
