<script lang="ts">
  /**
   * The desktop notice (app-shell's toast.rs): a small card at the bottom right for what happened while the window
   * is not on screen ("Komut çalıştırıldı", "Program bulunamadı", an update that came in). It never takes the focus;
   * it goes by itself after its time, but not while the pointer is on it. Its button opens the update or the window.
   */
  import { onMount } from "svelte";
  import "../../app.css";
  import "../../glass.css";
  import Icon from "#lib/Icon.svelte";
  import { call, onToast } from "#lib/backend.ts";
  import type { AppView, Toast } from "#lib/api.ts";
  import { fill, isKey, t, type Lang } from "#lib/i18n.ts";
  import { applyLook, detectSystemLang, resolveAccent, resolveDesign, resolveTheme } from "#lib/prefs.ts";

  let toast = $state<Toast | null>(null);
  let lang = $state<Lang>(detectSystemLang(navigator.language));
  const systemDark = window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false;

  const ICON = { info: "info", success: "check", warn: "warning", error: "warning" } as const;
  const text = $derived(toast ? (isKey(toast.key) ? fill(t(lang, toast.key), { arg: toast.arg }) : toast.key) : "");
  const actionLabel = $derived(toast?.action === "update" ? t(lang, "update") : toast?.action === "show" ? t(lang, "showWindow") : "");

  let timer: ReturnType<typeof setTimeout> | null = null;
  let hovered = false;
  const close = () => call<null>("toast_hide").catch(() => {});
  function arm(ms: number) {
    if (timer !== null) clearTimeout(timer);
    timer = setTimeout(() => {
      if (hovered) arm(1500);
      else void close();
    }, ms);
  }
  async function load() {
    try {
      const app = await call<AppView>("get_state");
      lang = app.lang;
      applyLook(document.documentElement, resolveTheme(app.settings.theme, systemDark), resolveDesign(app.settings.design), resolveAccent(app.settings.accent));
      document.documentElement.lang = app.lang;
    } catch {
      /* the system's look */
    }
    toast = await call<Toast | null>("toast_state").catch(() => null);
    arm(toast?.ms || 5000);
  }
  async function act() {
    if (!toast?.action) return;
    await call<null>("toast_action", { action: toast.action }).catch(() => {});
  }

  onMount(() => {
    void load();
    const off = onToast(() => void load());
    return () => {
      if (timer !== null) clearTimeout(timer);
      void off.then((f) => f());
    };
  });
</script>

<svelte:window oncontextmenu={(e) => e.preventDefault()} />

{#if toast}
  <div
    class="shell toast tone-{toast.kind}"
    role="status"
    onmouseenter={() => (hovered = true)}
    onmouseleave={() => (hovered = false)}
  >
    <span class="strip" aria-hidden="true"></span>
    <span class="ico"><Icon name={ICON[toast.kind] ?? "info"} size={20} /></span>
    <div class="txt">
      <b>FlexiKey</b>
      <span class="msg">{text}</span>
      {#if actionLabel}
        <button class="btn sm primary" onclick={act}>
          <Icon name={toast.action === "update" ? "download" : "panel"} size={14} />
          {actionLabel}
        </button>
      {/if}
    </div>
    <button class="x" aria-label={t(lang, "close")} onclick={close}><Icon name="x" size={14} /></button>
  </div>
{/if}

<style>
  /* the window itself is transparent: only the card is painted */
  :global(html),
  :global(body) {
    background: transparent !important;
    overflow: hidden;
  }
  .toast {
    /* the tone is for the strip and the icon: `.tone-warn` alone would colour every word */
    color: var(--text);
    position: relative;
    margin: 10px;
    height: calc(100vh - 20px);
    display: flex;
    gap: 12px;
    align-items: flex-start;
    padding: 12px 12px 12px 16px;
    background: var(--bg);
    border-radius: 16px;
    box-shadow:
      0 0 0 1px color-mix(in srgb, var(--lo) 45%, transparent),
      0 6px 18px rgba(0, 0, 0, 0.26);
    overflow: hidden;
  }
  :global(:root[data-style="glass"]) .toast {
    background: var(--g-menu);
    box-shadow:
      var(--g-shell-edge),
      0 6px 18px rgba(0, 0, 0, 0.26);
  }
  .strip {
    position: absolute;
    left: 0;
    top: 0;
    bottom: 0;
    width: 4px;
    background: var(--accent);
  }
  .tone-success .strip {
    background: var(--ok);
  }
  .tone-warn .strip {
    background: var(--warn);
  }
  .tone-error .strip {
    background: var(--bad);
  }
  .ico {
    display: grid;
    flex: none;
    margin-top: 1px;
    color: var(--accent-text);
  }
  .tone-success .ico {
    color: var(--ok-text);
  }
  .tone-warn .ico {
    color: var(--warn-text);
  }
  .tone-error .ico {
    color: var(--bad-text);
  }
  .txt {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 3px;
  }
  .txt b {
    font-size: 13px;
  }
  .msg {
    font-size: 12.5px;
    line-height: 1.4;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .txt .btn {
    align-self: flex-start;
    margin-top: 4px;
  }
  .x {
    flex: none;
    display: grid;
    place-items: center;
    width: 24px;
    height: 24px;
    border-radius: 8px;
    background: transparent;
    color: var(--muted);
  }
  .x:hover {
    background: color-mix(in srgb, var(--text) 9%, transparent);
    color: var(--text);
  }
</style>
