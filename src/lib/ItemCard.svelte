<script lang="ts">
  /**
   * One expansion or hotkey on the main page. The trigger / keycaps "press" when the item fires (fk://fired), the
   * switch turns it on and off, the grip (My Order, no filter) drags it to another place. A double-click or Enter opens
   * the editor; the right button opens the menu (ItemList).
   */
  import Icon from "./Icon.svelte";
  import { splitTokens, tokenLabel } from "./vars";
  import { tip } from "./tip.svelte";
  import { tr, trf } from "./tr";
  import { store } from "./store.svelte";
  import { ago } from "./format";
  import type { ActionType, ExpansionView, HotkeyView, HotkeyState } from "./api";

  let {
    item,
    kind,
    picked = false,
    dragging = false,
    canDrag = false,
    onToggle,
    onGrip,
  }: {
    item: ExpansionView | HotkeyView;
    kind: "expansion" | "hotkey";
    picked?: boolean;
    dragging?: boolean;
    canDrag?: boolean;
    onToggle: () => void;
    onGrip: (e: PointerEvent) => void;
  } = $props();

  const ACTION_ICON: Record<ActionType, string> = {
    text: "text",
    command: "command",
    open_url: "globe",
    open_file: "folder",
    run_program: "app",
    shortcut: "keyboard",
  };
  const ACTION_KEY = {
    text: "actionText",
    command: "actionCommand",
    open_url: "actionUrl",
    open_file: "actionFile",
    run_program: "actionProgram",
    shortcut: "actionShortcut",
  } as const;
  const STATE: Partial<Record<HotkeyState, { key: "stateTaken" | "stateConflict" | "stateInvalid"; tip: "stateTakenTip" | "stateConflictTip" | "stateInvalidTip"; tone: string }>> = {
    taken: { key: "stateTaken", tip: "stateTakenTip", tone: "warn" },
    conflict: { key: "stateConflict", tip: "stateConflictTip", tone: "warn" },
    invalid: { key: "stateInvalid", tip: "stateInvalidTip", tone: "warn" },
  };

  const hk = $derived(kind === "hotkey" ? (item as HotkeyView) : null);
  const ex = $derived(kind === "expansion" ? (item as ExpansionView) : null);
  const fired = $derived(store.fired[item.id]);
  const state = $derived(hk ? STATE[hk.state] : undefined);
  const name = $derived(ex ? ex.trigger : (hk?.keys.join(" + ") ?? ""));
  const usesText = $derived(item.uses ? trf("usesCount", { n: item.uses }) : "");
  const usesTip = $derived(item.uses ? trf("usesTip", { n: item.uses, ago: ago(item.lastUsed, store.now, store.lang) }) : tr("neverUsed"));
</script>

<div
  class={["card item", { off: !item.enabled, picked, dragging }]}
  data-id={item.id}
  role="option"
  tabindex="0"
  aria-label={name}
  aria-selected={picked}
>
  <div class="top">
    {#if ex}
      {#key fired}
        <span class={["trig", { pressed: fired !== undefined }]}>{ex.trigger}</span>
      {/key}
    {:else if hk}
      {#key fired}
        <span class="keys">
          {#each hk.keys as k, i (i)}
            {#if i > 0}<span class="kc-plus">+</span>{/if}
            <kbd class={["kc", { pressed: fired !== undefined }]} style:animation-delay="{i * 40}ms">{k}</kbd>
          {/each}
        </span>
      {/key}
    {/if}
    <span class="grow"></span>
    <button
      class={["switch", { on: item.enabled }]}
      role="switch"
      aria-checked={item.enabled}
      aria-label={item.enabled ? tr("disable") : tr("enable")}
      {@attach tip(() => item.enabled ? tr("disable") : tr("enable"))}
      onclick={(e) => {
        e.stopPropagation();
        onToggle();
      }}
      ondblclick={(e) => e.stopPropagation()}
    ><i></i></button>
  </div>

  {#if hk}
    <div class="action">
      <Icon name={ACTION_ICON[hk.action] ?? "text"} size={14} />
      <span>{tr(ACTION_KEY[hk.action] ?? "actionText")}</span>
      {#if hk.risk === "destructive"}<span class="badge warn">{tr("badgeConfirm")}</span>{/if}
    </div>
  {/if}

  {#if item.locked}
    <p class="value locked" {@attach tip(() => tr("lockedTip"))}><Icon name="lock" size={13} /> {tr("lockedValue")}</p>
  {:else}
    <!-- one line: the value keeps its own line breaks (pre-line) -->
    <p class={["value", { masked: item.secret, mono: hk?.action === "open_file" || hk?.action === "run_program" }]}>{#if item.dynamic && !item.secret}{#each splitTokens(item.shown) as part, i (i)}{#if part.token}<span class="tok" {@attach tip(() => `{{${part.text}}}`)}>{tokenLabel(part.text)}</span>{:else}{part.text}{/if}{/each}{:else}{item.shown}{/if}</p>
  {/if}

  <div class="foot">
    {#if canDrag}
      <button class="grip" aria-label={tr("dragTip")} {@attach tip(() => tr("dragTip"))} onpointerdown={onGrip} onclick={(e) => e.stopPropagation()}>
        <Icon name="grip" size={15} />
      </button>
    {/if}
    <span class="chips">
      {#if item.secret}<span class="badge"><Icon name="lock" size={11} />&nbsp;{tr("badgeSecret")}</span>{/if}
      {#if item.rich}<span class="badge">{tr("badgeRich")}</span>{/if}
      {#if item.dynamic}<span class="badge accent" {@attach tip(() => tr("badgeVarsTip"))}>{"{ }"}&nbsp;{tr("badgeVars")}</span>{/if}
      {#if ex?.immediate}<span class="badge" {@attach tip(() => tr("badgeImmediateTip"))}><Icon name="bolt" size={11} />&nbsp;{tr("badgeImmediate")}</span>{/if}
      {#if ex?.caseAdapt}<span class="badge" {@attach tip(() => tr("badgeCaseTip"))}>{tr("badgeCase")}</span>{/if}
      {#if state}<span class="badge {state.tone}" {@attach tip(() => tr(state.tip))}>{tr(state.key)}</span>{/if}
    </span>
    <span class="grow"></span>
    <span class="uses" {@attach tip(() => usesTip)}>{#if usesText}<Icon name="sparkle" size={12} />{usesText}{/if}</span>
  </div>
</div>

<style>
  .item {
    gap: 8px;
    padding: 14px 14px 10px 16px;
    cursor: default;
    outline: none;
    transition:
      box-shadow 0.15s,
      opacity 0.15s,
      transform 0.15s;
    position: relative;
  }
  .item:focus-visible {
    box-shadow:
      var(--raised),
      0 0 0 2px color-mix(in srgb, var(--accent-text) 70%, transparent);
  }
  .item.picked {
    box-shadow:
      var(--raised),
      inset 0 0 0 2px color-mix(in srgb, var(--accent) 60%, transparent);
  }
  .item.dragging {
    transform: scale(1.02);
    z-index: 5;
    box-shadow:
      var(--raised),
      0 18px 36px -14px rgba(0, 0, 0, 0.45);
  }
  .item.off .top > :not(.switch),
  .item.off .value,
  .item.off .action {
    opacity: 0.5;
  }
  .top {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .grow {
    flex: 1;
  }
  .action {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 12px;
    font-weight: 600;
    color: var(--muted);
  }
  .value {
    font-size: 13px;
    line-height: 1.45;
    color: var(--text);
    display: -webkit-box;
    -webkit-line-clamp: 3;
    line-clamp: 3;
    -webkit-box-orient: vertical;
    overflow: hidden;
    white-space: pre-line;
    word-break: break-word;
    min-height: 1.45em;
  }
  .value.masked {
    letter-spacing: 0.18em;
    color: var(--muted);
  }
  .value.locked {
    display: flex;
    align-items: center;
    gap: 6px;
    color: var(--warn-text);
    font-size: 12px;
  }
  .foot {
    display: flex;
    align-items: center;
    gap: 6px;
    min-height: 24px;
    margin-top: 2px;
  }
  .chips {
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
    min-width: 0;
  }
  .badge :global(svg) {
    flex: none;
  }
  .grip {
    width: 24px;
    height: 24px;
    border-radius: 7px;
    display: grid;
    place-items: center;
    color: var(--muted);
    background: transparent;
    cursor: grab;
    touch-action: none;
    margin-left: -6px;
  }
  .grip:hover {
    color: var(--text);
    background: color-mix(in srgb, var(--text) 7%, transparent);
  }
  .item.dragging .grip {
    cursor: grabbing;
  }
  .uses {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 11.5px;
    font-weight: 600;
    color: var(--muted);
    white-space: nowrap;
  }
  .uses :global(svg) {
    color: var(--accent-text);
  }
</style>
