//! What the tray's menu holds: (when an update is on offer, first and with its own separator) "Güncelle · vX", then
//! Göster/Gizle, Ayarlar, Tümünü Duraklat / Devam Et, Hızlı Arama, Yeniden Yükle, Tema, and Çıkış. Labels follow the
//! language setting ("auto" = the Windows display language). While everything is paused the icon turns grey and its
//! tooltip says so. The icon and the menu's window themselves are app-shell's.
use app_shell::tray::{Icons, Look, Row, first_rows};
use serde::Serialize;

use crate::lang::t;
use crate::tf;

/// The tray icons: the app's own, and a grey one while everything is paused.
const ICONS: &Icons = &[
    (16, include_bytes!("../icons/tray_16.png")),
    (20, include_bytes!("../icons/tray_20.png")),
    (24, include_bytes!("../icons/tray_24.png")),
    (32, include_bytes!("../icons/tray_32.png")),
    (40, include_bytes!("../icons/tray_40.png")),
    (48, include_bytes!("../icons/tray_48.png")),
];
const PAUSED_ICONS: &Icons = &[
    (16, include_bytes!("../icons/tray_paused_16.png")),
    (20, include_bytes!("../icons/tray_paused_20.png")),
    (24, include_bytes!("../icons/tray_paused_24.png")),
    (32, include_bytes!("../icons/tray_paused_32.png")),
    (40, include_bytes!("../icons/tray_paused_40.png")),
    (48, include_bytes!("../icons/tray_paused_48.png")),
];

/// What the menu needs to know (the page draws it, `src/lib/traymenu.ts`; the native fallback is built from it too).
/// Sent as JSON (camelCase); api.ts `TrayMenuState` has the same fields.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MenuState {
    /// The window is open: the first entry hides it ("Gizle"), otherwise it shows it ("Göster").
    pub window_visible: bool,
    /// Everything is paused: the entry says "Devam Et".
    pub paused: bool,
    /// The shortcuts shown next to "Tümünü Duraklat" and "Hızlı Arama" ("" = none set).
    pub pause_keys: String,
    pub search_keys: String,
    /// The version of the update on offer.
    pub offer: Option<String>,
    /// The settings the page dresses itself in: "system" / "dark" / "light", "neumorphic" / "glass", "auto" / "tr" /
    /// "en", and the accent colour's name.
    pub theme: String,
    pub style: String,
    pub lang: String,
    pub accent: String,
}

/// The menu's state from the settings and what the app is doing.
pub fn menu_state(settings: &fk_core::config::Settings, paused: bool, window_visible: bool, offer: Option<String>) -> MenuState {
    let lang = match settings.language().as_str() {
        "tr" => "tr",
        "en" => "en",
        _ => "auto",
    };
    MenuState {
        window_visible,
        paused,
        pause_keys: fk_core::shortcut::display(&settings.pause_hotkey()),
        search_keys: fk_core::shortcut::display(&settings.search_hotkey()),
        offer: offer.filter(|v| !v.is_empty()),
        theme: settings.theme().into(),
        style: settings.design().into(),
        lang: lang.into(),
        accent: settings.accent().into(),
    }
}

/// The entries, in order: [Güncelle · vX, --], Göster/Gizle, Ayarlar, --, Tümünü Duraklat/Devam Et, Hızlı Arama,
/// Yeniden Yükle, --, Tema, --, Çıkış.
/// (The page builds the same list: src/lib/traymenu.ts.)
fn rows(ms: &MenuState) -> Vec<Row> {
    let mut rows = first_rows(ms.offer.as_deref(), ms.window_visible);
    rows.push(Row::settings());
    rows.push(Row::Sep);
    rows.push(Row::with_keys("pause", if ms.paused { t("Devam Et", "Resume") } else { t("Tümünü Duraklat", "Pause All") }, &ms.pause_keys));
    rows.push(Row::with_keys("search", t("Hızlı Arama", "Quick Search"), &ms.search_keys));
    rows.push(Row::item("reload", t("Yeniden Yükle", "Reload")));
    rows.push(Row::Sep);
    rows.push(Row::Theme);
    rows.push(Row::Sep);
    rows.push(Row::quit());
    rows
}

/// The tooltip: the name, and "Duraklatıldı" while everything is paused.
pub fn tooltip(paused: bool) -> String {
    if paused { tf!("FlexiKey — {}", "FlexiKey — {}", crate::lang::t("Duraklatıldı", "Paused")) } else { "FlexiKey".into() }
}

/// The icon and its menu as they should be now.
pub fn look(ms: MenuState) -> Look {
    Look {
        rows: rows(&ms),
        theme: ms.theme.clone(),
        tooltip: tooltip(ms.paused),
        icons: if ms.paused { PAUSED_ICONS } else { ICONS },
        state: serde_json::to_value(ms).unwrap_or_default(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use fk_core::config::Settings;
    use serde_json::json;

    fn settings(over: serde_json::Value) -> Settings {
        let mut s = Settings::default();
        for (k, v) in over.as_object().unwrap() {
            s.set(k, v.clone());
        }
        s
    }

    fn ids(ms: &MenuState) -> Vec<&'static str> {
        rows(ms).iter().map(Row::id).collect()
    }

    fn label(id: &str, ms: &MenuState) -> String {
        rows(ms).into_iter().find_map(|r| match r { Row::Item { id: i, label, .. } if i == id => Some(label), _ => None }).unwrap()
    }

    #[test]
    fn the_entries_follow_window_pause_and_offer() {
        let s = settings(json!({}));
        let ms = menu_state(&s, false, false, None);
        assert_eq!(ids(&ms), ["show", "settings", "--", "pause", "search", "reload", "--", "theme", "--", "quit"]);
        let ms = menu_state(&s, true, true, Some("2.0.1".into()));
        assert_eq!(ids(&ms)[..3], ["update", "--", "hide"]);
        assert!(["Devam Et", "Resume"].contains(&label("pause", &ms).as_str()));
        assert!(["Güncelle · v2.0.1", "Update · v2.0.1"].contains(&label("update", &ms).as_str()));
        assert_eq!(menu_state(&s, false, false, Some(String::new())).offer, None, "an empty version is no offer");
    }

    #[test]
    fn the_state_carries_the_look_and_the_shortcuts() {
        let s = settings(json!({"theme": "Dark", "design": "glass", "language": "en", "accent": "purple",
            "search_hotkey": "ctrl+shift+space", "pause_hotkey": "ctrl+alt+p"}));
        let ms = menu_state(&s, false, true, None);
        assert_eq!((ms.theme.as_str(), ms.style.as_str(), ms.lang.as_str(), ms.accent.as_str()), ("dark", "glass", "en", "violet"));
        assert_eq!(ms.search_keys, "Ctrl + Shift + Space");
        assert_eq!(ms.pause_keys, "Ctrl + Alt + P");
        assert_eq!(rows(&ms).into_iter().filter_map(|r| match r { Row::Item { id, keys, .. } => Some((id, keys)), _ => None }).filter(|(_, k)| !k.is_empty()).map(|(id, _)| id).collect::<Vec<_>>(), ["pause", "search"]);
        // unknown values fall back to the defaults
        let ms = menu_state(&settings(json!({"theme": 5, "design": "x", "language": "de", "accent": "x"})), false, false, None);
        assert_eq!((ms.theme.as_str(), ms.style.as_str(), ms.lang.as_str(), ms.accent.as_str()), ("system", "neumorphic", "auto", "cyan"));
        assert_eq!((ms.search_keys.as_str(), ms.pause_keys.as_str()), ("", ""));
    }

    #[test]
    fn the_tray_icons_decode_at_their_sizes() {
        for (size, png) in ICONS.iter().chain(PAUSED_ICONS) {
            let i = tauri::image::Image::from_bytes(png).expect("decodes");
            assert_eq!((i.width(), i.height()), (*size as u32, *size as u32));
        }
        assert!(tooltip(false) == "FlexiKey" && tooltip(true).starts_with("FlexiKey — "));
    }
}
