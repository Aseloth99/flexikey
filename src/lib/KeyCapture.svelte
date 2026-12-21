<script lang="ts">
  /**
   * Records a shortcut: click, then press the keys. While it records, the keyboard hook reports the keys here and they
   * reach no other program (so Ctrl+Alt+Del style combinations of other apps do not fire); the first complete shortcut
   * ends the recording (the hook switches itself off), Esc alone cancels. A recording never outlives the field: it
   * ends when the field loses focus, the page closes or the window hides, and after 30 s in the hook at the latest.
   */
  import { onDestroy } from "svelte";
  import Icon from "./Icon.svelte";
  import { tr } from "./tr";
  import { call, onCapture } from "./backend";
  import type { ShortcutCheck } from "./api";

  let {
    value = "",
    keys = [],
    purpose,
    original = null,
    placeholder = "",
    bad = false,
    onChange,
  }: {
    value?: string;
    keys?: string[];
    /** "hotkey" | "search" | "pause" | "send": what the conflict check compares with */
    purpose: "hotkey" | "search" | "pause" | "send";
    original?: string | null;
    placeholder?: string;
    bad?: boolean;
    onChange: (canonical: string, check: ShortcutCheck) => void;
  } = $props();

  let recording = $state(false);
  let live = $state<string[]>([]);
  let off: (() => void) | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let el = $state<HTMLButtonElement>();

  const NAMES: Record<string, string> = { ctrl: "Ctrl", alt: "Alt", shift: "Shift", win: "Win" };

  async function start() {
    if (recording) return;
    recording = true;
    live = [];
    off?.();
    off = await onCapture(async (c) => {
      if (!recording) return;
      if ("modifiers" in c) {
        live = c.modifiers.map((m) => NAMES[m] ?? m);
        return;
      }
      await stop();
      if (c.done === "esc") return;
      try {
        const check = await call<ShortcutCheck>("check_shortcut", { shortcut: c.done, original, purpose });
        if (check.ok && check.canonical) onChange(check.canonical, check);
      } catch {
        /* the field keeps its old keys */
      }
    });
    await call("capture", { on: true }).catch(() => {});
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => void stop(), 25_000);
  }

  async function stop() {
    if (timer) clearTimeout(timer);
    timer = null;
    off?.();
    off = null;
    if (!recording) return;
    recording = false;
    live = [];
    await call("capture", { on: false }).catch(() => {});
  }

  onDestroy(() => void stop());
</script>

<button
  type="button"
  class={["capture field", { recording, bad }]}
  bind:this={el}
  onclick={() => (recording ? stop() : start())}
  onblur={() => void stop()}
  aria-label={recording ? tr("shortcutRecording") : placeholder || tr("shortcutRecord")}
>
  {#if recording}
    <span class="rec" aria-hidden="true"></span>
    {#if live.length}
      <span class="keys">
        {#each live as k, i (i)}{#if i > 0}<span class="kc-plus">+</span>{/if}<kbd class="kc sm">{k}</kbd>{/each}
        <span class="kc-plus">+ …</span>
      </span>
    {:else}
      <span class="ph">{tr("shortcutRecording")}</span>
    {/if}
  {:else if value && keys.length}
    <span class="keys">
      {#each keys as k, i (i)}{#if i > 0}<span class="kc-plus">+</span>{/if}<kbd class="kc sm">{k}</kbd>{/each}
    </span>
    <span class="grow"></span>
    <span class="change"><Icon name="edit" size={13} />{tr("shortcutChange")}</span>
  {:else}
    <span class="ph"><Icon name="keyboard" size={15} />{placeholder || tr("shortcutRecord")}</span>
  {/if}
</button>

<style>
  .capture {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    height: 42px;
    text-align: left;
    cursor: pointer;
  }
  .capture.recording {
    box-shadow:
      var(--inset-sm),
      inset 0 0 0 2px color-mix(in srgb, var(--accent) 70%, transparent);
  }
  .ph {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    color: var(--muted);
  }
  .grow {
    flex: 1;
  }
  .change {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 12px;
    color: var(--muted);
  }
  .capture:hover .change {
    color: var(--accent-text);
  }
  .rec {
    width: 9px;
    height: 9px;
    border-radius: 50%;
    flex: none;
    background: var(--bad);
    animation: blink 1s ease-in-out infinite;
  }
  @keyframes blink {
    50% {
      opacity: 0.25;
    }
  }
</style>
