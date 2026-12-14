"""Komut satiri, paketlenmis gercek exe ile uctan uca (Windows).

Yalnizca FK_CLI_EXE ortam degiskeni derlenmis FlexiKey.exe'yi gosterdiginde calisir; yoksa atlanir:

    set FK_CLI_EXE=<dist>\\FlexiKey.exe && python -m unittest tests.test_cli_exe

Denetlenenler: borulu stdout'ta ASCII JSON satirlari ve cikis kodlari, surumun exe'de de guncelleme modulu
yuklenmeden okunmasi, list / add-expansion (gizli deger borudan) / remove / export / import akisi, gizli degerin hicbir
ciktida gorunmemesi ve diske sifreli yazilmasi, tek kopya kilidi tutulurken (FlexiKey acikken) calismasi ve acik
pencerenin kaydini beklemesi, Katilimsiz adli kopyanin --cli ile kurulum yapmamasi, terminalden cagrida ust konsola
yazmasi, stdin beklerken terminalde Ctrl+C ile (cikti dosyaya yonlendirilmisken de) ve cagiranin exe'yi
sonlandirmasiyla temiz iptal (hicbir sey kaydedilmez), calisan surecte hicbir Qt DLL'inin yuklenmemesi ve gorunur
pencere olmamasi.

Her test kendi gecici APPDATA / LOCALAPPDATA / TEMP klasorunu kullanir (exe ortami devralir): kullanicinin gercek
FlexiKey ayarlarina ve acik FlexiKey'ine dokunulmaz. Terminal denemeleri gizli bir konsolda (CREATE_NO_WINDOW) calisan
yardimci betikle yapilir; masaustunde hicbir pencere acilmaz, kayit defterine yazilmaz.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import _support  # noqa: F401  (proje koku, gunluk klasoru, kayit defteri korumasi)
from _support import ROOT

from src.utils.settings_manager import SettingsManager

EXE = os.environ.get("FK_CLI_EXE", "")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
START_LIMIT = 30.0  # tek dosya exe'nin acilip sonucu yazmasi icin genis ust sinir (sn)
PYDLL = f"python{sys.version_info[0]}{sys.version_info[1]}.dll"  # exe ayni Python surumuyle derlenir
SECRET = "Gizli!Parola 42"
# qt6core.dll yuklu olur: PyInstaller'in PyQt6 calisma zamani kancasi (pyi_rth_pyqt6) her paketlenmis PyQt6
# programinda, main.py calismadan once PyQt6.QtCore'u ice aktarip qt.conf kaydeder. Pencere/ag katmani yuklenmemeli.
QT_DLLS = ("qt6gui.dll", "qt6widgets.dll", "qt6network.dll")

# Gizli konsolda calisan yardimci: exe'yi baslatir, surec agacini, yuklu modulleri ve pencereleri inceler.
_HARNESS = r'''
import ctypes, json, os, subprocess, sys, time
from ctypes import wintypes

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
u32 = ctypes.WinDLL("user32", use_last_error=True)
INVALID = ctypes.c_void_p(-1).value
PYDLL = os.environ["FK_HARNESS_PYDLL"]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]


class MODULEENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("th32ModuleID", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("GlblcntUsage", wintypes.DWORD), ("ProccntUsage", wintypes.DWORD),
                ("modBaseAddr", ctypes.c_void_p), ("modBaseSize", wintypes.DWORD), ("hModule", wintypes.HMODULE),
                ("szModule", wintypes.WCHAR * 256), ("szExePath", wintypes.WCHAR * 260)]


k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
k32.Module32FirstW.argtypes = k32.Module32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
k32.CloseHandle.argtypes = [wintypes.HANDLE]
k32.CreateFileW.restype = wintypes.HANDLE
k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                            wintypes.DWORD, wintypes.HANDLE]


def processes():
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    out = {}
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    ok = k32.Process32FirstW(snap, ctypes.byref(entry))
    while ok:
        out[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile)
        ok = k32.Process32NextW(snap, ctypes.byref(entry))
    k32.CloseHandle(snap)
    return out


def descendants(pid):
    table = processes()
    found, frontier = [], [pid]
    while frontier:
        parent = frontier.pop()
        for child, (ppid, name) in table.items():
            if ppid == parent and child not in found:
                found.append(child)
                frontier.append(child)
    return [(p, table[p][1]) for p in found]


def modules(pid):
    for _ in range(20):
        snap = k32.CreateToolhelp32Snapshot(0x8 | 0x10, pid)
        if snap and snap != INVALID:
            break
        time.sleep(0.05)
    else:
        return None
    names = []
    entry = MODULEENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    ok = k32.Module32FirstW(snap, ctypes.byref(entry))
    while ok:
        names.append(entry.szModule.lower())
        if entry.szModule.lower() == PYDLL:
            report["extraction_dir"] = os.path.dirname(entry.szExePath)
        ok = k32.Module32NextW(snap, ctypes.byref(entry))
    k32.CloseHandle(snap)
    return names


def visible_windows(pids):
    found = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        owner = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value in pids and u32.IsWindowVisible(hwnd):
            found.append(owner.value)
        return True

    u32.EnumWindows(proc(cb), 0)
    return found


class COORD(ctypes.Structure):
    _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]


class INFO(ctypes.Structure):
    _fields_ = [("dwSize", COORD), ("dwCursorPosition", COORD), ("wAttributes", wintypes.WORD),
                ("srWindow", ctypes.c_short * 4), ("dwMaximumWindowSize", COORD)]


k32.SetConsoleScreenBufferSize.argtypes = [wintypes.HANDLE, COORD]


def widen_console():
    handle = k32.CreateFileW("CONOUT$", 0xC0000000, 3, None, 3, 0, None)
    k32.SetConsoleScreenBufferSize(handle, COORD(4000, 400))
    k32.CloseHandle(handle)


def console_text():
    handle = k32.CreateFileW("CONOUT$", 0xC0000000, 3, None, 3, 0, None)
    if not handle or handle == INVALID:
        return None
    info = INFO()
    k32.GetConsoleScreenBufferInfo(handle, ctypes.byref(info))
    width, height = info.dwSize.X, info.dwCursorPosition.Y + 1
    buf = ctypes.create_unicode_buffer(width * height)
    read = wintypes.DWORD()
    k32.ReadConsoleOutputCharacterW(handle, buf, width * height, COORD(0, 0), ctypes.byref(read))
    k32.CloseHandle(handle)
    text = buf.value[: read.value]
    return [text[i:i + width].rstrip() for i in range(0, len(text), width)]


def waiting(rows):
    return any('"stage":"reading_stdin"' in r for r in rows)


mode, report_path, exe = sys.argv[1], sys.argv[2], sys.argv[3]
args = sys.argv[4:]
report = {}
widen_console()
if mode == "console":
    # Hicbir sey yonlendirilmez: pencere alt sistemli exe'nin std tanitici yok -> ust konsola baglanmali.
    t0 = time.time()
    report["code"] = subprocess.run([exe] + args, timeout=180).returncode
    report["seconds"] = time.time() - t0
    report["console"] = console_text()
elif mode == "console_ctrl_c":
    # Terminalde stdin'i borudan alan, stdin beklerken (boru acik kaliyor) Ctrl+C'ye basilan komut: "type x | exe" gibi
    # stdout konsoldur (stdin verilince Popen yardimcinin stdout'unu -NUL- da gecirirdi).
    conout = open("CONOUT$", "w")
    proc = subprocess.Popen([exe] + args, stdin=subprocess.PIPE, stdout=conout, stderr=conout)
    deadline = time.time() + 120
    while time.time() < deadline and proc.poll() is None:
        if waiting(console_text() or []):
            break
        time.sleep(0.2)
    k32.SetConsoleCtrlHandler(None, True)  # bu yardimci Ctrl+C'yi yok saysin (exe zaten baslatildi)
    sent = time.time()
    k32.GenerateConsoleCtrlEvent(0, 0)
    report["code"] = proc.wait(120)
    report["after_ctrl_c"] = time.time() - sent
    report["console"] = console_text()
    proc.stdin.close()
elif mode == "redirect_ctrl_c":
    # Terminalde "> dosya" ile stdin bekleyen komut + Ctrl+C: cikti dosyaya gider, exe konsola yalnizca olaylar icin baglanir.
    log_path = report_path + ".jsonl"
    with open(log_path, "wb") as fh:
        proc = subprocess.Popen([exe] + args, stdout=fh, stdin=subprocess.PIPE)
        deadline = time.time() + 120
        while time.time() < deadline and proc.poll() is None:
            with open(log_path, "rb") as reader:
                if waiting(reader.read().decode("utf-8", "replace").splitlines()):
                    break
            time.sleep(0.2)
        k32.SetConsoleCtrlHandler(None, True)
        sent = time.time()
        k32.GenerateConsoleCtrlEvent(0, 0)
        report["code"] = proc.wait(120)
        report["after_ctrl_c"] = time.time() - sent
        proc.stdin.close()
    with open(log_path, "rb") as reader:
        report["raw_ascii"] = reader.read().isascii()
    with open(log_path, encoding="utf-8") as reader:
        report["lines"] = [json.loads(row) for row in reader.read().splitlines() if row.strip()]
elif mode == "inspect_and_kill":
    proc = subprocess.Popen([exe] + args, stdout=subprocess.PIPE, stdin=subprocess.PIPE,
                            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    lines, sent = [], None
    for raw in proc.stdout:
        obj = json.loads(raw)
        lines.append(obj)
        if sent is None and obj.get("stage") == "reading_stdin":
            time.sleep(0.3)
            tree = descendants(proc.pid)
            report["tree"] = tree
            own = os.path.basename(exe).lower()
            report["modules"] = {str(p): modules(p) for p, name in tree if name.lower() == own}
            report["visible_windows"] = visible_windows({proc.pid} | {p for p, _ in tree})
            sent = time.time()
            proc.kill()  # cagiranin zaman asimi gibi: yalnizca baslattigi sureci (tek dosya baslaticisi) sonlandirir
    proc.wait(120)
    report["after_kill"] = None if sent is None else time.time() - sent
    report["lines"] = lines
    proc.stdin.close()
    time.sleep(0.5)
    report["left_over"] = [p for p, _ in report.get("tree", []) if p in processes()]
    extraction = report.get("extraction_dir")
    deadline = time.time() + 20
    while extraction and os.path.isdir(extraction) and time.time() < deadline:
        time.sleep(0.25)
    report["extraction_left"] = bool(extraction and os.path.isdir(extraction))
with open(report_path, "w", encoding="utf-8") as fh:
    json.dump(report, fh)
'''


def _hk(shortcut, value, action="text", secret=False):
    record = {"shortcut": shortcut, "action_type": action, "action_value": value, "enabled": True, "is_rich": False}
    if secret:
        record["is_secret"] = True
    return record


def _exp(trigger, value, secret=False):
    record = {"trigger": trigger, "replacement": value, "enabled": True, "is_rich": False}
    if secret:
        record["is_secret"] = True
    return record


@unittest.skipUnless(sys.platform == "win32" and EXE and os.path.isfile(EXE), "set FK_CLI_EXE to the built exe")
class PackagedCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fk-exe-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for name in ("roaming", "local", "temp", "work"):
            (self.tmp / name).mkdir()
        self.env = dict(os.environ, APPDATA=str(self.tmp / "roaming"), LOCALAPPDATA=str(self.tmp / "local"),
                        TEMP=str(self.tmp / "temp"), TMP=str(self.tmp / "temp"))
        self.env.pop("FLEXIKEY_LOG_DIR", None)   # exe'nin gunluge yazdigi her sey sandik icinde gorulsun
        self.config = self.tmp / "roaming" / "FlexiKey" / "config.json"

    def run_exe(self, *args: str, stdin: bytes | None = None, exe: str | None = None, env=None):
        t0 = time.time()
        proc = subprocess.run([exe or EXE, "--cli", *args], capture_output=True, input=stdin,
                              stdin=None if stdin is not None else subprocess.DEVNULL, env=env or self.env,
                              timeout=180, creationflags=NO_WINDOW, cwd=self.tmp / "work")
        elapsed = time.time() - t0
        lines = [json.loads(line) for line in proc.stdout.decode("ascii").splitlines()]
        return proc.returncode, lines, proc.stdout, elapsed

    def seed(self) -> SettingsManager:
        self.config.parent.mkdir(parents=True)
        manager = SettingsManager(settings_path=str(self.config))
        data = manager.load_settings()
        data.update(hotkeys=[_hk("ctrl+alt+p", SECRET, secret=True), _hk("ctrl+alt+n", "notepad.exe", "run_program")],
                    expansions=[_exp("/sig", "Saygılarımla")])
        manager.save_settings(data)
        return manager

    def stored(self) -> dict:
        return SettingsManager(settings_path=str(self.config)).load_settings()

    def _harness(self, mode: str, *args: str) -> dict:
        script = self.tmp / "harness.py"
        script.write_text(_HARNESS, encoding="utf-8")
        report = self.tmp / f"harness_{mode}.json"
        env = dict(self.env, FK_HARNESS_PYDLL=PYDLL)
        subprocess.run([sys.executable, "-I", "-B", str(script), mode, str(report), EXE, *args], timeout=300,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=NO_WINDOW, env=env, cwd=self.tmp / "work")
        return json.loads(report.read_text(encoding="utf-8"))

    def app_files(self) -> list[str]:
        found = []
        for root in (self.tmp / "roaming", self.tmp / "local"):
            found += sorted(str(p.relative_to(self.tmp)).replace("\\", "/") for p in root.rglob("*") if p.is_file())
        return found

    # ------------------------------------------------------------------ temel
    def test_version_piped_is_one_lf_json_line_and_quick(self):
        source = (ROOT / "src" / "utils" / "updater.py").read_text(encoding="utf-8")
        expected = re.search(r'CURRENT_VERSION = "([^"]+)"', source).group(1)
        code, lines, raw, elapsed = self.run_exe("version")
        self.assertEqual((code, lines), (0, [{"ok": True, "command": "version", "app": "FlexiKey",
                                              "version": expected}]))
        self.assertTrue(raw.endswith(b"}\n") and b"\r" not in raw)
        self.assertLess(elapsed, START_LIMIT)
        self.assertEqual(self.app_files(), [], "nothing is written")

    def test_help_and_exit_codes(self):
        code, lines, _, _ = self.run_exe("help")
        self.assertEqual(code, 0)
        self.assertEqual([c["name"] for c in lines[-1]["commands"]],
                         ["list", "add-expansion", "remove", "export", "import", "status", "help", "version"])
        code, lines, _, _ = self.run_exe("bogus")
        self.assertEqual((code, lines[-1]["error"]["code"]), (2, "unknown_command"))
        code, lines, _, _ = self.run_exe("import", "yok.json")
        self.assertEqual((code, lines[-1]["error"]["code"]), (2, "path_not_found"))
        code, lines, _, _ = self.run_exe("list")
        self.assertEqual((code, lines[-1]["error"]["code"]), (1, "settings_not_initialized"))
        self.assertEqual(self.app_files(), [], "nothing is created for a missing settings file")

    def test_list_add_remove_export_import_never_show_a_secret(self):
        self.seed()
        outputs = []
        code, lines, raw, _ = self.run_exe("list")
        outputs.append(raw)
        self.assertEqual(code, 0, lines)
        items = {item["id"]: item for item in lines[-1]["items"]}
        self.assertEqual((items["hotkey:ctrl+alt+p"]["value"], items["hotkey:ctrl+alt+p"]["secret"]), ("•" * 8, True))
        self.assertEqual(items["expansion:/sig"]["text"], "Saygılarımla")
        self.assertTrue(raw.isascii())
        code, lines, raw, _ = self.run_exe("add-expansion", "--trigger", "/pw", "--secret", "--text-stdin",
                                           stdin=(SECRET + "\r\n").encode("utf-8"))
        outputs.append(raw)
        self.assertEqual(code, 0, lines)
        self.assertEqual(lines[0], {"event": "progress", "stage": "reading_stdin"})
        code, lines, raw, _ = self.run_exe("add-expansion", "--trigger", "/çay", "--text", "Çay hazır şğü")
        outputs.append(raw)
        self.assertEqual(code, 0, lines)
        code, lines, raw, _ = self.run_exe("export", "--out", "yedek.json", "--result", "sonuc.json")
        outputs.append(raw)
        self.assertEqual((code, lines[-1]["secrets_skipped"], lines[-1]["expansions"]), (0, 2, 2), lines)
        exported = (self.tmp / "work" / "yedek.json").read_text(encoding="utf-8")
        self.assertIn("Çay hazır şğü", exported)
        self.assertEqual(json.loads((self.tmp / "work" / "sonuc.json").read_text(encoding="utf-8")), lines[-1])
        code, lines, raw, _ = self.run_exe("remove", "--id", "expansion:/çay")
        outputs.append(raw)
        self.assertEqual((code, lines[-1]["count"]), (0, 1), lines)
        code, lines, raw, _ = self.run_exe("import", "yedek.json", "--allow-risky")
        outputs.append(raw)
        self.assertEqual(code, 0, lines)
        self.assertEqual(lines[-1]["added"], {"hotkeys": 0, "expansions": 1})
        self.assertEqual({s["reason"] for s in lines[-1]["skipped"]}, {"exists"})
        stored = self.stored()
        self.assertEqual([(e["trigger"], e["replacement"]) for e in stored["expansions"]],
                         [("/sig", "Saygılarımla"), ("/pw", SECRET), ("/çay", "Çay hazır şğü")])
        on_disk = self.config.read_text(encoding="utf-8")
        for text in [exported, on_disk] + [raw.decode("ascii") for raw in outputs]:
            self.assertNotIn(SECRET, text)
            self.assertNotIn(json.dumps(SECRET)[1:-1], text)
        self.assertEqual(on_disk.count("dpapi1:"), 2, "both secrets are encrypted in the file")
        self.assertEqual(self.app_files(), ["roaming/FlexiKey/config.json", "roaming/FlexiKey/config.json.bak",
                                            "roaming/FlexiKey/config.json.daily.bak"])
        code, lines, raw, _ = self.run_exe("version", SECRET)   # yanlış yere yazılmış parola çıktıya yansımaz
        self.assertEqual((code, lines[-1]["error"]["code"]), (2, "too_many_arguments"))
        self.assertNotIn(b"Gizli", raw)

    def test_a_save_lock_held_too_long_changes_nothing(self):
        """Açık pencere kilidi 5 sn'den uzun tutarsa exe kilitsiz yazıp onun kaydını ezmez: settings_busy, çıkış 1."""
        manager = self.seed()
        result: dict = {}
        with manager.transaction() as settings:
            worker = threading.Thread(target=lambda: result.setdefault(
                "out", self.run_exe("add-expansion", "--trigger", "/cli", "--text", "x")))
            worker.start()
            worker.join(90)   # exe kilit hâlâ tutulurken biter
            settings["expansions"].append(_exp("/pencere", "pencereden"))
        code, lines, _, elapsed = result["out"]
        self.assertEqual((code, lines[-1]["error"]["code"]), (1, "settings_busy"), lines)
        self.assertGreater(elapsed, 4.5, "it waited for the lock first")
        self.assertEqual([e["trigger"] for e in self.stored()["expansions"]], ["/sig", "/pencere"])

    def test_works_while_flexikey_runs_and_waits_for_its_save(self):
        from PyQt6.QtCore import QLockFile

        manager = self.seed()
        lock = QLockFile(str(self.tmp / "temp" / "FlexiKey.single.lock"))
        self.assertTrue(lock.tryLock(100))
        self.addCleanup(lock.unlock)
        code, lines, _, _ = self.run_exe("status")
        self.assertEqual(code, 0, lines)
        self.assertTrue(lines[-1]["app_running"], "the lock holder (this test process) counts as the running app")
        self.assertEqual((lines[-1]["hotkeys"], lines[-1]["expansions"], lines[-1]["secrets"]), (2, 1, 1))
        result: dict = {}

        def call():
            result["out"] = self.run_exe("add-expansion", "--trigger", "/cli", "--text", "komut satırı")

        with manager.transaction() as settings:   # acik pencere tam kaydederken
            worker = threading.Thread(target=call)
            worker.start()
            time.sleep(3.0)   # exe acilir ve kilitte bekler (kilit en cok 5 sn beklenir)
            self.assertTrue(worker.is_alive(), "the CLI waits for the window's save")
            settings["expansions"].append(_exp("/pencere", "pencereden"))
        worker.join(60)
        code, lines, _, _ = result["out"]
        self.assertEqual(code, 0, lines)
        self.assertTrue(lines[-1]["app_running"])
        self.assertEqual([e["trigger"] for e in self.stored()["expansions"]], ["/sig", "/pencere", "/cli"],
                         "neither change is lost")
        lock.unlock()
        code, lines, _, _ = self.run_exe("status")
        self.assertFalse(lines[-1]["app_running"])

    def test_katilimsiz_named_copy_does_not_install_in_cli_mode(self):
        from PyQt6.QtCore import QLockFile

        self.seed()
        copy = self.tmp / "FlexiKey-Katılımsız.exe"
        shutil.copy2(EXE, copy)
        root = self.tmp / "kok"
        root.mkdir()
        lock = QLockFile(str(self.tmp / "temp" / "FlexiKey.single.lock"))   # FlexiKey acik
        self.assertTrue(lock.tryLock(100))
        self.addCleanup(lock.unlock)
        env = dict(self.env, TEKTIK_TEST_KOK=str(root))
        for args, check in ((("version",), "version"), (("list",), "list"), (("status",), "status")):
            t0 = time.time()
            code, lines, _, _ = self.run_exe(*args, exe=str(copy), env=env)
            self.assertEqual((code, lines[-1]["command"]), (0, check), lines)
            self.assertLess(time.time() - t0, START_LIMIT)
        self.assertTrue(lines[-1]["app_running"])
        self.assertEqual([str(p) for p in root.rglob("*")], [], "nothing installed, no shortcut, no ledger")
        self.assertEqual(self.app_files(), ["roaming/FlexiKey/config.json"])

    # ------------------------------------------------------------------ terminal ve iptal
    def test_terminal_call_writes_to_the_parent_console(self):
        report = self._harness("console", "--cli", "version")
        self.assertEqual(report["code"], 0)
        rows = [row for row in report["console"] or [] if row.strip()]
        self.assertTrue(rows, "nothing reached the console")
        self.assertEqual(json.loads(rows[-1])["command"], "version")

    def test_ctrl_c_while_waiting_for_stdin_in_a_terminal_saves_nothing(self):
        self.seed()
        before = self.config.read_bytes()
        report = self._harness("console_ctrl_c", "--cli", "add-expansion", "--trigger", "/x", "--text-stdin",
                               "--secret")
        self.assertEqual(report["code"], 1, report["console"])
        rows = [row for row in report["console"] or [] if row.startswith("{")]
        self.assertEqual(json.loads(rows[0]), {"event": "progress", "stage": "reading_stdin"})
        self.assertEqual(json.loads(rows[-1])["error"]["code"], "cancelled")
        self.assertLess(report["after_ctrl_c"], 15)
        self.assertEqual(self.config.read_bytes(), before)

    def test_ctrl_c_cancels_even_when_the_output_is_redirected_to_a_file(self):
        self.seed()
        before = self.config.read_bytes()
        report = self._harness("redirect_ctrl_c", "--cli", "add-expansion", "--trigger", "/x", "--text-stdin")
        self.assertEqual(report["code"], 1, report["lines"][-1:])
        self.assertTrue(report["raw_ascii"])
        self.assertEqual(report["lines"][-1]["error"]["code"], "cancelled")
        self.assertLess(report["after_ctrl_c"], 15)
        self.assertEqual(self.config.read_bytes(), before)

    def test_running_cli_loads_no_qt_shows_no_window_and_stops_when_killed(self):
        self.seed()
        before = self.config.read_bytes()
        report = self._harness("inspect_and_kill", "--cli", "add-expansion", "--trigger", "/x", "--text-stdin")
        self.assertTrue(report.get("modules"), report)
        for pid, mods in report["modules"].items():
            self.assertIsNotNone(mods, f"modules of {pid} could not be read")
            for dll in QT_DLLS:
                self.assertNotIn(dll, mods)
        self.assertTrue(any(PYDLL in (m or []) for m in report["modules"].values()), report["modules"])
        self.assertEqual(report["visible_windows"], [], "no visible window")
        self.assertEqual(report["lines"][-1]["error"]["code"], "cancelled", "the result line still arrives")
        self.assertLess(report["after_kill"], 15)
        self.assertEqual(report["left_over"], [], "the CLI is gone")
        self.assertTrue(report.get("extraction_dir"), "sanity: the onefile extraction folder was seen")
        self.assertFalse(report["extraction_left"], "the orphaned extraction folder is removed")
        self.assertEqual(self.config.read_bytes(), before, "nothing was saved")


if __name__ == "__main__":
    unittest.main()
