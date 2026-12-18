"""Yeni ayarlar ve kayıt alanları geriye uyumlu: eski config.json olduğu gibi yüklenir ve eskisi gibi çalışır; yeni
alanlar (case / immediate / dynamic, excluded_apps, search_hotkey) doğrulanır, kaydedilir, dışa/içe aktarılır ve komut
satırında görünür. Qt yok."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import _support  # noqa: F401
from _support import capture_logs

import test_cli as cli_tests
from src.utils import settings_manager as smod
from src.utils.settings_manager import (
    DEFAULT_SEARCH_HOTKEY, SettingsManager, expansion_options, new_expansion_record, normalize_excluded_apps,
    option_fields, prepare_import, valid_search_hotkey,
)

OLD_CONFIG = {          # 1.0.22 biçimi: yeni anahtarların hiçbiri yok
    "language": "tr", "theme": "dark", "accent": "cyan", "start_minimized": True, "show_notifications": True,
    "expand_in_remote_windows": False,
    "hotkeys": [],
    "expansions": [
        {"trigger": "tt", "replacement": "Tarih: {{tarih}}", "enabled": True, "is_rich": False},
        {"trigger": "imza", "replacement": "Saygılarımla", "enabled": True, "is_rich": False},
    ],
}


class Base(unittest.TestCase):
    def setUp(self):
        patcher, self.log_lines = capture_logs()
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tmp = Path(tempfile.mkdtemp(prefix="fk-exp-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = self.tmp / "config.json"

    def manager(self, data=None) -> SettingsManager:
        if data is not None:
            self.path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return SettingsManager(settings_path=str(self.path))


class MigrationTests(Base):
    def test_old_config_loads_unchanged_with_new_defaults(self):
        settings = self.manager(OLD_CONFIG).load_settings()
        self.assertEqual(settings["expansions"], OLD_CONFIG["expansions"], "records are not rewritten")
        self.assertEqual(settings["excluded_apps"], [])
        self.assertEqual(settings["search_hotkey"], DEFAULT_SEARCH_HOTKEY)
        for record in settings["expansions"]:
            self.assertTrue(expansion_options(record).is_default, record["trigger"])

    def test_old_records_still_behave_the_old_way(self):
        """Eski kayıttaki "{{tarih}}" metin olarak yazılır; büyük harfli yazılış genişlemez (eski davranış)."""
        from src.core.input_backend import WindowsKeyboardBackend
        import test_flex_expansion as flex

        kb = flex.FakeKeyboard()
        backend = WindowsKeyboardBackend(keyboard_module=kb)
        from src.core.hotkey_manager import HotkeyManager
        manager = HotkeyManager(backend=backend)
        manager.worker.running = True
        manager.worker.foreground_remote_client = lambda: ""
        manager.worker.foreground_exe_name = lambda: "notepad.exe"
        counts = smod.register_saved_items(self.manager(OLD_CONFIG).load_settings(), manager)
        self.assertEqual(counts["expansions"], 2)
        self.assertEqual(kb.hooks, [], "old records need no dispatcher")
        kb.word_listeners["tt"]()
        self.assertEqual(kb.writes, ["\b\b\bTarih: {{tarih}}"])
        self.assertNotIn("İmza", kb.word_listeners)

    def test_saving_keeps_old_records_free_of_new_keys(self):
        manager = self.manager(OLD_CONFIG)
        settings = manager.load_settings()
        settings["theme"] = "light"
        self.assertTrue(manager.save_settings(settings))
        stored = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(stored["expansions"], OLD_CONFIG["expansions"])

    def test_broken_new_settings_fall_back_to_defaults(self):
        data = dict(OLD_CONFIG, excluded_apps="code.exe", search_hotkey="q")
        settings = self.manager(data).load_settings()
        self.assertEqual((settings["excluded_apps"], settings["search_hotkey"]), ([], DEFAULT_SEARCH_HOTKEY))
        data = dict(OLD_CONFIG, excluded_apps=["Code.EXE", r"C:\Games\Oyun.exe", "code.exe", 5, "", "a|b"],
                    search_hotkey="")
        settings = self.manager(data).load_settings()
        self.assertEqual((settings["excluded_apps"], settings["search_hotkey"]), (["code.exe", "oyun.exe"], ""))

    def test_new_fields_survive_a_save_and_load_and_an_older_reader_ignores_them(self):
        manager = self.manager(OLD_CONFIG)
        manager.add_expansion("/not", "{{tarih}} {{imleç}}", adapt_case=True, immediate=True)
        settings = manager.load_settings()
        record = settings["expansions"][-1]
        self.assertEqual({k: record[k] for k in ("case", "immediate", "dynamic")},
                         {"case": "adapt", "immediate": True, "dynamic": True})
        # eski sürümün kaydı temizleme yolu (bilinmeyen alanları korur ya da yok sayar): kayıt geçerli kalır
        self.assertIsNone(smod.validate_expansion_record(record))


class RecordTests(unittest.TestCase):
    def test_new_record_options(self):
        self.assertNotIn("case", new_expansion_record("imza", "x"))
        self.assertEqual(new_expansion_record("imza", "x", adapt_case=True)["case"], "adapt")
        self.assertNotIn("case", new_expansion_record("İmza", "x", adapt_case=True), "capital trigger: no adapt")
        self.assertNotIn("case", new_expansion_record("imza", "<b>x</b>", is_rich=True, adapt_case=True))
        secret = new_expansion_record("pw", "{{tarih}}", is_secret=True, adapt_case=True)
        self.assertNotIn("case", secret)
        self.assertNotIn("dynamic", secret, "secrets never use variables")
        self.assertTrue(new_expansion_record("t", "{{saat}}")["dynamic"])
        self.assertNotIn("dynamic", new_expansion_record("t", "{{saat}}", dynamic=False))
        self.assertNotIn("dynamic", new_expansion_record("t", "{x}"))
        self.assertTrue(new_expansion_record("t", "x", immediate=True)["immediate"])

    def test_invalid_option_values_are_ignored(self):
        record = {"trigger": "imza", "replacement": "x", "case": "weird", "immediate": "yes", "dynamic": 1}
        self.assertTrue(expansion_options(record).is_default)
        self.assertEqual(option_fields(record), {})
        self.assertTrue(expansion_options("bozuk").is_default)

    def test_excluded_apps_and_search_hotkey_validation(self):
        self.assertEqual(normalize_excluded_apps(["A.exe", "a.EXE", "C:/x/B.exe", None, "c?.exe"]), ["a.exe", "b.exe"])
        self.assertEqual(normalize_excluded_apps("a.exe"), [])
        self.assertEqual(len(normalize_excluded_apps([f"p{i}.exe" for i in range(500)])), smod.MAX_EXCLUDED_APPS)
        for good in ("", "ctrl+alt+space", "win+shift+k", "Ctrl+Space"):
            self.assertTrue(valid_search_hotkey(good), good)
        for bad in ("space", "ctrl+alt", "ctrl+a+b", None, 5, "x" * 70):
            self.assertFalse(valid_search_hotkey(bad), bad)


class ImportExportTests(unittest.TestCase):
    def test_import_keeps_valid_options_and_drops_invalid_ones(self):
        imported = {"expansions": [
            {"trigger": "imza", "replacement": "{{tarih}}", "enabled": True, "is_rich": False, "case": "adapt",
             "immediate": True, "dynamic": True},
            {"trigger": "b", "replacement": "x", "enabled": True, "is_rich": False, "case": "upper",
             "immediate": "evet"},
        ]}
        plan = prepare_import(imported, {"expansions": True})
        first, second = plan["expansions"]
        self.assertEqual({k: first.get(k) for k in ("case", "immediate", "dynamic")},
                         {"case": "adapt", "immediate": True, "dynamic": True})
        self.assertFalse({"case", "immediate", "dynamic"} & set(second))

    def test_behavior_group_brings_the_new_settings(self):
        imported = {"excluded_apps": ["Code.exe", "code.exe"], "search_hotkey": "ctrl+shift+space"}
        plan = prepare_import(imported, {"behavior": True})
        self.assertEqual(plan["updates"], {"excluded_apps": ["code.exe"], "search_hotkey": "ctrl+shift+space"})
        plan = prepare_import({"excluded_apps": "x", "search_hotkey": "space"}, {"behavior": True})
        self.assertEqual(plan["updates"], {})
        self.assertEqual(sorted(plan["rejected"]), ["excluded_apps", "search_hotkey"])
        self.assertEqual(prepare_import(imported, {"behavior": False})["updates"], {})

    def test_export_keeps_the_option_fields(self):
        record = new_expansion_record("imza", "{{tarih}}", adapt_case=True)
        self.assertEqual(smod.exportable_records([record], False), [record])


class CliTests(cli_tests.SandboxTestCase):
    def test_add_expansion_options(self):
        self.seed()
        code, lines = cli_tests.run_cli("add-expansion", "--trigger", "/bugun", "--text", "{{tarih:d MMMM yyyy}}",
                                        "--immediate", "--case", "exact")
        self.assertEqual(code, 0, lines)
        item = cli_tests.final(lines)["item"]
        self.assertEqual((item["case"], item["immediate"], item["variables"]), ("exact", True, True))
        record = self.stored()["expansions"][-1]
        self.assertEqual((record.get("case"), record.get("immediate"), record.get("dynamic")), (None, True, True))

    def test_no_variables_keeps_braces_literal_and_capital_triggers_never_adapt(self):
        self.seed()
        code, lines = cli_tests.run_cli("add-expansion", "--trigger", "Ab", "--text", "{{pano}}", "--no-variables")
        self.assertEqual(code, 0, lines)
        item = cli_tests.final(lines)["item"]
        self.assertEqual((item["case"], item["variables"]), ("exact", False))

    def test_list_reports_the_options_and_rejects_a_bad_case(self):
        self.seed(expansions=[new_expansion_record("imza", "{{tarih}}", adapt_case=True, immediate=True)])
        code, lines = cli_tests.run_cli("list", "--kind", "expansions")
        self.assertEqual(code, 0)
        item = cli_tests.final(lines)["items"][0]
        self.assertEqual((item["case"], item["immediate"], item["variables"]), ("adapt", True, True))
        code, _lines = cli_tests.run_cli("add-expansion", "--trigger", "x", "--text", "y", "--case", "upper")
        self.assertEqual(code, 2)

    def test_import_through_the_cli_keeps_the_options(self):
        self.seed()
        source = self.tmp / "work" / "in.json"
        source.write_text(json.dumps({"expansions": [new_expansion_record("imza", "{{saat}}", adapt_case=True)]}),
                          encoding="utf-8")
        code, lines = cli_tests.run_cli("import", str(source))
        self.assertEqual(code, 0, lines)
        record = self.stored()["expansions"][-1]
        self.assertEqual((record.get("case"), record.get("dynamic")), ("adapt", True))


if __name__ == "__main__":
    unittest.main()
