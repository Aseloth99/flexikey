"""FlexiKey komut satırı (betikler ve yapay zekâ ajanları için): ``FlexiKey.exe --cli <komut> [...]``.

Komutlar: ``list`` (kısayollar ve genişletmeler), ``add-expansion``, ``remove``, ``export``, ``import``, ``status``,
``help`` ve ``version``. Çıktı biçimi, çıkış kodları ve stdout'un konsolsuz exe'de nasıl yazıldığı ``utils/cli_io.py``'de.

``main.py`` bunu her şeyden ÖNCE çağırır: Katılımsız kurulum, güncelleme denemesi, tek kopya kilidi ve QApplication
yoktur; pencere, tepsi simgesi, bildirim ya da Açılışta Başlat kaydı da. Klavye kancası (keyboard / pynput), kısayol
kaydı, tuş gönderme ve pano modülleri hiç yüklenmez; Qt da yüklenmez. Açık FlexiKey'e hiçbir şey gönderilmez, o
açıkken de çalışır.

Gizli öğeler (``is_secret``, parola vb.): değerleri hiçbir çıktıya yazılmaz. ``list`` pencerenin listesindeki maskeyi
ve ``"secret": true`` verir; bu hesapta çözülemeyenlere ``"locked": true`` eklenir. ``export`` gizlileri hiç yazmaz.

Yazmalar (``add-expansion``, ``remove``, ``import``) pencerenin kayıt yolundan geçer: ``SettingsManager.transaction``
(katı kip: okunamayan/bozuk dosyada yedeğe ya da varsayılana dönülüp üzerine yazılmaz), gizli değerler dosyaya DPAPI
ile şifreli yazılır, kayıt atomiktir ve ``.bak`` yedeği alınır; süreçler arası kilit açık pencerenin aynı anda yaptığı
kaydın ezilmesini önler. Açık FlexiKey değişikliği dosya imzasından anlayıp listesini ve kısayollarını sessizce yeniden
yükler (``FlexiKeyApp._watch_settings_file``). İş mantığı kopyalanmaz: doğrulama, içe aktarma planı, dışa aktarılacak
kayıtlar ve eylem risk sınıfı pencerenin kullandığı işlevlerdir.
"""

from __future__ import annotations

import functools
import os
import re
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from html.parser import HTMLParser
from typing import Any, Iterator, Optional

from .utils.cli_io import Command, CliError, CliUsageError, Option, run

APP_ID = "FlexiKey"
PROGRAM = "FlexiKey.exe"
STDIN_LIMIT = 1024 * 1024  # --text-stdin: en çok bu kadar bayt okunur
IMPORT_LIMIT = 20 * 1024 * 1024  # import: dosya boyutu sınırı (bayt)
KINDS = ("expansions", "hotkeys")

DESCRIPTION = (
    "FlexiKey expands short triggers into text and runs actions from keyboard shortcuts. This command line lists, "
    "adds, removes, exports and imports expansions and hotkeys without opening a window. It never installs the "
    "keyboard hook, registers shortcuts, types text or touches the clipboard."
)
NOTES = [
    "Item ids look like expansion:<trigger> or hotkey:<shortcut>, with the trigger or shortcut exactly as 'list' "
    "shows it.",
    "Secret items (passwords) never show their value: 'list' shows the same mask as the window with \"secret\": "
    "true, and \"locked\": true when this Windows account cannot decrypt the value (it was saved on another account "
    "or PC). 'export' never writes secret items.",
    "add-expansion --secret saves the text encrypted for this Windows account, as the window does. Prefer "
    "--text-stdin for secrets: a --text value can be seen in the process list and in the shell history.",
    "Expansion texts can hold variables, filled in when they expand: {{date}} or {{tarih}} (optionally {{date+1}}, "
    "{{date-1m}}, {{date:d MMMM yyyy}}), {{time}} / {{saat}}, {{clipboard}} / {{pano}} (its plain text), {{cursor}} / "
    "{{imleç}} (where the cursor stops) and {{field:Name}} / {{alan:Ad}} (asked in a small window while expanding; "
    "{{field:Title=Mr|Ms}} offers choices). Unknown {{...}} stays as it is. Secret texts never use variables.",
    "Changes are saved the same way as in the window (an atomic save with a .bak backup). Before the first change of "
    "each day a copy of the settings file is also kept as config.json.daily.bak. A running FlexiKey (this version or "
    "later) notices them within about a second and reloads its expansions and hotkeys; nothing is sent to it.",
    "If a running FlexiKey keeps the settings file locked for more than 5 seconds, nothing is changed (error.code "
    "settings_busy); try again. A secret that cannot be encrypted is never saved (error.code encryption_failed, or "
    "encryption_unavailable on a system without Windows DPAPI).",
    "import adds the hotkeys and expansions of a FlexiKey export file that are not there yet; existing ones are kept "
    "(skipped[].reason exists). Other settings in the file (theme, behavior, updates) are ignored. Hotkeys that start "
    "programs, open files, run custom commands or shut down, restart, log off or empty the recycle bin are skipped "
    "unless --allow-risky is given, as the window warns before importing them.",
    "If FlexiKey has never been started on this Windows account, or its settings file cannot be read, nothing is "
    "changed (error.code settings_not_initialized, settings_unreadable or settings_corrupt). Opening FlexiKey once "
    "creates or repairs the file.",
    "Like every save in the window, a change drops entries of the settings file that FlexiKey cannot use (broken "
    "or incomplete ones) and keeps a copy of the original next to it (config.json.invalid-*); the result then has "
    "invalid_records_removed. 'list' and 'status' report them as invalid_records without changing anything.",
    "Relative paths are resolved against the current folder.",
    "Git Bash turns arguments that start with / into Windows paths (/sig becomes C:/Program Files/Git/sig). Write "
    "//sig there, or set MSYS2_ARG_CONV_EXCL='*' for the command.",
    "--text-stdin reads UTF-8. In Windows PowerShell 5.1 run '$OutputEncoding = [Text.UTF8Encoding]::new($false)' "
    "first, or non-ASCII letters arrive as '?'.",
    "From cmd.exe use 'start /wait' (or pipe the output) so the shell waits for the result and the exit code.",
]


# --------------------------------------------------------------------------------------------- sürüm
@functools.lru_cache(maxsize=1)
def _version() -> str:
    """UpdateChecker.CURRENT_VERSION. updater.py içe aktarılınca PyQt6.QtCore ve güncelleme modülleri yüklenir; bu
    yüzden sabit, modülün derlenmiş kodundaki sınıf gövdesinden modül çalıştırılmadan okunur (kaynakta ve exe'de).
    Okunamazsa modül içe aktarılır."""
    try:
        import dis
        import importlib.util
        import types

        spec = importlib.util.find_spec("src.utils.updater")
        code = spec.loader.get_code(spec.name) if spec is not None and spec.loader is not None else None
        for const in (code.co_consts if code is not None else ()):
            if isinstance(const, types.CodeType) and const.co_name == "UpdateChecker":
                previous = None
                for ins in dis.get_instructions(const):
                    if ins.opname == "STORE_NAME" and ins.argval == "CURRENT_VERSION":
                        if previous is not None and previous.opname == "LOAD_CONST" and isinstance(previous.argval, str):
                            return previous.argval
                        break
                    previous = ins
    except Exception:  # noqa: BLE001 - yedek yol aşağıda
        pass
    from .utils.updater import UpdateChecker

    return UpdateChecker.CURRENT_VERSION


# --------------------------------------------------------------------------------------------- ayar dosyası
def _settings_path() -> str:
    """Pencerenin kullandığı kullanıcı ayar dosyası (Windows: %APPDATA%\\FlexiKey\\config.json)."""
    from .utils.helpers import APP_ID as STORE_ID, get_user_config_dir

    return os.path.join(get_user_config_dir(STORE_ID), "config.json")


def _legacy_settings() -> Optional[str]:
    """Uygulama klasöründeki eski (henüz kullanıcı klasörüne taşınmamış) ayar dosyası; FlexiKey ilk açılışta taşır.
    Komut satırı onu okumaz: çağıranın klasöründeki ilgisiz bir config.json da hiç aranmaz."""
    from .utils.helpers import get_application_path

    path = os.path.join(get_application_path(), "config.json")
    return path if os.path.isfile(path) else None


def _manager():
    from .utils.settings_manager import SettingsManager

    return SettingsManager(settings_path=_settings_path())


def _not_initialized(path: str) -> CliError:
    if _legacy_settings():
        message = ("FlexiKey has not moved its settings to the user folder yet. Open FlexiKey once, then try again; "
                   "nothing was changed.")
    else:
        message = ("FlexiKey has not been started on this Windows account yet, so it has no settings file. Open "
                   "FlexiKey once, then try again; nothing was changed.")
    return CliError("settings_not_initialized", message, {"settings_file": path})


def _unavailable(exc, path: str) -> CliError:
    if exc.reason == "missing":
        return _not_initialized(path)
    if exc.reason == "busy":
        return CliError("settings_busy", "Another FlexiKey process kept the settings file locked for too long; nothing "
                        "was changed. Try again in a moment.", {"settings_file": path})
    if exc.reason == "corrupt":
        return CliError("settings_corrupt", f"The settings file is damaged ({exc.detail}); nothing was changed. Open "
                        "FlexiKey once: it restores the last backup.", {"settings_file": path})
    return CliError("settings_unreadable", f"The settings file could not be read ({exc.detail}); nothing was "
                    "changed. Another program may be using it; try again.", {"settings_file": path})


def _require_settings(sm) -> None:
    if not os.path.isfile(sm.settings_file):
        raise _not_initialized(sm.settings_file)


def _load():
    """Salt okuma: (yönetici, ayarlar). Dosyaya hiç yazılmaz."""
    from .utils.settings_manager import SettingsUnavailable

    sm = _manager()
    try:
        return sm, sm.load_settings_strict(quiet=True)
    except SettingsUnavailable as exc:
        raise _unavailable(exc, sm.settings_file) from None


@contextmanager
def _changing(sm) -> Iterator[dict]:
    """Pencerenin kayıt yolu, katı kipte (``transaction(strict=True)``): blok hatasız biterse kaydedilir. Kilit
    alınamazsa (``settings_busy``) ya da bir gizli değer şifrelenemezse (``encryption_failed``) hiçbir şey yazılmaz."""
    from .utils.settings_manager import SecretNotSealed, SettingsUnavailable

    try:
        with sm.transaction(strict=True) as settings:
            yield settings
    except SettingsUnavailable as exc:
        raise _unavailable(exc, sm.settings_file) from None
    except SecretNotSealed:
        raise CliError("encryption_failed", "Windows could not encrypt a secret item for this account, and secrets "
                       "are never saved unencrypted; nothing was saved.") from None
    except OSError as exc:
        raise CliError("save_failed", f"The settings could not be saved, nothing was changed: {exc}") from None


class _NothingToSave(Exception):
    """Değişiklik yok: kayıt yapılmadan bloktan çıkılır."""


def _cleaned(sm) -> dict:
    """Kayıtta, pencerenin her kaydında olduğu gibi, dosyadaki bozuk girdiler atıldı mı (özgün dosyanın kopyası
    yanında ``.invalid-*`` adıyla kalır)? Sonuca yalnızca öyleyse eklenir."""
    count = sm.last_load_info.get("invalid_records", 0)
    return {"invalid_records_removed": count} if count else {}


# --------------------------------------------------------------------------------------------- kayıtlar
def item_id(kind: str, key: str) -> str:
    return f"{kind}:{key}"


def _parse_id(text: str) -> tuple:
    kind, sep, key = str(text).partition(":")
    if not sep or kind not in ("expansion", "hotkey") or not key:
        raise ValueError(f"expected expansion:<trigger> or hotkey:<shortcut> as shown by 'list', got {text!r}")
    return kind, key


def _mask() -> str:
    """Pencerenin listesindeki gizli değer maskesi (iki dilde de aynı)."""
    from .utils.locales import t

    return t("secret_mask", "en")


class _TextOnly(HTMLParser):
    """Zengin metin genişletmenin (Qt HTML) düz metni: baş/stil içeriği atlanır, paragraf ve satır sonları korunur."""

    _SKIP = {"head", "style", "script", "title"}
    _BLOCKS = {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "blockquote"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self.skip += 1
        elif tag == "br":
            self.parts.append("\n")
        elif tag in self._BLOCKS and self.parts and not self.parts[-1].endswith("\n"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self._SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in self._BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        # Qt'nin HTML'inde metnin kendi satır sonları <p>/<br> ile yazılır; etiketler arasındaki satır sonları biçimdir
        if self.skip or (not data.strip() and "\n" in data):
            return
        self.parts.append(data)


def plain_text(html: str) -> str:
    parser = _TextOnly()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # noqa: BLE001 - bozuk HTML: ham metin
        return str(html or "")
    lines = [line.rstrip() for line in "".join(parser.parts).split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip("\n")


def _expansion_item(record: dict, mask: str) -> dict:
    from .utils.settings_manager import expansion_options, is_locked_secret, is_secret_record

    secret = is_secret_record(record)
    rich = bool(record.get("is_rich")) and not secret
    value = record.get("replacement", "")
    options = expansion_options(record)
    item = {
        "id": item_id("expansion", record.get("trigger", "")),
        "kind": "expansion",
        "trigger": record.get("trigger", ""),
        "text": mask if secret else (plain_text(value) if rich else value),
        "enabled": bool(record.get("enabled", True)),
        "rich": rich,
        "secret": secret,
        "case": "adapt" if options.adapt_case else "exact",
        "immediate": options.immediate,
        "variables": options.dynamic,
    }
    if secret and is_locked_secret(record):
        item["locked"] = True
    return item


def _hotkey_item(record: dict, mask: str) -> dict:
    from .utils.settings_manager import is_locked_secret, is_secret_record

    action = record.get("action_type", "")
    secret = action == "text" and is_secret_record(record)
    rich = action == "text" and bool(record.get("is_rich")) and not secret
    value = record.get("action_value", "")
    item = {
        "id": item_id("hotkey", record.get("shortcut", "")),
        "kind": "hotkey",
        "shortcut": record.get("shortcut", ""),
        "action": action,
        "value": mask if secret else (plain_text(value) if rich else value),
        "enabled": bool(record.get("enabled", True)),
        "rich": rich,
        "secret": secret,
    }
    if secret and is_locked_secret(record):
        item["locked"] = True
    return item


def _is_secret_item(kind: str, record: dict) -> bool:
    from .utils.settings_manager import is_secret_record

    return is_secret_record(record) and (kind == "expansions" or record.get("action_type") == "text")


# --------------------------------------------------------------------------------------------- açık uygulama
def _temp_dir() -> str:
    """Qt'nin QDir.tempPath()'i ile aynı klasör (Windows: GetTempPath)."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.GetTempPathW.argtypes, k32.GetTempPathW.restype = [wintypes.DWORD, wintypes.LPWSTR], wintypes.DWORD
            buf = ctypes.create_unicode_buffer(32768)
            size = k32.GetTempPathW(32768, buf)
            if 0 < size < 32768:
                return buf.value
        except Exception:  # noqa: BLE001
            pass
    return tempfile.gettempdir()


def _app_running() -> bool:
    """Pencereli FlexiKey bu hesapta açık mı? Tek kopya kilit dosyasındaki süreç numarası yaşayan, kilit dosyasından önce
    başlamış bir FlexiKey (ya da kaynaktan çalışan Python) süreci mi? Yalnızca okunur; açık uygulamaya bağlanılmaz."""
    path = os.path.join(_temp_dir(), "FlexiKey.single.lock")
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            first = handle.readline().strip()
        written = os.path.getmtime(path)
    except OSError:
        return False
    if not first.isdigit() or int(first) == os.getpid():
        return False
    pid = int(first)
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except PermissionError:
            return True
        except OSError:
            return False
        return True
    from .utils.cli_io import _Win32  # aynı süreç/kimlik yardımcıları (uygulama içi)

    try:
        api = _Win32()
        handle = api.open_process(pid)
        if handle is None:
            return False
        try:
            alive = api.k32.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT: süreç sürüyor
            image = os.path.basename(api.image_path(handle) or "").casefold()
        finally:
            api.k32.CloseHandle(handle)
        started = api.creation_time(pid)
    except Exception:  # noqa: BLE001
        return False
    if not alive or not ("flexikey" in image or image.startswith("python")):
        return False
    if started is not None:
        started_unix = started / 10_000_000 - 11_644_473_600  # FILETIME (1601) -> Unix zamanı
        if started_unix > written + 5:
            return False  # numara kilit dosyasından sonra başlayan başka bir sürece verilmiş
    return True


# --------------------------------------------------------------------------------------------- list / status
def _list(ctx) -> dict:
    kind = ctx.opts["kind"]
    sm, settings = _load()
    mask = _mask()
    items: list[dict] = []
    if kind in (None, "hotkeys"):
        items += [_hotkey_item(record, mask) for record in settings.get("hotkeys") or []]
    if kind in (None, "expansions"):
        items += [_expansion_item(record, mask) for record in settings.get("expansions") or []]
    return {"kind": kind or "all", "count": len(items), "items": items,
            "invalid_records": sm.last_load_info.get("invalid_records", 0)}


def _status(ctx) -> dict:
    path = _settings_path()
    info: dict[str, Any] = {"app": APP_ID, "version": _version(), "app_running": _app_running(), "settings_file": path}
    try:
        sm, settings = _load()
    except CliError as exc:
        state = {"settings_not_initialized": "missing", "settings_corrupt": "corrupt"}.get(exc.code, "unreadable")
        info.update({"settings_state": state, "settings_message": exc.message})
        return info
    hotkeys = settings.get("hotkeys") or []
    expansions = settings.get("expansions") or []
    info.update({
        "settings_state": "ok",
        "hotkeys": len(hotkeys),
        "hotkeys_enabled": sum(1 for r in hotkeys if r.get("enabled", True)),
        "expansions": len(expansions),
        "expansions_enabled": sum(1 for r in expansions if r.get("enabled", True)),
        "secrets": sum(1 for r in hotkeys if _is_secret_item("hotkeys", r))
        + sum(1 for r in expansions if _is_secret_item("expansions", r)),
        "locked_secrets": sm.last_load_info.get("locked_secrets", 0),
        "invalid_records": sm.last_load_info.get("invalid_records", 0),
    })
    return info


# --------------------------------------------------------------------------------------------- add-expansion
def _read_stdin_bytes(limit: int) -> bytes:
    """stdin'in tamamı (en çok ``limit`` bayt + 1). Konsolsuz exe'de ``sys.stdin`` olmayabilir: devralınan tanıtıcı
    doğrudan okunur."""
    stream = getattr(sys.stdin, "buffer", None)
    if stream is not None:
        try:
            return stream.read(limit + 1) or b""
        except (OSError, ValueError):
            pass
    if os.name != "nt":
        return b""
    import ctypes
    import msvcrt

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetStdHandle.argtypes, k32.GetStdHandle.restype = [ctypes.c_uint32], ctypes.c_void_p
    handle = k32.GetStdHandle(0xFFFFFFF6)  # STD_INPUT_HANDLE
    if not handle or handle == ctypes.c_void_p(-1).value:
        return b""
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb", closefd=False) as reader:
            return reader.read(limit + 1) or b""
    except OSError:
        return b""


def _decode_stdin(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        import locale

        return data.decode(locale.getpreferredencoding(False) or "utf-8", errors="replace")


def _strip_one_line_break(text: str) -> str:
    """Borudan gelen metnin sonundaki TEK satır sonu (``echo``/``type`` ekler); metnin kendi boş satırları kalır."""
    if text.endswith("\r\n"):
        return text[:-2]
    if text.endswith("\n"):
        return text[:-1]
    return text


_STDIN_READS: list = []  # her stdin okumasının "bitti" olayı; biri bitmeden komut biterse main süreci sert kapatır


def _stop_reader(box: dict, done: threading.Event, wait: float = 2.0) -> None:
    """İptal: stdin'i okuyan iş parçacığının bekleyen okumasını iptal eder ve bitmesini bekler. Okuma, yorumlayıcı
    kapanırken (stdin nesnesi yok edilirken) dönerse süreç erişim ihlaliyle düşer; bu yüzden çıkıştan önce bitmeli
    (bitmezse main ``os._exit`` ile çıkar)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenThread.argtypes, k32.OpenThread.restype = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], \
            wintypes.HANDLE
        k32.CancelSynchronousIo.argtypes, k32.CancelSynchronousIo.restype = [wintypes.HANDLE], wintypes.BOOL
        k32.CloseHandle.argtypes, k32.CloseHandle.restype = [wintypes.HANDLE], wintypes.BOOL
        deadline = time.monotonic() + wait
        while not done.is_set() and time.monotonic() < deadline:
            # iş parçacığı henüz okumaya girmemiş olabilir: kimliği yoksa ya da iptal boşa düştüyse yeniden denenir
            handle = k32.OpenThread(0x0001, False, box["tid"]) if box.get("tid") else None  # THREAD_TERMINATE hakkı
            if handle:
                k32.CancelSynchronousIo(handle)
                k32.CloseHandle(handle)
            done.wait(0.05)
    except Exception:  # noqa: BLE001 - son çare main'deki os._exit
        pass


def _unfinished_stdin_read() -> bool:
    return any(not done.is_set() for done in _STDIN_READS)


def _read_text_stdin(ctx) -> str:
    """stdin'i ayrı iş parçacığında okur: beklerken (ör. açık kalan boru) Ctrl+C ya da exe'nin sonlandırılması komutu
    hemen ``cancelled`` ile bitirir ve hiçbir şey kaydedilmez; bekleyen okuma iptal edilir."""
    ctx.progress(stage="reading_stdin")
    box: dict[str, Any] = {}
    done = threading.Event()

    def work() -> None:
        box["tid"] = threading.get_native_id()
        try:
            box["data"] = _read_stdin_bytes(STDIN_LIMIT)
        except BaseException as exc:  # noqa: BLE001 - ana iş parçacığında raporlanır
            box["error"] = exc
        finally:
            done.set()

    _STDIN_READS.append(done)  # başlatmadan önce: kesme tam başlatırken gelse de okuma unutulmaz
    try:
        threading.Thread(target=work, name="cli-stdin", daemon=True).start()
        while not done.wait(0.1):
            pass
    except BaseException:
        _stop_reader(box, done)
        raise
    if "error" in box:
        raise CliError("stdin_failed", f"stdin could not be read: {box['error']}")
    data = box["data"]
    if len(data) > STDIN_LIMIT:
        raise CliUsageError("text_too_long", f"The text from stdin is longer than {STDIN_LIMIT} bytes.")
    return _strip_one_line_break(_decode_stdin(data))


def _add_expansion(ctx) -> dict:
    from .utils.settings_manager import new_expansion_record

    trigger = ctx.opts["trigger"]
    if trigger is None:
        raise CliUsageError("missing_option", "'add-expansion' needs --trigger.")
    trigger = trigger.strip()
    if not trigger:
        raise CliUsageError("invalid_value", "--trigger is empty.")
    given, from_stdin, secret = ctx.opts["text"] is not None, ctx.opts["text_stdin"], ctx.opts["secret"]
    if given and from_stdin:
        raise CliUsageError("invalid_value", "Give the text with --text or --text-stdin, not both.")
    if not given and not from_stdin:
        raise CliUsageError("missing_option", "'add-expansion' needs --text, or --text-stdin to read it from stdin.")
    sm = _manager()
    _require_settings(sm)
    text = _read_text_stdin(ctx) if from_stdin else ctx.opts["text"]
    if not secret:
        text = text.strip()  # pencere gibi: düz metnin baştaki/sondaki boşlukları atılır (gizli değer olduğu gibi)
    if not text.strip():
        raise CliUsageError("empty_text", "The text is empty.")
    if secret and ("\n" in text or "\r" in text):
        raise CliUsageError("invalid_value", "A secret is a single line (as in the window); it contains a line break.")
    if secret:
        from .utils import secret_store

        if not secret_store.available():
            raise CliError("encryption_unavailable", "Secrets can only be saved encrypted, and this system has no "
                           "secret store (Windows DPAPI); nothing was saved.")
        if secret_store.protect(text) is None:
            raise CliError("encryption_failed", "Windows could not encrypt the secret for this account; nothing was "
                           "saved.")
    # pencere gibi: harf uyumu varsayılan olarak açık (yalnızca küçük harfli tetikleyicide ve düz metinde geçerli),
    # değişkenler metinde varsa doldurulur (--no-variables: {{...}} olduğu gibi yazılır)
    record = new_expansion_record(trigger, text, is_secret=secret, adapt_case=ctx.opts["case"] != "exact",
                                  immediate=bool(ctx.opts["immediate"]),
                                  dynamic=False if ctx.opts["no_variables"] else None)
    ctx.finishing()
    with _changing(sm) as settings:
        for existing in settings["expansions"]:
            if existing.get("trigger") == trigger:
                raise CliError("trigger_exists", f"An expansion with the trigger {trigger!r} already exists. Remove it "
                               "first (remove --id ...) to replace it; nothing was changed.",
                               {"id": item_id("expansion", trigger)})
        settings["expansions"].append(record)
    return {"item": _expansion_item(record, _mask()), "app_running": _app_running(), **_cleaned(sm)}


# --------------------------------------------------------------------------------------------- remove
def _remove(ctx) -> dict:
    parsed = ctx.opts["id"]
    if parsed is None:
        raise CliUsageError("missing_option", "'remove' needs --id (see 'list').")
    kind, key = parsed
    wanted = item_id(kind, key)
    field, name = ("expansions", "trigger") if kind == "expansion" else ("hotkeys", "shortcut")
    sm = _manager()
    _require_settings(sm)
    ctx.finishing()
    removed: list[dict] = []
    with _changing(sm) as settings:
        def matches(record: dict) -> bool:
            return record.get(name) == key
        if kind == "hotkey" and not any(matches(r) for r in settings[field]):
            # kısayolda büyük/küçük harf ve boşluk fark etmez (Ctrl+Alt+P = ctrl+alt+p); tetikleyicide eder
            def matches(record: dict) -> bool:
                return _shortcut_key(record.get(name, "")) == _shortcut_key(key)
        keep = []
        for record in settings[field]:
            (removed if matches(record) else keep).append(record)
        if not removed:
            raise CliError("not_found", f"There is no item with the id {wanted!r}; run 'list' to see the ids. Nothing "
                           "was changed.", {"id": wanted})
        settings[field] = keep
    make = _expansion_item if kind == "expansion" else _hotkey_item
    return {"removed": make(removed[0], _mask()), "count": len(removed), "app_running": _app_running(),
            **_cleaned(sm)}


# --------------------------------------------------------------------------------------------- export
def _output_file(text: str, settings_file: str) -> str:
    full = os.path.abspath(os.path.expanduser(text))
    if os.path.isdir(full):
        raise CliUsageError("invalid_value", f"--out must be a file path, not a folder: {full}")
    folder = os.path.dirname(full)
    if not os.path.isdir(folder):
        raise CliUsageError("invalid_value", f"The folder for --out does not exist: {folder}")
    for own in (settings_file, settings_file + ".bak", settings_file + ".daily.bak"):
        same = os.path.normcase(full) == os.path.normcase(os.path.abspath(own))
        if not same and os.path.exists(full) and os.path.exists(own):
            try:
                same = os.path.samefile(full, own)
            except OSError:
                same = False
        if same:
            raise CliUsageError("invalid_value", f"--out must not be FlexiKey's own settings file: {full}")
    return full


def _export(ctx) -> dict:
    from .utils.helpers import atomic_write_json
    from .utils.settings_manager import exportable_records

    if ctx.opts["out"] is None:
        raise CliUsageError("missing_option", "'export' needs --out FILE.")
    target = _output_file(ctx.opts["out"], _settings_path())
    _sm, settings = _load()
    hotkeys = settings.get("hotkeys") or []
    expansions = settings.get("expansions") or []
    data = {"hotkeys": exportable_records(hotkeys, False), "expansions": exportable_records(expansions, False)}
    secrets = sum(1 for r in hotkeys if _is_secret_item("hotkeys", r)) + \
        sum(1 for r in expansions if _is_secret_item("expansions", r))
    ctx.finishing()
    try:
        atomic_write_json(target, data)
    except OSError as exc:
        raise CliError("write_failed", f"The file could not be written: {exc}") from None
    return {"file": target, "hotkeys": len(data["hotkeys"]), "expansions": len(data["expansions"]),
            "secrets_skipped": secrets}


# --------------------------------------------------------------------------------------------- import
_REASONS = (
    (re.compile(r"^kayıt bir sözlük değil$"), "the entry is not a JSON object"),
    (re.compile(r"^'([^']+)' anahtarı eksik$"), r"'\1' is missing"),
    (re.compile(r"^'([^']+)' metin değil$"), r"'\1' is not text"),
    (re.compile(r"^'([^']+)' boş$"), r"'\1' is empty"),
    (re.compile(r"^bilinmeyen eylem türü: (.*)$", re.S), r"unknown action type: \1"),
    (re.compile(r"^liste değil$"), "not a list"),
)


def english_reason(reason: str) -> str:
    """Pencerenin doğrulayıcısının (Türkçe) atlama nedeni -> İngilizce."""
    for pattern, replacement in _REASONS:
        if pattern.match(reason):
            return pattern.sub(replacement, reason)
    return reason


def _read_import_file(path: str) -> dict:
    import json

    full = os.path.abspath(os.path.expanduser(path))
    if os.path.isdir(full):
        raise CliUsageError("invalid_value", f"Give a FlexiKey export file, not a folder: {full}")
    if not os.path.isfile(full):
        raise CliUsageError("path_not_found", f"File not found: {full}")
    try:
        if os.path.getsize(full) > IMPORT_LIMIT:
            raise CliUsageError("invalid_file", f"The file is larger than {IMPORT_LIMIT // (1024 * 1024)} MB: {full}")
        with open(full, "rb") as handle:
            raw = handle.read()
    except OSError as exc:
        raise CliError("read_failed", f"The file could not be read: {exc}") from None
    try:
        data = json.loads(raw.decode("utf-8-sig"))  # pencere gibi: Not Defteri'nin BOM'una toleranslı
    except UnicodeDecodeError:
        raise CliUsageError("invalid_file", f"The file is not UTF-8 text: {full}") from None
    except ValueError as exc:
        raise CliUsageError("invalid_file", f"The file is not valid JSON ({exc}): {full}") from None
    if not isinstance(data, dict) or not ({"hotkeys", "expansions"} & set(data)):
        raise CliUsageError("invalid_file", f"The file has no FlexiKey hotkeys or expansions: {full}")
    return data


def _shortcut_key(shortcut: str) -> str:
    return "".join(str(shortcut).split()).casefold()


def _import(ctx) -> dict:
    from .core.action_policy import RISK_NORMAL, classify_action
    from .utils.settings_manager import prepare_import

    path = os.path.abspath(os.path.expanduser(ctx.args[0]))
    data = _read_import_file(path)
    sm = _manager()
    _require_settings(sm)
    plan = prepare_import(data, {"hotkeys": True, "expansions": True})
    invalid = []
    for kind, dropped in (("hotkey", plan["dropped_hotkeys"]), ("expansion", plan["dropped_expansions"])):
        for index, reason in dropped:
            if index < 0:
                invalid.append({"kind": kind, "reason": f"{kind}s is not a list"})
            else:
                invalid.append({"kind": kind, "index": index, "reason": english_reason(reason)})
    ignored = sorted(str(key) for key in data if key not in ("hotkeys", "expansions"))
    allow_risky = ctx.opts["allow_risky"]
    mask = _mask()
    added: list[dict] = []
    skipped: list[dict] = []
    ctx.finishing()
    try:
        with _changing(sm) as settings:
            for dropped in plan["dropped_secrets"]:   # ham config.json: başka hesabın/bilgisayarın şifreli değeri
                kind = "hotkey" if dropped["kind"] == "hotkeys" else "expansion"
                skipped.append({"id": item_id(kind, dropped["name"]), "kind": kind, "reason": dropped["reason"]})
            have_hotkeys = {_shortcut_key(r.get("shortcut", "")) for r in settings["hotkeys"]}
            have_triggers = {r.get("trigger") for r in settings["expansions"]}
            new_hotkeys: set = set()
            new_triggers: set = set()
            for record in plan["hotkeys"]:
                key = _shortcut_key(record["shortcut"])
                reason = None
                if classify_action(record["action_type"], record["action_value"]) != RISK_NORMAL and not allow_risky:
                    reason = "risky_action"
                elif key in have_hotkeys:
                    reason = "exists"
                elif key in new_hotkeys:
                    reason = "duplicate"
                if reason:
                    skipped.append({"id": item_id("hotkey", record["shortcut"]), "kind": "hotkey",
                                    "action": record["action_type"], "reason": reason})
                    continue
                settings["hotkeys"].append(record)
                new_hotkeys.add(key)
                added.append(_hotkey_item(record, mask))
            for record in plan["expansions"]:
                trigger = record["trigger"]
                reason = "exists" if trigger in have_triggers else ("duplicate" if trigger in new_triggers else None)
                if reason:
                    skipped.append({"id": item_id("expansion", trigger), "kind": "expansion", "reason": reason})
                    continue
                settings["expansions"].append(record)
                new_triggers.add(trigger)
                added.append(_expansion_item(record, mask))
            if not added:
                raise _NothingToSave()
    except _NothingToSave:
        pass
    return {
        "file": path,
        "added": {"hotkeys": sum(1 for i in added if i["kind"] == "hotkey"),
                  "expansions": sum(1 for i in added if i["kind"] == "expansion")},
        "items": added,
        "skipped": skipped,
        "invalid": invalid,
        "ignored_keys": ignored,
        "app_running": _app_running(),
        **(_cleaned(sm) if added else {}),
    }


# --------------------------------------------------------------------------------------------- komut tablosu
def build_commands() -> list[Command]:
    p = PROGRAM
    item = ("Item fields: id, kind (hotkey or expansion), trigger (expansions) or shortcut, action and value "
            "(hotkeys), text (expansions), enabled, rich, secret (true: the text or value is the window's mask, never "
            "the secret), locked (only for secrets this account cannot decrypt); expansions also have case (adapt or "
            "exact), immediate (expands without waiting for Space) and variables (the text's {{...}} variables are "
            "filled in).")
    return [
        Command(
            name="list", summary="List the hotkeys and expansions (secret values are masked).", handler=_list,
            options=[Option("--kind", "Only expansions or only hotkeys.", "KIND", choices=KINDS)],
            examples=[f"{p} --cli list", f"{p} --cli list --kind expansions"],
            result=f"Fields: kind (all, expansions or hotkeys), count, items, invalid_records (entries in the "
                   f"settings file that FlexiKey skips because they are broken). {item} Rich text is given as plain "
                   f"text.",
        ),
        Command(
            name="add-expansion", summary="Add a text expansion (optionally a secret one, saved encrypted).",
            handler=_add_expansion,
            options=[
                Option("--trigger", "What you type, e.g. /sig. Leading and trailing spaces are removed.", "TEXT"),
                Option("--text", "The text it expands to. Leading and trailing spaces and line breaks are removed, "
                       "as in the window (a --secret value is kept as given).", "TEXT"),
                Option("--text-stdin", "Read the text from stdin (UTF-8) instead; a final line break is removed."),
                Option("--secret", "A secret item (e.g. a password): saved encrypted for this Windows account and "
                       "never shown. It must be a single line."),
                Option("--case", "adapt (default, as in the window): typing the trigger capitalized or in capitals "
                       "gives the text the same way; only for lowercase triggers with plain text. exact: only the "
                       "trigger as written expands.", "MODE", choices=("adapt", "exact")),
                Option("--immediate", "Expand as soon as the trigger is typed, without waiting for Space."),
                Option("--no-variables", "Keep {{...}} in the text as it is instead of filling in variables."),
            ],
            examples=[f'{p} --cli add-expansion --trigger /sig --text "Best regards"',
                      f'{p} --cli add-expansion --trigger /today --text "{{{{date:d MMMM yyyy}}}}" --immediate',
                      f"{p} --cli add-expansion --trigger /pw --secret --text-stdin < password.txt"],
            result=f"Fields: item (the new expansion), app_running. {item} A trigger that already exists is "
                   f"error.code trigger_exists (exit code 1).",
        ),
        Command(
            name="remove", summary="Remove a hotkey or an expansion by its id.", handler=_remove,
            options=[Option("--id", "The id from 'list': expansion:<trigger> or hotkey:<shortcut>.", "ID",
                            convert=_parse_id)],
            examples=[f"{p} --cli remove --id expansion:/sig", f'{p} --cli remove --id "hotkey:ctrl+alt+m"'],
            result=f"Fields: removed (the item), count (records removed; more than 1 if the settings file held "
                   f"duplicates), app_running. {item} An unknown id is error.code not_found (exit code 1).",
        ),
        Command(
            name="export", summary="Write the hotkeys and expansions to a FlexiKey export file, without secrets.",
            handler=_export,
            options=[Option("--out", "The JSON file to write (replaced if it exists). The result file option "
                            "for this command is --result.", "FILE")],
            examples=[f"{p} --cli export --out flexikey-backup.json"],
            result="Fields: file, hotkeys, expansions (counts written), secrets_skipped (secret items left out). The "
                   "file can be imported in the window (Import) or with 'import'.",
        ),
        Command(
            name="import", summary="Add the hotkeys and expansions from a FlexiKey export file that are not there yet.",
            handler=_import, arguments="<file>", arguments_help="A FlexiKey export file (JSON).",
            min_args=1, max_args=1,
            options=[Option("--allow-risky", "Also import hotkeys that start programs, open files, run custom "
                            "commands or shut down, restart, log off or empty the recycle bin.")],
            examples=[f"{p} --cli import flexikey-backup.json", f"{p} --cli import shared.json --allow-risky"],
            result=f"Fields: file, added ({{hotkeys, expansions}}), items (the added items), skipped (id, kind, reason: "
                   f"exists, duplicate, risky_action, or secret_from_another_account for a secret encrypted on another "
                   f"Windows account or PC, e.g. in a copied config.json; action for hotkeys), invalid (kind, index, "
                   f"reason: entries that are not valid FlexiKey items), ignored_keys (other settings in the file, not imported), "
                   f"app_running. {item}",
        ),
        Command(
            name="status", summary="Show whether FlexiKey is running and how many items it has.", handler=_status,
            examples=[f"{p} --cli status"],
            result="Fields: app, version, app_running (the FlexiKey window app is running for this account), "
                   "settings_file, "
                   "settings_state (ok, missing, unreadable or corrupt; settings_message explains the last three), "
                   "and when ok: hotkeys, hotkeys_enabled, expansions, expansions_enabled, secrets, locked_secrets, "
                   "invalid_records.",
        ),
    ]


def _log_internal_error(exc: BaseException) -> None:
    from .utils.helpers import log_error

    log_error("Komut satiri beklenmeyen hata", exc)


def main(argv: list[str], writer=None) -> int:
    """``--cli`` sonrasındaki argümanlar -> çıkış kodu (0 başarı, 1 iş hatası, 2 kullanım hatası)."""
    code = run(
        argv, app=APP_ID, version=_version(), program=PROGRAM, description=DESCRIPTION, commands=build_commands(),
        writer=writer, notes=NOTES, on_internal_error=_log_internal_error,
    )
    if writer is None and _unfinished_stdin_read():
        # Sonuç yazıldı ama bir stdin okuması hâlâ takılı: yorumlayıcının kapanışı onu uyandırıp süreci düşürebilir.
        os._exit(code)
    return code
