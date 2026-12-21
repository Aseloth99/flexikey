//! The Windows clipboard: plain and rich (CF_HTML) content marked private (kept out of clipboard history, cloud
//! clipboard and monitors), snapshots taken before a paste and restored after it only when nobody copied in between.

use std::time::Duration;

use windows::Win32::Foundation::{GlobalFree, HANDLE, HGLOBAL};
use windows::Win32::System::DataExchange::{
    CloseClipboard, EmptyClipboard, EnumClipboardFormats, GetClipboardData, GetClipboardSequenceNumber,
    OpenClipboard, RegisterClipboardFormatW, SetClipboardData,
};
use windows::Win32::System::Memory::{GMEM_MOVEABLE, GlobalAlloc, GlobalLock, GlobalSize, GlobalUnlock};
use windows::core::HSTRING;

pub const CF_TEXT: u32 = 1;
pub const CF_OEMTEXT: u32 = 7;
pub const CF_UNICODETEXT: u32 = 13;
pub const CF_LOCALE: u32 = 16;

pub const PRIVACY_FORMATS: [&str; 3] =
    ["ExcludeClipboardContentFromMonitorProcessing", "CanIncludeInClipboardHistory", "CanUploadToCloudClipboard"];

fn format_id(name: &str) -> u32 {
    // SAFETY: plain call.
    unsafe { RegisterClipboardFormatW(&HSTRING::from(name)) }
}

pub fn html_format() -> u32 {
    format_id("HTML Format")
}

pub fn rtf_format() -> u32 {
    format_id("Rich Text Format")
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Busy;

/// The clipboard, open. Closed when dropped (even after an error).
struct Open;

impl Open {
    /// Opens the clipboard, retrying 10 times 20 ms apart (another program may hold it).
    fn new() -> Result<Open, Busy> {
        for attempt in 0..10 {
            // SAFETY: plain call; closed in Drop.
            if unsafe { OpenClipboard(None) }.is_ok() {
                return Ok(Open);
            }
            if attempt < 9 {
                std::thread::sleep(Duration::from_millis(20));
            }
        }
        Err(Busy)
    }

    fn get(&self, format: u32) -> Option<Vec<u8>> {
        // SAFETY: the clipboard is open; the memory is locked only while copied.
        unsafe {
            let handle = GetClipboardData(format).ok()?;
            let global = HGLOBAL(handle.0);
            let size = GlobalSize(global);
            let ptr = GlobalLock(global) as *const u8;
            if ptr.is_null() {
                return None;
            }
            let data = std::slice::from_raw_parts(ptr, size).to_vec();
            let _ = GlobalUnlock(global);
            Some(data)
        }
    }

    fn set(&self, format: u32, data: &[u8]) -> bool {
        // SAFETY: the memory is handed to the clipboard on success and freed on failure.
        unsafe {
            let Ok(global) = GlobalAlloc(GMEM_MOVEABLE, data.len().max(1)) else { return false };
            let ptr = GlobalLock(global) as *mut u8;
            if ptr.is_null() {
                let _ = GlobalFree(Some(global));
                return false;
            }
            std::ptr::copy_nonoverlapping(data.as_ptr(), ptr, data.len());
            let _ = GlobalUnlock(global);
            if SetClipboardData(format, Some(HANDLE(global.0))).is_err() {
                let _ = GlobalFree(Some(global));
                return false;
            }
            true
        }
    }

    fn formats(&self) -> Vec<u32> {
        let mut out = Vec::new();
        let mut f = 0;
        loop {
            // SAFETY: the clipboard is open.
            f = unsafe { EnumClipboardFormats(f) };
            if f == 0 {
                break;
            }
            out.push(f);
        }
        out
    }

    fn mark_private(&self) {
        for name in PRIVACY_FORMATS {
            self.set(format_id(name), &0u32.to_le_bytes());
        }
    }
}

impl Drop for Open {
    fn drop(&mut self) {
        // SAFETY: we opened it.
        unsafe {
            let _ = CloseClipboard();
        }
    }
}

fn utf16z(text: &str) -> Vec<u8> {
    text.encode_utf16().chain(std::iter::once(0)).flat_map(|u| u.to_le_bytes()).collect()
}

/// Changes whenever anyone writes the clipboard.
pub fn sequence() -> u32 {
    // SAFETY: plain query.
    unsafe { GetClipboardSequenceNumber() }
}

/// The clipboard's text (None when it holds none).
pub fn get_text() -> Result<Option<String>, Busy> {
    let open = Open::new()?;
    Ok(open.get(CF_UNICODETEXT).map(|bytes| {
        let units: Vec<u16> = bytes.as_chunks::<2>().0.iter().map(|c| u16::from_le_bytes(*c)).collect();
        let end = units.iter().position(|u| *u == 0).unwrap_or(units.len());
        String::from_utf16_lossy(&units[..end])
    }))
}

/// Puts plain text on the clipboard (`private`: kept out of history/cloud/monitors). Returns the new sequence number.
pub fn set_text(text: &str, private: bool) -> Result<u32, Busy> {
    let open = Open::new()?;
    // SAFETY: the clipboard is open.
    unsafe {
        let _ = EmptyClipboard();
    }
    open.set(CF_UNICODETEXT, &utf16z(text));
    if private {
        open.mark_private();
    }
    drop(open);
    Ok(sequence())
}

/// Puts HTML (CF_HTML) and its plain text on the clipboard, marked private. Returns the new sequence number.
pub fn set_rich(html: &str, plain: &str) -> Result<u32, Busy> {
    let open = Open::new()?;
    // SAFETY: the clipboard is open.
    unsafe {
        let _ = EmptyClipboard();
    }
    let mut data = fk_core::html::cf_html(html);
    data.push(0);
    open.set(html_format(), &data);
    open.set(CF_UNICODETEXT, &utf16z(plain));
    open.mark_private();
    drop(open);
    Ok(sequence())
}

/// What was on the clipboard before FlexiKey pasted: every format that is plain memory (text, HTML, RTF, images as
/// DIB, copied files, the privacy marks, programs' own formats). `lossy`: something could not be kept (a picture only
/// as a GDI handle, a format its program failed to render, more than 64 MB, or more than 400 ms of rendering).
#[derive(Debug, Clone, Default)]
pub struct Snapshot {
    pub data: Vec<(u32, Vec<u8>)>,
    pub lossy: bool,
}

const CF_BITMAP: u32 = 2;
const CF_DIB: u32 = 8;
const CF_DIBV5: u32 = 17;
/// Handles that are not plain memory (bitmaps, metafiles, palettes, owner-display).
const GDI_FORMATS: [u32; 8] = [CF_BITMAP, 3, 9, 14, 0x80, 0x82, 0x83, 0x8E];
const MAX_SNAPSHOT: usize = 64 << 20;
const SNAPSHOT_BUDGET: Duration = Duration::from_millis(400);

fn format_name(f: u32) -> String {
    if f < 0xC000 {
        return String::new();
    }
    let mut buf = [0u16; 128];
    // SAFETY: the buffer is large enough for the length given.
    let n = unsafe { windows::Win32::System::DataExchange::GetClipboardFormatNameW(f, &mut buf) };
    String::from_utf16_lossy(&buf[..n.max(0) as usize])
}

/// OLE's own bookkeeping formats: copied as bytes they would point at a data object that no longer exists.
fn ole_internal(f: u32) -> bool {
    matches!(format_name(f).as_str(), "Ole Private Data" | "DataObject" | "OleClipboardPersistOnFlush")
}

pub fn snapshot() -> Result<Snapshot, Busy> {
    let open = Open::new()?;
    let started = std::time::Instant::now();
    let formats = open.formats();
    let has_dib = formats.contains(&CF_DIB) || formats.contains(&CF_DIBV5);
    let mut snap = Snapshot::default();
    let mut total = 0usize;
    let mut dib_kept = false;
    for f in formats {
        // made again by Windows from what is kept
        if [CF_TEXT, CF_OEMTEXT, CF_LOCALE].contains(&f) || (f == CF_BITMAP && has_dib) {
            continue;
        }
        if f == CF_DIB || f == CF_DIBV5 {
            if dib_kept {
                continue;
            }
            dib_kept = true;
        }
        if GDI_FORMATS.contains(&f) {
            snap.lossy = true;
            continue;
        }
        // private handles (0x200-0x3FF) belong to the program that put them there
        if (0x200..=0x3FF).contains(&f) || ole_internal(f) {
            continue;
        }
        if started.elapsed() > SNAPSHOT_BUDGET || total > MAX_SNAPSHOT {
            snap.lossy = true;
            break;
        }
        match open.get(f) {
            Some(d) => {
                total += d.len();
                snap.data.push((f, d));
            }
            None => snap.lossy = true,
        }
    }
    Ok(snap)
}

/// Puts a snapshot back, but only if the clipboard still holds what FlexiKey wrote (`written` = the sequence number
/// after FlexiKey's write): a copy the user made meanwhile is never overwritten. The restored copy is kept out of the
/// clipboard history and the cloud clipboard (the original is already there: no duplicate entry). Returns whether it
/// was restored.
pub fn restore(snap: &Snapshot, written: u32) -> Result<bool, Busy> {
    if sequence() != written {
        return Ok(false);
    }
    let open = Open::new()?;
    // SAFETY: the clipboard is open.
    unsafe {
        let _ = EmptyClipboard();
    }
    for (f, d) in &snap.data {
        open.set(*f, d);
    }
    for name in ["CanIncludeInClipboardHistory", "CanUploadToCloudClipboard"] {
        let id = format_id(name);
        if !snap.data.iter().any(|(f, _)| *f == id) {
            open.set(id, &0u32.to_le_bytes());
        }
    }
    Ok(true)
}

/// One format's bytes (None: not on the clipboard).
pub fn get_format(format: u32) -> Result<Option<Vec<u8>>, Busy> {
    Ok(Open::new()?.get(format))
}

/// Replaces the clipboard with these formats (`private`: kept out of history/cloud/monitors). Returns the new
/// sequence number.
pub fn set_formats(data: &[(u32, Vec<u8>)], private: bool) -> Result<u32, Busy> {
    let open = Open::new()?;
    // SAFETY: the clipboard is open.
    unsafe {
        let _ = EmptyClipboard();
    }
    for (f, d) in data {
        open.set(*f, d);
    }
    if private {
        open.mark_private();
    }
    drop(open);
    Ok(sequence())
}

pub fn register_format(name: &str) -> u32 {
    format_id(name)
}

/// Only text formats (what the tests may safely replace and put back).
pub fn only_text(snap: &Snapshot) -> bool {
    let text = [CF_UNICODETEXT, html_format(), rtf_format()];
    let private: Vec<u32> = PRIVACY_FORMATS.iter().map(|n| format_id(n)).collect();
    !snap.lossy && snap.data.iter().all(|(f, _)| text.contains(f) || private.contains(f))
}

// The clipboard itself is tested on a private window station, never on the user's clipboard (a test that
// stops half-way cannot put the user's copy back; over a remote desktop the clipboard redirection took the
// test's text away mid-test): `cargo run -p fk-win --example clip_isolated`.
