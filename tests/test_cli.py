"""Komut satiri (--cli): arguman ayristirma, JSON satirlari, cikis kodlari ve list / add-expansion / remove / export /
import / status komutlari.

Qt yuklenmez, pencere acilmaz, QApplication olusturulmaz (bu dosya kilitsiz calisabilir). Her test kendi gecici
APPDATA / LOCALAPPDATA / TEMP klasorunu kullanir: kullanicinin gercek FlexiKey ayarlarina dokunulmaz. Gizli ogelerin
degerleri hicbir ciktida gorunmemeli; diske DPAPI ile sifreli yazilmali.

Alt surec testleri `main.py --cli` girisini borulu stdout ile calistirir ve CLI dalinda hicbir PyQt6 modulunun, klavye
kancasi / kisayol / pano modullerinin, Katilimsiz kurulum / guncelleme / tek kopya modullerinin yuklenmedigini dogrular.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import _support  # noqa: F401  (proje koku, gunluk klasoru, kayit defteri korumasi)
from _support import ROOT, capture_logs

from src import cli
from src.utils import cli_io, secret_store, settings_manager
from src.utils.cli_io import Command, CliUsageError, ListWriter, Option, parse_args
from src.utils.settings_manager import SettingsManager, SettingsUnavailable

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SECRET = "Gizli!Parola 42 "      # sondaki bosluk da degerin parcasi (gizli deger kirpilmaz)
SECRET2 = "ikinci-sifre-77"
MASK = "\u2022" * 8


def run_cli(*argv: str) -> tuple[int, list[dict]]:
    writer = ListWriter()
    code = cli.main(list(argv), writer=writer)
    return code, writer.lines


def final(lines: list[dict]) -> dict:
    return lines[-1]


def _hk(shortcut, value="metin", action="text", secret=False, enabled=True, rich=False):
    record = {"shortcut": shortcut, "action_type": action, "action_value": value, "enabled": enabled,
              "is_rich": rich}
    if secret:
        record["is_secret"] = True
    return record


def _exp(trigger, value="uzun metin", secret=False, enabled=True, rich=False):
    record = {"trigger": trigger, "replacement": value, "enabled": enabled, "is_rich": rich}
    if secret:
        record["is_secret"] = True
    return record


class SandboxTestCase(unittest.TestCase):
    """Gecici kullanici klasorleri; ayar dosyasi yolu = %APPDATA%\\FlexiKey\\config.json (CLI'nin buldugu)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fk-cli-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for name in ("roaming", "local", "temp", "work"):
            (self.tmp / name).mkdir()
        env = mock.patch.dict(os.environ, {"APPDATA": str(self.tmp / "roaming"), "LOCALAPPDATA": str(self.tmp / "local"),
                                           "TEMP": str(self.tmp / "temp"), "TMP": str(self.tmp / "temp")})
        env.start()
        self.addCleanup(env.stop)
        legacy = mock.patch.object(cli, "_legacy_settings", return_value=None)  # proje kokundeki config.json'a bakma
        legacy.start()
        self.addCleanup(legacy.stop)
        reads = mock.patch.object(cli, "_STDIN_READS", [])  # her testin kendi stdin okuma kaydi: sira bagimsiz
        reads.start()
        self.addCleanup(reads.stop)
        patcher, self.log_lines = capture_logs()
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = self.tmp / "roaming" / "FlexiKey" / "config.json"
        self.assertEqual(cli._settings_path(), str(self.config))

    def seed(self, hotkeys=(), expansions=(), **extra) -> SettingsManager:
        self.config.parent.mkdir(parents=True, exist_ok=True)
        manager = SettingsManager(settings_path=str(self.config))
        data = manager.load_settings()
        data.update(extra, hotkeys=list(hotkeys), expansions=list(expansions))
        self.assertTrue(manager.save_settings(data))
        return manager

    def stored(self) -> dict:
        return SettingsManager(settings_path=str(self.config)).load_settings()

    def raw(self) -> str:
        return self.config.read_text(encoding="utf-8")

    def listing(self, folder: Path) -> list[str]:
        return sorted(str(p.relative_to(folder)).replace("\\", "/") for p in folder.rglob("*") if p.is_file())

    def assertNoSecretIn(self, lines: list[dict], *secrets: str) -> None:
        text = json.dumps(lines, ensure_ascii=False) + "".join(cli_io._encode_line(line) or "" for line in lines)
        for value in secrets or (SECRET, SECRET.strip(), SECRET2):
            self.assertNotIn(value, text)


def _cmd(**kw) -> Command:
    def count(text):
        value = int(text)
        if not 1 <= value <= 9:
            raise ValueError("expected 1-9")
        return value

    options = [
        Option("--mode", "m", "NAME", ("a", "b"), "a"),
        Option("--count", "c", "N", convert=count),
        Option("--flag", "f"),
    ]
    base = dict(name="demo", summary="s", handler=lambda ctx: {}, arguments="<x>...", min_args=1, max_args=None,
                options=options)
    base.update(kw)
    return Command(**base)


# --------------------------------------------------------------------------------------------- ayristirma
class ParseArgsTests(unittest.TestCase):
    def test_options_before_and_after_positionals_and_inline_values(self):
        p = parse_args(_cmd(), ["--mode", "B", "x", "--count=3", "y", "--flag"])
        self.assertEqual(p.args, ["x", "y"])
        self.assertEqual(p.opts, {"mode": "b", "count": 3, "flag": True})

    def test_defaults_double_dash_and_repeats(self):
        self.assertEqual(parse_args(_cmd(), ["x"]).opts, {"mode": "a", "count": None, "flag": False})
        self.assertEqual(parse_args(_cmd(), ["--", "--mode", "-x"]).args, ["--mode", "-x"])
        self.assertEqual(parse_args(_cmd(), ["x", "--count", "2", "--count", "5"]).opts["count"], 5)

    def test_errors_have_codes_and_exit_code_two(self):
        cases = {
            "unknown_option": ["x", "--nope"],
            "missing_value": ["x", "--count"],
            "invalid_value": ["x", "--mode", "c"],
            "missing_argument": [],
        }
        for code, tokens in cases.items():
            with self.subTest(code=code), self.assertRaises(CliUsageError) as caught:
                parse_args(_cmd(), tokens)
            self.assertEqual((caught.exception.code, caught.exception.exit_code), (code, 2))
        for tokens in (["x", "--count", "0"], ["x", "--flag=yes"]):
            with self.assertRaises(CliUsageError) as caught:
                parse_args(_cmd(), tokens)
            self.assertEqual(caught.exception.code, "invalid_value")

    def test_empty_option_value_is_missing(self):
        for tokens in (["x", "--mode="], ["x", "--mode", ""], ["x", "--count", "  "], ["x", "--result="],
                       ["x", "--count", "--flag"]):
            with self.subTest(tokens=tokens), self.assertRaises(CliUsageError) as caught:
                parse_args(_cmd(), tokens)
            self.assertEqual(caught.exception.code, "missing_value")

    def test_extra_arguments_are_counted_never_echoed(self):
        """Fazla argüman yanlış yere yazılmış bir parola olabilir: hata iletisinde yalnızca sayısı geçer."""
        for command, tokens, count in ((_cmd(max_args=1), ["x", "Gizli!Parola"], 2),
                                       (_cmd(min_args=0, max_args=0, arguments=""), ["Gizli!Parola", "y", "z"], 3)):
            with self.subTest(tokens=tokens), self.assertRaises(CliUsageError) as caught:
                parse_args(command, tokens)
            self.assertEqual(caught.exception.code, "too_many_arguments")
            self.assertNotIn("Gizli", caught.exception.message)
            self.assertIn(f"(got {count})", caught.exception.message)

    def test_argument_count_limits_help_and_result(self):
        with self.assertRaises(CliUsageError) as caught:
            parse_args(_cmd(max_args=1), ["x", "y"])
        self.assertEqual(caught.exception.code, "too_many_arguments")
        self.assertTrue(parse_args(_cmd(), ["--help"]).want_help)
        self.assertEqual(parse_args(_cmd(), ["x", "--result", "r.json"]).result_path, "r.json")
        self.assertEqual(parse_args(_cmd(), ["x", "--out=o.json"]).result_path, "o.json", "--out = --result here")
        own_out = _cmd(options=[Option("--out", "file", "FILE")])
        p = parse_args(own_out, ["x", "--out", "D"])
        self.assertEqual((p.opts["out"], p.result_path), ("D", None), "a command's own --out wins")


# --------------------------------------------------------------------------------------------- JSON sekli
class ResultShapeTests(SandboxTestCase):
    def assertSingleResult(self, lines: list[dict]) -> dict:
        results = [line for line in lines if "ok" in line]
        self.assertEqual(len(results), 1, lines)
        self.assertIs(lines[-1], results[0], "the result is the last line")
        for line in lines[:-1]:
            self.assertEqual(line.get("event"), "progress", line)
        return results[0]

    def test_version_matches_the_update_checker_without_importing_it(self):
        import re

        source = (ROOT / "src" / "utils" / "updater.py").read_text(encoding="utf-8")
        expected = re.search(r'CURRENT_VERSION = "([^"]+)"', source).group(1)
        code, lines = run_cli("version")
        self.assertEqual((code, lines), (0, [{"ok": True, "command": "version", "app": "FlexiKey",
                                              "version": expected}]))
        import builtins

        real_import = builtins.__import__

        def guarded(name, *args, **kwargs):
            if name.endswith("updater"):
                raise AssertionError("the updater (and Qt) must not be imported for the version")
            return real_import(name, *args, **kwargs)

        with mock.patch.dict(sys.modules), mock.patch("builtins.__import__", guarded):
            sys.modules.pop("src.utils.updater", None)
            self.assertEqual(cli._version.__wrapped__(), expected)
            self.assertNotIn("src.utils.updater", sys.modules)

    def test_version_falls_back_to_importing_the_update_checker(self):
        fake = mock.Mock()
        fake.UpdateChecker.CURRENT_VERSION = "9.8.7"
        with mock.patch("importlib.util.find_spec", side_effect=ImportError("x")), \
                mock.patch.dict(sys.modules, {"src.utils.updater": fake}):
            self.assertEqual(cli._version.__wrapped__(), "9.8.7")

    def test_help_describes_every_command_option_and_example(self):
        code, lines = run_cli("help")
        self.assertEqual(code, 0)
        info = self.assertSingleResult(lines)
        self.assertEqual(set(info["exit_codes"]), {"0", "1", "2"})
        names = [c["name"] for c in info["commands"]]
        self.assertEqual(names, ["list", "add-expansion", "remove", "export", "import", "status", "help", "version"])
        for command in info["commands"]:
            self.assertTrue(command["summary"])
            self.assertTrue(command["examples"], command["name"])
            for opt in command["options"]:
                self.assertTrue(opt["name"].startswith("--") and opt["help"])
        options = {c["name"]: {o["name"]: o for o in c["options"]} for c in info["commands"]}
        self.assertEqual(set(options["add-expansion"]), {"--trigger", "--text", "--text-stdin", "--secret", "--case",
                                                         "--immediate", "--no-variables"})
        self.assertEqual(options["add-expansion"]["--case"]["choices"], ["adapt", "exact"])
        self.assertEqual(options["list"]["--kind"]["choices"], ["expansions", "hotkeys"])
        self.assertNotIn("value", options["add-expansion"]["--secret"], "a flag takes no value")
        self.assertEqual(set(options["import"]), {"--allow-risky"})
        self.assertTrue(info["syntax"].startswith("FlexiKey.exe --cli"))
        self.assertTrue(any("--text-stdin" in note for note in info["notes"]))

    def test_help_for_one_command(self):
        for argv in (("help", "remove"), ("remove", "--help")):
            code, lines = run_cli(*argv)
            self.assertEqual((code, [c["name"] for c in final(lines)["commands"]]), (0, ["remove"]))
        code, lines = run_cli("help", "nope")
        self.assertEqual((code, final(lines)["error"]["code"]), (2, "unknown_command"))

    def test_errors_are_one_json_line_with_exit_code(self):
        self.seed()
        cases = [
            ((), 2, "missing_command"),
            (("bogus",), 2, "unknown_command"),
            (("version", "x"), 2, "too_many_arguments"),
            (("list", "--kind", "macros"), 2, "invalid_value"),
            (("list", "--frobnicate"), 2, "unknown_option"),
            (("import",), 2, "missing_argument"),
            (("import", str(self.tmp / "missing.json")), 2, "path_not_found"),
            (("remove",), 2, "missing_option"),
            (("remove", "--id", "macro:x"), 2, "invalid_value"),
            (("export",), 2, "missing_option"),
        ]
        for argv, exit_code, error in cases:
            with self.subTest(argv=argv):
                code, lines = run_cli(*argv)
                result = self.assertSingleResult(lines)
                self.assertEqual((code, result["ok"], result["error"]["code"]), (exit_code, False, error))
                self.assertTrue(result["error"]["message"])

    def test_a_stray_argument_is_not_in_the_output(self):
        self.seed()
        for argv in (("version", SECRET2), ("list", SECRET2), ("import", "a.json", SECRET2)):
            with self.subTest(argv=argv):
                code, lines = run_cli(*argv)
                self.assertEqual((code, final(lines)["error"]["code"]), (2, "too_many_arguments"))
                self.assertNoSecretIn(lines, SECRET2)

    def test_result_file_holds_the_same_object_and_works_next_to_export_out(self):
        self.seed(expansions=[_exp("/a")])
        target = self.tmp / "work" / "r.json"
        code, lines = run_cli("list", "--result", str(target))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), final(lines))
        exported = self.tmp / "work" / "e.json"
        code, lines = run_cli("export", "--out", str(exported), "--result", str(target))
        self.assertEqual(code, 0, lines)
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), final(lines))
        self.assertEqual(json.loads(exported.read_text(encoding="utf-8"))["expansions"][0]["trigger"], "/a")
        self.assertEqual(sorted(p.name for p in (self.tmp / "work").iterdir()), ["e.json", "r.json"])

    def test_result_file_for_failures_and_bad_result_paths(self):
        target = self.tmp / "work" / "fail.json"
        code, _ = run_cli("list", "--result", str(target))
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["error"]["code"], "settings_not_initialized")
        for bad in (self.tmp / "no" / "such" / "r.json", self.tmp / "work"):
            code, lines = run_cli("version", "--result", str(bad))
            self.assertEqual((code, final(lines)["error"]["code"]), (2, "invalid_value"))

    def test_unexpected_exception_becomes_internal_error(self):
        with mock.patch.object(cli, "_status", side_effect=RuntimeError("boom")), \
                mock.patch.object(cli, "_log_internal_error") as logged:
            code, lines = run_cli("status")
        self.assertEqual((code, final(lines)["error"]), (1, {"code": "internal_error", "message": "RuntimeError: boom"}))
        logged.assert_called_once()

    @unittest.skipUnless(hasattr(__import__("signal"), "SIGBREAK"), "Windows only")
    def test_ctrl_break_cancels_with_a_result_line(self):
        import signal

        before = signal.getsignal(signal.SIGBREAK)

        def interrupted(ctx):
            signal.raise_signal(signal.SIGBREAK)
            time.sleep(5)
            return {"never": True}

        with mock.patch.object(cli, "_status", side_effect=interrupted):
            code, lines = run_cli("status")
        self.assertEqual((code, final(lines)["error"]["code"]), (1, "cancelled"))
        self.assertIs(signal.getsignal(signal.SIGBREAK), before, "the previous handler is restored")

    def _run_with_launcher(self, image_path: str, started_before: bool = True):
        """Tek dosya exe benzetimi: ust surec (baslatici) 0.2 sn sonra biter."""

        class FakeK32:
            def WaitForSingleObject(self, handle, ms):
                time.sleep(0.2)
                return 0

            def CloseHandle(self, handle):
                return True

        class FakeApi:
            k32 = FakeK32()

            def parent_map(self):
                return {os.getpid(): 4242}

            def open_process(self, pid):
                return 7

            def image_path(self, handle):
                return image_path

            def started_before(self, older, newer):
                return started_before

        def slow(ctx):
            for _ in range(30):
                time.sleep(0.1)
            return {"finished": True}

        t0 = time.time()
        with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(cli_io, "_Win32", FakeApi), \
                mock.patch.object(cli, "_status", side_effect=slow):
            code, lines = run_cli("status")
        return code, lines, time.time() - t0

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_killed_onefile_launcher_cancels_the_run(self):
        with mock.patch.object(cli_io, "_remove_extraction_dir_after_exit") as cleanup:
            code, lines, elapsed = self._run_with_launcher(sys.executable)
        self.assertEqual((code, final(lines)["error"]["code"]), (1, "cancelled"))
        self.assertLess(elapsed, 2.5)
        cleanup.assert_called_once_with()

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_other_parent_processes_are_not_watched(self):
        code, lines, _ = self._run_with_launcher(os.path.join(os.environ.get("SystemRoot", "C:\\Windows"),
                                                              "explorer.exe"))
        self.assertEqual((code, final(lines)), (0, {"ok": True, "command": "status", "finished": True}))

    def test_extraction_cleanup_only_touches_a_meipass_folder(self):
        other = self.tmp / "data"
        other.mkdir()
        with mock.patch.object(sys, "_MEIPASS", str(other), create=True), \
                mock.patch("subprocess.Popen", side_effect=AssertionError("must not run")):
            cli_io._remove_extraction_dir_after_exit()
        with mock.patch.object(cli_io, "_remove_extraction_dir_after_exit") as cleanup:
            run_cli("version")
        cleanup.assert_not_called()

    def test_stray_print_does_not_reach_the_json_stream(self):
        saved = sys.stdout

        def noisy(ctx):
            print("stray text")
            return {"x": 1}

        with mock.patch.object(cli, "_status", side_effect=noisy), mock.patch("sys.stderr"):
            code, lines = run_cli("status")
        self.assertEqual((code, lines), (0, [{"ok": True, "command": "status", "x": 1}]))
        self.assertIs(sys.stdout, saved, "stdout is restored afterwards")

    def test_interrupt_while_the_result_is_written_still_gives_the_result(self):
        import _thread
        import signal

        real_write = cli_io.write_result_file

        def slow_write(path, obj):
            _thread.interrupt_main()
            time.sleep(0.2)
            real_write(path, obj)

        writer = ListWriter()
        target = self.tmp / "work" / "r.json"
        with mock.patch.object(cli_io, "write_result_file", side_effect=slow_write):
            code = cli.main(["version", "--result", str(target)], writer=writer)
        self.assertEqual((code, writer.lines[-1]["ok"]), (0, True))
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), writer.lines[-1])
        self.assertFalse(cli_io._Interrupts.accepting, "the console handler is disarmed after the command")
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler, "SIGINT is restored")

    def test_console_events_are_only_accepted_until_the_command_starts_saving(self):
        self.seed()
        seen = []
        real = cli._changing

        def spy(sm):
            seen.append(cli_io._Interrupts.accepting)
            return real(sm)

        with mock.patch.object(cli, "_changing", side_effect=spy):
            code, _ = run_cli("add-expansion", "--trigger", "/a", "--text", "b")
        self.assertEqual((code, seen, cli_io._Interrupts.accepting), (0, [False], False))


# --------------------------------------------------------------------------------------------- yazici / kodlama
class _FakeApi:
    """_WinHandleSink icin sahte kernel32."""

    STD_OUTPUT_HANDLE = 0xFFFFFFF5
    FILE_TYPE_DISK, FILE_TYPE_CHAR, FILE_TYPE_PIPE = 1, 2, 3

    def __init__(self, handle=None, kind=0, console=False, write_ok=True, attach_ok=True, own_console=True):
        self.handle, self.kind, self.console, self.write_ok, self.attach_ok = handle, kind, console, write_ok, attach_ok
        self.own_console = own_console
        self.bytes_written: list[bytes] = []
        self.console_text: list[str] = []
        self.attached = 0
        self.k32 = self
        import ctypes
        from ctypes import wintypes

        self.ctypes, self.wintypes = ctypes, wintypes

    def GetStdHandle(self, which):
        return self.handle

    def GetFileType(self, handle):
        return self.kind

    def WriteFile(self, handle, data, size, written, _):
        if not self.write_ok:
            return False
        self.bytes_written.append(bytes(data[:size]))
        written._obj.value = size
        return True

    def WriteConsoleW(self, handle, text, units, written, _):
        self.console_text.append(text)
        return True

    def valid(self, handle):
        return bool(handle)

    def is_console(self, handle):
        return self.console

    def has_console(self):
        return self.own_console

    def attach_console(self):
        self.attached += 1
        return self.attach_ok

    def handle_ctrl_c(self):
        self.ctrl_c_hooked = True

    def open_console_output(self):
        return 99


class WriterTests(unittest.TestCase):
    def test_pipe_gets_utf8_bytes_with_lf(self):
        api = _FakeApi(handle=5, kind=3)
        cli_io._WinHandleSink(api).write('{"a":"ş"}\n')
        self.assertEqual((api.bytes_written, api.attached), (['{"a":"ş"}\n'.encode("utf-8")], 0))

    def test_redirected_output_from_a_terminal_still_hears_ctrl_c(self):
        api = _FakeApi(handle=5, kind=1, own_console=False)
        cli_io._WinHandleSink(api).write("a\n")
        self.assertEqual((api.attached, getattr(api, "ctrl_c_hooked", False), api.bytes_written), (1, True, [b"a\n"]))

    def test_no_handle_attaches_to_the_parent_console_on_a_fresh_line(self):
        api = _FakeApi(handle=None)
        sink = cli_io._WinHandleSink(api)
        sink.write("a\n")
        sink.write("b\n")
        self.assertEqual((api.attached, api.console_text), (1, ["\r\na\n", "b\n"]))

    def test_closed_pipe_and_nothing_to_write_to(self):
        api = _FakeApi(handle=5, kind=3, write_ok=False)
        sink = cli_io._WinHandleSink(api)
        sink.write("a\n")
        self.assertEqual((sink.mode, api.attached), ("none", 0))
        api = _FakeApi(handle=None, attach_ok=False)
        sink = cli_io._WinHandleSink(api)
        sink.write("a\n")
        self.assertEqual((sink.mode, api.console_text), ("none", []))

    def test_lines_are_ascii_and_decode_to_the_same_text(self):
        raw = cli_io._encode_line({"ok": True, "trigger": "ışık", "text": MASK})
        self.assertTrue(raw.isascii(), raw)
        self.assertEqual(json.loads(raw), {"ok": True, "trigger": "ışık", "text": MASK})


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class AttachConsoleTests(unittest.TestCase):
    def _api(self, *, parents, own_launcher=True, times_ok=True):
        api = cli_io._Win32()
        calls: list = []

        class K32:
            def AttachConsole(self, pid):
                calls.append(pid)
                return pid != api.ATTACH_PARENT_PROCESS

        class Ctypes:
            @staticmethod
            def get_last_error():
                return 6

        api.k32, api.ctypes = K32(), Ctypes()
        api.parent_map = lambda: parents
        api.is_own_launcher = lambda pid: own_launcher
        api.started_before = lambda older, newer: times_ok
        return api, calls

    def test_goes_up_only_from_the_launcher_to_its_parent(self):
        me = os.getpid()
        api, calls = self._api(parents={me: 100, 100: 200, 200: 300})
        self.assertTrue(api.attach_console())
        self.assertEqual(calls, [api.ATTACH_PARENT_PROCESS, 200])
        api, calls = self._api(parents={me: 100, 100: 200}, own_launcher=False)
        self.assertFalse(api.attach_console())
        api, calls = self._api(parents={me: 100, 100: 200}, times_ok=False)
        self.assertFalse(api.attach_console())
        self.assertEqual(calls, [api.ATTACH_PARENT_PROCESS])


# --------------------------------------------------------------------------------------------- list
class ListTests(SandboxTestCase):
    def test_items_with_secrets_masked(self):
        rich = ("<!DOCTYPE HTML><html><head><style>p { margin: 0 }</style></head><body>\n"
                "<p>Satır <b>bir</b> &amp; iki</p>\n<p><br /></p>\n<p>üç</p></body></html>")
        self.seed(hotkeys=[_hk("ctrl+alt+p", SECRET, secret=True), _hk("ctrl+alt+n", "notepad.exe", "run_program",
                                                                      enabled=False)],
                  expansions=[_exp("/sig", "Saygılarımla"), _exp("/pw", SECRET2, secret=True),
                              _exp("/r", rich, rich=True)])
        self.assertNotIn(SECRET2, self.raw(), "stored encrypted")
        code, lines = run_cli("list")
        self.assertEqual(code, 0)
        result = final(lines)
        self.assertEqual((result["kind"], result["count"], result["invalid_records"]), ("all", 5, 0))
        items = {item["id"]: item for item in result["items"]}
        self.assertEqual(list(items), ["hotkey:ctrl+alt+p", "hotkey:ctrl+alt+n", "expansion:/sig", "expansion:/pw",
                                       "expansion:/r"])
        self.assertEqual(items["hotkey:ctrl+alt+p"], {"id": "hotkey:ctrl+alt+p", "kind": "hotkey",
                                                      "shortcut": "ctrl+alt+p", "action": "text", "value": MASK,
                                                      "enabled": True, "rich": False, "secret": True})
        self.assertEqual((items["hotkey:ctrl+alt+n"]["value"], items["hotkey:ctrl+alt+n"]["enabled"]),
                         ("notepad.exe", False))
        self.assertEqual(items["expansion:/sig"], {"id": "expansion:/sig", "kind": "expansion", "trigger": "/sig",
                                                   "text": "Saygılarımla", "enabled": True, "rich": False,
                                                   "secret": False, "case": "exact", "immediate": False,
                                                   "variables": False})
        self.assertEqual((items["expansion:/pw"]["text"], items["expansion:/pw"]["secret"]), (MASK, True))
        self.assertNotIn("locked", items["expansion:/pw"])
        self.assertEqual((items["expansion:/r"]["text"], items["expansion:/r"]["rich"]), ("Satır bir & iki\n\nüç", True))
        self.assertNoSecretIn(lines)

    def test_mask_is_the_windows_mask(self):
        from src.utils.locales import t

        self.assertEqual(cli._mask(), t("secret_mask", "tr"))
        self.assertEqual(cli._mask(), MASK)

    def test_kind_filter(self):
        self.seed(hotkeys=[_hk("ctrl+1")], expansions=[_exp("/a"), _exp("/b")])
        self.assertEqual([i["id"] for i in final(run_cli("list", "--kind", "hotkeys")[1])["items"]], ["hotkey:ctrl+1"])
        result = final(run_cli("list", "--kind", "EXPANSIONS")[1])
        self.assertEqual((result["kind"], result["count"]), ("expansions", 2))

    def test_secret_of_another_account_is_locked_and_never_shown(self):
        self.config.parent.mkdir(parents=True)
        foreign = "dpapi1:" + "QUJD" * 20   # bu hesapta cozulemeyen sifreli deger
        self.config.write_text(json.dumps({"hotkeys": [], "expansions": [_exp("/x", foreign, secret=True)]}),
                               encoding="utf-8")
        before = self.config.read_bytes()
        code, lines = run_cli("list")
        item = final(lines)["items"][0]
        self.assertEqual((code, item["text"], item["secret"], item["locked"]), (0, MASK, True, True))
        self.assertNoSecretIn(lines, foreign, "QUJD")
        status = final(run_cli("status")[1])
        self.assertEqual((status["secrets"], status["locked_secrets"]), (1, 1))
        self.assertEqual(self.config.read_bytes(), before, "reading never rewrites the file")

    def test_reading_does_not_touch_a_file_with_broken_entries(self):
        self.config.parent.mkdir(parents=True)
        self.config.write_text(json.dumps({"hotkeys": [{"action_type": "text"}],
                                           "expansions": [_exp("/ok"), {"trigger": 5}]}), encoding="utf-8")
        before = self.config.read_bytes()
        code, lines = run_cli("list")
        self.assertEqual((code, final(lines)["count"], final(lines)["invalid_records"]), (0, 1, 2))
        self.assertEqual(final(run_cli("status")[1])["invalid_records"], 2)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(self.listing(self.config.parent), ["config.json"], "no .invalid copy, no backup")

    def test_missing_settings_create_nothing(self):
        for argv in (("list",), ("export", "--out", str(self.tmp / "work" / "e.json")),
                     ("add-expansion", "--trigger", "/a", "--text", "b"), ("remove", "--id", "expansion:/a")):
            with self.subTest(argv=argv):
                code, lines = run_cli(*argv)
                self.assertEqual((code, final(lines)["error"]["code"]), (1, "settings_not_initialized"))
                self.assertEqual(final(lines)["settings_file"], str(self.config))
        self.assertFalse((self.tmp / "roaming" / "FlexiKey").exists())
        self.assertEqual(self.listing(self.tmp / "work"), [])

    def test_legacy_settings_message(self):
        with mock.patch.object(cli, "_legacy_settings", return_value="C:\\app\\config.json"):
            code, lines = run_cli("list")
        self.assertEqual((code, final(lines)["error"]["code"]), (1, "settings_not_initialized"))
        self.assertIn("user folder", final(lines)["error"]["message"])

    def test_the_seed_next_to_the_program_or_in_the_current_folder_is_never_read(self):
        (self.tmp / "work" / "config.json").write_text(json.dumps({"expansions": [_exp("/seed")]}), encoding="utf-8")
        old = os.getcwd()
        os.chdir(self.tmp / "work")
        self.addCleanup(os.chdir, old)
        code, lines = run_cli("list")
        self.assertEqual((code, final(lines)["error"]["code"]), (1, "settings_not_initialized"))

    def test_corrupt_or_unreadable_settings_are_reported_and_left_alone(self):
        self.seed(expansions=[_exp("/a")])
        self.config.write_bytes(b"{ not json")
        for argv in (("list",), ("add-expansion", "--trigger", "/b", "--text", "c"), ("remove", "--id", "expansion:/a"),
                     ("export", "--out", str(self.tmp / "work" / "e.json"))):
            with self.subTest(argv=argv):
                code, lines = run_cli(*argv)
                self.assertEqual((code, final(lines)["error"]["code"]), (1, "settings_corrupt"))
        self.assertEqual(self.config.read_bytes(), b"{ not json")
        self.assertEqual(self.listing(self.config.parent), ["config.json"], "no quarantine copy, no restore")
        self.assertEqual(final(run_cli("status")[1])["settings_state"], "corrupt")
        with mock.patch.object(settings_manager, "_read_config_file", side_effect=PermissionError("locked")):
            code, lines = run_cli("list")
        self.assertEqual((code, final(lines)["error"]["code"]), (1, "settings_unreadable"))


# --------------------------------------------------------------------------------------------- status
class StatusTests(SandboxTestCase):
    def test_counts(self):
        self.seed(hotkeys=[_hk("ctrl+1", SECRET, secret=True), _hk("ctrl+2", enabled=False),
                           _hk("ctrl+3", "x", "run_program", secret=True)],   # gizlilik yalnizca metin eyleminde
                  expansions=[_exp("/a"), _exp("/b", SECRET2, secret=True, enabled=False)])
        code, lines = run_cli("status")
        result = final(lines)
        self.assertEqual(code, 0)
        self.assertEqual({k: result[k] for k in ("app", "settings_state", "hotkeys", "hotkeys_enabled", "expansions",
                                                 "expansions_enabled", "secrets", "locked_secrets", "invalid_records",
                                                 "app_running")},
                         {"app": "FlexiKey", "settings_state": "ok", "hotkeys": 3, "hotkeys_enabled": 2,
                          "expansions": 2, "expansions_enabled": 1, "secrets": 2, "locked_secrets": 0,
                          "invalid_records": 0, "app_running": False})
        self.assertEqual(result["version"], cli._version())
        self.assertNoSecretIn(lines)

    def test_missing_settings(self):
        code, lines = run_cli("status")
        self.assertEqual((code, final(lines)["settings_state"]), (0, "missing"))
        self.assertNotIn("hotkeys", final(lines))
        self.assertFalse((self.tmp / "roaming" / "FlexiKey").exists())

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_app_running_is_read_from_the_single_instance_lock(self):
        lock = self.tmp / "temp" / "FlexiKey.single.lock"
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdin=subprocess.DEVNULL,
                                 creationflags=NO_WINDOW)
        self.addCleanup(child.wait, 10)
        self.addCleanup(child.kill)
        time.sleep(0.2)
        lock.write_text(f"{child.pid}\nFlexiKey\nhost\n", encoding="utf-8")
        self.assertTrue(cli._app_running())
        self.assertTrue(final(run_cli("status")[1])["app_running"])
        old = time.time() - 3600   # numara kilit dosyasindan sonra baslayan baska bir surece verilmis
        os.utime(lock, (old, old))
        self.assertFalse(cli._app_running())
        lock.write_text(f"{os.getpid()}\n", encoding="utf-8")
        self.assertFalse(cli._app_running(), "our own process is not the app")
        lock.write_text("garbage\n", encoding="utf-8")
        self.assertFalse(cli._app_running())
        child.kill()
        child.wait(10)
        lock.write_text(f"{child.pid}\n", encoding="utf-8")
        self.assertFalse(cli._app_running(), "a finished process is not running")
        lock.unlink()
        self.assertFalse(cli._app_running())


# --------------------------------------------------------------------------------------------- add-expansion
class AddExpansionTests(SandboxTestCase):
    def test_plain_text_is_saved_like_the_window_does(self):
        self.seed(expansions=[_exp("/old")])
        code, lines = run_cli("add-expansion", "--trigger", "  /sig ", "--text", "  Saygılarımla\nMustafa  \n")
        self.assertEqual(code, 0, lines)
        record = self.stored()["expansions"][-1]
        # pencere gibi: yeni genişletmede yazılışa göre büyük harf açık
        self.assertEqual(record, settings_manager.new_expansion_record("/sig", "Saygılarımla\nMustafa", adapt_case=True))
        self.assertEqual(record["case"], "adapt")
        self.assertNotIn("is_secret", record)
        self.assertEqual(final(lines)["item"], {"id": "expansion:/sig", "kind": "expansion", "trigger": "/sig",
                                                "text": "Saygılarımla\nMustafa", "enabled": True, "rich": False,
                                                "secret": False, "case": "adapt", "immediate": False,
                                                "variables": False})
        self.assertIs(final(lines)["app_running"], False)
        self.assertEqual([e["trigger"] for e in self.stored()["expansions"]], ["/old", "/sig"])
        self.assertTrue((self.config.parent / "config.json.bak").is_file(), "the window's save path keeps a backup")

    def test_secret_from_stdin_is_encrypted_and_never_shown(self):
        self.seed()
        with mock.patch.object(cli, "_read_stdin_bytes", return_value=(SECRET + "\r\n").encode("utf-8")):
            code, lines = run_cli("add-expansion", "--trigger", "/pw", "--secret", "--text-stdin")
        self.assertEqual(code, 0, lines)
        self.assertEqual(lines[0], {"event": "progress", "stage": "reading_stdin"})
        self.assertEqual((final(lines)["item"]["text"], final(lines)["item"]["secret"]), (MASK, True))
        self.assertNoSecretIn(lines)
        raw = self.raw()
        self.assertNotIn(SECRET.strip(), raw)
        record = json.loads(raw)["expansions"][0]
        self.assertTrue(secret_store.is_blob(record["replacement"]), "DPAPI at the file boundary")
        self.assertEqual(self.stored()["expansions"][0]["replacement"], SECRET, "kept exactly, trailing space too")
        self.assertNotIn(SECRET.strip(), json.dumps(self.log_lines, ensure_ascii=False))

    def test_secret_from_the_option(self):
        self.seed()
        code, lines = run_cli("add-expansion", "--trigger", "/pw2", "--text", SECRET2, "--secret")
        self.assertEqual(code, 0, lines)
        self.assertNoSecretIn(lines)
        self.assertNotIn(SECRET2, self.raw())
        self.assertEqual(final(run_cli("list")[1])["items"][0]["text"], MASK)

    def test_stdin_decoding(self):
        self.seed()
        cases = ((b"sat\xc4\xb1r 1\r\n", "satır 1"), ("ç".encode("utf-16"), "ç"), (b"\xef\xbb\xbfbom\n", "bom"),
                 (b"iki\n\nsatir\n", "iki\n\nsatir"))
        for index, (raw, expected) in enumerate(cases):
            with self.subTest(raw=raw), mock.patch.object(cli, "_read_stdin_bytes", return_value=raw):
                code, lines = run_cli("add-expansion", "--trigger", f"/s{index}", "--text-stdin")
                self.assertEqual(code, 0, lines)
                self.assertEqual(self.stored()["expansions"][-1]["replacement"], expected)

    def test_usage_errors_save_nothing_and_read_no_stdin(self):
        self.seed()
        before = self.config.read_bytes()
        cases = [
            (("--text", "x"), "missing_option"),
            (("--trigger", "   ", "--text", "x"), "missing_value"),
            (("--trigger", "/a"), "missing_option"),
            (("--trigger", "/a", "--text", "x", "--text-stdin"), "invalid_value"),
            (("--trigger", "/a", "--text", "   "), "missing_value"),
            (("--trigger", "/a", "--text", "bir\niki", "--secret"), "invalid_value"),
        ]
        with mock.patch.object(cli, "_read_stdin_bytes", side_effect=AssertionError("stdin must not be read")):
            for argv, error in cases:
                with self.subTest(argv=argv):
                    code, lines = run_cli("add-expansion", *argv)
                    self.assertEqual((code, final(lines)["error"]["code"]), (2, error))
        for raw, error in ((b"", "empty_text"), (b" \r\n\t\n", "empty_text"),
                           (b"x" * (cli.STDIN_LIMIT + 1), "text_too_long")):
            with mock.patch.object(cli, "_read_stdin_bytes", return_value=raw):
                code, lines = run_cli("add-expansion", "--trigger", "/a", "--text-stdin")
            self.assertEqual((code, final(lines)["error"]["code"]), (2, error))
        self.assertEqual(self.config.read_bytes(), before)

    def test_a_change_drops_broken_entries_like_the_window_and_says_so(self):
        self.config.parent.mkdir(parents=True)
        self.config.write_text(json.dumps({"hotkeys": [{"action_type": "text"}], "expansions": [_exp("/ok")]}),
                               encoding="utf-8")
        code, lines = run_cli("add-expansion", "--trigger", "/b", "--text", "c")
        self.assertEqual((code, final(lines)["invalid_records_removed"]), (0, 1), lines)
        self.assertEqual(json.loads(self.raw())["hotkeys"], [])
        self.assertEqual(len(list(self.config.parent.glob("config.json.invalid-*"))), 1, "the original is kept")
        code, lines = run_cli("remove", "--id", "expansion:/b")
        self.assertEqual(code, 0)
        self.assertNotIn("invalid_records_removed", final(lines))

    def test_existing_trigger_is_not_replaced(self):
        self.seed(expansions=[_exp("/a", "eski")])
        before = self.config.read_bytes()
        code, lines = run_cli("add-expansion", "--trigger", "/a", "--text", "yeni")
        self.assertEqual((code, final(lines)["error"]["code"], final(lines)["id"]), (1, "trigger_exists", "expansion:/a"))
        self.assertEqual(self.config.read_bytes(), before)
        code, _ = run_cli("add-expansion", "--trigger", "/A", "--text", "yeni")
        self.assertEqual(code, 0, "triggers are case-sensitive, as in the expander")

    def test_not_initialized_reads_no_stdin(self):
        with mock.patch.object(cli, "_read_stdin_bytes", side_effect=AssertionError("stdin must not be read")):
            code, lines = run_cli("add-expansion", "--trigger", "/a", "--text-stdin", "--secret")
        self.assertEqual((code, final(lines)["error"]["code"]), (1, "settings_not_initialized"))

    def test_failed_save_is_reported_not_swallowed(self):
        self.seed()
        before = self.config.read_bytes()
        with mock.patch.object(settings_manager, "atomic_write_bytes", side_effect=PermissionError("denied")):
            code, lines = run_cli("add-expansion", "--trigger", "/a", "--text", "b")
        self.assertEqual((code, final(lines)["error"]["code"]), (1, "save_failed"))
        self.assertEqual(self.config.read_bytes(), before)

    def test_secret_is_not_saved_when_encryption_fails(self):
        self.seed()
        before = self.config.read_bytes()
        with mock.patch.object(secret_store, "protect", return_value=None):
            code, lines = run_cli("add-expansion", "--trigger", "/pw", "--text", SECRET2, "--secret")
        self.assertEqual((code, final(lines)["error"]["code"]), (1, "encryption_failed"))
        self.assertEqual(self.config.read_bytes(), before)
        self.assertNoSecretIn(lines)

    def test_a_secret_is_refused_without_a_secret_store(self):
        self.seed()
        before = self.config.read_bytes()
        with mock.patch.object(secret_store, "available", return_value=False), \
                mock.patch.object(secret_store, "protect", side_effect=AssertionError("not even tried")):
            code, lines = run_cli("add-expansion", "--trigger", "/pw", "--text", SECRET2, "--secret")
        self.assertEqual((code, final(lines)["error"]["code"]), (1, "encryption_unavailable"))
        self.assertEqual(self.config.read_bytes(), before)
        self.assertNoSecretIn(lines)

    def test_a_secret_that_cannot_be_sealed_is_never_written_in_plain_text(self):
        """Dosyadaki gizli değerler her kayıtta yeniden şifrelenir: DPAPI o an başarısızsa komut satırı hiçbir şey
        yazmaz (ne değişikliği ne günlük kopyayı); pencere ise kaydı kaybetmemek için yazar ve günlüğe not düşer."""
        manager = self.seed(expansions=[_exp("/pw", SECRET2, secret=True), _exp("/düz")])
        before = self.config.read_bytes()
        stored_file = self.tmp / "work" / "import.json"
        stored_file.write_text(json.dumps({"expansions": [_exp("/yeni", SECRET, secret=True)]}), encoding="utf-8")
        with mock.patch.object(secret_store, "protect", return_value=None), \
                mock.patch.object(secret_store, "available", return_value=True):
            for argv in (("add-expansion", "--trigger", "/a", "--text", "düz"), ("remove", "--id", "expansion:/düz"),
                         ("import", str(stored_file))):
                with self.subTest(argv=argv):
                    code, lines = run_cli(*argv)
                    self.assertEqual((code, final(lines)["error"]["code"]), (1, "encryption_failed"), lines)
                    self.assertNoSecretIn(lines)
            self.assertEqual(self.config.read_bytes(), before)
            self.assertEqual(self.listing(self.config.parent), ["config.json"], "no daily copy either")
            with self.assertRaises(settings_manager.SecretNotSealed):
                with manager.transaction(strict=True) as settings:
                    settings["theme"] = "dark"
            self.assertTrue(manager.save_settings(manager.load_settings()), "the window keeps saving")
        self.assertIn(SECRET2, self.raw(), "the window's documented fallback")
        self.assertTrue(any("şifrelenemedi" in message for _level, message in self.log_lines))
        self.assertNotIn(SECRET2, json.dumps(self.log_lines, ensure_ascii=False))

    def test_ctrl_c_while_waiting_for_stdin_cancels_and_saves_nothing(self):
        import _thread

        self.seed()
        before = self.config.read_bytes()
        release = threading.Event()
        self.addCleanup(release.set)

        def blocked(limit):
            _thread.interrupt_main()
            release.wait(30)   # iptal edilemeyen bir bekleme: komut yine de hemen biter
            return b"late"

        with mock.patch.object(cli, "_read_stdin_bytes", side_effect=blocked):
            started = time.monotonic()
            code, lines = run_cli("add-expansion", "--trigger", "/a", "--text-stdin")
        self.assertEqual((code, final(lines)["error"]["code"]), (1, "cancelled"))
        self.assertLess(time.monotonic() - started, 5)
        self.assertTrue(cli._unfinished_stdin_read(), "the stuck read is remembered for the hard exit")
        self.assertEqual(self.config.read_bytes(), before)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_a_real_blocked_read_is_cancelled_before_the_command_ends(self):
        import _thread

        self.seed()
        read_end, write_end = os.pipe()   # yazan ucu acik kalan boru: okuma gercekten takilir
        self.addCleanup(os.close, read_end)
        self.addCleanup(os.close, write_end)  # önce bu kapanır: takılı okuma EOF alır

        def blocking(limit):
            threading.Timer(0.3, _thread.interrupt_main).start()
            return os.read(read_end, limit)

        with mock.patch.object(cli, "_read_stdin_bytes", side_effect=blocking):
            started = time.monotonic()
            code, lines = run_cli("add-expansion", "--trigger", "/a", "--text-stdin")
        self.assertEqual((code, final(lines)["error"]["code"]), (1, "cancelled"))
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(len(cli._STDIN_READS), 1)
        self.assertFalse(cli._unfinished_stdin_read(), "the pending read was cancelled")
        self.assertEqual([t.name for t in threading.enumerate() if t.name == "cli-stdin"], [], "the reader ended")

    def test_a_read_that_cannot_be_cancelled_ends_the_process_without_teardown(self):
        script = r"""
import os, sys, threading, _thread
sys.path.insert(0, os.environ["FK_TEST_ROOT"])
from src import cli
read_end, write_end = os.pipe()
def blocking(limit):
    threading.Timer(0.3, _thread.interrupt_main).start()
    return os.read(read_end, limit)
cli._read_stdin_bytes = blocking
cli._stop_reader = lambda box, done, wait=2.0: None   # iptal edilemedi
code = cli.main(["add-expansion", "--trigger", "/a", "--text-stdin"])
print("not reached", flush=True)
"""
        self.seed()
        env = dict(os.environ, FK_TEST_ROOT=str(ROOT))
        started = time.monotonic()
        proc = subprocess.run([sys.executable, "-B", "-c", script], capture_output=True, env=env, timeout=60,
                              stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        lines = [json.loads(line) for line in proc.stdout.decode("ascii").splitlines()]
        self.assertEqual((proc.returncode, lines[-1]["error"]["code"]), (1, "cancelled"), proc.stderr)
        self.assertEqual(lines[0], {"event": "progress", "stage": "reading_stdin"})
        self.assertLess(time.monotonic() - started, 30)
        self.assertNotIn(b"not reached", proc.stdout)

    def test_in_process_callers_are_never_ended(self):
        cli._STDIN_READS.append(threading.Event())   # bitmemis bir okuma
        self.assertTrue(cli._unfinished_stdin_read())
        with mock.patch("os._exit") as hard_exit:
            self.assertEqual(run_cli("version")[0], 0)
        hard_exit.assert_not_called()

    def test_an_interrupt_while_the_reader_starts_is_still_handled(self):
        """Kesme, okuma is parcacigi baslatilirken gelse bile okuma kaydedilir ve iptal edilir."""
        import _thread

        self.seed()
        before = self.config.read_bytes()
        read_end, write_end = os.pipe()
        self.addCleanup(os.close, read_end)
        self.addCleanup(os.close, write_end)  # önce bu kapanır: takılı okuma EOF alır
        real_start = threading.Thread.start

        def start_then_interrupt(thread):
            real_start(thread)
            if thread.name == "cli-stdin":
                _thread.interrupt_main()

        with mock.patch.object(cli, "_read_stdin_bytes", side_effect=lambda limit: os.read(read_end, limit)), \
                mock.patch.object(threading.Thread, "start", start_then_interrupt):
            code, lines = run_cli("add-expansion", "--trigger", "/a", "--text-stdin")
        self.assertEqual((code, final(lines)["error"]["code"]), (1, "cancelled"))
        self.assertEqual(len(cli._STDIN_READS), 1)
        self.assertFalse(cli._unfinished_stdin_read(), "the read was cancelled")
        self.assertEqual(self.config.read_bytes(), before)

    def test_a_reader_that_never_ends_triggers_the_hard_exit_check(self):
        self.assertFalse(cli._unfinished_stdin_read())
        finished, pending = threading.Event(), threading.Event()
        finished.set()
        cli._STDIN_READS.extend([finished, pending])
        self.assertTrue(cli._unfinished_stdin_read())
        pending.set()
        self.assertFalse(cli._unfinished_stdin_read())

    def test_the_stdin_read_list_is_per_test(self):
        """Onceki testlerin (takili birakilan dahil) okumalari bu testi etkilemez: sira bagimsiz."""
        self.assertEqual(cli._STDIN_READS, [])


# --------------------------------------------------------------------------------------------- remove
class RemoveTests(SandboxTestCase):
    def test_remove_by_id(self):
        self.seed(hotkeys=[_hk("ctrl+alt+p", SECRET, secret=True), _hk("ctrl+2")],
                  expansions=[_exp("/a"), _exp("/b")])
        code, lines = run_cli("remove", "--id", "expansion:/a")
        self.assertEqual(code, 0, lines)
        self.assertEqual((final(lines)["removed"]["trigger"], final(lines)["count"]), ("/a", 1))
        self.assertEqual([e["trigger"] for e in self.stored()["expansions"]], ["/b"])
        code, lines = run_cli("remove", "--id", "hotkey:Ctrl+Alt+P")   # kisayolda harf/bosluk fark etmez
        self.assertEqual(code, 0, lines)
        self.assertEqual((final(lines)["removed"]["value"], final(lines)["removed"]["secret"]), (MASK, True))
        self.assertNoSecretIn(lines)
        self.assertEqual([h["shortcut"] for h in self.stored()["hotkeys"]], ["ctrl+2"])

    def test_duplicates_in_the_file_are_all_removed(self):
        self.seed(expansions=[_exp("/a", "1"), _exp("/b"), _exp("/a", "2")])
        code, lines = run_cli("remove", "--id", "expansion:/a")
        self.assertEqual((code, final(lines)["count"]), (0, 2))
        self.assertEqual([e["trigger"] for e in self.stored()["expansions"]], ["/b"])

    def test_unknown_id_changes_nothing(self):
        self.seed(expansions=[_exp("/a")])
        before = self.config.read_bytes()
        stamp = self.config.stat().st_mtime_ns
        for wanted in ("expansion:/A", "hotkey:ctrl+9", "expansion:/a "):
            code, lines = run_cli("remove", "--id", wanted)
            self.assertEqual((code, final(lines)["error"]["code"], final(lines)["id"]), (1, "not_found", wanted))
        self.assertEqual((self.config.read_bytes(), self.config.stat().st_mtime_ns), (before, stamp))

    def test_id_parsing(self):
        self.assertEqual(cli._parse_id("expansion:a:b"), ("expansion", "a:b"))
        self.assertEqual(cli._parse_id("hotkey:ctrl+:"), ("hotkey", "ctrl+:"))
        for bad in ("expansion:", "/a", "macro:x", ":x"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                cli._parse_id(bad)


# --------------------------------------------------------------------------------------------- export
class ExportTests(SandboxTestCase):
    def test_export_leaves_out_secrets_and_imports_back_in_the_window(self):
        self.seed(hotkeys=[_hk("ctrl+alt+p", SECRET, secret=True), _hk("ctrl+2", "merhaba")],
                  expansions=[_exp("/pw", SECRET2, secret=True), _exp("/a", "metin")], theme="dark")
        target = self.tmp / "work" / "yedek ş.json"
        code, lines = run_cli("export", "--out", str(target))
        self.assertEqual(code, 0, lines)
        self.assertEqual(final(lines), {"ok": True, "command": "export", "file": str(target), "hotkeys": 1,
                                        "expansions": 1, "secrets_skipped": 2})
        text = target.read_text(encoding="utf-8")
        for value in (SECRET.strip(), SECRET2, "dpapi1:", "is_secret", "secret_blob", "theme"):
            self.assertNotIn(value, text)
        data = json.loads(text)
        self.assertEqual(data, {"hotkeys": [_hk("ctrl+2", "merhaba")], "expansions": [_exp("/a", "metin")]})
        plan = settings_manager.prepare_import(data, {"hotkeys": True, "expansions": True})
        self.assertEqual((len(plan["hotkeys"]), len(plan["expansions"]), plan["rejected"]), (1, 1, []))

    def test_relative_out_and_replacing_an_existing_file(self):
        self.seed(expansions=[_exp("/a")])
        old = os.getcwd()
        os.chdir(self.tmp / "work")
        self.addCleanup(os.chdir, old)
        (self.tmp / "work" / "e.json").write_text("eski", encoding="utf-8")
        code, lines = run_cli("export", "--out", "e.json")
        self.assertEqual((code, final(lines)["file"]), (0, str(self.tmp / "work" / "e.json")))
        self.assertEqual(json.loads((self.tmp / "work" / "e.json").read_text(encoding="utf-8"))["expansions"][0]
                         ["trigger"], "/a")

    def test_bad_targets_are_refused(self):
        self.seed(expansions=[_exp("/a")])
        before = self.config.read_bytes()
        for target in (self.tmp / "work", self.tmp / "nope" / "e.json", self.config,
                       self.config.parent / "config.json.bak", Path(str(self.config).upper())):
            with self.subTest(target=target):
                code, lines = run_cli("export", "--out", str(target))
                self.assertEqual((code, final(lines)["error"]["code"]), (2, "invalid_value"))
        self.assertEqual(self.config.read_bytes(), before)

    def test_write_failure(self):
        self.seed(expansions=[_exp("/a")])
        with mock.patch("src.utils.helpers.atomic_write_text", side_effect=PermissionError("denied")):
            code, lines = run_cli("export", "--out", str(self.tmp / "work" / "e.json"))
        self.assertEqual((code, final(lines)["error"]["code"]), (1, "write_failed"))


# --------------------------------------------------------------------------------------------- import
class ImportTests(SandboxTestCase):
    def write(self, data, name="in.json") -> Path:
        path = self.tmp / "work" / name
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def test_merge_skips_existing_duplicates_and_risky_actions(self):
        self.seed(hotkeys=[_hk("ctrl+1", "eski")], expansions=[_exp("/a", "eski")], theme="light")
        path = self.write({
            "hotkeys": [_hk("Ctrl + 1", "yeni"), _hk("ctrl+2", "iki"), _hk("ctrl+2", "tekrar"),
                        _hk("ctrl+3", "notepad.exe", "run_program"), _hk("ctrl+4", "bilgisayari_kapat", "command"),
                        _hk("ctrl+5", "rm -rf", "command"), _hk("ctrl+6", "kilitle", "command")],
            "expansions": [_exp("/a", "yeni"), _exp("/b", "bee"), _exp("/b", "tekrar"), _exp("/pw", SECRET, secret=True)],
            "theme": "dark", "language": "en",
        })
        code, lines = run_cli("import", str(path))
        self.assertEqual(code, 0, lines)
        result = final(lines)
        self.assertEqual(result["added"], {"hotkeys": 2, "expansions": 2})
        self.assertEqual([i["id"] for i in result["items"]], ["hotkey:ctrl+2", "hotkey:ctrl+6", "expansion:/b",
                                                              "expansion:/pw"])
        self.assertEqual({(s["id"], s["reason"]) for s in result["skipped"]},
                         {("hotkey:Ctrl + 1", "exists"), ("hotkey:ctrl+2", "duplicate"),
                          ("hotkey:ctrl+3", "risky_action"), ("hotkey:ctrl+4", "risky_action"),
                          ("hotkey:ctrl+5", "risky_action"), ("expansion:/a", "exists"),
                          ("expansion:/b", "duplicate")})
        self.assertEqual(result["ignored_keys"], ["language", "theme"])
        self.assertEqual(result["invalid"], [])
        self.assertNoSecretIn(lines)
        stored = self.stored()
        self.assertEqual(stored["theme"], "light", "other settings are not imported")
        self.assertEqual([h["action_value"] for h in stored["hotkeys"]], ["eski", "iki", "kilitle"])
        self.assertEqual([(e["trigger"], e["replacement"]) for e in stored["expansions"]],
                         [("/a", "eski"), ("/b", "bee"), ("/pw", SECRET)])
        self.assertNotIn(SECRET.strip(), self.raw(), "an imported secret is stored encrypted")

    @unittest.skipUnless(sys.platform == "win32", "DPAPI is Windows only")
    def test_a_raw_config_json_of_this_account_is_not_encrypted_twice(self):
        self.seed()
        own = secret_store.protect(SECRET)
        path = self.write({"hotkeys": [_hk("ctrl+alt+p", secret_store.protect(SECRET2), secret=True)],
                           "expansions": [_exp("/pw", own, secret=True)]})
        code, lines = run_cli("import", str(path))
        self.assertEqual((code, final(lines)["added"], final(lines)["skipped"]), (0, {"hotkeys": 1, "expansions": 1}, []))
        stored = self.stored()
        self.assertEqual((stored["expansions"][0]["replacement"], stored["hotkeys"][0]["action_value"]),
                         (SECRET, SECRET2), "the value, not an encrypted value")
        raw = json.loads(self.raw())["expansions"][0]["replacement"]
        self.assertEqual(secret_store.unprotect(raw), SECRET, "encrypted exactly once")
        self.assertNoSecretIn(lines, SECRET, SECRET2, own)

    def test_secrets_encrypted_on_another_account_are_skipped(self):
        self.seed(expansions=[_exp("/a")])
        foreign = "dpapi1:" + "QUJD" * 20
        path = self.write({"hotkeys": [_hk("ctrl+alt+p", foreign, secret=True), _hk("ctrl+1", "düz")],
                           "expansions": [_exp("/x", foreign, secret=True), _exp("/y", "düz")]})
        code, lines = run_cli("import", str(path))
        self.assertEqual(code, 0, lines)
        result = final(lines)
        self.assertEqual(result["added"], {"hotkeys": 1, "expansions": 1})
        self.assertEqual(sorted((s["id"], s["kind"], s["reason"]) for s in result["skipped"]),
                         [("expansion:/x", "expansion", "secret_from_another_account"),
                          ("hotkey:ctrl+alt+p", "hotkey", "secret_from_another_account")])
        self.assertNoSecretIn(lines, "QUJD")
        self.assertNotIn("QUJD", self.raw())
        self.assertEqual([e["trigger"] for e in self.stored()["expansions"]], ["/a", "/y"])
        plan = settings_manager.prepare_import(json.loads(path.read_text(encoding="utf-8")),
                                               {"hotkeys": True, "expansions": True})
        self.assertEqual([(d["kind"], d["index"], d["name"]) for d in plan["dropped_secrets"]],
                         [("hotkeys", 0, "ctrl+alt+p"), ("expansions", 0, "/x")])
        self.assertEqual((plan["dropped_hotkeys"], plan["dropped_expansions"]), ([], []))

    def test_allow_risky(self):
        self.seed()
        path = self.write({"hotkeys": [_hk("ctrl+3", "notepad.exe", "run_program"), _hk("ctrl+4", "bilgisayari_kapat", "command")]})
        code, lines = run_cli("import", str(path), "--allow-risky")
        self.assertEqual((code, final(lines)["added"]["hotkeys"], final(lines)["skipped"]), (0, 2, []))

    def test_invalid_entries_are_reported_in_english(self):
        self.seed()
        path = self.write({"hotkeys": [{"shortcut": "ctrl+1"}, "metin", {"shortcut": "ctrl+2", "action_type": "uydurma",
                                                                         "action_value": "x"}],
                           "expansions": [{"trigger": "", "replacement": "x"}, _exp("/ok")]})
        code, lines = run_cli("import", str(path))
        self.assertEqual(code, 0, lines)
        result = final(lines)
        self.assertEqual(result["added"], {"hotkeys": 0, "expansions": 1})
        self.assertEqual([(i["kind"], i["index"]) for i in result["invalid"]],
                         [("hotkey", 0), ("hotkey", 1), ("hotkey", 2), ("expansion", 0)])
        for entry in result["invalid"]:
            self.assertTrue(entry["reason"].isascii(), entry)
        self.assertIn("unknown action type", result["invalid"][2]["reason"])

    def test_turkish_reasons_are_translated(self):
        self.assertEqual(cli.english_reason("'trigger' anahtarı eksik"), "'trigger' is missing")
        self.assertEqual(cli.english_reason("kayıt bir sözlük değil"), "the entry is not a JSON object")
        self.assertEqual(cli.english_reason("başka bir neden"), "başka bir neden")

    def test_nothing_new_does_not_rewrite_the_file(self):
        self.seed(expansions=[_exp("/a")])
        before, stamp = self.config.read_bytes(), self.config.stat().st_mtime_ns
        code, lines = run_cli("import", str(self.write({"expansions": [_exp("/a")]})))
        self.assertEqual((code, final(lines)["added"]), (0, {"hotkeys": 0, "expansions": 0}))
        self.assertEqual((self.config.read_bytes(), self.config.stat().st_mtime_ns), (before, stamp))

    def test_bad_files(self):
        self.seed()
        bad_json = self.tmp / "work" / "bad.json"
        bad_json.write_text("{ nope", encoding="utf-8")
        not_utf8 = self.tmp / "work" / "latin.json"
        not_utf8.write_bytes(b'{"expansions": [{"trigger": "\xfe"}]}')
        cases = [
            (self.tmp / "work", "invalid_value"),
            (bad_json, "invalid_file"),
            (not_utf8, "invalid_file"),
            (self.write([1, 2], "list.json"), "invalid_file"),
            (self.write({"theme": "dark"}, "theme.json"), "invalid_file"),
        ]
        for path, error in cases:
            with self.subTest(path=path):
                code, lines = run_cli("import", str(path))
                self.assertEqual((code, final(lines)["error"]["code"]), (2, error))
        with mock.patch.object(cli, "IMPORT_LIMIT", 10):
            code, lines = run_cli("import", str(self.write({"expansions": [_exp("/a")]})))
        self.assertEqual((code, final(lines)["error"]["code"]), (2, "invalid_file"))

    def test_bom_and_not_initialized(self):
        path = self.tmp / "work" / "bom.json"
        path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"expansions": [_exp("/a")]}).encode("utf-8"))
        code, lines = run_cli("import", str(path))
        self.assertEqual((code, final(lines)["error"]["code"]), (1, "settings_not_initialized"))
        self.seed()
        code, lines = run_cli("import", str(path))
        self.assertEqual((code, final(lines)["added"]["expansions"]), (0, 1))


# --------------------------------------------------------------------------------------------- ayar dosyasi: esz. erisim
_HOLDER = r"""
import os, sys, time
sys.path.insert(0, os.environ["FK_TEST_ROOT"])
from src.utils.settings_manager import SettingsManager
sm = SettingsManager(settings_path=sys.argv[1])
with sm.transaction() as settings:
    print("locked", flush=True)
    time.sleep(float(sys.argv[2]))
    settings["expansions"].append({"trigger": "/other", "replacement": "o", "enabled": True, "is_rich": False})
print("saved", flush=True)
"""


class SharedFileTests(SandboxTestCase):
    def _holder(self, seconds: float) -> subprocess.Popen:
        env = dict(os.environ, FK_TEST_ROOT=str(ROOT))
        proc = subprocess.Popen([sys.executable, "-B", "-c", _HOLDER, str(self.config), str(seconds)],
                                stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, env=env, creationflags=NO_WINDOW)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait, 30)
        self.addCleanup(proc.kill)
        line: list = []
        reader = threading.Thread(target=lambda: line.append(proc.stdout.readline()), daemon=True)
        reader.start()
        reader.join(60)
        self.assertEqual(line, [b"locked\r\n"] if os.name == "nt" else [b"locked\n"])
        return proc

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_a_write_from_the_cli_waits_for_the_window_and_neither_change_is_lost(self):
        self.seed(expansions=[_exp("/a")])
        holder = self._holder(1.5)
        started = time.monotonic()
        code, lines = run_cli("add-expansion", "--trigger", "/cli", "--text", "c")
        waited = time.monotonic() - started
        self.assertEqual(holder.wait(30), 0)
        self.assertEqual(code, 0, lines)
        self.assertGreater(waited, 0.8, "the CLI waited for the other process's save")
        self.assertEqual([e["trigger"] for e in self.stored()["expansions"]], ["/a", "/other", "/cli"])

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_the_lock_is_given_up_after_a_timeout(self):
        self.seed()
        holder = self._holder(2.0)
        with settings_manager._shared_file_lock(str(self.config), timeout=0.1) as owned:
            self.assertFalse(owned)
        self.assertTrue(any("kilidi" in message for _level, message in self.log_lines))
        self.assertEqual(holder.wait(30), 0)
        with settings_manager._shared_file_lock(str(self.config), timeout=0.1) as owned:
            self.assertTrue(owned)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_the_cli_writes_nothing_when_the_lock_cannot_be_taken(self):
        """Pencere kilidi 5 sn'den uzun tutarsa komut satırı kilitsiz yazıp onun kaydını ezmez: settings_busy."""
        self.seed(expansions=[_exp("/a")])
        holder = self._holder(3.0)
        started = time.monotonic()
        with mock.patch.object(settings_manager, "_SHARED_LOCK_WAIT", 0.3):
            code, lines = run_cli("add-expansion", "--trigger", "/cli", "--text", "c")
        self.assertLess(time.monotonic() - started, 2.5, "it gives up after the wait instead of writing anyway")
        self.assertEqual((code, final(lines)["error"]["code"]), (1, "settings_busy"), lines)
        self.assertEqual(final(lines)["settings_file"], str(self.config))
        self.assertEqual(holder.wait(30), 0)
        self.assertEqual([e["trigger"] for e in self.stored()["expansions"]], ["/a", "/other"], "the window's save stays")

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_a_given_up_lock_is_waited_for_only_once(self):
        """transaction + iç içe _write: zaman aşımından sonra ikinci kez beklenmez. Pencere kilitsiz sürdürür, katı kip
        'busy' ile durur."""
        waits = []

        class FakeKernel:
            def CreateMutexW(self, *a):
                return 1

            def WaitForSingleObject(self, handle, ms):
                waits.append(ms)
                return 0x102   # WAIT_TIMEOUT

            def ReleaseMutex(self, handle):
                raise AssertionError("never owned")

            def CloseHandle(self, handle):
                return True

        manager = self.seed()
        with mock.patch.object(settings_manager, "_mutex_api", return_value=FakeKernel()):
            with manager.transaction() as settings:
                settings["theme"] = "dark"
            self.assertEqual(len(waits), 1)
            self.assertEqual(self.stored()["theme"], "dark", "the window goes on without the lock")
            before = self.config.read_bytes()
            with self.assertRaises(SettingsUnavailable) as caught:
                with manager.transaction(strict=True):
                    self.fail("must not run")
            self.assertEqual((caught.exception.reason, len(waits)), ("busy", 2))
            self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(settings_manager._held_locks.names, {}, "nothing left marked as held")

    def test_lock_name_is_per_file(self):
        a = settings_manager.shared_lock_name(str(self.config))
        self.assertEqual(a, settings_manager.shared_lock_name(str(self.config).upper()))
        self.assertNotEqual(a, settings_manager.shared_lock_name(str(self.config) + "x"))
        self.assertTrue(a.startswith("Local\\FlexiKey.settings."))
        dotted = str(self.config.parent / ".." / "FlexiKey" / "config.json")
        self.assertEqual(a, settings_manager.shared_lock_name(dotted))

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_lock_name_does_not_depend_on_how_the_path_is_spelled(self):
        import ctypes
        import _winapi

        self.seed()
        a = settings_manager.shared_lock_name(str(self.config))
        link = self.tmp / "work" / "baglanti"
        _winapi.CreateJunction(str(self.config.parent), str(link))   # yönetici hakkı gerektirmez
        self.addCleanup(os.rmdir, link)
        self.assertEqual(settings_manager.shared_lock_name(str(link / "config.json")), a, "junction")
        buf = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.kernel32.GetShortPathNameW(str(self.config), buf, 32768) and buf.value != str(self.config):
            self.assertEqual(settings_manager.shared_lock_name(buf.value), a, "8.3 short name")

    def test_the_first_change_of_the_day_keeps_a_copy(self):
        self.seed(expansions=[_exp("/a")])
        original = self.config.read_bytes()
        daily = self.config.parent / "config.json.daily.bak"
        self.assertEqual(run_cli("add-expansion", "--trigger", "/b", "--text", "c")[0], 0)
        self.assertEqual(daily.read_bytes(), original, "the state before the first change of the day")
        self.assertEqual(run_cli("remove", "--id", "expansion:/a")[0], 0)
        self.assertEqual(daily.read_bytes(), original, "later changes of the same day keep it")
        before_today = self.config.read_bytes()
        yesterday = time.time() - (24 * 3600 + 60)
        os.utime(daily, (yesterday, yesterday))
        self.assertEqual(run_cli("add-expansion", "--trigger", "/c", "--text", "d")[0], 0)
        self.assertEqual(daily.read_bytes(), before_today, "a new day starts a new copy")
        self.assertEqual(sorted(p.name for p in self.config.parent.iterdir()),
                         ["config.json", "config.json.bak", "config.json.daily.bak"])
        before = daily.read_bytes()
        with mock.patch.object(settings_manager, "atomic_write_bytes", wraps=settings_manager.atomic_write_bytes) as w:
            run_cli("remove", "--id", "expansion:/nope")
            run_cli("list")
        w.assert_not_called()
        self.assertEqual(daily.read_bytes(), before)

    def cli_process(self, *argv: str) -> int:
        """Komut satiri AYRI bir surecte (gercekte oldugu gibi; ayni surecteki kayitlar 'kendi kaydi' sayilir)."""
        proc = subprocess.run([sys.executable, "-B", str(ROOT / "main.py"), "--cli", *argv], capture_output=True,
                              timeout=120, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        return proc.returncode

    def test_external_changes_are_noticed_but_own_saves_are_not(self):
        manager = self.seed(expansions=[_exp("/a")])
        self.assertFalse(manager.consume_external_change(), "own save")
        self.assertFalse(manager.consume_external_change())
        manager.update(theme="dark")
        self.assertFalse(manager.consume_external_change(), "own transaction")
        self.assertEqual(self.cli_process("add-expansion", "--trigger", "/b", "--text", "c"), 0)
        self.assertTrue(manager.consume_external_change(), "the CLI's save")
        self.assertFalse(manager.consume_external_change(), "reported once")
        self.assertEqual(self.cli_process("remove", "--id", "expansion:/b"), 0)
        manager.update(theme="light")   # pencere, izleyici sormadan once kendisi kaydetti
        self.assertTrue(manager.consume_external_change(), "an external change before an own save still counts")
        self.assertFalse(manager.consume_external_change())
        self.assertEqual(self.cli_process("list"), 0)
        self.assertEqual(self.cli_process("remove", "--id", "expansion:/nope"), 1)
        self.assertFalse(manager.consume_external_change(), "reading or a failed change rewrites nothing")

    def test_first_question_only_sets_the_starting_point(self):
        self.seed()
        fresh = SettingsManager(settings_path=str(self.tmp / "roaming" / "FlexiKey" / "other.json"))
        self.assertFalse(fresh.consume_external_change())
        fresh.save_settings(fresh.load_settings())
        self.assertFalse(fresh.consume_external_change())
        os.remove(fresh.settings_file)
        self.assertTrue(fresh.consume_external_change(), "a deleted file is a change too")

    def test_strict_transaction(self):
        manager = SettingsManager(settings_path=str(self.config))
        with self.assertRaises(SettingsUnavailable) as caught:
            with manager.transaction(strict=True):
                self.fail("must not run")
        self.assertEqual(caught.exception.reason, "missing")
        self.assertFalse(self.config.parent.exists())
        self.seed()
        with mock.patch.object(settings_manager, "atomic_write_bytes", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                with manager.transaction(strict=True) as settings:
                    settings["theme"] = "dark"
            with manager.transaction() as settings:   # pencerenin yolu: hata yine sessizce gunluge yazilir
                settings["theme"] = "dark"
        self.assertNotEqual(self.stored()["theme"], "dark")

    def test_window_and_cli_build_the_same_record(self):
        manager = self.seed()
        manager.add_expansion("/w", SECRET2, is_secret=True)
        manager.add_expansion("/r", "<b>x</b>", is_rich=True, is_secret=True)
        stored = self.stored()["expansions"]
        self.assertEqual(stored[0], settings_manager.new_expansion_record("/w", SECRET2, is_secret=True))
        self.assertNotIn("is_secret", stored[1], "rich text cannot be secret")


# --------------------------------------------------------------------------------------------- alt surec: main.py --cli
_PROBE_SCRIPT = r"""
import json, os, runpy, sys
root = os.environ["FK_CLI_ROOT"]
sys.path.insert(0, root)
sys.argv = [os.path.join(root, "main.py"), "--cli"] + json.loads(os.environ["FK_CLI_ARGS"])
code = None
try:
    runpy.run_path(os.path.join(root, "main.py"), run_name="__main__")
except SystemExit as exc:
    code = exc.code
mods = sys.modules
forbidden = ("src.app", "src.gui", "src.core.hotkey_manager", "src.core.input_backend", "src.core.clipboard_utils",
             "src.core.win_hotkey", "src.core.win_input", "keyboard", "pynput", "win32clipboard", "win32api",
             "src.utils.tektik", "src.utils.self_update", "src.utils.updater", "src.utils.startup",
             "src.utils.crashlog", "src.utils.theme_manager")
report = {
    "code": code,
    "qt": sorted(m for m in mods if m == "PyQt6" or m.startswith("PyQt6.")),
    "forbidden": sorted(m for m in mods if m in forbidden or any(m.startswith(f + ".") for f in forbidden)),
}
with open(os.environ["FK_CLI_REPORT"], "w", encoding="utf-8") as fh:
    json.dump(report, fh)
sys.exit(code)
"""


class MainEntryTests(unittest.TestCase):
    """Gercek giris noktasi alt surecte, borulu stdout ile (bir ajanin cagirdigi gibi); kullanici klasorleri ayri."""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="fk-entry-"))
        self.addCleanup(shutil.rmtree, self.base, True)
        for name in ("roaming", "local", "temp", "work"):
            (self.base / name).mkdir()

    def _run(self, *argv: str, stdin: bytes | None = None) -> tuple[int, list[dict], dict, bytes]:
        report = self.base / "report.json"
        env = dict(os.environ, FK_CLI_ROOT=str(ROOT), FK_CLI_ARGS=json.dumps(list(argv)), FK_CLI_REPORT=str(report),
                   APPDATA=str(self.base / "roaming"), LOCALAPPDATA=str(self.base / "local"),
                   TEMP=str(self.base / "temp"), TMP=str(self.base / "temp"))
        env.pop("FLEXIKEY_LOG_DIR", None)   # gunluk klasoru de sandik icinde: CLI'nin yazdigi her sey gorulsun
        proc = subprocess.run([sys.executable, "-B", "-c", _PROBE_SCRIPT], capture_output=True, env=env, timeout=180,
                              cwd=self.base / "work", input=stdin if stdin is not None else b"",
                              creationflags=NO_WINDOW)
        lines = [json.loads(line) for line in proc.stdout.decode("ascii").splitlines()]
        return proc.returncode, lines, json.loads(report.read_text(encoding="utf-8")), proc.stdout

    def seed(self):
        manager = SettingsManager(settings_path=str(self.base / "roaming" / "FlexiKey" / "config.json"))
        os.makedirs(os.path.dirname(manager.settings_file))
        data = manager.load_settings()
        data.update(hotkeys=[_hk("ctrl+alt+p", SECRET, secret=True)], expansions=[_exp("/a")])
        manager.save_settings(data)

    def assertNothingLoaded(self, report: dict) -> None:
        self.assertEqual(report["qt"], [], "no PyQt6 module is imported in the CLI branch")
        self.assertEqual(report["forbidden"], [], "no hook/hotkey/clipboard/window/Katılımsız/update module")

    def app_files(self) -> list[str]:
        found = []
        for root in (self.base / "roaming", self.base / "local"):
            found += sorted(str(p.relative_to(self.base)).replace("\\", "/") for p in root.rglob("*") if p.is_file())
        return found

    def test_read_commands_load_no_qt_and_write_nothing(self):
        self.seed()
        before = self.app_files()
        for argv in (("version",), ("help",), ("list",), ("status",), ("bogus",)):
            with self.subTest(argv=argv):
                code, lines, report, raw = self._run(*argv)
                self.assertEqual(code, 2 if argv == ("bogus",) else 0, lines)
                self.assertEqual(len(lines), 1)
                self.assertNotIn(b"\r\n", raw, "JSON Lines end with LF")
                self.assertNotIn(SECRET.strip().encode("utf-8"), raw)
                self.assertNothingLoaded(report)
        self.assertEqual(self.app_files(), before, "no settings, counters or logs are written")
        self.assertEqual(self.app_files(), ["roaming/FlexiKey/config.json"])

    def test_write_commands_from_stdin_and_relative_paths(self):
        self.seed()
        code, lines, report, _ = self._run("add-expansion", "--trigger", "/pw", "--secret", "--text-stdin",
                                           stdin=(SECRET2 + "\n").encode("utf-8"))
        self.assertEqual(code, 0, lines)
        self.assertNothingLoaded(report)
        self.assertEqual([line.get("stage") for line in lines[:-1]], ["reading_stdin"])
        code, lines, report, raw = self._run("export", "--out", "yedek.json")
        self.assertEqual((code, lines[-1]["secrets_skipped"]), (0, 2), lines)
        self.assertNothingLoaded(report)
        self.assertTrue((self.base / "work" / "yedek.json").is_file())
        code, lines, report, _ = self._run("remove", "--id", "expansion:/a")
        self.assertEqual(code, 0, lines)
        code, lines, report, _ = self._run("import", "yedek.json")
        self.assertEqual((code, lines[-1]["added"]), (0, {"hotkeys": 0, "expansions": 1}), lines)
        self.assertNothingLoaded(report)
        stored = SettingsManager(settings_path=str(self.base / "roaming" / "FlexiKey" / "config.json")).load_settings()
        self.assertEqual([(e["trigger"], e["replacement"]) for e in stored["expansions"]], [("/pw", SECRET2), ("/a", "uzun metin")])
        self.assertNotIn(SECRET2, (self.base / "roaming" / "FlexiKey" / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(self.app_files(), ["roaming/FlexiKey/config.json", "roaming/FlexiKey/config.json.bak",
                                            "roaming/FlexiKey/config.json.daily.bak"])

    def test_main_script_passes_the_exit_code(self):
        env = dict(os.environ, APPDATA=str(self.base / "roaming"), LOCALAPPDATA=str(self.base / "local"))
        proc = subprocess.run([sys.executable, "-B", str(ROOT / "main.py"), "--cli", "list"], capture_output=True,
                              timeout=120, stdin=subprocess.DEVNULL, env=env, cwd=self.base / "work",
                              creationflags=NO_WINDOW)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout.decode("ascii"))["error"]["code"], "settings_not_initialized")

    def test_cli_guard_comes_before_everything_else_in_main(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        guard = source.index('sys.argv[1] == "--cli"')
        for later in ("install_crash_log()", "os.chdir(", "wait_for_previous_instance", "time.sleep(",
                      "tektik_code = _tektik()",
                      "from PyQt6.QtWidgets import QApplication", "from src.app import FlexiKeyApp"):
            self.assertLess(guard, source.index(later), later)

    def test_cli_module_never_imports_the_hook_or_window_modules(self):
        import ast

        imported = set()
        for node in ast.walk(ast.parse((ROOT / "src" / "cli.py").read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                base = "." * node.level + (node.module or "")
                imported |= {base} | {f"{base}.{alias.name}" for alias in node.names}
            elif isinstance(node, ast.Import):
                imported |= {alias.name for alias in node.names}
        banned = ("hotkey_manager", "input_backend", "clipboard_utils", "win_hotkey", "win_input", "PyQt6", "keyboard",
                  "pynput", "win32", "self_update", "tektik", "startup", ".app", ".gui")
        self.assertEqual(sorted(m for m in imported if any(b in m for b in banned)), [])
        self.assertIn(".utils.updater", imported, "only as the last-resort version fallback")


if __name__ == "__main__":
    unittest.main()
