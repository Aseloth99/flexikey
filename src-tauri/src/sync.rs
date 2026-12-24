//! Syncing with other PCs through a folder they all see: the files around fk-core's `sync` (which holds the rules).
//!
//! `sync.json` beside the settings keeps the chosen folder, this PC's id and what is known of the items (never a secret
//! value). In the folder every PC has one file of its own: `FlexiKey\<PC name>-<id>.json`. A round reads the others',
//! brings the settings in step and writes its own. The settings are saved first: whatever breaks in between, the next
//! round finds the same items again and nothing looks deleted.
use std::collections::{BTreeMap, HashMap, HashSet};
use std::hash::{BuildHasher, Hasher};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use fk_core::config::Settings;
use fk_core::sync::{self as rules, Changes, Known, Shared, Unusable};
use fk_win::settings_io::{Signature, atomic_write, read_with_retry, signature};
use serde_json::{Value, json};
use tauri::{AppHandle, Manager};

use crate::appstate::AppState;

/// The folder is looked at this often; a change here goes out sooner.
const LOOK: Duration = Duration::from_secs(5);
/// After a save that failed (a full disk) the next try waits.
const AFTER_FAILURE: Duration = Duration::from_secs(60);
/// This PC's file says at least this often that the PC is still there.
const SIGN_OF_LIFE_MS: i64 = 30 * 24 * 3600 * 1000;
/// At most so many files are read, and so much of them kept.
const MAX_FILES: usize = 64;
const MAX_TOTAL: u64 = 5 * rules::MAX_FILE_BYTES;
const SUBFOLDER: &str = "FlexiKey";

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub enum State {
    #[default]
    Off,
    Ok,
    /// The folder is not there now (a drive that is off); it goes on when it is back.
    FolderMissing,
    WriteFailed,
    SaveFailed,
}

impl State {
    pub fn word(self) -> &'static str {
        match self {
            State::Off => "off",
            State::Ok => "ok",
            State::FolderMissing => "folder_missing",
            State::WriteFailed => "write_failed",
            State::SaveFailed => "save_failed",
        }
    }
}

/// What the settings page shows.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct View {
    pub state: State,
    pub folder: Option<PathBuf>,
    pub hotkeys: bool,
    /// The other PCs: name and when their items last changed (ms).
    pub devices: Vec<(String, i64)>,
    /// A file in the folder comes from a newer FlexiKey: this one must be updated first.
    pub too_new: bool,
}

struct Read {
    signature: Signature,
    bytes: u64,
    shared: Option<Arc<Shared>>,
    too_new: bool,
}

#[derive(Default)]
struct Work {
    folder: Option<PathBuf>,
    hotkeys: bool,
    device: String,
    known: Known,
    /// `sync.json` as it is on disk.
    saved: Vec<u8>,
    files: HashMap<PathBuf, Read>,
    /// The state of the settings (`AppState::rev`) the last complete round saw.
    seen: Option<u64>,
}

pub struct Sync {
    file: PathBuf,
    pc: String,
    /// Held during a whole round, reading and writing included.
    work: Mutex<Work>,
    view: Mutex<View>,
    /// The settings here cannot be trusted to be complete (a damaged or missing file): what is known comes back.
    pub rejoin: AtomicBool,
    /// `Known::ask`, for the engine (which asks while a round holds `work`).
    asks: Mutex<BTreeMap<String, String>>,
}

fn new_id() -> String {
    let part = || std::collections::hash_map::RandomState::new().build_hasher().finish();
    format!("{:016x}{:016x}", part(), part())
}

/// The PCs' files lie in a folder of their own, whichever of the two was chosen.
fn shared_dir(folder: &Path) -> PathBuf {
    let own = folder.file_name().is_some_and(|n| n.eq_ignore_ascii_case(SUBFOLDER));
    if own { folder.to_path_buf() } else { folder.join(SUBFOLDER) }
}

/// The user's OneDrive folders on this PC (the settings page offers them).
pub fn suggestions() -> Vec<PathBuf> {
    let mut found: Vec<PathBuf> = Vec::new();
    for name in ["OneDrive", "OneDriveConsumer", "OneDriveCommercial"] {
        if let Some(p) = std::env::var_os(name).map(PathBuf::from).filter(|p| p.is_dir() && !found.contains(p)) {
            found.push(p);
        }
    }
    found
}

impl Sync {
    pub fn load(dir: &Path) -> Sync {
        let name = std::env::var("COMPUTERNAME").unwrap_or_default();
        Sync::load_as(dir, if name.is_empty() { "PC" } else { &name })
    }

    pub fn load_as(dir: &Path, pc: &str) -> Sync {
        let file = dir.join("sync.json");
        let saved = read_with_retry(&file).unwrap_or_default();
        let v: Value = serde_json::from_slice(&saved).unwrap_or_default();
        let mut known = Known::read(&v);
        let hotkeys = v.get("hotkeys") == Some(&Value::Bool(true));
        known.hotkeys_joined &= hotkeys;
        let asks = Mutex::new(known.ask.clone());
        let text = |key: &str| v.get(key).and_then(Value::as_str).filter(|s| !s.is_empty()).map(str::to_string);
        let work = Work {
            folder: text("folder").map(PathBuf::from),
            hotkeys,
            device: text("device").unwrap_or_else(new_id),
            known,
            saved,
            files: HashMap::new(),
            seen: None,
        };
        let state = if work.folder.is_some() { State::Ok } else { State::Off };
        let view = View { state, folder: work.folder.clone(), hotkeys: work.hotkeys, ..View::default() };
        Sync { file, pc: pc.into(), work: Mutex::new(work), view: Mutex::new(view), rejoin: AtomicBool::new(false), asks }
    }

    pub fn view(&self) -> View {
        lock(&self.view).clone()
    }

    pub fn is_on(&self) -> bool {
        lock(&self.view).folder.is_some()
    }

    /// The hotkeys of `s` that came from the folder, start a program and were never allowed here.
    pub fn asks(&self, s: &Settings) -> HashSet<String> {
        let asks = lock(&self.asks);
        let asked = |r: &&fk_core::records::HotkeyRecord| asks.get(&format!("h:{}", r.identity())).is_some_and(|what| rules::starts(r).as_ref() == Some(what));
        if asks.is_empty() { HashSet::new() } else { s.hotkeys.iter().filter(asked).map(|r| r.identity()).collect() }
    }

    /// The user said yes to a hotkey that came from the folder and to what it starts (only to that: a round may have
    /// brought something else while the question was open).
    pub fn allow(&self, id: &str, command: &str) {
        let key = format!("h:{id}");
        let answered = |asks: &mut BTreeMap<String, String>| {
            let same = asks.get(&key).and_then(|what| what.split_once(": ")).is_some_and(|(_, c)| c == command);
            same && asks.remove(&key).is_some()
        };
        answered(&mut lock(&self.asks));
        let mut w = lock(&self.work);
        answered(&mut lock(&self.asks)); // a round that was going on may have put it back
        if answered(&mut w.known.ask) {
            let _ = self.save(&mut w);
        }
    }

    fn save(&self, w: &mut Work) -> std::io::Result<()> {
        let mut v = w.known.to_value();
        if let Value::Object(o) = &mut v {
            o.insert("folder".into(), json!(w.folder.as_ref().map(|f| f.display().to_string())));
            o.insert("hotkeys".into(), json!(w.hotkeys));
            o.insert("device".into(), json!(w.device));
        }
        let bytes = serde_json::to_vec(&v).unwrap_or_default();
        if bytes != w.saved {
            atomic_write(&self.file, &bytes, None)?;
            w.saved = bytes;
        }
        Ok(())
    }

    /// Begins with this folder (or goes on in another one): the first round follows at once.
    pub fn choose(&self, app: &AppState, folder: &Path) -> Result<Changes, String> {
        if !folder.is_absolute() || !folder.is_dir() || folder.starts_with(&app.dir) {
            return Err("sync_bad_folder".into());
        }
        if let Err(e) = std::fs::create_dir_all(shared_dir(folder)) {
            crate::log_tagged(&app.dir, "sync", &format!("folder refused: {e}"));
            return Err("sync_write_failed".into());
        }
        let mut w = lock(&self.work);
        self.leave(&mut w);
        w.folder = Some(folder.to_path_buf());
        app.backup_now(); // the folder's version of an item may take the place of the one here
        let changes = self.round_with(app, &mut w);
        match self.view().state {
            State::Ok => Ok(changes),
            // nothing half-on: the page says why and stays as it was
            bad => {
                w.folder = None;
                let _ = self.save(&mut w);
                self.show(app, View { hotkeys: w.hotkeys, ..View::default() });
                Err(format!("sync_{}", bad.word()))
            }
        }
    }

    /// Takes this PC's file out of the folder and forgets what was known. The items stay on every PC.
    fn leave(&self, w: &mut Work) {
        if let Some(folder) = w.folder.take() {
            let _ = std::fs::remove_file(self.own_file(&folder, &w.device));
        }
        // what came from the folder stays, and so does the question about it
        w.known = Known { ask: std::mem::take(&mut w.known.ask), ..Known::default() };
        w.files.clear();
        w.seen = None;
    }

    pub fn stop(&self, app: &AppState) {
        let mut w = lock(&self.work);
        self.leave(&mut w);
        let _ = self.save(&mut w);
        self.show(app, View { hotkeys: w.hotkeys, ..View::default() });
    }

    pub fn set_hotkeys(&self, app: &AppState, on: bool) {
        let mut w = lock(&self.work);
        w.hotkeys = on;
        w.seen = None;
        lock(&self.view).hotkeys = on;
        self.round_with(app, &mut w);
        let _ = self.save(&mut w);
        app.bump();
    }

    pub fn round(&self, app: &AppState) -> Changes {
        self.round_with(app, &mut lock(&self.work))
    }

    fn show(&self, app: &AppState, view: View) {
        let mut now = lock(&self.view);
        if *now != view {
            *now = view;
            drop(now);
            app.bump();
        }
    }

    fn own_file(&self, folder: &Path, device: &str) -> PathBuf {
        let name: String = self.pc.chars().map(|c| if c.is_alphanumeric() || c == '-' { c } else { '_' }).take(40).collect();
        shared_dir(folder).join(format!("{name}-{}.json", &device[..device.len().min(8)]))
    }

    fn round_with(&self, app: &AppState, w: &mut Work) -> Changes {
        let Some(folder) = w.folder.clone() else { return Changes::default() };
        let mut view = View { folder: Some(folder.clone()), hotkeys: w.hotkeys, ..View::default() };
        let rev = app.rev.load(Ordering::Relaxed);
        let there = folder.is_dir();
        let news = there && read_files(&shared_dir(&folder), &mut w.files);
        // nothing new, neither here nor there
        let last = if there { State::Ok } else { State::FolderMissing };
        if !news && w.seen == Some(rev) && self.view().state == last && !self.rejoin.load(Ordering::SeqCst) {
            return Changes::default();
        }
        // a copied program folder brings its id along: two PCs must never write the same file
        let mut own = self.own_file(&folder, &w.device);
        if w.files.values().filter_map(|f| f.shared.as_ref()).any(|s| s.device == w.device && s.name != self.pc) {
            w.device = new_id();
            own = self.own_file(&folder, &w.device);
        }
        let read: Vec<Arc<Shared>> = w.files.values().filter_map(|f| f.shared.clone()).collect();
        let files: Vec<&Shared> = read.iter().map(|s| s.as_ref()).collect();
        // while the folder is away, only what changes here is noted
        let files = there.then_some(files.as_slice());

        let now = chrono::Utc::now().timestamp_millis();
        let one = |s: &mut _, rejoin: bool| {
            let mut known = w.known.clone();
            known.joined &= !rejoin;
            known.hotkeys_joined &= !rejoin;
            let changes = rules::round(s, &mut known, files, &w.device, w.hotkeys, now);
            (known, changes)
        };
        // Most rounds change nothing: tried on a copy first, saved only when there is something to save.
        let (mut settings, mut rejoin) = app.with_settings(|s| (s.clone(), self.rejoin.swap(false, Ordering::SeqCst)));
        let (mut known, mut changes) = one(&mut settings, rejoin);
        if changes.total() > 0 {
            if !changes.lost.is_empty() {
                app.backup_now(); // the text of this PC is in there
            }
            let done = app.change(|s| {
                rejoin |= self.rejoin.swap(false, Ordering::SeqCst);
                let done = one(s, rejoin);
                // the engine gets the new hotkeys in a moment: it must know by then what to ask about
                lock(&self.asks).extend(done.0.ask.clone());
                Ok(done)
            });
            match done {
                Ok(d) => (known, changes) = d,
                Err(_) => {
                    self.rejoin.fetch_or(rejoin, Ordering::SeqCst);
                    view.state = State::SaveFailed;
                    self.show(app, view);
                    return Changes::default();
                }
            }
        }
        *lock(&self.asks) = known.ask.clone();
        w.known = known;
        w.seen = match self.save(w) {
            Ok(()) => Some(rev),
            Err(e) => {
                crate::log_tagged(&app.dir, "sync", &format!("sync.json: {e}"));
                None // tried again: after a restart, what came from the others would look like changes made here
            }
        };
        if !there {
            view.state = State::FolderMissing;
            view.devices = self.view().devices;
            self.show(app, view);
            return changes;
        }

        let last = w.files.get(&own).and_then(|f| f.shared.clone());
        view.state = State::Ok;
        let changed = last.as_ref().is_none_or(|s| s.items != w.known.items);
        if changed || last.as_ref().is_some_and(|s| s.alive.max(s.written) < now - SIGN_OF_LIFE_MS) {
            let written = last.filter(|_| !changed).map_or(now, |s| s.written);
            let mine = Shared { device: w.device.clone(), name: self.pc.clone(), written, alive: now, items: w.known.items.clone() };
            let bytes = serde_json::to_vec_pretty(&mine.to_value()).unwrap_or_default();
            match std::fs::create_dir_all(shared_dir(&folder)).and_then(|_| atomic_write(&own, &bytes, None)) {
                Ok(()) => {
                    let read = Read { signature: signature(&own), bytes: bytes.len() as u64, shared: Some(Arc::new(mine)), too_new: false };
                    w.files.insert(own.clone(), read);
                }
                Err(e) => {
                    if self.view().state != State::WriteFailed {
                        crate::log_tagged(&app.dir, "sync", &format!("writing failed: {e}"));
                    }
                    view.state = State::WriteFailed;
                }
            }
        }
        view.too_new = w.files.values().any(|f| f.too_new);
        view.devices = read.iter().filter(|s| s.device != w.device).map(|s| (s.name.clone(), s.written)).collect();
        view.devices.sort_by(|a, b| a.0.to_lowercase().cmp(&b.0.to_lowercase()).then(b.1.cmp(&a.1)));
        self.show(app, view);
        changes
    }
}

/// Reads what is new in the folder; true when something is. A file that is half there (the drive is still loading it)
/// leaves the version read before.
fn read_files(dir: &Path, files: &mut HashMap<PathBuf, Read>) -> bool {
    let found: Vec<PathBuf> = std::fs::read_dir(dir)
        .into_iter()
        .flatten()
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.extension().is_some_and(|x| x.eq_ignore_ascii_case("json")))
        .take(MAX_FILES)
        .collect();
    let before = files.len();
    files.retain(|path, _| found.contains(path));
    let mut news = files.len() != before;
    for path in found {
        let signature = signature(&path);
        if files.get(&path).is_some_and(|f| f.signature == signature) {
            continue;
        }
        let bytes = std::fs::metadata(&path).map_or(u64::MAX, |m| m.len());
        let others: u64 = files.iter().filter(|(p, _)| **p != path).map(|(_, f)| f.bytes).sum();
        if bytes > rules::MAX_FILE_BYTES.min(MAX_TOTAL.saturating_sub(others)) {
            continue;
        }
        let Ok(content) = read_with_retry(&path) else { continue };
        news = true;
        let before = files.remove(&path).and_then(|f| f.shared);
        let (shared, too_new) = match Shared::parse(&content) {
            Ok(s) => (Some(Arc::new(s)), false),
            Err(Unusable::TooNew) => (before, true),
            Err(Unusable::NotOurs) => (before, false),
        };
        files.insert(path, Read { signature, bytes, shared, too_new });
    }
    news
}

/// "imza, adres +3"
fn named(items: &[String]) -> String {
    let few = items.iter().take(3).map(|t| t.chars().take(30).collect()).collect::<Vec<String>>().join(", ");
    if items.len() > 3 { format!("{few} +{}", items.len() - 3) } else { few }
}

/// A thread of its own: a network folder that answers slowly holds up nothing else.
pub fn spawn(app: &AppHandle) -> std::io::Result<()> {
    let app = app.clone();
    std::thread::Builder::new().name("FlexiKey-sync".into()).spawn(move || {
        let state = app.state::<Arc<AppState>>().inner().clone();
        let (mut rev, mut looked) = (0, None::<Instant>);
        while !state.quitting.load(Ordering::Relaxed) {
            std::thread::sleep(Duration::from_secs(1));
            if !state.sync.is_on() {
                looked = None;
                continue;
            }
            let now = state.rev.load(Ordering::Relaxed);
            let failed = matches!(state.sync.view().state, State::SaveFailed | State::WriteFailed);
            let wait = if failed { AFTER_FAILURE } else { LOOK };
            if (now == rev || failed) && looked.is_some_and(|t| t.elapsed() < wait) {
                continue;
            }
            (rev, looked) = (now, Some(Instant::now()));
            let lost = state.sync.round(&state).lost;
            if !lost.is_empty() {
                crate::notify(&app, "info", "sync_conflict", &named(&lost), "", false);
            }
        }
    })?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use fk_core::records::{ExpansionRecord, HotkeyRecord};

    struct Folder(PathBuf);
    impl Folder {
        fn new(name: &str) -> Folder {
            let dir = std::env::temp_dir().join(format!("fk-sync-{name}-{}", new_id()));
            std::fs::create_dir_all(dir.join("bulut")).unwrap();
            Folder(dir)
        }
        fn cloud(&self) -> PathBuf {
            self.0.join("bulut")
        }
        fn pc(&self, name: &str) -> AppState {
            AppState::in_folder(&self.0.join(name), name)
        }
        fn files(&self) -> Vec<PathBuf> {
            let mut all: Vec<PathBuf> =
                std::fs::read_dir(self.cloud().join(SUBFOLDER)).into_iter().flatten().flatten().map(|e| e.path()).collect();
            all.sort();
            all
        }
        fn text(&self) -> String {
            self.files().iter().map(|p| std::fs::read_to_string(p).unwrap()).collect()
        }
    }
    impl Drop for Folder {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    fn set(pc: &AppState, trigger: &str, text: &str, secret: bool) {
        pc.change(|s| {
            s.expansions.retain(|r| r.trigger != trigger);
            s.expansions.push(ExpansionRecord::new(trigger, text, false, secret, false, false, None));
            Ok(())
        })
        .unwrap();
    }

    fn get(pc: &AppState, trigger: &str) -> Option<String> {
        pc.with_settings(|s| s.expansions.iter().find(|r| r.trigger == trigger).map(|r| r.replacement.clone()))
    }

    #[test]
    fn two_pcs_share_a_folder() {
        let f = Folder::new("iki");
        let (ev, okul) = (f.pc("EV"), f.pc("OKUL"));
        set(&ev, "mail1", "Çınar Sokak 5", false);
        set(&ev, "pp", "cok-gizli-parola", true);
        set(&okul, "adres", "Karaman", false);
        assert!(okul.backups().is_empty());
        ev.sync.choose(&ev, &f.cloud()).unwrap();
        let joined = okul.sync.choose(&okul, &f.cloud()).unwrap();
        assert_eq!((joined.added, okul.sync.view().devices.len()), (1, 1));
        assert!(std::fs::read_to_string(&okul.backups()[0].1).unwrap().contains("Karaman"));
        ev.sync.round(&ev);
        assert_eq!((get(&okul, "mail1").as_deref(), get(&ev, "adres").as_deref()), (Some("Çınar Sokak 5"), Some("Karaman")));
        assert_eq!(f.files().len(), 2, "one file for each PC");
        assert!(!f.text().contains("cok-gizli") && !f.text().contains("e:pp") && get(&okul, "pp").is_none());
        assert!(!std::fs::read_to_string(f.0.join("EV/sync.json")).unwrap().contains("cok-gizli"));

        // a change goes over and is on disk there; a round without changes writes nothing
        set(&okul, "mail1", "Selvi Sokak 8", false);
        okul.sync.round(&okul);
        assert_eq!(ev.sync.round(&ev).updated, 1);
        assert!(std::fs::read_to_string(f.0.join("EV/config.json")).unwrap().contains("Selvi Sokak 8"));
        okul.sync.round(&okul);
        let before: Vec<_> = f.files().iter().map(|p| signature(p)).collect();
        for _ in 0..3 {
            assert_eq!(ev.sync.round(&ev).total() + okul.sync.round(&okul).total(), 0);
        }
        assert_eq!(f.files().iter().map(|p| signature(p)).collect::<Vec<_>>(), before);

        // the program starts again: it goes on where it was, a deletion made meanwhile is one
        drop(okul);
        let okul = f.pc("OKUL");
        assert!(okul.sync.is_on());
        okul.change(|s| { s.expansions.retain(|r| r.trigger != "adres"); Ok(()) }).unwrap();
        okul.sync.round(&okul);
        assert_eq!(ev.sync.round(&ev).removed, 1);

        // left: the file goes, the items stay, and the other PC loses nothing
        okul.sync.stop(&okul);
        assert!(!okul.sync.is_on() && f.files().len() == 1);
        assert_eq!(ev.sync.round(&ev).total(), 0);
        assert!(get(&okul, "mail1").is_some() && get(&ev, "mail1").is_some());
    }

    /// A round on both, twice.
    fn settle(a: &AppState, b: &AppState) {
        for pc in [a, b, a, b] {
            pc.sync.round(pc);
        }
    }

    #[test]
    fn what_is_deleted_there_goes_here_and_what_loses_is_in_the_backups() {
        let f = Folder::new("sil");
        let (ev, okul) = (f.pc("EV"), f.pc("OKUL"));
        set(&ev, "eski", "1", false);
        set(&ev, "adres", "Karaman", false);
        ev.sync.choose(&ev, &f.cloud()).unwrap();
        okul.sync.choose(&okul, &f.cloud()).unwrap();
        // never touched since syncing began, and deleted on the other PC
        okul.change(|s| { s.expansions.retain(|r| r.trigger != "eski"); Ok(()) }).unwrap();
        settle(&okul, &ev);
        assert!(get(&ev, "eski").is_none() && get(&okul, "eski").is_none());
        // the network drive is away: both write, the later one stays, the other text is kept
        let away = f.0.join("baska");
        std::fs::rename(f.cloud(), &away).unwrap();
        set(&ev, "adres", "Ev adresi", false);
        ev.sync.round(&ev);
        std::thread::sleep(Duration::from_millis(5));
        set(&okul, "adres", "Okul adresi", false);
        okul.sync.round(&okul);
        std::fs::rename(&away, f.cloud()).unwrap();
        std::thread::sleep(Duration::from_millis(1100)); // backups are named by the second
        okul.sync.round(&okul);
        assert_eq!(ev.sync.round(&ev).lost, ["adres"]);
        settle(&okul, &ev);
        assert_eq!((get(&ev, "adres").as_deref(), get(&okul, "adres").as_deref()), (Some("Okul adresi"), Some("Okul adresi")));
        assert!(ev.backups().iter().any(|(_, p)| std::fs::read_to_string(p).unwrap().contains("Ev adresi")));
    }

    #[test]
    fn a_backup_that_comes_back_opens_no_secret_and_saves_what_was_here() {
        let f = Folder::new("yedek");
        let (ev, okul) = (f.pc("EV"), f.pc("OKUL"));
        set(&ev, "iban", "TR-acik-iban", false);
        ev.sync.choose(&ev, &f.cloud()).unwrap();
        okul.sync.choose(&okul, &f.cloud()).unwrap();
        ev.backup_now();
        let old = ev.backups()[0].1.clone();
        set(&ev, "iban", "TR-acik-iban", true);
        set(&ev, "son", "az önce yazıldı", false);
        settle(&ev, &okul);
        std::thread::sleep(Duration::from_millis(1100));
        ev.restore_backup(&old).unwrap();
        settle(&ev, &okul);
        assert!(ev.with_settings(|s| s.expansions[0].is_secret_slot()) && !f.text().contains("TR-acik"));
        assert!(get(&okul, "son").is_none(), "the lists are the same on every PC");
        assert!(ev.backups().iter().any(|(_, p)| std::fs::read_to_string(p).unwrap().contains("az önce")));
    }

    #[test]
    fn a_program_from_another_pc_is_allowed_once() {
        let f = Folder::new("izin");
        let (ev, okul) = (f.pc("EV"), f.pc("OKUL"));
        ev.change(|s| { s.hotkeys.push(HotkeyRecord::new("ctrl+alt+f7", "run_program", "calc.exe")); Ok(()) }).unwrap();
        for pc in [&ev, &okul] {
            pc.sync.choose(pc, &f.cloud()).unwrap();
            pc.sync.set_hotkeys(pc, true);
        }
        // a settings file nobody can read takes no hotkey away anywhere
        ev.change(|s| { s.hotkeys.clear(); Ok(()) }).unwrap();
        ev.sync.rejoin.store(true, Ordering::SeqCst);
        settle(&ev, &okul);
        assert_eq!((ev.settings().hotkeys.len(), okul.settings().hotkeys.len()), (1, 1));
        let asks = |pc: &AppState| pc.with_settings(|s| pc.sync.asks(s)).len();
        assert_eq!((asks(&ev), asks(&okul)), (0, 1));
        // leaving the folder or starting again does not answer the question
        okul.sync.stop(&okul);
        drop(okul);
        let okul = f.pc("OKUL");
        assert_eq!(asks(&okul), 1);
        okul.sync.allow("ctrl+alt+f7", "baska.exe");
        assert_eq!(asks(&okul), 1, "the question was about another program");
        okul.sync.allow("ctrl+alt+f7", "calc.exe");
        drop(okul);
        let okul = f.pc("OKUL");
        assert_eq!(asks(&okul), 0);
    }

    #[test]
    fn a_broken_or_missing_settings_file_gets_its_items_back() {
        let f = Folder::new("bozuk");
        let (ev, okul) = (f.pc("EV"), f.pc("OKUL"));
        set(&ev, "bir", "1", false);
        set(&ev, "iki", "2", false);
        ev.sync.choose(&ev, &f.cloud()).unwrap();
        okul.sync.choose(&okul, &f.cloud()).unwrap();
        drop(okul);
        for gone in ["bozuk", "yok"] {
            let _ = std::fs::remove_file(f.0.join("OKUL/config.json.bak"));
            if gone == "yok" {
                std::fs::remove_file(f.0.join("OKUL/config.json")).unwrap();
            } else {
                std::fs::write(f.0.join("OKUL/config.json"), "{bozuk").unwrap();
            }
            let okul = f.pc("OKUL");
            assert!(get(&okul, "bir").is_none());
            assert_eq!(okul.sync.round(&okul).added, 2, "{gone}");
            assert_eq!(ev.sync.round(&ev).total(), 0, "{gone}");
        }
        // damaged from outside while the program runs: one record cannot be read
        let okul = f.pc("OKUL");
        okul.sync.round(&okul);
        assert!(okul.reload_external().is_none());
        std::thread::sleep(Duration::from_millis(30));
        std::fs::write(f.0.join("OKUL/config.json"), r#"{"expansions": [{"trigger": "bir", "replacement": "1"}, 7]}"#).unwrap();
        assert_eq!(okul.sync.round(&okul).total(), 0); // not seen yet: the watcher takes it
        okul.reload_external().unwrap().unwrap();
        assert_eq!(okul.sync.round(&okul).added, 1);
        assert_eq!((ev.sync.round(&ev).total(), get(&ev, "iki").as_deref()), (0, Some("2")));
    }

    #[test]
    fn a_folder_that_is_away_or_half_loaded_changes_nothing() {
        let f = Folder::new("yok");
        let (ev, okul) = (f.pc("EV"), f.pc("OKUL"));
        set(&ev, "bir", "1", false);
        ev.sync.choose(&ev, &f.cloud()).unwrap();
        okul.sync.choose(&okul, &f.cloud()).unwrap();
        let away = f.0.join("baska");
        std::fs::rename(f.cloud(), &away).unwrap();
        set(&ev, "iki", "2", false);
        assert_eq!((ev.sync.round(&ev).total(), ev.sync.view().state), (0, State::FolderMissing));
        std::fs::rename(&away, f.cloud()).unwrap();
        ev.sync.round(&ev);
        assert_eq!((ev.sync.view().state, okul.sync.round(&okul).added), (State::Ok, 1));
        // the drive writes a file in pieces, puts its own things beside it and removes one for a while
        let file = f.files().into_iter().find(|p| p.to_string_lossy().contains("EV-")).unwrap();
        let whole = std::fs::read(&file).unwrap();
        std::fs::write(&file, &whole[..whole.len() / 2]).unwrap();
        std::fs::write(f.cloud().join(SUBFOLDER).join("desktop.json"), "{}").unwrap();
        assert_eq!((okul.sync.round(&okul).total(), okul.sync.view().devices.len()), (0, 1));
        std::fs::remove_file(&file).unwrap();
        assert_eq!(okul.sync.round(&okul).total(), 0);
        ev.sync.round(&ev);
        assert!(file.is_file(), "an own file that is gone is written again");
        // a folder that cannot be used leaves things as they are
        assert_eq!(okul.sync.choose(&okul, &f.0.join("olmayan")), Err("sync_bad_folder".into()));
        assert!(okul.sync.is_on() && okul.sync.choose(&okul, &f.0.join("OKUL")).is_err());
    }

    #[test]
    fn a_copied_program_folder_becomes_a_pc_of_its_own() {
        let f = Folder::new("kopya");
        let ev = f.pc("EV");
        set(&ev, "bir", "1", false);
        ev.sync.choose(&ev, &f.cloud()).unwrap();
        std::fs::create_dir_all(f.0.join("OKUL")).unwrap();
        for name in ["config.json", "sync.json"] {
            std::fs::copy(f.0.join("EV").join(name), f.0.join("OKUL").join(name)).unwrap();
        }
        let okul = f.pc("OKUL");
        set(&okul, "iki", "2", false);
        okul.sync.round(&okul);
        assert_eq!((f.files().len(), ev.sync.round(&ev).added), (2, 1));
    }

    #[test]
    fn hotkeys_join_when_they_are_switched_on() {
        let f = Folder::new("tus");
        let (ev, okul) = (f.pc("EV"), f.pc("OKUL"));
        let add = |pc: &AppState, key: &str, url: &str| {
            pc.change(|s| { s.hotkeys.push(HotkeyRecord::new(key, "open_url", url)); Ok(()) }).unwrap();
        };
        add(&ev, "Ctrl+Alt+F7", "https://ev.example");
        add(&okul, "Ctrl+Alt+F8", "https://okul.example");
        ev.sync.choose(&ev, &f.cloud()).unwrap();
        okul.sync.choose(&okul, &f.cloud()).unwrap();
        assert!(!f.text().contains("example"));
        ev.sync.set_hotkeys(&ev, true);
        set(&okul, "bir", "1", false);
        okul.sync.set_hotkeys(&okul, true);
        ev.sync.round(&ev);
        assert_eq!((ev.settings().hotkeys.len(), okul.settings().hotkeys.len(), get(&ev, "bir").is_some()), (2, 2, true));
        // off again: nothing is deleted anywhere
        ev.sync.set_hotkeys(&ev, false);
        okul.sync.round(&okul);
        assert_eq!((ev.settings().hotkeys.len(), okul.settings().hotkeys.len()), (2, 2));
    }
}
