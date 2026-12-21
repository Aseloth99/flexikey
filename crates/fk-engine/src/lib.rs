//! FlexiKey's engine: the keyboard hook, text expansions, hotkeys, the typing thread and the hook's watchdog.
//! `decide` holds every decision without side effects (unit-tested); `runtime` runs the threads.
#![cfg(windows)]

pub mod decide;
mod deliver;
mod runtime;

pub use decide::{
    Armed, ConfirmRequest, Event, FieldView, FillRequest, HotkeyState, ItemKind, Notice, Options, Registration,
    PAUSE_ID, SEARCH_ID,
};
pub use runtime::{Engine, Host, Status};
