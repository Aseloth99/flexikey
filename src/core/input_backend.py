"""Girdi arka ucu: küresel kısayol, tuş enjeksiyonu ve yazılan tuş akışı soyutlaması.

HotkeyWorker/HotkeyManager (hotkey_manager.py) yalnızca bu arayüzü tanır; platforma özgü kod burada:

  * WindowsKeyboardBackend  - Windows: ``keyboard`` kütüphanesi (düşük seviye kanca) + yazılan tuşlar
    için pynput. Önceki davranış AYNEN korunur (kanca sağlığı, özel API kurtarma, kısaltmalar).
  * PynputBackend           - macOS / Linux (X11): tek bir pynput dinleyicisi; kısayol eşleştirme,
    yazılan tuş akışı ve ``Controller`` ile enjeksiyon.
  * UnavailableBackend      - desteklenmeyen ortam (Wayland, X11 yok, macOS izni yok, bağımlılık yok):
    çökmek yerine "yumuşak" başarısızlık; kayıtlar sessizce atlanır, enjeksiyon açıklayıcı hata verir.

Hiçbir yerde import anında platforma özgü modül (keyboard, pynput, winreg...) yüklenmez; hepsi
``create_backend`` / yapıcılar içinde, platform denetiminden sonra yüklenir.
"""

from __future__ import annotations

import contextlib
import os
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, NamedTuple, Optional, Tuple

from src.utils import keynames
from src.utils import platform_utils
from src.utils.helpers import log_error, log_info, log_warning

# ------------------------------------------------------------------ durum / ortam denetimi
STATUS_OK = "ok"
STATUS_WAYLAND = "wayland"
STATUS_NO_DISPLAY = "no_display"
STATUS_MAC_PERMISSION = "macos_permission"
STATUS_MISSING_DEPENDENCY = "missing_dependency"

ALLOW_WAYLAND_ENV = "FLEXIKEY_ALLOW_WAYLAND"   # XWayland'de denemek isteyen ileri düzey kullanıcılar için


class BackendStatus(NamedTuple):
    ok: bool
    code: str
    detail: str = ""


OK_STATUS = BackendStatus(True, STATUS_OK)


class ExpansionPlan(NamedTuple):
    """Genişletme anında yapılacak iş (HotkeyWorker.plan_expansion üretir, arka uç uygular): yazılan tetikleyici
    (ve boşluk) geri silinir, ``text`` yazılır, imleç ``left`` adım sola gider, sonra ``after()`` çağrılır (ör. alan
    doldurma penceresini açtırır). ``rich``: metin HTML'dir (yazılmaz, yapıştırılır; yalnızca yazılan tuş akışı yolu).
    ``paste``: düz metin panodan yapıştırılır (panodan gelen satır sonları Enter olarak yazılmasın; sohbet
    programlarında Enter iletiyi gönderir)."""
    text: str
    left: int = 0
    after: Optional[Callable[[], None]] = None
    rich: bool = False
    paste: bool = False


class BackendUnavailable(RuntimeError):
    """Girdi arka ucu bu ortamda kullanılamıyor (ayrıntı: ``status``)."""

    def __init__(self, status: BackendStatus, message: str = ""):
        super().__init__(message or f"{status.code}: {status.detail}".strip(": "))
        self.status = status


def describe_status(status: BackendStatus, lang: Optional[str] = None) -> str:
    """Durumu kullanıcıya gösterilecek yerelleştirilmiş, nasıl düzeltileceğini anlatan metne çevirir."""
    from src.utils.locales import t
    if status.ok:
        return ""
    detail = status.detail
    if status.code == STATUS_MAC_PERMISSION:
        names = [t(f"input_perm_{part}", lang) for part in status.detail.split(",") if part]
        detail = ", ".join(names)
    key = f"input_status_{status.code}"
    template = t(key, lang)
    if template == key:
        return status.detail or status.code
    return template.format(detail)


def macos_permission_state(ax_probe: Optional[Callable[[], Optional[bool]]] = None,
                           listen_probe: Optional[Callable[[], Optional[bool]]] = None
                           ) -> Tuple[Optional[bool], Optional[bool]]:
    """(Erişilebilirlik, Girdi İzleme) izni: True/False, belirlenemezse None.

    Erişilebilirlik = ``AXIsProcessTrusted`` (tuş enjeksiyonu); Girdi İzleme =
    ``CGPreflightListenEventAccess`` (macOS 10.15+, küresel dinleme). Yalnızca macOS'ta, ctypes ile
    çağrılır; fonksiyon bulunamazsa None (bilinmiyor) döner ve engellenmez.
    """
    return (_call_probe(ax_probe or _default_ax_probe), _call_probe(listen_probe or _default_listen_probe))


def _call_probe(probe: Callable[[], Optional[bool]]) -> Optional[bool]:
    try:
        value = probe()
    except Exception:
        return None
    return None if value is None else bool(value)


def _load_mac_function(library: str, name: str):
    import ctypes
    import ctypes.util
    path = ctypes.util.find_library(library)
    if not path:
        return None
    function = getattr(ctypes.cdll.LoadLibrary(path), name, None)
    if function is not None:
        function.restype = ctypes.c_bool
        function.argtypes = []
    return function


def _default_ax_probe() -> Optional[bool]:
    function = _load_mac_function("ApplicationServices", "AXIsProcessTrusted")
    return None if function is None else function()


def _default_listen_probe() -> Optional[bool]:
    function = _load_mac_function("CoreGraphics", "CGPreflightListenEventAccess")
    return None if function is None else function()


def import_pynput_keyboard():
    """pynput.keyboard modülü. Linux'ta X sunucusuna bağlanamazsa ImportError verir."""
    from pynput import keyboard
    return keyboard


def check_environment(platform: Optional[str] = None, env: Optional[Mapping[str, str]] = None, *,
                      pynput_importer: Optional[Callable[[], Any]] = None,
                      mac_probe: Optional[Callable[[], Tuple[Optional[bool], Optional[bool]]]] = None
                      ) -> BackendStatus:
    """Küresel kısayol/enjeksiyon bu ortamda çalışabilir mi? Hiçbir şey kaydetmez/başlatmaz.

    Windows: her zaman uygun (``keyboard`` varlığı ``create_backend``'de denenir).
    Linux: Wayland oturumu (küresel kanca/enjeksiyon genelde çalışmaz) ve DISPLAY'sız oturum reddedilir.
    macOS: pynput yüklü mü ve Erişilebilirlik / Girdi İzleme izinleri verilmiş mi.
    """
    plat = platform_utils.current_platform(platform)
    if plat == platform_utils.WINDOWS:
        return OK_STATUS
    env = os.environ if env is None else env
    if plat == platform_utils.LINUX:
        session = platform_utils.linux_session_type(env)
        if session == platform_utils.SESSION_WAYLAND and not (env.get(ALLOW_WAYLAND_ENV) or "").strip():
            return BackendStatus(False, STATUS_WAYLAND, session)
        if not platform_utils.has_x11_display(env):
            return BackendStatus(False, STATUS_NO_DISPLAY, session)
    importer = pynput_importer or import_pynput_keyboard
    try:
        importer()
    except Exception as exc:     # ImportError (X yok / paket yok) ve pynput'un başlatma hataları
        return BackendStatus(False, STATUS_MISSING_DEPENDENCY, f"{type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ''}".strip())
    if plat == platform_utils.MACOS:
        accessibility, input_monitoring = (mac_probe or macos_permission_state)()
        missing = []
        if accessibility is False:
            missing.append("accessibility")
        if input_monitoring is False:
            missing.append("input_monitoring")
        if missing:
            return BackendStatus(False, STATUS_MAC_PERMISSION, ",".join(missing))
    return OK_STATUS


# ------------------------------------------------------------------ arayüz
def _noop() -> None:
    return None


class InputBackend:
    """Girdi arka ucu arayüzü. Yöntem adları ``keyboard`` kütüphanesininkilerle uyumludur."""

    name = "base"
    available = True
    status = OK_STATUS
    native_abbreviations = False   # düz metin kısaltmalarını arka uç kendisi eşleştirir mi?
    needs_watchdog = False         # düşük seviye kanca sağlık denetimi (yalnızca Windows)
    paste_keys = "ctrl+v"          # Yapıştırma kısayolu (macOS'ta win = Cmd)

    # küresel kısayollar --------------------------------------------------------------
    def add_hotkey(self, normalized: str, callback: Callable[[], None], suppress: bool = False,
                   timeout: float = 0.1) -> Callable[[], None]:
        raise NotImplementedError

    def remove_hotkey(self, handle_or_name: Any) -> None:
        raise NotImplementedError

    def unhook_all(self) -> None:
        raise NotImplementedError

    def hook(self, callback: Callable[[Any], Any]) -> Any:
        """Tüm tuş olaylarını izleyen dinleyici (kanca sağlık sınaması). Desteklenmiyorsa None."""
        return None

    # metin kısaltmaları (yalnızca native_abbreviations=True) -----------------------------
    def add_abbreviation(self, trigger: str, replacement: str, allow: Optional[Callable[[], bool]] = None,
                         router: Any = None) -> None:
        """allow: tetiklenince önce sorulur; False dönerse genişletme atlanır (yazılan metin olduğu gibi kalır).
        router: verilirse kayıt "esnek" yoldan genişler (harf uyumu, boşluk beklemeden, değişkenler): eşleşmeyi
        ``router.resolve_typed(kelime, anında)`` (snippets.Hit ya da None), yazılacağı ``router.plan_expansion(hit,
        anında)`` (ExpansionPlan ya da None = atla) söyler; yazarken ``router.injecting()`` bağlamı açılır (yazılanlar
        yazılan tuş akışına girmesin), yapıştırılacak metni ``router.deliver`` yazar. ``allow`` o zaman
        kullanılmaz."""
        raise NotImplementedError

    def remove_abbreviation(self, trigger: str) -> None:
        raise NotImplementedError

    # enjeksiyon --------------------------------------------------------------------------
    def write(self, text: str) -> None:
        raise NotImplementedError

    def send(self, keys: str) -> None:
        raise NotImplementedError

    def press_and_release(self, key: str) -> None:
        self.send(key)

    def press_left(self, count: int) -> None:
        """İmleci `count` adım sola götürür (değişkenli genişletmede imleç yeri)."""
        for _ in range(int(count)):
            self.press_and_release('left')

    def send_media(self, name: str) -> None:
        raise NotImplementedError

    # yazılan tuş akışı (zengin / yazılan metin genişletmeleri) ------------------------------
    def create_key_listener(self, on_key: Callable[[str, Optional[str]], None]) -> Any:
        """``on_key(kind, char)`` çağıran dinleyici (start/stop/is_alive). kind: char|space|enter|backspace|nav|
        shortcut|other (bkz. ``classify_pynput_key``). Desteklenmiyorsa None."""
        return None

    # sağlık ----------------------------------------------------------------------------------
    def revive_if_dead(self) -> bool:
        """Dinleyici iş parçacığı ölmüşse sıfırlanmaya hazırlar; yeniden kayıt gerekiyorsa True."""
        return False

    def prepare_hard_reinstall(self) -> None:
        """Kancayı sıfırdan kurmak için dahili durumu sıfırlar (kayıtları worker yeniden ekler)."""

    def stop(self) -> None:
        """Tüm dinleyicileri durdurur."""


class UnavailableBackend(InputBackend):
    """Desteklenmeyen ortamda yumuşak başarısızlık: kayıtlar atlanır, enjeksiyon açıklayıcı hata verir."""

    name = "unavailable"
    available = False

    def __init__(self, status: BackendStatus):
        self.status = status
        self._warned = False

    def _error(self) -> BackendUnavailable:
        from src.utils.locales import t
        return BackendUnavailable(self.status, describe_status(self.status, None) or t("input_status_title"))

    def add_hotkey(self, normalized, callback, suppress=False, timeout=0.1):
        if not self._warned:
            self._warned = True
            log_warning(f"Girdi arka ucu kullanılamıyor ({self.status.code}: {self.status.detail}); "
                        "kısayollar kaydedilmeyecek")
        return _noop

    def remove_hotkey(self, handle_or_name):
        return None

    def unhook_all(self):
        return None

    def add_abbreviation(self, trigger, replacement, allow=None, router=None):
        return None

    def remove_abbreviation(self, trigger):
        return None

    def write(self, text):
        raise self._error()

    def send(self, keys):
        raise self._error()

    def send_media(self, name):
        raise self._error()


# ------------------------------------------------------------------ yazılan tuş sınıflandırması
_PYNPUT_NAV_KEYS = ("left", "right", "up", "down", "home", "end", "page_up", "page_down")


def classify_pynput_key(key: Any, keyboard_module: Any) -> Tuple[str, Optional[str]]:
    """pynput tuşu -> ('char', c) | ('space', None) | ('enter', None) | ('backspace', None) | ('nav', None) |
    ('other', None).

    Önce ``key.char``; yoksa Space/Enter; Geri Silme kelimeden son karakteri siler; imleç tuşları (oklar, Home, End,
    Page Up/Down) kelimeyi bitirir ve imlecin önünü bilinmez kılar; gerisi yok sayılır. Kısayol olarak basılan tuşları
    ('shortcut') dinleyici ayırır."""
    char = getattr(key, "char", None)
    if char:
        return "char", char
    try:
        keys = keyboard_module.Key
        if key == keys.space:
            return "space", None
        if key == keys.enter:
            return "enter", None
        if key == getattr(keys, "backspace", None):
            return "backspace", None
        if any(key == getattr(keys, name, None) for name in _PYNPUT_NAV_KEYS):
            return "nav", None
    except Exception:
        pass
    return "other", None


# ------------------------------------------------------------------ Windows: keyboard kütüphanesi
_PRIVATE_API_WARNED: set = set()

VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN = 0x11, 0x12, 0x5B, 0x5C
VK_LSHIFT, VK_RSHIFT, VK_LCONTROL, VK_RCONTROL, VK_LMENU, VK_RMENU = 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5
MODIFIER_VKS = (VK_LSHIFT, VK_RSHIFT, VK_LCONTROL, VK_RCONTROL, VK_LMENU, VK_RMENU, VK_LWIN, VK_RWIN)
_EXTENDED_VKS = frozenset({VK_RCONTROL, VK_RMENU, VK_LWIN, VK_RWIN})
_GET_ASYNC_KEY_STATE = None


def _async_key_down(vk: int) -> bool:
    """Tuş şu an fiziksel olarak basılı mı (işletim sisteminin durumu; kütüphanenin takibi gibi takılı kalmaz)."""
    global _GET_ASYNC_KEY_STATE
    try:
        if _GET_ASYNC_KEY_STATE is None:
            import ctypes
            func = ctypes.WinDLL('user32').GetAsyncKeyState
            func.argtypes = [ctypes.c_int]
            func.restype = ctypes.c_short
            _GET_ASYNC_KEY_STATE = func
        return bool(_GET_ASYNC_KEY_STATE(vk) & 0x8000)
    except Exception:
        return False


def _press_vk(vk: int) -> None:
    """Tuşu basar (yalnızca basış; bırakışı kullanıcının parmağı yapar)."""
    try:
        import ctypes
        user32 = ctypes.WinDLL('user32')
        user32.keybd_event(vk, user32.MapVirtualKeyW(vk, 0) & 0xFF, 0x0001 if vk in _EXTENDED_VKS else 0, 0)
    except Exception:
        pass


def altgr_down(key_down: Callable[[int], bool]) -> bool:
    """AltGr basılı mı? Windows AltGr'yi sağ Alt + sol Ctrl olarak bildirir (Türkçe Q'da @, €). Sol Ctrl olmadan sağ
    Alt (AltGr'siz düzenler, ör. ABD) düz Alt'tır; sol Alt, sağ Ctrl ya da Win de basılıysa bir kısayoldur."""
    try:
        if not (key_down(VK_RMENU) and key_down(VK_LCONTROL)):
            return False
        return not (key_down(VK_LMENU) or key_down(VK_RCONTROL) or key_down(VK_LWIN) or key_down(VK_RWIN))
    except Exception:
        return False


def shortcut_modifier_down(key_down: Callable[[int], bool]) -> bool:
    """Ctrl, Alt ya da Win basılı mı (AltGr hariç)? O zaman basılan tuş bir kısayolun parçasıdır: Boşluk kelime sonu,
    harf kelimenin parçası değildir (Ctrl+Z iki kez "zz" yazmış sayılmaz). AltGr ile basılan tuş yazmadır."""
    try:
        if altgr_down(key_down):
            return False
        return bool(key_down(VK_CONTROL) or key_down(VK_MENU) or key_down(VK_LWIN) or key_down(VK_RWIN))
    except Exception:
        return False


def _warn_private_api_once(name: str, detail: str = "") -> None:
    """keyboard kütüphanesinin özel (alt çizgili) API'leri sürümler arasında değişebilir.

    Bulunamazsa kanca kurtarma/yenileme sessizce işlevsiz kalırdı; artık ilk seferde loglanır
    (her yenilemede tekrar logu şişirmesin diye ad başına bir kez).
    """
    if name in _PRIVATE_API_WARNED:
        return
    _PRIVATE_API_WARNED.add(name)
    log_warning(f"keyboard özel API'si kullanılamıyor: {name} {detail}".strip())


_SIDED_MODIFIERS = ('alt', 'ctrl', 'shift', 'windows')
DEFAULT_MODIFIER_NAMES = frozenset(
    {'alt', 'alt gr', 'ctrl', 'shift', 'windows'}
    | {f'{side} {name}' for side in ('left', 'right') for name in _SIDED_MODIFIERS}
)


class WindowsKeyboardBackend(InputBackend):
    """Windows: ``keyboard`` kütüphanesi (WH_KEYBOARD_LL kancası) — önceki davranışın aynısı.

    Seçeneksiz düz kısaltmalar eskisi gibi ``keyboard.add_word_listener`` ile (her biri kendi dinleyicisi) genişler.
    Harf uyumu, boşluk beklemeden genişleme ya da değişken içeren kayıtlar ise TEK bir dağıtıcı dinleyiciden geçer
    (``_on_flex_event``): harf ve işaretler kelimeye eklenir, Geri Silme son karakteri siler, Boşluk eşleşmeyi dener,
    harf olmayan diğer tuşlar kelimeyi bitirir; Ctrl/Alt/Win ile basılan tuşlar kısayoldur (kelimeyi siler). Boşluk
    beklemeyen bir tetikleyici yalnızca önünde kelime sınırı olduğu BİLİNİYORSA genişler: 2 sn duraklama, imleç tuşu
    ya da kısayoldan sonra imlecin önü bilinmez, önce bir boşluk/işaret yazılmalıdır ("bl…ok" "blok"un içinde
    genişlemez). Hangi kaydın genişleyeceğini ve ne yazılacağını HotkeyWorker söyler (birebir tetikleyici her zaman
    önce gelir: iki kayıt aynı kelimeyle genişlemez)."""

    name = "windows-keyboard"
    native_abbreviations = True
    needs_watchdog = True
    paste_keys = "ctrl+v"

    FLEX_TIMEOUT = 2.0      # keyboard.add_word_listener'ın varsayılanı: bu kadar duraklama kelimeyi siler
    FLEX_MAX_WORD = 256     # dağıtıcının tuttuğu en uzun kelime (tetikleyiciler bundan kısa)
    NAV_KEYS = frozenset({'left', 'right', 'up', 'down', 'home', 'end', 'page up', 'page down'})
    BOUNDARY_KEYS = frozenset({'enter', 'tab'})
    LOCK_KEYS = frozenset({'caps lock', 'num lock', 'scroll lock'})
    UNKNOWN_BEFORE = '_'    # imlecin önü bilinmiyor: kelime karakteri varsayılır (boşluk beklemeyen tetikleyici için)

    def __init__(self, keyboard_module: Any = None, pynput_module: Any = None,
                 key_down: Optional[Callable[[int], bool]] = None, press_vk: Optional[Callable[[int], None]] = None):
        real_library = keyboard_module is None
        if real_library:
            import keyboard as keyboard_module      # yalnızca Windows'ta çağrılır (create_backend)
        self.kb = keyboard_module
        self._pynput = pynput_module
        self._pynput_tried = pynput_module is not None
        self._hook_reset = None
        # Ctrl/Alt/Win + Boşluk genişletmez (bkz. shortcut_modifier_down). Testler sahte tuş durumu verir; sahte
        # kütüphaneyle kurulan arka uç gerçek klavyenin durumuna bakmaz.
        if key_down is None:
            key_down = _async_key_down if real_library else (lambda _vk: False)
        self.key_down = key_down
        if press_vk is None:
            press_vk = _press_vk if real_library else (lambda _vk: None)
        self.press_vk = press_vk
        try:
            self._modifier_names = frozenset(getattr(keyboard_module, 'all_modifiers', None) or DEFAULT_MODIFIER_NAMES)
        except TypeError:   # sahte modül
            self._modifier_names = DEFAULT_MODIFIER_NAMES
        # Esnek kısaltmalar: tetikleyici -> yönlendirici (HotkeyWorker); tek dağıtıcı kanca ve onun kelime durumu
        self._flex: Dict[str, Any] = {}
        self._flex_lock = threading.Lock()
        self._flex_router = None
        self._flex_remove = None
        self._flex_current = ''
        self._flex_bounded = False      # kelimenin önünde sınır olduğu biliniyor mu (boşluk, Enter, Tab yazıldı)
        self._flex_time = -1.0
        if real_library:
            self.install_layout_names()
            self.install_hook_reset()

    def install_layout_names(self) -> bool:
        """Kısaltmalardaki tuş adları öndeki pencerenin klavye düzenine göre üretilsin (win_layout_names).

        Yoksa oturum açılışında ABD düzeniyle kurulan ad tablosu Türkçe Q'da "i"yi "'" yapar ve kısaltmalar
        program yeniden açılana dek tetiklenmez. Kurulamazsa eski davranış sürer, bir kez loglanır."""
        from src.core import win_layout_names
        from src.utils.helpers import log_info

        def on_change(old, new):
            log_info(f"Klavye düzeni (öndeki pencere): {win_layout_names.layout_text(old)} -> "
                     f"{win_layout_names.layout_text(new)}")
        try:
            if win_layout_names.install(self.kb, on_change=on_change):
                table = getattr(getattr(self.kb, '_os_keyboard', None), 'to_name', None)
                log_info("Kısaltma tuş adları öndeki pencerenin klavye düzenine göre okunuyor; açılıştaki düzen: "
                         + win_layout_names.layout_text(getattr(table, 'layout', 0)))
                return True
            _warn_private_api_once('_os_keyboard', 'eksik: ' + ', '.join(win_layout_names.missing_names(self.kb)))
        except Exception as exc:
            _warn_private_api_once('_os_keyboard(klavye duzeni adlari)', repr(exc))
        return False

    def install_hook_reset(self) -> bool:
        """Kanca yeniden kurulurken eskisi kaldırılsın (win_hook_reset).

        Yoksa bekçinin yeniden kurduğu kanca eskisinin yanına eklenir, her tuş iki kez görülür ve kısaltmalar
        program yeniden açılana dek tetiklenmez. Kurulamazsa eski davranış sürer, bir kez loglanır."""
        from src.core import win_hook_reset

        def on_error(exc):
            log_error("Klavye olayı işlenemedi", exc)
        try:
            self._hook_reset = win_hook_reset.install(self.kb, on_error=on_error)
            if self._hook_reset is not None:
                return True
            _warn_private_api_once('_listener(kanca yenileme)', 'eksik: ' + ', '.join(win_hook_reset.missing_names(self.kb)))
        except Exception as exc:
            _warn_private_api_once('_listener(kanca yenileme)', repr(exc))
        return False

    def _retire_old_hook(self) -> None:
        """Yeni kanca kurulmadan önce eskisini, dinleyici ve işleyici thread'leriyle birlikte kaldır."""
        if self._hook_reset is None:
            return
        try:
            removed, total = self._hook_reset.retire()
            log_info(f"Eski klavye kancası kaldırıldı: {removed}/{total}")
        except Exception as exc:
            log_error("Eski klavye kancası kaldırılamadı", exc)

    # küresel kısayollar
    def add_hotkey(self, normalized, callback, suppress=False, timeout=0.1):
        return self.kb.add_hotkey(normalized, callback, suppress=suppress, timeout=timeout)

    def remove_hotkey(self, handle_or_name):
        if callable(handle_or_name):
            handle_or_name()
        else:
            self.kb.remove_hotkey(handle_or_name)

    def unhook_all(self):
        """keyboard kütüphanesinin tüm hotkey durumunu güvenli temizler."""
        try:
            self.kb.unhook_all()
        except Exception as exc:
            log_error("keyboard.unhook_all basarisiz", exc)
        # unhook_all esnek dağıtıcının kancasını da sildi; kayıtları HotkeyWorker._reregister_all yeniden ekler
        with self._flex_lock:
            self._flex.clear()
            self._flex_remove = None
            self._flex_current = ''
            self._flex_bounded = False
        # unhook_all _hotkeys sozlugunu temizlemiyor; biz temizleyelim (ozel API: try/except + log)
        hotkeys = getattr(self.kb, '_hotkeys', None)
        if hotkeys is None:
            _warn_private_api_once('_hotkeys')
            return
        try:
            hotkeys.clear()
        except Exception as exc:
            _warn_private_api_once('_hotkeys.clear', repr(exc))

    def hook(self, callback):
        return self.kb.hook(callback, suppress=False)

    # kısaltmalar
    def add_abbreviation(self, trigger, replacement, allow=None, router=None):
        if router is not None:
            self._add_flex(trigger, router)
            return None
        if allow is None or not hasattr(self.kb, 'add_word_listener'):
            return self.kb.add_abbreviation(trigger, replacement)
        # keyboard.add_abbreviation ile aynı davranış (tetikleyici + boşluk silinir, yerine metin yazılır);
        # fark: allow() False derse hiçbir şey yazılmaz (ör. öndeki pencere uzak masaüstü). Denetim hatası yazmayı
        # engellemez.
        text = '\b' * (len(trigger) + 1) + replacement

        def callback():
            if shortcut_modifier_down(self.key_down):
                return      # Ctrl/Alt/Win + Boşluk bir kısayoldu (Boşluk yazılmadı): kısaltma olduğu gibi kalır
            try:
                if not allow():
                    return
            except Exception:
                pass
            self._write(text)

        return self.kb.add_word_listener(trigger, callback, match_suffix=False, timeout=2)

    def remove_abbreviation(self, trigger):
        with self._flex_lock:
            was_flex = self._flex.pop(trigger, None) is not None
            idle = not self._flex
        if was_flex:
            if idle:
                self._unhook_flex()
            return
        self.kb.remove_abbreviation(trigger)

    # esnek kısaltmalar: tek dağıtıcı
    def _add_flex(self, trigger, router):
        with self._flex_lock:
            self._flex[trigger] = router
            self._flex_router = router
            need_hook = self._flex_remove is None
            if need_hook:
                self._flex_current = ''
                self._flex_bounded = False
        if need_hook:
            self._flex_remove = self.kb.hook(self._on_flex_event)

    def _unhook_flex(self):
        with self._flex_lock:
            remove, self._flex_remove = self._flex_remove, None
            self._flex_current = ''
            self._flex_bounded = False
        if callable(remove):
            try:
                remove()
            except Exception:   # kanca yeniden kurulurken zaten silinmiş olabilir
                pass

    def flex_triggers(self) -> frozenset:
        with self._flex_lock:
            return frozenset(self._flex)

    def _flex_reset(self, bounded: bool) -> None:
        self._flex_current = ''
        self._flex_bounded = bounded

    def _on_flex_event(self, event):
        """Esnek kısaltmaların dağıtıcısı (kütüphanenin olay iş parçacığı; kuralları sınıf açıklamasında). Bir
        eşleşmeyi yalnızca o tetikleyici bu dağıtıcıya kayıtlıysa uygular. Hata kancayı düşürmez."""
        try:
            name = getattr(event, 'name', None)
            if (getattr(event, 'event_type', None) == 'up' or name in self._modifier_names
                    or name in self.LOCK_KEYS):
                return
            now = getattr(event, 'time', None)
            now = time.time() if now is None else float(now)
            if now - self._flex_time > self.FLEX_TIMEOUT:
                self._flex_reset(bounded=False)     # duraklama: imleç başka bir yere gitmiş olabilir
            self._flex_time = now
            shortcut = shortcut_modifier_down(self.key_down)
            if name == 'space':
                word = self._flex_current
                self._flex_reset(bounded=not shortcut)
                if word and not shortcut:           # Ctrl/Alt/Win+Space bir kısayoldu, Boşluk yazılmadı
                    self._flex_fire(word, immediate=False)
            elif shortcut or not name:
                self._flex_reset(bounded=False)     # Ctrl+Z, Ctrl+V, Ctrl+Geri Silme…: metin bilinmez değişti
            elif name == 'backspace':
                if self._flex_current:
                    self._flex_current = self._flex_current[:-1]
                else:
                    self._flex_bounded = False      # kelimenin önündeki (bilinmeyen) metin siliniyor
            elif len(name) > 1:
                self._flex_reset(bounded=name in self.BOUNDARY_KEYS)
            else:
                current = (self._flex_current + name)[-self.FLEX_MAX_WORD:]
                self._flex_current = current
                probe = current if self._flex_bounded else self.UNKNOWN_BEFORE + current
                if self._flex_fire(probe, immediate=True):
                    self._flex_reset(bounded=True)
        except Exception as exc:
            log_error("Esnek kısaltma olayı işlenemedi", exc)

    def _flex_fire(self, word: str, immediate: bool) -> bool:
        """Kelime bir esnek tetikleyiciyle eşleşiyorsa uygular. Eşleşme kullanıldıysa (atlansa da) True."""
        router = self._flex_router
        if router is None:
            return False
        hit = router.resolve_typed(word, immediate)
        if hit is None:
            return False
        with self._flex_lock:
            mine = hit.trigger in self._flex
        if not mine:
            return False        # birebir eşleşen seçeneksiz kayıt: kendi dinleyicisi genişletir
        plan = router.plan_expansion(hit, immediate)
        if plan is None:
            return True         # izin yok (uzak masaüstü, hariç program, açık pencere): yazılan kalır
        erase = '\b' * (len(hit.typed) + (0 if immediate else 1))
        injecting = getattr(router, 'injecting', None)
        deliver = getattr(router, 'deliver', None)
        with injecting() if callable(injecting) else contextlib.nullcontext():
            if plan.paste and callable(deliver):
                self._write(erase)
                deliver(plan.text, plan.left, paste=True)
            else:
                self._write(erase + plan.text)
                if plan.left > 0:
                    self.press_left(plan.left)
        if plan.after is not None:
            try:
                plan.after()
            except Exception as exc:
                log_error("Genişletme sonrası işi çalışmadı", exc)
        return True

    def _held_modifiers(self) -> List[int]:
        try:
            return [vk for vk in MODIFIER_VKS if self.key_down(vk)]
        except Exception:
            return []

    def _repress(self, held: List[int]) -> None:
        """Yazmadan önce basılı olan ve HÂLÂ basılı görünen değiştiricileri yeniden basar; arada bırakılana dokunmaz.
        (Kütüphane yazdıktan sonra hepsini geri basıyordu: yazarken bırakılan Shift/Ctrl takılı kalıyordu.)"""
        for vk in held:
            try:
                if self.key_down(vk):
                    self.press_vk(vk)
            except Exception:
                pass

    def _write(self, text: str) -> None:
        """Metni yazar: kütüphane basılı değiştiricileri önce bırakır; geri basmayı biz yaparız (bkz. _repress)."""
        held = self._held_modifiers()
        self.kb.write(text, restore_state_after=False)
        self._repress(held)

    def press_left(self, count: int) -> None:
        """İmleci `count` adım sola götürür; basılı kalmış bir değiştirici (Shift) seçime dönüştürmesin diye önce bırakılır."""
        held = self._held_modifiers()
        stash = getattr(self.kb, 'stash_state', None)
        if callable(stash):
            try:
                stash()
            except Exception:
                pass
        try:
            for _ in range(int(count)):
                self.kb.send('left')
        finally:
            self._repress(held)

    # enjeksiyon
    def write(self, text):
        self._write(text)

    def send(self, keys):
        self.kb.send(keys)

    def press_and_release(self, key):
        self.kb.press_and_release(key)

    # yazılan tuş akışı: pynput (kanca keyboard'da, yazılanları izlemek pynput'ta — eskisi gibi)
    def _pynput_keyboard(self):
        if not self._pynput_tried:
            self._pynput_tried = True
            try:
                self._pynput = import_pynput_keyboard()
            except ImportError:
                self._pynput = None
        return self._pynput

    def create_key_listener(self, on_key):
        pynput_kb = self._pynput_keyboard()
        if pynput_kb is None:
            return None

        def on_press(key):
            on_key(*classify_pynput_key(key, pynput_kb))

        def on_release(key):
            pass

        return pynput_kb.Listener(on_press=on_press, on_release=on_release, suppress=False)

    # sağlık
    def revive_if_dead(self):
        """Dinleyici thread olduysa yeni OS hook kurmaya zorla."""
        try:
            listener = getattr(self.kb, '_listener', None)
            if listener is None:
                _warn_private_api_once('_listener')
                return False
            if not hasattr(listener, 'listening_thread'):
                _warn_private_api_once('_listener.listening_thread')
                return False
            thread = listener.listening_thread
            if thread is not None and not thread.is_alive():
                self._retire_old_hook()          # eski işleyici thread aynı kuyruğu yeni olanla paylaşmasın
                listener.listening = False
                return True
        except Exception as exc:
            _warn_private_api_once('_listener(erisim hatasi)', repr(exc))
        return False

    def prepare_hard_reinstall(self):
        """keyboard kutuphanesi hook'u yalnizca listening=False iken kurdugu icin bayragi dusurur.
        Eski kanca once kaldirilir: kutuphane kaldirmaz, ikisi birden calisirsa her tus iki kez gorulur."""
        listener = getattr(self.kb, '_listener', None)
        if listener is not None:
            self._retire_old_hook()
            listener.listening = False
        else:
            _warn_private_api_once('_listener')


# ------------------------------------------------------------------ macOS / Linux: pynput
# ABD düzenine göre Shift ile üretilen simgelerin değiştirilmemiş karşılıkları ('ctrl+shift+1' için)
_UNSHIFT = {
    '!': '1', '@': '2', '#': '3', '$': '4', '%': '5', '^': '6', '&': '7', '*': '8', '(': '9', ')': '0',
    '_': '-', '+': '=', '{': '[', '}': ']', '|': '\\', ':': ';', '"': "'", '<': ',', '>': '.', '?': '/', '~': '`',
}

# kanonik tuş adı -> pynput.keyboard.Key üyesi
_NAMED_KEYS = {
    'enter': 'enter', 'esc': 'esc', 'tab': 'tab', 'space': 'space', 'backspace': 'backspace',
    'delete': 'delete', 'insert': 'insert', 'home': 'home', 'end': 'end',
    'page up': 'page_up', 'page down': 'page_down',
    'up': 'up', 'down': 'down', 'left': 'left', 'right': 'right',
    'caps lock': 'caps_lock', 'num lock': 'num_lock', 'scroll lock': 'scroll_lock',
    'print screen': 'print_screen', 'pause': 'pause', 'menu': 'menu',
}
_NAMED_KEYS.update({f'f{n}': f'f{n}' for n in range(1, 25)})

_MODIFIER_KEY_MEMBERS = {
    'ctrl': ('ctrl', 'ctrl_l', 'ctrl_r'),
    'alt': ('alt', 'alt_l', 'alt_r'),            # alt_gr bilerek yok: karakter üretir (AltGr+Q = @)
    'shift': ('shift', 'shift_l', 'shift_r'),
    'win': ('cmd', 'cmd_l', 'cmd_r'),            # Win / Super / Command
}
_SEND_MODIFIER_MEMBER = {'ctrl': 'ctrl', 'alt': 'alt', 'shift': 'shift', 'win': 'cmd'}

_MEDIA_MEMBERS = {
    'play_pause': 'media_play_pause', 'next': 'media_next', 'previous': 'media_previous',
    'volume_up': 'media_volume_up', 'volume_down': 'media_volume_down', 'mute': 'media_volume_mute',
}

_MAC_KEYPAD_KEYCODES = {82: '0', 83: '1', 84: '2', 85: '3', 86: '4', 87: '5', 88: '6', 89: '7', 91: '8', 92: '9'}
_X11_KP_0, _X11_KP_9 = 0xFFB0, 0xFFB9

_REPEAT_WINDOW = 1.0            # bu süre içinde yinelenen basış = tuş otomatik tekrarı


class _Hotkey(NamedTuple):
    modifiers: frozenset
    key: str
    callback: Callable[[], None]
    normalized: str


class _TypedSubscription:
    """create_key_listener dönüşü: paylaşılan pynput dinleyicisine abone; start/stop/is_alive."""

    def __init__(self, backend: "PynputBackend", on_key: Callable[[str, Optional[str]], None]):
        self._backend = backend
        self.on_key = on_key

    def start(self):
        self._backend._subscribe(self)

    def stop(self):
        self._backend._unsubscribe(self)

    def is_alive(self) -> bool:
        return self._backend._subscription_alive(self)


class PynputBackend(InputBackend):
    """macOS ve Linux (X11): tek pynput dinleyicisi ile kısayol eşleştirme + yazılan tuş akışı."""

    name = "pynput"
    native_abbreviations = False
    needs_watchdog = False

    def __init__(self, platform: Optional[str] = None, keyboard_module: Any = None,
                 sleep: Callable[[float], None] = time.sleep, monotonic: Callable[[], float] = time.monotonic):
        self.platform = platform_utils.current_platform(platform)
        self._pk = keyboard_module if keyboard_module is not None else import_pynput_keyboard()
        self._sleep = sleep
        self._monotonic = monotonic
        self.paste_keys = "win+v" if self.platform == platform_utils.MACOS else "ctrl+v"
        self._lock = threading.RLock()
        self._listener = None
        self._controller = None
        self._hotkeys: Dict[int, _Hotkey] = {}
        self._next_id = 1
        self._subs: List[_TypedSubscription] = []
        self._held: set = set()
        self._down: Dict[Any, float] = {}
        key_cls = self._pk.Key
        self._mod_of_key: Dict[Any, str] = {}
        for modifier, members in _MODIFIER_KEY_MEMBERS.items():
            for member in members:
                key_obj = getattr(key_cls, member, None)
                if key_obj is not None:
                    self._mod_of_key[key_obj] = modifier
        self._name_of_key: Dict[Any, str] = {}
        for name, member in _NAMED_KEYS.items():
            key_obj = getattr(key_cls, member, None)
            if key_obj is not None:
                self._name_of_key[key_obj] = name

    # ---------------------------------------------------------------- dinleyici yaşam döngüsü
    def _ensure_listener(self):
        with self._lock:
            if self._listener is not None and self._listener.is_alive():
                return
            self._held.clear()
            self._down.clear()
            listener = self._pk.Listener(on_press=self._on_press, on_release=self._on_release)
            listener.start()
            self._listener = listener

    def _stop_listener(self):
        with self._lock:
            listener, self._listener = self._listener, None
        if listener is not None:
            try:
                listener.stop()
            except Exception as exc:
                log_error("pynput dinleyicisi durdurulamadı", exc)

    def _subscribe(self, sub: "_TypedSubscription"):
        with self._lock:
            if sub not in self._subs:
                self._subs.append(sub)
        self._ensure_listener()

    def _unsubscribe(self, sub: "_TypedSubscription"):
        with self._lock:
            if sub in self._subs:
                self._subs.remove(sub)
            idle = not self._subs and not self._hotkeys
        if idle:
            self._stop_listener()

    def _subscription_alive(self, sub: "_TypedSubscription") -> bool:
        with self._lock:
            listener = self._listener
            return sub in self._subs and listener is not None and listener.is_alive()

    def stop(self):
        with self._lock:
            self._hotkeys.clear()
            self._subs.clear()
        self._stop_listener()

    def revive_if_dead(self) -> bool:
        with self._lock:
            listener = self._listener
            if listener is None or listener.is_alive():
                return False
            self._listener = None
            return bool(self._hotkeys or self._subs)

    def prepare_hard_reinstall(self):
        self._stop_listener()

    # ---------------------------------------------------------------- küresel kısayollar
    def add_hotkey(self, normalized, callback, suppress=False, timeout=0.1):
        parsed = keynames.parse_shortcut(normalized)
        if parsed.key is None:
            raise ValueError(f"Yalnızca değiştirici içeren kısayol desteklenmiyor: {normalized!r}")
        self._to_pynput_key(parsed.key)     # bu platformda basılamayan/algılanamayan tuşu erken reddet
        self._ensure_listener()
        with self._lock:
            hotkey_id = self._next_id
            self._next_id += 1
            self._hotkeys[hotkey_id] = _Hotkey(frozenset(parsed.modifiers), parsed.key, callback, normalized)
        return lambda: self.remove_hotkey(hotkey_id)

    def remove_hotkey(self, handle_or_name):
        with self._lock:
            if isinstance(handle_or_name, int):
                self._hotkeys.pop(handle_or_name, None)
            elif callable(handle_or_name):
                handle_or_name()
            else:
                for hotkey_id in [i for i, h in self._hotkeys.items() if h.normalized == handle_or_name]:
                    del self._hotkeys[hotkey_id]

    def unhook_all(self):
        with self._lock:
            self._hotkeys.clear()
            self._held.clear()
            self._down.clear()
            idle = not self._subs
        if idle:
            self._stop_listener()

    # ---------------------------------------------------------------- olay işleme (dinleyici iş parçacığı)
    def _key_ident(self, key) -> Any:
        name = self._name_of_key.get(key)
        if name:
            return name
        vk = getattr(key, "vk", None)
        if vk is not None:
            return ("vk", vk)
        char = getattr(key, "char", None)
        return ("char", char.lower() if char else None)

    def _numpad_name(self, key) -> Optional[str]:
        vk = getattr(key, "vk", None)
        if not isinstance(vk, int):
            return None
        if self.platform == platform_utils.LINUX and _X11_KP_0 <= vk <= _X11_KP_9:
            return f"numpad {vk - _X11_KP_0}"
        if self.platform == platform_utils.MACOS and vk in _MAC_KEYPAD_KEYCODES:
            return f"numpad {_MAC_KEYPAD_KEYCODES[vk]}"
        return None

    def _event_key_name(self, key, shift_held: bool) -> Optional[str]:
        """pynput olay tuşu -> kanonik ad ('a', '5', 'f5', 'space', 'numpad 3'...); tanınmıyorsa None."""
        name = self._name_of_key.get(key)
        if name:
            return name
        numpad = self._numpad_name(key)
        if numpad:
            return numpad
        char = getattr(key, "char", None)
        if not char:
            return None
        if len(char) == 1 and 1 <= ord(char) <= 26:
            char = chr(ord(char) + 96)          # Ctrl+harf kontrol karakteri -> harf
        if shift_held and char in _UNSHIFT:
            return _UNSHIFT[char]
        return char.lower()

    def _on_press(self, key):
        try:
            modifier = self._mod_of_key.get(key)
            if modifier:
                self._held.add(modifier)
                return
            now = self._monotonic()
            ident = self._key_ident(key)
            last = self._down.get(ident)
            self._down[ident] = now
            held = frozenset(self._held)
            # Tuş otomatik tekrarı kısayolu yeniden tetiklemez (ama yazılan karakter olarak sayılır)
            is_repeat = last is not None and now - last < _REPEAT_WINDOW
            name = None if is_repeat else self._event_key_name(key, "shift" in held)
            if name:
                with self._lock:
                    matches = [h for h in self._hotkeys.values() if h.key == name and h.modifiers == held]
                for hotkey in matches:
                    try:
                        hotkey.callback()
                    except Exception as exc:
                        log_error(f"Kısayol geri çağrısı hatası: {hotkey.normalized}", exc)
            self._notify_typed(key, held)
        except Exception as exc:
            log_error("pynput basış olayı işlenemedi", exc)

    def _on_release(self, key):
        try:
            modifier = self._mod_of_key.get(key)
            if modifier:
                self._held.discard(modifier)
                return
            self._down.pop(self._key_ident(key), None)
        except Exception as exc:
            log_error("pynput bırakış olayı işlenemedi", exc)

    def _notify_typed(self, key, held: frozenset):
        with self._lock:
            subs = list(self._subs)
        if not subs:
            return
        # Ctrl/Cmd/Super ile basılan tuşlar kısayoldur, yazılan metin değil (AltGr = Ctrl+Alt değil, ayrı)
        shortcut_like = ("win" in held) or ("ctrl" in held and "alt" not in held)
        kind, char = classify_pynput_key(key, self._pk)
        if shortcut_like:
            kind, char = "shortcut", None
        for sub in subs:
            try:
                sub.on_key(kind, char)
            except Exception as exc:
                log_error("Yazılan tuş geri çağrısı hatası", exc)

    def create_key_listener(self, on_key):
        return _TypedSubscription(self, on_key)

    # ---------------------------------------------------------------- enjeksiyon
    def _get_controller(self):
        with self._lock:
            if self._controller is None:
                self._controller = self._pk.Controller()
            return self._controller

    def _to_pynput_key(self, name: str):
        key_cls = self._pk.Key
        if name in _SEND_MODIFIER_MEMBER:
            member = getattr(key_cls, _SEND_MODIFIER_MEMBER[name], None)
            if member is not None:
                return member
        elif name in _NAMED_KEYS:
            member = getattr(key_cls, _NAMED_KEYS[name], None)
            if member is not None:
                return member
        elif name.startswith("numpad ") and name[7:].isdigit():
            return self._pk.KeyCode.from_char(name[7:])
        elif len(name) == 1:
            return self._pk.KeyCode.from_char(name)
        raise ValueError(f"Bu platformda desteklenmeyen tuş: {name!r}")

    def write(self, text):
        self._get_controller().type(text.replace("\r\n", "\n").replace("\r", "\n"))

    def send(self, keys):
        parsed = keynames.parse_shortcut(keys)
        controller = self._get_controller()
        modifiers = [self._to_pynput_key(m) for m in parsed.modifiers]
        main_key = self._to_pynput_key(parsed.key) if parsed.key is not None else None
        pressed = []
        try:
            for modifier in modifiers:
                controller.press(modifier)
                pressed.append(modifier)
                self._sleep(0.005)
            if main_key is not None:
                controller.press(main_key)
                self._sleep(0.01)
                controller.release(main_key)
                self._sleep(0.005)
        finally:
            for modifier in reversed(pressed):
                controller.release(modifier)

    def send_media(self, name):
        member = getattr(self._pk.Key, _MEDIA_MEMBERS.get(name, ""), None)
        if member is None:
            raise ValueError(f"Bu platformda desteklenmeyen medya tuşu: {name!r}")
        controller = self._get_controller()
        controller.press(member)
        controller.release(member)


# ------------------------------------------------------------------ fabrika
def create_backend(platform: Optional[str] = None, env: Optional[Mapping[str, str]] = None, *,
                   pynput_importer: Optional[Callable[[], Any]] = None,
                   mac_probe: Optional[Callable[[], Tuple[Optional[bool], Optional[bool]]]] = None,
                   keyboard_module: Any = None) -> InputBackend:
    """Platforma uygun girdi arka ucunu kurar; desteklenmiyorsa UnavailableBackend (çökmez)."""
    plat = platform_utils.current_platform(platform)
    if plat == platform_utils.WINDOWS:
        try:
            return WindowsKeyboardBackend(keyboard_module=keyboard_module)
        except ImportError as exc:
            return UnavailableBackend(BackendStatus(False, STATUS_MISSING_DEPENDENCY, f"keyboard: {exc}"))
    status = check_environment(plat, env, pynput_importer=pynput_importer, mac_probe=mac_probe)
    if not status.ok:
        log_warning(f"Girdi arka ucu kullanılamıyor: {status.code} {status.detail}")
        return UnavailableBackend(status)
    try:
        module = (pynput_importer or import_pynput_keyboard)()
        return PynputBackend(plat, keyboard_module=module)
    except Exception as exc:
        return UnavailableBackend(BackendStatus(False, STATUS_MISSING_DEPENDENCY, f"{type(exc).__name__}: {exc}"))
