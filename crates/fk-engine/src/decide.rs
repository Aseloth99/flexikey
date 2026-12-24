//! The engine's decisions, without side effects: which key presses expand, what a hotkey does, what is blocked, what
//! a Backspace right after an expansion undoes. The runtime (runtime.rs) feeds it hook events and hotkey ids and
//! carries out the jobs it returns on the typing thread (deliver.rs).

use std::collections::{HashMap, HashSet};

use fk_core::casing::CaseForm;
use fk_core::commands::{self, Command};
use fk_core::config::Settings;
use fk_core::html;
use fk_core::records::{ExpansionRecord, HotkeyRecord};
use fk_core::shortcut::{self, Shortcut};
use fk_core::tracker::{KeyKind, KeyPress, Probe, WordTracker};
use fk_core::trigger::{Entry, TriggerIndex};
use fk_core::variables::fields_of;
use serde::Serialize;

/// Hotkey ids of FlexiKey's own hotkeys (user hotkeys are 1, 2, 3…).
pub const SEARCH_ID: u32 = 0xB000;
pub const PAUSE_ID: u32 = 0xB001;
/// The same hotkey again within this time is ignored (a key held down, a bouncing switch).
pub const DEBOUNCE: f64 = 0.4;
/// A Backspace this soon after an expansion takes it back.
pub const UNDO_WINDOW: f64 = 5.0;

/// The settings the engine works with.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Options {
    /// Lowercase exe names where nothing expands.
    pub excluded_apps: Vec<String>,
    pub expand_in_remote: bool,
    pub search_hotkey: String,
    pub pause_hotkey: String,
    pub undo_backspace: bool,
    /// The UI language is English (case rules and date names default to Turkish otherwise).
    pub english: bool,
    /// Hotkeys (their identities) from another PC that start a program: the user allows each one once.
    pub ask_first: HashSet<String>,
}

impl Options {
    /// `english`: the language the UI really uses ("auto" resolved by the caller).
    pub fn from_settings(s: &Settings, english: bool) -> Options {
        Options {
            excluded_apps: s.excluded_apps(),
            expand_in_remote: s.bool_of("expand_in_remote_windows"),
            search_hotkey: s.search_hotkey(),
            pause_hotkey: s.pause_hotkey(),
            undo_backspace: s.bool_of("undo_backspace"),
            english,
            ask_first: HashSet::new(),
        }
    }
}

/// What the typing thread writes.
#[derive(Debug, Clone, PartialEq)]
pub struct Insert {
    /// Backspaces first (the typed abbreviation, and the Space after it).
    pub erase: usize,
    pub source: String,
    pub rich: bool,
    /// Fill in variables.
    pub dynamic: bool,
    pub form: Option<CaseForm>,
    pub values: Vec<(String, String)>,
    /// Bring this window to the front first (after a popup).
    pub target: Option<isize>,
    /// What a Backspace right after it puts back (None: no undo).
    pub undo: Option<String>,
    pub turkish: bool,
    /// The key count when it was decided (an undo is armed only if no key came in between).
    pub seq: u64,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Job {
    Insert(Insert),
    /// Backspaces only (the abbreviation goes before a fill-in form opens).
    Erase(usize),
    /// Plain text typed back (a cancelled form, an undo), after `erase` backspaces.
    Restore { erase: usize, text: String, target: Option<isize> },
    /// A key combination ("ctrl+shift+t").
    Shortcut(String),
    Builtin(&'static Command),
    /// A program, file, folder or command line of the user's.
    Launch(String),
    Url(String),
    /// The Space of an AltGr+Space that looked like the Quick Search hotkey.
    Space,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum ItemKind {
    Expansion,
    Hotkey,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FieldView {
    /// What the answer is filed under.
    pub key: String,
    pub label: String,
    pub default: String,
    pub choices: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FillRequest {
    pub id: u64,
    /// The trigger (or the hotkey's shortcut) the form is for.
    pub title: String,
    pub fields: Vec<FieldView>,
    pub from_search: bool,
    pub from_hotkey: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ConfirmRequest {
    pub id: u64,
    /// The built-in command id ("bilgisayari_kapat"…), or with `from_sync` what is to be started.
    pub command: String,
    /// The hotkey, when it came from another PC and starts a program.
    pub from_sync: Option<String>,
}

/// What waits for the user's yes.
enum Asked {
    Builtin(&'static Command),
    Start { hotkey: String, job: Job },
}

/// A message for the user (keys of the UI dictionary; the UI translates).
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Notice {
    pub key: &'static str,
    pub arg: String,
    pub error: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Default)]
#[serde(rename_all = "lowercase")]
pub enum HotkeyState {
    /// Registered with Windows.
    Ok,
    /// Another program holds the keys: FlexiKey catches them in its keyboard hook instead.
    Fallback,
    /// Another program holds the keys (FlexiKey's own hotkeys have no fallback).
    Taken,
    /// Not a usable key combination.
    Invalid,
    /// The same keys as a user hotkey (the user hotkey wins).
    Conflict,
    #[default]
    Off,
    /// Everything is paused.
    Paused,
    /// Disabled, or a secret that cannot be opened on this account.
    Disabled,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct Registration {
    /// (hotkey identity, state), in saved order.
    pub hotkeys: Vec<(String, HotkeyState)>,
    pub search: Option<HotkeyState>,
    pub pause: Option<HotkeyState>,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Event {
    /// An item fired (its use count, the card "presses"). `action`: the hotkey's action type, or
    /// "plain"/"rich" for expansions.
    Fired { kind: ItemKind, id: String, action: String },
    FillIn(FillRequest),
    Confirm(ConfirmRequest),
    OpenSearch { target: isize },
    Paused(bool),
    /// An expansion was not written there (logged once per program and reason, never with content).
    Blocked { exe: String, reason: &'static str },
    Notice(Notice),
    Registered(Registration),
    Capture(fk_win::hook::Capture),
    /// The keyboard hook was reinstalled ("watchdog", "refresh", "resume") or could not be installed ("failed").
    Hook(&'static str),
    /// A Backspace right after an expansion put the typed trigger back.
    Undone,
    /// A diagnostic line (never content).
    Log(String),
}

#[derive(Debug, Clone, PartialEq)]
pub enum Out {
    Job(Job),
    Event(Event),
}

/// What the decisions need to know about the desktop.
pub trait Env {
    fn foreground(&self) -> isize;
    /// Full path of the window's program ("" when unknown).
    fn exe_path(&self, w: isize) -> String;
    /// One of FlexiKey's own windows.
    fn is_own(&self, w: isize) -> bool;
    /// AltGr is physically held.
    fn altgr_held(&self) -> bool;
}

/// Undo armed after a delivered expansion.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Armed {
    /// Characters the expansion wrote.
    pub chars: usize,
    pub restore: String,
    pub window: isize,
}

#[derive(Debug, Clone)]
struct Undo {
    armed: Armed,
    time: f64,
}

#[derive(Debug, Clone)]
struct PendingFill {
    source: String,
    rich: bool,
    form: Option<CaseForm>,
    target: isize,
    restore: String,
}

/// What to register (the runtime does it and reports the states back).
#[derive(Debug, Clone)]
pub struct RegPlan {
    /// (id, shortcut) of user hotkeys to register.
    pub user: Vec<(u32, Shortcut)>,
    /// One state per saved hotkey; `Ok` for those in `user` (the runtime fills in the result).
    pub states: Vec<HotkeyState>,
    pub search: Result<Shortcut, HotkeyState>,
    pub pause: Result<Shortcut, HotkeyState>,
}

pub struct Core {
    hotkeys: Vec<HotkeyRecord>,
    expansions: Vec<ExpansionRecord>,
    opts: Options,
    index: TriggerIndex,
    /// Index entry → expansion index.
    slots: Vec<usize>,
    tracker: WordTracker,
    last_fire: HashMap<u32, f64>,
    paused: bool,
    popup: bool,
    undo: Option<Undo>,
    /// Counts key events (an undo is armed only when none came between the decision and the delivery).
    seq: u64,
    next_id: u64,
    fills: HashMap<u64, PendingFill>,
    confirms: HashMap<u64, Asked>,
    blocked_seen: HashSet<(String, &'static str)>,
}

impl Default for Core {
    fn default() -> Self {
        Core::new()
    }
}

fn exe_name(path: &str) -> String {
    path.rsplit(['\\', '/']).next().unwrap_or("").to_lowercase()
}

fn field_views(source: &str, rich: bool) -> Vec<FieldView> {
    let show = |s: &str| if rich { html::unescape(s) } else { s.to_string() };
    fields_of(source)
        .into_iter()
        .map(|f| FieldView {
            key: f.key(),
            label: show(&f.label),
            default: show(&f.default),
            choices: f.choices.iter().map(|c| show(c)).collect(),
        })
        .collect()
}

impl Core {
    pub fn new() -> Core {
        Core {
            hotkeys: Vec::new(),
            expansions: Vec::new(),
            opts: Options::default(),
            index: TriggerIndex::default(),
            slots: Vec::new(),
            tracker: WordTracker::new(0),
            last_fire: HashMap::new(),
            paused: false,
            popup: false,
            undo: None,
            seq: 0,
            next_id: 1,
            fills: HashMap::new(),
            confirms: HashMap::new(),
            blocked_seen: HashSet::new(),
        }
    }

    /// New items and settings. Disabled records, locked secrets and empty texts never expand.
    pub fn apply(&mut self, hotkeys: Vec<HotkeyRecord>, expansions: Vec<ExpansionRecord>, opts: Options) {
        let mut entries = Vec::new();
        let mut slots = Vec::new();
        for (i, e) in expansions.iter().enumerate() {
            if !e.enabled || e.is_locked() || e.replacement.is_empty() || e.trigger.is_empty() {
                continue;
            }
            entries.push(Entry { trigger: e.trigger.clone(), adapt_case: e.adapts_case(), immediate: e.immediate });
            slots.push(i);
        }
        self.index = TriggerIndex::new(&entries);
        self.slots = slots;
        // the triggers may have changed: the tracker starts over
        self.tracker.set_longest(self.index.longest());
        self.hotkeys = hotkeys;
        self.expansions = expansions;
        self.opts = opts;
        self.undo = None;
        self.blocked_seen.clear();
    }

    pub fn options(&self) -> &Options {
        &self.opts
    }

    pub fn hotkeys(&self) -> &[HotkeyRecord] {
        &self.hotkeys
    }

    pub fn paused(&self) -> bool {
        self.paused
    }

    /// Returns true when it changed (the runtime then registers again).
    pub fn set_paused(&mut self, paused: bool) -> bool {
        let changed = self.paused != paused;
        self.paused = paused;
        if paused {
            self.tracker.forget();
            self.undo = None;
        }
        changed
    }

    /// A FlexiKey popup (Quick Search) is open: nothing expands.
    pub fn set_popup(&mut self, open: bool) {
        self.popup = open;
        if open {
            self.undo = None;
        }
    }

    fn take_id(&mut self) -> u64 {
        let id = self.next_id;
        self.next_id += 1;
        id
    }

    // ------------------------------------------------------------------ registration

    pub fn plan(&self) -> RegPlan {
        let mut plan = RegPlan {
            user: Vec::new(),
            states: vec![HotkeyState::Off; self.hotkeys.len()],
            search: Err(HotkeyState::Off),
            pause: Err(HotkeyState::Off),
        };
        // the last record with the same keys wins (re-adding a shortcut replaces the earlier one in 1.x)
        let mut by_identity: HashMap<String, usize> = HashMap::new();
        for (i, h) in self.hotkeys.iter().enumerate() {
            if !h.enabled || h.is_locked() {
                plan.states[i] = HotkeyState::Disabled;
                continue;
            }
            match shortcut::parse(&h.shortcut) {
                Ok(s) if s.key.is_some() => {
                    if let Some(prev) = by_identity.insert(s.canonical(), i) {
                        plan.states[prev] = HotkeyState::Conflict;
                    }
                    plan.states[i] = if self.paused { HotkeyState::Paused } else { HotkeyState::Ok };
                }
                _ => plan.states[i] = HotkeyState::Invalid,
            }
        }
        if !self.paused {
            let mut chosen: Vec<usize> = by_identity.values().copied().collect();
            chosen.sort_unstable();
            for i in chosen {
                if let Ok(s) = shortcut::parse(&self.hotkeys[i].shortcut) {
                    plan.user.push((i as u32 + 1, s));
                }
            }
        }
        let user_has = |s: &Shortcut| by_identity.contains_key(&s.canonical());
        let own = |text: &str, paused_state: bool| -> Result<Shortcut, HotkeyState> {
            if text.trim().is_empty() {
                return Err(HotkeyState::Off);
            }
            if !shortcut::valid_search_hotkey(text) {
                return Err(HotkeyState::Invalid);
            }
            let s = shortcut::parse(text).map_err(|_| HotkeyState::Invalid)?;
            if user_has(&s) {
                return Err(HotkeyState::Conflict);
            }
            if paused_state {
                return Err(HotkeyState::Paused);
            }
            Ok(s)
        };
        plan.pause = own(&self.opts.pause_hotkey, false);
        plan.search = own(&self.opts.search_hotkey, self.paused);
        if let (Ok(p), Ok(s)) = (&plan.pause, &plan.search)
            && p.canonical() == s.canonical()
        {
            plan.search = Err(HotkeyState::Conflict);
        }
        plan
    }

    // ------------------------------------------------------------------ typing

    fn blocked(&self, env: &dyn Env) -> Option<(String, &'static str)> {
        if self.paused {
            return Some((String::new(), "paused"));
        }
        if self.popup || !self.fills.is_empty() || !self.confirms.is_empty() {
            return Some((String::new(), "popup"));
        }
        let w = env.foreground();
        if env.is_own(w) {
            return Some((String::new(), "own_window"));
        }
        let path = env.exe_path(w);
        if path.is_empty() {
            return None; // unknown: expand (a failing check never blocks)
        }
        let exe = exe_name(&path);
        if self.opts.excluded_apps.contains(&exe) {
            return Some((exe, "excluded"));
        }
        if !self.opts.expand_in_remote && fk_win::foreground::is_remote_client(&path) {
            return Some((exe, "remote"));
        }
        None
    }

    pub fn on_key(&mut self, key: &KeyPress, env: &dyn Env) -> Vec<Out> {
        let mut out = Vec::new();
        if key.kind == KeyKind::Ignore {
            return out;
        }
        self.seq += 1;
        // a Backspace the hook let through already took one character away
        if let Some(undone) = self.try_undo(key, env, 1) {
            return undone;
        }
        let probe = self.tracker.feed(key);
        let found = match &probe {
            Probe::Word(w) => self.index.match_word(w).cloned().map(|h| (h, true)),
            Probe::Immediate(s) => self.index.match_suffix(s).cloned().map(|h| (h, false)),
            Probe::None => None,
        };
        let Some((hit, on_space)) = found else { return out };
        if let Some((exe, reason)) = self.blocked(env) {
            if !exe.is_empty() && self.blocked_seen.insert((exe.clone(), reason)) {
                out.push(Out::Event(Event::Blocked { exe, reason }));
            }
            return out;
        }
        self.tracker.fired();
        let record = &self.expansions[self.slots[hit.record]];
        let erase = hit.typed.chars().count() + usize::from(on_space);
        let restore = if on_space { format!("{} ", hit.typed) } else { hit.typed.clone() };
        out.push(Out::Event(Event::Fired {
            kind: ItemKind::Expansion,
            id: record.identity(),
            action: if record.is_rich { "rich" } else { "plain" }.into(),
        }));
        let dynamic = record.fills_variables();
        if dynamic && !fields_of(&record.replacement).is_empty() {
            let fields = field_views(&record.replacement, record.is_rich);
            let pending = PendingFill {
                source: record.replacement.clone(),
                rich: record.is_rich,
                form: hit.form,
                target: env.foreground(),
                restore,
            };
            let title = record.trigger.clone();
            let id = self.take_id();
            self.fills.insert(id, pending);
            out.push(Out::Job(Job::Erase(erase)));
            out.push(Out::Event(Event::FillIn(FillRequest { id, title, fields, from_search: false, from_hotkey: false })));
            return out;
        }
        let insert = Insert {
            erase,
            source: record.replacement.clone(),
            rich: record.is_rich,
            dynamic,
            form: hit.form,
            values: Vec::new(),
            target: None,
            undo: self.opts.undo_backspace.then_some(restore),
            turkish: !self.opts.english,
            seq: self.seq,
        };
        out.push(Out::Job(Job::Insert(insert)));
        out
    }

    /// Takes the armed undo (any key disarms it): a plain Backspace in time, in the same window, puts the typed
    /// abbreviation back. `gone`: characters the Backspace itself already removed (1 when the program got the key).
    fn try_undo(&mut self, key: &KeyPress, env: &dyn Env, gone: usize) -> Option<Vec<Out>> {
        let u = self.undo.take()?;
        if key.kind != KeyKind::Backspace
            || key.shortcut
            || key.time - u.time > UNDO_WINDOW
            || env.foreground() != u.armed.window
        {
            return None;
        }
        if u.armed.restore.ends_with(' ') {
            self.tracker.fired();
        } else {
            self.tracker.forget();
        }
        Some(vec![
            Out::Job(Job::Restore { erase: u.armed.chars.saturating_sub(gone), text: u.armed.restore, target: None }),
            Out::Event(Event::Undone),
        ])
    }

    /// A Backspace the hook kept from the program (an undo was armed there): the engine erases all of the
    /// expansion and types the abbreviation back; if the undo no longer stands, the key goes to the program after
    /// all and counts like any other.
    pub fn on_taken_backspace(&mut self, time: f64, env: &dyn Env) -> Vec<Out> {
        let key = KeyPress { kind: KeyKind::Backspace, time, shortcut: false };
        if let Some(undone) = self.try_undo(&key, env, 0) {
            self.seq += 1;
            return undone;
        }
        let mut out = vec![Out::Job(Job::Restore { erase: 1, text: String::new(), target: None })];
        out.extend(self.on_key(&key, env));
        out
    }

    /// A mouse button went down while an undo was armed: the caret may be elsewhere, so nothing is taken back and
    /// the word typed so far is not continued.
    pub fn on_click(&mut self) {
        self.undo = None;
        self.tracker.forget();
    }

    /// The window of the armed undo, if any (the hook takes the next Backspace there).
    pub fn undo_window(&self) -> Option<isize> {
        self.undo.as_ref().map(|u| u.armed.window)
    }

    /// The typing thread wrote an expansion: a Backspace right after it may take it back.
    pub fn delivered(&mut self, armed: Option<Armed>, seq: u64, now: f64) {
        self.undo = match armed {
            Some(a) if seq == self.seq && !self.paused => Some(Undo { armed: a, time: now }),
            _ => None,
        };
    }

    // ------------------------------------------------------------------ hotkeys

    pub fn on_hotkey(&mut self, id: u32, now: f64, env: &dyn Env) -> Vec<Out> {
        let mut out = Vec::new();
        if self.last_fire.get(&id).is_some_and(|t| now - t >= 0.0 && now - t < DEBOUNCE) {
            return out;
        }
        self.last_fire.insert(id, now);
        self.undo = None;
        match id {
            PAUSE_ID => {
                let paused = !self.paused;
                self.set_paused(paused);
                out.push(Out::Event(Event::Paused(paused)));
                return out;
            }
            SEARCH_ID => {
                if self.paused {
                    return out;
                }
                let search = &self.opts.search_hotkey;
                if shortcut::uses_ctrl_alt(search) && env.altgr_held() {
                    // AltGr+key is typing on many layouts, not the hotkey
                    if shortcut::parse(search).ok().and_then(|s| s.key).as_deref() == Some("space") {
                        out.push(Out::Job(Job::Space));
                    }
                    return out;
                }
                out.push(Out::Event(Event::OpenSearch { target: env.foreground() }));
                return out;
            }
            _ => {}
        }
        if self.paused || id == 0 {
            return out;
        }
        let Some(h) = self.hotkeys.get(id as usize - 1) else { return out };
        if !h.enabled || h.is_locked() {
            return out;
        }
        let h = h.clone();
        out.push(Out::Event(Event::Fired { kind: ItemKind::Hotkey, id: h.identity(), action: h.action_type.clone() }));
        let value = h.action_value.clone();
        if self.opts.ask_first.contains(&h.identity()) {
            let job = if h.action_type == "open_url" { Job::Url(value.clone()) } else { Job::Launch(value.clone()) };
            self.ask(Asked::Start { hotkey: h.identity(), job }, value, Some(h.identity()), &mut out);
            return out;
        }
        match h.action_type.as_str() {
            "text" => {
                let dynamic = h.fills_variables();
                if dynamic && !fields_of(&value).is_empty() {
                    let id = self.take_id();
                    let fields = field_views(&value, h.is_rich);
                    self.fills.insert(
                        id,
                        PendingFill {
                            source: value,
                            rich: h.is_rich,
                            form: None,
                            target: env.foreground(),
                            restore: String::new(),
                        },
                    );
                    out.push(Out::Event(Event::FillIn(FillRequest {
                        id,
                        title: shortcut::display(&h.shortcut),
                        fields,
                        from_search: false,
                        from_hotkey: true,
                    })));
                } else if !value.is_empty() {
                    out.push(Out::Job(Job::Insert(Insert {
                        erase: 0,
                        source: value,
                        rich: h.is_rich,
                        dynamic,
                        form: None,
                        values: Vec::new(),
                        target: None,
                        undo: None,
                        turkish: !self.opts.english,
                        seq: self.seq,
                    })));
                }
            }
            "command" => match commands::find(value.trim()) {
                Some(cmd) if commands::is_destructive(cmd.id) => self.ask(Asked::Builtin(cmd), cmd.id.to_string(), None, &mut out),
                Some(cmd) => out.push(Out::Job(Job::Builtin(cmd))),
                None => out.push(Out::Job(Job::Launch(value))),
            },
            "shortcut" => out.push(Out::Job(Job::Shortcut(value))),
            "open_url" => out.push(Out::Job(Job::Url(value))),
            "open_file" | "run_program" => out.push(Out::Job(Job::Launch(value))),
            _ => {}
        }
        out
    }

    /// The fill-in form's answer (None: cancelled, the abbreviation is typed back).
    pub fn fill_done(&mut self, id: u64, values: Option<Vec<(String, String)>>) -> Vec<Out> {
        let Some(p) = self.fills.remove(&id) else { return Vec::new() };
        match values {
            Some(values) => vec![Out::Job(Job::Insert(Insert {
                erase: 0,
                source: p.source,
                rich: p.rich,
                dynamic: true,
                form: p.form,
                values,
                target: Some(p.target),
                undo: None,
                turkish: !self.opts.english,
                seq: self.seq,
            }))],
            None if !p.restore.is_empty() => {
                vec![Out::Job(Job::Restore { erase: 0, text: p.restore, target: Some(p.target) })]
            }
            None => Vec::new(),
        }
    }

    /// One question at a time.
    fn ask(&mut self, what: Asked, command: String, from_sync: Option<String>, out: &mut Vec<Out>) {
        if self.confirms.is_empty() {
            let id = self.take_id();
            self.confirms.insert(id, what);
            out.push(Out::Event(Event::Confirm(ConfirmRequest { id, command, from_sync })));
        }
    }

    pub fn confirm_done(&mut self, id: u64, yes: bool) -> Vec<Out> {
        match self.confirms.remove(&id) {
            Some(Asked::Builtin(cmd)) if yes => vec![Out::Job(Job::Builtin(cmd))],
            Some(Asked::Builtin(cmd)) => vec![Out::Event(Event::Notice(Notice {
                key: "confirm_destructive_cancelled",
                arg: cmd.id.to_string(),
                error: false,
            }))],
            Some(Asked::Start { hotkey, job }) if yes => {
                // yes to this program, not to another one that came while the question was open
                let same = |h: &HotkeyRecord| h.identity() == hotkey && matches!(&job, Job::Launch(v) | Job::Url(v) if *v == h.action_value);
                if self.hotkeys.iter().any(same) {
                    self.opts.ask_first.remove(&hotkey);
                }
                vec![Out::Job(job)]
            }
            Some(Asked::Start { .. }) | None => Vec::new(),
        }
    }

    /// Quick Search chose an expansion (disabled ones too) for the window it was opened over.
    pub fn search_insert(&mut self, trigger: &str, target: isize) -> Vec<Out> {
        let Some(r) = self.expansions.iter().find(|e| e.trigger == trigger) else { return Vec::new() };
        if r.is_locked() || r.replacement.is_empty() {
            return Vec::new();
        }
        let r = r.clone();
        let mut out = vec![Out::Event(Event::Fired {
            kind: ItemKind::Expansion,
            id: r.identity(),
            action: if r.is_rich { "rich" } else { "plain" }.into(),
        })];
        let dynamic = r.fills_variables();
        if dynamic && !fields_of(&r.replacement).is_empty() {
            let id = self.take_id();
            let fields = field_views(&r.replacement, r.is_rich);
            self.fills.insert(
                id,
                PendingFill { source: r.replacement.clone(), rich: r.is_rich, form: None, target, restore: String::new() },
            );
            out.push(Out::Event(Event::FillIn(FillRequest {
                id,
                title: r.trigger.clone(),
                fields,
                from_search: true,
                from_hotkey: false,
            })));
            return out;
        }
        out.push(Out::Job(Job::Insert(Insert {
            erase: 0,
            source: r.replacement,
            rich: r.is_rich,
            dynamic,
            form: None,
            values: Vec::new(),
            target: Some(target),
            undo: None,
            turkish: !self.opts.english,
            seq: self.seq,
        })));
        out
    }

    /// Characters the word tracker holds (tests only; never logged).
    pub fn kept(&self) -> &str {
        self.tracker.kept()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use fk_core::tracker::KeyKind::*;

    struct FakeEnv {
        fg: isize,
        exe: &'static str,
        own: bool,
        altgr: bool,
    }

    impl Env for FakeEnv {
        fn foreground(&self) -> isize {
            self.fg
        }
        fn exe_path(&self, _w: isize) -> String {
            self.exe.to_string()
        }
        fn is_own(&self, _w: isize) -> bool {
            self.own
        }
        fn altgr_held(&self) -> bool {
            self.altgr
        }
    }

    fn env() -> FakeEnv {
        FakeEnv { fg: 42, exe: r"C:\Windows\notepad.exe", own: false, altgr: false }
    }

    fn exp(trigger: &str, text: &str) -> ExpansionRecord {
        ExpansionRecord::new(trigger, text, false, false, true, false, None)
    }

    fn core_with(exps: Vec<ExpansionRecord>, hks: Vec<HotkeyRecord>) -> Core {
        let mut c = Core::new();
        c.apply(hks, exps, Options { undo_backspace: true, ..Default::default() });
        c
    }

    fn typed(c: &mut Core, e: &dyn Env, text: &str, t0: f64) -> Vec<Out> {
        let mut all = Vec::new();
        for (i, ch) in text.chars().enumerate() {
            let kind = if ch == ' ' { Space } else { Text(ch.to_string()) };
            all.extend(c.on_key(&KeyPress { kind, time: t0 + i as f64 * 0.1, shortcut: false }, e));
        }
        all
    }

    fn jobs(out: &[Out]) -> Vec<&Job> {
        out.iter().filter_map(|o| if let Out::Job(j) = o { Some(j) } else { None }).collect()
    }

    #[test]
    fn a_whole_word_expands_with_case_and_erases_the_space() {
        let mut c = core_with(vec![exp("imza", "iyi çalışmalar")], vec![]);
        let out = typed(&mut c, &env(), "İmza ", 0.0);
        let j = jobs(&out);
        assert_eq!(j.len(), 1);
        let Job::Insert(ins) = j[0] else { panic!() };
        assert_eq!(ins.erase, 5);
        assert!(ins.form.is_some());
        assert_eq!(ins.undo.as_deref(), Some("İmza "));
        // mid-word does not expand
        let out = typed(&mut c, &env(), "ximza ", 10.0);
        assert!(jobs(&out).is_empty());
    }

    #[test]
    fn blocked_in_excluded_programs_remote_clients_and_own_windows() {
        let mut c = core_with(vec![exp("imza", "x")], vec![]);
        c.opts.excluded_apps = vec!["notepad.exe".into()];
        let out = typed(&mut c, &env(), "imza ", 0.0);
        assert!(jobs(&out).is_empty());
        assert!(out.iter().any(|o| matches!(o, Out::Event(Event::Blocked { reason: "excluded", .. }))));
        // logged once per program
        let out = typed(&mut c, &env(), "imza ", 10.0);
        assert!(out.is_empty());
        c.opts.excluded_apps.clear();
        let rdp = FakeEnv { exe: r"C:\Windows\System32\mstsc.exe", ..env() };
        assert!(jobs(&typed(&mut c, &rdp, "imza ", 20.0)).is_empty());
        c.opts.expand_in_remote = true;
        assert_eq!(jobs(&typed(&mut c, &rdp, "imza ", 30.0)).len(), 1);
        let own = FakeEnv { own: true, ..env() };
        assert!(jobs(&typed(&mut c, &own, "imza ", 40.0)).is_empty());
        c.set_paused(true);
        assert!(jobs(&typed(&mut c, &env(), "imza ", 50.0)).is_empty());
        c.set_paused(false);
        assert_eq!(jobs(&typed(&mut c, &env(), "imza ", 60.0)).len(), 1);
    }

    #[test]
    fn backspace_right_after_takes_the_expansion_back() {
        let mut c = core_with(vec![exp("sa", "Saygılarımla")], vec![]);
        let out = typed(&mut c, &env(), "sa ", 0.0);
        let Job::Insert(ins) = jobs(&out)[0].clone() else { panic!() };
        c.delivered(Some(Armed { chars: 12, restore: ins.undo.unwrap(), window: 42 }), ins.seq, 0.3);
        let out = c.on_key(&KeyPress { kind: Backspace, time: 1.0, shortcut: false }, &env());
        assert_eq!(jobs(&out), vec![&Job::Restore { erase: 11, text: "sa ".into(), target: None }]);
        // only once, and not after another key
        let out = typed(&mut c, &env(), "sa ", 2.0);
        let Job::Insert(ins) = jobs(&out)[0].clone() else { panic!() };
        c.delivered(Some(Armed { chars: 12, restore: "sa ".into(), window: 42 }), ins.seq, 2.3);
        typed(&mut c, &env(), "x", 2.5);
        let out = c.on_key(&KeyPress { kind: Backspace, time: 2.6, shortcut: false }, &env());
        assert!(jobs(&out).is_empty());
        // a key typed before the delivery report: not armed
        let out = typed(&mut c, &env(), "sa ", 5.0);
        let Job::Insert(ins) = jobs(&out)[0].clone() else { panic!() };
        typed(&mut c, &env(), "y", 5.4);
        c.delivered(Some(Armed { chars: 12, restore: "sa ".into(), window: 42 }), ins.seq, 5.5);
        let out = c.on_key(&KeyPress { kind: Backspace, time: 5.6, shortcut: false }, &env());
        assert!(jobs(&out).is_empty());
    }

    /// The hook kept the Backspace from the program: the engine erases every character itself (no race with the
    /// key, which over a remote desktop left one character behind: "mail2" came back as "mmail2").
    #[test]
    fn a_backspace_the_hook_kept_erases_the_whole_expansion() {
        let mut c = core_with(vec![exp("sa", "Saygılarımla")], vec![]);
        let out = typed(&mut c, &env(), "sa ", 0.0);
        let Job::Insert(ins) = jobs(&out)[0].clone() else { panic!() };
        c.delivered(Some(Armed { chars: 12, restore: ins.undo.unwrap(), window: 42 }), ins.seq, 0.3);
        assert_eq!(c.undo_window(), Some(42));
        let out = c.on_taken_backspace(1.0, &env());
        assert_eq!(jobs(&out), vec![&Job::Restore { erase: 12, text: "sa ".into(), target: None }]);
        assert_eq!(c.undo_window(), None, "once");
        // the abbreviation typed back expands again on the next space
        assert_eq!(jobs(&typed(&mut c, &env(), " ", 1.5)).len(), 0, "the restored space already ended the word");
        // too late (or the undo was dropped meanwhile): the key goes to the program after all
        let out = typed(&mut c, &env(), "sa ", 2.0);
        let Job::Insert(ins) = jobs(&out)[0].clone() else { panic!() };
        c.delivered(Some(Armed { chars: 12, restore: "sa ".into(), window: 42 }), ins.seq, 2.3);
        let out = c.on_taken_backspace(2.3 + UNDO_WINDOW + 1.0, &env());
        assert_eq!(jobs(&out), vec![&Job::Restore { erase: 1, text: String::new(), target: None }]);
        assert_eq!(c.undo_window(), None);
        // nothing armed at all: the same
        let out = c.on_taken_backspace(20.0, &env());
        assert_eq!(jobs(&out), vec![&Job::Restore { erase: 1, text: String::new(), target: None }]);
    }

    /// Clicking elsewhere after an expansion: a Backspace there deletes one character, never the expansion's length.
    #[test]
    fn a_click_ends_the_undo_and_the_word() {
        let mut c = core_with(vec![exp("sa", "Saygılarımla")], vec![]);
        let out = typed(&mut c, &env(), "sa ", 0.0);
        let Job::Insert(ins) = jobs(&out)[0].clone() else { panic!() };
        c.delivered(Some(Armed { chars: 12, restore: "sa ".into(), window: 42 }), ins.seq, 0.3);
        c.on_click();
        assert_eq!(c.undo_window(), None);
        assert!(jobs(&c.on_key(&KeyPress { kind: KeyKind::Backspace, time: 1.0, shortcut: false }, &env())).is_empty());
        typed(&mut c, &env(), "s", 1.2);
        c.on_click();
        assert!(jobs(&typed(&mut c, &env(), "a ", 1.4)).is_empty(), "typed in two places: not the trigger");
    }

    #[test]
    fn fill_in_erases_first_and_types_the_abbreviation_back_on_cancel() {
        let mut c = core_with(vec![exp("adr", "Sayın {{alan:Ad}},")], vec![]);
        let out = typed(&mut c, &env(), "adr ", 0.0);
        assert_eq!(jobs(&out), vec![&Job::Erase(4)]);
        let req = out
            .iter()
            .find_map(|o| if let Out::Event(Event::FillIn(r)) = o { Some(r.clone()) } else { None })
            .unwrap();
        assert_eq!(req.fields[0].label, "Ad");
        // while the form is open nothing else expands
        assert!(jobs(&typed(&mut c, &env(), "adr ", 5.0)).is_empty());
        let out = c.fill_done(req.id, None);
        assert_eq!(jobs(&out), vec![&Job::Restore { erase: 0, text: "adr ".into(), target: Some(42) }]);
        assert!(c.fill_done(req.id, None).is_empty());
    }

    #[test]
    fn hotkeys_debounce_confirm_destructive_and_pause() {
        let hks = vec![
            HotkeyRecord::new("ctrl+alt+k", "command", "kilitle"),
            HotkeyRecord::new("ctrl+alt+q", "command", "bilgisayari_kapat"),
            HotkeyRecord::new("ctrl+alt+t", "text", "merhaba"),
        ];
        let mut c = core_with(vec![], hks);
        c.opts.pause_hotkey = "ctrl+alt+p".into();
        let e = env();
        assert!(matches!(jobs(&c.on_hotkey(1, 1.0, &e))[0], Job::Builtin(cmd) if cmd.id == "kilitle"));
        assert!(jobs(&c.on_hotkey(1, 1.2, &e)).is_empty(), "debounced");
        let out = c.on_hotkey(2, 2.0, &e);
        assert!(jobs(&out).is_empty());
        let Some(Out::Event(Event::Confirm(req))) = out.iter().find(|o| matches!(o, Out::Event(Event::Confirm(_))))
        else {
            panic!()
        };
        let req = req.clone();
        assert!(c.on_hotkey(2, 3.0, &e).iter().all(|o| !matches!(o, Out::Event(Event::Confirm(_)))), "one box");
        assert!(jobs(&c.confirm_done(req.id, false)).is_empty());
        assert_eq!(jobs(&c.on_hotkey(3, 4.0, &e)).len(), 1);
        // one that came from another PC and starts a program: the first press asks, a yes counts for good
        c.hotkeys.push(HotkeyRecord::new("ctrl+alt+r", "run_program", "calc.exe"));
        c.opts.ask_first.insert("ctrl+alt+r".into());
        let asked = |c: &mut Core, now: f64| {
            let out = c.on_hotkey(4, now, &env());
            assert!(jobs(&out).is_empty());
            out.iter().find_map(|o| if let Out::Event(Event::Confirm(r)) = o { Some(r.clone()) } else { None }).unwrap()
        };
        let req = asked(&mut c, 4.1);
        assert_eq!((req.command.as_str(), req.from_sync.as_deref()), ("calc.exe", Some("ctrl+alt+r")));
        assert!(c.confirm_done(req.id, false).is_empty());
        let again = asked(&mut c, 4.6);
        c.hotkeys[3].action_value = "other.exe".into();
        assert_eq!(jobs(&c.confirm_done(again.id, true)), [&Job::Launch("calc.exe".into())]);
        let again = asked(&mut c, 5.05);
        assert_eq!(again.command, "other.exe");
        c.confirm_done(again.id, false);
        c.hotkeys[3].action_value = "calc.exe".into();
        let again = asked(&mut c, 5.5);
        assert_eq!(jobs(&c.confirm_done(again.id, true)), [&Job::Launch("calc.exe".into())]);
        assert_eq!(jobs(&c.on_hotkey(4, 5.95, &env())), [&Job::Launch("calc.exe".into())]);
        c.hotkeys.pop();
        // pause: user hotkeys stop, the plan keeps only the pause hotkey
        c.on_hotkey(PAUSE_ID, 5.98, &e);
        assert!(c.paused());
        assert!(jobs(&c.on_hotkey(3, 6.0, &e)).is_empty());
        let plan = c.plan();
        assert!(plan.user.is_empty());
        assert!(plan.pause.is_ok());
        c.on_hotkey(PAUSE_ID, 7.0, &e);
        assert_eq!(c.plan().user.len(), 3);
    }

    #[test]
    fn plan_reports_conflicts_and_invalid_keys() {
        let hks = vec![
            HotkeyRecord::new("ctrl+alt+k", "text", "a"),
            HotkeyRecord::new("ctrl+", "text", "b"),
            HotkeyRecord::new("Ctrl + Alt + K", "text", "c"),
        ];
        let mut c = core_with(vec![], hks);
        c.opts.search_hotkey = "ctrl+alt+k".into();
        c.opts.pause_hotkey = "k".into();
        let plan = c.plan();
        assert_eq!(plan.states, vec![HotkeyState::Conflict, HotkeyState::Invalid, HotkeyState::Ok]);
        assert_eq!(plan.user.iter().map(|(id, _)| *id).collect::<Vec<_>>(), vec![3]);
        assert_eq!(plan.search.unwrap_err(), HotkeyState::Conflict);
        assert_eq!(plan.pause.unwrap_err(), HotkeyState::Invalid);
    }

    #[test]
    fn altgr_space_is_typing_not_the_search_hotkey() {
        let mut c = core_with(vec![], vec![]);
        c.opts.search_hotkey = "ctrl+alt+space".into();
        let altgr = FakeEnv { altgr: true, ..env() };
        assert_eq!(jobs(&c.on_hotkey(SEARCH_ID, 1.0, &altgr)), vec![&Job::Space]);
        let out = c.on_hotkey(SEARCH_ID, 2.0, &env());
        assert_eq!(out, vec![Out::Event(Event::OpenSearch { target: 42 })]);
    }

    #[test]
    fn search_inserts_disabled_items_into_the_target() {
        let mut off = exp("gizli", "metin");
        off.enabled = false;
        let mut c = core_with(vec![off], vec![]);
        let out = c.search_insert("gizli", 77);
        let Job::Insert(ins) = jobs(&out)[0] else { panic!() };
        assert_eq!((ins.erase, ins.target), (0, Some(77)));
        // a disabled record never expands from typing
        assert!(jobs(&typed(&mut c, &env(), "gizli ", 0.0)).is_empty());
    }
}
