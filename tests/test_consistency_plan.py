"""6 Aralık 2026 tutarlılık planı (FlexiKey payı): indirme adresi/yönlendirme kuralları (A2), crash.log sınırı (A5), yarım
indirme artıkları (B8), Ayarlar sayfa düzeni ve vurgu noktaları (C8, C9), kesin metinler (D1, D2, D4, D6, D7, D8), boyut
biçimi, günlük biçimi ve "testler gerçek kayıt defterine yazamaz" koruması (E).

Gerçek kayıt defterine/ayarlara DOKUNMAZ; ağ kullanılmaz."""

from __future__ import annotations

import logging
import os
import pathlib
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest import mock

import _support  # noqa: F401  (offscreen Qt, proje kökü sys.path'te, kayıt defteri koruması)
import _registry_guard

from PyQt6.QtWidgets import QApplication, QFrame, QWidget

from src.gui import main_window as mw
from src.gui import message_box
from src.gui.chrome_dialog import ChromeDialog
from src.gui.message_box import MessageBox
from src.utils import crashlog, helpers, locales, startup, update_installer, updater
from src.utils.settings_manager import DEFAULT_SETTINGS, SettingsManager
from src.utils.theme_manager import DEFAULT_ACCENT, ORDERED_ACCENT_KEYS, ThemeManager

ROOT = pathlib.Path(__file__).resolve().parents[1]
HOST = "macik.com.tr"


def _frozen(value: bool):
    return mock.patch.object(sys, "frozen", value, create=True)


# ---------------------------------------------------------------------------------------------------------------
# A2: indirme adresi ve yönlendirme
# ---------------------------------------------------------------------------------------------------------------
class DownloadUrlRuleTests(unittest.TestCase):
    def test_https_on_the_trusted_host_or_a_subdomain_is_accepted(self):
        for url in (f"https://{HOST}/a/FlexiKey.exe", f"https://{HOST}:443/a", f"https://cdn.{HOST}/a",
                    f"https://{HOST}./a", f"  https://{HOST}/a  "):
            self.assertEqual(updater.validate_download_url(url, HOST), url.strip(), url)

    def test_everything_else_is_refused(self):
        bad = ["", None, "   ", f"http://{HOST}/a", f"ftp://{HOST}/a", f"https://{HOST}:8443/a",
               f"https://user:pw@{HOST}/a", f"https://user@{HOST}/a", "https:///a", "https://example.com/a",
               f"https://{HOST}.example.com/a", f"https://evil{HOST}/a", "https://[::1/a", f"https://{HOST}:port/a"]
        for url in bad:
            with self.assertRaises(ValueError, msg=repr(url)):
                updater.validate_download_url(url, HOST)

    def test_loopback_is_a_development_convenience_only(self):
        with _frozen(False):
            self.assertTrue(updater.is_local_dev_host("127.0.0.1"))
            self.assertEqual(updater.validate_download_url("http://127.0.0.1:8123/x", HOST), "http://127.0.0.1:8123/x")
            with self.assertRaises(ValueError):
                updater.validate_download_url("ftp://127.0.0.1/x", HOST)
        with _frozen(True):                      # derlenmiş uygulama: loopback da reddedilir
            self.assertFalse(updater.is_local_dev_host("127.0.0.1"))
            for url in ("http://127.0.0.1:8123/x", "http://localhost/x", "https://localhost:8443/x"):
                with self.assertRaises(ValueError, msg=url):
                    updater.validate_download_url(url, HOST)

    def test_redirects_are_checked_with_the_same_rules_before_they_are_followed(self):
        handler = update_installer._SafeRedirectHandler()
        request = urllib.request.Request(f"https://{HOST}/a")
        with mock.patch.object(update_installer, "trusted_update_host", return_value=HOST), _frozen(True):
            for target in ("https://example.com/b", f"http://{HOST}/b", f"https://{HOST}:8443/b",
                           f"https://u:p@{HOST}/b", "http://127.0.0.1/b"):
                with self.assertRaises(urllib.error.URLError, msg=target):
                    handler.redirect_request(request, None, 302, "Found", {}, target)
            followed = handler.redirect_request(request, None, 302, "Found", {}, f"https://cdn.{HOST}/b")
        self.assertEqual(followed.full_url, f"https://cdn.{HOST}/b")
        self.assertFalse(hasattr(update_installer, "_HttpsOnlyRedirectHandler"), "eski gevşek denetim kalmadı")


# ---------------------------------------------------------------------------------------------------------------
# A5: crash.log sınırı
# ---------------------------------------------------------------------------------------------------------------
class CrashLogCapTests(unittest.TestCase):
    def test_limit_is_one_megabyte(self):
        self.assertEqual(crashlog.MAX_CRASH_LOG_BYTES, 1024 * 1024)

    def test_a_big_log_becomes_dot_1_and_replaces_the_old_one(self):
        with tempfile.TemporaryDirectory() as raw:
            path = pathlib.Path(raw) / "crash.log"
            old = pathlib.Path(raw) / "crash.log.1"
            old.write_bytes(b"eski")
            path.write_bytes(b"x" * 101)
            self.assertTrue(crashlog.rotate_crash_log(path, max_bytes=100))
            self.assertFalse(path.exists())
            self.assertEqual(old.read_bytes(), b"x" * 101)

    def test_a_small_or_missing_log_is_left_alone(self):
        with tempfile.TemporaryDirectory() as raw:
            path = pathlib.Path(raw) / "crash.log"
            self.assertFalse(crashlog.rotate_crash_log(path, max_bytes=100), "dosya yok: hata değil")
            path.write_bytes(b"x" * 100)
            self.assertFalse(crashlog.rotate_crash_log(path, max_bytes=100))
            self.assertEqual(path.stat().st_size, 100)

    def test_a_failing_rename_never_breaks_startup(self):
        with tempfile.TemporaryDirectory() as raw:
            path = pathlib.Path(raw) / "crash.log"
            path.write_bytes(b"x" * 200)
            with mock.patch.object(pathlib.Path, "replace", side_effect=PermissionError("kilitli")):
                self.assertFalse(crashlog.rotate_crash_log(path, max_bytes=100))
            self.assertTrue(path.exists())

    def test_install_rotates_before_opening(self):
        source = (ROOT / "src" / "utils" / "crashlog.py").read_text(encoding="utf-8")
        body = source.split("def install_crash_log", 1)[1]
        self.assertLess(body.index("rotate_crash_log(path)"), body.index("open("))


# ---------------------------------------------------------------------------------------------------------------
# B8: yarım indirme artıkları
# ---------------------------------------------------------------------------------------------------------------
class StalePartCleanupTests(unittest.TestCase):
    def _make(self, folder, name, age=0.0, now=1_000_000.0):
        path = os.path.join(folder, name)
        with open(path, "wb") as handle:
            handle.write(b"yarim")
        os.utime(path, (now - age, now - age))
        return path

    def test_dead_owner_is_removed_and_a_live_fresh_download_is_kept(self):
        now = 1_000_000.0
        prefix = update_installer.PACKAGE_NAME
        with tempfile.TemporaryDirectory() as raw:
            dead = self._make(raw, f"{prefix}.111.1.part")
            alive = self._make(raw, f"{prefix}.222.1.part")
            alive_old = self._make(raw, f"{prefix}.222.2.part", age=update_installer.STALE_PART_SECONDS + 5)
            own = self._make(raw, f"{prefix}.{os.getpid()}.9.part", age=update_installer.STALE_PART_SECONDS + 5)
            odd = self._make(raw, f"{prefix}.eski.part")
            package = self._make(raw, prefix)                         # hazır paket: dokunulmaz
            other = self._make(raw, "Baska_Update.pkg.111.1.part")    # başka uygulamanın dosyası: dokunulmaz
            removed = update_installer.cleanup_stale_parts(raw, now=now, pid_alive=lambda pid: pid == 222)
            self.assertEqual(removed, 3)
            self.assertEqual([os.path.exists(p) for p in (dead, alive, alive_old, own, odd, package, other)],
                             [False, True, False, True, False, True, True])

    def test_missing_folder_and_locked_files_do_not_raise(self):
        self.assertEqual(update_installer.cleanup_stale_parts(os.path.join(tempfile.gettempdir(), "yok-boyle-klasor-fk")), 0)
        with tempfile.TemporaryDirectory() as raw:
            self._make(raw, f"{update_installer.PACKAGE_NAME}.111.1.part")
            with mock.patch.object(update_installer.os, "remove", side_effect=PermissionError("kilitli")):
                self.assertEqual(update_installer.cleanup_stale_parts(raw, pid_alive=lambda pid: False), 0)

    def test_startup_calls_the_cleanup_and_swallows_errors(self):
        from src import app as app_module

        with mock.patch.object(update_installer, "cleanup_stale_parts", side_effect=RuntimeError("x")) as cleanup:
            app_module.FlexiKeyApp._cleanup_stale_downloads()      # hata yükseltmez
        cleanup.assert_called_once()
        source = (ROOT / "src" / "app.py").read_text(encoding="utf-8")
        self.assertIn("self._cleanup_stale_downloads()", source)


# ---------------------------------------------------------------------------------------------------------------
# C4, C8, C9, D1: Ayarlar penceresi
# ---------------------------------------------------------------------------------------------------------------
class SettingsWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qapp = QApplication.instance() or QApplication([])

    def setUp(self):
        self.addCleanup(MessageBox.set_test_hook, None)
        self.addCleanup(message_box.reset_configuration)
        self.addCleanup(locales.set_preferred_language, locales.get_preferred_language())
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.object(startup, "is_enabled", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _dialog(self, lang="tr", theme="dark"):
        sm = SettingsManager(settings_path=str(pathlib.Path(self._tmp.name) / f"config-{lang}.json"))
        data = sm.load_settings()
        data.update(theme=theme, language=lang)
        sm.save_settings(data)
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        dialog = mw.SettingsDialog(parent, sm, ThemeManager(self.qapp), mock.Mock(), None)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_it_is_a_chrome_dialog_with_its_title(self):
        dialog = self._dialog()
        self.assertIsInstance(dialog, ChromeDialog)
        self.assertEqual(dialog.windowTitle(), locales.t("settings", "tr"))
        bar = dialog.findChildren(QWidget, "mb_title")[0]
        self.assertEqual((bar.close_btn.width(), bar.close_btn.height()), (34, 28))

    def test_pages_have_a_plain_header_and_grouped_row_cards(self):
        """Lumina 1.3 düzeni: sayfa başlığı sekmenin adı (nötr, simgesiz), ayarlar başlıklı gruplarda; her grup tek
        kart, satırlar arasında ince çizgi. Hakkında sayfası başlık yerine kimlik kartıyla açılır."""
        from src.gui.settings_rows import SettingGroup

        dialog = self._dialog()
        headers = [dialog.general_header, dialog.appearance_header, dialog.backup_header]
        if dialog.PAGE_EXPANSION is not None:
            headers.insert(1, dialog.expansion_header)
        self.assertEqual([h.text() for h in headers], [b.text() for b in dialog.nav_buttons[:len(headers)]])
        for index, header in enumerate(headers):
            self.assertEqual(header.objectName(), "section_header")
            self.assertIs(dialog.stack.widget(index).layout().itemAt(0).widget(), header)
            self.assertTrue(header.pixmap() is None or header.pixmap().isNull(), "başlıkta simge yok")
        self.assertIs(dialog.stack.widget(dialog.PAGE_ABOUT).layout().itemAt(0).widget(), dialog.hero)
        for index in range(dialog.stack.count()):
            groups = dialog.stack.widget(index).findChildren(SettingGroup)
            self.assertTrue(groups, index)
            for group in groups:
                self.assertEqual(group.card.objectName(), "setting_card")
                dividers = [w for w in group.card.findChildren(QFrame) if w.objectName() == "row_divider"]
                self.assertEqual(len(dividers), len(group.rows) - 1)
        from src.utils.theme_manager import _build_palette, _build_qss
        import re

        p = _build_palette(True, "cyan")
        rule = re.search(r"QLabel#section_header\s*\{([^}]*)\}", _build_qss(p)).group(1)
        self.assertIn("font-size: 12pt", rule)
        self.assertIn(p["text"], rule, "nötr yazı rengi (vurgu değil)")
        card = re.search(r"QFrame#setting_card\s*\{([^}]*)\}", _build_qss(p)).group(1)
        self.assertIn(f"background-color: {p['raised']};", card)
        self.assertIn("border-radius: 8px;", card)

    def test_accent_dots_are_28_px_and_the_default_one_says_so(self):
        for lang, suffix in (("tr", "(varsayılan)"), ("en", "(default)")):
            dialog = self._dialog(lang)
            self.assertEqual(list(dialog._accent_buttons), list(ORDERED_ACCENT_KEYS))
            for key, button in dialog._accent_buttons.items():
                self.assertEqual((button.width(), button.height()), (28, 28), key)
                self.assertEqual(button.toolTip().endswith(suffix), key == DEFAULT_ACCENT, (lang, key))
        self.assertEqual(self._dialog("en")._accent_buttons["orange"].toolTip(), "Amber")

    def test_update_status_line_starts_empty(self):
        dialog = self._dialog()
        self.assertEqual(dialog.update_status.text(), "", "denetim yapılmadan 'Güncel' yazılmaz")

    def test_escape_and_close_restore_the_previewed_theme(self):
        dialog = self._dialog(theme="dark")
        with mock.patch.object(dialog.theme_manager, "set_theme") as set_theme:
            dialog.reject()
        set_theme.assert_called()
        self.assertEqual(set_theme.call_args.args[0], "dark", "önizlenen tema kayıtlı ayara döner")

    def test_labels(self):
        expected = {
            "start_minimized": ("Tepside Simge Durumunda Başlat", "Start Minimized to Tray"),
            "show_notifications": ("Masaüstü Bildirimlerini Göster", "Show Desktop Notifications"),
        }
        for key, pair in expected.items():
            self.assertEqual((locales.t(key, "tr"), locales.t(key, "en")), pair, key)
        self.assertEqual(self._dialog("tr").start_min_check.text(), "Tepside Simge Durumunda Başlat")


# ---------------------------------------------------------------------------------------------------------------
# D: kesin metinler
# ---------------------------------------------------------------------------------------------------------------
class ExactTextTests(unittest.TestCase):
    def test_update_texts(self):
        expected = {
            "update_check_failed": ("Güncelleme kontrol edilemedi", "Could not check for updates"),
            "up_to_date": ("Güncel · v{}", "Up to date · v{}"),
            "update_version_heading": ("FlexiKey Sürüm {} Mevcut", "FlexiKey Version {} Available"),
            "update_now": ("Şimdi Güncelle", "Update Now"),
            "update_retry": ("Tekrar Dene", "Try Again"),
        }
        for key, pair in expected.items():
            self.assertEqual((locales.LOCALES["tr"][key], locales.LOCALES["en"][key]), pair, key)

    def test_about_secret_and_minimize(self):
        expected = {
            "about": ("Hakkında", "About"),
            "about_copyright": ("MIT Lisansı", "MIT License"),
            "secret_label": ("Gizli (Parola)", "Secret (Password)"),
            "minimize": ("Küçült", "Minimize"),
            "accent_default_tip": ("{} (varsayılan)", "{} (default)"),
        }
        for key, pair in expected.items():
            self.assertEqual((locales.LOCALES["tr"][key], locales.LOCALES["en"][key]), pair, key)

    def test_both_languages_have_the_same_keys_and_the_dead_ones_are_gone(self):
        tr, en = locales.LOCALES["tr"], locales.LOCALES["en"]
        self.assertEqual(sorted(set(tr) ^ set(en)), [])
        dead = ["accent_blue", "accent_indigo", "accent_purple", "accent_rose", "accent_emerald", "accent_cyan",
                "accent_amber", "accent_crimson", "confirm_delete", "confirm_delete_hotkey", "confirm_delete_expansion"]
        for key in dead:
            self.assertNotIn(key, tr, key)
            self.assertNotIn(key, en, key)

    def test_error_and_warning_texts_do_not_shout(self):
        for lang in ("tr", "en"):
            for key in ("updater_not_found", "select_category", "invalid_json", "notif_url_empty", "invalid_json_detail",
                        "update_version_heading", "update_check_failed"):
                self.assertNotIn("!", locales.LOCALES[lang][key], (lang, key))

    def test_sizes_have_one_decimal(self):
        self.assertEqual(helpers.format_bytes(0), "0 B")
        self.assertEqual(helpers.format_bytes(512), "512 B")
        self.assertEqual(helpers.format_bytes(1024), "1.0 KB")
        self.assertEqual(helpers.format_bytes(12_345_678), "11.8 MB")
        self.assertEqual(helpers.format_bytes(5 * 1024 ** 3), "5.0 GB")
        self.assertEqual(helpers.format_speed(2.5), "2.5 MB/s")
        self.assertEqual(helpers.format_speed(0.5), "512.0 KB/s")


# ---------------------------------------------------------------------------------------------------------------
# E: günlük biçimi ve kayıt defteri koruması
# ---------------------------------------------------------------------------------------------------------------
class LoggingAndRegistryGuardTests(unittest.TestCase):
    def test_log_format_matches_media_compressor(self):
        source = (ROOT / "src" / "utils" / "helpers.py").read_text(encoding="utf-8")
        self.assertIn('"%(asctime)s - %(levelname)s - %(message)s"', source)
        self.assertNotIn('"[%(asctime)s] [%(levelname)s] %(message)s"', source)
        record = logging.LogRecord("x", logging.INFO, __file__, 1, "merhaba", None, None)
        line = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s", "%Y-%m-%d %H:%M:%S").format(record)
        self.assertRegex(line, r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d - INFO - merhaba$")

    @unittest.skipUnless(sys.platform == "win32", "winreg yalnızca Windows'ta")
    def test_tests_cannot_write_the_real_registry(self):
        import winreg

        self.assertTrue(getattr(winreg, "_flexikey_test_guard", False))
        before = len(_registry_guard.REGISTRY_WRITE_ATTEMPTS)
        run_key = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with self.assertRaises(AssertionError):
            winreg.OpenKey(winreg.HKEY_CURRENT_USER, run_key, 0, winreg.KEY_SET_VALUE)
        with self.assertRaises(AssertionError):
            winreg.OpenKey(winreg.HKEY_CURRENT_USER, run_key, 0, winreg.KEY_ALL_ACCESS)
        with self.assertRaises(AssertionError):
            winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\FlexiKeyTestGuard")
        with self.assertRaises(AssertionError):
            winreg.SetValueEx(None, "FlexiKey", 0, winreg.REG_SZ, "x")
        with self.assertRaises(AssertionError):
            winreg.DeleteValue(None, "FlexiKey")
        self.assertEqual(len(_registry_guard.REGISTRY_WRITE_ATTEMPTS), before + 5)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion", 0, winreg.KEY_READ):
            pass   # okuma serbest (sistem teması gibi)

    @unittest.skipUnless(sys.platform == "win32", "winreg yalnızca Windows'ta")
    def test_the_startup_module_sees_the_guarded_winreg(self):
        import winreg

        self.assertIs(startup.winreg, winreg, "Açılışta Başlat aynı (korunan) modülü kullanır")
        self.assertEqual(winreg.OpenKey.__name__, "guarded_open")
        self.assertEqual(winreg.SetValueEx.__name__, "blocked")

    def test_every_test_file_loads_the_guard(self):
        shared = {"test_message_box.py", "test_update_check_ui.py"}   # dört uygulamada bayt bayt aynı: dokunulmaz
        for path in sorted((ROOT / "tests").glob("test_*.py")):
            if path.name in shared:
                continue
            text = path.read_text(encoding="utf-8")
            self.assertTrue(any(name in text for name in ("_registry_guard", "_support", "_manager_support", "_update_support")),
                            path.name)
        for helper in ("_manager_support.py", "_update_support.py"):
            text = (ROOT / "tests" / helper).read_text(encoding="utf-8")
            self.assertTrue("_support" in text or "_registry_guard" in text, helper)

    def test_default_settings(self):
        self.assertIs(DEFAULT_SETTINGS["show_notifications"], True)
        self.assertIs(DEFAULT_SETTINGS["start_minimized"], True)


if __name__ == "__main__":
    unittest.main()
