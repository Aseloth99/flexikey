//! Secret values on disk: `"dpapi1:" + base64(CryptProtectData(utf8))`, bound to the Windows account (the same blobs
//! as FlexiKey 1.x).

use base64::Engine;
use base64::engine::general_purpose::STANDARD;
use fk_core::config::SecretCodec;
use fk_core::records::SECRET_PREFIX;
use windows::Win32::Foundation::{HLOCAL, LocalFree};
use windows::Win32::Security::Cryptography::{
    CRYPT_INTEGER_BLOB, CRYPTPROTECT_UI_FORBIDDEN, CryptProtectData, CryptUnprotectData,
};
use windows::core::w;

const ENTROPY: &[u8] = b"FlexiKey.secret.v1";

fn blob_of(data: &[u8]) -> CRYPT_INTEGER_BLOB {
    CRYPT_INTEGER_BLOB { cbData: data.len() as u32, pbData: data.as_ptr() as *mut u8 }
}

/// Takes the bytes of a blob DPAPI allocated and frees it.
fn take(out: CRYPT_INTEGER_BLOB) -> Vec<u8> {
    if out.pbData.is_null() {
        return Vec::new();
    }
    // SAFETY: DPAPI returned `cbData` bytes at `pbData`, freed with LocalFree once copied.
    let bytes = unsafe { std::slice::from_raw_parts(out.pbData, out.cbData as usize) }.to_vec();
    unsafe {
        let _ = LocalFree(Some(HLOCAL(out.pbData as _)));
    }
    bytes
}

pub fn protect_bytes(data: &[u8]) -> Option<Vec<u8>> {
    let input = blob_of(data);
    let entropy = blob_of(ENTROPY);
    let mut out = CRYPT_INTEGER_BLOB::default();
    // SAFETY: the input blobs point at live slices for the call; `out` is filled by DPAPI.
    unsafe {
        CryptProtectData(&input, w!("FlexiKey"), Some(&entropy), None, None, CRYPTPROTECT_UI_FORBIDDEN, &mut out)
            .ok()?;
    }
    Some(take(out))
}

pub fn unprotect_bytes(data: &[u8]) -> Option<Vec<u8>> {
    let input = blob_of(data);
    let entropy = blob_of(ENTROPY);
    let mut out = CRYPT_INTEGER_BLOB::default();
    // SAFETY: as above.
    unsafe {
        CryptUnprotectData(&input, None, Some(&entropy), None, None, CRYPTPROTECT_UI_FORBIDDEN, &mut out).ok()?;
    }
    Some(take(out))
}

/// Text → `dpapi1:…`; None for empty text or when DPAPI refuses.
pub fn protect(text: &str) -> Option<String> {
    if text.is_empty() {
        return None;
    }
    let sealed = protect_bytes(text.as_bytes())?;
    Some(format!("{SECRET_PREFIX}{}", STANDARD.encode(sealed)))
}

/// `dpapi1:…` → text; None when it belongs to another account/PC or is broken.
pub fn unprotect(token: &str) -> Option<String> {
    let body = token.strip_prefix(SECRET_PREFIX)?;
    let raw = STANDARD.decode(body.trim()).ok()?;
    String::from_utf8(unprotect_bytes(&raw)?).ok()
}

/// The codec the settings use on Windows.
pub struct Dpapi;

impl SecretCodec for Dpapi {
    fn seal(&self, plain: &str) -> Option<String> {
        protect(plain)
    }
    fn open(&self, token: &str) -> Option<String> {
        unprotect(token)
    }
    fn available(&self) -> bool {
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trip_and_fresh_blobs() {
        let a = protect("parola ğüşiöç 🔑").unwrap();
        let b = protect("parola ğüşiöç 🔑").unwrap();
        assert!(a.starts_with("dpapi1:"));
        assert_ne!(a, b);
        assert_eq!(unprotect(&a).as_deref(), Some("parola ğüşiöç 🔑"));
        assert_eq!(unprotect(&b).as_deref(), Some("parola ğüşiöç 🔑"));
        assert_eq!(protect(""), None);
        assert_eq!(unprotect("dpapi1:bm90IGEgYmxvYg=="), None);
        assert_eq!(unprotect("dpapi1:%%%"), None);
        assert_eq!(unprotect("plain"), None);
    }
}
