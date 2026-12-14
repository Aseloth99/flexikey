"""src/app.py baglantilari: baslangicta tek bozuk kayit tum kisayollari oldurmemeli; ayar dosyasi disaridan (komut
satiri) degisince kisayollar ve genisletmeler sessizce yeniden yuklenir (FlexiKeyApp kurulmaz; gercek pencere yok).
Izleyici dosyayi kati okur: elle duzenlemedeki yazim hatasi ya da okunamayan dosya yedekten geri yuklenmez, karantinaya
alinmaz ve degisiklik tuketilmez (bir sonraki tur yeniden dener)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import json
import types
import unittest
from pathlib import Path
from unittest import mock

import _support
from _support import ROOT, capture_logs

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

from src.app import FlexiKeyApp
from src.gui.main_window import MainWindow
from src.utils import settings_manager as sm_module
from src.utils.settings_manager import SettingsManager, format_settings_warning

_APP = QApplication.instance() or QApplication([])
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class FakeHotkeyManager:
    def __init__(self):
        self.hotkeys, self.expansions, self.started = [], [], False

    def add_hotkey(self, shortcut, action_type, action_value, is_rich=False):
        self.hotkeys.append(shortcut)

    def add_expansion(self, trigger, replacement, is_rich=False):
        self.expansions.append(trigger)

    def start(self):
        self.started = True


class StartHotkeysIsolationTests(unittest.TestCase):
    def setUp(self):
        patcher, self.log_lines = capture_logs()
        patcher.start()
        self.addCleanup(patcher.stop)

    def _fake_app(self, settings):
        manager = FakeHotkeyManager()
        shown = []
        app = types.SimpleNamespace(
            settings_manager=types.SimpleNamespace(load_settings=lambda: settings),
            hotkey_manager=manager,
            _show_settings_warnings=lambda: shown.append(True),
        )
        return app, manager, shown

    def test_record_without_shortcut_does_not_stop_other_hotkeys(self):
        settings = {
            "hotkeys": [
                {"shortcut": "Ctrl+1", "action_type": "text", "action_value": "a"},
                {"action_type": "text", "action_value": "KeyError: shortcut yok"},
                {"shortcut": "Ctrl+2", "action_type": "text", "action_value": "b"},
            ],
            "expansions": [
                {"replacement": "trigger yok"},
                {"trigger": "mt", "replacement": "x"},
            ],
        }
        app, manager, shown = self._fake_app(settings)
        FlexiKeyApp._start_hotkeys(app)                 # eski kod burada KeyError ile olurdu
        self.assertEqual(manager.hotkeys, ["Ctrl+1", "Ctrl+2"])
        self.assertEqual(manager.expansions, ["mt"])
        self.assertTrue(manager.started)                # dinleyici yine de baslatildi
        self.assertEqual(shown, [True])
        self.assertTrue(any(level == "ERROR" for level, _ in self.log_lines))


class SettingsWarningTextTests(unittest.TestCase):
    def test_every_warning_kind_has_text_in_both_languages(self):
        details = {
            "corrupt_restored": r"C:\x\config.json.corrupt-1",
            "corrupt_defaults": r"C:\x\config.json.corrupt-1",
            "invalid_records": r"3|C:\x\config.json",
            "read_failed_backup": r"C:\x\config.json",
            "read_failed_defaults": r"C:\x\config.json",
            "external_corrupt": r"C:\x\config.json",
        }
        for lang in ("tr", "en"):
            for kind, detail in details.items():
                text = format_settings_warning(kind, detail, lang)
                self.assertNotIn("settings_warn_", text, (lang, kind))
                self.assertIn(r"C:\x\config.json", text, (lang, kind))

    def test_unknown_kind_falls_back_to_detail(self):
        self.assertEqual(format_settings_warning("yeni_tur", "ayrinti", "tr"), "ayrinti")


class ReloadManager(FakeHotkeyManager):
    """MainWindow.reload_items icin: kayitlar temizlenir ve yeniden eklenir."""

    def __init__(self):
        super().__init__()
        self.worker = types.SimpleNamespace(clear_expansions=lambda: self.expansions.clear())
        self.remote = None

    def add_hotkey(self, shortcut, action_type, action_value, is_rich=False, secret=False):
        self.hotkeys.append(shortcut)

    def clear_all(self):
        self.hotkeys.clear()

    def set_expand_in_remote_windows(self, enabled):
        self.remote = enabled


class SettingsWatchTests(unittest.TestCase):
    def setUp(self):
        patcher, self.log_lines = capture_logs()
        patcher.start()
        self.addCleanup(patcher.stop)

    def _app(self, answers, reload=None):
        """answers: read_external_change'in sirayla donecegi degerler (None: degisiklik yok, sozluk: yeni ayarlar)."""
        calls = []
        app = types.SimpleNamespace(
            settings_manager=types.SimpleNamespace(read_external_change=lambda: answers.pop(0) if answers else None),
            main_window=types.SimpleNamespace(reload_items=reload or (lambda settings: calls.append(("reload", settings)))),
            _show_settings_warnings=lambda: calls.append("warnings"),
        )
        return app, calls

    def test_an_external_change_reloads_the_items_once(self):
        fresh = {"hotkeys": [], "expansions": []}
        app, calls = self._app([None, fresh, None])
        for _ in range(3):
            FlexiKeyApp._on_settings_watch(app)
        self.assertEqual(calls, [("reload", fresh), "warnings"])
        self.assertIs(calls[0][1], fresh, "the strictly read settings are passed on, not read again")

    def test_a_failing_reload_is_logged_and_the_watch_goes_on(self):
        def broken(settings):
            raise RuntimeError("boom")

        app, calls = self._app([{"hotkeys": []}], reload=broken)
        FlexiKeyApp._on_settings_watch(app)
        self.assertEqual(calls, ["warnings"])
        self.assertTrue(any(level == "ERROR" for level, _ in self.log_lines))

        def failing():
            raise OSError("stat")

        app.settings_manager.read_external_change = failing
        FlexiKeyApp._on_settings_watch(app)   # sessizce bir sonraki tura kalir
        self.assertEqual(calls, ["warnings"])

    def test_hotkeys_start_the_watch_before_loading(self):
        order = []
        manager = FakeHotkeyManager()
        app = types.SimpleNamespace(
            settings_manager=types.SimpleNamespace(load_settings=lambda: order.append("load") or {"hotkeys": []}),
            hotkey_manager=manager, _show_settings_warnings=lambda: None,
            _watch_settings_file=lambda: order.append("watch"),
        )
        FlexiKeyApp._start_hotkeys(app)
        self.assertEqual(order, ["watch", "load"])
        self.assertTrue(manager.started)

    def test_the_watch_timer(self):
        ticks = []
        app = types.SimpleNamespace(app=_APP, SETTINGS_WATCH_MS=FlexiKeyApp.SETTINGS_WATCH_MS,
                                    _on_settings_watch=lambda: ticks.append(1))
        FlexiKeyApp._watch_settings_file(app)
        timer = app._settings_watch
        self.addCleanup(timer.stop)
        self.assertIsInstance(timer, QTimer)
        self.assertEqual((timer.interval(), timer.isActive()), (1000, True))
        FlexiKeyApp._watch_settings_file(app)
        self.assertIs(app._settings_watch, timer, "started once")

    def test_reload_items_registers_everything_quietly(self):
        settings = {"hotkeys": [{"shortcut": "Ctrl+1", "action_type": "text", "action_value": "a"},
                                {"shortcut": "Ctrl+2", "action_type": "text", "action_value": "b", "enabled": False}],
                    "expansions": [{"trigger": "/a", "replacement": "x"}], "expand_in_remote_windows": True}
        manager = ReloadManager()
        manager.hotkeys, manager.expansions = ["Ctrl+9"], ["/old"]
        lists = []
        loads = []
        window = types.SimpleNamespace(
            hotkey_manager=manager,
            settings_manager=types.SimpleNamespace(load_settings=lambda: loads.append(1) or settings),
            load_hotkeys=lambda settings=None: lists.append(("hotkeys", settings)),
            load_expansions=lambda settings=None: lists.append(("expansions", settings)),
            notification_manager=mock.Mock(),
        )
        window._apply_remote_expand_setting = lambda s=None: MainWindow._apply_remote_expand_setting(window, s)
        MainWindow.reload_items(window, settings)   # izleyici: kati okunmus ayarlar
        self.assertEqual((manager.hotkeys, manager.expansions, manager.remote), (["Ctrl+1"], ["/a"], True))
        self.assertEqual(lists, [("hotkeys", settings), ("expansions", settings)])
        self.assertEqual(loads, [], "the watcher's settings are used as they are: the file is not read again")
        self.assertEqual(window.notification_manager.mock_calls, [], "no notification")
        window.hotkeys_suspended = True   # tepsi: "Tum Kisayollari Devre Disi Birak"
        MainWindow.reload_items(window)
        self.assertEqual((manager.hotkeys, manager.expansions), ([], ["/a"]), "suspended hotkeys stay off")
        self.assertEqual(loads, [1], "without settings the file is read")

    def test_tray_disable_all_marks_the_window_and_reload_configuration_ends_it(self):
        from src.gui.tray_manager import TrayManager

        window = types.SimpleNamespace(settings_manager=types.SimpleNamespace(load_settings=lambda: {}))
        tray = types.SimpleNamespace(hotkey_manager=ReloadManager(), main_window=window, show_message=lambda *a: None)
        TrayManager.disable_all_hotkeys(tray)
        self.assertIs(window.hotkeys_suspended, True)
        manager = ReloadManager()
        window = types.SimpleNamespace(
            hotkey_manager=manager, hotkeys_suspended=True, load_data=lambda: None, lang="tr",
            settings_manager=types.SimpleNamespace(load_settings=lambda: {"hotkeys": [
                {"shortcut": "Ctrl+1", "action_type": "text", "action_value": "a"}]}),
            notification_manager=mock.Mock(),
        )
        MainWindow.reload_settings(window)
        self.assertEqual((window.hotkeys_suspended, manager.hotkeys), (False, ["Ctrl+1"]))

    def test_a_change_from_the_command_line_reaches_the_watch(self):
        tmp = tempfile.mkdtemp(prefix="fk-watch-")
        self.addCleanup(shutil.rmtree, tmp, True)
        config = os.path.join(tmp, "FlexiKey", "config.json")
        os.makedirs(os.path.dirname(config))
        manager = SettingsManager(settings_path=config)
        manager.save_settings(manager.load_settings())
        manager.consume_external_change()
        calls = []
        app = types.SimpleNamespace(settings_manager=manager, _show_settings_warnings=lambda: None,
                                    main_window=types.SimpleNamespace(reload_items=lambda s: calls.append("reload")))
        FlexiKeyApp._on_settings_watch(app)
        manager.update(theme="dark")   # pencerenin kendi kaydi
        FlexiKeyApp._on_settings_watch(app)
        self.assertEqual(calls, [])
        env = dict(os.environ, APPDATA=tmp, LOCALAPPDATA=tmp, TEMP=tmp, TMP=tmp)
        proc = subprocess.run([sys.executable, "-B", str(ROOT / "main.py"), "--cli", "add-expansion", "--trigger", "/cli",
                               "--text", "komut satirindan"], capture_output=True, timeout=120, env=env,
                              stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        FlexiKeyApp._on_settings_watch(app)
        FlexiKeyApp._on_settings_watch(app)
        self.assertEqual(calls, ["reload"])
        self.assertEqual([e["trigger"] for e in manager.load_settings()["expansions"]], ["/cli"])


class StrictWatchTests(unittest.TestCase):
    """Gercek SettingsManager + gecici dosya: dosyayi "elle" (bu surecin kayit yolu disindan) degistirip izleyicinin bir
    turunu calistirir."""

    def setUp(self):
        patcher, self.log_lines = capture_logs()
        patcher.start()
        self.addCleanup(patcher.stop)
        SettingsManager.pop_warnings()
        tmp = Path(tempfile.mkdtemp(prefix="fk-strict-watch-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.folder = tmp / "FlexiKey"
        self.folder.mkdir()
        self.config = self.folder / "config.json"
        self.manager = SettingsManager(settings_path=str(self.config))
        data = self.manager.load_settings()
        data.update(expansions=[{"trigger": "/v1", "replacement": "bir", "enabled": True, "is_rich": False}])
        self.manager.save_settings(data)
        data["expansions"].append({"trigger": "/v2", "replacement": "iki", "enabled": True, "is_rich": False})
        self.manager.save_settings(data)   # .bak = /v1, dosya = /v1 + /v2
        self.manager.consume_external_change()
        self.reloads, self.warnings = [], []
        self.app = types.SimpleNamespace(
            settings_manager=self.manager, _show_settings_warnings=lambda: None,
            _show_settings_warning=lambda kind, detail: self.warnings.append((kind, detail)),
            main_window=types.SimpleNamespace(reload_items=lambda s: self.reloads.append(
                [e["trigger"] for e in s["expansions"]])),
        )
        self.app._on_unreadable_settings_change = \
            lambda exc: FlexiKeyApp._on_unreadable_settings_change(self.app, exc)

    def tick(self, times=1):
        for _ in range(times):
            FlexiKeyApp._on_settings_watch(self.app)

    def hand_edit(self, text: str):
        self.config.write_bytes(text.encode("utf-8"))

    def files(self):
        return sorted(p.name for p in self.folder.iterdir())

    def test_a_typo_is_neither_restored_from_the_backup_nor_quarantined_and_is_retried(self):
        broken = json.dumps({"expansions": [{"trigger": "/v1", "replacement": "bir"},
                                            {"trigger": "/v2", "replacement": "iki"},
                                            {"trigger": "/v3", "replacement": "uc"}]})[:-1] + ",}"  # JSON hatasi
        self.hand_edit(broken)
        before = self.config.read_bytes()
        self.tick()
        self.assertEqual(self.reloads, [], "nothing is reloaded from a file that cannot be parsed")
        self.assertEqual(self.config.read_bytes(), before, "the hand-edited file is left exactly as it is")
        self.assertEqual(self.files(), ["config.json", "config.json.bak"], "no .corrupt-* copy, no restore")
        self.assertEqual(self.warnings, [], "a half-written file is not reported on the first tick")
        self.tick(3)
        self.assertEqual(self.warnings, [("external_corrupt", str(self.config))], "one quiet warning for this state")
        self.assertEqual(SettingsManager.pop_warnings(), [], "no recovery warnings either")
        self.hand_edit(broken.replace(",}", "}"))   # kullanici hatayi duzeltti
        self.tick()
        self.assertEqual(self.reloads, [["/v1", "/v2", "/v3"]], "the fixed file is loaded, with the latest change")
        self.tick()
        self.assertEqual(len(self.reloads), 1, "consumed once it could be read")
        self.hand_edit("{ yine bozuk")
        self.tick(2)
        self.assertEqual(len(self.warnings), 2, "a new broken state gets its own single warning")

    def test_an_unreadable_file_is_not_replaced_by_the_backup_and_is_retried(self):
        self.hand_edit(json.dumps({"expansions": [{"trigger": "/elle", "replacement": "x"}]}))
        with mock.patch.object(sm_module, "_read_config_file", side_effect=PermissionError("kilitli")) as read:
            self.tick(3)
        self.assertTrue(read.called)
        self.assertEqual(self.reloads, [], "the one-save-old backup is not loaded")
        self.assertEqual(self.warnings, [], "a locked file is only retried, not reported")
        self.tick()
        self.assertEqual(self.reloads, [["/elle"]], "the change was not consumed while the file was unreadable")

    def test_a_deleted_file_reloads_nothing_until_it_is_back(self):
        saved = self.config.read_bytes()
        self.config.unlink()
        self.tick(2)
        self.assertEqual((self.reloads, self.warnings), ([], []))
        self.assertFalse(self.config.exists(), "the watcher never recreates the file")
        self.config.write_bytes(saved.replace(b"/v2", b"/v9"))
        self.tick()
        self.assertEqual(self.reloads, [["/v1", "/v9"]])


if __name__ == "__main__":
    unittest.main()
