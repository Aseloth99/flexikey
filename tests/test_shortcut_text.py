"""Menülerdeki kısayol metni Ctrl+Shift+N biçiminde kalmalı ("Kontrol+Üst Karakter+N" olmamalı)."""

import _registry_guard  # noqa: F401,E402  (testler gerçek kayıt defterine yazamaz)
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":  # Ekransız Qt, Windows'ta yazı tiplerini kendi bulamaz: her harf 12 px'lik kutu sayılır.
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtGui import QKeySequence  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402


class ShortcutTextTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _text(self, seq: str) -> str:
        return QKeySequence(seq).toString(QKeySequence.SequenceFormat.NativeText)

    @unittest.skipIf(sys.platform == "darwin", "macOS simge kullanır")
    def test_turkish_ui_keeps_english_key_names(self) -> None:
        from src.utils.locales import install_qt_translations
        install_qt_translations("tr")
        self.assertEqual(self._text("Ctrl+Shift+N"), "Ctrl+Shift+N")
        self.assertEqual(self._text("Ctrl+Q"), "Ctrl+Q")
        self.assertEqual(self._text("Alt+F4"), "Alt+F4")

    @unittest.skipIf(sys.platform == "darwin", "macOS simge kullanır")
    def test_switching_language_does_not_stack_translators(self) -> None:
        from src.utils import locales
        for lang in ("tr", "en", "tr"):
            locales.install_qt_translations(lang)
        self.assertLessEqual(len(locales._qt_translators), 2)
        self.assertEqual(self._text("Ctrl+Shift+N"), "Ctrl+Shift+N")


if __name__ == "__main__":
    unittest.main()
