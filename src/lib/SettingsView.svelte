<script lang="ts">
  /** Settings: a side menu of six pages; every change applies and is saved at once (store.set). */
  import Icon from "./Icon.svelte";
  import AboutCard from "./AboutCard.svelte";
  import LookCard from "./LookCard.svelte";
  import SettingsFrame from "./SettingsFrame.svelte";
  import Switch from "./Switch.svelte";
  import KeyCapture from "./KeyCapture.svelte";
  import UpdateCard from "./UpdateCard.svelte";
  import ExportDialog from "./ExportDialog.svelte";
  import ImportDialog from "./ImportDialog.svelte";
  import Dialog from "./Dialog.svelte";
  import SyncPage from "./SyncPage.svelte";
  import { update } from "./update.svelte";
  import type { Key } from "./i18n";
  import type { Backup, HotkeyState, ImportPreview, ShortcutCheck } from "./api";
  import { store, type Section } from "./store.svelte";
  import { backupTime, baseName } from "./format";
  import { tip } from "./tip.svelte";
  import { tr, trf, tx } from "./tr";
  import { call, errorKey } from "./backend";

  const app = $derived(store.app!);
  const st = $derived(store.settings!);

  const PAGES: { id: Section; key: Key; icon: string }[] = [
    { id: "general", key: "secGeneral", icon: "gear" },
    { id: "typing", key: "secExpansion", icon: "keyboard" },
    { id: "sync", key: "secSync", icon: "refresh" },
    { id: "backup", key: "secBackup", icon: "archive" },
    { id: "update", key: "secUpdates", icon: "update" },
    { id: "about", key: "secAbout", icon: "info" },
  ];

  // ---------------------------------------------------------------- app shortcuts

  /** What the registration of Quick Search / Pause All says, when it is not plainly fine. */
  function keyState(state: HotkeyState | undefined): { key: Key; tone: string } | null {
    switch (state) {
      case "taken":
        return { key: "keyStateTaken", tone: "tone-bad" };
      case "conflict":
        return { key: "keyStateConflict", tone: "tone-warn" };
      case "invalid":
        return { key: "keyNeedsModifier", tone: "tone-bad" };
      default:
        return null;
    }
  }
  let searchKeys = $state<string[]>([]);
  let pauseKeys = $state<string[]>([]);
  $effect(() => {
    void labelKeys(st.searchHotkey).then((k) => (searchKeys = k));
  });
  $effect(() => {
    void labelKeys(st.pauseHotkey).then((k) => (pauseKeys = k));
  });
  async function labelKeys(s: string): Promise<string[]> {
    if (!s) return [];
    const c = await call<ShortcutCheck>("check_shortcut", { shortcut: s, original: null, purpose: "send" }).catch(() => null);
    return c?.keys ?? [s];
  }
  let keyError = $state<{ which: "search" | "pause"; key: Key } | null>(null);
  function setAppKey(which: "search" | "pause", canonical: string, check: ShortcutCheck) {
    keyError = null;
    if (check.noModifier) {
      keyError = { which, key: "keyNeedsModifier" };
      return;
    }
    if (check.conflict === "hotkey") keyError = { which, key: "conflictHotkey" };
    void store.set(which === "search" ? "searchHotkey" : "pauseHotkey", canonical);
  }

  // ---------------------------------------------------------------- programs without expansions

  let programsOpen = $state(false);
  let programs = $state<{ exe: string; title: string }[]>([]);
  async function openPrograms() {
    programsOpen = !programsOpen;
    if (programsOpen) programs = (await store.run<{ exe: string; title: string }[]>("open_programs")) ?? [];
  }
  function addProgram(exe: string) {
    programsOpen = false;
    const name = baseName(exe).toLowerCase();
    if (!name || st.excludedApps.some((a) => a.toLowerCase() === name)) return;
    void store.set("excludedApps", [...st.excludedApps, name]);
  }
  async function browseProgram() {
    programsOpen = false;
    const path = await store.run<string | null>("pick_path", { what: "exe" });
    if (path) addProgram(path);
  }
  function removeProgram(name: string) {
    void store.set(
      "excludedApps",
      st.excludedApps.filter((a) => a !== name),
    );
  }

  // ---------------------------------------------------------------- backup

  let exporting = $state(false);
  let importing = $state<ImportPreview | null>(null);
  let backups = $state<Backup[] | null>(null);
  let restoring = $state<Backup | null>(null);
  let usageAsk = $state(false);
  $effect(() => {
    if (store.section === "backup" && backups === null) void loadBackups();
  });
  async function loadBackups() {
    backups = (await store.run<Backup[]>("list_backups")) ?? [];
  }
  async function startImport() {
    try {
      importing = await call<ImportPreview | null>("import_open");
    } catch (e) {
      store.say("error", errorKey(e));
    }
  }
  async function restore() {
    const b = restoring;
    restoring = null;
    if (!b) return;
    try {
      await call("restore_backup", { path: b.path });
      await store.refresh();
      store.say("success", tr("restoreDone"));
      await loadBackups();
    } catch (e) {
      store.say("error", errorKey(e));
    }
  }
  async function resetUsage() {
    usageAsk = false;
    await store.run("reset_usage");
    await store.refresh();
    store.say("success", tr("resetUsageDone"));
  }
  let asking = $state(false);
  async function reset() {
    asking = false;
    if ((await store.run("reset_settings")) === undefined) return;
    await store.refresh();
    store.say("success", tr("reset_done"));
  }
  async function reload() {
    await store.run("reload_settings");
    await store.refresh();
  }

  // ---------------------------------------------------------------- updates

  const checkLine = $derived.by((): { text: string; tone: string } | null => {
    const u = update.status;
    switch (update.check) {
      case "checking":
        return { text: tr("checking"), tone: "" };
      case "upToDate":
        return { text: "✓  " + trf("upToDate", { v: u?.current ?? app.version }), tone: "tone-ok" };
      case "failed":
        return { text: "✕  " + tr("checkFailed"), tone: "tone-bad" };
      case "dev":
        return { text: tr("devBuild"), tone: "" };
      case "offer":
        return u?.offer ? { text: trf("offerFound", { v: u.offer.version }), tone: "tone-ok" } : null;
    }
    if (u?.dev) return { text: tr("devBuild"), tone: "" };
    if (u?.updatedFrom && !u.offer) return { text: "✓  " + trf("updatedNote", { from: u.updatedFrom, to: u.current }), tone: "tone-ok" };
    return null;
  });
</script>

<SettingsFrame pages={PAGES} open={store.section} version="FlexiKey {app.version}" onopen={(id) => (store.section = id)}>
  {#if store.section === "general"}
    <LookCard look={{ language: st.language, theme: st.theme, design: store.design, accent: store.accent }} shown={store.theme} systemLang={store.systemLang} onpick={(c) => Object.entries(c).forEach(([k, v]) => void store.set(k as keyof typeof c, v))} />
    <section class="card">
      <h3 class="card-title"><Icon name="rocket" size={15} />{tr("groupStart")}</h3>
      <Switch checked={st.autostart} label={tr("startAtLogin")} hint={tr("startAtLoginHint")} onchange={(v) => store.set("autostart", v)} />
      <Switch checked={st.startMinimized} label={tr("startMinimized")} hint={tr("startMinimizedHint")} onchange={(v) => store.set("startMinimized", v)} />
      <Switch checked={st.showNotifications} label={tr("showNotifications")} hint={tr("showNotificationsHint")} onchange={(v) => store.set("showNotifications", v)} />
    </section>
    <section class="card">
      <div class="row">
        <div class="lbl"><b>{tr("groupReset")}</b><small>{tr("resetHint")}</small></div>
        <button class="btn" onclick={() => (asking = true)}><Icon name="undo" size={15} />{tr("resetSettings")}</button>
      </div>
    </section>
  {:else if store.section === "typing"}
    <section class="card">
      <h3 class="card-title"><Icon name="key" size={15} />{tr("groupKeys")}</h3>
      {#each [{ which: "search", label: "quickSearchKey", hint: "quickSearchKeyHint", value: st.searchHotkey, keys: searchKeys, state: app.status.search }, { which: "pause", label: "pauseKey", hint: "pauseKeyHint", value: st.pauseHotkey, keys: pauseKeys, state: app.status.pause }] as k (k.which)}
        {const ks = $derived(keyState(k.state))}
        {const which = $derived(k.which as "search" | "pause")}
        <div class="row col">
          <div class="lbl">
            <b>{tr(k.label as Key)}</b>
            <small>{tr(k.hint as Key)}</small>
          </div>
          <div class="keyrow">
            <div class="cap">
              <KeyCapture value={k.value} keys={k.keys} purpose={which} placeholder={tr("keyNone")} bad={keyError?.which === which || ks?.tone === "tone-bad"} onChange={(c, chk) => setAppKey(which, c, chk)} />
            </div>
            {#if k.value}
              <button class="btn" onclick={() => store.set(which === "search" ? "searchHotkey" : "pauseHotkey", "")}><Icon name="x" size={14} />{tr("keyClear")}</button>
            {/if}
          </div>
          {#if keyError?.which === which}
            <small class="tone-bad note">{tr(keyError.key)}</small>
          {:else if ks && k.value}
            <small class="note {ks.tone}">{tr(ks.key)}</small>
          {/if}
        </div>
      {/each}
    </section>
    <section class="card">
      <h3 class="card-title"><Icon name="expand" size={15} />{tr("groupTyping")}</h3>
      <Switch checked={st.undoBackspace} label={tr("undoBackspace")} hint={tr("undoBackspaceHint")} onchange={(v) => store.set("undoBackspace", v)} />
      <Switch checked={st.expandInRemote} label={tr("expandRemote")} hint={tr("expandRemoteHint")} onchange={(v) => store.set("expandInRemote", v)} />
      <div class="row col">
        <div class="lbl">
          <b>{tr("excludedApps")}</b>
          <small>{tr("excludedAppsHint")}</small>
        </div>
        <div class="apps">
          {#each st.excludedApps as a (a)}
            <span class="app-chip"><Icon name="ban" size={13} /><span class="mono">{a}</span><button aria-label={tr("remove")} {@attach tip(() => tr("remove"))} onclick={() => removeProgram(a)}><Icon name="x" size={12} /></button></span>
          {:else}
            <span class="hint">{tr("excludedEmpty")}</span>
          {/each}
          <div class="addwrap">
            <button class="btn sm" aria-haspopup="menu" aria-expanded={programsOpen} onclick={openPrograms}><Icon name="plus" size={14} />{tr("excludedAdd")}<Icon name="down" size={12} /></button>
            {#if programsOpen}
              <div class="ctx-backdrop" role="presentation" onmousedown={() => (programsOpen = false)}></div>
              <div class="ctx programs" role="menu">
                {#each programs as p (p.exe)}
                  <button role="menuitem" onclick={() => addProgram(p.exe)}><Icon name="app" size={15} hued /><span class="pexe mono">{p.exe}</span><span class="ptitle">{p.title}</span></button>
                {:else}
                  <p class="hint empty">{tr("excludedNoneOpen")}</p>
                {/each}
                <hr />
                <button role="menuitem" onclick={browseProgram}><Icon name="folder" size={15} hued />{tr("excludedBrowse")}</button>
              </div>
            {/if}
          </div>
        </div>
      </div>
    </section>
  {:else if store.section === "sync"}
    <SyncPage />
  {:else if store.section === "backup"}
    <section class="card">
      <h3 class="card-title"><Icon name="file" size={15} />{tr("groupData")}</h3>
      <div class="row">
        <div class="lbl"><b>{tr("exportTitle")}</b><small>{tr("exportHint")}</small></div>
        <button class="btn" onclick={() => (exporting = true)}><Icon name="upload" size={15} />{tr("exportTitle")}…</button>
      </div>
      <div class="row">
        <div class="lbl"><b>{tr("importTitle")}</b><small>{tr("importHint")}</small></div>
        <button class="btn" onclick={startImport}><Icon name="download" size={15} />{tr("importTitle")}…</button>
      </div>
      <div class="row">
        <div class="lbl"><b>{tr("resetUsage")}</b><small>{tr("resetUsageHint")}</small></div>
        <button class="btn" onclick={() => (usageAsk = true)}><Icon name="refresh" size={15} />{tr("resetUsage")}</button>
      </div>
      <div class="row">
        <div class="lbl"><b>{tr("aboutData")}</b><small class="mono path">{app.dataDir}</small></div>
        <div class="btns">
          <button class="btn" onclick={() => store.run("open_data_folder")}><Icon name="folder" size={15} />{tr("openDataFolder")}</button>
          <button class="btn" {@attach tip(() => tr("reloadSettings"))} aria-label={tr("reloadSettings")} onclick={reload}><Icon name="refresh" size={15} /></button>
        </div>
      </div>
    </section>
    <section class="card">
      <h3 class="card-title"><Icon name="clock" size={15} />{tr("autoBackups")}</h3>
      <p class="hint">{tr("autoBackupsHint")}</p>
      {#if backups && backups.length}
        <ul class="backups">
          {#each backups as b (b.path)}
            <li>
              <Icon name="archive" size={15} />
              <span class="when">{backupTime(b.at, store.lang)}</span>
              <span class="grow"></span>
              <button class="btn sm" onclick={() => (restoring = b)}><Icon name="undo" size={13} />{tr("restoreBackup")}</button>
            </li>
          {/each}
        </ul>
      {:else if backups}
        <p class="hint">{tr("noBackups")}</p>
      {/if}
    </section>
  {:else if store.section === "update"}
    {#if update.offer}
      <UpdateCard leave={() => (store.view = "main")} />
    {/if}
    <section class="card">
      <h3 class="card-title"><Icon name="update" size={15} />{tr("groupUpdates")}</h3>
      <div class="row">
        <div class="lbl">
          <b>{trf("aboutVersion", { v: update.status?.current ?? app.version })}</b>
          {#if checkLine}<small class={checkLine.tone}>{checkLine.text}</small>{/if}
        </div>
        <button class="btn" disabled={update.check === "checking"} onclick={() => update.checkNow()}>
          {#if update.check === "checking"}<span class="spin" aria-hidden="true"></span>{:else}<Icon name="refresh" size={15} />{/if}
          {update.check === "checking" ? tr("checking") : tr("checkUpdates")}
        </button>
      </div>
      <Switch checked={st.autoUpdateCheck} label={tr("autoCheck")} hint={tr("autoCheckHint")} onchange={(v) => store.set("autoUpdateCheck", v)} />
      <Switch checked={st.autoUpdateInstall} disabled={!st.autoUpdateCheck} label={tr("autoInstall")} hint={tr("autoInstallHint")} onchange={(v) => store.set("autoUpdateInstall", v)} />
    </section>
  {:else}
    <AboutCard name="FlexiKey" icon="keyboard" version={app.version} />
  {/if}
</SettingsFrame>

{#if exporting}
  <ExportDialog onClose={() => (exporting = false)} />
{/if}
{#if importing}
  <ImportDialog preview={importing} onClose={() => (importing = null)} />
{/if}
{#if restoring}
  <Dialog title={tr("restoreBackup")} icon="undo" onClose={() => (restoring = null)}>
    <p>{trf("restoreConfirm", { d: backupTime(restoring.at, store.lang) })}</p>
    {#if app.sync.state !== "off"}<p class="hint tone-warn"><Icon name="warning" size={13} /> {tr("replaceSynced")}</p>{/if}
    {#snippet actions()}
      <button class="btn" onclick={() => (restoring = null)}>{tr("cancel")}</button>
      <button class="btn primary" onclick={restore}>{tr("restoreBackup")}</button>
    {/snippet}
  </Dialog>
{/if}
{#if asking}
  <Dialog title={tr("resetSettings")} icon="undo" onClose={() => (asking = false)}>
    <p>{tr("resetAsk")}</p>
    <p class="hint">{tr("resetHint")}</p>
    {#snippet actions()}
      <button class="btn" onclick={() => (asking = false)}>{tr("cancel")}</button>
      <button class="btn danger" onclick={reset}>{tr("resetYes")}</button>
    {/snippet}
  </Dialog>
{/if}
{#if usageAsk}
  <Dialog title={tr("resetUsage")} icon="refresh" onClose={() => (usageAsk = false)}>
    <p>{tr("resetUsageHint")}</p>
    {#snippet actions()}
      <button class="btn" onclick={() => (usageAsk = false)}>{tr("cancel")}</button>
      <button class="btn primary" onclick={resetUsage}>{tr("resetUsage")}</button>
    {/snippet}
  </Dialog>
{/if}

<style>
  .card {
    gap: 2px;
  }
  .card-title {
    margin-bottom: 4px;
  }
  /* the on/off rows (Switch) breathe like the other rows */
  .card > :global(label.row) {
    padding: 8px 0;
  }
  .row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px 16px;
    padding: 10px 0;
  }
  .row.col {
    flex-direction: column;
    align-items: stretch;
  }
  .row.col .lbl {
    flex: none;
  }
  .lbl {
    display: flex;
    flex-direction: column;
    gap: 2px;
    flex: 1 1 200px;
    min-width: 0;
  }
  .lbl b {
    font-weight: 600;
  }
  .lbl small,
  .note {
    font-size: 12px;
    color: var(--muted);
    line-height: 1.4;
  }
  .lbl small.tone-ok,
  .note.tone-ok {
    color: var(--ok-text);
  }
  .lbl small.tone-bad,
  .note.tone-bad {
    color: var(--bad-text);
  }
  .note.tone-warn {
    color: var(--warn-text);
  }
  .path {
    overflow-wrap: anywhere;
    font-size: 11.5px;
  }
  .btns {
    display: flex;
    gap: 8px;
  }

  .keyrow {
    display: flex;
    gap: 8px;
    align-items: center;
  }
  .cap {
    flex: 0 1 360px;
    min-width: 0;
  }

  .apps {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
  }
  .app-chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    height: 30px;
    padding: 0 4px 0 10px;
    border-radius: 15px;
    box-shadow: var(--raised-sm);
    font-size: 12.5px;
  }
  .app-chip :global(svg) {
    color: var(--muted);
  }
  .app-chip button {
    width: 22px;
    height: 22px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    background: transparent;
    color: var(--muted);
  }
  .app-chip button:hover {
    color: var(--bad-text);
    background: color-mix(in srgb, var(--bad) 12%, transparent);
  }
  .addwrap {
    position: relative;
  }
  .programs {
    position: absolute;
    top: calc(100% + 6px);
    left: 0;
    width: 380px;
    max-height: 320px;
    overflow-y: auto;
    z-index: 60;
  }
  .programs .pexe {
    flex: none;
  }
  .programs .ptitle {
    flex: 1;
    min-width: 0;
    color: var(--muted);
    font-size: 12px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .programs .empty {
    padding: 8px 10px;
  }
  .ctx-backdrop {
    position: fixed;
    inset: 0;
    z-index: 55;
  }

  .backups {
    list-style: none;
    padding: 0;
    margin-top: 6px;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .backups li {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 6px 8px 6px 12px;
    border-radius: 11px;
    box-shadow: var(--inset-sm);
  }
  .backups li :global(svg) {
    color: var(--muted);
  }
  .when {
    font-variant-numeric: tabular-nums;
  }

  .spin {
    width: 13px;
    height: 13px;
    border-radius: 50%;
    border: 2px solid var(--accent);
    border-right-color: transparent;
    animation: spin 0.7s linear infinite;
  }
  @keyframes spin {
    to {
      transform: rotate(360deg);
    }
  }
</style>
