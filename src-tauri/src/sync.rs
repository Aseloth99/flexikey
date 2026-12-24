//! Syncing with other PCs through a folder they all see: the files around fk-core's `sync` (which holds the rules).
//!
//! `sync.json` beside the settings keeps the chosen folder, this PC's id and what is known of the items (never a secret
//! value). In the folder every PC has one file of its own: `FlexiKey\<PC name>-<id>.json`. A round reads the others',
//! brings the settings in step and writes its own. The settings are saved first: whatever breaks in between, the next
//! round finds the same items again and nothing looks deleted.
use std::collections::HashMap;
use std::hash::{BuildHasher, Hasher};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use fk_core::sync::{self as rules, Changes, Known, Shared, Unusable};
use fk_win::settings_io::{Signature, atomic_write, read_with_retry, signature};
use serde_json::{Value, json};
use tauri::{AppHandle, Manager};

use crate::appstate::AppState;

/// The folder is looked at this often; a change here goes out sooner.
const LOOK: Duration = Duration::from_secs(5);
/// After a save that failed (a full disk) the next try waits.
const AFTER_FAILURE: Duration = Duration::from_secs(60);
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
    shared: Option<Shared>,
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
}

pub struct Sync {
    file: PathBuf,
    pc: String,
    /// Held during a whole round, reading and writing included.
    work: Mutex<Work>,
    view: Mutex<View>,
    /// The settings here cannot be trusted to be complete (a damaged or missing file): what is known comes back.
    pub rejoin: AtomicBool,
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
        let text = |key: &str| v.get(key).and_then(Value::as_str).filter(|s| !s.is_empty()).map(str::to_string);
        let work = Work {
            folder: text("folder").map(PathBuf::from),
            hotkeys: v.get("hotkeys") == Some(&Value::Bool(true)),
            device: text("device").unwrap_or_else(new_id),
            known: Known::read(&v),
            saved,
            files: HashMap::new(),
        };
        let state = if work.folder.is_some() { State::Ok } else { State::Off };
        let view = View { state, folder: work.folder.clone(), hotkeys: work.hotkeys, ..View::default() };
        Sync { file, pc: pc.into(), work: Mutex::new(work), view: Mutex::new(view), rejoin: AtomicBool::new(false) }
    }

    pub fn view(&self) -> View {
        lock(&self.view).clone()
    }

    pub fn is_on(&self) -> bool {
        lock(&self.view).folder.is_some()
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
        w.known = Known::default();
        w.files.clear();
    }

    pub fn stop(&self, app: &AppState) {
        let mut w = lock(&self.work);
        self.leave(&mut w);
        let _ = self.save(&mut w);
        self.show(app, View { hotkeys: w.hotkeys, ..View::default() });
    }

    pub fn set_hotkeys(&self, app: &AppState, on: bool) {
        let mut w = lock(&self.work);
        if on && !w.hotkeys && w.folder.is_some() {
            // the hotkeys join now, the way everything did in the beginning: first what is known of the expansions is
            // brought up to date, for joining takes nothing as deleted
            self.round_with(app, &mut w);
            w.known.joined = false;
        }
        w.hotkeys = on;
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
        if !folder.is_dir() {
            view.state = State::FolderMissing;
            view.devices = self.view().devices;
            self.show(app, view);
            return Changes::default();
        }
        read_files(&shared_dir(&folder), &mut w.files);
        // a copied program folder brings its id along: two PCs must never write the same file
        let mut own = self.own_file(&folder, &w.device);
        if w.files.values().filter_map(|f| f.shared.as_ref()).any(|s| s.device == w.device && s.name != self.pc) {
            w.device = new_id();
            own = self.own_file(&folder, &w.device);
        }
        let others: Vec<Shared> = w.files.values().filter_map(|f| f.shared.clone()).filter(|s| s.device != w.device).collect();

        let now = chrono::Utc::now().timestamp_millis();
        let one = |s: &mut _, rejoin: bool| {
            let mut known = w.known.clone();
            known.joined &= !rejoin;
            let changes = rules::round(s, &mut known, &others, &w.device, w.hotkeys, now);
            (known, changes)
        };
        // Most rounds change nothing: tried on a copy first, saved only when there is something to save.
        let (mut settings, mut rejoin) = app.with_settings(|s| (s.clone(), self.rejoin.swap(false, Ordering::SeqCst)));
        let (mut known, mut changes) = one(&mut settings, rejoin);
        if changes.total() > 0 {
            let done = app.change(|s| {
                rejoin |= self.rejoin.swap(false, Ordering::SeqCst);
                Ok(one(s, rejoin))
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
        w.known = known;
        if let Err(e) = self.save(w) {
            crate::log_tagged(&app.dir, "sync", &format!("sync.json: {e}"));
        }

        let there = w.files.get(&own).and_then(|f| f.shared.as_ref());
        view.state = State::Ok;
        if there.is_none_or(|s| s.items != w.known.items) {
            let mine = Shared { device: w.device.clone(), name: self.pc.clone(), written: now, items: w.known.items.clone() };
            let bytes = serde_json::to_vec_pretty(&mine.to_value()).unwrap_or_default();
            match std::fs::create_dir_all(shared_dir(&folder)).and_then(|_| atomic_write(&own, &bytes, None)) {
                Ok(()) => {
                    w.files.insert(own.clone(), Read { signature: signature(&own), shared: Some(mine), too_new: false });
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
        view.devices = others.iter().map(|s| (s.name.clone(), s.written)).collect();
        view.devices.sort_by(|a, b| a.0.to_lowercase().cmp(&b.0.to_lowercase()).then(b.1.cmp(&a.1)));
        self.show(app, view);
        changes
    }
}

/// Reads what is new in the folder. A file that is half there (the drive is still loading it) leaves the version read before.
fn read_files(dir: &Path, files: &mut HashMap<PathBuf, Read>) {
    let found: Vec<PathBuf> = std::fs::read_dir(dir)
        .into_iter()
        .flatten()
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.extension().is_some_and(|x| x.eq_ignore_ascii_case("json")))
        .take(200)
        .collect();
    files.retain(|path, _| found.contains(path));
    for path in found {
        let signature = signature(&path);
        if files.get(&path).is_some_and(|f| f.signature == signature) {
            continue;
        }
        if std::fs::metadata(&path).map_or(u64::MAX, |m| m.len()) > rules::MAX_FILE_BYTES {
            continue;
        }
        let Ok(bytes) = read_with_retry(&path) else { continue };
        let before = files.remove(&path).and_then(|f| f.shared);
        let (shared, too_new) = match Shared::parse(&bytes) {
            Ok(s) => (Some(s), false),
            Err(Unusable::TooNew) => (before, true),
            Err(Unusable::NotOurs) => (before, false),
        };
        files.insert(path, Read { signature, shared, too_new });
    }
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
            state.sync.round(&state);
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
