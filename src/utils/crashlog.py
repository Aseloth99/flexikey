"""FlexiKey crash logger — yakalanmamış hataları ve native çökmeleri kaydeder."""

from __future__ import annotations

import faulthandler
import sys
import tempfile
import traceback
from pathlib import Path

from src.utils import platform_utils

_log_handle = None

MAX_CRASH_LOG_BYTES = 1024 * 1024   # açılışta bundan büyükse crash.log -> crash.log.1 (eskisinin yerine), yenisi boş başlar


def rotate_crash_log(path: Path, max_bytes: int = MAX_CRASH_LOG_BYTES) -> bool:
    """crash.log sınırsız büyümesin: `max_bytes`'tan büyükse `crash.log.1` olarak yeniden adlandırılır (varsa eski `.1`
    silinir). Açılışı asla engellemez: her hata yutulur. Döndürdüyse True."""
    try:
        if path.stat().st_size <= max_bytes:
            return False
        path.replace(path.with_name(path.name + ".1"))
        return True
    except OSError:
        return False


def crash_log_path() -> Path:
    from src.utils.helpers import get_user_log_dir

    try:
        folder = Path(get_user_log_dir())
        platform_utils.ensure_private_dir(str(folder))
    except OSError:
        folder = Path(tempfile.gettempdir()) / "FlexiKey" / "logs"
        platform_utils.ensure_private_dir(str(folder))
    return folder / "crash.log"


def install_crash_log() -> Path:
    global _log_handle
    path = crash_log_path()
    if _log_handle is not None:
        return path
    rotate_crash_log(path)
    try:
        _log_handle = path.open("a", encoding="utf-8", errors="replace")
        platform_utils.restrict_file(str(path))
        faulthandler.enable(_log_handle, all_threads=True)
    except Exception:
        pass

    def _hook(exc_type, exc, tb) -> None:
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        try:
            if _log_handle is not None:
                _log_handle.write(text + "\n")
                _log_handle.flush()
        except Exception:
            pass
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = _hook
    return path
