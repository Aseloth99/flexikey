"""Seçenekli genişletmeler kanca düzeyinde: yazılışa göre büyük harf, Boşluk beklemeden genişleme, değişkenler, alan
doldurma, genişletme yapılmayan programlar ve açık FlexiKey penceresi.

Gerçek klavye yok: Windows arka ucu (WindowsKeyboardBackend) sahte bir ``keyboard`` modülüyle kurulur; testler kancaya
tuş olaylarını kendileri verir ve yazılanı (write/send) kaydeder. Seçeneksiz kayıtların eski yolu (her biri kendi
add_word_listener'ı) aynı kalmalı.
"""

from __future__ import annotations

import datetime as dt
import types
import unittest
from unittest import mock

import _support  # noqa: F401
from _support import capture_logs
from _fakes import FakeBackend

from src.core import hotkey_manager, snippets
from src.core.hotkey_manager import FillInRequest, HotkeyManager, HotkeyWorker
from src.core.input_backend import ExpansionPlan, WindowsKeyboardBackend
from src.utils import settings_manager as sm_mod


class FakeKeyboard:
    """keyboard modülünün kullandığımız kısmı: kancalar kaydedilir, yazılanlar listelenir."""

    all_modifiers = {'alt', 'alt gr', 'ctrl', 'left alt', 'left ctrl', 'left shift', 'left windows', 'right alt',
                     'right ctrl', 'right shift', 'right windows', 'shift', 'windows'}

    def __init__(self):
        self.hooks = []
        self.removed = []
        self.writes = []
        self.sends = []
        self.word_listeners = {}
        self.stashed = 0
        self.restored = 0
        self.restore_flags = []
        self.on_write = None        # yazarken olan bir şey (ör. kullanıcı Shift'i bırakır)

    def hook(self, callback):
        self.hooks.append(callback)

        def remove():
            if callback not in self.hooks:
                raise ValueError("already removed")
            self.hooks.remove(callback)
            self.removed.append(callback)
        return remove

    def unhook_all(self):
        self.hooks.clear()
        self.word_listeners.clear()

    def write(self, text, restore_state_after=True):
        self.writes.append(text)
        self.restore_flags.append(restore_state_after)
        if self.on_write is not None:
            self.on_write(text)

    def send(self, key):
        self.sends.append(key)

    def stash_state(self):
        self.stashed += 1
        return ['shift']

    def restore_modifiers(self, state):
        self.restored += 1

    def add_word_listener(self, word, callback, match_suffix=False, timeout=2):
        self.word_listeners[word] = callback
        return word

    def remove_abbreviation(self, word):
        self.word_listeners.pop(word, None)

    # yardımcılar ---------------------------------------------------------------------------------
    def press(self, name, at, event_type='down'):
        event = types.SimpleNamespace(name=name, event_type=event_type, time=at)
        results = [callback(event) for callback in list(self.hooks)]
        return results

    def type(self, text, start=100.0, step=0.05):
        """Metni yazar: ' ' Boşluk tuşu, diğerleri karakter; her tuşa basılır ve bırakılır."""
        now = start
        for ch in text:
            name = 'space' if ch == ' ' else ch
            self.press(name, now)
            self.press(name, now + 0.01, 'up')
            now += step
        return now


class FakeListener:
    """pynput Listener yerine (gerçek klavye kancası kurulmaz)."""

    def __init__(self, **_kwargs):
        self.alive = False

    def start(self):
        self.alive = True

    def stop(self):
        self.alive = False

    def is_alive(self):
        return self.alive


FAKE_PYNPUT = types.SimpleNamespace(Listener=FakeListener)


class Base(unittest.TestCase):
    def setUp(self):
        patcher, self.log_lines = capture_logs()
        patcher.start()
        self.addCleanup(patcher.stop)
        self.kb = FakeKeyboard()
        self.down = set()           # fiziksel olarak basılı sanal tuşlar (GetAsyncKeyState yerine)
        self.repressed = []         # yeniden basılan değiştiriciler
        self.backend = WindowsKeyboardBackend(keyboard_module=self.kb, pynput_module=FAKE_PYNPUT,
                                              key_down=lambda vk: vk in self.down, press_vk=self.repressed.append)
        self.worker = HotkeyWorker(backend=self.backend)
        self.worker.running = True
        self.worker.foreground_remote_client = lambda: ''
        self.foreground = 'notepad.exe'
        self.worker.foreground_exe_name = lambda: self.foreground
        self.worker.foreground_window = lambda: 4242
        self.worker.default_turkish = True
        self.requests = []
        self.worker.fill_in_requested.connect(self.requests.append)

    def add(self, trigger, text, *, adapt=False, immediate=False, dynamic=False, rich=False):
        options = snippets.Options(dynamic=dynamic, adapt_case=adapt, immediate=immediate)
        self.worker.add_expansion(trigger, text, rich, options=options)


class LegacyPathTests(Base):
    def test_records_without_options_keep_their_own_word_listener_and_no_dispatcher(self):
        self.worker.add_expansion('mt', 'metin')
        self.assertIn('mt', self.kb.word_listeners)
        self.assertEqual(self.kb.hooks, [], "no extra hook for old records")
        self.kb.word_listeners['mt']()
        self.assertEqual(self.kb.writes, ['\b\b\bmetin'])

    def test_old_record_with_literal_braces_is_typed_as_it_is(self):
        self.worker.add_expansion('tt', 'Tarih: {{tarih}}')     # eski kayıt: dynamic işareti yok
        self.kb.word_listeners['tt']()
        self.assertEqual(self.kb.writes, ['\b\b\bTarih: {{tarih}}'])

    def test_excluded_program_blocks_the_old_path_too_and_is_logged_once(self):
        self.worker.add_expansion('mt', 'metin')
        self.worker.set_excluded_apps([r'C:\Program Files\Code\Code.EXE', 'oyun.exe'])
        self.foreground = 'code.exe'
        self.kb.word_listeners['mt']()
        self.kb.word_listeners['mt']()
        self.assertEqual(self.kb.writes, [])
        infos = [m for _level, m in self.log_lines if 'Genişletme yapılmayan program' in m]
        self.assertEqual(len(infos), 1)
        self.assertNotIn('metin', infos[0])
        self.foreground = 'notepad.exe'
        self.kb.word_listeners['mt']()
        self.assertEqual(self.kb.writes, ['\b\b\bmetin'])

    def test_open_flexikey_popup_blocks_expansion(self):
        self.worker.add_expansion('mt', 'metin')
        self.worker.popup_active = True
        self.kb.word_listeners['mt']()
        self.assertEqual(self.kb.writes, [])


class CaseAdaptTests(Base):
    def setUp(self):
        super().setUp()
        self.add('imza', 'iyi çalışmalar\nAyşe', adapt=True)

    def test_dispatcher_hook_is_installed_once(self):
        self.add('adres', 'Ankara', adapt=True)
        self.assertEqual(len(self.kb.hooks), 1)
        self.assertNotIn('imza', self.kb.word_listeners)

    def test_lowercase_typing_gives_the_text_as_written(self):
        self.kb.type('imza ')
        self.assertEqual(self.kb.writes, ['\b' * 5 + 'iyi çalışmalar\nAyşe'])

    def test_capitalized_and_upper_case_typing_adapt_the_text(self):
        self.kb.type('İmza ')
        self.kb.type('İMZA ', start=200)
        self.kb.type('IMZA ', start=300)        # ABD klavyesiyle yazıldı ama metin Türkçe (ç, ş): Türkçe kural
        self.add('sig', 'with kind regards', adapt=True)
        self.kb.type('SİG ', start=400)         # Türkçe klavyeyle yazıldı ama metin İngilizce (w): ABD kuralı
        self.assertEqual(self.kb.writes, ['\b' * 5 + 'İyi çalışmalar\nAyşe',
                                          '\b' * 5 + 'İYİ ÇALIŞMALAR\nAYŞE',
                                          '\b' * 5 + 'İYİ ÇALIŞMALAR\nAYŞE',
                                          '\b' * 4 + 'WITH KIND REGARDS'])

    def test_other_case_mixes_do_not_expand(self):
        self.kb.type('iMza ')
        self.kb.type('imzA ', start=200)
        self.assertEqual(self.kb.writes, [])

    def test_an_exact_record_is_left_to_its_own_listener(self):
        self.worker.add_expansion('İmza', 'Resmi imza')          # seçeneksiz, ayrı kayıt
        self.kb.type('İmza ')
        self.assertEqual(self.kb.writes, [], "the dispatcher must not expand it a second time")
        self.kb.word_listeners['İmza']()
        self.assertEqual(self.kb.writes, ['\b' * 5 + 'Resmi imza'])

    def test_word_must_be_whole_and_typed_without_a_long_pause(self):
        self.kb.type('ximza ')
        self.kb.type('im', start=200)
        self.kb.type('za ', start=203)            # 2 sn'den uzun duraklama kelimeyi siler
        self.assertEqual(self.kb.writes, [])

    def test_non_character_keys_end_the_word_but_releases_modifiers_and_locks_do_not(self):
        self.kb.press('i', 1.0)
        self.kb.press('shift', 1.05)
        self.kb.press('m', 1.1)
        self.kb.press('m', 1.12, 'up')
        self.kb.press('caps lock', 1.15)
        self.kb.press('z', 1.2)
        self.kb.press('a', 1.3)
        self.kb.press('space', 1.4)
        self.assertEqual(len(self.kb.writes), 1)
        for key in ('left', 'home', 'tab', 'enter', 'f5'):
            self.kb.type('im', start=10)
            self.kb.press(key, 10.2)
            self.kb.type('za ', start=10.3)
        self.assertEqual(len(self.kb.writes), 1)

    def test_backspace_drops_the_last_character_instead_of_the_word(self):
        self.kb.type('imzx', start=10)
        self.kb.press('backspace', 10.3)
        self.kb.type('a ', start=10.4)
        self.assertEqual(self.kb.writes, ['\b' * 5 + 'iyi çalışmalar\nAyşe'])

    def test_keys_typed_with_ctrl_alt_or_win_are_shortcuts_not_text(self):
        self.kb.type('im', start=10)
        self.down = {0x11, 0xA2}                 # Ctrl+V
        self.kb.press('v', 10.2)
        self.down = set()
        self.kb.type('za ', start=10.3)
        self.assertEqual(self.kb.writes, [], "Ctrl+V pasted unknown text: the word is gone")

    def test_handler_never_stops_other_handlers(self):
        results = self.kb.press('i', 1.0) + self.kb.press('space', 1.1)
        self.assertFalse(any(results))

    def test_rich_records_never_adapt(self):
        self.worker.add_expansion('rz', '<b>x</b>', True, options=snippets.Options(adapt_case=True))
        self.assertNotIn('rz', self.worker.expansion_options)


class ImmediateTests(Base):
    def setUp(self):
        super().setUp()
        self.add(':tr', 'Türkiye', adapt=True, immediate=True)

    def test_expands_on_the_last_character_without_a_space(self):
        self.kb.type(':tr')
        self.assertEqual(self.kb.writes, ['\b\b\bTürkiye'])

    def test_case_adapts_without_a_space_too(self):
        self.kb.type(':TR')
        self.assertEqual(self.kb.writes, ['\b\b\bTÜRKİYE'])

    def test_a_trigger_that_starts_with_a_mark_carries_its_own_boundary(self):
        self.kb.type('a:tr')
        self.kb.type('(:tr', start=200)
        self.assertEqual(self.kb.writes, ['\b\b\bTürkiye'] * 2)

    def test_word_starts_fresh_after_an_expansion(self):
        self.kb.type(':tr:tr')
        self.assertEqual(len(self.kb.writes), 2)

    def test_space_does_not_expand_it_again(self):
        self.kb.type(':t')
        self.kb.press('space', 200)
        self.assertEqual(self.kb.writes, [])


class ImmediateBoundaryTests(Base):
    """Harfle başlayan, boşluk beklemeyen tetikleyici: önünde kelime sınırı olduğu BİLİNMELİ. Duraklama, imleç tuşu,
    kısayol ya da kelimenin önünü silen Geri Silme'den sonra imlecin önü bilinmez."""

    def setUp(self):
        super().setUp()
        self.add('ok', 'tamam', immediate=True)

    def test_after_a_space_or_enter_it_expands(self):
        self.kb.type(' ok', start=10)
        self.kb.press('enter', 20)
        self.kb.type('ok', start=20.1)
        self.assertEqual(self.kb.writes, ['\b\btamam'] * 2)

    def test_not_at_an_unknown_place_after_start_pause_or_cursor_keys(self):
        self.kb.type('ok', start=10)                       # program yeni açıldı: önü bilinmez
        self.kb.type(' bl', start=20)
        self.kb.type('ok', start=25)                       # duraklama: "bl…ok" "blok"un içinde
        self.kb.type(' bl', start=30)
        self.kb.press('left', 30.2)
        self.kb.press('right', 30.25)
        self.kb.type('ok', start=30.3)
        self.assertEqual(self.kb.writes, [])
        self.kb.type(' ok', start=31)                      # boşluk sınırı yeniden kurar
        self.assertEqual(self.kb.writes, ['\b\btamam'])

    def test_underscore_is_part_of_a_word(self):
        self.kb.type(' a_ok', start=10)
        self.assertEqual(self.kb.writes, [])

    def test_backspace_keeps_the_boundary_until_it_deletes_past_the_word(self):
        self.kb.type(' x', start=10)
        self.kb.press('backspace', 10.2)
        self.kb.type('ok', start=10.3)
        self.assertEqual(self.kb.writes, ['\b\btamam'])
        self.kb.type(' ', start=20)
        self.kb.press('backspace', 20.1)                   # boşluk silindi: imleç önceki kelimeye yapıştı
        self.kb.type('ok', start=20.2)
        self.assertEqual(len(self.kb.writes), 1)

    def test_ctrl_z_twice_is_not_zz(self):
        self.add('zz', 'uyku', immediate=True)
        self.kb.type(' ', start=10)
        self.down = {0x11, 0xA2}
        self.kb.press('z', 10.1)
        self.kb.press('z', 10.2)
        self.down = set()
        self.kb.type('zz', start=10.3)                     # geri alınan metnin önü bilinmez
        self.assertEqual(self.kb.writes, [])
        self.kb.type(' zz', start=11)
        self.assertEqual(self.kb.writes, ['\b\buyku'])

    def test_altgr_characters_are_typing(self):
        self.add('@@', 'e-posta adresim', immediate=True)
        self.kb.type(' ', start=10)
        self.down = {0x11, 0x12, 0xA2, 0xA5}               # AltGr: sol Ctrl + sağ Alt (Türkçe Q'da @)
        self.kb.type('@@', start=10.1)
        self.assertEqual(self.kb.writes, ['\b\be-posta adresim'])


class InjectionTests(Base):
    """Dağıtıcı yazarken: değiştiriciler takılı kalmaz, yazılanlar zengin yola girmez, panodan gelen satırlar
    yapıştırılır."""

    LSHIFT = 0xA0

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(hotkey_manager.time, 'sleep')
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_modifier_released_while_typing_is_not_pressed_again(self):
        self.add('imza', 'Metin{{imleç}}!', adapt=True, dynamic=True)
        self.down = {self.LSHIFT}
        self.kb.on_write = lambda _text: self.down.discard(self.LSHIFT)   # kullanıcı Shift'i bıraktı
        self.kb.type('İmza ', start=10)
        self.assertEqual(self.kb.restore_flags, [False], "the library must not restore the modifiers itself")
        self.assertEqual((self.kb.sends, self.repressed), (['left'], []))

    def test_a_modifier_still_held_is_pressed_again(self):
        self.add('imza', 'Metin{{imleç}}!', adapt=True, dynamic=True)
        self.down = {self.LSHIFT}
        self.kb.type('İmza ', start=10)
        self.assertEqual(self.repressed, [self.LSHIFT, self.LSHIFT], "after the text and after the cursor keys")
        self.assertEqual(self.kb.stashed, 1)

    def test_old_path_does_not_restore_modifiers_either(self):
        self.worker.add_expansion('mt', 'metin')
        self.kb.word_listeners['mt']()
        self.assertEqual((self.kb.writes, self.kb.restore_flags), (['\b\b\bmetin'], [False]))

    def test_text_typed_by_the_dispatcher_never_reaches_the_rich_path(self):
        self.worker.add_expansion('nt', '<b>not</b>', True)               # zengin: yazılan tuş akışı yolu
        self.add('imza', 'ant', adapt=True)
        fired = []
        self.worker._perform_expansion = lambda *args: fired.append(args)
        with mock.patch.object(HotkeyWorker, '_focus_is_password_field', lambda this: False):
            def echo(text):        # pynput, enjekte edilen tuşları da görür
                for ch in text.replace('\b', ''):
                    self.worker._on_typed_key('char', ch)
                self.worker._on_typed_key('space', None)
            self.kb.on_write = echo
            self.kb.type('imza ', start=10)
        self.assertEqual(self.kb.writes, ['\b' * 5 + 'ant'])
        self.assertEqual(fired, [])
        self.assertEqual(self.worker.buffer, '')

    def test_clipboard_lines_are_pasted_not_typed_as_enter(self):
        clipboard = mock.Mock()
        clipboard.read_text.return_value = 'satır 1\r\nsatır 2'
        clipboard.set_text.return_value = 7
        self.worker.clipboard = clipboard
        self.add('/p', 'Not: {{pano}}{{imleç}}.', dynamic=True)
        self.kb.type('/p ', start=10)
        self.assertEqual(self.kb.writes, ['\b\b\b'])
        clipboard.set_text.assert_called_once_with('Not: satır 1\nsatır 2.')
        self.assertEqual(self.kb.sends, ['ctrl+v', 'left'])
        clipboard.restore.assert_called_once_with(clipboard.snapshot.return_value, 7)

    def test_single_line_clipboard_is_typed(self):
        clipboard = mock.Mock()
        clipboard.read_text.return_value = 'tek satır'
        self.worker.clipboard = clipboard
        self.add('/p', 'Not:\n{{pano}}', dynamic=True)       # satır sonu kayıttan: eskisi gibi yazılır
        self.kb.type('/p ', start=10)
        self.assertEqual(self.kb.writes, ['\b\b\bNot:\ntek satır'])
        clipboard.set_text.assert_not_called()

    def test_long_clipboard_is_cut_and_only_its_length_is_logged(self):
        clipboard = mock.Mock()
        clipboard.read_text.return_value = 'gizli' * 4000
        self.worker.clipboard = clipboard
        self.add('/p', '{{pano}}', dynamic=True)
        self.kb.type('/p ', start=10)
        self.assertEqual(len(self.kb.writes[0]), 3 + snippets.MAX_CLIPBOARD_CHARS)
        lines = [m for _l, m in self.log_lines if 'Pano metni' in m]
        self.assertEqual(len(lines), 1)
        self.assertIn('20000', lines[0])
        self.assertFalse(any('gizli' in m for _l, m in self.log_lines))


class VariableTests(Base):
    def test_date_and_cursor_are_filled_in_and_cursor_moves_back(self):
        fixed = dt.datetime(2026, 12, 18, 9, 30)
        with mock.patch.object(snippets._dt, 'datetime', wraps=dt.datetime) as clock:
            clock.now.return_value = fixed
            self.add('/not', 'Tarih: {{tarih}}\nKonu: {{imleç}}\nSaygılarımla', dynamic=True)
            self.kb.type('/not ')
        self.assertEqual(self.kb.writes, ['\b' * 5 + 'Tarih: 18.12.2026\nKonu: \nSaygılarımla'])
        self.assertEqual(self.kb.sends, ['left'] * len('\nSaygılarımla'))
        self.assertEqual((self.kb.stashed, self.kb.restored), (1, 0), "a held Shift must not select text")

    def test_clipboard_is_read_through_the_clipboard_object(self):
        self.worker.clipboard = mock.Mock()
        self.worker.clipboard.read_text.return_value = 'PANO'
        self.add('/p', '[{{pano}}]', dynamic=True)
        self.kb.type('/p ')
        self.assertEqual(self.kb.writes, ['\b\b\b[PANO]'])

    def test_clipboard_failure_types_an_empty_value(self):
        self.worker.clipboard = mock.Mock()
        self.worker.clipboard.read_text.side_effect = OSError('kilitli')
        self.add('/p', '[{{pano}}]', dynamic=True)
        self.kb.type('/p ')
        self.assertEqual(self.kb.writes, ['\b\b\b[]'])

    def test_case_is_adapted_after_filling_in(self):
        self.worker.clipboard = mock.Mock()
        self.worker.clipboard.read_text.return_value = 'ilk'
        self.add('pp', '{{pano}} metin', dynamic=True, adapt=True)
        self.kb.type('PP ')
        self.assertEqual(self.kb.writes, ['\b\b\bİLK METİN'])


class FillInTests(Base):
    def setUp(self):
        super().setUp()
        self.add('mektup', 'Sayın {{alan:Ad}}, {{imleç}}iyi günler', dynamic=True, adapt=True)

    def test_trigger_is_erased_and_the_form_is_requested(self):
        self.worker.fill_in_supported = True
        self.kb.type('Mektup ')
        self.assertEqual(self.kb.writes, ['\b' * 7])
        self.assertEqual(len(self.requests), 1)
        request = self.requests[0]
        self.assertIsInstance(request, FillInRequest)
        self.assertEqual((request.trigger, request.typed, request.target, request.restore),
                         ('mektup', 'Mektup', 4242, 'Mektup '))
        self.assertEqual([f.label for f in request.fields], ['Ad'])
        composed = self.worker.complete_fill_in(request, {'ad': 'ayşe hanım'})
        self.assertEqual(composed, ('Sayın ayşe hanım, iyi günler', len('iyi günler'), False))

    def test_without_a_form_the_defaults_are_used(self):
        self.kb.type('mektup ')
        self.assertEqual(self.requests, [])
        self.assertEqual(self.kb.writes, ['\b' * 7 + 'Sayın , iyi günler'])

    def test_immediate_fill_in_restores_without_a_space(self):
        self.worker.fill_in_supported = True
        self.add(';f', '{{alan:X}}', dynamic=True, immediate=True)
        self.kb.type(';f')
        self.assertEqual(self.requests[-1].restore, ';f')


class ShortcutSpaceTests(Base):
    """Ctrl/Alt/Win + Boşluk bir kısayoldur (RegisterHotKey Boşluğu pencereye iletmez): ondan önce yazılmış bir
    kısaltma genişlemez, yoksa fazladan bir harf silinirdi. AltGr (sol Ctrl + sağ Alt) ise yazmadır; AltGr'siz
    düzende sağ Alt tek başına düz Alt'tır."""

    CTRL, ALT, LCTRL, LALT, RALT, LWIN = 0x11, 0x12, 0xA2, 0xA4, 0xA5, 0x5B

    def test_old_path_skips_a_shortcut_space(self):
        self.worker.add_expansion('mt', 'metin')
        for keys in ({self.CTRL, self.LCTRL, self.ALT, self.LALT}, {self.LWIN}, {self.CTRL, self.LCTRL},
                     {self.ALT, self.LALT}, {self.ALT, self.RALT}):
            self.down = keys
            self.kb.word_listeners['mt']()
        self.assertEqual(self.kb.writes, [])
        self.down = {self.CTRL, self.ALT, self.LCTRL, self.RALT}         # AltGr
        self.kb.word_listeners['mt']()
        self.down = set()
        self.kb.word_listeners['mt']()
        self.assertEqual(self.kb.writes, ['\b\b\bmetin'] * 2)

    def test_dispatcher_skips_a_shortcut_space_and_forgets_the_word(self):
        self.add('imza', 'metin', adapt=True)
        self.kb.type('imza')
        self.down = {self.CTRL, self.LCTRL, self.ALT, self.LALT}
        self.kb.press('space', 100.3)
        self.down = set()
        self.kb.press('space', 100.4)
        self.assertEqual(self.kb.writes, [])
        self.kb.type('imza ', start=200)
        self.assertEqual(self.kb.writes, ['\b' * 5 + 'metin'])

    def test_real_key_state_reader_is_safe(self):
        from src.core import input_backend
        self.assertIsInstance(input_backend._async_key_down(0x11), bool)
        self.assertFalse(input_backend.shortcut_modifier_down(lambda vk: (_ for _ in ()).throw(OSError())))


class RegistrationTests(Base):
    def test_hard_reinstall_brings_the_dispatcher_back(self):
        self.add('imza', 'metin', adapt=True)
        self.worker.add_expansion('mt', 'x')
        self.backend.unhook_all()              # watchdog: prepare_hard_reinstall -> unhook_all -> _reregister_all
        self.assertEqual(self.kb.hooks, [])
        self.worker._reregister_all()
        self.kb.type('İmza ')
        self.assertEqual(self.kb.writes, ['\b' * 5 + 'Metin'])
        self.assertIn('mt', self.kb.word_listeners)
        self.assertEqual(sum(1 for h in self.kb.hooks if h == self.backend._on_flex_event), 1)

    def test_stale_remove_is_never_called_after_unhook_all(self):
        self.add('imza', 'metin', adapt=True)
        self.backend.unhook_all()
        self.worker.remove_expansion('imza')       # eskiden ValueError: kanca zaten silinmişti
        self.assertEqual(self.kb.removed, [])

    def test_removing_the_last_flex_record_removes_the_hook(self):
        self.add('imza', 'metin', adapt=True)
        self.add('adres', 'Ankara', immediate=True)
        self.worker.remove_expansion('imza')
        self.assertEqual(len(self.kb.hooks), 1)
        self.worker.remove_expansion('adres')
        self.assertEqual(self.kb.hooks, [])
        self.kb.type('imza ')
        self.assertEqual(self.kb.writes, [])

    def test_switching_options_moves_a_record_between_paths(self):
        self.add('imza', 'metin', adapt=True)
        self.worker.add_expansion('imza', 'metin')                  # seçenekler kapatıldı
        self.assertIn('imza', self.kb.word_listeners)
        self.assertEqual(self.kb.hooks, [])
        self.add('imza', 'metin', adapt=True)
        self.assertNotIn('imza', self.kb.word_listeners)
        self.assertEqual(len(self.kb.hooks), 1)

    def test_a_failing_router_is_logged_and_does_not_break_the_hook(self):
        self.add('imza', 'metin', adapt=True)
        with mock.patch.object(self.worker, 'plan_expansion', side_effect=RuntimeError('boom')):
            self.kb.type('imza ')
        self.assertTrue(any('Esnek kısaltma' in m for _l, m in self.log_lines))
        self.kb.type('imza ', start=300)
        self.assertEqual(self.kb.writes, ['\b' * 5 + 'metin'])

    def test_stopped_worker_does_not_expand(self):
        self.add('imza', 'metin', adapt=True)
        self.worker.running = False
        self.kb.type('imza ')
        self.assertEqual(self.kb.writes, [])


class TypedPathTests(unittest.TestCase):
    """Zengin metin (her platform) ve macOS/Linux düz metni: yazılan tuş akışı yolu."""

    def setUp(self):
        patcher, _ = capture_logs()
        patcher.start()
        self.addCleanup(patcher.stop)
        self.thread_cls = mock.Mock(name="Thread")
        for p in (mock.patch.object(hotkey_manager.threading, "Thread", self.thread_cls),
                  mock.patch.object(HotkeyWorker, "_focus_is_password_field", lambda this: False)):
            p.start()
            self.addCleanup(p.stop)

    def worker(self, native):
        backend = FakeBackend(native_abbreviations=native)
        worker = HotkeyWorker(backend=backend)
        worker.running = True
        worker.foreground_remote_client = lambda: ''
        worker.foreground_exe_name = lambda: 'notepad.exe'
        return worker, backend

    def type(self, worker, text):
        for ch in text:
            worker._on_typed_key('space', None) if ch == ' ' else worker._on_typed_key('char', ch)

    def test_mac_linux_plain_text_adapts_case(self):
        worker, _ = self.worker(native=False)
        worker.add_expansion('imza', 'metin', options=snippets.Options(adapt_case=True))
        self.type(worker, 'İmza ')
        self.thread_cls.assert_called_once()
        hit, immediate, plan = self.thread_cls.call_args.kwargs['args']
        self.assertEqual((hit.typed, immediate, plan.text), ('İmza', False, 'Metin'))

    def test_rich_immediate_fires_on_the_last_character(self):
        worker, _ = self.worker(native=True)
        worker.add_expansion('ok', '<b>x</b>', True, options=snippets.Options(immediate=True))
        self.type(worker, 'aok')
        self.thread_cls.assert_not_called()
        self.type(worker, ' ok')
        self.thread_cls.assert_called_once()
        hit, immediate, plan = self.thread_cls.call_args.kwargs['args']
        self.assertEqual((hit.trigger, immediate, plan.rich), ('ok', True, True))

    def test_typed_path_boundary_backspace_and_cursor_keys(self):
        worker, _ = self.worker(native=False)
        worker.add_expansion('ok', 'tamam', options=snippets.Options(immediate=True))
        worker.add_expansion('imza', 'metin', options=snippets.Options(adapt_case=True))
        self.type(worker, 'ok')                              # önü bilinmez
        worker._on_typed_key('space', None)
        self.type(worker, 'x')
        worker._on_typed_key('backspace', None)
        self.type(worker, 'ok')                              # boşluk + x + geri silme: sınır bilinir
        self.assertEqual(self.thread_cls.call_count, 1)
        self.type(worker, ' bl')
        worker._on_typed_key('nav', None)
        self.type(worker, 'ok')
        worker._on_typed_key('shortcut', None)
        self.type(worker, 'ok')
        self.assertEqual(self.thread_cls.call_count, 1)
        self.type(worker, ' imzx')
        worker._on_typed_key('backspace', None)
        self.type(worker, 'a ')
        self.assertEqual(self.thread_cls.call_count, 2)
        self.assertEqual(self.thread_cls.call_args.kwargs['args'][2].text, 'metin')

    def test_windows_rich_path_skips_shortcut_keys(self):
        worker, backend = self.worker(native=True)
        down = set()
        backend.key_down = lambda vk: vk in down
        worker.add_expansion('imza', '<b>x</b>', True)
        self.type(worker, 'imza')
        down.update({0x11, 0xA2})
        worker._on_typed_key('space', None)                   # Ctrl+Space bir kısayoldu
        down.clear()
        worker._on_typed_key('space', None)
        self.thread_cls.assert_not_called()
        self.type(worker, 'im')
        down.update({0x11, 0xA2})
        worker._on_typed_key('char', '\x16')                  # Ctrl+V
        down.clear()
        self.type(worker, 'za ')
        self.thread_cls.assert_not_called()
        self.type(worker, 'imza ')
        self.thread_cls.assert_called_once()

    def test_pynput_keys_are_classified(self):
        from src.core.input_backend import classify_pynput_key
        keys = types.SimpleNamespace(**{name: name for name in (
            'space', 'enter', 'backspace', 'left', 'right', 'up', 'down', 'home', 'end', 'page_up', 'page_down',
            'shift', 'f5', 'tab')})
        module = types.SimpleNamespace(Key=keys)
        kinds = {name: classify_pynput_key(name, module)[0] for name in vars(keys)}
        self.assertEqual({k for k, v in kinds.items() if v == 'nav'},
                         {'left', 'right', 'up', 'down', 'home', 'end', 'page_up', 'page_down'})
        self.assertEqual((kinds['backspace'], kinds['space'], kinds['enter'], kinds['shift'], kinds['f5']),
                         ('backspace', 'space', 'enter', 'other', 'other'))
        self.assertEqual(classify_pynput_key(types.SimpleNamespace(char='ş'), module), ('char', 'ş'))

    def test_rich_cursor_is_counted_on_the_plain_text(self):
        worker, _ = self.worker(native=True)
        html = '<p>a{{imleç}}<b>bc</b></p>'
        composed = worker.compose(html, True, True)
        self.assertNotIn(snippets.CURSOR_MARK, composed.text)
        self.assertEqual((composed.left, composed.paste), (2, False))

    def test_planned_expansion_erases_types_and_moves_the_cursor(self):
        worker, backend = self.worker(native=False)
        hit = snippets.Hit('imza', 'İmza', snippets.CaseForm('cap', True))
        with mock.patch.object(hotkey_manager.time, 'sleep'):
            worker._perform_planned(hit, False, ExpansionPlan('Metin', 2))
        self.assertEqual([c.args[0] for c in backend.press_and_release.call_args_list],
                         ['backspace'] * 5 + ['left', 'left'])
        backend.write.assert_called_once_with('Metin')


class ManagerTests(unittest.TestCase):
    def setUp(self):
        patcher, _ = capture_logs()
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_options_reach_the_worker_only_when_given(self):
        manager = HotkeyManager(backend=FakeBackend())
        manager.add_expansion('mt', 'metin')
        manager.add_expansion('imza', 'x', options=snippets.Options(adapt_case=True))
        self.assertEqual(manager.worker.expansion_options, {'imza': snippets.Options(adapt_case=True)})
        manager.backend.add_abbreviation.assert_any_call('imza', 'x', router=manager.worker)

    def test_register_saved_items_passes_options_only_for_new_records(self):
        calls = []

        class OldManager:          # eski imza: options yok
            def add_expansion(self, trigger, replacement, is_rich=False):
                calls.append((trigger, replacement, is_rich))

            def add_hotkey(self, *a, **k):
                pass
        settings = {'hotkeys': [], 'expansions': [
            {'trigger': 'tt', 'replacement': 'Tarih {{tarih}}', 'enabled': True, 'is_rich': False}]}
        counts = sm_mod.register_saved_items(settings, OldManager())
        self.assertEqual((counts['expansions'], calls), (1, [('tt', 'Tarih {{tarih}}', False)]))

        manager = HotkeyManager(backend=FakeBackend())
        settings['expansions'].append({'trigger': 'imza', 'replacement': '{{tarih}}', 'enabled': True,
                                       'is_rich': False, 'case': 'adapt', 'dynamic': True, 'immediate': True})
        sm_mod.register_saved_items(settings, manager)
        self.assertNotIn('tt', manager.worker.expansion_options)
        self.assertEqual(manager.worker.expansion_options['imza'],
                         snippets.Options(dynamic=True, adapt_case=True, immediate=True))

    def test_language_sets_the_default_case_rule(self):
        manager = HotkeyManager(backend=FakeBackend())
        manager.set_language('en')
        self.assertFalse(manager.worker.default_turkish)
        manager.set_language('tr')
        self.assertTrue(manager.worker.default_turkish)


if __name__ == "__main__":
    unittest.main()
