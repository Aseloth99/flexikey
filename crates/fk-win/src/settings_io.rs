//! `config.json` on disk: atomic writes with a `.bak`, the cross-process lock shared with FlexiKey 1.x, recovery and
//! quarantine of broken files, external-change detection and the rotating backups of 2.0.

use std::cell::RefCell;
use std::fs;
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime};

use chrono::{Local, NaiveDateTime};
use fk_core::backup;
use fk_core::config::{LoadReport, SealError, SecretCodec, Settings};
use sha1::{Digest, Sha1};
use windows::Win32::Foundation::{CloseHandle, HANDLE, WAIT_ABANDONED, WAIT_OBJECT_0};
use windows::Win32::System::Threading::{CreateMutexW, ReleaseMutex, WaitForSingleObject};
use windows::core::HSTRING;

pub const LOCK_WAIT: Duration = Duration::from_secs(5);
const MAX_QUARANTINE_COPIES: usize = 5;

/// `%APPDATA%\FlexiKey`, or `FLEXIKEY_HOME` when set (tests and development builds use their own folder, never the
/// real settings).
pub fn config_dir() -> PathBuf {
    if let Some(home) = std::env::var_os("FLEXIKEY_HOME").filter(|h| !h.is_empty()) {
        return PathBuf::from(home);
    }
    let base = std::env::var_os("APPDATA").map(PathBuf::from).unwrap_or_else(|| {
        let home = std::env::var_os("USERPROFILE").map(PathBuf::from).unwrap_or_default();
        home.join("AppData").join("Roaming")
    });
    base.join("FlexiKey")
}

pub fn config_path() -> PathBuf {
    config_dir().join("config.json")
}

fn sibling(path: &Path, suffix: &str) -> PathBuf {
    let mut name = path.file_name().unwrap_or_default().to_os_string();
    name.push(suffix);
    path.with_file_name(name)
}

pub fn bak_path(path: &Path) -> PathBuf {
    sibling(path, ".bak")
}

pub fn daily_bak_path(path: &Path) -> PathBuf {
    sibling(path, ".daily.bak")
}

pub fn backups_dir(path: &Path) -> PathBuf {
    path.with_file_name("backups")
}

/// Reads a file, retrying 3 times 50 ms apart (another program may hold it for a moment).
pub fn read_with_retry(path: &Path) -> io::Result<Vec<u8>> {
    let mut last = None;
    for attempt in 0..3 {
        match fs::read(path) {
            Ok(data) => return Ok(data),
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Err(e),
            Err(e) => {
                last = Some(e);
                if attempt < 2 {
                    std::thread::sleep(Duration::from_millis(50));
                }
            }
        }
    }
    Err(last.unwrap_or_else(|| io::Error::other("read failed")))
}

fn replace_with_retry(from: &Path, to: &Path) -> io::Result<()> {
    let mut attempt = 0;
    loop {
        match fs::rename(from, to) {
            Ok(()) => return Ok(()),
            Err(e) if e.kind() == io::ErrorKind::PermissionDenied && attempt < 5 => {
                attempt += 1;
                std::thread::sleep(Duration::from_millis(50 * attempt));
            }
            Err(e) => return Err(e),
        }
    }
}

/// Where the old content goes before a write, and the check it must pass to be kept.
pub type Backup<'a> = (&'a Path, &'a dyn Fn(&[u8]) -> bool);

/// Writes atomically: a temp file in the same folder (flushed to disk), then a replace. When `backup` is given and the
/// old file passes `valid`, the old content is first copied (atomically) to the backup path. A failure leaves the old
/// file and no temp file behind.
pub fn atomic_write(path: &Path, data: &[u8], backup: Option<Backup<'_>>) -> io::Result<()> {
    let dir = path.parent().unwrap_or(Path::new("."));
    fs::create_dir_all(dir)?;
    let stamp = SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0);
    let tmp = sibling(path, &format!(".{}.{stamp}.tmp", std::process::id()));
    let result = (|| {
        {
            let mut f = fs::OpenOptions::new().write(true).create_new(true).open(&tmp)?;
            f.write_all(data)?;
            f.flush()?;
            f.sync_all()?;
        }
        if let Some((bak, valid)) = backup
            && path.is_file()
            && let Ok(old) = fs::read(path)
            && valid(&old)
        {
            let _ = atomic_write(bak, &old, None); // a failed backup must not stop the save
        }
        replace_with_retry(&tmp, path)
    })();
    if result.is_err() {
        let _ = fs::remove_file(&tmp);
    }
    result
}

/// Is this a settings file (a JSON object)?
pub fn is_valid_config(data: &[u8]) -> bool {
    let data = data.strip_prefix(b"\xEF\xBB\xBF").unwrap_or(data);
    matches!(serde_json::from_slice::<serde_json::Value>(data), Ok(serde_json::Value::Object(_)))
}

// ---------------------------------------------------------------------------------------------------- lock

/// The same text for every spelling of a path (what 1.x hashes: `normcase(realpath(path))`).
pub fn canonical_path(path: &Path) -> String {
    let full = fs::canonicalize(path).or_else(|_| std::path::absolute(path)).unwrap_or_else(|_| path.to_path_buf());
    let text = full.to_string_lossy().to_string();
    let text = text.strip_prefix(r"\\?\UNC\").map(|t| format!(r"\\{t}")).unwrap_or(text);
    let text = text.strip_prefix(r"\\?\").map(str::to_string).unwrap_or(text);
    text.replace('/', "\\").to_lowercase()
}

/// `Local\FlexiKey.settings.<first 20 hex of sha1(canonical path)>` (shared with FlexiKey 1.x).
pub fn lock_name(path: &Path) -> String {
    let digest = Sha1::digest(canonical_path(path).as_bytes());
    let hex: String = digest.iter().map(|b| format!("{b:02x}")).collect();
    format!("Local\\FlexiKey.settings.{}", &hex[..20])
}

thread_local! {
    /// Locks this thread already holds (name, owned): nested entries do not wait again.
    static HELD: RefCell<Vec<(String, bool)>> = const { RefCell::new(Vec::new()) };
}

pub struct LockGuard {
    name: String,
    handle: Option<HANDLE>,
    owned: bool,
    nested: bool,
}

impl LockGuard {
    pub fn owned(&self) -> bool {
        self.owned
    }
}

impl Drop for LockGuard {
    fn drop(&mut self) {
        if self.nested {
            return;
        }
        HELD.with(|h| h.borrow_mut().retain(|(n, _)| *n != self.name));
        if let Some(handle) = self.handle {
            // SAFETY: the handle came from CreateMutexW and is closed once.
            unsafe {
                if self.owned {
                    let _ = ReleaseMutex(handle);
                }
                let _ = CloseHandle(handle);
            }
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Busy;

/// Takes the settings lock, waiting up to `wait`. `required`: a timeout is an error (CLI); otherwise the caller goes on
/// without the lock (the window must not hang).
pub fn lock(path: &Path, wait: Duration, required: bool) -> Result<LockGuard, Busy> {
    let name = lock_name(path);
    if let Some(owned) = HELD.with(|h| h.borrow().iter().find(|(n, _)| *n == name).map(|(_, o)| *o)) {
        if required && !owned {
            return Err(Busy);
        }
        return Ok(LockGuard { name, handle: None, owned, nested: true });
    }
    // SAFETY: plain Win32 calls; the handle is owned by the guard.
    let handle = unsafe { CreateMutexW(None, false, &HSTRING::from(name.as_str())) }.ok();
    let owned = match handle {
        Some(h) => {
            let r = unsafe { WaitForSingleObject(h, wait.as_millis() as u32) };
            r == WAIT_OBJECT_0 || r == WAIT_ABANDONED
        }
        None => false,
    };
    if !owned && required {
        if let Some(h) = handle {
            unsafe {
                let _ = CloseHandle(h);
            }
        }
        return Err(Busy);
    }
    HELD.with(|h| h.borrow_mut().push((name.clone(), owned)));
    Ok(LockGuard { name, handle, owned, nested: false })
}

// ---------------------------------------------------------------------------------------------------- quarantine

fn stamp(now: &NaiveDateTime) -> String {
    now.format("%Y%m%d-%H%M%S").to_string()
}

fn quarantine_target(path: &Path, tag: &str, now: &NaiveDateTime) -> Option<PathBuf> {
    let base = format!("{}.{tag}-{}", path.file_name()?.to_string_lossy(), stamp(now));
    let mut target = path.with_file_name(&base);
    let mut n = 1;
    while target.exists() {
        target = path.with_file_name(format!("{base}-{n}"));
        n += 1;
    }
    Some(target)
}

/// Keeps the 5 newest `config.json.<tag>-*` copies.
fn prune_quarantine(path: &Path, tag: &str) {
    let (Some(name), Some(dir)) = (path.file_name(), path.parent()) else { return };
    let prefix = format!("{}.{tag}-", name.to_string_lossy());
    if let Ok(entries) = fs::read_dir(dir) {
        let mut copies: Vec<(SystemTime, PathBuf)> = entries
            .flatten()
            .filter(|e| e.file_name().to_string_lossy().starts_with(&prefix))
            .map(|e| (e.metadata().and_then(|m| m.modified()).unwrap_or(SystemTime::UNIX_EPOCH), e.path()))
            .collect();
        copies.sort_by_key(|c| std::cmp::Reverse(c.0));
        for (_, old) in copies.into_iter().skip(MAX_QUARANTINE_COPIES) {
            let _ = fs::remove_file(old);
        }
    }
}

/// Moves a broken file aside as `config.json.<tag>-<stamp>[-n]`. Returns the new path.
pub fn quarantine(path: &Path, tag: &str, now: &NaiveDateTime) -> Option<PathBuf> {
    let target = quarantine_target(path, tag, now)?;
    fs::rename(path, &target).ok()?;
    prune_quarantine(path, tag);
    Some(target)
}

/// Saves `data` (the original file) aside as `config.json.<tag>-<stamp>[-n]`.
pub fn quarantine_copy(path: &Path, tag: &str, data: &[u8], now: &NaiveDateTime) -> Option<PathBuf> {
    let target = quarantine_target(path, tag, now)?;
    fs::write(&target, data).ok()?;
    prune_quarantine(path, tag);
    Some(target)
}

// ---------------------------------------------------------------------------------------------------- signature

/// Identity of the file's current content: modified time, size, creation time.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Signature(Option<(SystemTime, u64, Option<SystemTime>)>);

pub fn signature(path: &Path) -> Signature {
    Signature(fs::metadata(path).ok().map(|m| (m.modified().unwrap_or(SystemTime::UNIX_EPOCH), m.len(), m.created().ok())))
}

// ---------------------------------------------------------------------------------------------------- store

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Warning {
    ReadFailedBackup(String),
    ReadFailedDefaults(String),
    CorruptRestored(String),
    CorruptDefaults(String),
    /// Count of secrets this account cannot open.
    SecretLocked(usize),
    /// (count of dropped records, path of the saved copy)
    InvalidRecords(usize, String),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Unavailable {
    Missing,
    Unreadable,
    Corrupt,
    Busy,
}

#[derive(Debug)]
pub enum SaveError {
    Io(io::Error),
    Seal(SealError),
    Busy,
}

impl std::fmt::Display for SaveError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            SaveError::Io(e) => write!(f, "{e}"),
            SaveError::Seal(e) => write!(f, "{} secret value(s) could not be sealed", e.failed),
            SaveError::Busy => write!(f, "another FlexiKey process holds the settings"),
        }
    }
}

pub struct Store<'a> {
    pub path: PathBuf,
    pub codec: &'a (dyn SecretCodec + Sync),
    /// None until the first load/save: the first check only sets the baseline.
    known: Option<Signature>,
}

impl<'a> Store<'a> {
    pub fn new(path: PathBuf, codec: &'a (dyn SecretCodec + Sync)) -> Store<'a> {
        Store { known: None, path, codec }
    }

    fn parse(&self, data: &[u8]) -> Option<(Settings, LoadReport)> {
        Settings::parse(data, self.codec).ok()
    }

    fn report_warnings(&self, report: &LoadReport, data: &[u8], now: &NaiveDateTime, out: &mut Vec<Warning>) {
        if !report.invalid.is_empty() {
            // keep the original before the next save drops the records
            let saved = quarantine_copy(&self.path, "invalid", data, now);
            let shown = saved.map(|p| p.display().to_string()).unwrap_or_default();
            out.push(Warning::InvalidRecords(report.invalid.len(), shown));
        }
        if report.locked > 0 {
            out.push(Warning::SecretLocked(report.locked));
        }
    }

    /// The window's load: never fails. Broken files are set aside and the `.bak` or the defaults are used.
    pub fn load(&mut self) -> (Settings, Vec<Warning>) {
        let now = Local::now().naive_local();
        let mut warnings = Vec::new();
        let bak = bak_path(&self.path);
        let from_bak = |store: &Store| fs::read(&bak).ok().and_then(|d| store.parse(&d));
        match read_with_retry(&self.path) {
            Err(e) if e.kind() == io::ErrorKind::NotFound => {
                self.known = Some(signature(&self.path));
                (Settings::default(), warnings)
            }
            Err(_) => match from_bak(self) {
                Some((s, _)) => {
                    warnings.push(Warning::ReadFailedBackup(self.path.display().to_string()));
                    (s, warnings)
                }
                None => {
                    warnings.push(Warning::ReadFailedDefaults(self.path.display().to_string()));
                    (Settings::default(), warnings)
                }
            },
            Ok(data) => match self.parse(&data) {
                Some((s, report)) => {
                    self.known = Some(signature(&self.path));
                    self.report_warnings(&report, &data, &now, &mut warnings);
                    (s, warnings)
                }
                None => {
                    let moved = quarantine(&self.path, "corrupt", &now);
                    let shown = moved.map(|p| p.display().to_string()).unwrap_or_default();
                    match from_bak(self) {
                        Some((s, report)) => {
                            warnings.push(Warning::CorruptRestored(shown));
                            if let Ok(d) = fs::read(&bak) {
                                let _ = atomic_write(&self.path, &d, None);
                            }
                            self.known = Some(signature(&self.path));
                            if report.locked > 0 {
                                warnings.push(Warning::SecretLocked(report.locked));
                            }
                            (s, warnings)
                        }
                        None => {
                            warnings.push(Warning::CorruptDefaults(shown));
                            self.known = Some(signature(&self.path));
                            (Settings::default(), warnings)
                        }
                    }
                }
            },
        }
    }

    /// The CLI's and the watcher's load: the file as it is, or why it cannot be used.
    pub fn load_strict(&self) -> Result<(Settings, LoadReport), Unavailable> {
        let data = match read_with_retry(&self.path) {
            Ok(d) => d,
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Err(Unavailable::Missing),
            Err(_) => return Err(Unavailable::Unreadable),
        };
        self.parse(&data).ok_or(Unavailable::Corrupt)
    }

    /// Saves. Takes the lock (CLI: `strict`, a busy lock or a secret that cannot be sealed writes nothing), keeps
    /// `.bak`, the daily copy (strict) and the rotating backups.
    pub fn save(&mut self, settings: &Settings, strict: bool) -> Result<(), SaveError> {
        let data = settings.to_bytes(self.codec, strict).map_err(SaveError::Seal)?;
        let _guard = lock(&self.path, LOCK_WAIT, strict).map_err(|_| SaveError::Busy)?;
        if fs::read(&self.path).ok().as_deref() == Some(&data[..]) {
            self.known = Some(signature(&self.path));
            return Ok(());
        }
        let now = Local::now().naive_local();
        if strict {
            self.daily_copy(&now);
        }
        self.rotate_backup(&now, false);
        atomic_write(&self.path, &data, Some((&bak_path(&self.path), &is_valid_config))).map_err(SaveError::Io)?;
        self.known = Some(signature(&self.path));
        Ok(())
    }

    fn daily_copy(&self, now: &NaiveDateTime) {
        let daily = daily_bak_path(&self.path);
        let today = now.date();
        let fresh = fs::metadata(&daily)
            .and_then(|m| m.modified())
            .map(|t| chrono::DateTime::<Local>::from(t).date_naive() == today)
            .unwrap_or(false);
        if !fresh && let Ok(old) = fs::read(&self.path) && is_valid_config(&old) {
            let _ = atomic_write(&daily, &old, None);
        }
    }

    /// A backup of the file as it is, however new the last one is (before other PCs' items come in).
    pub fn backup_now(&self) {
        self.rotate_backup(&Local::now().naive_local(), true);
    }

    fn rotate_backup(&self, now: &NaiveDateTime, at_once: bool) {
        let dir = backups_dir(&self.path);
        let names: Vec<String> = fs::read_dir(&dir)
            .map(|it| it.flatten().map(|e| e.file_name().to_string_lossy().to_string()).collect())
            .unwrap_or_default();
        if !at_once && !backup::due(&names, now) {
            return;
        }
        let Ok(old) = fs::read(&self.path) else { return };
        if !is_valid_config(&old) {
            return;
        }
        let name = backup::file_name(now);
        if atomic_write(&dir.join(&name), &old, None).is_ok() {
            let mut all = names;
            all.push(name);
            for gone in backup::to_delete(&all) {
                let _ = fs::remove_file(dir.join(gone));
            }
        }
    }

    /// The backups (newest first) for the restore page.
    pub fn backups(&self) -> Vec<(NaiveDateTime, PathBuf)> {
        let dir = backups_dir(&self.path);
        let mut out: Vec<(NaiveDateTime, PathBuf)> = fs::read_dir(&dir)
            .map(|it| {
                it.flatten()
                    .filter_map(|e| backup::parse_name(&e.file_name().to_string_lossy()).map(|t| (t, e.path())))
                    .collect()
            })
            .unwrap_or_default();
        out.sort_by_key(|b| std::cmp::Reverse(b.0));
        out
    }

    /// Did someone else change the file since the last load/save? The first call only sets the baseline.
    pub fn changed_externally(&mut self) -> bool {
        let now = signature(&self.path);
        match self.known {
            None => {
                self.known = Some(now);
                false
            }
            Some(known) => known != now,
        }
    }

    /// Reads an external change strictly; the change is consumed only when the read succeeds.
    pub fn read_external_change(&mut self) -> Option<Result<(Settings, LoadReport), Unavailable>> {
        if !self.changed_externally() {
            return None;
        }
        let sig = signature(&self.path);
        let result = self.load_strict();
        if result.is_ok() {
            self.known = Some(sig);
        }
        Some(result)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use fk_core::config::NoCodec;
    use fk_core::records::ExpansionRecord;

    fn temp_dir(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("fk2-test-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn lock_name_matches_1x_for_the_same_file() {
        // 1.x: sha1(normcase(realpath(path))) → the same for every spelling
        let dir = temp_dir("lock");
        let p = dir.join("config.json");
        fs::write(&p, b"{}").unwrap();
        let other = PathBuf::from(p.to_string_lossy().to_uppercase().replace('\\', "/"));
        assert_eq!(lock_name(&p), lock_name(&other));
        assert!(lock_name(&p).starts_with("Local\\FlexiKey.settings."));
        assert_eq!(lock_name(&p).len(), "Local\\FlexiKey.settings.".len() + 20);
        let g = lock(&p, LOCK_WAIT, true).unwrap();
        assert!(g.owned());
        let nested = lock(&p, LOCK_WAIT, true).unwrap();
        assert!(nested.owned());
        drop(nested);
        drop(g);
        // another thread can take it after release
        let q = p.clone();
        assert!(std::thread::spawn(move || lock(&q, Duration::from_millis(100), true).is_ok()).join().unwrap());
    }

    #[test]
    fn lock_blocks_other_threads_while_held() {
        let dir = temp_dir("lock2");
        let p = dir.join("config.json");
        let g = lock(&p, LOCK_WAIT, true).unwrap();
        let q = p.clone();
        let busy = std::thread::spawn(move || lock(&q, Duration::from_millis(100), true).err()).join().unwrap();
        assert_eq!(busy, Some(Busy));
        let q = p.clone();
        let lenient = std::thread::spawn(move || lock(&q, Duration::from_millis(50), false).map(|g| g.owned()))
            .join()
            .unwrap();
        assert_eq!(lenient, Ok(false));
        drop(g);
    }

    #[test]
    fn save_writes_bak_and_backups_and_skips_identical_content() {
        let dir = temp_dir("save");
        let p = dir.join("config.json");
        let mut store = Store::new(p.clone(), &NoCodec);
        let (mut s, w) = store.load();
        assert!(w.is_empty());
        store.save(&s, false).unwrap();
        assert!(p.is_file());
        assert!(!bak_path(&p).exists()); // nothing to back up yet
        s.expansions.push(ExpansionRecord::new("imza", "x", false, false, false, false, None));
        store.save(&s, true).unwrap();
        assert!(is_valid_config(&fs::read(bak_path(&p)).unwrap()));
        assert!(daily_bak_path(&p).exists());
        assert_eq!(store.backups().len(), 1);
        let before = signature(&p);
        store.save(&s, false).unwrap(); // identical: no write
        assert_eq!(signature(&p), before);
        assert!(!store.changed_externally());
        let leftovers: Vec<_> = fs::read_dir(&dir).unwrap().flatten().filter(|e| e.file_name().to_string_lossy().ends_with(".tmp")).collect();
        assert!(leftovers.is_empty());
    }

    #[test]
    fn corrupt_file_is_quarantined_and_bak_restored() {
        let dir = temp_dir("corrupt");
        let p = dir.join("config.json");
        fs::write(bak_path(&p), br#"{"theme": "dark"}"#).unwrap();
        fs::write(&p, b"{broken").unwrap();
        let mut store = Store::new(p.clone(), &NoCodec);
        let (s, w) = store.load();
        assert_eq!(s.theme(), "dark");
        assert!(matches!(&w[0], Warning::CorruptRestored(q) if q.contains("config.json.corrupt-")));
        assert!(is_valid_config(&fs::read(&p).unwrap()));
        // without a .bak: defaults
        fs::remove_file(bak_path(&p)).unwrap();
        fs::write(&p, b"[1,2]").unwrap();
        let (s, w) = store.load();
        assert_eq!(s, Settings::default());
        assert!(matches!(w[0], Warning::CorruptDefaults(_)));
        assert_eq!(store.load_strict().err(), Some(Unavailable::Missing));
    }

    #[test]
    fn invalid_records_keep_a_copy_and_external_changes_are_seen() {
        let dir = temp_dir("invalid");
        let p = dir.join("config.json");
        fs::write(&p, br#"{"expansions": [{"trigger": "a", "replacement": "b"}, 7]}"#).unwrap();
        let mut store = Store::new(p.clone(), &NoCodec);
        let (s, w) = store.load();
        assert_eq!(s.expansions.len(), 1);
        match &w[0] {
            Warning::InvalidRecords(1, copy) => assert!(fs::read(copy).unwrap().ends_with(b"7]}")),
            other => panic!("{other:?}"),
        }
        assert!(!store.changed_externally());
        std::thread::sleep(Duration::from_millis(20));
        fs::write(&p, br#"{"theme": "light"}"#).unwrap();
        let (changed, _) = store.read_external_change().unwrap().unwrap();
        assert_eq!(changed.theme(), "light");
        assert!(store.read_external_change().is_none());
        assert_eq!(Store::new(dir.join("nope.json"), &NoCodec).load_strict().err(), Some(Unavailable::Missing));
    }
}
