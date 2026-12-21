//! The window the user types into: its program, remote-desktop clients, classic password boxes, bringing a window
//! back to the front, idle time and the list of open programs.

use std::time::{Duration, Instant};

use windows::Win32::Foundation::{CloseHandle, HWND, LPARAM, TRUE};
use windows::Win32::System::SystemInformation::GetTickCount;
use windows::Win32::System::Threading::{
    AttachThreadInput, GetCurrentProcessId, GetCurrentThreadId, OpenProcess, PROCESS_NAME_WIN32,
    PROCESS_QUERY_LIMITED_INFORMATION, QueryFullProcessImageNameW,
};
use windows::Win32::UI::Input::KeyboardAndMouse::{GetLastInputInfo, LASTINPUTINFO};
use windows::Win32::UI::WindowsAndMessaging::{
    BringWindowToTop, EnumWindows, GUITHREADINFO, GW_OWNER, GWL_EXSTYLE, GWL_STYLE, GetForegroundWindow,
    GetGUIThreadInfo, GetWindow, GetWindowLongW, GetWindowTextLengthW, GetWindowTextW, GetWindowThreadProcessId,
    IsIconic, IsWindow, IsWindowVisible, SW_RESTORE, SetForegroundWindow, ShowWindow, WS_EX_TOOLWINDOW,
};
use windows::core::{BOOL, PWSTR};

/// A window handle as a plain number (safe to send between threads).
pub type Window = isize;

fn hwnd(w: Window) -> HWND {
    HWND(w as *mut _)
}

pub fn foreground() -> Window {
    // SAFETY: plain query.
    unsafe { GetForegroundWindow().0 as isize }
}

pub fn is_window(w: Window) -> bool {
    // SAFETY: plain query.
    w != 0 && unsafe { IsWindow(Some(hwnd(w))).as_bool() }
}

pub fn pid_of(w: Window) -> u32 {
    let mut pid = 0u32;
    // SAFETY: plain query.
    unsafe { GetWindowThreadProcessId(hwnd(w), Some(&mut pid)) };
    pid
}

pub fn thread_of(w: Window) -> u32 {
    // SAFETY: plain query.
    unsafe { GetWindowThreadProcessId(hwnd(w), None) }
}

pub fn own_pid() -> u32 {
    // SAFETY: plain query.
    unsafe { GetCurrentProcessId() }
}

/// Full path of a process's program; "" when it cannot be read.
pub fn process_path(pid: u32) -> String {
    if pid == 0 {
        return String::new();
    }
    // SAFETY: the handle is closed below; the buffer outlives the call.
    unsafe {
        let Ok(handle) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) else { return String::new() };
        let mut buf = [0u16; 1024];
        let mut len = buf.len() as u32;
        let ok = QueryFullProcessImageNameW(handle, PROCESS_NAME_WIN32, PWSTR(buf.as_mut_ptr()), &mut len).is_ok();
        let _ = CloseHandle(handle);
        if ok { String::from_utf16_lossy(&buf[..len as usize]) } else { String::new() }
    }
}

/// "C:\\Program Files\\App\\App.EXE" → "app.exe".
pub fn exe_name(path: &str) -> String {
    path.replace('/', "\\").rsplit('\\').next().unwrap_or("").trim().to_lowercase()
}

pub fn window_exe(w: Window) -> String {
    exe_name(&process_path(pid_of(w)))
}

pub fn title_of(w: Window) -> String {
    // SAFETY: the buffer outlives the call.
    unsafe {
        let len = GetWindowTextLengthW(hwnd(w));
        if len <= 0 {
            return String::new();
        }
        let mut buf = vec![0u16; len as usize + 1];
        let n = GetWindowTextW(hwnd(w), &mut buf);
        String::from_utf16_lossy(&buf[..n.max(0) as usize])
    }
}

/// Remote desktop / remote control clients: what is typed there goes to another PC (where a FlexiKey may expand too).
pub const REMOTE_CLIENTS: [&str; 12] = [
    "mstsc.exe",
    "msrdc.exe",
    "msrdcw.exe",
    "windows365.exe",
    "vmconnect.exe",
    "rustdesk.exe",
    "anydesk.exe",
    "teamviewer.exe",
    "vncviewer.exe",
    "tvnviewer.exe",
    "moonlight.exe",
    "parsecd.exe",
];

/// Is this program a remote-desktop client? (WSLg's msrdc shows Linux apps on this PC: not remote.)
pub fn is_remote_client(path: &str) -> bool {
    let lower = path.replace('/', "\\").to_lowercase();
    if lower.contains("\\wsl\\") || lower.contains("windowssubsystemforlinux") {
        return false;
    }
    REMOTE_CLIENTS.contains(&exe_name(&lower).as_str())
}

/// Is the focused control a classic Win32 password box (ES_PASSWORD)? Best effort: browsers and modern UI frameworks
/// draw their own fields and are not seen here.
pub fn focused_is_password() -> bool {
    // SAFETY: plain queries with a correctly sized structure.
    unsafe {
        let fg = GetForegroundWindow();
        if fg.0.is_null() {
            return false;
        }
        let thread = GetWindowThreadProcessId(fg, None);
        let mut info = GUITHREADINFO { cbSize: size_of::<GUITHREADINFO>() as u32, ..Default::default() };
        if GetGUIThreadInfo(thread, &mut info).is_err() || info.hwndFocus.0.is_null() {
            return false;
        }
        GetWindowLongW(info.hwndFocus, GWL_STYLE) & 0x20 != 0
    }
}

/// Seconds since the last keyboard or mouse input anywhere (tick wrap-around safe).
pub fn idle_seconds() -> f64 {
    let mut info = LASTINPUTINFO { cbSize: size_of::<LASTINPUTINFO>() as u32, dwTime: 0 };
    // SAFETY: plain queries.
    unsafe {
        if !GetLastInputInfo(&mut info).as_bool() {
            return 0.0;
        }
        GetTickCount().wrapping_sub(info.dwTime) as f64 / 1000.0
    }
}

/// Brings a window to the front. `attach`: borrow the foreground thread's input for a moment (Windows otherwise
/// only flashes the taskbar). True when it is in front.
pub fn bring_to_front(w: Window, attach: bool) -> bool {
    if !is_window(w) {
        return false;
    }
    let current = foreground();
    if current == w {
        return true;
    }
    // SAFETY: plain Win32 calls; the input attachment is always undone.
    unsafe {
        let own = GetCurrentThreadId();
        let other = if attach && current != 0 { thread_of(current) } else { 0 };
        let attached = other != 0 && other != own && AttachThreadInput(other, own, true).as_bool();
        if IsIconic(hwnd(w)).as_bool() {
            let _ = ShowWindow(hwnd(w), SW_RESTORE);
        }
        let _ = BringWindowToTop(hwnd(w));
        let _ = SetForegroundWindow(hwnd(w));
        if attached {
            let _ = AttachThreadInput(other, own, false);
        }
    }
    foreground() == w
}

/// Waits until the window is in front (at most `timeout`).
pub fn wait_foreground(w: Window, timeout: Duration) -> bool {
    let deadline = Instant::now() + timeout;
    loop {
        if foreground() == w {
            return true;
        }
        if Instant::now() >= deadline {
            return false;
        }
        std::thread::sleep(Duration::from_millis(20));
    }
}

fn top_level_windows() -> Vec<Window> {
    unsafe extern "system" fn collect(h: HWND, data: LPARAM) -> BOOL {
        // SAFETY: `data` is the Vec passed below, alive for the whole EnumWindows call.
        let list = unsafe { &mut *(data.0 as *mut Vec<Window>) };
        list.push(h.0 as isize);
        TRUE
    }
    let mut list: Vec<Window> = Vec::new();
    // SAFETY: the callback only pushes into `list`.
    unsafe {
        let _ = EnumWindows(Some(collect), LPARAM(&mut list as *mut _ as isize));
    }
    list
}

/// A window of the kind the taskbar shows: visible, titled, unowned, not a tool window.
pub fn is_app_window(w: Window) -> bool {
    // SAFETY: plain queries.
    unsafe {
        if !IsWindowVisible(hwnd(w)).as_bool() {
            return false;
        }
        if GetWindow(hwnd(w), GW_OWNER).is_ok_and(|o| !o.0.is_null()) {
            return false;
        }
        if GetWindowLongW(hwnd(w), GWL_EXSTYLE) as u32 & WS_EX_TOOLWINDOW.0 != 0 {
            return false;
        }
    }
    !title_of(w).trim().is_empty()
}

/// The top-most program window that is not FlexiKey's and not minimised (where text from the tray's Quick Search
/// goes). 0 when there is none.
pub fn last_app_window() -> Window {
    let own = own_pid();
    for w in top_level_windows() {
        // SAFETY: plain query.
        if w == 0 || !is_app_window(w) || unsafe { IsIconic(hwnd(w)).as_bool() } {
            continue;
        }
        let pid = pid_of(w);
        if pid != 0 && pid != own {
            return w;
        }
    }
    0
}

/// Programs with open windows: (exe name, a window title), each program once, in screen order, FlexiKey left out.
pub fn open_programs(limit: usize) -> Vec<(String, String)> {
    let own = own_pid();
    let mut out: Vec<(String, String)> = Vec::new();
    for w in top_level_windows() {
        if w == 0 || !is_app_window(w) {
            continue;
        }
        let pid = pid_of(w);
        if pid == 0 || pid == own {
            continue;
        }
        let name = exe_name(&process_path(pid));
        if name.is_empty() || out.iter().any(|(n, _)| *n == name) {
            continue;
        }
        out.push((name, title_of(w).trim().to_string()));
        if out.len() >= limit {
            break;
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn remote_clients_but_not_wslg() {
        assert!(is_remote_client(r"C:\Windows\System32\mstsc.exe"));
        assert!(is_remote_client(r"C:\Program Files\AnyDesk\AnyDesk.exe"));
        assert!(!is_remote_client(r"C:\Program Files\WSL\msrdc.exe"));
        assert!(!is_remote_client(r"C:\Program Files\WindowsApps\MicrosoftCorporationII.WindowsSubsystemForLinux_2\msrdc.exe"));
        assert!(is_remote_client(r"C:\Program Files\Remote Desktop\msrdc.exe"));
        assert!(!is_remote_client(r"C:\Windows\notepad.exe"));
        assert_eq!(exe_name("C:/A/B/App.EXE"), "app.exe");
    }

    #[test]
    fn live_queries_do_not_fail() {
        assert!(idle_seconds() >= 0.0);
        let _ = focused_is_password();
        let fg = foreground();
        if fg != 0 {
            assert!(is_window(fg));
        }
        assert!(!is_window(0));
        assert!(!process_path(own_pid()).is_empty());
        let _ = open_programs(5);
        let _ = last_app_window();
    }
}
