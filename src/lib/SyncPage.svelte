<script lang="ts">
  /** Settings → Eşitleme: the same items on the user's other PCs, through a folder all of them see (sync.rs). */
  import Icon from "./Icon.svelte";
  import Switch from "./Switch.svelte";
  import Dialog from "./Dialog.svelte";
  import type { Key } from "./i18n";
  import type { SyncResult } from "./api";
  import { store } from "./store.svelte";
  import { ago, baseName } from "./format";
  import { tr, trf } from "./tr";
  import { call, errorKey } from "./backend";

  const sync = $derived(store.app!.sync);
  const on = $derived(sync.state !== "off");
  const trouble = $derived.by((): Key | null => {
    if (sync.state === "folder_missing") return "syncFolderMissing";
    if (sync.state === "write_failed") return "sync_write_failed";
    if (sync.state === "save_failed") return "save_failed";
    return sync.tooNew ? "syncTooNew" : null;
  });

  let offered = $state.raw<string[]>([]);
  void call<string[]>("sync_suggestions").then(
    (list) => (offered = list),
    () => {},
  );

  let busy = $state(false);
  let stopAsk = $state(false);

  async function use(path: string | null | undefined) {
    if (!path || busy) return;
    busy = true;
    try {
      const r = await call<SyncResult>("sync_choose", { path });
      await store.refresh();
      const came = r.added + r.updated;
      store.say("success", came ? trf("syncStartedWith", { n: came }) : tr("syncStarted"));
    } catch (e) {
      store.say("error", errorKey(e));
    } finally {
      busy = false;
    }
  }
  async function pick() {
    await use(await store.run<string | null>("pick_path", { what: "folder" }));
  }
  async function stop() {
    stopAsk = false;
    await store.run("sync_stop");
    await store.refresh();
    store.say("success", tr("syncStopped"));
  }
  async function hotkeys(v: boolean) {
    await store.run("sync_hotkeys", { on: v });
    await store.refresh();
  }
</script>

<section class="card">
  <h3 class="card-title"><Icon name="refresh" size={15} />{tr("syncTitle")}</h3>
  <p class="hint">{tr("syncHint")}</p>
  {#if !on}
    <div class="choose">
      {#each offered as path (path)}
        <button class="btn primary" disabled={busy} onclick={() => use(path)}><Icon name="folder" size={15} />{trf("syncUse", { n: baseName(path) })}</button>
      {/each}
      <button class={["btn", { primary: !offered.length }]} disabled={busy} onclick={pick}><Icon name="folder" size={15} />{tr("syncPick")}</button>
    </div>
    <p class="hint">{tr("syncSame")}</p>
  {:else}
    <div class="line">
      <span class={["dot", trouble ? "tone-warn" : "tone-ok"]}><Icon name={trouble ? "warning" : "check"} size={16} /></span>
      <div class="what">
        <b>{trouble ? tr(trouble) : tr("syncOn")}</b>
        <small class="mono">{sync.folder}</small>
      </div>
      <button class="btn" onclick={() => store.run("sync_open_folder")}><Icon name="folder" size={15} />{tr("syncOpen")}</button>
      <button class="btn" onclick={() => (stopAsk = true)}><Icon name="x" size={15} />{tr("syncStop")}</button>
    </div>
    <ul class="pcs" aria-label={tr("syncOthers")}>
      {#each sync.devices as d, i (d.name + i)}
        <li><Icon name="monitor" size={15} /><b>{d.name}</b><span class="when">{trf("syncChanged", { t: ago(Math.floor(d.at / 1000), Date.now(), store.lang) })}</span></li>
      {:else}
        <li class="none"><Icon name="info" size={15} />{tr("syncAlone")}</li>
      {/each}
    </ul>
  {/if}
</section>
<section class="card">
  <h3 class="card-title"><Icon name="list" size={15} />{tr("syncWhat")}</h3>
  <Switch checked={sync.hotkeys} label={tr("syncHotkeys")} hint={tr("syncHotkeysHint")} onchange={hotkeys} />
  <p class="fact"><Icon name="lock" size={15} />{tr("syncSecret")}</p>
</section>

{#if stopAsk}
  <Dialog title={tr("syncStop")} icon="refresh" onClose={() => (stopAsk = false)}>
    <p>{tr("syncStopAsk")}</p>
    {#snippet actions()}
      <button class="btn" onclick={() => (stopAsk = false)}>{tr("cancel")}</button>
      <button class="btn primary" onclick={stop}>{tr("syncStop")}</button>
    {/snippet}
  </Dialog>
{/if}

<style>
  .card {
    gap: 2px;
  }
  .card-title {
    margin-bottom: 4px;
  }
  .card > :global(label.row) {
    padding: 8px 0;
  }
  .choose {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    padding: 12px 0 8px;
  }
  .line {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px 10px;
    padding: 12px 0 8px;
  }
  .dot {
    display: flex;
  }
  .what {
    flex: 1 1 220px;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .what small {
    color: var(--muted);
    font-size: 11.5px;
    overflow-wrap: anywhere;
  }
  .pcs {
    list-style: none;
    padding: 0;
    margin-top: 4px;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .pcs li {
    display: flex;
    align-items: center;
    gap: 10px;
    min-height: 38px;
    padding: 6px 12px;
    border-radius: 11px;
    box-shadow: var(--inset-sm);
  }
  .pcs li :global(svg),
  .fact :global(svg) {
    flex: none;
    color: var(--muted);
  }
  .pcs .none,
  .when {
    color: var(--muted);
    font-size: 12.5px;
  }
  .when {
    margin-left: auto;
  }
  .fact {
    display: flex;
    gap: 10px;
    padding: 8px 0 4px;
    color: var(--muted);
    font-size: 12.5px;
    line-height: 1.45;
  }
</style>
