<script lang="ts">
  /**
   * The hotkey editor's "Sistem Komutu": the built-in commands grouped as in 1.x (75 of them), a search over their
   * names and ids, and "Komut Satırı" for a command line of one's own. The ones that end the session or delete for
   * good (power, Recycle Bin) are marked: they ask before they run.
   */
  import { onMount } from "svelte";
  import Icon from "./Icon.svelte";
  import { tip } from "./tip.svelte";
  import { tr } from "./tr";
  import { call } from "./backend";
  import type { CommandGroup } from "./api";

  let { value = $bindable(""), bad = false, onedit }: { value: string; bad?: boolean; onedit: () => void } = $props();

  const GLYPH: Record<string, string> = {
    power: "power",
    camera: "camera",
    apps: "app",
    music: "music",
    volume: "volume",
    window: "window",
    globe: "globe",
    compass: "compass",
    folder: "folder",
    pencil: "edit",
  };

  let groups = $state<CommandGroup[]>([]);
  let query = $state("");
  let custom = $state(false);
  let line = $state("");

  onMount(async () => {
    try {
      groups = await call<CommandGroup[]>("commands_catalog");
    } catch {
      groups = [];
    }
    const known = groups.some((g) => g.commands.some((c) => c.id === value));
    if (value && !known) {
      custom = true;
      line = value;
    } else if (!value && groups[0]?.commands[0]) {
      value = groups[0].commands[0].id;
    }
  });

  const q = $derived(query.trim().toLocaleLowerCase());
  const shown = $derived(
    groups
      .map((g) => ({ ...g, commands: g.commands.filter((c) => !q || c.label.toLocaleLowerCase().includes(q) || c.id.includes(q) || g.label.toLocaleLowerCase().includes(q)) }))
      .filter((g) => g.commands.length),
  );
  const picked = $derived(groups.flatMap((g) => g.commands).find((c) => c.id === value));

  function pick(id: string) {
    custom = false;
    value = id;
    onedit();
  }
  function useCustom() {
    custom = true;
    value = line;
    onedit();
  }
</script>

<div class="picker">
  <div class="bar">
    <label class="search">
      <Icon name="search" size={15} />
      <input class="field" type="text" spellcheck="false" placeholder={tr("commandSearch")} bind:value={query} />
    </label>
    {#if picked && !custom}
      <span class="badge accent"><Icon name="check" size={12} />&nbsp;{picked.label}</span>
    {/if}
  </div>
  <div class={["groups well", { bad }]}>
    {#each shown as g (g.id)}
      <div class="group">
        <h4><Icon name={GLYPH[g.glyph] ?? "command"} size={14} />{g.label}</h4>
        <div class="cmds">
          {#each g.commands as c (c.id)}
            <button class={["cmd", { on: !custom && value === c.id }]} aria-pressed={!custom && value === c.id} onclick={() => pick(c.id)}>
              <span>{c.label}</span>
              {#if c.destructive}<span class="ask" {@attach tip(() => tr("commandAsks"))}><Icon name="shield" size={13} /></span>{/if}
            </button>
          {/each}
        </div>
      </div>
    {:else}
      <p class="hint none">{tr("commandNone")}</p>
    {/each}
    <div class="group">
      <h4><Icon name="terminal" size={14} />{tr("commandLineLabel")}</h4>
      <div class="custom">
        <button class={["cmd", { on: custom }]} aria-pressed={custom} onclick={useCustom}><span>{tr("customCommand")}</span></button>
        {#if custom}
          <input
            class="field mono"
            type="text"
            spellcheck="false"
            placeholder="cmd /c start https://…"
            bind:value={line}
            oninput={() => {
              value = line;
              onedit();
            }}
          />
        {/if}
      </div>
    </div>
  </div>
</div>

<style>
  .picker {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .bar {
    display: flex;
    align-items: center;
    gap: 12px;
    flex-wrap: wrap;
  }
  .search {
    position: relative;
    flex: 0 1 320px;
    display: flex;
    align-items: center;
  }
  .search :global(svg) {
    position: absolute;
    left: 12px;
    color: var(--muted);
    pointer-events: none;
  }
  .search .field {
    width: 100%;
    padding-left: 34px;
  }
  .groups {
    max-height: 340px;
    overflow-y: auto;
    padding: 12px 14px;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .groups.bad {
    box-shadow:
      var(--inset-sm),
      inset 0 0 0 1px var(--bad);
  }
  h4 {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 12px;
    font-weight: 700;
    color: var(--accent-text);
    margin-bottom: 8px;
  }
  .cmds {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(170px, 1fr));
    gap: 8px;
  }
  .cmd {
    display: flex;
    align-items: center;
    gap: 6px;
    min-height: 34px;
    padding: 0 10px;
    border-radius: 10px;
    box-shadow: var(--raised-sm);
    text-align: left;
    font-size: 12.5px;
    transition:
      box-shadow 0.15s,
      color 0.15s;
  }
  .cmd span:first-child {
    flex: 1;
    min-width: 0;
  }
  .cmd:hover {
    color: var(--accent-text);
  }
  .cmd.on {
    box-shadow:
      var(--inset-sm),
      inset 0 0 0 2px color-mix(in srgb, var(--accent) 60%, transparent);
    color: var(--accent-text);
    font-weight: 600;
  }
  .ask {
    display: grid;
    color: var(--warn-text);
  }
  .custom {
    display: flex;
    gap: 8px;
    align-items: center;
    flex-wrap: wrap;
  }
  .custom .field {
    flex: 1 1 280px;
  }
  .none {
    padding: 6px 0;
  }
</style>
