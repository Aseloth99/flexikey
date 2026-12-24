//! `FlexiKey.exe --cli <command>`: the expansions and hotkeys for scripts and AI agents, without a window (the output
//! contract is in cli_io.rs; the commands, their fields and error codes are 1.x's, so scripts written for 1.x keep
//! working).
//!
//! `run()` hands over to `from_env` before anything else: no window, no web view, no tray icon, no keyboard hook, no
//! single-instance hand-over (a running FlexiKey is not contacted: it notices the changed file within a second by
//! itself), no unattended install, no update check. Writes take the settings lock (`settings_busy` after 5 s), keep
//! the daily copy, never write a secret unencrypted, and never create a settings file that is not there.
use std::ffi::OsString;
use std::io::Read;
use std::path::{Path, PathBuf};

use fk_core::config::{LoadReport, Settings};
use fk_core::import_export::{self, Categories, MAX_IMPORT_BYTES, Mode};
use fk_core::records::{ExpansionRecord, HotkeyRecord};
use fk_core::html;
use fk_win::settings_io::{self, LOCK_WAIT, SaveError, Store, Unavailable};
use serde_json::{Value, json};

use crate::appstate::{CODEC, MASK};
use crate::cli_io::{self, App, CliError, Command, Context, Fields, Opt};

const PROGRAM: &str = "FlexiKey.exe";
/// `--text-stdin` reads at most this much (1.x's limit).
const STDIN_LIMIT: usize = 1024 * 1024;

/// Is this a command line run? Only with `--cli` as the very first argument: everything else starts the app.
pub fn requested(args: &[OsString]) -> bool {
    args.get(1).is_some_and(|a| a == "--cli")
}

/// The first thing `run()` does: `Some(exit code)` for a command line run, `None` to start the app as usual.
pub fn from_env() -> Option<i32> {
    let args: Vec<OsString> = std::env::args_os().collect();
    if !requested(&args) {
        return None;
    }
    let rest: Vec<String> = args[2..].iter().map(|a| a.to_string_lossy().into_owned()).collect();
    Some(cli_io::main(&rest, &app()))
}

pub fn app() -> App {
    App {
        name: "FlexiKey",
        version: env!("CARGO_PKG_VERSION"),
        program: PROGRAM,
        description: "FlexiKey's text expansions and hotkeys for scripts and AI agents: list them, add an expansion, \
remove an item, export and import, without opening the window. A running FlexiKey picks up every change within a \
second.",
        commands: vec![
            Command {
                options: vec![Opt::choice("--kind", "KIND", "Only expansions or only hotkeys.", &["all", "expansions", "hotkeys"], "all")],
                examples: vec![format!("{PROGRAM} --cli list"), format!("{PROGRAM} --cli list --kind expansions")],
                result: "Fields: kind, count, items [{id, kind, enabled, rich, secret, [locked], expansion: trigger, \
text, case, immediate, variables; hotkey: shortcut, action, value}], invalid_records. Secret values are masked; rich \
text is given as plain text. Nothing is written.",
                ..Command::new("list", "Lists the hotkeys and the text expansions with their ids.", list)
            },
            Command {
                examples: vec![format!("{PROGRAM} --cli status")],
                result: "Fields: app, version, app_running, settings_file, settings_state (ok, missing, unreadable, \
corrupt) and settings_message, hotkeys, hotkeys_enabled, expansions, expansions_enabled, secrets, locked_secrets, \
invalid_records.",
                ..Command::new("status", "FlexiKey's version, whether it is running, and the settings file's state and counts.", status)
            },
            Command {
                options: vec![
                    Opt::text("--trigger", "TEXT", "What is typed (one word); required."),
                    Opt::text("--text", "TEXT", "What it becomes."),
                    Opt::flag("--text-stdin", "Read the text from standard input instead (at most 1 MB; one trailing line break is dropped)."),
                    Opt::flag("--secret", "A secret (a single line): saved encrypted for this Windows account and masked everywhere."),
                    Opt::choice("--case", "MODE", "adapt: a capitalised trigger gives a capitalised text; exact: always as written.", &["adapt", "exact"], "adapt"),
                    Opt::flag("--immediate", "Expand as soon as the trigger is typed, without waiting for Space."),
                    Opt::flag("--no-variables", "Type {{...}} as it is instead of filling in date, clipboard and form variables."),
                ],
                examples: vec![
                    format!("{PROGRAM} --cli add-expansion --trigger tsk --text \"Thank you!\""),
                    format!("type signature.txt | {PROGRAM} --cli add-expansion --trigger imza --text-stdin"),
                ],
                result: "Fields: item, app_running, [invalid_records_removed]. Errors: trigger_exists (with id), \
empty_text, text_too_long, stdin_failed, encryption_unavailable, encryption_failed.",
                ..Command::new("add-expansion", "Adds a text expansion, built exactly as the window builds one.", add_expansion)
            },
            Command {
                options: vec![Opt::text("--id", "ID", "expansion:<trigger> or hotkey:<shortcut>, as 'list' shows it.")],
                examples: vec![format!("{PROGRAM} --cli remove --id expansion:tsk"), format!("{PROGRAM} --cli remove --id \"hotkey:ctrl+alt+m\"")],
                result: "Fields: removed (the item), count, app_running, [invalid_records_removed]. A hotkey id matches \
regardless of case and spaces. Error: not_found (with id).",
                ..Command::new("remove", "Removes an item by its id.", remove)
            },
            Command {
                options: vec![Opt::text("--out", "FILE", "The file to write (an existing one is replaced); required.")],
                examples: vec![format!("{PROGRAM} --cli export --out C:\\Temp\\flexikey.json")],
                result: "Fields: file, hotkeys, expansions (counts written), secrets_skipped (secret items left out: \
they are never written by the command line). Error: write_failed.",
                ..Command::new("export", "Writes the hotkeys and the expansions to a file the window's Import can read.", export)
            },
            Command {
                arguments: "<file>",
                arguments_help: "A FlexiKey export file (or a config.json).",
                min_args: 1,
                max_args: Some(1),
                options: vec![Opt::flag("--allow-risky", "Also add hotkeys that run programs, open files, use command lines or power commands.")],
                examples: vec![format!("{PROGRAM} --cli import C:\\Temp\\flexikey.json")],
                result: "Fields: file, added {hotkeys, expansions}, items, skipped [{id, kind, [action], reason}] \
(exists, duplicate, risky_action, secret_from_another_account), invalid [{kind, [index], reason}], ignored_keys, \
app_running. Adds what is new and keeps everything else.",
                ..Command::new("import", "Adds the items of an export file to the saved ones.", import)
            },
        ],
        notes: vec![
            "The settings file is %APPDATA%\\FlexiKey\\config.json. Before a change the command keeps the previous file \
as config.json.bak, and each day a copy as config.json.daily.bak.",
            "Secret values are never printed and never written unencrypted.",
        ],
    }
}

// ------------------------------------------------------------------ settings

fn settings_file() -> PathBuf {
    settings_io::config_path()
}

fn path_text() -> String {
    settings_file().display().to_string()
}

fn not_initialized() -> CliError {
    CliError::job(
        "settings_not_initialized",
        "FlexiKey has not been started on this Windows account yet, so it has no settings file. Open FlexiKey once, \
then try again; nothing was changed.",
    )
    .with("settings_file", path_text())
}

fn unavailable(u: Unavailable) -> CliError {
    let path = path_text();
    match u {
        Unavailable::Missing => not_initialized(),
        Unavailable::Busy => CliError::job(
            "settings_busy",
            "Another FlexiKey process kept the settings file locked for too long; nothing was changed. Try again in a moment.",
        )
        .with("settings_file", path),
        Unavailable::Corrupt => CliError::job(
            "settings_corrupt",
            "The settings file is damaged; nothing was changed. Open FlexiKey once: it restores the last backup.",
        )
        .with("settings_file", path),
        Unavailable::Unreadable => CliError::job(
            "settings_unreadable",
            "The settings file could not be read; nothing was changed. Another program may be using it; try again.",
        )
        .with("settings_file", path),
    }
}

/// Read only: the file as it is (a broken file is reported, never rewritten).
fn load() -> Result<(Settings, LoadReport), CliError> {
    Store::new(settings_file(), &CODEC).load_strict().map_err(unavailable)
}

/// The strict write: the lock is held from reading to saving, so nothing another process saves in between is lost.
/// `f` returns `Ok(None)` for "nothing to save".
fn change<R>(ctx: &Context, f: impl FnOnce(&mut Settings) -> Result<Option<R>, CliError>) -> Result<(Option<R>, usize), CliError> {
    let path = settings_file();
    if !path.is_file() {
        return Err(not_initialized());
    }
    ctx.finishing();
    let _lock = settings_io::lock(&path, LOCK_WAIT, true).map_err(|_| unavailable(Unavailable::Busy))?;
    let mut store = Store::new(path, &CODEC);
    let (mut settings, report) = store.load_strict().map_err(unavailable)?;
    let Some(r) = f(&mut settings)? else {
        return Ok((None, 0));
    };
    store.save(&settings, true).map_err(|e| match e {
        SaveError::Busy => unavailable(Unavailable::Busy),
        SaveError::Seal(_) => CliError::job(
            "encryption_failed",
            "Windows could not encrypt a secret item for this account, and secrets are never saved unencrypted; nothing was saved.",
        ),
        SaveError::Io(e) => CliError::job("save_failed", format!("The settings could not be saved, nothing was changed: {e}")),
    })?;
    Ok((Some(r), report.invalid.len()))
}

fn with_cleaned(mut f: Fields, invalid: usize) -> Fields {
    if invalid > 0 {
        f.set("invalid_records_removed", invalid);
    }
    f
}

fn app_running() -> bool {
    crate::tektik::win::instance_running(crate::IDENTIFIER)
}

// ------------------------------------------------------------------ items

fn item_id(kind: &str, key: &str) -> String {
    format!("{kind}:{key}")
}

fn expansion_item(r: &ExpansionRecord) -> Value {
    let secret = r.is_secret_slot();
    let rich = r.is_rich && !secret;
    let text = if secret {
        MASK.to_string()
    } else if rich {
        html::to_plain(&r.replacement)
    } else {
        r.replacement.clone()
    };
    let mut v = json!({
        "id": item_id("expansion", &r.trigger),
        "kind": "expansion",
        "trigger": r.trigger,
        "text": text,
        "enabled": r.enabled,
        "rich": rich,
        "secret": secret,
        "case": if r.adapts_case() { "adapt" } else { "exact" },
        "immediate": r.immediate,
        "variables": r.fills_variables(),
    });
    if secret && r.is_locked() {
        v["locked"] = json!(true);
    }
    v
}

fn hotkey_item(r: &HotkeyRecord) -> Value {
    let secret = r.is_secret_slot();
    let rich = r.action_type == "text" && r.is_rich && !secret;
    let value = if secret {
        MASK.to_string()
    } else if rich {
        html::to_plain(&r.action_value)
    } else {
        r.action_value.clone()
    };
    let mut v = json!({
        "id": item_id("hotkey", &r.shortcut),
        "kind": "hotkey",
        "shortcut": r.shortcut,
        "action": r.action_type,
        "value": value,
        "enabled": r.enabled,
        "rich": rich,
        "secret": secret,
    });
    if secret && r.is_locked() {
        v["locked"] = json!(true);
    }
    v
}

fn list(ctx: &Context) -> Result<Fields, CliError> {
    let kind = ctx.text("kind");
    let (s, report) = load()?;
    let mut items = Vec::new();
    if kind != "expansions" {
        items.extend(s.hotkeys.iter().map(hotkey_item));
    }
    if kind != "hotkeys" {
        items.extend(s.expansions.iter().map(expansion_item));
    }
    Ok(Fields::new()
        .with("kind", kind)
        .with("count", items.len())
        .with("items", items)
        .with("invalid_records", report.invalid.len()))
}

fn status(_ctx: &Context) -> Result<Fields, CliError> {
    let mut f = Fields::new()
        .with("app", "FlexiKey")
        .with("version", env!("CARGO_PKG_VERSION"))
        .with("app_running", app_running())
        .with("settings_file", path_text());
    match load() {
        Err(e) => {
            let state = match e.code.as_str() {
                "settings_not_initialized" => "missing",
                "settings_corrupt" => "corrupt",
                _ => "unreadable",
            };
            f.set("settings_state", state);
            f.set("settings_message", e.message.clone());
        }
        Ok((s, report)) => {
            let secrets = s.hotkeys.iter().filter(|r| r.is_secret_slot()).count() + s.expansions.iter().filter(|r| r.is_secret_slot()).count();
            f.set("settings_state", "ok");
            f.set("hotkeys", s.hotkeys.len());
            f.set("hotkeys_enabled", s.hotkeys.iter().filter(|r| r.enabled).count());
            f.set("expansions", s.expansions.len());
            f.set("expansions_enabled", s.expansions.iter().filter(|r| r.enabled).count());
            f.set("secrets", secrets);
            f.set("locked_secrets", report.locked);
            f.set("invalid_records", report.invalid.len());
        }
    }
    Ok(f)
}

// ------------------------------------------------------------------ add-expansion

/// Text from a pipe: a BOM or UTF-16 is recognised, then UTF-8, else the Windows code page.
pub fn decode_stdin(data: &[u8]) -> String {
    if let Some(rest) = data.strip_prefix(b"\xFF\xFE") {
        let units: Vec<u16> = rest.as_chunks::<2>().0.iter().map(|c| u16::from_le_bytes([c[0], c[1]])).collect();
        return String::from_utf16_lossy(&units);
    }
    if let Some(rest) = data.strip_prefix(b"\xFE\xFF") {
        let units: Vec<u16> = rest.as_chunks::<2>().0.iter().map(|c| u16::from_be_bytes([c[0], c[1]])).collect();
        return String::from_utf16_lossy(&units);
    }
    let data = data.strip_prefix(b"\xEF\xBB\xBF").unwrap_or(data);
    match std::str::from_utf8(data) {
        Ok(s) => s.to_string(),
        Err(_) => ansi_to_string(data),
    }
}

fn ansi_to_string(data: &[u8]) -> String {
    use windows::Win32::Globalization::{CP_ACP, MULTI_BYTE_TO_WIDE_CHAR_FLAGS, MultiByteToWideChar};
    // SAFETY: the buffers are sized by the first call.
    unsafe {
        let n = MultiByteToWideChar(CP_ACP, MULTI_BYTE_TO_WIDE_CHAR_FLAGS(0), data, None);
        if n <= 0 {
            return String::from_utf8_lossy(data).into_owned();
        }
        let mut buf = vec![0u16; n as usize];
        let n = MultiByteToWideChar(CP_ACP, MULTI_BYTE_TO_WIDE_CHAR_FLAGS(0), data, Some(&mut buf));
        String::from_utf16_lossy(&buf[..n.max(0) as usize])
    }
}

/// The one line break `echo` / `type` add at the end (the text's own blank lines stay).
pub fn strip_one_line_break(text: &str) -> &str {
    text.strip_suffix("\r\n").or_else(|| text.strip_suffix('\n')).unwrap_or(text)
}

fn read_stdin(ctx: &Context) -> Result<String, CliError> {
    let (tx, rx) = std::sync::mpsc::channel();
    // a reader thread, so Ctrl+C still cancels while the pipe is silent
    std::thread::spawn(move || {
        let mut data = Vec::new();
        let r = std::io::stdin().lock().take(STDIN_LIMIT as u64 + 1).read_to_end(&mut data).map(|_| data);
        let _ = tx.send(r);
    });
    let data = loop {
        ctx.check()?;
        match rx.recv_timeout(std::time::Duration::from_millis(100)) {
            Ok(Ok(d)) => break d,
            Ok(Err(e)) => return Err(CliError::job("stdin_failed", format!("Standard input could not be read: {e}"))),
            Err(std::sync::mpsc::RecvTimeoutError::Timeout) => {}
            Err(_) => return Err(CliError::job("stdin_failed", "Standard input could not be read.")),
        }
    };
    if data.len() > STDIN_LIMIT {
        return Err(CliError::usage("text_too_long", format!("The text from stdin is longer than {STDIN_LIMIT} bytes.")));
    }
    Ok(strip_one_line_break(&decode_stdin(&data)).to_string())
}

fn add_expansion(ctx: &Context) -> Result<Fields, CliError> {
    let trigger = ctx.opts.get("trigger").and_then(Value::as_str).ok_or_else(|| CliError::usage("missing_option", "'add-expansion' needs --trigger."))?;
    let trigger = trigger.trim().to_string();
    if trigger.is_empty() {
        return Err(CliError::usage("invalid_value", "--trigger is empty."));
    }
    if trigger.chars().any(char::is_whitespace) {
        return Err(CliError::usage("invalid_value", "--trigger is one word: it must not contain spaces."));
    }
    let given = ctx.opts.get("text").and_then(Value::as_str);
    let (from_stdin, secret) = (ctx.flag("text_stdin"), ctx.flag("secret"));
    if given.is_some() && from_stdin {
        return Err(CliError::usage("invalid_value", "Give the text with --text or --text-stdin, not both."));
    }
    if given.is_none() && !from_stdin {
        return Err(CliError::usage("missing_option", "'add-expansion' needs --text, or --text-stdin to read it from stdin."));
    }
    if !settings_file().is_file() {
        return Err(not_initialized());
    }
    let mut text = match given {
        Some(t) => t.to_string(),
        None => read_stdin(ctx)?,
    };
    if !secret {
        // as in the window: a plain text loses its outer spaces (a secret is kept exactly)
        text = text.trim().to_string();
    }
    if text.trim().is_empty() {
        return Err(CliError::usage("empty_text", "The text is empty."));
    }
    if text.len() > STDIN_LIMIT {
        return Err(CliError::usage("text_too_long", format!("The text is longer than {STDIN_LIMIT} bytes.")));
    }
    if secret && (text.contains('\n') || text.contains('\r')) {
        return Err(CliError::usage("invalid_value", "A secret is a single line (as in the window); it contains a line break."));
    }
    if secret {
        use fk_core::config::SecretCodec;
        if !CODEC.available() {
            return Err(CliError::job(
                "encryption_unavailable",
                "Secrets can only be saved encrypted, and this system has no secret store (Windows DPAPI); nothing was saved.",
            ));
        }
        if CODEC.seal(&text).is_none() {
            return Err(CliError::job("encryption_failed", "Windows could not encrypt the secret for this account; nothing was saved."));
        }
    }
    let dynamic = if ctx.flag("no_variables") { Some(false) } else { None };
    let record = ExpansionRecord::new(&trigger, &text, false, secret, ctx.text("case") != "exact", ctx.flag("immediate"), dynamic);
    let (saved, invalid) = change(ctx, |s| {
        if s.find_expansion(&trigger).is_some() {
            return Err(CliError::job(
                "trigger_exists",
                format!("An expansion with the trigger '{trigger}' already exists. Remove it first (remove --id ...) to replace it; nothing was changed."),
            )
            .with("id", item_id("expansion", &trigger)));
        }
        s.expansions.push(record.clone());
        Ok(Some(()))
    })?;
    debug_assert!(saved.is_some());
    Ok(with_cleaned(Fields::new().with("item", expansion_item(&record)).with("app_running", app_running()), invalid))
}

// ------------------------------------------------------------------ remove

fn parse_id(text: &str) -> Result<(&str, &str), CliError> {
    match text.split_once(':') {
        Some((kind @ ("expansion" | "hotkey"), key)) if !key.is_empty() => Ok((kind, key)),
        _ => Err(CliError::usage(
            "invalid_value",
            format!("Invalid value for --id: expected expansion:<trigger> or hotkey:<shortcut> as shown by 'list' (got '{text}')"),
        )),
    }
}

/// A hotkey's shortcut without spaces, case folded (Ctrl+Alt+P = ctrl+alt+p).
fn shortcut_key(s: &str) -> String {
    s.chars().filter(|c| !c.is_whitespace()).flat_map(char::to_lowercase).collect()
}

fn remove(ctx: &Context) -> Result<Fields, CliError> {
    let id = ctx.opts.get("id").and_then(Value::as_str).ok_or_else(|| CliError::usage("missing_option", "'remove' needs --id (see 'list')."))?;
    let (kind, key) = parse_id(id)?;
    let wanted = item_id(kind, key);
    let (removed, invalid) = change(ctx, |s| {
        let (first, count) = if kind == "expansion" {
            let gone: Vec<ExpansionRecord> = s.expansions.extract_if(.., |r| r.trigger == key).collect();
            (gone.first().map(expansion_item), gone.len())
        } else {
            // the exact text first; else regardless of case and spaces (a trigger is case-sensitive, a shortcut not)
            let exact = s.hotkeys.iter().any(|r| r.shortcut == key);
            let folded = shortcut_key(key);
            let gone: Vec<HotkeyRecord> =
                s.hotkeys.extract_if(.., |r| if exact { r.shortcut == key } else { shortcut_key(&r.shortcut) == folded }).collect();
            (gone.first().map(hotkey_item), gone.len())
        };
        match first {
            Some(item) => Ok(Some((item, count))),
            None => Err(CliError::job(
                "not_found",
                format!("There is no item with the id '{wanted}'; run 'list' to see the ids. Nothing was changed."),
            )
            .with("id", wanted.clone())),
        }
    })?;
    let (item, count) = removed.expect("a removal saves");
    Ok(with_cleaned(Fields::new().with("removed", item).with("count", count).with("app_running", app_running()), invalid))
}

// ------------------------------------------------------------------ export

/// `--out`: a file in a folder that exists, never the app's own settings file or its backups.
pub fn output_file(text: &str, settings: &Path) -> Result<PathBuf, CliError> {
    let full = std::path::absolute(text).map_err(|_| CliError::usage("invalid_value", format!("--out is not a usable path: {text}")))?;
    if full.is_dir() {
        return Err(CliError::usage("invalid_value", format!("--out must be a file path, not a folder: {}", full.display())));
    }
    match full.parent() {
        Some(folder) if folder.is_dir() => {}
        folder => {
            return Err(CliError::usage(
                "invalid_value",
                format!("The folder for --out does not exist: {}", folder.map(|f| f.display().to_string()).unwrap_or_default()),
            ));
        }
    }
    let lower = |p: &Path| p.display().to_string().to_lowercase();
    for own in [settings.to_path_buf(), settings_io::bak_path(settings), settings_io::daily_bak_path(settings)] {
        let same = lower(&full) == lower(&own)
            || (full.exists() && own.exists() && settings_io::canonical_path(&full) == settings_io::canonical_path(&own));
        if same {
            return Err(CliError::usage("invalid_value", format!("--out must not be FlexiKey's own settings file: {}", full.display())));
        }
    }
    Ok(full)
}

fn export(ctx: &Context) -> Result<Fields, CliError> {
    let out = ctx.opts.get("out").and_then(Value::as_str).ok_or_else(|| CliError::usage("missing_option", "'export' needs --out FILE."))?;
    let target = output_file(out, &settings_file())?;
    let (s, _) = load()?;
    let doc = import_export::cli_export_document(&s);
    let secrets = s.hotkeys.iter().filter(|r| r.is_secret_slot()).count() + s.expansions.iter().filter(|r| r.is_secret_slot()).count();
    ctx.finishing();
    settings_io::atomic_write(&target, &fk_core::config::pretty(&doc), None)
        .map_err(|e| CliError::job("write_failed", format!("The file could not be written: {e}")))?;
    Ok(Fields::new()
        .with("file", target.display().to_string())
        .with("hotkeys", doc["hotkeys"].as_array().map_or(0, Vec::len))
        .with("expansions", doc["expansions"].as_array().map_or(0, Vec::len))
        .with("secrets_skipped", secrets))
}

// ------------------------------------------------------------------ import

/// The validator's reasons (Turkish, as 1.x wrote them) in English.
pub fn english_reason(reason: &str) -> String {
    if reason == "kayıt bir sözlük değil" {
        return "the entry is not a JSON object".into();
    }
    if reason == "liste değil" {
        return "not a list".into();
    }
    if let Some(rest) = reason.strip_prefix("bilinmeyen eylem türü: ") {
        return format!("unknown action type: {rest}");
    }
    for (tail, english) in [("' anahtarı eksik", "is missing"), ("' metin değil", "is not text"), ("' boş", "is empty")] {
        if let Some(name) = reason.strip_prefix('\'').and_then(|r| r.strip_suffix(tail)) {
            return format!("'{name}' {english}");
        }
    }
    reason.to_string()
}

fn read_import_file(path: &Path) -> Result<Value, CliError> {
    if path.is_dir() {
        return Err(CliError::usage("invalid_value", format!("Give a FlexiKey export file, not a folder: {}", path.display())));
    }
    if !path.is_file() {
        return Err(CliError::usage("path_not_found", format!("File not found: {}", path.display())));
    }
    let too_big = std::fs::metadata(path).map(|m| m.len() > MAX_IMPORT_BYTES).unwrap_or(false);
    if too_big {
        return Err(CliError::usage("invalid_file", format!("The file is larger than {} MB: {}", MAX_IMPORT_BYTES / (1024 * 1024), path.display())));
    }
    let raw = std::fs::read(path).map_err(|e| CliError::job("read_failed", format!("The file could not be read: {e}")))?;
    let raw = raw.strip_prefix(b"\xEF\xBB\xBF").unwrap_or(&raw);
    let text = std::str::from_utf8(raw).map_err(|_| CliError::usage("invalid_file", format!("The file is not UTF-8 text: {}", path.display())))?;
    let data: Value = serde_json::from_str(text)
        .map_err(|e| CliError::usage("invalid_file", format!("The file is not valid JSON ({e}): {}", path.display())))?;
    if !data.as_object().is_some_and(|o| o.contains_key("hotkeys") || o.contains_key("expansions")) {
        return Err(CliError::usage("invalid_file", format!("The file has no FlexiKey hotkeys or expansions: {}", path.display())));
    }
    Ok(data)
}

fn import(ctx: &Context) -> Result<Fields, CliError> {
    let path = std::path::absolute(&ctx.args[0]).unwrap_or_else(|_| PathBuf::from(&ctx.args[0]));
    let data = read_import_file(&path)?;
    if !settings_file().is_file() {
        return Err(not_initialized());
    }
    let plan = import_export::prepare_import(&data, Categories { hotkeys: true, expansions: true, ..Default::default() }, &CODEC)
        .map_err(|e| CliError::usage("invalid_file", format!("The file cannot be imported ({e}): {}", path.display())))?;
    let mut invalid = Vec::new();
    for (kind, dropped) in [("hotkey", &plan.dropped_hotkeys), ("expansion", &plan.dropped_expansions)] {
        for (index, reason) in dropped {
            if *index < 0 {
                invalid.push(json!({ "kind": kind, "reason": format!("{kind}s is not a list") }));
            } else {
                invalid.push(json!({ "kind": kind, "index": index, "reason": english_reason(reason) }));
            }
        }
    }
    let mut ignored: Vec<String> = data.as_object().map(|o| o.keys().filter(|k| *k != "hotkeys" && *k != "expansions").cloned().collect()).unwrap_or_default();
    ignored.sort();
    let mut skipped: Vec<Value> = plan
        .dropped_secrets
        .iter()
        .map(|d| {
            let kind = if d.kind.starts_with("hotkey") { "hotkey" } else { "expansion" };
            json!({ "id": item_id(kind, &d.name), "kind": kind, "reason": "secret_from_another_account" })
        })
        .collect();
    let allow_risky = ctx.flag("allow_risky");
    let (added, cleaned) = change(ctx, |s| {
        let (h0, e0) = (s.hotkeys.len(), s.expansions.len());
        let report = import_export::apply_import(s, plan, Mode::Merge, allow_risky);
        skipped.extend(report.skipped.iter().map(|k| {
            let kind = if k.kind.starts_with("hotkey") { "hotkey" } else { "expansion" };
            let mut v = json!({ "id": item_id(kind, &k.id), "kind": kind, "reason": k.reason });
            if let Some(a) = &k.action {
                v["action"] = json!(a);
            }
            v
        }));
        let added: Vec<Value> = s.hotkeys[h0..].iter().map(hotkey_item).chain(s.expansions[e0..].iter().map(expansion_item)).collect();
        // nothing new: the file is not rewritten
        Ok((!added.is_empty()).then_some(added))
    })?;
    let added = added.unwrap_or_default();
    let count = |kind: &str| added.iter().filter(|i| i["kind"] == kind).count();
    let counts = (count("hotkey"), count("expansion"));
    let mut f = Fields::new()
        .with("file", path.display().to_string())
        .with("added", json!({ "hotkeys": counts.0, "expansions": counts.1 }))
        .with("items", added)
        .with("skipped", skipped)
        .with("invalid", invalid)
        .with("ignored_keys", ignored)
        .with("app_running", app_running());
    if counts.0 + counts.1 > 0 {
        f = with_cleaned(f, cleaned);
    }
    Ok(f)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn os(a: &[&str]) -> Vec<OsString> {
        a.iter().map(OsString::from).collect()
    }

    #[test]
    fn only_a_leading_cli_flag_is_a_command_line_run() {
        assert!(requested(&os(&["FlexiKey.exe", "--cli", "list"])));
        assert!(!requested(&os(&["FlexiKey.exe", "--minimized", "--cli"])));
        assert!(!requested(&os(&["FlexiKey.exe", "--CLI"])));
        assert!(!requested(&os(&["FlexiKey.exe"])));
    }

    #[test]
    fn piped_text_is_decoded_and_loses_one_line_break() {
        assert_eq!(decode_stdin(b"\xEF\xBB\xBFmerhaba"), "merhaba");
        assert_eq!(decode_stdin("şğü".as_bytes()), "şğü");
        let utf16: Vec<u8> = [0xFF, 0xFE].into_iter().chain("çay".encode_utf16().flat_map(u16::to_le_bytes)).collect();
        assert_eq!(decode_stdin(&utf16), "çay");
        assert_eq!(strip_one_line_break("a\r\n"), "a");
        assert_eq!(strip_one_line_break("a\n\n"), "a\n");
        assert_eq!(strip_one_line_break("a"), "a");
    }

    #[test]
    fn ids_and_shortcut_matching() {
        assert_eq!(parse_id("expansion:tsk").unwrap(), ("expansion", "tsk"));
        assert_eq!(parse_id("hotkey:ctrl+alt+m").unwrap(), ("hotkey", "ctrl+alt+m"));
        assert_eq!(parse_id("expansion:a:b").unwrap(), ("expansion", "a:b"));
        assert!(parse_id("tsk").is_err());
        assert!(parse_id("hotkey:").is_err());
        assert!(parse_id("rule:x").is_err());
        assert_eq!(shortcut_key("Ctrl + Alt + P"), "ctrl+alt+p");
    }

    #[test]
    fn reasons_are_given_in_english() {
        assert_eq!(english_reason("kayıt bir sözlük değil"), "the entry is not a JSON object");
        assert_eq!(english_reason("'trigger' anahtarı eksik"), "'trigger' is missing");
        assert_eq!(english_reason("'replacement' boş"), "'replacement' is empty");
        assert_eq!(english_reason("bilinmeyen eylem türü: zap"), "unknown action type: zap");
        assert_eq!(english_reason("liste değil"), "not a list");
    }

    #[test]
    fn export_never_overwrites_the_settings_or_its_backups() {
        let dir = std::env::temp_dir().join(format!("fk2-cli-out-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let settings = dir.join("config.json");
        for own in ["config.json", "config.json.bak", "config.json.daily.bak", "CONFIG.JSON"] {
            assert!(output_file(dir.join(own).to_str().unwrap(), &settings).is_err(), "{own}");
        }
        assert!(output_file(dir.to_str().unwrap(), &settings).is_err(), "a folder");
        assert!(output_file(dir.join("nope").join("a.json").to_str().unwrap(), &settings).is_err());
        assert_eq!(output_file(dir.join("a.json").to_str().unwrap(), &settings).unwrap(), dir.join("a.json"));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn items_mask_secrets_and_flatten_rich_text() {
        let mut secret = ExpansionRecord::new("pp", "gizli", false, true, true, false, None);
        secret.enabled = false;
        let v = expansion_item(&secret);
        assert_eq!((v["text"].as_str(), v["secret"].as_bool(), v["enabled"].as_bool()), (Some(MASK), Some(true), Some(false)));
        let rich = ExpansionRecord::new("rr", "<p><b>Kalın</b></p><p>iki</p>", true, false, true, false, None);
        assert_eq!(expansion_item(&rich)["text"], "Kalın\niki");
        let h = HotkeyRecord::new("ctrl+alt+m", "open_url", "https://macik.com.tr");
        let v = hotkey_item(&h);
        assert_eq!((v["id"].as_str(), v["value"].as_str()), (Some("hotkey:ctrl+alt+m"), Some("https://macik.com.tr")));
        assert!(v.get("locked").is_none());
    }

    #[test]
    fn the_command_line_branch_comes_before_everything_else() {
        let src = include_str!("lib.rs");
        let body = &src[src.find("\npub fn run() {").unwrap()..];
        let first = body.lines().skip(2).map(str::trim).find(|l| !l.is_empty() && !l.starts_with("//")).unwrap();
        assert_eq!(first, "if let Some(code) = cli::from_env() {");
        let at = body.find("cli::from_env()").unwrap();
        for later in ["tektik::handle()", "start::begin()", "tauri::Builder"] {
            assert!(at < body.find(later).unwrap(), "{later}");
        }
    }
}
