"""Uzak masaüstü penceresi öndeyken kısaltmalar genişletilmez (src/core/win_input.py, hotkey_manager.py).

Sorun: kullanıcı başka bir bilgisayardan (o bilgisayarda da FlexiKey açık) bu bilgisayara Uzak Masaüstü ile bağlıyken
"mail3" + boşluk yazdı. İki FlexiKey birden geri silip e-postayı yazdı; iki yazım RDP üzerinden araya girdi ve harfler
karıştı ("Geçersiz e-posta adresi"). Çözüm: öndeki pencere bir uzak masaüstü istemcisiyse (mstsc, Windows App, AnyDesk,
RustDesk...) burada genişletilmez; karşıdaki FlexiKey genişletir. Ayarla (karşıda FlexiKey yoksa) yeniden açılır.
Sahte Windows çağrılarıyla; gerçek tuş gönderilmez, gerçek kanca kurulmaz.
"""

from __future__ import annotations

import pathlib
import sys
import tempfile
import types
import unittest
from unittest import mock

import _support
from _support import capture_logs
from _fakes import FakeBackend

from src.core import hotkey_manager, win_input
from src.core.hotkey_manager import HotkeyManager, HotkeyWorker
from src.core.input_backend import WindowsKeyboardBackend
from src.utils.settings_manager import DEFAULT_SETTINGS, prepare_import


class FakeApi:
    def __init__(self, path='', error=None):
        self.path, self.error = path, error

    def foreground_path(self):
        if self.error:
            raise self.error
        return self.path


class ClientDetectionTests(unittest.TestCase):
    def test_remote_desktop_clients_are_recognised(self):
        cases = {
            r'C:\Windows\System32\mstsc.exe': 'mstsc.exe',
            r'C:\WINDOWS\system32\MSTSC.EXE': 'mstsc.exe',
            r'C:\Program Files\Remote Desktop\msrdc.exe': 'msrdc.exe',
            r'C:\Program Files\RustDesk\rustdesk.exe': 'rustdesk.exe',
            r'C:\Program Files (x86)\AnyDesk\AnyDesk.exe': 'anydesk.exe',
            'C:/Program Files/TeamViewer/TeamViewer.exe': 'teamviewer.exe',
            r'C:\Windows\System32\vmconnect.exe': 'vmconnect.exe',
        }
        for path, name in cases.items():
            self.assertEqual(win_input.remote_desktop_client(path), name, path)

    def test_local_programs_and_wslg_windows_are_not_remote(self):
        for path in (r'C:\Program Files\Google\Chrome\Application\chrome.exe', r'C:\Windows\notepad.exe',
                     r'C:\Program Files\WSL\msrdc.exe',          # WSLg: yerel Linux uygulaması penceresi
                     r'C:\Program Files\WindowsApps\MicrosoftCorporationII.WindowsSubsystemForLinux_1.2.5.0_x64__8wekyb3d8bbwe\msrdc.exe',
                     r'C:\tools\mstsc.exe.bak', '', None):
            self.assertEqual(win_input.remote_desktop_client(path), '', path)

    def test_foreground_lookup_never_raises(self):
        self.assertEqual(win_input.foreground_remote_client(FakeApi(r'C:\Windows\System32\mstsc.exe')), 'mstsc.exe')
        self.assertEqual(win_input.foreground_remote_client(FakeApi(r'C:\Windows\explorer.exe')), '')
        self.assertEqual(win_input.foreground_remote_client(FakeApi(error=OSError('erişim'))), '')

    def test_not_windows_is_never_remote(self):
        with mock.patch.object(win_input, '_is_windows', return_value=False):
            self.assertEqual(win_input.foreground_remote_client(), '')

    @unittest.skipUnless(sys.platform == 'win32', 'yalnızca Windows')
    def test_real_foreground_lookup_returns_text(self):
        """Gerçek Windows çağrıları (yalnızca okur): ne öndeyse onun adı ya da '' döner, hata fırlatmaz."""
        path = win_input._ProcessApi().foreground_path()
        self.assertIsInstance(path, str)
        if path:
            self.assertTrue(path.lower().endswith('.exe'), path)
        self.assertIsInstance(win_input.foreground_remote_client(), str)


class NativeExpansionTests(unittest.TestCase):
    """Windows yolu: keyboard kütüphanesinin kelime dinleyicisi; geri çağrı yazmadan önce allow() sorar."""

    def setUp(self):
        patcher, self.log_lines = capture_logs()
        patcher.start()
        self.addCleanup(patcher.stop)
        self.backend = FakeBackend()
        self.worker = HotkeyWorker(backend=self.backend)
        self.foreground = ''
        self.worker.foreground_remote_client = lambda: self.foreground
        self.worker.add_expansion('mail3', 'ornek-uzun-metin')
        self.allow = self.backend.add_abbreviation.call_args.kwargs['allow']

    def test_local_window_expands(self):
        self.assertTrue(self.allow())

    def test_remote_window_is_skipped_and_logged_once_without_content(self):
        self.foreground = 'mstsc.exe'
        self.assertFalse(self.allow())
        self.assertFalse(self.allow())
        self.foreground = 'anydesk.exe'
        self.assertFalse(self.allow())
        infos = [m for level, m in self.log_lines if 'Uzak masaüstü' in m]
        self.assertEqual(infos, ['Uzak masaüstü penceresi (mstsc.exe) öndeyken kısaltmalar genişletilmiyor',
                                 'Uzak masaüstü penceresi (anydesk.exe) öndeyken kısaltmalar genişletilmiyor'])
        for _, message in self.log_lines:
            self.assertNotIn('mail3', message)
            self.assertNotIn('ornek-uzun-metin', message)

    def test_setting_turns_remote_expansion_back_on(self):
        self.foreground = 'mstsc.exe'
        manager = HotkeyManager(backend=FakeBackend())
        manager.worker = self.worker
        manager.set_expand_in_remote_windows(True)
        self.assertTrue(self.allow())
        manager.set_expand_in_remote_windows(False)
        self.assertFalse(self.allow())


class WindowsBackendTests(unittest.TestCase):
    """WindowsKeyboardBackend geri çağrısı: allow() False ise hiçbir şey yazmaz; denetim hatası yazmayı engellemez."""

    def callback(self, **kwargs):
        kb = mock.Mock()
        WindowsKeyboardBackend(keyboard_module=kb).add_abbreviation('mt', 'metin', **kwargs)
        word, callback = kb.add_word_listener.call_args.args
        self.assertEqual(word, 'mt')
        return kb, callback

    def test_blocked_expansion_writes_nothing(self):
        kb, callback = self.callback(allow=lambda: False)
        callback()
        kb.write.assert_not_called()

    def test_allowed_expansion_deletes_trigger_and_space_then_writes(self):
        kb, callback = self.callback(allow=lambda: True)
        callback()
        kb.write.assert_called_once_with('\b\b\bmetin', restore_state_after=False)

    def test_failing_check_still_expands(self):
        kb, callback = self.callback(allow=mock.Mock(side_effect=RuntimeError('denetim')))
        callback()
        kb.write.assert_called_once_with('\b\b\bmetin', restore_state_after=False)


class TypedExpansionTests(unittest.TestCase):
    """macOS/Linux ve zengin metin yolu: tampon eşleşse de uzak pencerede genişletilmez."""

    def setUp(self):
        patcher, _ = capture_logs()
        patcher.start()
        self.addCleanup(patcher.stop)
        self.worker = HotkeyWorker(backend=FakeBackend(native_abbreviations=False, needs_watchdog=False))
        self.worker._perform_expansion = mock.Mock()      # gerçek yazma/silme yok
        self.foreground = ''
        self.worker.foreground_remote_client = lambda: self.foreground
        for target, value in ((HotkeyWorker, '_focus_is_password_field'),):
            patch = mock.patch.object(target, value, lambda this: False)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(hotkey_manager.threading, 'Thread', lambda target, args, daemon: types.SimpleNamespace(
            start=lambda: target(*args)))
        patch.start()
        self.addCleanup(patch.stop)
        self.worker.add_expansion('rt', '<b>x</b>', is_rich=True)
        self.worker.add_expansion('pt', 'metin')

    def type_word(self, word):
        for char in word:
            self.worker._on_typed_key('char', char)
        self.worker._on_typed_key('space', None)

    def test_remote_window_skips_and_local_window_expands(self):
        self.foreground = 'msrdc.exe'
        self.type_word('rt')
        self.type_word('pt')
        self.worker._perform_expansion.assert_not_called()
        self.foreground = ''
        self.type_word('pt')
        self.worker._perform_expansion.assert_called_once_with(2, True, 'metin', False)


class InterleaveModelTests(unittest.TestCase):
    """Hatanın modeli: iki FlexiKey aynı alana "geri sil + yaz" gönderirse ve gönderimler araya girerse metin bozulur;
    yalnızca biri (karşı bilgisayar) yazarsa doğru çıkar."""

    @staticmethod
    def apply(ops):
        text = []
        for op in ops:
            if op == '\b':
                if text:
                    text.pop()
            else:
                text.append(op)
        return ''.join(text)

    def writers(self, count):
        one = list('\b' * 6 + 'ornek-uzun-metin')
        streams = [list(one) for _ in range(count)]
        merged = list('mail3 ')
        merged += streams[0][:8]                 # ikinci yazım biraz geç başlar, sonra sırayla araya girer
        rest = [streams[0][8:]] + streams[1:]
        while any(rest):
            for stream in rest:
                if stream:
                    merged.append(stream.pop(0))
        return self.apply(merged)

    def test_two_writers_garble_one_writer_is_correct(self):
        self.assertNotEqual(self.writers(2), 'ornek-uzun-metin')
        self.assertEqual(self.writers(1), 'ornek-uzun-metin')


class SettingTests(unittest.TestCase):
    def test_default_is_off_so_the_remote_computer_expands(self):
        self.assertIs(DEFAULT_SETTINGS['expand_in_remote_windows'], False)

    def test_import_accepts_only_a_bool(self):
        options = {'hotkeys': False, 'expansions': False, 'theme': False, 'behavior': True, 'update': False}
        self.assertEqual(prepare_import({'expand_in_remote_windows': True}, options)['updates'],
                         {'expand_in_remote_windows': True})
        plan = prepare_import({'expand_in_remote_windows': 'evet'}, options)
        self.assertEqual(plan['updates'], {})
        self.assertEqual(plan['rejected'], ['expand_in_remote_windows'])


@unittest.skipUnless(sys.platform == 'win32', 'kutu yalnızca Windows ayarlarında var')
class SettingsDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.qapp = QApplication.instance() or QApplication([])

    def dialog(self, tmp, lang='tr', **values):
        from PyQt6.QtWidgets import QWidget
        from src.gui import main_window as mw
        from src.utils.settings_manager import SettingsManager
        from src.utils.theme_manager import ThemeManager
        _support.settle_qt()
        sm = SettingsManager(settings_path=str(tmp / 'config.json'))
        data = sm.load_settings()
        data.update(theme='dark', language=lang, **values)
        sm.save_settings(data)
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        dialog = mw.SettingsDialog(parent, sm, ThemeManager(self.qapp), mock.Mock(), None)
        self.addCleanup(dialog.deleteLater)
        return dialog, sm

    def test_box_loads_saves_and_is_labelled_in_both_languages(self):
        from src.utils import startup
        with tempfile.TemporaryDirectory() as raw, mock.patch.object(startup, 'is_enabled', return_value=False), \
                mock.patch.object(startup, 'set_enabled'):
            tmp = pathlib.Path(raw)
            dialog, sm = self.dialog(tmp)
            box = dialog.remote_expand_check
            self.assertEqual(box.text(), 'Uzak Masaüstü Pencerelerinde de Genişlet')
            self.assertIn('karşı bilgisayardaki FlexiKey', box.toolTip())
            self.assertFalse(box.isChecked())
            box.setChecked(True)
            dialog.save_and_close()
            self.assertIs(sm.load_settings()['expand_in_remote_windows'], True)
            dialog, _ = self.dialog(tmp, 'en')
            self.assertTrue(dialog.remote_expand_check.isChecked())
            self.assertEqual(dialog.remote_expand_check.text(), 'Also Expand in Remote Desktop Sessions')
            self.assertNotIn('<', dialog.remote_expand_check.toolTip())


class MainWindowWiringTests(unittest.TestCase):
    """Ana pencere ayarı yükleyince kısayol yöneticisine iletir."""

    def test_saved_setting_reaches_the_worker(self):
        from src.gui import main_window as mw
        window = types.SimpleNamespace(hotkey_manager=HotkeyManager(backend=FakeBackend()),
                                       settings_manager=mock.Mock())
        window.settings_manager.load_settings.return_value = {'expand_in_remote_windows': True}
        mw.MainWindow._apply_remote_expand_setting(window)
        self.assertTrue(window.hotkey_manager.worker.expand_in_remote_windows)
        mw.MainWindow._apply_remote_expand_setting(window, {'expand_in_remote_windows': 'evet'})   # bozuk değer: kapalı
        self.assertFalse(window.hotkey_manager.worker.expand_in_remote_windows)
        mw.MainWindow._apply_remote_expand_setting(window, {})
        self.assertFalse(window.hotkey_manager.worker.expand_in_remote_windows)


if __name__ == '__main__':
    unittest.main()
