//! Runs hotkey actions that start something: the built-in commands, user programs/files/command lines and websites.
//! No path ever hands a user value to a shell, except `start …` without any chaining character (as in 1.x).

use std::time::Duration;

use fk_core::commands::{Command, Impl, shell_fallback_allowed, validate_user_command};
use windows::Win32::Foundation::{CloseHandle, ERROR_FILE_NOT_FOUND, ERROR_PATH_NOT_FOUND, HANDLE, HWND, LPARAM, LUID, WPARAM};
use windows::Win32::Security::{
    AdjustTokenPrivileges, LUID_AND_ATTRIBUTES, LookupPrivilegeValueW, SE_PRIVILEGE_ENABLED, SE_SHUTDOWN_NAME,
    TOKEN_ADJUST_PRIVILEGES, TOKEN_PRIVILEGES, TOKEN_QUERY,
};
use windows::Win32::System::Environment::ExpandEnvironmentStringsW;
use windows::Win32::System::Power::SetSuspendState;
use windows::Win32::System::Threading::{
    CREATE_NO_WINDOW, CreateProcessW, GetCurrentProcess, OpenProcessToken, PROCESS_INFORMATION, STARTUPINFOW,
};
use windows::Win32::UI::Shell::{
    SEE_MASK_FLAG_NO_UI, SEE_MASK_NOASYNC, SHELLEXECUTEINFOW, SHEmptyRecycleBinW, ShellExecuteExW,
};
use windows::Win32::UI::WindowsAndMessaging::{HWND_BROADCAST, PostMessageW, SC_MONITORPOWER, SW_SHOWNORMAL, WM_SYSCOMMAND};
use windows::core::{HSTRING, PCWSTR, PWSTR, w};

use crate::inject::{self, Plan};
use crate::keys;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RunError {
    /// The program or file does not exist.
    NotFound,
    /// Empty, too long or with forbidden characters.
    Invalid(&'static str),
    /// Windows refused (rights, elevated target, secure desktop…).
    Failed(String),
}

/// Expands `%VAR%` like Windows does.
pub fn expand_env(text: &str) -> String {
    let src = HSTRING::from(text);
    // SAFETY: two-call pattern with a buffer of the size Windows asks for.
    unsafe {
        let need = ExpandEnvironmentStringsW(&src, None);
        if need == 0 {
            return text.to_string();
        }
        let mut buf = vec![0u16; need as usize];
        let n = ExpandEnvironmentStringsW(&src, Some(&mut buf));
        if n == 0 || n as usize > buf.len() {
            return text.to_string();
        }
        String::from_utf16_lossy(&buf[..n as usize - 1])
    }
}

/// Windows' own program of this name by its whole path. A bare "shutdown.exe" is looked for beside FlexiKey first, and one
/// that lies in Downloads would be started in its place. What Windows does not have (a browser) stays as it is.
fn windows_own(program: &str) -> String {
    use windows::Win32::System::SystemInformation::GetSystemWindowsDirectoryW;
    let mut buf = [0u16; 260];
    // SAFETY: the call writes at most the buffer's length.
    let n = unsafe { GetSystemWindowsDirectoryW(Some(&mut buf)) } as usize;
    let bare = !program.contains(['\\', '/', ':']);
    if !bare || n == 0 || n >= buf.len() {
        return program.to_string();
    }
    let windows = std::path::PathBuf::from(String::from_utf16_lossy(&buf[..n]));
    let places = [windows.join("System32"), windows.join(r"System32\WindowsPowerShell\v1.0"), windows];
    places.iter().map(|d| d.join(program)).find(|p| p.is_file()).map_or_else(|| program.to_string(), |p| p.to_string_lossy().into_owned())
}

/// ShellExecute "open": programs, documents, folders, shell: URIs, websites; never shows an error box of its own.
/// Err(code) is the Win32 error.
fn shell_open(target: &str, params: &str) -> Result<(), u32> {
    let file = HSTRING::from(target);
    let params_h = HSTRING::from(params);
    let mut info = SHELLEXECUTEINFOW {
        cbSize: size_of::<SHELLEXECUTEINFOW>() as u32,
        fMask: SEE_MASK_FLAG_NO_UI | SEE_MASK_NOASYNC,
        lpVerb: w!("open"),
        lpFile: PCWSTR(file.as_ptr()),
        lpParameters: if params.is_empty() { PCWSTR::null() } else { PCWSTR(params_h.as_ptr()) },
        nShow: SW_SHOWNORMAL.0,
        ..Default::default()
    };
    // SAFETY: the strings outlive the call.
    match unsafe { ShellExecuteExW(&mut info) } {
        Ok(()) => Ok(()),
        Err(e) => Err((e.code().0 as u32) & 0xFFFF),
    }
}

/// CreateProcess with the whole command line (Windows finds the program in it), no console window.
fn create_process(command_line: &str) -> windows::core::Result<()> {
    let mut line: Vec<u16> = command_line.encode_utf16().chain(std::iter::once(0)).collect();
    let si = STARTUPINFOW { cb: size_of::<STARTUPINFOW>() as u32, ..Default::default() };
    let mut pi = PROCESS_INFORMATION::default();
    // SAFETY: `line` is a writable NUL-terminated buffer as CreateProcessW requires; the handles are closed.
    unsafe {
        CreateProcessW(
            PCWSTR::null(),
            Some(PWSTR(line.as_mut_ptr())),
            None,
            None,
            false,
            CREATE_NO_WINDOW,
            None,
            PCWSTR::null(),
            &si,
            &mut pi,
        )?;
        let _ = CloseHandle(pi.hThread);
        let _ = CloseHandle(pi.hProcess);
    }
    Ok(())
}

fn spawn(program: &str, args: &[&str]) -> Result<(), RunError> {
    use std::os::windows::process::CommandExt;
    std::process::Command::new(windows_own(program))
        .args(args)
        .creation_flags(CREATE_NO_WINDOW.0)
        .spawn()
        .map(|_| ())
        .map_err(|e| if e.kind() == std::io::ErrorKind::NotFound { RunError::NotFound } else { RunError::Failed(e.to_string()) })
}

/// A program, file or command line the user entered (run_program, open_file, unknown "command" values).
pub fn launch_user(value: &str) -> Result<(), RunError> {
    let line = validate_user_command(value).map_err(RunError::Invalid)?;
    let line = expand_env(line);
    if shell_open(&line, "").is_ok() {
        return Ok(());
    }
    match create_process(&line) {
        Ok(()) => Ok(()),
        Err(e) if e.code() == ERROR_FILE_NOT_FOUND.to_hresult() || e.code() == ERROR_PATH_NOT_FOUND.to_hresult() => {
            if shell_fallback_allowed(&line) {
                spawn("cmd.exe", &["/d", "/c", &line])
            } else {
                Err(RunError::NotFound)
            }
        }
        Err(e) => Err(RunError::Failed(e.message())),
    }
}

/// A website: `https://` is added unless the value names a scheme FlexiKey opens.
pub fn normalize_url(value: &str) -> Option<String> {
    let v = value.trim();
    if v.is_empty() {
        return None;
    }
    let lower = v.to_lowercase();
    if ["http://", "https://", "file://", "ftp://"].iter().any(|p| lower.starts_with(p)) {
        Some(v.to_string())
    } else {
        Some(format!("https://{v}"))
    }
}

pub fn open_url(value: &str) -> Result<(), RunError> {
    let url = normalize_url(value).ok_or(RunError::Invalid("empty"))?;
    if url.contains(['\0', '\r', '\n']) {
        return Err(RunError::Invalid("invalid character"));
    }
    shell_open(&url, "").map_err(|code| RunError::Failed(format!("ShellExecute error {code}")))
}

fn enable_shutdown_privilege() {
    // SAFETY: standard privilege adjustment on our own token; the handle is closed.
    unsafe {
        let mut token = HANDLE::default();
        if OpenProcessToken(GetCurrentProcess(), TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY, &mut token).is_err() {
            return;
        }
        let mut luid = LUID::default();
        if LookupPrivilegeValueW(PCWSTR::null(), SE_SHUTDOWN_NAME, &mut luid).is_ok() {
            let tp = TOKEN_PRIVILEGES {
                PrivilegeCount: 1,
                Privileges: [LUID_AND_ATTRIBUTES { Luid: luid, Attributes: SE_PRIVILEGE_ENABLED }],
            };
            let _ = AdjustTokenPrivileges(token, false, Some(&tp), 0, None, None);
        }
        let _ = CloseHandle(token);
    }
}

/// Runs a built-in command.
pub fn run_builtin(cmd: &Command) -> Result<(), RunError> {
    match cmd.action {
        Impl::Run(program, args) => spawn(program, args),
        Impl::Open(target, params) => shell_open(&windows_own(target), params).map_err(|code| {
            if code == 2 || code == 3 { RunError::NotFound } else { RunError::Failed(format!("ShellExecute error {code}")) }
        }),
        Impl::Keys(shortcut, times) => {
            // let the keys of the hotkey that triggered this come up first
            std::thread::sleep(Duration::from_millis(60));
            inject::press_shortcut(shortcut, keys::foreground_layout(), times as usize)
                .map_err(|_| RunError::Failed("input blocked".into()))
        }
        Impl::Vk(vk, times) => {
            Plan::new().tap(vk, times as usize).send().map_err(|_| RunError::Failed("input blocked".into()))
        }
        Impl::Sleep => {
            enable_shutdown_privilege();
            // SAFETY: plain call; FALSE, FALSE, FALSE = sleep (not hibernate), wake events allowed.
            if unsafe { SetSuspendState(false, false, false) } { Ok(()) } else { Err(RunError::Failed("sleep refused".into())) }
        }
        Impl::Lock => {
            // SAFETY: plain call.
            unsafe { windows::Win32::System::Shutdown::LockWorkStation() }.map_err(|e| RunError::Failed(e.message()))
        }
        Impl::MonitorOff => {
            // SAFETY: posting (not sending) to every top-level window never blocks on a hung one.
            unsafe {
                PostMessageW(Some(HWND_BROADCAST), WM_SYSCOMMAND, WPARAM(SC_MONITORPOWER as usize), LPARAM(2))
            }
            .map_err(|e| RunError::Failed(e.message()))
        }
        Impl::EmptyRecycleBin => {
            // SAFETY: plain call; flags 7 = no confirmation, no progress, no sound.
            let r = unsafe { SHEmptyRecycleBinW(None::<HWND>, PCWSTR::null(), 7) };
            // an already empty bin returns an error code; that is fine
            let _ = r;
            Ok(())
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn urls_and_env() {
        assert_eq!(normalize_url(" macik.com.tr ").as_deref(), Some("https://macik.com.tr"));
        assert_eq!(normalize_url("HTTP://x").as_deref(), Some("HTTP://x"));
        assert_eq!(normalize_url("ftp://x").as_deref(), Some("ftp://x"));
        assert_eq!(normalize_url("  "), None);
        let windir = std::env::var("WINDIR").unwrap();
        assert_eq!(expand_env("%WINDIR%\\notepad.exe"), format!("{windir}\\notepad.exe"));
        assert_eq!(expand_env("plain"), "plain");
    }

    #[test]
    fn windows_programs_are_started_by_their_whole_path() {
        let windir = std::env::var("WINDIR").unwrap().to_lowercase();
        let own = |p: &str| windows_own(p).to_lowercase();
        assert_eq!(own("shutdown.exe"), format!("{windir}\\system32\\shutdown.exe"));
        assert_eq!(own("cmd.exe"), format!("{windir}\\system32\\cmd.exe"));
        assert_eq!(own("devmgmt.msc"), format!("{windir}\\system32\\devmgmt.msc"));
        assert_eq!(own("explorer.exe"), format!("{windir}\\explorer.exe"));
        assert_eq!(own("powershell.exe"), format!("{windir}\\system32\\windowspowershell\\v1.0\\powershell.exe"));
        // a browser, an address and a path stay what they are
        for same in ["chrome.exe", "ms-settings:", "shell:downloads", r"C:\x\cmd.exe"] {
            assert_eq!(windows_own(same), same);
        }
    }

    #[test]
    fn user_values_are_validated_and_missing_programs_reported() {
        assert_eq!(launch_user("  "), Err(RunError::Invalid("empty")));
        assert_eq!(launch_user("a\nb"), Err(RunError::Invalid("invalid character")));
        assert_eq!(launch_user("flexikey-no-such-program-xyz.exe --x"), Err(RunError::NotFound));
        // chaining characters never reach cmd.exe
        assert_eq!(launch_user("start x & del y"), Err(RunError::NotFound));
    }
}
