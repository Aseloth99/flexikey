<script lang="ts">
  /** Settings: a side menu of six pages; every change applies and is saved at once (store.set). */
  import Icon from "./Icon.svelte";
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
  import { store, SECTIONS, type Section } from "./store.svelte";
  import { ACCENTS, ACCENT_ORDER, DESIGNS, LANG_PREFS, THEME_MODES, langChoiceLabel } from "./prefs";
  import { backupTime, baseName } from "./format";
  import { tip } from "./tip.svelte";
  import { tr, trf, tx } from "./tr";
  import { call, errorKey } from "./backend";

  const app = $derived(store.app!);
  const st = $derived(store.settings!);

  const SECTION: Record<Section, { key: Key; icon: string }> = {
    general: { key: "secGeneral", icon: "gear" },
    typing: { key: "secExpansion", icon: "keyboard" },
    sync: { key: "secSync", icon: "refresh" },
    backup: { key: "secBackup", icon: "archive" },
    update: { key: "secUpdates", icon: "update" },
    about: { key: "secAbout", icon: "info" },
  };
  const THEME_KEY: Record<string, Key> = { system: "themeSystem", dark: "themeDark", light: "themeLight" };
  const DESIGN_KEY: Record<string, Key> = { neumorphic: "designNeu", glass: "designGlass" };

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
  let resetAsk = $state(false);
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
    resetAsk = false;
    await store.run("reset_usage");
    await store.refresh();
    store.say("success", tr("resetUsageDone"));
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

<div class="settings">
  <nav class="side" aria-label={tr("settings")}>
    {#each SECTIONS as sec (sec)}
      <button class={{ on: store.section === sec }} aria-current={store.section === sec ? "page" : undefined} onclick={() => (store.section = sec)}>
        <Icon name={SECTION[sec].icon} size={16} hued />
        <span>{tr(SECTION[sec].key)}</span>
      </button>
    {/each}
    <span class="grow"></span>
    <p class="ver">FlexiKey {app.version}</p>
  </nav>

  <div class="pages">
    {#if store.section === "general"}
      <section class="card">
        <h3 class="card-title"><Icon name="palette" size={15} />{tr("groupLook")}</h3>
        <div class="row">
          <div class="lbl"><b>{tr("language")}</b></div>
          <div class="seg">
            {#each LANG_PREFS as l (l)}
              <button class={{ on: st.language === l }} onclick={() => store.set("language", l)}>{langChoiceLabel(l, tr("langAuto"), store.systemLang)}</button>
            {/each}
          </div>
        </div>
        <div class="row">
          <div class="lbl"><b>{tr("theme")}</b></div>
          <div class="seg">
            {#each THEME_MODES as m (m)}
              <button class={{ on: st.theme === m }} onclick={() => store.set("theme", m)}>
                <Icon name={m === "system" ? "monitor" : m === "dark" ? "moon" : "sun"} size={13} />&nbsp;{tr(THEME_KEY[m])}
              </button>
            {/each}
          </div>
        </div>
        <div class="row col">
          <div class="lbl">
            <b>{tr("design")}</b>
            <small>{tr("designHint")}</small>
          </div>
          <div class="designs" role="radiogroup" aria-label={tr("design")}>
            {#each DESIGNS as d (d)}
              <button class={[`design ${d}`, { on: store.design === d }]} role="radio" aria-checked={store.design === d} onclick={() => store.set("design", d)}>
                <span class="mini {d}" aria-hidden="true">
                  <i class="m-card"><i class="m-cap"></i><i class="m-cap"></i><i class="m-line"></i></i>
                  <i class="m-card small"><i class="m-line"></i></i>
                </span>
                <span class="dname">{#if store.design === d}<Icon name="check" size={13} />{/if}{tr(DESIGN_KEY[d])}</span>
              </button>
            {/each}
          </div>
        </div>
        <div class="row col">
          <div class="lbl"><b>{tr("accent")}</b></div>
          <div class="swatches" role="radiogroup" aria-label={tr("accent")}>
            {#each ACCENT_ORDER as a (a)}
              <button
                class={["sw", { on: store.accent === a }]}
                role="radio"
                aria-checked={store.accent === a}
                aria-label={tr(`accent_${a}` as Key)}
                {@attach tip(() => tr(`accent_${a}` as Key))}
                style:--c={ACCENTS[a][store.theme].accent}
                onclick={() => store.set("accent", a)}
              >{#if store.accent === a}<Icon name="check" size={14} />{/if}</button>
            {/each}
          </div>
        </div>
      </section>
      <section class="card">
        <h3 class="card-title"><Icon name="rocket" size={15} />{tr("groupStart")}</h3>
        <Switch checked={st.autostart} label={tr("startAtLogin")} hint={tr("startAtLoginHint")} onchange={(v) => store.set("autostart", v)} />
        <Switch checked={st.startMinimized} label={tr("startMinimized")} hint={tr("startMinimizedHint")} onchange={(v) => store.set("startMinimized", v)} />
        <Switch checked={st.showNotifications} label={tr("showNotifications")} hint={tr("showNotificationsHint")} onchange={(v) => store.set("showNotifications", v)} />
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
          <button class="btn" onclick={() => (resetAsk = true)}><Icon name="refresh" size={15} />{tr("resetUsage")}</button>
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
      <section class="card about">
        <span class="biglogo" aria-hidden="true"><Icon name="keyboard" size={34} /></span>
        <h2>FlexiKey</h2>
        <p class="sub">{tr("appSub")}</p>
        <p class="muted">{trf("aboutVersion", { v: app.version })}</p>
        <p class="desc">{tr("aboutText")}</p>
        <div class="btns">
          <button class="btn" onclick={() => call("open_link", { url: "https://macik.com.tr" })}><Icon name="globe" size={15} />{tr("aboutWebsite")}</button>
        </div>
        <p class="hint">{tr("aboutLicense")}</p>
      </section>
    {/if}
  </div>
</div>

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
{#if resetAsk}
  <Dialog title={tr("resetUsage")} icon="refresh" onClose={() => (resetAsk = false)}>
    <p>{tr("resetUsageHint")}</p>
    {#snippet actions()}
      <button class="btn" onclick={() => (resetAsk = false)}>{tr("cancel")}</button>
      <button class="btn primary" onclick={resetUsage}>{tr("resetUsage")}</button>
    {/snippet}
  </Dialog>
{/if}

<style>
  .settings {
    flex: 1;
    min-height: 0;
    display: flex;
    gap: 18px;
    padding: 6px 22px 0;
  }
  .side {
    flex: none;
    width: 196px;
    display: flex;
    flex-direction: column;
    gap: 4px;
    padding: 8px;
    margin-bottom: 18px;
    border-radius: 18px;
    box-shadow: var(--inset-sm);
  }
  .side button {
    display: flex;
    align-items: center;
    gap: 10px;
    height: 38px;
    padding: 0 12px;
    border-radius: 11px;
    background: transparent;
    color: var(--muted);
    font-weight: 600;
    text-align: left;
    transition:
      color 0.15s,
      box-shadow 0.15s;
  }
  .side button:hover:not(.on) {
    color: var(--text);
  }
  .side button.on {
    color: var(--text);
    background: var(--bg);
    box-shadow: var(--raised-sm);
  }
  .side button.on :global(svg) {
    color: var(--accent-text);
  }
  .ver {
    font-size: 11.5px;
    color: var(--muted);
    padding: 6px 12px;
  }
  .grow {
    flex: 1;
  }
  .pages {
    flex: 1;
    min-width: 0;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 18px;
    padding: 2px 4px 24px;
  }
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
  .seg button {
    display: inline-flex;
    align-items: center;
  }
  .path {
    overflow-wrap: anywhere;
    font-size: 11.5px;
  }
  .btns {
    display: flex;
    gap: 8px;
  }

  /* the two designs, drawn small */
  .designs {
    display: flex;
    gap: 14px;
    flex-wrap: wrap;
  }
  .design {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 8px 8px 10px;
    border-radius: 16px;
    box-shadow: var(--raised-sm);
    background: var(--bg);
    transition: box-shadow 0.15s;
  }
  .design.on {
    box-shadow:
      var(--inset-sm),
      inset 0 0 0 2px color-mix(in srgb, var(--accent) 65%, transparent);
  }
  .dname {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 5px;
    font-size: 12.5px;
    font-weight: 600;
  }
  .design.on .dname {
    color: var(--accent-text);
  }
  .mini {
    position: relative;
    display: flex;
    gap: 8px;
    align-items: flex-start;
    width: 150px;
    height: 78px;
    padding: 12px;
    border-radius: 11px;
    overflow: hidden;
  }
  .mini.neumorphic {
    background: var(--mini-bg);
  }
  .mini.glass {
    background:
      radial-gradient(70px 60px at 0% 0%, rgba(120, 168, 255, 0.55), transparent 70%),
      radial-gradient(70px 60px at 100% 100%, rgba(108, 222, 190, 0.5), transparent 70%),
      radial-gradient(60px 50px at 100% 0%, rgba(190, 154, 255, 0.45), transparent 70%),
      var(--mini-bg);
  }
  .settings {
    --mini-bg: #e0e0e0;
    --mini-hi: #ffffff;
    --mini-lo: #bdbdbd;
  }
  :global(:root[data-theme="dark"]) .settings {
    --mini-bg: #2a2a2a;
    --mini-hi: #363636;
    --mini-lo: #1b1b1b;
  }
  .m-card {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
    align-content: flex-start;
    width: 78px;
    height: 54px;
    padding: 7px;
    border-radius: 8px;
  }
  .m-card.small {
    width: 36px;
    height: 36px;
  }
  .mini.neumorphic .m-card {
    background: var(--mini-bg);
    box-shadow:
      3px 3px 6px var(--mini-lo),
      -3px -3px 6px var(--mini-hi);
  }
  .mini.glass .m-card {
    background: linear-gradient(150deg, rgba(255, 255, 255, 0.55), rgba(255, 255, 255, 0.22));
    box-shadow:
      inset 0 0 0 1px rgba(255, 255, 255, 0.6),
      0 4px 10px -4px rgba(0, 0, 0, 0.3);
  }
  :global(:root[data-theme="dark"]) .mini.glass .m-card {
    background: linear-gradient(150deg, rgba(255, 255, 255, 0.14), rgba(255, 255, 255, 0.05));
    box-shadow:
      inset 0 0 0 1px rgba(255, 255, 255, 0.14),
      0 4px 10px -4px rgba(0, 0, 0, 0.6);
  }
  .m-cap {
    width: 16px;
    height: 14px;
    border-radius: 4px;
    background: var(--accent);
    opacity: 0.85;
  }
  .m-line {
    width: 100%;
    height: 5px;
    border-radius: 3px;
    background: color-mix(in srgb, var(--text) 28%, transparent);
  }

  .swatches {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
  }
  .sw {
    width: 34px;
    height: 34px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    background: var(--c);
    color: #141414;
    box-shadow:
      var(--raised-sm),
      inset 0 0 0 3px color-mix(in srgb, white 25%, transparent);
    transition: transform 0.12s;
  }
  .sw:hover {
    transform: scale(1.08);
  }
  .sw.on {
    box-shadow:
      0 0 0 3px var(--bg),
      0 0 0 5px var(--c);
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

  .about {
    align-items: center;
    text-align: center;
    gap: 8px;
    padding: 28px 18px;
  }
  .biglogo {
    width: 64px;
    height: 64px;
    border-radius: 20px;
    display: grid;
    place-items: center;
    color: var(--accent-text);
    box-shadow: var(--raised);
    margin-bottom: 6px;
  }
  .about h2 {
    font-size: 20px;
  }
  .about .sub {
    font-weight: 600;
    color: var(--accent-text);
  }
  .about .desc {
    max-width: 460px;
    line-height: 1.5;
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
