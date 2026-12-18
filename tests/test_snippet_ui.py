"""Yeni pencereler ve ayarlar (ekransız Qt): genişletme penceresindeki seçenekler ve "Değişken Ekle", alan doldurma
penceresi, Hızlı Arama, bunları bağlayan SnippetUI, Hızlı Arama kısayolunun kaydı ve Ayarlar > Metin Genişletme.

Gerçek klavye, gerçek kısayol kaydı ve gerçek pencere değiştirme yok: kısayol tablosu ve Windows odak API'si sahte;
metnin hedef pencereye yazılması (HotkeyManager.insert_text) kaydedilir."""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import types
import unittest
from unittest import mock

import _support  # noqa: F401  (ekransız Qt, yazı tipleri, kayıt defteri koruması)
from _support import capture_logs, settle_qt

from PyQt6.QtCore import QCoreApplication, Qt
from PyQt6.QtGui import QTextCursor
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QComboBox, QDialog, QWidget

from src.core import snippets
from src.core import hotkey_manager as hm
from src.core.hotkey_manager import FillInRequest, HotkeyManager, SEARCH_HOTKEY_KEY
from src.gui import main_window as mw
from src.gui import snippet_popups as sp
from src.gui.message_box import MessageBox
from src.utils import locales, startup
from src.utils.locales import t
from src.utils.settings_manager import SettingsManager, new_expansion_record
from src.utils.theme_manager import ThemeManager
from _fakes import FakeBackend


def _settle():
    for _ in range(4):
        QCoreApplication.processEvents()


class FakeFocusApi:
    """win_focus'un kullandığı Windows API'si: ön pencere bir sayı; öne getirme her zaman başarılı. windows: ekrandaki
    sırayla üst pencereler {tutamaç: (süreç, program penceresi mi, simge durumunda mı)}."""

    def __init__(self, foreground=777, windows=None):
        self.fg = foreground
        self.raised = []
        self.windows = windows or {}

    def top_level_windows(self):
        return list(self.windows)

    def is_app_window(self, hwnd):
        return self.windows[hwnd][1]

    def pid_of(self, hwnd):
        return self.windows[hwnd][0]

    def foreground(self):
        return self.fg

    def IsWindow(self, hwnd):  # noqa: N802
        return True

    def current_thread(self):
        return 1

    def thread_of(self, hwnd):
        return 2

    def AttachThreadInput(self, a, b, on):  # noqa: N802
        return True

    def IsIconic(self, hwnd):  # noqa: N802
        return self.windows.get(hwnd, (0, True, False))[2]

    def ShowWindow(self, hwnd, cmd):  # noqa: N802
        return True

    def BringWindowToTop(self, hwnd):  # noqa: N802
        return True

    def SetForegroundWindow(self, hwnd):  # noqa: N802
        self.raised.append(hwnd)
        self.fg = hwnd
        return True


class _Qt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qapp = QApplication.instance() or QApplication([])

    def setUp(self):
        patcher, self.log_lines = capture_logs()
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(MessageBox.set_test_hook, None)
        self.addCleanup(locales.set_preferred_language, locales.get_preferred_language())
        locales.set_preferred_language("tr")

    def keep(self, widget):
        self.addCleanup(widget.deleteLater)
        self.addCleanup(widget.hide)
        return widget


# ------------------------------------------------------------------------------------------------ genişletme penceresi
class ExpansionDialogTests(_Qt):
    def dialog(self, data=None, lang="tr"):
        parent = self.keep(QWidget())
        parent.lang = lang
        return self.keep(mw.ExpansionDialog(parent, data))

    def test_new_expansion_adapts_case_by_default_and_waits_for_space(self):
        d = self.dialog()
        self.assertTrue(d.case_check.isChecked() and d.case_check.isEnabled())
        self.assertFalse(d.immediate_check.isChecked())
        d.trigger_input.setText("imza")
        d.replacement_text.setPlainText("Saygılarımla")
        data = d.get_data()
        self.assertEqual(data["case"], "adapt")
        self.assertNotIn("immediate", data)
        self.assertNotIn("dynamic", data)
        d.immediate_check.setChecked(True)
        self.assertIs(d.get_data()["immediate"], True)

    def test_case_option_only_for_lowercase_plain_text(self):
        d = self.dialog()
        d.replacement_text.setPlainText("x")
        d.trigger_input.setText("İmza")
        self.assertFalse(d.case_check.isEnabled())
        self.assertEqual(d.case_check.toolTip(), t("exp_case_adapt_off_tip", "tr"))
        self.assertNotIn("case", d.get_data())
        d.trigger_input.setText("imza")
        self.assertTrue(d.case_check.isEnabled())
        d.rich_text_exp_check.setChecked(True)
        self.assertFalse(d.case_check.isEnabled())
        self.assertNotIn("case", d.get_data())
        d.rich_text_exp_check.setChecked(False)
        d.secret_check.setChecked(True)
        self.assertFalse(d.case_check.isEnabled() or d.vars_btn.isEnabled())

    def test_old_records_open_with_the_options_off_and_new_ones_restore_them(self):
        old = self.dialog({"trigger": "imza", "replacement": "x", "enabled": True, "is_rich": False})
        self.assertFalse(old.case_check.isChecked() or old.immediate_check.isChecked())
        self.assertFalse({"case", "immediate", "dynamic"} & set(old.get_data()), "saving changes nothing")
        new = self.dialog(new_expansion_record("imza", "{{tarih}}", adapt_case=True, immediate=True))
        self.assertTrue(new.case_check.isChecked() and new.immediate_check.isChecked())
        self.assertEqual({k: new.get_data()[k] for k in ("case", "immediate", "dynamic")},
                         {"case": "adapt", "immediate": True, "dynamic": True})

    def test_variables_menu_inserts_and_selects_the_name(self):
        d = self.dialog()
        d.replacement_text.setPlainText("Sayın ")
        cursor = d.replacement_text.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        d.replacement_text.setTextCursor(cursor)
        d._fill_vars_menu()
        labels = [a.text() for a in d.vars_menu.actions() if not a.isSeparator()]
        self.assertEqual(len(labels), 8)
        self.assertTrue(labels[0].startswith(t("var_date", "tr")))
        self.assertFalse(any("..." in label for label in labels))
        field = [a for a in d.vars_menu.actions() if a.text() == t("var_field", "tr")][0]
        field.trigger()
        self.assertEqual(d.replacement_text.toPlainText(), "Sayın {{alan:Ad}}")
        self.assertEqual(d.replacement_text.textCursor().selectedText(), "Ad")
        self.assertTrue(d.get_data()["dynamic"])

    def test_preview_shows_current_values_only_when_there_are_variables(self):
        d = self.dialog()
        d.replacement_text.setPlainText("düz metin")
        self.assertTrue(d.preview_label.isHidden())
        d.replacement_text.setPlainText("Tarih: {{tarih}}\n{{alan:Ad}} {{pano}}")
        self.assertFalse(d.preview_label.isHidden())
        today = snippets.render("{{tarih}}")
        self.assertEqual(d.preview_label.text(), f"Önizleme: Tarih: {today} [Ad] [Pano]")

    def test_fill_variables_box_shows_only_with_variables_and_is_on_for_new_records(self):
        d = self.dialog()
        d.replacement_text.setPlainText("düz metin")
        self.assertTrue(d.vars_check.isHidden())
        d.replacement_text.setPlainText("Tarih: {{tarih}}")
        self.assertFalse(d.vars_check.isHidden())
        self.assertTrue(d.vars_check.isChecked())
        self.assertIs(d.get_data()["dynamic"], True)
        d.vars_check.setChecked(False)
        self.assertTrue(d.preview_label.isHidden())
        self.assertNotIn("dynamic", d.get_data())

    def test_editing_an_old_literal_braces_record_keeps_it_literal(self):
        old = self.dialog({"trigger": "tt", "replacement": "Şablon: {{tarih}}", "enabled": True, "is_rich": False})
        self.assertFalse(old.vars_check.isHidden())
        self.assertFalse(old.vars_check.isChecked())
        old.replacement_text.setPlainText("Şablon: {{tarih}} (düzenlendi)")
        self.assertNotIn("dynamic", old.get_data(), "editing must not turn the braces into variables")
        old._fill_vars_menu()
        old.vars_menu.actions()[0].trigger()                 # menüden değişken eklemek doldurmayı açar
        self.assertIs(old.get_data()["dynamic"], True)
        dynamic = self.dialog(new_expansion_record("tt", "{{tarih}}"))
        self.assertTrue(dynamic.vars_check.isChecked())
        plain = self.dialog({"trigger": "pp", "replacement": "düz", "enabled": True, "is_rich": False})
        plain.replacement_text.setPlainText("{{saat}}")
        self.assertTrue(plain.vars_check.isChecked(), "a variable added to an old plain record is filled in")

    def test_trigger_hint_follows_the_space_option(self):
        d = self.dialog()
        self.assertEqual(d.trigger_hint.text(), t("hint_trigger", "tr"))
        d.immediate_check.setChecked(True)
        self.assertEqual(d.trigger_hint.text(), t("hint_trigger_immediate", "tr"))
        d.immediate_check.setChecked(False)
        self.assertEqual(d.trigger_hint.text(), t("hint_trigger", "tr"))

    def test_english_variable_names(self):
        d = self.dialog(lang="en")
        d._fill_vars_menu()
        tokens = [token for _label, token, _sel in filter(None, d._variable_choices())]
        self.assertEqual(tokens[0], "{{date}}")
        self.assertIn("{{field:Name}}", tokens)
        self.assertEqual(d.case_check.text(), "Match Typed Capitalization")


# ------------------------------------------------------------------------------------------------ alan doldurma
def _request(text="Sayın {{alan:Ünvan=Bay|Bayan}} {{alan:Ad=Ayşe}}", rich=False, **kw):
    return FillInRequest(trigger=kw.pop("trigger", "mektup"), replacement=text, is_rich=rich,
                         fields=snippets.fields_of(text), **kw)


class FillInDialogTests(_Qt):
    def test_fields_defaults_and_choices(self):
        d = self.keep(sp.FillInDialog(_request(), "tr"))
        self.assertEqual(list(d.editors), ["unvan", "ad"])
        self.assertIsInstance(d.editors["unvan"], QComboBox)
        self.assertEqual([d.editors["unvan"].itemText(i) for i in range(2)], ["Bay", "Bayan"])
        self.assertEqual(d.editors["ad"].text(), "Ayşe")
        d.editors["unvan"].setCurrentIndex(1)
        d.editors["ad"].setText("Ali")
        self.assertEqual(d.values(), {"unvan": "Bayan", "ad": "Ali"})
        self.assertEqual(d.heading.text(), "“mektup” genişletiliyor")

    def test_enter_inserts(self):
        d = self.keep(sp.FillInDialog(_request("{{alan:Ad}}"), "tr"))
        results = []
        d.finished.connect(results.append)
        d._prepare_geometry()
        d.show()
        _settle()
        QTest.keyClick(d.editors["ad"], Qt.Key.Key_Return)
        _settle()
        self.assertEqual(results, [QDialog.DialogCode.Accepted])

    def test_rich_labels_are_shown_unescaped(self):
        d = self.keep(sp.FillInDialog(_request("<p>{{alan:A &amp; B}}</p>", rich=True), "tr"))
        self.assertIn("A & B", [label.text() for label in d.findChildren(mw.QLabel)])


# ------------------------------------------------------------------------------------------------ Hızlı Arama
RECORDS = [
    new_expansion_record("imza", "Saygılarımla\nAyşe"),
    new_expansion_record("/adres", "Kızılay, Ankara"),
    new_expansion_record("pw", "parola-123", is_secret=True),
    {"trigger": "kilitli", "replacement": "", "enabled": True, "is_rich": False, "is_secret": True,
     "secret_blob": "x"},
    new_expansion_record("rz", "<b>Kalın</b> metin", is_rich=True),
    dict(new_expansion_record("kapali", "Kapalı ama aranır"), enabled=False),
    "bozuk",
]


def _plain(html):
    import re
    return re.sub(r"<[^>]+>", "", html)


class SearchLogicTests(_Qt):
    def test_entries(self):
        entries = sp.build_entries(RECORDS, _plain)
        self.assertEqual([e.trigger for e in entries], ["imza", "/adres", "pw", "rz", "kapali"])
        secret = entries[2]
        self.assertEqual((secret.shown_text, secret.plain), (sp.SECRET_MASK, ""))
        self.assertEqual(entries[3].plain, "Kalın metin")
        self.assertFalse(entries[4].enabled)

    def test_variable_texts_show_a_preview_and_are_found_by_it(self):
        records = [new_expansion_record("bugun", "Tarih: {{tarih:d MMMM yyyy}}"),
                   new_expansion_record("lit", "{{tarih}}", dynamic=False)]
        entries = sp.build_entries(records, _plain, "tr")
        today = snippets.render("{{tarih:d MMMM yyyy}}")
        self.assertEqual(entries[0].shown_text, f"Tarih: {today}")
        self.assertEqual(entries[1].shown_text, "{{tarih}}", "literal braces are shown as they are")
        month = today.split()[1]
        self.assertEqual([e.trigger for e in sp.rank_entries(entries, month)], ["bugun"])
        self.assertEqual([e.trigger for e in sp.rank_entries(entries, "tarih")], ["bugun", "lit"])

    def test_ranking_is_turkish_aware_and_never_searches_secret_text(self):
        entries = sp.build_entries(RECORDS, _plain)
        rank = lambda q: [e.trigger for e in sp.rank_entries(entries, q)]   # noqa: E731
        self.assertEqual(rank("İMZA"), ["imza"])
        self.assertEqual(rank("sayg"), ["imza"])
        self.assertEqual(rank("ANKARA"), ["/adres"])
        self.assertEqual(rank("parola"), [], "secret values are not searched")
        self.assertEqual(rank("pw"), ["pw"])
        self.assertEqual(rank("kalin metin"), ["rz"])
        self.assertEqual(rank(""), ["imza", "/adres", "pw", "rz", "kapali"])
        # kısaltmanın başı > içi > metin
        ordered = sp.rank_entries(sp.build_entries([
            new_expansion_record("xab", "1"), new_expansion_record("q", "ab metin"), new_expansion_record("abc", "2"),
        ], _plain), "ab")
        self.assertEqual([e.trigger for e in ordered], ["abc", "xab", "q"])


class QuickSearchPopupTests(_Qt):
    def popup(self, records=RECORDS):
        popup = self.keep(sp.QuickSearchPopup(sp.build_entries(records, _plain), "tr"))
        popup._prepare_geometry()
        popup.show()
        _settle()
        return popup

    def test_typing_filters_and_keys_choose(self):
        popup = self.popup()
        self.assertEqual(len(popup.visible_entries()), 5)
        QTest.keyClicks(popup.search, "a")
        before = [e.trigger for e in popup.visible_entries()]
        self.assertIn("/adres", before)
        QTest.keyClick(popup.search, Qt.Key.Key_Down)
        QTest.keyClick(popup.search, Qt.Key.Key_Return)
        self.assertEqual(popup.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(popup.chosen.trigger, before[1])

    def test_no_match_and_no_items(self):
        popup = self.popup()
        QTest.keyClicks(popup.search, "zzzz")
        self.assertTrue(popup.list.isHidden())
        self.assertEqual(popup.empty_label.text(), t("search_no_match", "tr"))
        QTest.keyClick(popup.search, Qt.Key.Key_Return)
        self.assertIsNone(popup.chosen)
        empty = self.popup([])
        self.assertEqual(empty.empty_label.text(), t("search_no_items", "tr"))

    def test_double_click_picks(self):
        popup = self.popup()
        popup.list.itemActivated.emit(popup.list.item(1))
        self.assertEqual(popup.chosen.trigger, "/adres")

    def test_losing_focus_closes_it_like_a_launcher(self):
        from PyQt6.QtCore import QEvent
        popup = self.popup()
        with mock.patch.object(popup, "isActiveWindow", return_value=False):
            QApplication.sendEvent(popup, QEvent(QEvent.Type.WindowDeactivate))
            _settle()
        self.assertFalse(popup.isVisible())
        self.assertEqual(popup.result(), QDialog.DialogCode.Rejected)
        self.assertIsNone(popup.chosen)


# ------------------------------------------------------------------------------------------------ SnippetUI
class SnippetUITests(_Qt):
    def setUp(self):
        super().setUp()
        settle_qt()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings = SettingsManager(settings_path=str(pathlib.Path(self.tmp.name) / "config.json"))
        data = self.settings.load_settings()
        data["expansions"] = [new_expansion_record("imza", "Saygılarımla {{imleç}}!"),
                              new_expansion_record("mektup", "Sayın {{alan:Ad}}")]
        self.settings.save_settings(data)
        self.manager = HotkeyManager(backend=FakeBackend())
        self.inserted = []
        self.flags = []

        def insert_text(target, text, left=0, rich=False, on_done=None, paste=False, quiet=False):
            self.inserted.append((target, text, left, rich))
            self.flags.append((paste, quiet))
        self.manager.insert_text = insert_text
        self.focus = FakeFocusApi(777)
        self.ui = sp.SnippetUI(self.manager, self.settings, lambda: "tr", focus_api=self.focus)
        self.addCleanup(self.ui.deleteLater)

    def test_search_inserts_into_the_window_that_was_in_front(self):
        self.ui.show_search()
        popup = self.ui.search_popup
        self.addCleanup(popup.deleteLater)
        self.assertTrue(self.manager.worker.popup_active)
        self.assertIn(int(popup.winId()), self.focus.raised)
        QTest.keyClicks(popup.search, "imza")
        QTest.keyClick(popup.search, Qt.Key.Key_Return)
        _settle()
        self.assertIsNone(self.ui.search_popup)
        self.assertFalse(self.manager.worker.popup_active)
        self.assertEqual(self.inserted, [(777, "Saygılarımla !", 1, False)])

    def test_search_then_fields(self):
        self.ui.show_search()
        QTest.keyClicks(self.ui.search_popup.search, "mektup")
        QTest.keyClick(self.ui.search_popup.search, Qt.Key.Key_Return)
        _settle()
        dialog = self.ui.fill_dialog
        self.assertIsNotNone(dialog)
        self.assertTrue(self.manager.worker.popup_active)
        dialog.editors["ad"].setText("Ali Bey")
        dialog.accept()
        _settle()
        self.assertEqual(self.inserted, [(777, "Sayın Ali Bey", 0, False)])
        self.assertFalse(self.manager.worker.popup_active)

    def test_cancelled_search_inserts_nothing(self):
        self.ui.show_search()
        self.ui.search_popup.reject()
        _settle()
        self.assertEqual(self.inserted, [])

    def test_expansion_fill_in_cancel_retypes_the_abbreviation(self):
        request = _request("{{alan:Ad}}", target=55, restore="Mektup ", typed="Mektup")
        self.manager.fill_in_requested.emit(request)
        _settle()
        dialog = self.ui.fill_dialog
        self.assertIsNotNone(dialog)
        dialog.reject()
        _settle()
        self.assertEqual(self.inserted, [(55, "Mektup ", 0, False)])
        self.assertEqual(self.flags, [(False, True)], "giving the abbreviation back never warns")

    def test_expansion_fill_in_uses_the_typed_case(self):
        request = _request("{{alan:Ad}} geldi", target=55, restore="MEKTUP ", typed="MEKTUP",
                           form=snippets.CaseForm("upper", True))
        self.ui.on_fill_in_requested(request)
        self.ui.fill_dialog.editors["ad"].setText("ali")
        self.ui.fill_dialog.accept()
        _settle()
        self.assertEqual(self.inserted, [(55, "ALİ GELDİ", 0, False)])

    def test_a_second_request_while_a_window_is_open_gives_the_abbreviation_back(self):
        self.ui.on_fill_in_requested(_request(target=1, restore="a "))
        self.ui.on_fill_in_requested(_request(target=2, restore="b "))
        self.assertEqual(self.inserted, [(2, "b ", 0, False)])
        self.ui.show_search()
        self.assertIsNone(self.ui.search_popup, "no search while a form is open")
        self.ui.fill_dialog.reject()
        _settle()

    def test_the_manager_knows_a_form_can_be_shown(self):
        self.assertTrue(self.manager.worker.fill_in_supported)

    def test_tray_search_types_into_the_last_used_program(self):
        own = os.getpid()
        self.focus.windows = {10: (own, True, False), 11: (50, False, False), 12: (60, True, True),
                              13: (70, True, False), 14: (80, True, False)}
        self.manager.request_tray_search()
        popup = self.ui.search_popup
        self.assertIsNotNone(popup)
        QTest.keyClicks(popup.search, "imza")
        QTest.keyClick(popup.search, Qt.Key.Key_Return)
        _settle()
        self.assertEqual(self.inserted, [(13, "Saygılarımla !", 1, False)])

    def test_clipboard_lines_from_search_are_pasted(self):
        data = self.settings.load_settings()
        data["expansions"].append(new_expansion_record("pp", "{{pano}}"))
        self.settings.save_settings(data)
        self.manager.worker.clipboard = mock.Mock()
        self.manager.worker.clipboard.read_text.return_value = "a\nb"
        self.ui.show_search()
        QTest.keyClicks(self.ui.search_popup.search, "pp")
        QTest.keyClick(self.ui.search_popup.search, Qt.Key.Key_Return)
        _settle()
        self.assertEqual((self.inserted, self.flags), ([(777, "a\nb", 0, False)], [(True, False)]))


# ------------------------------------------------------------------------------------------------ kısayol kaydı
class FakeTable:
    def __init__(self, hwnd=9, taken=()):
        self.hwnd = hwnd
        self.taken = set(taken)
        self.ids = {}
        self.next = 1

    def set_hwnd(self, hwnd):
        self.hwnd = hwnd

    def register(self, shortcut, mods, vk):
        if not self.hwnd or (mods, vk) in self.taken:
            return None
        self.ids[shortcut] = self.next
        self.next += 1
        return self.ids[shortcut]

    def unregister(self, shortcut):
        self.ids.pop(shortcut, None)

    def has(self, shortcut):
        return shortcut in self.ids

    def shortcut_for_id(self, hotkey_id):
        return next((s for s, i in self.ids.items() if i == hotkey_id), None)

    def clear(self):
        self.ids.clear()


class SearchHotkeyTests(_Qt):
    def manager(self, **table):
        manager = HotkeyManager(backend=FakeBackend(), platform="win32")
        manager._win_hotkeys = FakeTable(**table)
        return manager

    def test_registered_and_pressed(self):
        manager = self.manager()
        self.assertEqual(manager.set_search_hotkey("ctrl+alt+space"), hm.SEARCH_OK)
        pressed = []
        manager.search_requested.connect(lambda: pressed.append(True))
        manager._on_os_hotkey(manager._win_hotkeys.ids[SEARCH_HOTKEY_KEY])
        self.assertEqual(pressed, [True])
        self.assertEqual(manager.set_search_hotkey(""), hm.SEARCH_OFF)
        self.assertFalse(manager._win_hotkeys.has(SEARCH_HOTKEY_KEY))

    def test_states(self):
        from src.core.win_hotkey import parse_win_hotkey
        taken = parse_win_hotkey("ctrl+alt+space")
        self.assertEqual(self.manager(taken=[taken]).set_search_hotkey("ctrl+alt+space"), hm.SEARCH_TAKEN)
        self.assertEqual(self.manager().set_search_hotkey("space"), hm.SEARCH_INVALID)
        manager = self.manager(hwnd=0)
        self.assertEqual(manager.set_search_hotkey("ctrl+alt+space"), hm.SEARCH_UNAVAILABLE)
        window = mock.Mock()
        window.winId.return_value = 31
        with mock.patch.object(hm.QApplication, "instance", return_value=None):
            manager.attach_window(window)
        self.assertEqual(manager.search_state, hm.SEARCH_OK, "retried once the window exists")
        other = HotkeyManager(backend=FakeBackend(), platform="linux")
        self.assertEqual(other.set_search_hotkey("ctrl+alt+space"), hm.SEARCH_UNAVAILABLE)

    def test_altgr_space_types_a_space_instead_of_opening_search(self):
        manager = self.manager()
        down = set()
        manager.backend.key_down = lambda vk: vk in down
        manager.set_search_hotkey("ctrl+alt+space")
        pressed, jobs = [], []
        manager.search_requested.connect(lambda: pressed.append(True))
        hotkey_id = manager._win_hotkeys.ids[SEARCH_HOTKEY_KEY]
        with mock.patch.object(hm.INPUT_INJECTOR, "submit", lambda job, on_error=None: jobs.append(job)):
            down.update({0x11, 0x12, 0xA2, 0xA5})              # AltGr (Türkçe Q)
            manager._on_os_hotkey(hotkey_id)
            self.assertEqual((pressed, len(jobs)), ([], 1))
            jobs[0]()
            manager.backend.write.assert_called_once_with(" ")
            down.clear()
            down.update({0x11, 0x12, 0xA2, 0xA4})              # sol Ctrl + sol Alt: kısayol
            manager._on_os_hotkey(hotkey_id)
            down.clear()
            down.update({0x12, 0xA5, 0x11, 0xA3})              # sağ Alt + sağ Ctrl: kısayol
            manager._on_os_hotkey(hotkey_id)
        self.assertEqual((pressed, len(jobs)), ([True, True], 1))
        manager.set_search_hotkey("ctrl+shift+space")          # Ctrl+Alt'sız kısayol AltGr'den etkilenmez
        down.clear()
        down.update({0x11, 0x12, 0xA2, 0xA5})
        manager._on_os_hotkey(manager._win_hotkeys.ids[SEARCH_HOTKEY_KEY])
        self.assertEqual(pressed, [True, True, True])

    def test_users_own_shortcut_wins_and_search_comes_back_after_it_goes(self):
        manager = self.manager()
        manager.set_search_hotkey("ctrl+alt+space")
        manager.add_hotkey("Ctrl+Alt+Space", "text", "benim")
        self.assertEqual(manager.search_state, hm.SEARCH_OWN_CONFLICT)
        self.assertFalse(manager._win_hotkeys.has(SEARCH_HOTKEY_KEY))
        self.assertTrue(manager._win_hotkeys.has("Ctrl+Alt+Space"))
        manager.remove_hotkey("Ctrl+Alt+Space")
        self.assertEqual(manager.search_state, hm.SEARCH_OK)
        self.assertTrue(manager._win_hotkeys.has(SEARCH_HOTKEY_KEY))
        manager.add_hotkey("ctrl+alt+j", "text", "x")                    # farklı tuşlar: dokunulmaz
        self.assertEqual(manager.search_state, hm.SEARCH_OK)


class InsertTargetTests(_Qt):
    """Metnin yazılacağı pencere kapanmışsa ya da öne gelmiyorsa yazılmaz ve kullanıcıya söylenir."""

    def run_insert(self, *, alive=True, front=True, **kwargs):
        manager = HotkeyManager(backend=FakeBackend(), platform="win32")
        manager.set_language("tr")
        said = []
        manager.action_executed.connect(lambda kind, text: said.append((kind, text)))
        delivered = []
        manager.worker.deliver = lambda *args: delivered.append(args)
        with mock.patch.object(hm.INPUT_INJECTOR, "submit", lambda job, on_error=None: job()), \
                mock.patch.object(hm.win_focus, "is_window", return_value=alive), \
                mock.patch.object(hm.win_focus, "bring_to_front", return_value=front), \
                mock.patch.object(hm.win_focus, "wait_foreground", return_value=front), \
                mock.patch.object(hm.time, "sleep"):
            manager.insert_text(55, "metin", **kwargs)
        return said, delivered

    def test_closed_or_unreachable_window_is_reported(self):
        self.assertEqual(self.run_insert(alive=False), ([("error", t("insert_target_closed", "tr"))], []))
        self.assertEqual(self.run_insert(front=False), ([("error", t("insert_target_unreachable", "tr"))], []))
        self.assertEqual(self.run_insert(alive=False, quiet=True), ([], []))

    def test_a_reachable_window_gets_the_text(self):
        self.assertEqual(self.run_insert(paste=True), ([], [("metin", 0, False, True)]))


class TrayQuickSearchTests(_Qt):
    @unittest.skipUnless(sys.platform == "win32", "Hızlı Arama yalnızca Windows'ta")
    def test_quick_actions_menu_opens_quick_search(self):
        from src.gui.tray_manager import TrayManager

        class Window(QWidget):
            settings_manager = types.SimpleNamespace(load_settings=lambda: {"language": "tr", "theme": "system"})

            def show_settings(self):
                pass

            def show_pending_update(self):
                pass

            def close_app(self):
                pass

        window = self.keep(Window())
        manager = mock.Mock()
        tray = TrayManager(window, mock.Mock(), manager)
        self.addCleanup(tray.tray_icon.hide)
        labels = [a.text() for a in tray.quick_menu.actions() if not a.isSeparator()]
        self.assertEqual(labels[0], "Hızlı Arama")
        self.assertNotIn("Hızlı Arama", [a.text() for a in tray.menu.actions()], "the shared tray skeleton is kept")
        tray.search_action.trigger()
        manager.request_tray_search.assert_called_once_with()
        tray.retranslate("en")
        self.assertEqual(tray.search_action.text(), "Quick Search")


# ------------------------------------------------------------------------------------------------ Ayarlar
@unittest.skipUnless(sys.platform == "win32", "Metin Genişletme sayfası yalnızca Windows'ta")
class SettingsPageTests(_Qt):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(startup, "is_enabled", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def dialog(self, manager=None, **values):
        sm = SettingsManager(settings_path=str(pathlib.Path(self.tmp.name) / "config.json"))
        data = sm.load_settings()
        data.update(language="tr", theme="dark", **values)
        sm.save_settings(data)
        parent = self.keep(QWidget())
        parent.hotkey_manager = manager
        tm = ThemeManager(self.qapp)
        tm.set_theme("dark")
        return self.keep(mw.SettingsDialog(parent, sm, tm, mock.Mock(), None)), sm

    def test_loads_and_saves_the_new_settings(self):
        dialog, sm = self.dialog(excluded_apps=["code.exe"], search_hotkey="ctrl+shift+space")
        self.assertTrue(dialog.search_check.isChecked())
        self.assertEqual(dialog.search_key_edit.get_shortcut(), "ctrl+shift+space")
        self.assertEqual(dialog.excluded_apps(), ["code.exe"])
        self.assertFalse(dialog.excluded_remove_btn.isEnabled())
        dialog.add_excluded(r"C:\Oyunlar\Oyun.EXE")
        dialog.add_excluded("code.exe")
        self.assertEqual(dialog.excluded_apps(), ["code.exe", "oyun.exe"])
        dialog.excluded_list.setCurrentRow(0)
        dialog.excluded_remove_btn.click()
        dialog.search_check.setChecked(False)
        self.assertFalse(dialog.search_key_edit.isEnabled())
        with mock.patch.object(startup, "set_enabled"):
            dialog.save_and_close()
        saved = sm.load_settings()
        self.assertEqual((saved["excluded_apps"], saved["search_hotkey"]), (["oyun.exe"], ""))

    def test_the_shortcut_is_off_by_default_and_turning_it_on_suggests_one(self):
        dialog, sm = self.dialog()
        self.assertFalse(dialog.search_check.isChecked())
        self.assertEqual(dialog.search_key_edit.get_shortcut(), "")
        dialog.search_check.click()
        self.assertEqual(dialog.search_key_edit.get_shortcut(), "ctrl+shift+space")
        self.assertTrue(dialog.search_key_edit.isEnabled())
        with mock.patch.object(startup, "set_enabled"):
            dialog.save_and_close()
        self.assertEqual(sm.load_settings()["search_hotkey"], "ctrl+shift+space")

    def test_a_shortcut_without_a_modifier_or_without_keys_is_refused(self):
        dialog, sm = self.dialog()
        shown = []
        MessageBox.set_test_hook(lambda box: shown.append(box.text()))
        dialog.search_check.setChecked(True)
        dialog.search_key_edit.set_shortcut("k")
        with mock.patch.object(startup, "set_enabled"):
            dialog.save_and_close()
            dialog.search_key_edit.set_shortcut("")
            dialog.save_and_close()
        self.assertEqual(shown, [t("quick_search_invalid", "tr"), t("quick_search_need_key", "tr")])
        self.assertEqual(dialog.stack.currentIndex(), dialog.PAGE_EXPANSION)
        self.assertNotEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(sm.load_settings()["search_hotkey"], "")

    def test_a_taken_shortcut_is_explained_and_ctrl_alt_is_warned_about(self):
        manager = types.SimpleNamespace(search_state=hm.SEARCH_TAKEN, search_shortcut="ctrl+shift+space")
        dialog, _ = self.dialog(manager, search_hotkey="ctrl+shift+space")
        self.assertEqual(dialog.search_key_row.lbl_desc.text(), t("quick_search_taken", "tr"))
        dialog.search_key_edit.set_shortcut("ctrl+shift+k")
        self.assertEqual(dialog.search_key_row.lbl_desc.text(), t("quick_search_key_desc", "tr"))
        dialog.search_key_edit.set_shortcut("ctrl+alt+space")
        self.assertEqual(dialog.search_key_row.lbl_desc.text(), t("quick_search_altgr", "tr"))
        dialog.search_check.setChecked(False)
        self.assertEqual(dialog.search_key_row.lbl_desc.text(), t("quick_search_key_desc", "tr"))

    def test_add_menu_lists_open_programs_and_browse(self):
        dialog, _ = self.dialog(excluded_apps=["code.exe"])
        with mock.patch.object(mw.win_focus, "open_programs",
                               return_value=[("code.exe", "VS Code"), ("winword.exe", "Belge1 - Word")]):
            dialog._fill_excluded_menu()
        labels = [a.text() for a in dialog.excluded_menu.actions() if not a.isSeparator()]
        self.assertEqual(labels, ["winword.exe  ·  Belge1 - Word", t("excluded_browse", "tr")])
        dialog.excluded_menu.actions()[0].trigger()
        self.assertEqual(dialog.excluded_apps(), ["code.exe", "winword.exe"])
        with mock.patch.object(mw.win_focus, "open_programs", return_value=[]):
            dialog._fill_excluded_menu()
        first = dialog.excluded_menu.actions()[0]
        self.assertEqual((first.text(), first.isEnabled()), (t("excluded_none_open", "tr"), False))


class ApplySettingsTests(_Qt):
    def test_main_window_passes_the_new_settings_to_the_manager(self):
        manager = HotkeyManager(backend=FakeBackend(), platform="win32")
        manager._win_hotkeys = FakeTable()
        window = types.SimpleNamespace(hotkey_manager=manager, settings_manager=mock.Mock())
        mw.MainWindow._apply_remote_expand_setting(
            window, {"excluded_apps": ["Code.exe"], "search_hotkey": "ctrl+shift+space"})
        self.assertEqual(manager.worker.excluded_apps, frozenset({"code.exe"}))
        self.assertEqual((manager.search_shortcut, manager.search_state), ("ctrl+shift+space", hm.SEARCH_OK))
        mw.MainWindow._apply_remote_expand_setting(window, {"excluded_apps": "bozuk", "search_hotkey": "q"})
        self.assertEqual(manager.worker.excluded_apps, frozenset())
        self.assertEqual((manager.search_shortcut, manager.search_state), ("", hm.SEARCH_OFF),
                         "a broken value falls back to the default: off")


if __name__ == "__main__":
    unittest.main()
