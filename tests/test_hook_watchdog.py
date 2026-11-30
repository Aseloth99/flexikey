"""Kanca bekçisi (Windows): kanca tuş görmüyorsa zararsız VK_NONAME ile sınar, ölmüşse yeniden kurar.

Kanca gerçekten ölürse (Windows yavaş bilgisayarda zaman aşımında kancayı sessizce kaldırır) kısaltmalar
dakikalarca beklemeden geri gelsin: tuş görülmeyen süre 120 sn; sınama tuşu kaçınca sonraki sınama 3 sn sonra.
"""

from __future__ import annotations

import unittest
from unittest import mock

import _support  # noqa: F401
from _support import capture_logs
from _fakes import FakeBackend
from _manager_support import ManagerTestCase

from src.core import hotkey_manager
from src.core.hotkey_manager import HOOK_QUIET_SECONDS, PROBE_MISS_LIMIT, PROBE_RETRY_MS, HotkeyWorker

NOW = 1_000_000.0


class WorkerProbeTests(unittest.TestCase):
    def setUp(self):
        patcher, self.log_lines = capture_logs()
        patcher.start()
        self.addCleanup(patcher.stop)
        self.backend = FakeBackend()
        self.worker = HotkeyWorker(backend=self.backend)
        self.worker.hotkeys['Ctrl+1'] = ('ctrl+1', 'text', 'x', False, mock.Mock())
        self.now = NOW
        self.idle = 0.0
        self.probes = []
        for p in (
            mock.patch.object(hotkey_manager.time, 'time', lambda: self.now),
            mock.patch.object(hotkey_manager.win_input, 'send_probe_key', lambda: self.probes.append(self.now)),
            mock.patch.object(HotkeyWorker, '_system_idle_seconds', lambda _self: self.idle),
        ):
            p.start()
            self.addCleanup(p.stop)

    def probe_after(self, seconds, seen):
        """Son tuştan ``seconds`` sonra sına; ``seen``: sınama tuşu kancaya ulaştı mı. verify sonucunu döndürür."""
        self.worker.probe_hook_health()
        if seen and self.worker._probe_time:
            self.worker._on_any_key(None)
        self.now += 1
        return self.worker.verify_hook_health()

    def test_recent_key_means_no_probe(self):
        self.worker._last_event_time = NOW - (HOOK_QUIET_SECONDS - 1)
        self.assertFalse(self.probe_after(0, seen=False))
        self.assertEqual(self.probes, [])

    def test_quiet_hook_is_probed_after_two_minutes(self):
        self.assertEqual(HOOK_QUIET_SECONDS, 120)
        self.worker._last_event_time = NOW - HOOK_QUIET_SECONDS
        self.assertFalse(self.probe_after(0, seen=True), "tuş ulaştı: kanca canlı, yeniden sınanmaz")
        self.assertEqual(len(self.probes), 1)
        self.assertEqual(self.worker._probe_misses, 0)

    def test_idle_user_is_not_probed(self):
        self.worker._last_event_time = NOW - 3600
        self.idle = 31.0
        self.assertFalse(self.probe_after(0, seen=False))
        self.assertEqual(self.probes, [])

    def test_missed_probes_ask_for_quick_retry_then_reinstall(self):
        self.worker._last_event_time = NOW - 3600
        results = [self.probe_after(0, seen=False) for _ in range(PROBE_MISS_LIMIT)]
        self.assertEqual(results, [True] * (PROBE_MISS_LIMIT - 1) + [False])
        self.backend.prepare_hard_reinstall.assert_called_once_with()
        self.backend.unhook_all.assert_called()
        self.assertEqual(self.worker._probe_misses, 0)
        self.assertEqual(self.worker._last_event_time, self.now, "yeniden kurulunca süre baştan sayılır")
        self.assertIn(('INFO', "Klavye hook'u yanit vermiyor - yeniden kuruluyor"), self.log_lines)

    def test_a_real_key_between_probes_resets_the_count(self):
        self.worker._last_event_time = NOW - 3600
        self.assertTrue(self.probe_after(0, seen=False))
        self.assertFalse(self.probe_after(0, seen=True))
        self.assertEqual(self.worker._probe_misses, 0)
        self.backend.prepare_hard_reinstall.assert_not_called()


class ManagerRetryTests(ManagerTestCase):
    def setUp(self):
        super().setUp()
        self.shots = []
        p = mock.patch.object(hotkey_manager.QTimer, 'singleShot', lambda ms, fn: self.shots.append((ms, fn)))
        p.start()
        self.addCleanup(p.stop)

    def test_miss_schedules_a_quick_probe_and_defers_the_regular_one(self):
        self.manager._watchdog_timer.start()
        with mock.patch.object(self.manager.worker, 'verify_hook_health', return_value=True):
            self.manager._verify_watchdog()
        self.assertEqual(self.shots, [(PROBE_RETRY_MS, self.manager._run_watchdog)])
        self.assertTrue(self.manager._watchdog_timer.isActive())
        self.manager._watchdog_timer.stop()

    def test_healthy_or_reinstalled_hook_schedules_nothing(self):
        with mock.patch.object(self.manager.worker, 'verify_hook_health', return_value=False):
            self.manager._verify_watchdog()
        self.assertEqual(self.shots, [])
        self.assertFalse(self.manager._watchdog_timer.isActive(), "durdurulmuş bekçi kendiliğinden başlamaz")

    def test_watchdog_verifies_through_the_retry_aware_step(self):
        with mock.patch.object(self.manager.worker, 'uses_keyboard_hook', return_value=True), \
                mock.patch.object(self.manager.worker, 'probe_hook_health') as probe:
            self.manager._run_watchdog()
        probe.assert_called_once_with()
        self.assertEqual(self.shots, [(800, self.manager._verify_watchdog)])


if __name__ == '__main__':
    unittest.main()
