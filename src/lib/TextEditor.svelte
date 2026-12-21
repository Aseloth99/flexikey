<script lang="ts">
  /**
   * The text of an expansion or a "Metin Yaz" hotkey: plain text, rich text (formatted; pasted HTML is cleaned by
   * richtext.ts) or a secret (one line, masked, saved encrypted). "Değişken Ekle" inserts {{…}} tokens in the UI's
   * language at the caret and selects a field's name so it can be typed over; the line under the text shows the
   * variables filled with today's values (fk-core renders them: variables_preview).
   */
  import { onMount, tick } from "svelte";
  import Icon from "./Icon.svelte";
  import Switch from "./Switch.svelte";
  import { tip } from "./tip.svelte";
  import { tr } from "./tr";
  import { store } from "./store.svelte";
  import { call } from "./backend";
  import { VAR_GROUPS, type VarItem } from "./vars";
  import { plainToHtml, sanitize } from "./richtext";

  export type Mode = "plain" | "rich" | "secret";

  let {
    initialValue,
    mode = $bindable(),
    fillVars = $bindable(),
    hasVars = $bindable(false),
    summary = $bindable(""),
    locked = false,
    bad = false,
    onedit,
  }: {
    /** The plain text, the HTML or the secret, as stored (`mode` says which). */
    initialValue: string;
    mode: Mode;
    fillVars: boolean;
    hasVars?: boolean;
    /** The first line of the text, for the live strip of the editor (masked for a secret). */
    summary?: string;
    locked?: boolean;
    bad?: boolean;
    onedit: () => void;
  } = $props();

  /** The plain text (plain mode) or the secret (secret mode). */
  let text = $state("");
  let reveal = $state(false);
  let varsOpen = $state(false);
  let varsBtn = $state<HTMLButtonElement>();

  /** The variables menu opens under its button, or above it when there is more room there (a short window), and
   * scrolls when even that is not enough; fixed, so the editor's scrolling panel never cuts it off. */
  function placeVars(menu: HTMLElement) {
    if (!varsBtn) return;
    const b = varsBtn.getBoundingClientRect();
    const MARGIN = 10;
    const below = window.innerHeight - b.bottom - MARGIN - 6;
    const above = b.top - MARGIN - 6;
    const h = menu.scrollHeight;
    menu.style.left = `${Math.max(MARGIN, Math.min(b.left, window.innerWidth - menu.offsetWidth - MARGIN))}px`;
    if (h <= below || below >= above) {
      menu.style.top = `${b.bottom + 6}px`;
      menu.style.maxHeight = `${below}px`;
    } else {
      menu.style.maxHeight = `${above}px`;
      menu.style.top = `${b.top - 6 - Math.min(h, above)}px`;
    }
  }
  let preview = $state("");
  let richRev = $state(0);
  let area = $state<HTMLTextAreaElement>();
  let rich = $state<HTMLDivElement>();

  const canSecret = $derived(store.app?.secretsAvailable ?? true);

  onMount(() => {
    if (mode === "rich") {
      if (rich) rich.innerHTML = sanitize(initialValue, document);
    } else text = initialValue;
  });

  /** What is saved: the HTML, the secret as typed (never trimmed), or the plain text trimmed. */
  export function value(): string {
    if (mode === "rich") return (rich?.innerHTML ?? "").trim();
    if (mode === "secret") return text;
    return text.trim();
  }
  /** The visible text (empty check, variables). */
  export function plain(): string {
    return mode === "rich" ? (rich?.innerText ?? "") : text;
  }
  export function snapshot(): string {
    return JSON.stringify([mode, fillVars, mode === "rich" ? (rich?.innerHTML ?? "") : text]);
  }

  // the variables line, a moment after typing stops
  let timer: ReturnType<typeof setTimeout> | null = null;
  $effect(() => {
    void richRev;
    const visible = mode === "rich" ? (rich?.innerText ?? "") : text;
    const first = visible.split(/\r?\n/).find((l) => l.trim()) ?? "";
    summary = mode === "secret" ? (text ? "••••••" : "") : first.length > 60 ? `${first.slice(0, 60)}…` : first;
    const t = mode === "secret" ? "" : visible;
    if (timer) clearTimeout(timer);
    if (!t.includes("{{")) {
      hasVars = false;
      preview = "";
      return;
    }
    timer = setTimeout(async () => {
      try {
        const r = await call<{ has: boolean; preview: string }>("variables_preview", { text: t });
        hasVars = r.has;
        preview = r.preview;
      } catch {
        hasVars = false;
        preview = "";
      }
    }, 220);
  });

  function setMode(next: Mode) {
    if (next === mode || (next === "secret" && !canSecret)) return;
    const current = plain();
    onedit();
    if (next === "rich") {
      mode = "rich";
      void tick().then(() => {
        if (rich) rich.innerHTML = plainToHtml(current);
        richRev++;
      });
      return;
    }
    text = next === "secret" ? current.replace(/\r?\n/g, " ") : current;
    mode = next;
    reveal = false;
  }

  // ---------------------------------------------------------------- variables

  let saved: { start: number; end: number } | Range | null = null;
  function rememberCaret() {
    if (mode === "plain" && area) saved = { start: area.selectionStart, end: area.selectionEnd };
    else if (mode === "rich") {
      const sel = window.getSelection();
      saved = sel && sel.rangeCount && rich?.contains(sel.anchorNode) ? sel.getRangeAt(0).cloneRange() : null;
    }
  }
  async function insertVar(v: VarItem) {
    varsOpen = false;
    const token = v.token(store.lang);
    const select = v.select(store.lang);
    if (mode === "plain" && area) {
      area.focus();
      const r = saved && !(saved instanceof Range) ? saved : { start: area.value.length, end: area.value.length };
      area.setSelectionRange(r.start, r.end);
      if (!document.execCommand("insertText", false, token)) {
        text = text.slice(0, r.start) + token + text.slice(r.end);
        await tick();
      }
      const at = select ? token.indexOf(select) : -1;
      if (at >= 0) area.setSelectionRange(r.start + at, r.start + at + select.length);
    } else if (mode === "rich" && rich) {
      rich.focus();
      const sel = window.getSelection();
      if (sel && saved instanceof Range) {
        sel.removeAllRanges();
        sel.addRange(saved);
      }
      document.execCommand("insertText", false, token);
      richRev++;
    }
    fillVars = true;
    onedit();
  }

  // ---------------------------------------------------------------- rich text

  let plainNext = false;
  function richKey(e: KeyboardEvent) {
    if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "v") plainNext = true;
  }
  function richPaste(e: ClipboardEvent) {
    const data = e.clipboardData;
    if (!data) return;
    e.preventDefault();
    const html = data.getData("text/html");
    if (html && !plainNext) document.execCommand("insertHTML", false, sanitize(html, document));
    else document.execCommand("insertText", false, data.getData("text/plain"));
    plainNext = false;
    richRev++;
    onedit();
  }
  function format(cmd: "bold" | "italic" | "underline" | "removeFormat") {
    rich?.focus();
    document.execCommand(cmd);
    richRev++;
    onedit();
  }
  async function pastePlain() {
    let clip = "";
    try {
      clip = await navigator.clipboard.readText();
    } catch {
      store.say("error", "clipboard_busy");
      return;
    }
    if (mode === "rich") {
      rich?.focus();
      document.execCommand("insertText", false, clip);
      richRev++;
    } else if (area) {
      area.focus();
      document.execCommand("insertText", false, clip);
    }
    onedit();
  }
  function keydown(e: KeyboardEvent) {
    if (e.key === "Escape" && varsOpen) {
      e.stopPropagation();
      varsOpen = false;
    }
  }
</script>

<svelte:window onkeydowncapture={keydown} />

<div class="te">
  <div class="kind">
    <div class="seg" role="radiogroup" aria-label={tr("textLabel")}>
      <button role="radio" aria-checked={mode === "plain"} class={{ on: mode === "plain" }} onclick={() => setMode("plain")}>{tr("kindPlain")}</button>
      <button role="radio" aria-checked={mode === "rich"} class={{ on: mode === "rich" }} onclick={() => setMode("rich")}>{tr("kindRich")}</button>
      <button
        role="radio"
        aria-checked={mode === "secret"}
        class={{ on: mode === "secret" }}
        disabled={!canSecret}
        {@attach tip(() => canSecret ? tr("kindSecretTip") : tr("secretsUnavailable"))}
        onclick={() => setMode("secret")}
      ><Icon name="lock" size={12} />&nbsp;{tr("kindSecret")}</button>
    </div>
  </div>

  {#if locked}
    <p class="hint tone-warn locked"><Icon name="lock" size={13} />{tr("lockedTip")}</p>
  {/if}

  {#if mode === "secret"}
    <div class="secret">
      <input
        class={["field mono", { bad }]}
        type={reveal ? "text" : "password"}
        spellcheck="false"
        autocomplete="off"
        placeholder={tr("secretPlaceholder")}
        bind:value={text}
        oninput={() => {
          text = text.replace(/\r?\n/g, " ");
          onedit();
        }}
      />
      <button class="icon-btn" aria-label={reveal ? tr("secretHide") : tr("secretShow")} {@attach tip(() => reveal ? tr("secretHide") : tr("secretShow"))} onclick={() => (reveal = !reveal)}>
        <Icon name={reveal ? "eyeOff" : "eye"} />
      </button>
    </div>
    <p class="hint">{tr("kindSecretTip")}</p>
  {:else}
    <div class="tools">
      {#if mode === "rich"}
        <button class="icon-btn sm" aria-label={tr("richBold")} {@attach tip(() => tr("richBold"))} onmousedown={(e) => e.preventDefault()} onclick={() => format("bold")}><Icon name="bold" size={15} /></button>
        <button class="icon-btn sm" aria-label={tr("richItalic")} {@attach tip(() => tr("richItalic"))} onmousedown={(e) => e.preventDefault()} onclick={() => format("italic")}><Icon name="italic" size={15} /></button>
        <button class="icon-btn sm" aria-label={tr("richUnderline")} {@attach tip(() => tr("richUnderline"))} onmousedown={(e) => e.preventDefault()} onclick={() => format("underline")}><Icon name="underline" size={15} /></button>
        <button class="icon-btn sm" aria-label={tr("richClear")} {@attach tip(() => tr("richClear"))} onmousedown={(e) => e.preventDefault()} onclick={() => format("removeFormat")}><Icon name="eraser" size={15} /></button>
        <span class="sep"></span>
      {/if}
      <div class="vars">
        <button class="btn sm" bind:this={varsBtn} aria-haspopup="menu" aria-expanded={varsOpen} onmousedown={rememberCaret} onclick={() => (varsOpen = !varsOpen)}>
          <Icon name="braces" size={14} />{tr("varInsert")}<Icon name="down" size={13} />
        </button>
        {#if varsOpen}
          <div class="ctx-backdrop" role="presentation" onmousedown={() => (varsOpen = false)}></div>
          <div class="ctx vars-menu" role="menu" {@attach placeVars}>
            {#each VAR_GROUPS as group, gi (gi)}
              {#if gi > 0}<hr />{/if}
              {#each group as v (v.label)}
                <button role="menuitem" onclick={() => insertVar(v)}>
                  <Icon name={v.icon} size={15} />
                  <span class="vlabel">{tr(v.label)}</span>
                  <code>{v.token(store.lang)}</code>
                </button>
              {/each}
            {/each}
          </div>
        {/if}
      </div>
      <span class="grow"></span>
      {#if mode === "rich"}
        <button class="btn sm" {@attach tip(() => tr("pastePlainTip"))} onclick={pastePlain}><Icon name="clipboard" size={14} />{tr("pastePlain")}</button>
      {/if}
    </div>
    {#if mode === "rich"}
      <div
        class={["field area rich", { bad }]}
        contenteditable="true"
        role="textbox"
        aria-multiline="true"
        aria-label={tr("textLabel")}
        tabindex="0"
        spellcheck="false"
        bind:this={rich}
        oninput={() => {
          richRev++;
          onedit();
        }}
        onkeydown={richKey}
        onpaste={richPaste}
      ></div>
    {:else}
      <textarea
        class={["field area", { bad }]}
        spellcheck="false"
        aria-label={tr("textLabel")}
        placeholder={tr("textPlaceholder")}
        bind:this={area}
        bind:value={text}
        oninput={onedit}
      ></textarea>
    {/if}
    {#if hasVars}
      <div class="varline">
        <Switch inline checked={fillVars} label={tr("optFillVars")} tipText={tr("optFillVarsTip")} onchange={(v) => (fillVars = v)} />
        {#if fillVars && preview}
          <p class="preview" {@attach tip(() => preview)}><b>{tr("varPreview")}:</b> {preview}</p>
        {/if}
      </div>
    {/if}
  {/if}
</div>

<style>
  .te {
    display: flex;
    flex-direction: column;
    gap: 10px;
    flex: 1 0 auto;
  }
  .kind {
    display: flex;
  }
  .seg button {
    display: inline-flex;
    align-items: center;
  }
  .locked {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .tools {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }
  .grow {
    flex: 1;
  }
  .icon-btn.sm {
    width: 30px;
    height: 30px;
    border-radius: 9px;
  }
  .sep {
    width: 1px;
    height: 20px;
    margin: 0 4px;
    background: color-mix(in srgb, var(--text) 14%, transparent);
  }
  .area {
    flex: 1 0 auto;
    min-height: 170px;
  }
  .rich {
    overflow-y: auto;
    max-height: 420px;
    cursor: text;
  }
  .secret {
    display: flex;
    gap: 8px;
    align-items: center;
  }
  .secret .field {
    flex: 1;
    height: 42px;
  }
  .vars {
    position: relative;
  }
  .vars-menu {
    min-width: 340px;
    overflow-y: auto;
    overscroll-behavior: contain;
  }
  .vars-menu .vlabel {
    flex: 1;
  }
  .vars-menu code {
    font-family: "Cascadia Mono", Consolas, monospace;
    font-size: 11px;
    color: var(--muted);
  }
  .ctx-backdrop {
    position: fixed;
    inset: 0;
    z-index: 55;
  }
  .varline {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px 18px;
  }
  .preview {
    flex: 1;
    min-width: 0;
    font-size: 12.5px;
    color: var(--muted);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .preview b {
    color: var(--text);
    font-weight: 600;
  }
</style>
