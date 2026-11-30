"""Kanca yeniden kurulurken eskisi kaldırılır (src/core/win_hook_reset.py).

Okul dizüstünde kısaltmalar bir süre sonra tetiklenmez oluyordu, program yeniden açılınca düzeliyordu. Kanca bekçisi
kancayı yeniden kurunca keyboard kütüphanesi eskisini kaldırmıyordu: iki kanca birden çalışıyor, her tuş iki kez
görülüyor ("selam" -> "sseellaamm"), iki işleyici thread aynı kuyruğu paylaşıyordu.
Sahte kütüphane ve sahte Windows çağrılarıyla; en sonda ayrı bir süreçte gerçek kanca ve zararsız VK_NONAME ile.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import types
import unittest

import _support
from _support import capture_logs

from src.core import input_backend, win_hook_reset
from src.core.input_backend import WindowsKeyboardBackend


class FakeOs:
    """Sahte ``keyboard._winkeyboard``: prepare_intercept kancayı modüldeki SetWindowsHookEx ile kurar."""

    def __init__(self):
        self._handles = iter(range(100, 200))

    def SetWindowsHookEx(self, *args):
        return next(self._handles)

    def prepare_intercept(self, callback):
        self.SetWindowsHookEx(13, callback, 0, 0)

    def listen(self, callback):
        raise AssertionError("kütüphanenin bozuk ileti döngüsü çağrılmamalı")


class FakeListener:
    def __init__(self):
        self.queue = queue.Queue()
        self.listening = True
        self.listening_thread = None
        self.handled = []
        self.bad = set()

    def process(self):
        raise AssertionError("kütüphanenin işleyicisi çağrılmamalı")

    def pre_process_event(self, event):
        if event in self.bad:
            raise RuntimeError("bozuk olay")
        return True

    def invoke_handlers(self, event):
        self.handled.append(event)


class FakeUser32:
    def __init__(self):
        self.unhooked, self.quit, self.pumped = [], [], 0
        self.unhook_ok = True

    def unhook_hook(self, handle):
        self.unhooked.append(handle)
        return self.unhook_ok

    def quit_thread(self, thread_id):
        self.quit.append(thread_id)
        return True

    def pump_messages(self):
        self.pumped += 1


def fake_kb():
    return types.SimpleNamespace(_os_keyboard=FakeOs(), _listener=FakeListener())


class HookResetTests(unittest.TestCase):
    def setUp(self):
        self.kb = fake_kb()
        self.user32 = FakeUser32()
        self.errors = []
        self.ids = iter(range(11, 99))
        self.reset = win_hook_reset.HookReset(self.kb, user32=self.user32, thread_id_fn=lambda: next(self.ids),
                                              on_error=self.errors.append)

    def start_processor(self):
        thread = threading.Thread(target=self.kb._listener.process, daemon=True)
        thread.start()
        return thread

    def test_unsuitable_library_is_left_untouched(self):
        kb = fake_kb()
        kb._os_keyboard.listen = None                         # kütüphane değişmiş
        original_set, original_process = kb._os_keyboard.SetWindowsHookEx, kb._listener.process
        self.assertIn('_os_keyboard.listen', win_hook_reset.missing_names(kb))
        self.assertIsNone(win_hook_reset.install(kb))
        self.assertEqual(kb._os_keyboard.SetWindowsHookEx, original_set)
        self.assertEqual(kb._listener.process, original_process)
        self.assertEqual(win_hook_reset.missing_names(types.SimpleNamespace()),
                         ['_os_keyboard.SetWindowsHookEx', '_os_keyboard.prepare_intercept', '_os_keyboard.listen',
                          '_listener'])

    def test_each_hook_is_recorded_with_its_thread_and_our_loop_runs(self):
        self.assertTrue(self.reset.install())
        self.kb._os_keyboard.listen(lambda e: True)          # _listener.listen bunu dinleyici thread'de çağırır
        self.kb._os_keyboard.listen(lambda e: True)
        self.assertEqual(self.reset.hooks, [(11, 100), (12, 101)])
        self.assertEqual(self.user32.pumped, 2)

    def test_second_install_returns_the_first(self):
        first = win_hook_reset.install(self.kb)
        self.assertIsNotNone(first)
        self.assertIs(win_hook_reset.install(self.kb), first)
        self.assertFalse(win_hook_reset.HookReset(self.kb).install(), "kancayı ikinci kez sarmaz")

    def test_processor_survives_a_bad_event_and_stops_on_retire(self):
        self.reset.install()
        listener = self.kb._listener
        listener.bad.add('bozuk')
        thread = self.start_processor()
        for event in ('s', 'bozuk', 'e'):
            listener.queue.put(event)
        listener.queue.join()
        self.assertEqual(listener.handled, ['s', 'e'])
        self.assertEqual([str(e) for e in self.errors], ['bozuk olay'])
        old = listener.queue
        self.reset.retire()
        thread.join(2)
        self.assertFalse(thread.is_alive(), "eski işleyici çıkar")
        self.assertIsNot(listener.queue, old)

    def test_new_processor_alone_serves_the_new_queue(self):
        self.reset.install()
        listener = self.kb._listener
        old_thread = self.start_processor()
        self.reset.retire()
        new_thread = self.start_processor()
        old_thread.join(2)
        for event in 'selam':
            listener.queue.put(event)
        listener.queue.join()
        self.assertEqual(''.join(listener.handled), 'selam', "her tuş bir kez, sırayla")
        self.assertTrue(new_thread.is_alive())

    def test_retire_unhooks_and_ends_each_old_listener_thread(self):
        self.reset.install()
        self.kb._os_keyboard.listen(None)
        self.kb._os_keyboard.listen(None)
        self.user32.unhook_ok = False                         # Windows kancayı zaten düşürmüşse
        self.assertEqual(self.reset.retire(), (0, 2))
        self.assertEqual(self.user32.unhooked, [100, 101])
        self.assertEqual(self.user32.quit, [11, 12])
        self.assertEqual(self.reset.hooks, [])
        self.user32.unhook_ok = True
        self.kb._os_keyboard.listen(None)
        self.assertEqual(self.reset.retire(), (1, 1))

    def test_retire_leaves_a_foreign_processor_queue_alone(self):
        self.reset.install()
        old = self.kb._listener.queue                          # bizim işleyicimiz hiç başlamadı
        self.reset.retire()
        self.assertTrue(old.empty(), "yabancı işleyiciye durdurma işareti gönderilmez")

    def test_failing_windows_calls_do_not_stop_retire(self):
        self.reset.install()
        self.kb._os_keyboard.listen(None)

        def boom(*_):
            raise OSError("erişim")
        self.user32.unhook_hook = boom
        self.user32.quit_thread = boom
        self.assertEqual(self.reset.retire(), (0, 1))


class BackendTests(unittest.TestCase):
    """WindowsKeyboardBackend yeniden kurarken eski kancayı kaldırır (sahte kütüphaneyle)."""

    def setUp(self):
        patcher, self.log_lines = capture_logs()
        patcher.start()
        self.addCleanup(patcher.stop)
        input_backend._PRIVATE_API_WARNED.clear()
        self.kb = fake_kb()
        self.backend = WindowsKeyboardBackend(keyboard_module=self.kb, pynput_module=object())
        self.user32 = FakeUser32()

    def install(self):
        self.assertTrue(self.backend.install_hook_reset())
        self.backend._hook_reset._user32 = self.user32
        self.kb._os_keyboard.listen(None)

    def test_hard_reinstall_removes_the_old_hook_first(self):
        self.install()
        self.backend.prepare_hard_reinstall()
        self.assertEqual(self.user32.unhooked, [100])
        self.assertEqual(len(self.user32.quit), 1)
        self.assertFalse(self.kb._listener.listening)
        self.assertIn(('INFO', 'Eski klavye kancası kaldırıldı: 1/1'), self.log_lines)

    def test_reviving_a_dead_listener_also_retires_it(self):
        self.install()
        self.kb._listener.listening_thread = types.SimpleNamespace(is_alive=lambda: False)
        old = self.kb._listener.queue
        self.assertTrue(self.backend.revive_if_dead())
        self.assertIsNot(self.kb._listener.queue, old)
        self.assertEqual(self.user32.unhooked, [100])

    def test_without_hook_reset_old_behaviour_remains(self):
        self.backend.prepare_hard_reinstall()                  # fake_kb'ye kurulmadı: yalnızca bayrak düşer
        self.assertFalse(self.kb._listener.listening)
        self.assertEqual(self.user32.unhooked, [])

    def test_unsuitable_library_is_logged_once(self):
        kb = types.SimpleNamespace(_listener=FakeListener())
        backend = WindowsKeyboardBackend(keyboard_module=kb, pynput_module=object())
        self.assertFalse(backend.install_hook_reset())
        self.assertFalse(backend.install_hook_reset())
        warnings = [m for level, m in self.log_lines if level == 'WARNING' and 'kanca yenileme' in m]
        self.assertEqual(len(warnings), 1)
        backend.prepare_hard_reinstall()
        self.assertFalse(kb._listener.listening)


REAL_PROBE = r"""
import json, sys, threading, time
sys.path.insert(0, sys.argv[1])
from src.core.input_backend import WindowsKeyboardBackend
from src.core import win_input
backend = WindowsKeyboardBackend()
seen = []
count = lambda e: seen.append(threading.get_ident()) if e.scan_code == -0xFC and e.event_type == 'down' else None

def probe():
    seen.clear()
    win_input.send_probe_key()
    time.sleep(0.6)
    return {'downs': len(seen), 'threads': threading.active_count()}

backend.hook(count)
time.sleep(0.5)
result = {'reset': backend._hook_reset is not None, 'first': probe()}
for _ in range(2):
    backend.prepare_hard_reinstall()      # hotkey_manager._hard_reinstall_hook ile aynı sıra
    backend.unhook_all()
    backend.hook(count)
    time.sleep(0.5)
result['after'] = probe()
backend._hook_reset.retire()              # kanca takılıyken kapanırsa gelen bir tuş süreci 0xC000041D ile çökertir
time.sleep(0.3)
print(json.dumps(result), flush=True)
"""


@unittest.skipUnless(os.name == 'nt', 'yalnızca Windows')
class RealWindowsTests(unittest.TestCase):
    """Ayrı süreçte gerçek keyboard kancası: iki kez yeniden kurulunca bir basış yine bir kez görülür."""

    def test_reinstalled_hook_sees_each_key_once(self):
        proc = subprocess.run([sys.executable, '-I', '-c', REAL_PROBE, str(_support.ROOT)],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, f"{proc.returncode:#x}\n{proc.stdout}\n{proc.stderr}")
        self.assertNotIn('Traceback', proc.stderr)
        result = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertTrue(result['reset'])
        if result['first']['downs'] == 0:
            self.skipTest('bu oturumda kanca tuş göremiyor (kilitli ekran / uzak oturum)')
        self.assertEqual(result['first']['downs'], 1)
        self.assertEqual(result['after']['downs'], 1, "eski kancalar kaldırıldı: tuş iki kez görülmez")
        self.assertEqual(result['after']['threads'], result['first']['threads'], "eski thread'ler bitti")


if __name__ == '__main__':
    unittest.main()
