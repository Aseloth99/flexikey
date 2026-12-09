"""Bildirimler varsayılan açık: sonucu zaten ekranda görünen kısayollar (metin yazıldı, adres / dosya / program açıldı)
balon çıkarmaz, "tepside çalışıyor" balonu da bir kez gösterilir. Hatalar ve sonucu görünmeyen komutlar bildirilir.
"""

from __future__ import annotations

import re
import types
import unittest
from unittest import mock

import _support  # noqa: F401  (yol + Qt ayarları)

from src.gui import main_window as mw
from src.utils import locales
from src.utils.locales import t


def fake_window():
    return types.SimpleNamespace(
        notification_manager=mock.Mock(),
        lang="tr",
        last_activity=0.0,
        VISIBLE_RESULT_ACTIONS=mw.MainWindow.VISIBLE_RESULT_ACTIONS,
        hide=mock.Mock(),
        _clear_resize_cursor=mock.Mock(),
    )


class ActionNotificationTests(unittest.TestCase):
    def test_visible_results_make_no_balloon(self):
        w = fake_window()
        for kind in ("text", "open_url", "open_file", "run_program"):
            mw.MainWindow.on_action_executed(w, kind, "örnek")
        w.notification_manager.info.assert_not_called()
        w.notification_manager.error.assert_not_called()
        self.assertGreater(w.last_activity, 0.0, "yine de 'kullanılıyor' sayılır (otomatik güncelleme ölçütü)")

    def test_errors_and_unseen_results_are_still_reported(self):
        w = fake_window()
        mw.MainWindow.on_action_executed(w, "error", "olmadı")
        w.notification_manager.error.assert_called_once_with("olmadı")
        mw.MainWindow.on_action_executed(w, "command", "kilitle")
        w.notification_manager.info.assert_called_once_with("kilitle", title=t("notif_action_done", "tr"))

    def test_every_kind_the_manager_sends_is_known(self):
        # hotkey_manager'ın yaydığı türler: görünür sonuçlar + command + error (yeni bir tür eklenirse bu test düşünmeye zorlar)
        src = (mw.__file__.replace("gui\\main_window.py", "core\\hotkey_manager.py")
               .replace("gui/main_window.py", "core/hotkey_manager.py"))
        text = open(src, encoding="utf-8").read()
        kinds = set(re.findall(r"action_executed\.emit\(\s*'([a-z_]+)'", text))
        self.assertEqual(kinds - mw.MainWindow.VISIBLE_RESULT_ACTIONS, {"command", "error"})


class TrayHintTests(unittest.TestCase):
    def test_the_tray_hint_is_shown_once_per_run(self):
        w = fake_window()
        event = mock.Mock()
        with mock.patch("PyQt6.QtGui.QGuiApplication.instance", return_value=None):
            for _ in range(3):
                mw.MainWindow.closeEvent(w, event)
        self.assertEqual(w.hide.call_count, 3, "her kapatışta tepsiye iner")
        w.notification_manager.info.assert_called_once_with(t("running_in_tray", "tr"), title=t("notif_in_tray", "tr"))
        self.assertEqual(event.ignore.call_count, 3)


class TipTextTests(unittest.TestCase):
    def test_the_setting_tip_says_what_is_notified(self):
        self.assertIn("ekranda görünmeyen", t("show_notifications_tip", "tr"))
        self.assertIn("not visible on screen", t("show_notifications_tip", "en"))
        for table in locales.LOCALES.values():
            self.assertNotIn("Windows", table["show_notifications_tip"])


if __name__ == "__main__":
    unittest.main()
