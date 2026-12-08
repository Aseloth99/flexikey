"""Güncelleme penceresi sürüm notları: düz metinde satır sonları korunur, HTML ise HTML olarak gösterilir."""

import _registry_guard  # noqa: F401,E402  (testler gerçek kayıt defterine yazamaz)
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":  # Ekransız Qt, Windows'ta yazı tiplerini kendi bulamaz: her harf 12 px'lik kutu sayılır.
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
import pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from PyQt6.QtWidgets import QApplication, QTextEdit  # noqa: E402

from src.gui.update_dialog import UpdateDialog  # noqa: E402


class UpdateNotesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _notes(self, text):
        dialog = UpdateDialog("1.2.3", text, False, None, "tr")
        self.addCleanup(dialog.deleteLater)
        return dialog.findChild(QTextEdit)

    def test_plain_text_keeps_its_line_breaks(self):
        box = self._notes("Yenilikler:\n- bir\n- iki")
        self.assertEqual(box.toPlainText().splitlines(), ["Yenilikler:", "- bir", "- iki"])

    def test_html_notes_are_still_rendered_as_html(self):
        box = self._notes("<p>Merhaba</p><ul><li>madde</li></ul>")
        self.assertIn("madde", box.toPlainText())
        self.assertNotIn("<li>", box.toPlainText())

    def test_empty_notes_fall_back_to_a_default_line(self):
        self.assertTrue(self._notes("").toPlainText().strip())


if __name__ == "__main__":
    unittest.main()
