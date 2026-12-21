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
