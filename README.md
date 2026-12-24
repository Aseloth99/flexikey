<div align="center">

# FlexiKey

**Expand short triggers into longer text and bind key combinations to actions, from the system tray.**

![License: MIT](https://img.shields.io/badge/license-MIT-blue)
![Platform: Windows](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D6)
![Built with Rust](https://img.shields.io/badge/built%20with-Rust-B7410E?logo=rust&logoColor=white)
![Tauri 2](https://img.shields.io/badge/Tauri-2-24C8DB?logo=tauri&logoColor=white)
![Svelte 5](https://img.shields.io/badge/Svelte-5-FF3E00?logo=svelte&logoColor=white)

English | [Türkçe](README.tr.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/flexikey-dark.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/flexikey-light.webp">
  <img src="docs/images/flexikey-dark.webp" alt="FlexiKey main window" width="860">
</picture>

</div>

FlexiKey is a Windows desktop app. Type a short trigger such as `@mail` and it becomes the text you saved, plain or
formatted, in every program. Record a key combination and it opens a website, starts a program, runs a system command,
types a text or sends other keys. The app lives in the system tray and can start with Windows.

Version 2 is a rewrite in Rust (Tauri 2 with a Svelte 5 interface). It reads the settings of version 1 as they are, so
an update keeps every hotkey, expansion and secret.

## Highlights

- Text expansion for plain and rich (HTML) text: type the trigger and press **Space**, or let it expand right away.
  Triggers follow how you type them (`sig`, `Sig`, `SIG`), with correct Turkish i/İ and ı/I.
- **Undo with Backspace**: press Backspace right after an expansion and the trigger you typed comes back.
- Variables: today's date in any format and with an offset, the time, the clipboard, where the cursor stops, and
  fill-in fields asked in a small form while expanding. In the lists they show as small tags.
- Six kinds of action per hotkey: open a website, open a file or folder, run a program, run a built-in system
  command (75 commands in ten groups), type a text (rich text and variables work here too), or send other keys.
- **Pause All** from the tray or with a hotkey of your own: nothing expands and no hotkey works until you resume;
  the tray icon turns grey meanwhile.
- **Quick Search**: find an expansion by its trigger or its text and type it, without remembering the trigger.
- Use counts on every card (with the last use in its tooltip) and a **Most Used** order next to your own
  drag-and-drop order.
- **Sync**: the same abbreviations on all your computers, through a folder of your own on OneDrive, Google Drive or your
  network. The later change wins, a deletion is a deletion everywhere, hotkeys only if you want; no server of ours.
- **Automatic backups** of the settings before changes, with a restore page in Settings.
- Secret text for passwords: never shown in the lists, notifications or log, stored encrypted for your Windows account.
- Programs without expansion (games, code editors) and remote desktop windows are left alone if you want.
- Two designs, **Neumorphic** and **Glass**, each in light, dark or system theme, with ten accent colors; Turkish and
  English interface.
- Backup and transfer of hotkeys, expansions and settings, with a preview that flags risky actions before import.
- Self-updating executable: the download is checked against the server's SHA-256 checksum, and the previous version comes
  back by itself if the new one fails to start.
- A command line for scripts and AI agents (`--cli`, JSON Lines).

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/flexikey-dark-cam.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/flexikey-light-cam.webp">
  <img src="docs/images/flexikey-dark-cam.webp" alt="The Glass design" width="860">
</picture>
</div>

## Features

### Text expansion

| Kind | Behaviour |
|---|---|
| Plain | The trigger is erased and the text typed as soon as you type the trigger and press **Space**. |
| Rich (HTML) | Keeps formatting such as bold, italic, underline and color. It is pasted through the clipboard; whatever was on the clipboard before (text, images, files) is put back afterwards and the restored copy stays out of the clipboard history. |

**Options per expansion.** *Match Capitalization*: `sig` gives the text as written, `Sig` capitalizes its first
letter and `SIG` gives it in capitals; addresses (e-mail, web) are never changed. *Expand Without Space*: the
trigger expands as soon as its last character is typed, but never in the middle of a word; a trigger that starts with a
mark (`;sig`) expands anywhere.

**Undo.** Right after an expansion, Backspace takes it back and leaves the trigger you typed (Settings → Typing → *Undo
With Backspace*, on by default). The key press itself never reaches the program, so a fast Backspace cannot leave half of the text behind.

**Variables.** *Insert Variable* in the expansion editor adds them; a live preview shows the current values.

| Variable | Gives |
|---|---|
| `{{date}}`, `{{tarih}}` | Today's date (`2026-12-18`, Turkish name: `18.12.2026`); a format such as `{{date:dddd, MMMM d, yyyy}}` uses the date letters `d dd ddd dddd M MM MMM MMMM yy yyyy`, with English or Turkish month and day names |
| `{{date+1}}`, `{{date-2w}}`, `{{date+1m}}` | A date shifted by days, weeks (`w`/`h`), months (`m`/`a`) or years (`y`) |
| `{{time}}`, `{{saat}}` | The current time (`HH:mm`, or a format such as `{{time:h:mm AP}}`) |
| `{{clipboard}}`, `{{pano}}` | The plain text on the clipboard |
| `{{cursor}}`, `{{imleç}}` | Where the cursor stops after the text is typed |
| `{{field:Name}}`, `{{alan:Ad}}` | A value asked in a small form while expanding; `{{field:Title=Mr\|Ms}}` offers choices, `{{field:City=Ankara}}` a default. Cancel types the trigger back. |

Unknown `{{...}}` text stays as it is, and secret texts never use variables. Turning off *Fill In Variables* types the
braces as they are. Clipboard text is capped at 10,000
characters, and text with line breaks is pasted instead of typed, so chat programs don't send on each Enter.

**Quick Search.** From the tray menu or a hotkey you assign (Settings → Typing; suggested: Ctrl+Shift+Space). The best
match comes first (start of a trigger, then inside a trigger, then the text), Turkish letters match their plain forms,
and secret values are neither shown nor searched. **Enter** types the choice into the window you were typing in.

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/flexikey-dark-hizli-arama.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/flexikey-light-hizli-arama.webp">
  <img src="docs/images/flexikey-dark-hizli-arama.webp" alt="Quick Search over the expansions" width="620">
</picture>
</div>

**Secret (password).** Tick it on a text hotkey or a plain expansion. The value is typed like any other text, but the
list shows dots, notifications say only that a secret was typed, and the log never holds it. The settings file stores it
encrypted with Windows DPAPI, bound to your user account. A settings file opened by another account keeps the encrypted
values untouched and lists those items as locked. Exporting asks whether secret values may be written as plain text;
answering No leaves those items out.

**Privacy of typing.** FlexiKey keeps only the last few typed characters (at most the longest trigger plus one) and nothing
at all while there are no expansions; after a pause of more than two seconds a new word starts. **Enter** and **Tab**
never expand a trigger.

### Hotkey actions

| Action | What it does |
|---|---|
| Open Website | Opens a URL in the default browser (`https://` is added when missing). |
| Open File/Folder | Opens a file or folder with its default application. |
| Run Program | Starts a program; the value can include arguments. |
| System Command | One of 75 built-in commands: power, screen, apps, media, volume, windows and desktops, browsers, browser navigation, quick-access folders, text editing. |
| Type Text | Types a text (plain or rich, variables included) into the focused window. |
| Send Keyboard Shortcut | Sends another key combination. |

Shut down, restart, sign out and empty recycle bin always ask first (the default answer is **No**). Imported hotkeys
are previewed first, and destructive commands, program launches and custom command lines are flagged.

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/flexikey-dark-genisletme.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/flexikey-light-genisletme.webp">
  <img src="docs/images/flexikey-dark-genisletme.webp" alt="The expansion editor with its live preview" width="860">
</picture>
</div>

### Application

| Area | Details |
|---|---|
| Lists | Two tabs (Text Expansions, Hotkeys) of cards with keycap-style keys; a card "presses" when it fires. Search, multiple selection, drag-and-drop order or Most Used. A deleted item can be brought back from the notice that follows. |
| Tray | Closing the window keeps the app in the tray. A click on the icon opens the window; the menu offers Show/Hide, Settings, Pause All, Quick Search, Reload, Theme and Exit. |
| Single instance | Starting a second copy brings the window of the first one forward. |
| Start at Login | A value under `HKCU\...\Run` (with `--minimized` when Start Minimized is on). |
| Settings | General (language, design, theme, accent, start options, notifications), Typing (undo, Quick Search and Pause All hotkeys, programs without expansions, remote desktop windows, use counts), Backup (export, import, automatic backups), Sync (the folder, the other computers, hotkeys too), Updates, About. |

## Installation

**Official binary.** Download `FlexiKey.exe` from [macik.com.tr](https://macik.com.tr). It is a single file and needs no
installer. Put it in a folder you can write to (for example the Desktop) so that updates can replace it. It needs the
Microsoft Edge WebView2 Runtime, which Windows 10 and 11 already have.

Each [GitHub release](https://github.com/Aseloth99/flexikey/releases/latest) also carries an exe built from this
repository's source at that version's tag. It takes its updates from the same channel as the official build.

**Unattended install:** the same exe saved as `FlexiKey-Katılımsız.exe` (any file name containing "Katılımsız" or
"Katilimsiz" works) installs FlexiKey for the current user when opened, without questions or administrator rights: it
goes to `%LOCALAPPDATA%\Programs\FlexiKey`, gets Start menu and desktop shortcuts and an entry in Settings > Apps, where it
can be removed (or `FlexiKey.exe --kaldir`, with `--sessiz` for a silent removal). Under any other name the exe runs as a
portable app.

A window that runs as administrator only receives your hotkeys and expansions when FlexiKey also runs as administrator.

Where things are stored:

| What | Where |
|---|---|
| Settings | `%APPDATA%\FlexiKey\config.json` (the previous good copy is kept as `config.json.bak`; the same file as version 1) |
| Automatic backups | `%APPDATA%\FlexiKey\backups\` |
| Use counts | `%APPDATA%\FlexiKey\usage.json` |
| Log | `%APPDATA%\FlexiKey\flexikey.log` (never holds typed or secret text) |
| Previous version after an update | `%LOCALAPPDATA%\FlexiKey\update\` until the new one has run for a minute |

## Usage

**Create a text expansion**

1. On the **Text Expansions** tab click **New Expansion** (`Ctrl+N`).
2. Enter a trigger such as `@mail` and the text to insert (formatting and variables are welcome).
3. Save (`Ctrl+Enter`). In any program, type the trigger and press **Space**.

**Create a hotkey**

1. On the **Hotkeys** tab click **New Hotkey** (`Ctrl+N`).
2. Click the key box and press the combination you want, for example `Ctrl+Shift+M`.
3. Choose the action and fill in its value, then save. The hotkey works immediately.

### Keyboard shortcuts of the window

| Keys | Action |
|---|---|
| `Ctrl+N` | New item on the current tab |
| `Ctrl+F` | Search the list |
| `Ctrl+A` | Select all cards |
| `Enter` | Edit the focused card |
| `Delete` | Delete the selected cards (they can be brought back from the notice) |
| `Esc` | Close a menu, clear the selection, then the search |
| `Ctrl+Enter` | Save in an editor (`Esc` closes an editor without changes) |
| `Ctrl+Shift+V` | In the text editor: paste without formatting |

## Updates and announcements

FlexiKey checks `https://macik.com.tr/api/updates/check` shortly after start-up and every four hours (turn it off in
Settings → Updates, or press **Check for Updates** there).
The request carries the app's name and its version, nothing else. When a newer version exists, an **Update · vX** pill
appears in the title bar and at the top of the tray menu; it opens a window with the version, the size and the notes.

- The download address must use `https` and belong to `macik.com.tr`; the file must be a Windows program for this CPU and
  match the SHA-256 checksum the server sends.
- The running exe is replaced in place and the app restarts (open if the window was open, in the tray otherwise). If the
  new version fails to start twice, the previous one comes back and that version is not offered again.
- With **Install Updates Automatically** on (the default), an update is installed by itself while the app is idle, and
  only with a checksum.
- The folder of the exe must be writable (a Desktop folder works; Program Files does not).

The server can also send an announcement: one line at the top of the window, plain text, gone for good once dismissed.

## Command line (for scripts and AI)

`FlexiKey.exe --cli <command> [options]` lists, adds, removes, exports and imports expansions and hotkeys without opening
a window: no tray icon, no notifications, no update check, no keyboard hook, no typing, no clipboard. It also works while
FlexiKey is open, which then reloads the change within about a second.

Every line on stdout is one JSON object: progress lines `{"event":"progress",...}` and, last, exactly one result,
`{"ok":true,...}` or `{"ok":false,"error":{"code":"...","message":"..."}}`. Exit codes: `0` success, `1` the job failed,
`2` wrong command, option or value. `--result FILE` also writes the result to a file.

| Command | What it does |
| --- | --- |
| `list` | Expansions and hotkeys with `id`, `enabled` and their text or action (`--kind expansions` or `--kind hotkeys`) |
| `add-expansion --trigger TEXT --text TEXT` | Adds a text expansion. `--text-stdin` reads the text from stdin; `--secret` saves it as a secret item |
| `remove --id ID` | Removes an item by the `id` from `list` (`expansion:<trigger>` or `hotkey:<shortcut>`) |
| `export --out FILE` | Writes the expansions and hotkeys to an export file, without secret items |
| `import FILE` | Adds the items of an export file that are not there yet. `--allow-risky` also imports hotkeys that start programs, open files, run custom commands, or shut down, restart, sign out or empty the recycle bin |
| `status` | Whether FlexiKey is running, the settings file, and how many items there are |
| `help [command]` | Every command, option and example, as JSON |
| `version` | The app version |

```powershell
PS> .\FlexiKey.exe --cli add-expansion --trigger /sig --text "Best regards" | ConvertFrom-Json | Select-Object ok
   ok
   --
 True
PS> Get-Content password.txt | .\FlexiKey.exe --cli add-expansion --trigger /pw --secret --text-stdin
```

Secret values never appear in any output. Prefer `--text-stdin` for secrets, because a `--text` value is visible in the
process list and in the shell history. Non-ASCII characters on stdout are written as `\uXXXX` escapes, so Windows
PowerShell 5.1 reads them correctly. In Git Bash, write `//sig` for a trigger that starts with `/`.

## Building from source

Requirements: Windows 10 or 11, [Rust](https://rustup.rs) (the toolchain is pinned in `rust-toolchain.toml`; rustup
installs it by itself), [Node.js](https://nodejs.org) 22 or newer.

```powershell
git clone https://github.com/Aseloth99/flexikey.git
cd flexikey
npm ci
npm run build
cargo build --release -p flexikey --features custom-protocol
```

The program is `target\release\flexikey.exe`. For development, `npm run tauri dev` starts the interface with live reload;
`npm run dev` alone serves the interface in a browser with sample data. A development build never updates itself.

Tests:

```powershell
cargo test --workspace
cargo clippy --workspace --all-targets
npm run check
npm test
cargo run -p fk-win --example clip_isolated
```

`cargo test` never types, never touches the clipboard and never changes your settings; the tests of the Windows layer use
harmless keys. The clipboard round trip runs on a private window station of its own (the last command), so your
clipboard stays as it is.

## Architecture

```
flexikey/
├── crates/
│   ├── fk-core/       pure logic, no Windows calls: settings model, records, shortcut grammar, variables,
│   │                  case matching, word tracker and trigger index, Quick Search ranking, import/export,
│   │                  the 75 system commands, backups, use counts
│   ├── fk-win/        Windows layer: keyboard hook, key names, SendInput, clipboard (CF_HTML, snapshot and
│   │                  restore), RegisterHotKey, DPAPI, atomic settings file, foreground window, system commands,
│   │                  hook watchdog
│   └── fk-engine/     the engine thread: decides on every key, types, pastes and undoes expansions, runs actions
├── src-tauri/         the app: windows, tray, popups (Quick Search, fill-in form, confirmation), notifications,
│                      updater, unattended install, start at login, --cli
├── src/               Svelte 5 interface: main window, editors, settings, popups, tray menu; app.css (Neumorphic)
│                      and glass.css (Glass)
├── tests/             tests of the interface logic (node --test)
└── docs/              README images and the icon generator (make_icons.py)
```

The keyboard hook only forwards key events to the engine thread and returns at once; it holds a key back only for a
hotkey that Windows cannot register (lock keys and the like) and to undo an expansion. Everything the engine types is tagged, so FlexiKey never reacts to its own keys.

## License

[MIT](LICENSE) © 2026 Mustafa Açık
