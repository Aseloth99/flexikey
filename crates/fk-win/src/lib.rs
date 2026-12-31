//! FlexiKey Windows layer: everything that calls Win32.
#![cfg(windows)]

pub mod clipboard;
pub mod dpapi;
pub mod foreground;
pub mod hook;
pub mod hotkeys;
pub mod inject;
pub mod keys;
pub mod settings_io;
pub mod system_cmds;
pub mod watchdog;

use windows::Win32::System::Threading::{GetCurrentThread, SetThreadPriority, THREAD_PRIORITY, THREAD_PRIORITY_HIGHEST, THREAD_PRIORITY_TIME_CRITICAL};

fn ahead(how: THREAD_PRIORITY) {
    // SAFETY: about this thread only.
    let _ = unsafe { SetThreadPriority(GetCurrentThread(), how) };
}

/// For the threads between a key and its expansion: a program that keeps every core busy must not make them wait. They
/// have next to nothing to do.
pub fn go_ahead() {
    ahead(THREAD_PRIORITY_HIGHEST);
}

/// For the one thread every key of the whole PC waits for.
fn first_of_all() {
    ahead(THREAD_PRIORITY_TIME_CRITICAL);
}
