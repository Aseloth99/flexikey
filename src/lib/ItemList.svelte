<script lang="ts">
  /**
   * The main page: Text Expansions / Hotkeys, the list filter (Ctrl+F), the order (My Order with drag and drop, or Most
   * Used), "New", and the cards. Ctrl / Shift + click picks several cards; Delete deletes the picked (or the focused)
   * ones at once, with Geri Al in the notice; the right button opens Düzenle / Aç-Kapat / Kopyala / Sil.
   */
  import { flip } from "svelte/animate";
  import { tick } from "svelte";
  import Icon from "./Icon.svelte";
  import ItemCard from "./ItemCard.svelte";
  import Banners from "./Banners.svelte";
  import { frame, tip } from "./tip.svelte";
  import { tr, trf } from "./tr";
  import { store } from "./store.svelte";
  import { call, errorKey } from "./backend";
  import type { ExpansionView, HotkeyView, ItemKind } from "./api";

  type Item = ExpansionView | HotkeyView;

  const app = $derived(store.app!);
  const kind: ItemKind = $derived(store.tab === "hotkeys" ? "hotkey" : "expansion");
  const all: Item[] = $derived(kind === "hotkey" ? app.hotkeys : app.expansions);
  const byUse = $derived(store.settings?.sort === "usage");
  const locale = $derived(store.lang === "tr" ? "tr-TR" : "en-US");

  /** What a filter looks in: the trigger or the keys, the shown text and the action's name. */
  function haystack(i: Item): string {
    if (kind === "hotkey") {
      const h = i as HotkeyView;
      return [h.shortcut, h.keys.join("+"), h.keys.join(" "), h.shown].join(" ");
    }
    const e = i as ExpansionView;
    return `${e.trigger} ${e.shown}`;
  }
  const query = $derived(store.filter.trim().toLocaleLowerCase(locale));
  const shown: Item[] = $derived.by(() => {
    let list = all.slice();
    if (byUse) list.sort((a, b) => b.uses - a.uses || b.lastUsed - a.lastUsed || a.index - b.index);
    if (query) list = list.filter((i) => haystack(i).toLocaleLowerCase(locale).includes(query));
    return list;
  });
  const canDrag = $derived(!byUse && !query && all.length > 1);
  const onCount = $derived(all.filter((i) => i.enabled).length);

  // ---------------------------------------------------------------- drag and drop (My Order)

  /** The ids in the order shown while a card is dragged (null when nothing is dragged). */
  let order = $state<string[] | null>(null);
  let dragId = $state<string | null>(null);
  let dragFrom: string[] = [];
  const byId = $derived(new Map(all.map((i) => [i.id, i])));
  const items: Item[] = $derived(order ? order.map((id) => byId.get(id)).filter((i): i is Item => !!i) : shown);

  function grip(e: PointerEvent, id: string) {
    if (e.button !== 0 || !canDrag) return;
    e.preventDefault();
    e.stopPropagation();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    dragFrom = all.map((i) => i.id);
    order = dragFrom.slice();
    dragId = id;
    const move = (ev: PointerEvent) => {
      const over = document.elementFromPoint(ev.clientX, ev.clientY)?.closest<HTMLElement>("[data-id]");
      const target = over?.dataset.id;
      if (!order || !target || target === dragId) return;
      const from = order.indexOf(dragId!);
      const to = order.indexOf(target);
      if (from < 0 || to < 0) return;
      const next = order.slice();
      next.splice(from, 1);
      next.splice(to, 0, dragId!);
      order = next;
    };
    const up = async () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      const final = order;
      const id = dragId;
      const to = final && id ? final.indexOf(id) : -1;
      const moved = final && id && to !== dragFrom.indexOf(id);
      if (moved) {
        try {
          await call("move_item", { kind, id, to, expect: dragFrom });
          await store.refresh();
        } catch (err) {
          store.say("error", errorKey(err));
          await store.refresh();
        }
      }
      order = null;
      dragId = null;
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
  }

  // ---------------------------------------------------------------- picking several cards

  let anchor: string | null = null;
  function click(e: MouseEvent, id: string) {
    if (e.ctrlKey || e.metaKey) {
      store.selected = store.selected.includes(id) ? store.selected.filter((x) => x !== id) : [...store.selected, id];
      anchor = id;
    } else if (e.shiftKey && anchor) {
      const ids = items.map((i) => i.id);
      const [a, b] = [ids.indexOf(anchor), ids.indexOf(id)].sort((x, y) => x - y);
      if (a >= 0) store.selected = ids.slice(a, b + 1);
    } else {
      store.selected = [];
      anchor = id;
    }
  }
  /** What an action works on: the picked cards when the card is one of them, else the card alone. */
  function targets(id: string): string[] {
    return store.selected.length > 1 && store.selected.includes(id) ? store.selected.slice() : [id];
  }

  // ---------------------------------------------------------------- actions

  function nameOf(id: string): string {
    const i = byId.get(id);
    if (!i) return id;
    return kind === "hotkey" ? (i as HotkeyView).keys.join(" + ") : (i as ExpansionView).trigger;
  }

  async function toggle(ids: string[], enabled: boolean) {
    await store.run("set_enabled", { kind, ids, enabled });
    await store.refresh();
  }

  async function remove(ids: string[]) {
    if (!ids.length) return;
    const k = kind;
    const name = nameOf(ids[0]);
    const r = await store.run<{ token: string; count: number }>("delete_items", { kind: k, ids });
    store.selected = [];
    await store.refresh();
    if (!r) return;
    const text = r.count === 1 ? trf("deletedOne", { name }) : trf("deletedMany", { n: r.count });
    store.say("info", text, {
      action: "undo",
      ms: 6000,
      run: async () => {
        const back = await store.run<number>("undo_delete", { token: r.token });
        await store.refresh();
        if (back) store.say("success", tr("restoredItems"));
      },
    });
  }

  async function copy(id: string) {
    const secret = await store.run<boolean>("copy_item", { kind, id });
    if (secret === undefined) return;
    store.say("success", secret ? trf("secretCopied", { name: nameOf(id) }) : trf("copied", { name: nameOf(id) }));
  }

  function edit(id: string | null) {
    store.edit(kind, id);
  }

  // ---------------------------------------------------------------- the context menu

  let menu = $state<{ x: number; y: number; id: string; ids: string[] } | null>(null);
  let menuEl = $state<HTMLElement>();
  async function openMenu(e: MouseEvent, id: string) {
    e.preventDefault();
    if (!store.selected.includes(id)) store.selected = [];
    menu = { x: e.clientX, y: e.clientY, id, ids: targets(id) };
    await tick();
    if (!menuEl) return;
    // keep it inside the window
    const r = menuEl.getBoundingClientRect();
    const f = frame();
    const x = Math.min(menu.x, f.right - r.width - 8);
    const y = Math.min(menu.y, f.bottom - r.height - 8);
    menu = { ...menu, x: Math.max(f.left + 8, x), y: Math.max(f.top + 8, y) };
    menuEl.querySelector<HTMLButtonElement>("button")?.focus();
  }
  function closeMenu() {
    menu = null;
  }
  const menuItems = $derived.by(() => {
    if (!menu) return null;
    const many = menu.ids.length > 1;
    const list = menu.ids.map((id) => byId.get(id)).filter((i): i is Item => !!i);
    const anyOff = list.some((i) => !i.enabled);
    const one = byId.get(menu.id);
    return { many, anyOff, locked: one?.locked ?? false };
  });

  // ---------------------------------------------------------------- the keyboard

  let search = $state<HTMLInputElement>();
  function keydown(e: KeyboardEvent) {
    if (store.view !== "main") return;
    const typing = (e.target as HTMLElement).closest("input, textarea, [contenteditable='true']");
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "f") {
      e.preventDefault();
      search?.focus();
      search?.select();
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "n") {
      e.preventDefault();
      edit(null);
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "a" && !typing) {
      e.preventDefault();
      store.selected = items.map((i) => i.id);
    } else if (e.key === "Escape") {
      if (menu) closeMenu();
      else if (store.selected.length) store.selected = [];
      else if (store.filter) {
        store.filter = "";
        search?.blur();
      }
    } else if (e.key === "Delete" && !typing) {
      const focused = (document.activeElement as HTMLElement | null)?.closest<HTMLElement>("[data-id]")?.dataset.id;
      const ids = store.selected.length ? store.selected.slice() : focused ? [focused] : [];
      if (ids.length) {
        e.preventDefault();
        void remove(ids);
      }
    } else if (e.key === "Enter" && !typing) {
      const focused = (document.activeElement as HTMLElement | null)?.closest<HTMLElement>(".item[data-id]")?.dataset.id;
      if (focused && document.activeElement?.tagName === "ARTICLE") {
        e.preventDefault();
        edit(focused);
      }
    }
  }
  function switchTab(tab: "expansions" | "hotkeys") {
    if (store.tab === tab) return;
    store.tab = tab;
    store.selected = [];
    closeMenu();
  }
</script>

<svelte:window onkeydown={keydown} onblur={closeMenu} onresize={closeMenu} />

<div class="toolbar">
  <div class="tabs" role="tablist">
    <button role="tab" aria-selected={store.tab === "expansions"} class={{ on: store.tab === "expansions" }} onclick={() => switchTab("expansions")}>
      <Icon name="expand" size={16} />
      <span>{tr("tabExpansions")}</span>
      <b class="count">{app.expansions.length}</b>
    </button>
    <button role="tab" aria-selected={store.tab === "hotkeys"} class={{ on: store.tab === "hotkeys" }} onclick={() => switchTab("hotkeys")}>
      <Icon name="keyboard" size={16} />
      <span>{tr("tabHotkeys")}</span>
      <b class="count">{app.hotkeys.length}</b>
    </button>
  </div>
  <label class="search">
    <Icon name="search" size={15} />
    <input class="field" type="text" spellcheck="false" placeholder={tr("filterPlaceholder")} bind:this={search} bind:value={store.filter} />
    {#if store.filter}
      <button class="clear" aria-label={tr("close")} onclick={() => (store.filter = "")}><Icon name="x" size={13} /></button>
    {/if}
  </label>
  <div class="seg sort" {@attach tip(() => tr("sortTip"))}>
    <button class={{ on: !byUse }} onclick={() => store.set("sort", "manual")}>{tr("sortManual")}</button>
    <button class={{ on: byUse }} onclick={() => store.set("sort", "usage")}>{tr("sortUsage")}</button>
  </div>
  <button class="btn primary new" onclick={() => edit(null)} {@attach tip(() => "Ctrl+N")}>
    <Icon name="plus" size={16} />
    <span>{kind === "hotkey" ? tr("newHotkey") : tr("newExpansion")}</span>
  </button>
</div>

<Banners />

<div class="list" role="tabpanel" onscroll={closeMenu}>
  {#if all.length === 0}
    <div class="empty">
      <div class="demo" aria-hidden="true">
        {#if kind === "expansion"}
          <span class="trig">{store.lang === "tr" ? "tşk" : "thx"}</span>
          <kbd class="kc">{tr("keySpace")}</kbd>
          <Icon name="next" size={18} />
          <span class="out">{store.lang === "tr" ? "Çok teşekkür ederim!" : "Thank you very much!"}</span>
        {:else}
          <kbd class="kc">Ctrl</kbd><span class="kc-plus">+</span><kbd class="kc">Shift</kbd><span class="kc-plus">+</span><kbd class="kc">L</kbd>
          <Icon name="next" size={18} />
          <span class="out"><Icon name="lock" size={15} /> {store.lang === "tr" ? "Bilgisayarı kilitle" : "Lock the PC"}</span>
        {/if}
      </div>
      <h2>{kind === "hotkey" ? tr("emptyHotkeysTitle") : tr("emptyExpansionsTitle")}</h2>
      <p class="hint">{kind === "hotkey" ? tr("emptyHotkeysText") : tr("emptyExpansionsText")}</p>
      <button class="btn primary big" onclick={() => edit(null)}>
        <Icon name="plus" size={17} />{kind === "hotkey" ? tr("newHotkey") : tr("newExpansion")}
      </button>
    </div>
  {:else if items.length === 0}
    <div class="empty small">
      <h2>{trf("filterNoResults", { q: store.filter.trim() })}</h2>
      <p class="hint">{tr("filterNoResultsHint")}</p>
    </div>
  {:else}
    <p class="summary">
      {trf(kind === "hotkey" ? "summaryHotkeys" : "summaryExpansions", { n: all.length, a: onCount })}
      {#if store.selected.length > 1}
        <span class="picked">
          · {store.selected.length}
          <button class="btn sm" onclick={() => toggle(store.selected.slice(), true)}>{tr("enable")}</button>
          <button class="btn sm" onclick={() => toggle(store.selected.slice(), false)}>{tr("disable")}</button>
          <button class="btn sm danger" onclick={() => remove(store.selected.slice())}><Icon name="trash" size={13} />{tr("delete")}</button>
        </span>
      {/if}
    </p>
    <div class={["grid", { dragging: dragId !== null }]} role="listbox" aria-multiselectable="true" aria-label={tr(store.tab === "hotkeys" ? "tabHotkeys" : "tabExpansions")}>
      {#each items as item (item.id)}
        <div
          class="cell"
          animate:flip={{ duration: 180 }}
          role="presentation"
          onclick={(e) => click(e, item.id)}
          ondblclick={() => edit(item.id)}
          oncontextmenu={(e) => openMenu(e, item.id)}
        >
          <ItemCard
            {item}
            {kind}
            picked={store.selected.includes(item.id)}
            dragging={dragId === item.id}
            {canDrag}
            onToggle={() => toggle(targets(item.id), !item.enabled)}
            onGrip={(e) => grip(e, item.id)}
          />
        </div>
      {/each}
    </div>
  {/if}
</div>

{#if menu && menuItems}
  <div class="ctx-backdrop" role="presentation" onmousedown={closeMenu} oncontextmenu={(e) => { e.preventDefault(); closeMenu(); }}></div>
  <div class="ctx" role="menu" bind:this={menuEl} style:left="{menu.x}px" style:top="{menu.y}px">
    {#if !menuItems.many}
      <button role="menuitem" onclick={() => { const id = menu!.id; closeMenu(); edit(id); }}><Icon name="edit" size={15} hued />{tr("menuEdit")}</button>
    {/if}
    <button role="menuitem" onclick={() => { const m = menu!; closeMenu(); void toggle(m.ids, menuItems!.anyOff); }}>
      <Icon name={menuItems.anyOff ? "play" : "pause"} size={15} hued />{menuItems.anyOff ? tr("menuEnable") : tr("menuDisable")}
    </button>
    {#if !menuItems.many && !menuItems.locked}
      <button role="menuitem" onclick={() => { const id = menu!.id; closeMenu(); void copy(id); }}><Icon name="copy" size={15} hued />{tr("menuCopy")}</button>
    {/if}
    <hr />
    <button role="menuitem" class="danger" onclick={() => { const m = menu!; closeMenu(); void remove(m.ids); }}>
      <Icon name="trash" size={15} hued />{menuItems.many ? `${tr("menuDelete")} (${menu.ids.length})` : tr("menuDelete")}
    </button>
  </div>
{/if}

<style>
  .toolbar {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 12px;
    padding: 6px 22px 14px;
  }
  .tabs {
    display: inline-flex;
    padding: 4px;
    gap: 4px;
    border-radius: 14px;
    box-shadow: var(--inset-sm);
  }
  .tabs button {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    height: 34px;
    padding: 0 12px;
    border-radius: 10px;
    background: transparent;
    color: var(--muted);
    font-weight: 600;
    white-space: nowrap;
    transition:
      color 0.15s,
      box-shadow 0.15s,
      background-color 0.15s;
  }
  .tabs button:hover:not(.on) {
    color: var(--text);
  }
  .tabs button.on {
    color: var(--text);
    background: var(--bg);
    box-shadow: var(--raised-sm);
  }
  .tabs button.on :global(svg) {
    color: var(--accent-text);
  }
  .count {
    min-width: 22px;
    height: 20px;
    padding: 0 6px;
    border-radius: 10px;
    display: inline-grid;
    place-items: center;
    font-size: 11px;
    box-shadow: var(--inset-sm);
    color: var(--muted);
  }
  .search {
    position: relative;
    flex: 1 1 200px;
    min-width: 160px;
    display: flex;
    align-items: center;
  }
  .search > :global(svg) {
    position: absolute;
    left: 12px;
    color: var(--muted);
    pointer-events: none;
  }
  .search .field {
    width: 100%;
    padding-left: 34px;
    padding-right: 30px;
  }
  .clear {
    position: absolute;
    right: 6px;
    width: 24px;
    height: 24px;
    border-radius: 7px;
    display: grid;
    place-items: center;
    color: var(--muted);
    background: transparent;
  }
  .clear:hover {
    color: var(--text);
  }
  .new {
    margin-left: auto;
  }
  @container main (width < 880px) {
    .sort {
      order: 3;
    }
    .search {
      order: 4;
      flex-basis: 100%;
    }
  }

  .list {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding: 2px 22px 90px;
  }
  .summary {
    display: flex;
    align-items: center;
    gap: 8px;
    min-height: 28px;
    margin: 0 2px 10px;
    font-size: 12px;
    color: var(--muted);
  }
  .picked {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    color: var(--accent-text);
    font-weight: 600;
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(290px, 1fr));
    gap: 16px;
  }
  .grid.dragging {
    user-select: none;
  }
  .cell {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }
  .cell > :global(.item) {
    flex: 1;
  }

  .empty {
    display: flex;
    flex-direction: column;
    align-items: center;
    text-align: center;
    gap: 12px;
    padding: 48px 20px;
    max-width: 520px;
    margin: 0 auto;
  }
  .empty.small {
    padding-top: 36px;
  }
  .empty h2 {
    font-size: 17px;
    font-weight: 650;
  }
  .empty .hint {
    font-size: 13px;
  }
  .empty .btn {
    margin-top: 6px;
  }
  .demo {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 18px 22px;
    margin-bottom: 10px;
    border-radius: 18px;
    box-shadow: var(--raised);
    color: var(--muted);
  }
  .demo .out {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-weight: 600;
    color: var(--text);
  }
  .ctx-backdrop {
    position: fixed;
    inset: 0;
    z-index: 59;
  }
</style>
