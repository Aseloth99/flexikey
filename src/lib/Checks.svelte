<script lang="ts">
  /** The parts of a settings file (export / import): a check box per part; a part that is not there is greyed. */
  import Icon from "./Icon.svelte";
  import { tr } from "./tr";
  import type { Categories } from "./api";
  import type { Key } from "./i18n";

  let { value = $bindable(), has = null }: { value: Categories; has?: Categories | null } = $props();

  const PARTS: { id: keyof Categories; key: Key; icon: string }[] = [
    { id: "expansions", key: "catExpansions", icon: "expand" },
    { id: "hotkeys", key: "catHotkeys", icon: "keyboard" },
    { id: "appearance", key: "catAppearance", icon: "palette" },
    { id: "behavior", key: "catBehavior", icon: "gear" },
    { id: "update", key: "catUpdate", icon: "update" },
  ];
</script>

<div class="checks">
  {#each PARTS as p (p.id)}
    {const off = $derived(has !== null && !has[p.id])}
    <button class={["cb", { on: value[p.id] && !off }]} role="checkbox" aria-checked={value[p.id] && !off} disabled={off} onclick={() => (value = { ...value, [p.id]: !value[p.id] })}>
      <span class="box">{#if value[p.id] && !off}<Icon name="check" size={13} />{/if}</span>
      <Icon name={p.icon} size={15} />
      <span>{tr(p.key)}</span>
    </button>
  {/each}
</div>

<style>
  .checks {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .cb {
    display: flex;
    align-items: center;
    gap: 10px;
    min-height: 34px;
    padding: 0 8px;
    border-radius: 10px;
    background: transparent;
    text-align: left;
  }
  .cb:hover:not(:disabled) {
    background: color-mix(in srgb, var(--text) 6%, transparent);
  }
  .cb:disabled {
    opacity: 0.45;
    cursor: default;
  }
  .cb > :global(svg) {
    color: var(--muted);
  }
  .box {
    width: 20px;
    height: 20px;
    border-radius: 6px;
    display: grid;
    place-items: center;
    flex: none;
    box-shadow: var(--inset-sm);
    color: var(--on-accent);
  }
  .cb.on .box {
    background: var(--accent-fill);
    box-shadow: none;
  }
</style>
