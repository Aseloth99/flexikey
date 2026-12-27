<script lang="ts">
  /**
   * The popup window (src-tauri/src/popup.rs): Quick Search, the form of an expansion with {{fields}}, or the question
   * before a command that ends the session or deletes for good. A transparent window: the card draws its own shadow
   * inside a PAD frame, and its measured size goes to the app (popup_size), which centres the window under the pointer.
   * Enter answers, Esc cancels (a cancelled form brings the typed abbreviation back; a question is answered "No").
   */
  import { onMount, tick } from "svelte";
  import "../../app.css";
  import "../../glass.css";
  import Icon from "#lib/Icon.svelte";
  import { call, onPopup } from "#lib/backend.ts";
  import type { AppView, PopupRequest, SearchRow } from "#lib/api.ts";
  import { fill, t, type Key, type Lang } from "#lib/i18n.ts";
  import { applyLook, detectSystemLang, resolveAccent, resolveDesign, resolveTheme } from "#lib/prefs.ts";
  import { noBrowserMenu } from "#lib/pagekeys.ts";

  const PAD = 14;

  let req = $state<PopupRequest | null>(null);
  let lang = $state<Lang>(detectSystemLang(navigator.language));
  let card = $state<HTMLElement>();
  let systemDark = window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false;
  const tr = (k: Key) => t(lang, k);
  const trf = (k: Key, v: Record<string, string | number>) => fill(t(lang, k), v);

  // Quick Search
  let query = $state("");
  let rows = $state<SearchRow[]>([]);
  let sel = $state(0);
  let searchInput = $state<HTMLInputElement>();
  let list = $state<HTMLElement>();
  let hasItems = $state(true);
  // the form
  let values = $state<Record<string, string>>({});
  // the question
  let noButton = $state<HTMLButtonElement>();

  async function load() {
    try {
      const app = await call<AppView>("get_state");
      lang = app.lang;
      applyLook(document.documentElement, resolveTheme(app.settings.theme, systemDark), resolveDesign(app.settings.design), resolveAccent(app.settings.accent));
      hasItems = app.expansions.length > 0;
    } catch {
      /* keeps the last look */
    }
    req = await call<PopupRequest | null>("popup_state").catch(() => null);
    query = "";
    sel = 0;
    if (req?.kind === "fill") {
      values = Object.fromEntries(req.req.fields.map((f) => [f.key, f.default ?? ""]));
    }
    if (req?.kind === "search") await search();
    await tick();
    if (req?.kind === "search") searchInput?.focus();
    else if (req?.kind === "fill") card?.querySelector<HTMLElement>(".fields input, .fields .choices button")?.focus();
    else if (req?.kind === "confirm") noButton?.focus();
    report();
  }

  onMount(() => {
    noBrowserMenu();
    void load();
    void onPopup(() => void load());
    const ro = new ResizeObserver(() => report());
    if (card) ro.observe(card);
    return () => ro.disconnect();
  });

  let last = "";
  function report() {
    if (!card) return;
    const w = Math.ceil(card.offsetWidth + PAD * 2);
    const h = Math.ceil(card.offsetHeight + PAD * 2);
    const key = `${w}x${h}`;
    if (key === last) return;
    last = key;
    void call("popup_size", { width: w, height: h }).catch(() => {});
  }

  // ---------------------------------------------------------------- Quick Search

  let seq = 0;
  async function search() {
    const mine = ++seq;
    const r = await call<SearchRow[]>("search_query", { query }).catch(() => [] as SearchRow[]);
    if (mine !== seq) return;
    rows = r;
    sel = Math.min(sel, Math.max(0, rows.length - 1));
    const firstOn = rows.findIndex((x) => x.enabled);
    if (sel === 0 && firstOn > 0) sel = firstOn;
  }
  function move(by: number) {
    if (!rows.length) return;
    sel = (sel + by + rows.length) % rows.length;
    void tick().then(() => list?.querySelector<HTMLElement>(`[data-i="${sel}"]`)?.scrollIntoView({ block: "nearest" }));
  }
  function pick(i: number) {
    const r = rows[i];
    if (!r || !r.enabled) return;
    void call("search_pick", { trigger: r.trigger });
  }

  // ---------------------------------------------------------------- answers

  function fillDone(ok: boolean) {
    if (req?.kind !== "fill") return;
    const id = req.req.id;
    const out = ok ? req.req.fields.map((f) => [f.key, values[f.key] ?? ""] as [string, string]) : null;
    req = null;
    void call("popup_fill_done", { id, values: out });
  }
  function confirmDone(yes: boolean) {
    if (req?.kind !== "confirm") return;
    const id = req.id;
    req = null;
    void call("popup_confirm_done", { id, yes });
  }
  function cancel() {
    if (req?.kind === "fill") fillDone(false);
    else if (req?.kind === "confirm") confirmDone(false);
    else {
      req = null;
      void call("popup_close");
    }
  }

  function keydown(e: KeyboardEvent) {
    if (e.key === "Escape") {
      e.preventDefault();
      cancel();
    } else if (req?.kind === "search") {
      if (e.key === "ArrowDown") (e.preventDefault(), move(1));
      else if (e.key === "ArrowUp") (e.preventDefault(), move(-1));
      else if (e.key === "PageDown") (e.preventDefault(), move(5));
      else if (e.key === "PageUp") (e.preventDefault(), move(-5));
      else if (e.key === "Enter") (e.preventDefault(), pick(sel));
    } else if (req?.kind === "fill" && e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      fillDone(true);
    }
  }

  const POWER = ["bilgisayari_kapat", "yeniden_basla", "oturumu_kapat"];
</script>

<svelte:window onkeydown={keydown} />

<div class="frame" style:padding="{PAD}px">
  <div class="shell popup" bind:this={card} role="dialog" aria-modal="true">
    {#if req?.kind === "search"}
      <div class="search">
        <div class="sbar">
          <Icon name="search" size={18} />
          <input
            class="sinput"
            type="text"
            spellcheck="false"
            autocomplete="off"
            placeholder={tr("searchPlaceholder")}
            bind:this={searchInput}
            bind:value={query}
            oninput={() => ((sel = 0), void search())}
          />
          <kbd class="kc sm">Esc</kbd>
        </div>
        <div class="rows" bind:this={list} role="listbox" aria-label={tr("searchTitle")}>
          {#each rows as r, i (r.trigger)}
            <button
              class={["row", { on: i === sel, off: !r.enabled }]}
              data-i={i}
              role="option"
              aria-selected={i === sel}
              onmousemove={() => (sel = i)}
              onclick={() => pick(i)}
            >
              <span class="trig">{r.trigger}</span>
              <span class={["line", { masked: r.secret }]}>{r.line}</span>
              <span class="tail">
                {#if !r.enabled}<span class="badge">{tr("searchOff")}</span>{/if}
                {#if r.secret}<Icon name="lock" size={13} />{/if}
                {#if r.dynamic}<span class="badge accent">{"{ }"}</span>{/if}
              </span>
            </button>
          {:else}
            <p class="none">{hasItems ? tr("searchNoMatch") : tr("searchNoItems")}</p>
          {/each}
        </div>
        <p class="foot">{tr("searchHint")}</p>
      </div>
    {:else if req?.kind === "fill"}
      <div class="form">
        <div class="head">
          <span class="hico"><Icon name="field" size={18} /></span>
          <div>
            <h1>{tr("fillTitle")}</h1>
            <p class="muted">{trf("fillHeading", { t: req.req.title })}</p>
          </div>
        </div>
        <div class="fields">
          {#each req.req.fields as f (f.key)}
            <label class="fld">
              <span class="flabel">{f.label}</span>
              {#if f.choices.length}
                <div class="seg choices" role="radiogroup" aria-label={f.label}>
                  {#each f.choices as c, ci (ci)}
                    <button
                      type="button"
                      role="radio"
                      aria-checked={values[f.key] === c}
                      class={{ on: values[f.key] === c }}
                      onclick={() => (values[f.key] = c)}>{c}</button
                    >
                  {/each}
                </div>
              {:else}
                <input class="field" type="text" spellcheck="false" bind:value={values[f.key]} />
              {/if}
            </label>
          {/each}
        </div>
        <div class="actions">
          <span class="hint">{tr("fillHint")}</span>
          <span class="grow"></span>
          <button class="btn" onclick={() => fillDone(false)}>{tr("cancel")}</button>
          <button class="btn primary" onclick={() => fillDone(true)}><Icon name="check" size={15} />{tr("fillInsert")}</button>
        </div>
      </div>
    {:else if req?.kind === "confirm"}
      <div class="form confirm">
        <div class="head">
          <span class="hico warn"><Icon name="warning" size={20} /></span>
          <div>
            {#if req.fromSync}
              <h1>{trf("confirmSync", { c: req.label })}</h1>
              <p class="mono what">{req.command}</p>
              <p class="muted">{tr("confirmSyncHint")}</p>
            {:else}
              <h1>{trf("confirmText", { c: req.label })}</h1>
              <p class="muted">{POWER.includes(req.command) ? tr("confirmPower") : req.command === "cop_kutusunu_bosalt" ? tr("confirmRecycle") : ""}</p>
            {/if}
          </div>
        </div>
        <div class="actions">
          <span class="grow"></span>
          <button class="btn" bind:this={noButton} onclick={() => confirmDone(false)}>{tr("cancel")}</button>
          <button class={["btn primary", { "danger-fill": !req.fromSync }]} onclick={() => confirmDone(true)}><Icon name={req.fromSync ? "check" : "power"} size={15} />{tr(req.fromSync ? "confirmAllow" : "confirmRun")}</button>
        </div>
      </div>
    {/if}
  </div>
</div>

<style>
  :global(html),
  :global(body) {
    background: transparent !important;
  }
  .frame {
    width: max-content;
    max-width: 100vw;
  }
  .shell {
    border-radius: 18px;
    background: var(--bg);
    box-shadow:
      0 0 0 1px color-mix(in srgb, var(--lo) 80%, transparent),
      0 8px 22px rgba(0, 0, 0, 0.3);
    overflow: hidden;
  }
  .search {
    width: 600px;
    display: flex;
    flex-direction: column;
  }
  .sbar {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 14px 16px;
    color: var(--muted);
  }
  .sinput {
    flex: 1;
    min-width: 0;
    height: 34px;
    border: 0;
    outline: none;
    background: transparent;
    color: var(--text);
    font: inherit;
    font-size: 16px;
  }
  .rows {
    max-height: 340px;
    overflow-y: auto;
    padding: 4px 8px 8px;
    /* one column for the triggers across all rows, so every text starts at the same place */
    display: grid;
    grid-template-columns: fit-content(180px) minmax(0, 1fr) auto;
    align-content: start;
    gap: 2px 10px;
    border-top: 1px solid color-mix(in srgb, var(--text) 9%, transparent);
  }
  .row {
    grid-column: 1 / -1;
    display: grid;
    grid-template-columns: subgrid;
    align-items: center;
    min-height: 40px;
    padding: 4px 10px;
    border-radius: 11px;
    background: transparent;
    text-align: left;
    color: var(--text);
  }
  .row.on {
    background: color-mix(in srgb, var(--accent) 16%, transparent);
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--accent) 40%, transparent);
  }
  .row.off {
    opacity: 0.55;
  }
  .row .trig {
    justify-self: start;
    max-width: 100%;
    height: 26px;
  }
  .tail {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .tail:empty {
    display: none;
  }
  .line {
    flex: 1;
    min-width: 0;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    font-size: 13px;
  }
  .line.masked {
    letter-spacing: 0.18em;
    color: var(--muted);
  }
  .none {
    grid-column: 1 / -1;
    padding: 18px 10px;
    text-align: center;
    color: var(--muted);
  }
  .foot {
    padding: 8px 16px 10px;
    font-size: 11.5px;
    color: var(--muted);
    border-top: 1px solid color-mix(in srgb, var(--text) 9%, transparent);
  }

  .form {
    width: 460px;
    padding: 18px 20px 16px;
    display: flex;
    flex-direction: column;
    gap: 16px;
  }
  .head {
    display: flex;
    gap: 12px;
    align-items: flex-start;
  }
  .head h1 {
    font-size: 15px;
    font-weight: 650;
    line-height: 1.35;
  }
  .head p {
    font-size: 12.5px;
    margin-top: 2px;
  }
  .hico {
    width: 38px;
    height: 38px;
    border-radius: 12px;
    display: grid;
    place-items: center;
    flex: none;
    color: var(--accent-text);
    box-shadow: var(--raised-sm);
  }
  .hico.warn {
    color: var(--warn-text);
  }
  .fields {
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .fld {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .flabel {
    font-size: 12px;
    font-weight: 700;
    color: var(--muted);
  }
  .choices {
    align-self: flex-start;
  }
  .actions {
    display: flex;
    align-items: center;
    gap: 10px;
  }
  .grow {
    flex: 1;
  }
  /* a fixed deep red ("primary" keeps the glass fill off it): white text keeps 5.6:1 on it in both themes */
  .btn.danger-fill {
    background: #c62828;
    color: #fff;
  }
  .btn.danger-fill:hover:not(:disabled) {
    color: #fff;
    background: #b71c1c;
  }
</style>
