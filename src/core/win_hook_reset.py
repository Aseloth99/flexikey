"""Windows: ``keyboard`` kütüphanesinin düşük seviye kancasını temiz yeniden kurmak.

Sorun: kanca yanıt vermiyor görünce (kanca bekçisi) ya da dinleyici thread ölünce FlexiKey kütüphaneye yeni kanca
kurdurur (``listening = False`` -> ``start_if_necessary``). Kütüphane eskisini kaldırmaz: eski kanca hâlâ yaşıyorsa
her tuş kuyruğa iki kez girer ve iki işleyici thread aynı kuyruğu paylaşır. Kelime dinleyicisi "selam"ı "sseellaamm"
diye görür; kısaltmalar program yeniden açılana dek tetiklenmez (kısayollar RegisterHotKey ile çalıştığı için
etkilenmez). Bekçi kancayı yanlışlıkla ölü sanabilir: ör. yönetici olarak çalışan bir pencere öndeyken ya da ekran
kilitliyken sınama tuşu kancaya ulaşmaz.

Çözüm:

- Kütüphanenin kurduğu her kancanın tutamacı ve kuran thread'in kimliği kaydedilir (``SetWindowsHookEx`` sarılır).
- İşleyici thread kendi kuyruğuna bağlanır, durdurma işaretiyle çıkar ve bir olay hatasında ölmez.
- Dinleyici thread'in ileti döngüsü düzgün yazılmışıyla değiştirilir: kütüphaneninki GetMessage'a boş işaretçi
  verir, bir ileti gelince bellek hatasıyla çöker; bizimki WM_QUIT ile temizce biter.
- ``retire()`` yeni kancadan önce eskiyi kaldırır (``UnhookWindowsHookEx``), eski dinleyici thread'e WM_QUIT gönderip
  bitirir (biten thread'in kancasını Windows da kaldırır), eski işleyiciyi durdurur ve yeni kuyruk açar.

Yalnızca ``keyboard._winkeyboard``'ın ``SetWindowsHookEx``, ``prepare_intercept``, ``listen`` adlarına ve
``keyboard._listener``'ın ``queue``, ``process``, ``pre_process_event``, ``invoke_handlers`` adlarına dayanır. Biri
yoksa hiçbir şey değiştirilmez (eski davranış sürer).
"""

from __future__ import annotations

import ctypes
import queue
import threading
from typing import Any, Callable, List, Optional, Tuple

WM_QUIT = 0x0012

OS_NAMES = ('SetWindowsHookEx', 'prepare_intercept', 'listen')
LISTENER_NAMES = ('queue', 'process', 'pre_process_event', 'invoke_handlers')

_STOP = object()                       # işleyici thread'e "çık" işareti


def missing_names(kb: Any) -> List[str]:
    os_kb = getattr(kb, '_os_keyboard', None)
    listener = getattr(kb, '_listener', None)
    missing = ['_os_keyboard.' + n for n in OS_NAMES if not callable(getattr(os_kb, n, None))]
    if listener is None:
        missing.append('_listener')
    else:
        missing += ['_listener.' + n for n in LISTENER_NAMES if not hasattr(listener, n)]
    return missing


class _User32:
    """Kendi user32 örneğimiz: kütüphanenin işlevlerindeki argtypes ayarlarıyla çakışmaz."""

    def __init__(self):
        from ctypes import wintypes
        dll = ctypes.WinDLL('user32', use_last_error=True)
        self.unhook = dll.UnhookWindowsHookEx
        self.unhook.argtypes = [wintypes.HHOOK]
        self.unhook.restype = wintypes.BOOL
        self.post = dll.PostThreadMessageW
        self.post.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self.post.restype = wintypes.BOOL
        self.msg_type = wintypes.MSG
        self.get_message = dll.GetMessageW
        self.get_message.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        self.get_message.restype = wintypes.BOOL
        self.translate = dll.TranslateMessage
        self.translate.argtypes = [ctypes.POINTER(wintypes.MSG)]
        self.dispatch = dll.DispatchMessageW
        self.dispatch.argtypes = [ctypes.POINTER(wintypes.MSG)]

    def unhook_hook(self, handle) -> bool:
        return bool(self.unhook(handle))

    def quit_thread(self, thread_id: int) -> bool:
        """Dinleyici thread'in ileti döngüsünü (pump_messages) bitirir; bitmiş thread'e gönderim zararsızca düşer."""
        return bool(self.post(thread_id, WM_QUIT, 0, 0))

    def pump_messages(self) -> None:
        """Kancanın çağrıldığı ileti döngüsü; WM_QUIT (ya da hata) gelince döner.

        Kütüphanenin kendi döngüsü GetMessage'a boş işaretçi verir ve dönüşü ters denetler: bir ileti gelirse
        bellek hatasıyla çöker. Kanca bu thread'e bağlıdır; thread bitince Windows kancayı da kaldırır."""
        msg = self.msg_type()
        while True:
            result = self.get_message(ctypes.byref(msg), None, 0, 0)
            if result == 0 or result == -1:
                return
            self.translate(ctypes.byref(msg))
            self.dispatch(ctypes.byref(msg))


class HookReset:
    """Kancaları kaydeder; ``retire()`` eski kancayı, dinleyici ve işleyici thread'leri temizler."""

    def __init__(self, kb: Any, user32: Any = None, thread_id_fn: Callable[[], int] = threading.get_native_id,
                 on_error: Optional[Callable[[Exception], None]] = None):
        self.kb = kb
        self.os_kb = kb._os_keyboard
        self.listener = kb._listener
        self.hooks: List[Tuple[int, Any]] = []     # (kuran thread'in Windows kimliği, kanca tutamacı)
        self._user32 = user32
        self._thread_id_fn = thread_id_fn
        self._on_error = on_error
        self._lock = threading.Lock()
        self._served: List[Any] = []                # bizim işleyicimizin bağlı olduğu kuyruklar

    @property
    def user32(self):
        if self._user32 is None:
            self._user32 = _User32()
        return self._user32

    def install(self) -> bool:
        """Kancaları kaydetmeye ve işleyiciyi kendi kuyruğuna bağlamaya başla. Kütüphane uymuyorsa False."""
        if missing_names(self.kb) or getattr(self.os_kb.SetWindowsHookEx, '_flexikey_hook_reset', None) is not None:
            return False
        original = self.os_kb.SetWindowsHookEx
        tracker = self

        def set_windows_hook_ex(*args):
            handle = original(*args)
            if handle:
                with tracker._lock:
                    tracker.hooks.append((tracker._thread_id_fn(), handle))
            return handle

        prepare_intercept = self.os_kb.prepare_intercept

        def listen(callback):
            prepare_intercept(callback)                  # kancayı bu thread'de kurar (yukarıdaki sarmalayıcıyla)
            tracker.user32.pump_messages()

        set_windows_hook_ex._flexikey_hook_reset = self
        self.os_kb.SetWindowsHookEx = set_windows_hook_ex
        self.os_kb.listen = listen                       # _listener.listen: _os_keyboard.listen(direct_callback)
        self.listener.process = self._process       # start_if_necessary: Thread(target=self.process)
        return True

    def _process(self):
        """Kütüphanenin ``process`` döngüsü; ama başladığı kuyruğa bağlı, ``_STOP`` ile çıkar, hatada ölmez."""
        listener = self.listener
        q = listener.queue
        with self._lock:
            self._served.append(q)
        while True:
            event = q.get()
            try:
                if event is _STOP:
                    with self._lock:
                        self._served = [s for s in self._served if s is not q]
                    return
                if listener.pre_process_event(event):
                    listener.invoke_handlers(event)
            except Exception as exc:
                if self._on_error is not None:
                    try:
                        self._on_error(exc)
                    except Exception:
                        pass
            finally:
                q.task_done()

    def retire(self) -> Tuple[int, int]:
        """Yeni kancadan önce çağrılır. (kaldırılan kanca, kayıtlı kanca) sayısını döndürür."""
        with self._lock:
            hooks, self.hooks = self.hooks, []
        removed = 0
        for thread_id, handle in hooks:
            try:
                if self.user32.unhook_hook(handle):
                    removed += 1
            except Exception:
                pass
            try:
                self.user32.quit_thread(thread_id)
            except Exception:
                pass
        old = self.listener.queue
        self.listener.queue = queue.Queue()
        with self._lock:
            ours = any(s is old for s in self._served)
        if ours:
            old.put(_STOP)                              # eski işleyici kuyruğu bitirip çıkar
        return removed, len(hooks)


def install(kb: Any, on_error: Optional[Callable[[Exception], None]] = None) -> Optional[HookReset]:
    """Gerçek kütüphaneye kur; zaten kuruluysa var olanı döndürür; uymuyorsa None (hiçbir şey değiştirilmez)."""
    if missing_names(kb):
        return None
    existing = getattr(kb._os_keyboard.SetWindowsHookEx, '_flexikey_hook_reset', None)
    if existing is not None:
        return existing
    reset = HookReset(kb, on_error=on_error)
    return reset if reset.install() else None
