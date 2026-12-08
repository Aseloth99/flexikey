"""Test yardimcilari: proje kokunu sys.path'e ekler, gercek log dizinine yazmayi engeller."""

from __future__ import annotations

import atexit
import os
import pathlib
import sys
import tempfile
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":  # Ekransız Qt, Windows'ta yazı tiplerini kendi bulamaz: her harf 12 px'lik kutu sayılır.
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
# Testlerin günlük satırları kullanıcının gerçek günlüğüne (%LOCALAPPDATA%\FlexiKey\logs) değil geçici klasöre gider
os.environ.setdefault("FLEXIKEY_LOG_DIR", tempfile.mkdtemp(prefix="flexikey-test-logs-"))

import _registry_guard  # noqa: E402,F401  (hiçbir test gerçek kayıt defterine yazamaz)

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def capture_logs() -> tuple[mock.patch, list[tuple[str, str]]]:
    """src.utils.helpers.write_log'u yakalar (%LOCALAPPDATA%'ya yazmaz).

    Kullanim:  patcher, lines = capture_logs(); patcher.start(); addCleanup(patcher.stop)
    lines: [(seviye, mesaj), ...]
    """
    lines: list[tuple[str, str]] = []

    def fake_write_log(message: str, level: str = "INFO") -> None:
        lines.append((level, message))

    return mock.patch("src.utils.helpers.write_log", side_effect=fake_write_log), lines


# Testler gerçek klavye kancası kurmaz. Kurulursa test süreci kullanıcının tuşlarını sistem genelinde dinler; Python
# kapanırken gelen bir tuş olayı da süreci erişim ihlaliyle düşürür (yük altında görüldü). Gerçek kanca yalnızca
# ayrı bir süreçte sınanır (test_win_hook_reset.RealWindowsTests). Pencere testleri fake_hotkey_manager() kullanır.
if os.name == "nt":
    try:
        import keyboard as _keyboard
    except ImportError:
        _keyboard = None
    if _keyboard is not None:
        def _no_real_keyboard_hook(*_args, **_kwargs):
            raise RuntimeError("testler gerçek klavye kancası kuramaz: _support.fake_hotkey_manager() ya da "
                               "HotkeyManager(backend=FakeBackend()) kullanın")
        _keyboard._listener.start_if_necessary = _no_real_keyboard_hook


def settle_qt() -> None:
    """Önceki testlerden kalan pencereler yeni pencere kurulmadan silinsin: çöp toplayıcı şimdi çalışır, deleteLater
    bekleyenler silinir. Yoksa app.setStyleSheet bütün pencereleri yeniden boyarken araya giren bir çöp toplama eski
    bir pencereyi siler ve süreç erişim ihlaliyle düşer (yük altında, test_window_ux kurulurken görüldü)."""
    import gc

    from PyQt6.QtCore import QCoreApplication, QEvent

    gc.collect()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)


def fake_hotkey_manager():
    """Pencere testleri için HotkeyManager: sahte girdi arka ucuyla (gerçek klavye kancası yok); önce settle_qt()."""
    from _fakes import FakeBackend
    from src.core.hotkey_manager import HotkeyManager

    settle_qt()
    return HotkeyManager(backend=FakeBackend())


def _delete_leftover_widgets() -> None:
    """Süreç sonunda kalan üst düzey pencereler Python kapanmadan, QApplication hâlâ varken silinir. Yoksa PyQt
    kapanışta onları rastgele sırayla siler ve süreç ara sıra erişim ihlaliyle (127/139) çıkar. Uygulama bunu kendi
    kapanışında yapar (FlexiKeyApp._teardown_qt_objects)."""
    qtwidgets = sys.modules.get("PyQt6.QtWidgets")
    if qtwidgets is None or qtwidgets.QApplication.instance() is None:
        return
    from PyQt6 import sip
    from PyQt6.QtCore import QCoreApplication, QEvent

    for widget in qtwidgets.QApplication.topLevelWidgets():
        if not sip.isdeleted(widget):
            sip.delete(widget)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)


atexit.register(_delete_leftover_widgets)
