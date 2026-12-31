//! The typing thread ("FlexiKey-input"): every job runs here, one after another, so two expansions never mix.
//! Modifiers the user still holds (the hotkey's Ctrl+Alt, a Shift) are lifted first and only Shift and Ctrl go down
//! again afterwards when they are still held: a lone Alt or Win would open a menu or Start. Before Alt or Win are
//! lifted an unassigned key is tapped for the same reason.

use std::sync::Arc;
use std::sync::atomic::Ordering;
use std::sync::mpsc::{Sender, channel};
use std::time::Duration;

use chrono::Local;
use fk_core::commands::{Command, Impl};
use fk_core::compose::{Composed, compose, undoable};
use fk_core::html;
use fk_win::clipboard;
use fk_win::foreground;
use fk_win::hook::Shared;
use fk_win::inject::{self, InjectError, Plan};
use fk_win::keys::{self, VK_LCONTROL, VK_LMENU, VK_LSHIFT, VK_LWIN, VK_RCONTROL, VK_RMENU, VK_RSHIFT, VK_RWIN};
use fk_win::system_cmds::{self, RunError};

use crate::decide::{Armed, Insert, Job, Notice};

/// What a job reports back to the engine.
pub(crate) enum Done {
    Delivered { armed: Option<Armed>, seq: u64 },
    Notice(Notice),
}

/// Unassigned virtual key: tapped before Alt/Win are lifted so the release opens no menu.
const VK_MASK: u16 = 0xE8;
const VK_V: u16 = 0x56;

fn notice(key: &'static str, arg: impl Into<String>) -> Notice {
    Notice { key, arg: arg.into(), error: true }
}

/// The modifiers the fingers hold (what the hook saw).
fn held(shared: &Shared) -> Vec<u16> {
    shared.physical_mods().held_vks()
}

/// The modifiers to lift before typing: those that are really down (one released on the lock screen, where the hook
/// sees nothing, must not be "pressed again" afterwards and stay down).
fn to_lift(shared: &Shared) -> Vec<u16> {
    shared.physical_mods().released(keys::is_down).held_vks()
}

/// A plan that starts by lifting the held modifiers.
fn lift(held: &[u16]) -> Plan {
    let mut p = Plan::new();
    if held.is_empty() {
        return p;
    }
    if held.iter().any(|vk| matches!(*vk, VK_LMENU | VK_RMENU | VK_LWIN | VK_RWIN)) {
        p = p.tap(VK_MASK, 1);
    }
    p.up(held)
}

fn press_again(shared: &Shared, lifted: &[u16]) {
    if lifted.is_empty() {
        return;
    }
    let now = held(shared);
    let again: Vec<u16> = lifted
        .iter()
        .copied()
        .filter(|vk| now.contains(vk) && matches!(*vk, VK_LSHIFT | VK_RSHIFT | VK_LCONTROL | VK_RCONTROL))
        .collect();
    if !again.is_empty() {
        let _ = Plan::new().down(&again).send();
    }
}

/// Brings the window a popup was opened over back to the front. Nothing is ever typed into another window.
fn reach(target: isize) -> Result<(), Notice> {
    if !foreground::is_window(target) {
        return Err(notice("insert_target_closed", ""));
    }
    if !foreground::bring_to_front(target, false) {
        foreground::bring_to_front(target, true);
    }
    if !foreground::wait_foreground(target, Duration::from_millis(600)) {
        return Err(notice("insert_target_unreachable", ""));
    }
    std::thread::sleep(Duration::from_millis(50));
    Ok(())
}

fn blocked(_: InjectError) -> Notice {
    notice("input_blocked", "")
}

/// Pastes (rich text, or plain text with a multi-line clipboard value in it): the clipboard is put back afterwards
/// unless someone copied something in between.
fn paste(lifted: &[u16], erase: usize, c: &Composed) -> Result<(), InjectError> {
    lift(lifted).backspaces(erase).send()?;
    if erase > 0 {
        std::thread::sleep(Duration::from_millis(50));
    }
    let plain = if c.rich { html::to_plain(&c.text) } else { c.text.clone() };
    let crlf = plain.replace('\n', "\r\n");
    let snap = clipboard::snapshot().ok();
    let written = if c.rich { clipboard::set_rich(&c.text, &crlf) } else { clipboard::set_text(&crlf, true) };
    match written {
        Ok(seq) => {
            std::thread::sleep(Duration::from_millis(150));
            let sent = Plan::new().down(&[VK_LCONTROL]).tap(VK_V, 1).up(&[VK_LCONTROL]).send();
            // the target reads the clipboard after it got the keys: give it time before the old content goes back
            let wait = (150 + plain.chars().count() as u64 / 10).min(500);
            std::thread::sleep(Duration::from_millis(wait));
            // (also when the keys were refused: the user's copy never gets lost)
            if let Some(s) = snap {
                let _ = clipboard::restore(&s, seq);
            }
            sent?;
        }
        // the clipboard stayed busy: type the text instead
        Err(_) => Plan::new().text(&plain).send()?,
    }
    if c.left > 0 {
        Plan::new().left(c.left).send()?;
    }
    Ok(())
}

fn insert(shared: &Shared, ins: Insert) -> Result<Option<Armed>, Notice> {
    if let Some(t) = ins.target {
        reach(t)?;
    }
    let now = Local::now().naive_local();
    let mut clip = || clipboard::get_text().ok().flatten();
    let c = compose(&ins.source, ins.rich, ins.dynamic, ins.form, ins.turkish, &now, &mut clip, &ins.values);
    let lifted = to_lift(shared);
    let result = if c.rich || c.paste {
        paste(&lifted, ins.erase, &c)
    } else {
        lift(&lifted).backspaces(ins.erase).text(&c.text).left(c.left).send()
    };
    press_again(shared, &lifted);
    result.map_err(blocked)?;
    Ok(match ins.undo {
        Some(restore) if undoable(&c) => {
            Some(Armed { chars: c.text.chars().count(), restore, window: foreground::foreground() })
        }
        _ => None,
    })
}

fn builtin(shared: &Shared, cmd: &'static Command) -> Result<Option<Notice>, Notice> {
    let lifted = if matches!(cmd.action, Impl::Keys(..) | Impl::Vk(..)) { to_lift(shared) } else { Vec::new() };
    lift(&lifted).send().map_err(blocked)?;
    let result = system_cmds::run_builtin(cmd);
    press_again(shared, &lifted);
    match result {
        Ok(()) if matches!(cmd.action, Impl::EmptyRecycleBin) => {
            Ok(Some(Notice { key: "notif_executed", arg: cmd.id.to_string(), error: false }))
        }
        Ok(()) => Ok(None),
        Err(RunError::NotFound) => Err(notice("cmd_not_installed", cmd.id)),
        Err(_) => Err(notice("command_failed", cmd.id)),
    }
}

fn run(shared: &Shared, job: Job, report: &dyn Fn(Done)) {
    let result: Result<Option<Notice>, Notice> = match job {
        Job::Insert(ins) => {
            let seq = ins.seq;
            match insert(shared, ins) {
                Ok(armed) => {
                    report(Done::Delivered { armed, seq });
                    Ok(None)
                }
                Err(n) => {
                    report(Done::Delivered { armed: None, seq });
                    Err(n)
                }
            }
        }
        Job::Erase(n) => {
            let lifted = to_lift(shared);
            let r = lift(&lifted).backspaces(n).send();
            press_again(shared, &lifted);
            r.map(|_| None).map_err(blocked)
        }
        Job::Restore { erase, text, target } => (|| {
            if let Some(t) = target {
                reach(t)?;
            }
            let lifted = to_lift(shared);
            let r = lift(&lifted).backspaces(erase).text(&text).send();
            press_again(shared, &lifted);
            r.map(|_| None).map_err(blocked)
        })(),
        Job::Shortcut(keys_text) => {
            // the hotkey's own keys come up first
            std::thread::sleep(Duration::from_millis(60));
            let lifted = to_lift(shared);
            let r = lift(&lifted)
                .send()
                .and_then(|_| inject::press_shortcut(&keys_text, keys::foreground_layout(), 1));
            press_again(shared, &lifted);
            r.map(|_| None).map_err(blocked)
        }
        Job::Builtin(cmd) => builtin(shared, cmd),
        Job::Launch(value) => match system_cmds::launch_user(&value) {
            Ok(()) => Ok(None),
            Err(RunError::NotFound) => Err(notice("launch_not_found", value)),
            Err(RunError::Invalid(_)) => Err(notice("launch_invalid", value)),
            Err(RunError::Failed(_)) => Err(notice("launch_failed", value)),
        },
        Job::Url(value) => match system_cmds::open_url(&value) {
            Ok(()) => Ok(None),
            Err(RunError::Invalid(_)) => Err(notice("notif_url_empty", "")),
            Err(_) => Err(notice("notif_url_failed", value)),
        },
        Job::Space => Plan::new().text(" ").send().map(|_| None).map_err(blocked),
    };
    match result {
        Ok(Some(n)) | Err(n) => report(Done::Notice(n)),
        Ok(None) => {}
    }
}

/// Starts the typing thread. It ends when the returned sender is dropped (after the jobs already queued).
pub(crate) fn spawn(shared: Arc<Shared>, report: impl Fn(Done) + Send + 'static) -> Sender<Job> {
    let (tx, rx) = channel::<Job>();
    let _ = std::thread::Builder::new().name("FlexiKey-input".into()).spawn(move || {
        fk_win::go_ahead();
        for job in rx {
            // a panic in one job must not end the thread (the next expansion still works)
            shared.typing.store(true, Ordering::Relaxed);
            let r = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| run(&shared, job, &report)));
            shared.typing.store(false, Ordering::Relaxed);
            if r.is_err() {
                report(Done::Notice(notice("internal_error", "")));
            }
        }
    });
    tx
}
