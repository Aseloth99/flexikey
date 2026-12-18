"""Windows: ön pencere devri (Hızlı Arama ve alan doldurma penceresi) ve açık programların listesi.

Hızlı Arama ya da alan doldurma penceresi açılırken kullanıcının yazdığı pencere (``foreground_window``) saklanır;
pencere kapanınca o pencere yeniden öne getirilir (``bring_to_front`` + ``wait_foreground``) ve metin oraya yazılır.

Windows, öndeki pencere başka bir sürece aitken ``SetForegroundWindow``'u engelleyebilir (yalnızca görev çubuğu
düğmesi yanıp söner). Kısayol tuşu (RegisterHotKey) ile açılan pencere için bu izin zaten vardır; kısaltmayla açılan
alan doldurma penceresinde ön pencerenin iş parçacığının girdisine geçici bağlanılır (``AttachThreadInput``; Qt'nin
"AlwaysActivateWindow" yolunun aynısı). Kendi penceremiz öndeyken önceki pencereyi geri getirmek her zaman serbesttir.

Import güvenlidir: Windows API'si yalnızca çağrı anında, ``sys.platform == 'win32'`` iken yüklenir; diğer
platformlarda işlevler pasiftir (0 / False / boş liste). Testler kendi sahte ``api`` nesnelerini verir.
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from typing import Callable, List, Optional, Tuple

SW_RESTORE = 9
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
GW_OWNER = 4
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


class _Api:
    """Kendi user32/kernel32 örneklerimiz (argtypes başka modüllerle çakışmaz)."""

    def __init__(self):
        from ctypes import wintypes
        self._w = wintypes
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

        def fn(dll, name, args, res):
            f = getattr(dll, name)
            f.argtypes = args
            f.restype = res
            return f

        HWND, DWORD, BOOL = wintypes.HWND, wintypes.DWORD, wintypes.BOOL
        self.GetForegroundWindow = fn(user32, 'GetForegroundWindow', [], HWND)
        self.SetForegroundWindow = fn(user32, 'SetForegroundWindow', [HWND], BOOL)
        self.BringWindowToTop = fn(user32, 'BringWindowToTop', [HWND], BOOL)
        self.IsWindow = fn(user32, 'IsWindow', [HWND], BOOL)
        self.IsWindowVisible = fn(user32, 'IsWindowVisible', [HWND], BOOL)
        self.IsIconic = fn(user32, 'IsIconic', [HWND], BOOL)
        self.ShowWindow = fn(user32, 'ShowWindow', [HWND, ctypes.c_int], BOOL)
        self.GetWindowThreadProcessId = fn(user32, 'GetWindowThreadProcessId', [HWND, ctypes.POINTER(DWORD)], DWORD)
        self.AttachThreadInput = fn(user32, 'AttachThreadInput', [DWORD, DWORD, BOOL], BOOL)
        self.GetWindowTextLengthW = fn(user32, 'GetWindowTextLengthW', [HWND], ctypes.c_int)
        self.GetWindowTextW = fn(user32, 'GetWindowTextW', [HWND, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int)
        self.GetWindowLongW = fn(user32, 'GetWindowLongW', [HWND, ctypes.c_int], ctypes.c_long)
        self.GetWindow = fn(user32, 'GetWindow', [HWND, ctypes.c_uint], HWND)
        self._enum_proc = ctypes.WINFUNCTYPE(BOOL, HWND, wintypes.LPARAM)
        self.EnumWindows = fn(user32, 'EnumWindows', [self._enum_proc, wintypes.LPARAM], BOOL)
        self.GetCurrentThreadId = fn(kernel32, 'GetCurrentThreadId', [], DWORD)
        self.OpenProcess = fn(kernel32, 'OpenProcess', [DWORD, BOOL, DWORD], wintypes.HANDLE)
        self.CloseHandle = fn(kernel32, 'CloseHandle', [wintypes.HANDLE], BOOL)
        self.QueryFullProcessImageNameW = fn(kernel32, 'QueryFullProcessImageNameW',
                                             [wintypes.HANDLE, DWORD, wintypes.LPWSTR, ctypes.POINTER(DWORD)], BOOL)

    # küçük yardımcılar (testlerdeki sahte api de bunları verir) --------------------------------------
    def foreground(self) -> int:
        return int(self.GetForegroundWindow() or 0)

    def thread_of(self, hwnd: int) -> int:
        return int(self.GetWindowThreadProcessId(hwnd, None) or 0)

    def pid_of(self, hwnd: int) -> int:
        pid = self._w.DWORD(0)
        self.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)

    def current_thread(self) -> int:
        return int(self.GetCurrentThreadId())

    def title_of(self, hwnd: int) -> str:
        size = self.GetWindowTextLengthW(hwnd)
        if size <= 0:
            return ''
        buffer = ctypes.create_unicode_buffer(size + 1)
        self.GetWindowTextW(hwnd, buffer, size + 1)
        return buffer.value

    def exe_of_pid(self, pid: int) -> str:
        handle = self.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ''
        try:
            size = self._w.DWORD(1024)
            buffer = ctypes.create_unicode_buffer(size.value)
            if not self.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                return ''
            return buffer.value
        finally:
            self.CloseHandle(handle)

    def top_level_windows(self) -> List[int]:
        found: List[int] = []

        def collect(hwnd, _lparam):
            found.append(int(hwnd or 0))
            return True
        self.EnumWindows(self._enum_proc(collect), 0)
        return found

    def is_app_window(self, hwnd: int) -> bool:
        """Görev çubuğunda görünen türden üst pencere: görünür, başlıklı, sahipsiz, araç penceresi değil."""
        if not self.IsWindowVisible(hwnd) or self.GetWindow(hwnd, GW_OWNER):
            return False
        if self.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
            return False
        return bool(self.title_of(hwnd).strip())


_API: Optional[_Api] = None


def _default_api() -> Optional[_Api]:
    global _API
    if sys.platform != 'win32' or not hasattr(ctypes, 'WinDLL'):
        return None
    if _API is None:
        _API = _Api()
    return _API


def available() -> bool:
    try:
        return _default_api() is not None
    except Exception:
        return False


def foreground_window(api=None) -> int:
    """Öndeki pencerenin tutamacı (yoksa ya da Windows dışında 0)."""
    try:
        api = api or _default_api()
        return api.foreground() if api is not None else 0
    except Exception:
        return 0


def is_window(hwnd: int, api=None) -> bool:
    try:
        api = api or _default_api()
        return bool(hwnd) and api is not None and bool(api.IsWindow(hwnd))
    except Exception:
        return False


def bring_to_front(hwnd: int, api=None, attach: bool = True) -> bool:
    """Pencereyi öne getirir. attach=True: ön pencere başka iş parçacığındaysa onun girdisine geçici bağlanılır (Windows
    yalnızca görev çubuğunu yakıp söndürmesin). Öne geldiyse True."""
    try:
        api = api or _default_api()
        if api is None or not hwnd or not api.IsWindow(hwnd):
            return False
        current = api.foreground()
        if current == hwnd:
            return True
        own_thread = api.current_thread()
        other = api.thread_of(current) if (attach and current) else 0
        attached = bool(other and other != own_thread and api.AttachThreadInput(other, own_thread, True))
        try:
            if api.IsIconic(hwnd):
                api.ShowWindow(hwnd, SW_RESTORE)
            api.BringWindowToTop(hwnd)
            api.SetForegroundWindow(hwnd)
        finally:
            if attached:
                api.AttachThreadInput(other, own_thread, False)
        return api.foreground() == hwnd
    except Exception:
        return False


def wait_foreground(hwnd: int, timeout: float = 0.6, api=None,
                    sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> bool:
    """Pencere öne gelene dek (en çok `timeout` sn) bekler; geldiyse True."""
    deadline = clock() + timeout
    while True:
        if foreground_window(api) == hwnd:
            return True
        if clock() >= deadline:
            return False
        sleep(0.02)


def exe_name(path: str) -> str:
    """'C:\\Program Files\\App\\App.EXE' -> 'app.exe'."""
    return str(path or '').replace('/', '\\').rsplit('\\', 1)[-1].strip().lower()


def window_exe(hwnd: int, api=None) -> str:
    """Pencerenin programının küçük harfli .exe adı; bulunamazsa ''."""
    try:
        api = api or _default_api()
        if api is None or not hwnd:
            return ''
        return exe_name(api.exe_of_pid(api.pid_of(hwnd)))
    except Exception:
        return ''


def last_app_window(api=None, own_pid: Optional[int] = None) -> int:
    """Ekranda en üstteki (en son kullanılan) program penceresi; FlexiKey'in kendi pencereleri, simge durumundakiler,
    görev çubuğu ve araç pencereleri sayılmaz. Tepsi menüsünden açılan Hızlı Arama metni buraya yazar. Yoksa 0."""
    try:
        api = api or _default_api()
        if api is None:
            return 0
        own_pid = os.getpid() if own_pid is None else own_pid
        for hwnd in api.top_level_windows():
            if not hwnd or not api.is_app_window(hwnd) or api.IsIconic(hwnd):
                continue
            if api.pid_of(hwnd) not in (0, own_pid):
                return hwnd
    except Exception:
        pass
    return 0


def open_programs(api=None, own_pid: Optional[int] = None, limit: int = 30) -> List[Tuple[str, str]]:
    """Açık pencereli programlar: [(exe adı, bir pencere başlığı)], her program bir kez, ekrandaki sırayla. FlexiKey'in
    kendi pencereleri ve başlıksız/gizli/araç pencereleri sayılmaz."""
    out: List[Tuple[str, str]] = []
    try:
        api = api or _default_api()
        if api is None:
            return out
        own_pid = os.getpid() if own_pid is None else own_pid
        seen = set()
        for hwnd in api.top_level_windows():
            if not hwnd or not api.is_app_window(hwnd):
                continue
            pid = api.pid_of(hwnd)
            if not pid or pid == own_pid:
                continue
            name = exe_name(api.exe_of_pid(pid))
            if not name or name in seen:
                continue
            seen.add(name)
            out.append((name, api.title_of(hwnd).strip()))
            if len(out) >= limit:
                break
    except Exception:
        pass
    return out
