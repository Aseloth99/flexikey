<script lang="ts">
  /**
   * The strips above the list: what loading the settings file found (read once, take_warnings), the keyboard that is
   * not listened to (with Yeniden Yükle), and the publisher's notice (dismissed for good with ×).
   */
  import { onMount } from "svelte";
  import Icon from "./Icon.svelte";
  import { store } from "./store.svelte";
  import { tr, tx } from "./tr";
  import { call } from "./backend";
  import type { Warning } from "./api";

  let warnings = $state<Warning[]>([]);
  onMount(async () => {
    try {
      warnings = await call<Warning[]>("take_warnings");
    } catch {
      warnings = [];
    }
  });

  const hookFailed = $derived(store.app?.status.hook === "failed" && !store.app?.status.paused);
  const notice = $derived(store.app?.notice ?? null);

  /** "invalid_records_warning" comes as "n|path"; the others carry their argument as it is. */
  function text(w: Warning): string {
    if (w.key === "invalid_records_warning") return tx(w.key, w.arg.split("|")[0] ?? "");
    return tx(w.key, w.arg);
  }
  async function reload() {
    await store.run("reload_settings");
    await store.refresh();
  }
  async function dismissNotice() {
    if (!notice) return;
    await store.run("set_setting", { key: "dismissed_notice", value: notice.id });
    await store.refresh();
  }
</script>

{#if hookFailed}
  <div class="banner bad" role="alert">
    <Icon name="warning" size={16} />
    <p>{tr("hookFailed")}</p>
    <button class="btn sm" onclick={reload}><Icon name="refresh" size={14} />{tr("menuReload")}</button>
  </div>
{/if}
{#each warnings as w, i (i)}
  <div class="banner" role="status">
    <Icon name="warning" size={16} />
    <p>{text(w)}</p>
    <button class="x" aria-label={tr("close")} onclick={() => (warnings = warnings.filter((_, j) => j !== i))}><Icon name="x" size={14} /></button>
  </div>
{/each}
{#if notice}
  <div class={["banner", { info: notice.level !== "warn" }]} role="status">
    <Icon name={notice.level === "warn" ? "warning" : "info"} size={16} />
    <p>{notice.text}</p>
    {#if notice.url}
      <button class="btn sm" onclick={() => call("open_link", { url: notice.url })}><Icon name="external" size={14} />{tr("open")}</button>
    {/if}
    <button class="x" aria-label={tr("close")} onclick={dismissNotice}><Icon name="x" size={14} /></button>
  </div>
{/if}

<style>
  .banner {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 10px 8px 14px;
    margin: 0 22px 10px;
    border-radius: 14px;
    color: var(--warn-text);
    background: color-mix(in srgb, var(--warn) 12%, var(--bg));
    box-shadow: var(--inset-sm);
  }
  .banner.bad {
    color: var(--bad-text);
    background: color-mix(in srgb, var(--bad) 10%, var(--bg));
  }
  .banner.info {
    color: var(--accent-text);
    background: color-mix(in srgb, var(--accent) 10%, var(--bg));
  }
  .banner :global(svg) {
    flex: none;
  }
  p {
    flex: 1;
    min-width: 0;
    font-size: 12.5px;
    line-height: 1.4;
    color: var(--text);
  }
  .x {
    width: 26px;
    height: 26px;
    border-radius: 8px;
    display: grid;
    place-items: center;
    flex: none;
    color: var(--muted);
    background: transparent;
  }
  .x:hover {
    color: var(--text);
    background: color-mix(in srgb, var(--text) 8%, transparent);
  }
</style>
