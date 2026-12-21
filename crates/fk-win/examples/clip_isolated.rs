//! Tests the clipboard snapshot on a private window station (its own clipboard), so the user's clipboard is never
//! touched: `cargo run -p fk-win --example clip_isolated`.

use fk_win::clipboard::{self, CF_UNICODETEXT};
use windows::Win32::System::StationsAndDesktops::{
    CreateDesktopW, CreateWindowStationW, DESKTOP_CONTROL_FLAGS, SetProcessWindowStation, SetThreadDesktop,
};
use windows::core::w;

fn main() {
    // SAFETY: a fresh window station and desktop for this process only; they go away with it.
    unsafe {
        // unnamed: Windows names it after the logon session (a named one needs rights a user does not have)
        let station = CreateWindowStationW(windows::core::PCWSTR::null(), 0, 0x37F, None).expect("window station");
        SetProcessWindowStation(station).expect("set station");
        let desk = CreateDesktopW(w!("Default"), None, None, DESKTOP_CONTROL_FLAGS(0), 0x01FF, None).expect("desktop");
        SetThreadDesktop(desk).expect("set desktop");
    }
    let mut dib = Vec::new();
    for v in [40i32, 1, 1] {
        dib.extend_from_slice(&v.to_le_bytes());
    }
    dib.extend_from_slice(&1u16.to_le_bytes());
    dib.extend_from_slice(&32u16.to_le_bytes());
    dib.extend_from_slice(&[0u8; 24]);
    dib.extend_from_slice(&[0x10, 0x20, 0x30, 0x00]);
    let custom = clipboard::register_format("FlexiKey.Test.Format");
    let files = 15u32; // CF_HDROP: a DROPFILES header + one double-NUL-terminated path
    let mut hdrop = Vec::new();
    hdrop.extend_from_slice(&20u32.to_le_bytes());
    hdrop.extend_from_slice(&[0u8; 12]);
    hdrop.extend_from_slice(&1u32.to_le_bytes());
    for u in "C:\\x.txt\0\0".encode_utf16() {
        hdrop.extend_from_slice(&u.to_le_bytes());
    }
    clipboard::set_formats(&[(8, dib.clone()), (custom, b"abc".to_vec()), (files, hdrop.clone())], false).unwrap();
    let snap = clipboard::snapshot().unwrap();
    let kept: Vec<u32> = snap.data.iter().map(|(f, _)| *f).collect();
    println!("kept formats: {kept:?}, lossy: {}", snap.lossy);
    assert!(!snap.lossy);
    assert!(kept.contains(&8) && kept.contains(&custom) && kept.contains(&files));
    assert!(!kept.contains(&2), "CF_BITMAP is made again from the DIB");
    let written = clipboard::set_rich("<b>kalın</b>", "kalın").unwrap();
    assert_eq!(clipboard::get_text().unwrap().as_deref(), Some("kalın"));
    assert!(clipboard::restore(&snap, written).unwrap());
    assert_eq!(&clipboard::get_format(8).unwrap().unwrap()[..dib.len()], &dib[..]);
    assert_eq!(&clipboard::get_format(custom).unwrap().unwrap()[..3], b"abc");
    assert_eq!(&clipboard::get_format(files).unwrap().unwrap()[..hdrop.len()], &hdrop[..]);
    let hist = clipboard::register_format("CanIncludeInClipboardHistory");
    assert_eq!(clipboard::get_format(hist).unwrap().unwrap()[..4], [0, 0, 0, 0]);
    // a copy made in between is never overwritten
    let written = clipboard::set_text("benim", true).unwrap();
    clipboard::set_text("kullanıcının kopyası", false).unwrap();
    assert!(!clipboard::restore(&snap, written).unwrap());
    assert_eq!(clipboard::get_text().unwrap().as_deref(), Some("kullanıcının kopyası"));
    assert!(clipboard::get_format(CF_UNICODETEXT).unwrap().is_some());
    // text round trip (Turkish letters, a character outside the BMP) and the HTML fragment of rich text
    clipboard::set_text("FlexiKey test ğüş 😀", true).unwrap();
    assert_eq!(clipboard::get_text().unwrap().as_deref(), Some("FlexiKey test ğüş 😀"));
    let before = clipboard::snapshot().unwrap();
    let seq = clipboard::set_rich("<b>kalın ç</b>", "kalın ç").unwrap();
    assert_eq!(clipboard::get_text().unwrap().as_deref(), Some("kalın ç"));
    let html = clipboard::get_format(clipboard::register_format("HTML Format")).unwrap().unwrap();
    assert!(String::from_utf8_lossy(&html).contains("<!--StartFragment--><b>kalın ç</b><!--EndFragment-->"));
    assert!(clipboard::get_format(hist).unwrap().is_some(), "kept out of the clipboard history");
    // a stale sequence number never restores; the current one does
    assert!(!clipboard::restore(&before, seq - 1).unwrap());
    assert!(clipboard::restore(&before, clipboard::sequence()).unwrap());
    assert_eq!(clipboard::get_text().unwrap().as_deref(), Some("FlexiKey test ğüş 😀"));
    println!("isolated clipboard: OK");
}
