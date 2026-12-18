<div align="center">

# FlexiKey

**Bind key combinations to actions and expand short triggers into longer text, from the system tray.**

![License: MIT](https://img.shields.io/badge/license-MIT-blue)
![Platform: Windows](https://img.shields.io/badge/platform-Windows-0078D6)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![GUI: PyQt6](https://img.shields.io/badge/GUI-PyQt6-41CD52)

English | [Türkçe](README.tr.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/flexikey-dark.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/flexikey-light.webp">
  <img src="docs/images/flexikey-dark.webp" alt="FlexiKey main window with the shortcut list" width="860">
</picture>

</div>

FlexiKey is a Windows desktop app built with PyQt6. You record a key combination, pick what it should do, and the
shortcut works in every application. A second tab turns short triggers such as `@mail` into longer text, either plain or
formatted. The app lives in the system tray and can start with Windows.

## Highlights

- Six kinds of action per shortcut: open a website, open a file or folder, run a program, run a built-in system
  command, type a text, or send another key combination.
- Built-in system commands in ten groups (power, screen, apps, media, volume, windows and desktops, browsers, browser
  navigation, quick-access folders, text editing). Commands that cannot be undone ask for confirmation first.
- Text expansion for plain text and for rich (HTML) text, triggered by typing the trigger and pressing **Space**, or
  right away without Space if you want. Triggers adapt to how you type them (`sig`, `Sig`, `SIG`), with correct Turkish
  i/İ and ı/I.
- Variables in expansions: today's date in any format and with an offset, the time, the clipboard, where the cursor
  stops, and fill-in fields asked in a small form while expanding.
- Quick Search (tray menu, or a shortcut you assign): find an expansion by its trigger or text and insert it, without remembering the trigger.
- Programs without expansion: pick programs (games, code editors) where triggers are left alone.
- Secret text for passwords: the value never shows in the lists, notifications or log, and the settings file holds it encrypted.
- Backup and transfer of shortcuts, expansions and settings, with a preview that flags risky actions before import.
- Light, dark or system theme, ten accent colors, Turkish and English interface.
- Settings are written atomically; a damaged settings file is set aside and the last good copy is restored.
- Self-updating executable: the download is checked against the SHA-256 checksum the server provides, and the old version
  is restored automatically if the new one fails to start.
- Windows is the primary platform. The macOS and Linux code paths exist and are unit tested, but they have never been
  run on real machines, so treat them as experimental.

## Features

### Shortcut actions

| Action | What it does |
|---|---|
| Open Website | Opens a URL in the default browser (`https://` is added when missing). |
| Open File/Folder | Opens a file or folder with its default application. |
| Run Program | Starts a program; the value can include arguments. |
| System Command | Runs one of the built-in commands, for example task manager, screenshot, volume, media keys, virtual desktops, window snapping, lock, sleep. |
| Type Text | Types a text into the focused window. |
| Send Keyboard Shortcut | Sends another key combination. |

Shut down, restart, sign out and empty recycle bin always show a confirmation dialog (the default button is **No**).
Imported shortcuts are previewed first, and destructive commands, program launches and custom command lines are flagged.

### Text expansion

| Kind | Behaviour |
|---|---|
| Plain | The trigger is erased and replaced by the text as soon as you type the trigger and press **Space**. |
| Rich (HTML) | Keeps formatting such as bold, italic, underline and color. The formatted text is pasted through the clipboard; your previous clipboard contents are restored afterwards. If pasting fails, plain text is typed instead. |

**Options per expansion.** *Match Typed Capitalization* (on for new plain expansions with a lowercase trigger): `sig`
gives the text as written, `Sig` capitalizes its first letter and `SIG` gives it in capitals; Turkish i/İ and ı/I are
converted correctly. *Expand Without Waiting for Space*: the trigger expands as soon as its last character is typed, but
never in the middle of a word; after moving the cursor or a pause, a trigger that starts with a letter waits for a typed
space or punctuation mark first, while one that starts with a mark (`;sig`) expands anywhere. Expansions saved by earlier
versions keep their exact behaviour until you change them.

**Variables.** *Insert Variable* in the expansion editor adds them, and a preview line shows the current values.

| Variable | Gives |
|---|---|
| `{{date}}`, `{{tarih}}` | Today's date (`2026-12-18`, Turkish name: `18.12.2026`); a format such as `{{date:dddd, MMMM d, yyyy}}` uses Qt date letters, with English or Turkish month and day names |
| `{{date+1}}`, `{{date-2w}}`, `{{date+1m}}` | A date shifted by days, weeks (`w`/`h`), months (`m`/`a`) or years (`y`) |
| `{{time}}`, `{{saat}}` | The current time (`HH:mm`, or a format such as `{{time:h:mm AP}}`) |
| `{{clipboard}}`, `{{pano}}` | The plain text on the clipboard |
| `{{cursor}}`, `{{imleç}}` | Where the cursor stops after the text is typed |
| `{{field:Name}}`, `{{alan:Ad}}` | A value asked in a small form while expanding; `{{field:Title=Mr\|Ms}}` offers choices, `{{field:City=Ankara}}` a default. Cancel types the trigger back. |

Unknown `{{...}}` text stays as it is, and secret texts never use variables. Turning off *Fill In Variables* (shown
when the text has variables) types the braces as they are. Clipboard text is capped at 10,000 characters, and clipboard
text with line breaks is pasted instead of typed, so chat programs don't send on each Enter.

**Quick Search.** **Quick Actions → Quick Search** in the tray menu opens a search box over all expansions; you can also
assign a shortcut in Settings → Text Expansion (off by default; Ctrl+Alt combinations get a warning because they can
clash with characters typed with AltGr). The best match comes first (start of a trigger, then inside a trigger, then
the text), Turkish letters match their plain forms, secret values are neither shown nor searched. **Enter** inserts the
choice into the window you were typing in (from the tray: the program you used last). A shortcut already taken by
another program is reported, not stolen, and one of your own shortcuts with the same keys wins.

**Programs without expansion.** In Settings → Text Expansion, pick programs from the open windows or browse for an
`.exe`; while one of them is in front, triggers are left as typed. Remote desktop windows are handled on the same page.

**Secret (password).** Tick it on a text shortcut or a plain expansion for a password or any other value that must not be seen. The value is typed like any other text, but the list shows dots, notifications say only that a secret was typed, and the log never holds it. In the dialog it is a dotted line with a Show button. On Windows the settings file stores it encrypted with DPAPI, bound to your user account (on other systems it is stored as plain text and only hidden in the interface). A settings file opened by another account keeps the encrypted values untouched and lists the items as unreadable. Exporting asks whether the secret values may be written to the file as plain text; answering No leaves those items out.

Pressing **Enter** never expands a trigger; it only ends the word. For rich triggers FlexiKey keeps a short buffer of the
typed characters. The buffer is only kept while rich triggers exist, it is discarded after five seconds without typing, and
it is not filled while a classic Windows password box has focus. Password fields drawn by browsers or by UWP, WPF and
Electron apps cannot be detected, so the timeout is the real safeguard.

### Application

| Area | Details |
|---|---|
| Shortcut list | Add, edit, delete, enable or disable single entries, refresh. Edit, Toggle and Delete stay disabled until an entry is selected, and a tooltip says what to do. |
| Tray | Closing the window sends the app to the tray. A single click on the tray icon opens the window; the context menu offers Show/Hide, Settings, Theme, Language, Quick Actions (disable all shortcuts temporarily, reload the configuration) and Exit. |
| Single instance | Starting a second copy raises the window of the first one. |
| Start at Login | Writes a value under `HKCU\...\Run` (with `--minimized` when Start Minimized is on). It is on by default in the first run of a built executable and can be turned off in Settings. |
| Notifications | Desktop notifications are optional (Settings, off by default) and use the system notification path. |
| Settings | Theme, accent color, language, Start Minimized to System Tray, Start at Login, desktop notifications, Text Expansion (Quick Search shortcut, programs without expansion, remote desktop sessions), update options, Backup & Export. |

## Installation

**Official binary.** Download `FlexiKey.exe` from [macik.com.tr](https://macik.com.tr). It is a single file and needs no
installer. Put it in a folder you can write to (for example the Desktop) so that in-app updates can replace it.

Each [GitHub release](https://github.com/Aseloth99/flexikey/releases/latest) also carries an exe built from this repository's source at that version's tag. It takes its updates from the same channel as the official build.

**Unattended install:** the same exe saved as `FlexiKey-Katılımsız.exe` (any file name containing "Katılımsız" or "Katilimsiz" works) installs FlexiKey for the current user when opened, without questions or administrator rights: it goes to `%LOCALAPPDATA%\Programs\FlexiKey`, gets Start menu and desktop shortcuts and an entry in Settings > Apps, where it can be removed (or `FlexiKey.exe --kaldir`, with `--sessiz` for a silent removal). Under any other name the exe runs as a portable app.

**From source.** Requires Windows and Python 3.12 (the version the project is developed and tested with).

```powershell
git clone https://github.com/Aseloth99/flexikey.git
cd flexikey
py -3.12 -m pip install -r requirements.txt
py -3.12 main.py
```

Add `--minimized` to start in the tray. A window that runs as administrator only receives your shortcuts when FlexiKey
also runs as administrator. Updates cannot be installed automatically when running from source.

Where things are stored on Windows:

| What | Where |
|---|---|
| Settings | `%APPDATA%\FlexiKey\config.json` (the previous good copy is kept as `config.json.bak`) |
| Logs and crash log | `%LOCALAPPDATA%\FlexiKey\logs\` |
| Initial settings | A `config.json` next to the executable (or in the working directory) is read once, on the first start, when no user settings exist. |

## Usage

**Create a shortcut**

1. Click **Add Shortcut** (`Ctrl+N`).
2. Click the shortcut box and press the key combination you want, for example `Ctrl+Shift+M`.
3. Choose the action type and fill in its value.
4. Save. The shortcut is active immediately.

**Create a text expansion**

1. Open the **Text Expansion** tab and click **Add Expansion** (`Ctrl+Shift+N`).
2. Enter a trigger such as `@mail` or `/addr` and the text to insert (formatted text is supported).
3. In any application, type the trigger and press **Space**.

### Keyboard shortcuts of the app

| Keys | Action |
|---|---|
| `Ctrl+N` | New shortcut |
| `Ctrl+Shift+N` | New text expansion |
| `Ctrl+,` | Settings |
| `F1` | User guide |
| `Space` | Enable or disable the selected entry (while the list has focus) |
| `Ctrl+Q` | Quit the app (`Alt+F4` only closes the window; the app keeps running in the tray) |
| `Ctrl+Shift+V` | In the expansion editor: paste without formatting |

## Updates and announcements

FlexiKey checks `https://macik.com.tr/api/updates/check` once a day (turn it off in Settings, or press **Check for
Updates** there for an immediate check). When a newer version exists, an **Update · vX** pill appears in the title bar and at the top of the tray
menu. It opens a window with the version, the download size and the release notes.

- **Update Now** downloads the package, verifies its SHA-256 checksum, replaces the running executable and restarts the
  app (open if the window was open, in the tray otherwise). If the server sends no checksum, the download still proceeds
  and a warning is written to the log.
- The download address must use `https` and belong to `macik.com.tr` or one of its subdomains.
- The old executable is kept as `.old` until the new version has run successfully. If the new version fails to start twice,
  the old one is restored and that version is not offered again.
- With **Check for Updates Automatically** and **Install Updates Automatically** on (both are on by default), the app
  installs an update by itself while it is not in use. This only happens when the server supplies a valid checksum.
- An update that the server marks as mandatory is downloaded and installed in the background without asking.
- The application folder must be writable (a Desktop folder works; Program Files does not).

The server can also send an announcement. It appears as a single line at the top of the window as plain text, can be
dismissed with the close button, and is not shown again once dismissed.

## Command line (for scripts and AI)

`FlexiKey.exe --cli <command> [options]` lists, adds, removes, exports and imports shortcuts and text expansions without opening a window: no tray icon, no notifications, no update check. It never installs the keyboard hook, registers shortcuts, types text or touches the clipboard. It also works while FlexiKey is open. From source: `python main.py --cli <command>`.

Every line on stdout is one JSON object: progress lines `{"event":"progress",...}` and, last, exactly one result, `{"ok":true,...}` or `{"ok":false,"error":{"code":"...","message":"..."}}`. Keys are English. Exit codes: `0` success, `1` the job failed, `2` wrong command, option or value. `--result FILE` also writes the result to a JSON file.

| Command | What it does |
| --- | --- |
| `list` | Shortcuts and expansions with `id`, `enabled` and their text or action. `--kind expansions` or `--kind hotkeys` lists only one kind |
| `add-expansion --trigger TEXT --text TEXT` | Adds a text expansion. `--text-stdin` reads the text from stdin; `--secret` saves it as a secret item (encrypted, never shown) |
| `remove --id ID` | Removes a shortcut or an expansion by the `id` from `list` (`expansion:<trigger>` or `hotkey:<shortcut>`) |
| `export --out FILE` | Writes the shortcuts and expansions to a FlexiKey export file, without secret items |
| `import FILE` | Adds the shortcuts and expansions from an export file that are not there yet. `--allow-risky` also imports shortcuts that start programs, open files, run custom commands, or shut down, restart, log off or empty the recycle bin |
| `status` | Whether FlexiKey is running, the settings file, and how many shortcuts, expansions and secret items there are |
| `help [command]` | Every command, option and example, as JSON |
| `version` | The app version |

```powershell
PS> .\FlexiKey.exe --cli add-expansion --trigger /sig --text "Best regards" | ConvertFrom-Json | Select-Object ok
   ok
   --
 True
PS> Get-Content password.txt | .\FlexiKey.exe --cli add-expansion --trigger /pw --secret --text-stdin
```

Secret values never appear in any output: `list` shows the same mask as the window with `"secret": true` (and `"locked": true` when this Windows account cannot decrypt the value), and `export` leaves secret items out. `--secret` saves the text encrypted for this Windows account, as the window does. Prefer `--text-stdin` for secrets, because a `--text` value is visible in the process list and in the shell history. Changes are saved the same way as in the window, with an atomic save and a backup. A running FlexiKey notices them within about a second and reloads its shortcuts and expansions. If shortcuts were turned off from the tray, they stay off. `add-expansion` does not replace an existing trigger (`trigger_exists`); remove it first. `import` keeps existing entries (`skipped[].reason` is `exists`), reports broken entries in `invalid`, and ignores other settings in the file such as the theme. If FlexiKey has never been started on this Windows account, or its settings file cannot be read, nothing is changed (`settings_not_initialized`, `settings_unreadable` or `settings_corrupt`); opening FlexiKey once creates or repairs the file. Non-ASCII characters on stdout are written as `\uXXXX` escapes, so Windows PowerShell 5.1 reads them correctly; for `--text-stdin` there, run `$OutputEncoding = [Text.UTF8Encoding]::new($false)` first. In Git Bash, write `//sig` for a trigger that starts with `/`. In `cmd.exe`, use `start /wait` or pipe the output so the shell waits for the result.

## Architecture

```mermaid
flowchart LR
    main[main.py] --> app[src/app.py<br/>FlexiKeyApp]
    app --> gui[gui<br/>main window, tray, dialogs]
    app --> hm[core/hotkey_manager]
    app --> upd[utils/updater<br/>update_installer, self_update]
    gui --> sm[utils/settings_manager]
    gui --> tm[utils/theme_manager]
    hm --> ib[core/input_backend<br/>keyboard / pynput]
    hm --> sc[core/system_commands<br/>core/launcher]
    hm --> cb[core/clipboard_utils]
    hm --> wh[core/win_hotkey<br/>RegisterHotKey]
```

```
flexikey/
├── main.py                    entry point
├── FlexiKey.spec              PyInstaller spec
├── build.bat                  builds dist\FlexiKey.exe and dist\FlexiKey.zip
├── file_version_info.txt      Windows version resource
├── requirements.txt           runtime dependencies
├── requirements-dev.txt       runtime + PyInstaller
├── assets/icons/              application icons
├── docs/images/               README screenshots
├── src/
│   ├── app.py                 FlexiKeyApp: single instance, managers, update flow
│   ├── cli.py                 command line (--cli): list, add-expansion, remove, export, import, status
│   ├── core/                  input and actions (no Qt window code)
│   ├── gui/                   windows, tray, dialogs
│   └── utils/                 settings, theme, translations, updates, platform helpers
└── tests/                     unittest suite
```

| Module | Responsibility |
|---|---|
| `core/hotkey_manager.py` | Registers shortcuts and expansions, matches typed text, runs actions, asks for confirmation on destructive commands. |
| `core/input_backend.py` | Input abstraction: `keyboard` on Windows, `pynput` on macOS and Linux, a soft-failing backend elsewhere. |
| `core/win_hotkey.py`, `core/win_input.py` | Windows specifics: `RegisterHotKey` (used when the combination allows it, otherwise the low-level hook is used), password-box check, idle time. |
| `core/system_commands.py`, `core/launcher.py` | Command tables for Windows, macOS and Linux; launch planning without a shell on macOS and Linux. |
| `core/clipboard_utils.py` | CF_HTML clipboard format, safe clipboard access, snapshot and restore. |
| `core/action_policy.py` | Destructive command list, validation of command lines, import preview. |
| `gui/main_window.py` | Main window, shortcut and expansion editors, settings dialog, import and export. |
| `gui/tray_manager.py`, `gui/notice_bar.py`, `gui/update_dialog.py` | Tray icon and menu, announcement line, update window. |
| `gui/message_box.py`, `gui/chrome_dialog.py` | Frameless message boxes and dialogs that follow the theme. |
| `utils/settings_manager.py` | Atomic JSON settings, backup, quarantine of damaged files, schema checks, a lock shared with the command line, notice of outside changes. |
| `utils/cli_io.py` | `--cli` plumbing: JSON Lines output, argument parsing, console attach. |
| `utils/updater.py`, `utils/update_installer.py`, `utils/self_update.py` | Update check, download with checksum, in-process replacement and rollback. |
| `utils/remote_notice.py` | Parses and validates the server announcement. |
| `utils/startup.py`, `utils/autostart_unix.py` | Start at login: registry on Windows, LaunchAgent or XDG autostart elsewhere. |
| `utils/theme_manager.py`, `utils/locales.py` | Themes and accent colors, Turkish and English strings. |

## Build

```powershell
build.bat
```

The script picks the first Python that has pip (`py -3.12`, `py -3.13`, `py -3`, `py`), installs `requirements-dev.txt`,
runs PyInstaller with `FlexiKey.spec`, and writes `dist\FlexiKey.exe` plus `dist\FlexiKey.zip` (the exe at the archive
root, which is the layout the updater accepts). Set `PYTHON` to use a specific interpreter. The manual equivalent:

```powershell
py -3.12 -m pip install -r requirements-dev.txt
py -3.12 -m PyInstaller FlexiKey.spec --clean --noconfirm
```

The version number lives in `UpdateChecker.CURRENT_VERSION` (`src/utils/updater.py`) and must match
`file_version_info.txt`; a test checks this.

## Tests

```powershell
py -3.12 -X utf8 -m unittest discover -s tests
```

The suite uses only the standard `unittest` module and runs Qt offscreen (`QT_QPA_PLATFORM=offscreen` is set by
`tests/_support.py`). One group of message box tests also starts a subprocess that shows a window far outside the
visible screen area.

## Notes

- FlexiKey uses PyQt6, which is available under GPL-3.0 or a commercial license. The source code of this repository is
  MIT licensed; when you distribute binaries built with PyQt6, the license terms of PyQt6 apply to them. The `pynput`
  dependency is LGPL-3.0.
- Windows is the primary platform. The macOS and Linux branches (input backend, command tables, autostart) are unit tested
  but have not been run on real macOS or Linux systems.

## License

[MIT](LICENSE) © 2026 Mustafa Açık
