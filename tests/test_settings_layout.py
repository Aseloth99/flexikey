"""Ayarlar penceresi, Lumina 1.3 düzeni: her sayfaya kenar çubuğundan ulaşılır, eski ayarların hepsi yerinde ve
kaydediliyor, her ayar satırının kısa açıklaması var, sarılan açıklamalar kırpılmıyor (pencere en uzun sayfaya göre)."""

from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest
from unittest import mock

import _support  # noqa: F401  (offscreen Qt, proje kökü sys.path'te, kayıt defteri koruması)

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QApplication, QLabel, QWidget

from src.gui import main_window as mw
from src.gui import message_box
from src.gui.settings_rows import CheckRow, SettingGroup, SettingRow
from src.utils import locales, startup
from src.utils.settings_manager import SettingsManager
from src.utils.theme_manager import ThemeManager


def _settle():
    for _ in range(4):
        QCoreApplication.processEvents()


class SettingsLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qapp = QApplication.instance() or QApplication([])

    def setUp(self):
        self.addCleanup(message_box.reset_configuration)
        self.addCleanup(locales.set_preferred_language, locales.get_preferred_language())
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.object(startup, "is_enabled", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _dialog(self, lang="tr", theme="dark", **values):
        sm = SettingsManager(settings_path=str(pathlib.Path(self._tmp.name) / f"config-{lang}-{theme}.json"))
        data = sm.load_settings()
        data.update(theme=theme, language=lang, **values)
        sm.save_settings(data)
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        tm = ThemeManager(self.qapp)
        tm.set_theme(theme)
        dialog = mw.SettingsDialog(parent, sm, tm, mock.Mock(), None)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.hide)
        return dialog, sm

    def test_every_page_is_reachable_from_the_sidebar(self):
        dialog, _ = self._dialog()
        dialog._prepare_geometry()
        dialog.show()
        _settle()
        self.assertEqual(len(dialog.nav_buttons), dialog.stack.count())
        for index in reversed(range(dialog.stack.count())):  # sondan başa: ilk sayfa zaten açık
            dialog.nav_buttons[index].click()
            _settle()
            self.assertEqual(dialog.stack.currentIndex(), index)
            self.assertTrue(dialog.stack.widget(index).isVisible(), index)
            self.assertEqual([b.isChecked() for b in dialog.nav_buttons],
                             [i == index for i in range(dialog.stack.count())])
        self.assertEqual(dialog.stack.currentIndex(), 0)

    def test_every_setting_is_on_its_page(self):
        dialog, _ = self._dialog()
        general = [dialog.lang_combo, dialog.start_at_login_check, dialog.start_min_check, dialog.show_notif_check]
        pages = {
            dialog.PAGE_GENERAL: general,
            dialog.PAGE_APPEARANCE: [dialog.theme_combo, dialog.accent_name_label, *dialog._accent_buttons.values()],
            dialog.PAGE_BACKUP: [dialog.export_btn, dialog.import_btn],
            dialog.PAGE_ABOUT: [dialog.auto_update_check, dialog.auto_update_install, dialog.check_update_btn,
                                dialog.update_status, dialog.update_open_btn, dialog.hero, dialog.link_site],
        }
        if sys.platform == "win32":     # uzak masaüstü kutusu Genel'den "Metin Genişletme" sayfasına taşındı
            pages[dialog.PAGE_EXPANSION] = [dialog.search_check, dialog.search_key_edit, dialog.remote_expand_check,
                                            dialog.excluded_list, dialog.excluded_add_btn, dialog.excluded_remove_btn]
        else:
            self.assertIsNone(dialog.PAGE_EXPANSION)
            self.assertIsNone(dialog.remote_expand_check)
        for index, widgets in pages.items():
            for widget in widgets:
                self.assertTrue(dialog.stack.widget(index).isAncestorOf(widget), (index, widget))
        self.assertEqual(len(dialog._accent_buttons), 10)

    def test_every_setting_still_saves_to_its_old_key(self):
        dialog, sm = self._dialog(accent="cyan", start_minimized=False, show_notifications=True,
                                  expand_in_remote_windows=False, auto_update_check=True, auto_update_install=True)
        dialog.theme_combo.setCurrentIndex(2)
        dialog._accent_buttons["rose"].click()
        dialog.lang_combo.setCurrentIndex(dialog.lang_combo.findData("en"))
        dialog.start_min_check.setChecked(True)
        dialog.start_at_login_check.setChecked(True)
        dialog.show_notif_check.setChecked(False)
        if dialog.remote_expand_check is not None:
            dialog.remote_expand_check.setChecked(True)
        dialog.auto_update_install.setChecked(False)
        dialog.auto_update_check.setChecked(False)
        with mock.patch.object(startup, "set_enabled") as set_enabled:
            dialog.save_and_close()
        set_enabled.assert_called_once_with(True, True)
        dialog.notification_manager.set_enabled.assert_called_with(False)
        saved = sm.load_settings()
        expected = {"theme": "light", "accent": "rose", "language": "en", "start_minimized": True,
                    "show_notifications": False, "auto_update_check": False, "auto_update_install": False}
        if dialog.remote_expand_check is not None:
            expected["expand_in_remote_windows"] = True
        self.assertEqual({key: saved[key] for key in expected}, expected)

    def test_backup_buttons_still_call_the_main_window(self):
        dialog, _ = self._dialog()
        dialog.parent_window = mock.Mock()
        dialog.export_btn.click()
        dialog.parent_window.export_settings.assert_called_once()
        with mock.patch.object(dialog, "load_settings") as reload:
            dialog.import_btn.click()
        dialog.parent_window.import_settings.assert_called_once()
        reload.assert_called_once()

    def test_every_row_has_a_short_description_and_an_icon(self):
        for lang in ("tr", "en"):
            dialog, _ = self._dialog(lang)
            rows = [row for group in dialog.findChildren(SettingGroup) for row in group.rows]
            self.assertGreaterEqual(len(rows), 8)
            for row in rows:
                if isinstance(row, CheckRow):
                    if row.checkbox is dialog.auto_update_check:
                        continue  # iki güncelleme kutusunun ortak açıklaması "Otomatik Kur" satırında
                    self.assertTrue(row.lbl_desc and row.lbl_desc.text().strip(), (lang, row.checkbox.text()))
                elif isinstance(row, SettingRow):
                    self.assertTrue(row.lbl_desc and row.lbl_desc.text().strip(), (lang, row.lbl_title.text()))
                    pixmap = row.icon_label.pixmap()
                    self.assertFalse(pixmap is None or pixmap.isNull(), (lang, row.lbl_title.text()))

    def test_wrapped_descriptions_are_not_clipped_on_any_page(self):
        for lang in ("tr", "en"):
            for theme in ("dark", "light"):
                dialog, _ = self._dialog(lang, theme)
                dialog._prepare_geometry()
                dialog.show()
                for index in range(dialog.stack.count()):
                    dialog._switch_tab(index)
                    _settle()
                    for label in dialog.stack.widget(index).findChildren(QLabel):
                        if label.isVisible() and label.wordWrap() and label.text():
                            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()),
                                                    (lang, theme, index, label.text()))
                dialog.hide()


if __name__ == "__main__":
    unittest.main()
