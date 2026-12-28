<script lang="ts">
  /**
   * A new or an existing text expansion: the trigger with its options, and the text (TextEditor). Ctrl+Enter saves
   * from anywhere; Esc goes back; what is not saved is asked about first (store.go). A live strip on top shows what typing the trigger will do.
   */
  import { onMount, tick } from "svelte";
  import Icon from "./Icon.svelte";
  import Switch from "./Switch.svelte";
  import TextEditor, { type Mode } from "./TextEditor.svelte";
  import { tr, trf, tx } from "./tr";
  import { store } from "./store.svelte";
  import { call, errorKey } from "./backend";
  import { caseAdaptable, splitTokens, tokenLabel } from "./vars";
  import type { ExpansionInput, ExpansionView } from "./api";

  const original = store.editing;
  const item: ExpansionView | undefined = original ? store.app?.expansions.find((e) => e.id === original) : undefined;

  let trigger = $state(item?.trigger ?? "");
  let enabled = $state(item?.enabled ?? true);
  let caseAdapt = $state(item ? item.caseAsked : true);
  let immediate = $state(item?.immediate ?? false);
  let mode = $state<Mode>(item?.secret ? "secret" : item?.rich ? "rich" : "plain");
  let fillVars = $state(item ? item.dynamic : true);
  let hasVars = $state(false);
  let summary = $state("");
  let value = $state<string | null>(null);
  let locked = $state(item?.locked ?? false);
  let saving = $state(false);
  let dirty = $state(false);
  let error = $state<{ where: "trigger" | "text"; key: string } | null>(null);
  let editor = $state<TextEditor>();
  let triggerEl = $state<HTMLInputElement>();

  const caseAvailable = $derived(mode === "plain" && caseAdaptable(trigger));
  const triggerBad = $derived(/\s/.test(trigger));

  onMount(async () => {
    let v = item?.value ?? "";
    if (item && (item.secret || item.rich) && !item.locked) {
      try {
        v = await call<string>("item_value", { kind: "expansion", id: item.id });
      } catch (e) {
        if (errorKey(e) === "secret_locked") locked = true;
      }
    }
    value = v;
    await tick();
    triggerEl?.focus();
    if (!item) triggerEl?.select();
  });

  async function save() {
    if (saving || !editor) return;
    error = null;
    if (!trigger.trim()) return void (error = { where: "trigger", key: "trigger_required" });
    if (triggerBad) return void (error = { where: "trigger", key: "trigger_space" });
    if (!editor.plain().trim()) return void (error = { where: "text", key: "fill_all_fields" });
    const input: ExpansionInput = {
      trigger: trigger.trim(),
      text: editor.value(),
      rich: mode === "rich",
      secret: mode === "secret",
      caseAdapt: caseAdapt && caseAvailable,
      immediate,
      dynamic: mode !== "secret" && hasVars ? fillVars : null,
      enabled,
    };
    saving = true;
    try {
      const saved = await call<string>("save_expansion", { original, input });
      await store.refresh();
      store.say("success", trf(original ? "expansionUpdated" : "expansionAdded", { name: saved }));
      store.draft = null;
      store.view = "main";
    } catch (e) {
      const key = errorKey(e);
      error = { where: key.startsWith("trigger") ? "trigger" : "text", key };
    } finally {
      saving = false;
    }
  }

  function keydown(e: KeyboardEvent) {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      e.preventDefault();
      void save();
    } else if (e.key === "Escape") {
      store.go("main");
    }
  }
  const edited = () => {
    dirty = true;
    error = null;
  };
  $effect(() => {
    store.draft = dirty ? save : null;
    return () => (store.draft = null);
  });
</script>

<svelte:window onkeydown={keydown} />

<div class="page">
  <section class="card">
    <div class="head">
      <h3 class="card-title"><Icon name="keyboard" size={15} />{tr("triggerLabel")}</h3>
      <span class="grow"></span>
      <Switch inline checked={enabled} label={tr("optEnabled")} onchange={(v) => ((enabled = v), edited())} />
    </div>
    <div class="trow">
      <input
        class={["field trigger mono", { bad: error?.where === "trigger" || triggerBad }]}
        type="text"
        spellcheck="false"
        autocomplete="off"
        maxlength="100"
        aria-label={tr("triggerLabel")}
        placeholder={tr("triggerPlaceholder")}
        bind:this={triggerEl}
        bind:value={trigger}
        oninput={edited}
      />
      <div class="demo" aria-hidden="true">
        <span class="trig">{trigger.trim() || "…"}</span>
        {#if !immediate}<kbd class="kc sm">{tr("keySpace")}</kbd>{/if}
        <Icon name="next" size={15} />
        <span class="out">{#if summary}{#each splitTokens(summary) as part, i (i)}{#if part.token}<span class="tok">{tokenLabel(part.text)}</span>{:else}{part.text}{/if}{/each}{:else}…{/if}</span>
      </div>
    </div>
    {#if error?.where === "trigger" || triggerBad}
      <p class="hint tone-bad" role="alert">{tx(error?.where === "trigger" ? error.key : "trigger_space")}</p>
    {:else}
      <p class="hint">{immediate ? tr("triggerHintImmediate") : tr("triggerHint")}</p>
    {/if}
    <div class="opts">
      <Switch
        inline
        checked={caseAdapt && caseAvailable}
        disabled={!caseAvailable}
        label={tr("optCase")}
        tipText={caseAvailable ? tr("optCaseTip") : tr("optCaseOff")}
        onchange={(v) => ((caseAdapt = v), edited())}
      />
      <Switch inline checked={immediate} label={tr("optImmediate")} tipText={tr("optImmediateTip")} onchange={(v) => ((immediate = v), edited())} />
    </div>
  </section>

  <section class="card grow-card">
    <h3 class="card-title"><Icon name="text" size={15} />{tr("textLabel")}</h3>
    {#if value !== null}
      <TextEditor bind:this={editor} bind:mode bind:fillVars bind:hasVars bind:summary initialValue={value} {locked} bad={error?.where === "text"} onedit={edited} />
    {/if}
    {#if error?.where === "text"}
      <p class="hint tone-bad" role="alert">{tx(error.key)}</p>
    {/if}
  </section>
</div>

<footer class="foot">
  <span class="hint">{tr("saveHint")}</span>
  <span class="grow"></span>
  <button class="btn" onclick={() => (store.view = "main")}>{tr("cancel")}</button>
  <button class="btn primary" disabled={saving} onclick={save}><Icon name="check" size={15} />{tr("save")}</button>
</footer>

<style>
  .page {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding: 6px 22px 16px;
    display: flex;
    flex-direction: column;
    gap: 18px;
  }
  .head {
    display: flex;
    align-items: center;
    gap: 10px;
    min-height: 32px;
  }
  .grow {
    flex: 1;
  }
  .grow-card {
    flex: 1 0 auto;
  }
  .trow {
    display: flex;
    align-items: center;
    gap: 18px;
    flex-wrap: wrap;
  }
  .trigger {
    height: 44px;
    font-size: 16px;
    flex: 0 1 360px;
    min-width: 200px;
  }
  .demo {
    flex: 1 1 260px;
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
    color: var(--muted);
  }
  .demo .trig {
    max-width: 180px;
  }
  .demo .out {
    font-weight: 600;
    color: var(--text);
    min-width: 0;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .opts {
    display: flex;
    flex-wrap: wrap;
    gap: 6px 26px;
  }
  .foot {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 12px 22px 16px;
    flex: none;
  }
</style>
