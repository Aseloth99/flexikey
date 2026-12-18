"""
Ana pencere, kısayol ve metin genişletme pencereleri
"""

import os
from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QTabWidget,
    QLineEdit, QComboBox, QLabel, QDialog,
    QFormLayout, QCheckBox, QTextEdit,
    QFrame, QFileDialog,
    QMenu, QSizePolicy, QApplication, QScrollArea, QGridLayout, QButtonGroup, QStackedWidget, QListWidget
)
from PyQt6.QtCore import Qt, QTimer, QSize, pyqtSignal, QEvent, QMimeData
from PyQt6.QtGui import QIcon, QKeySequence, QAction, QKeyEvent, QActionGroup, QCursor, QShortcut, QTextCursor
import datetime
import sys
import time
import uuid
from src.utils.locales import AUTO_LANGUAGE, get_active_language, install_qt_translations, language_choices, t
from src.utils.theme_manager import (
    ACCENTS, DEFAULT_ACCENT, ORDERED_ACCENT_KEYS, accent_hex,
    create_theme_system_icon, create_theme_dark_icon, create_theme_light_icon,
    create_accent_swatch_icon, create_language_icon,
    create_globe_icon,
    create_settings_gear_icon,
    create_keyboard_icon,
    apply_html_editor_style,
    _nav_colors,
)
from src.gui.list_widgets import CardListWidget, HotkeyCard, ExpansionCard
from src.gui.chrome_dialog import ChromeDialog
from src.gui.screen_refit import ScreenRefitter
from src.gui.settings_icons import settings_icon
from src.gui.settings_rows import (
    CONTROL_WIDTH, CheckRow, HeroCard, SettingGroup, SettingRow, fit_pages, fit_sidebar, make_nav_button, make_page,
    page_width,
)
from src.gui.message_box import MessageBox
from src.gui.hover_fix import settle_hover, settle_hover_after_menu
from src.gui.toast import toast_for
from src.gui import window_geometry

from src.gui.toolbar_icons import menu_icon, strip_symbols, toolbar_icon
from src.gui.command_icons import ACTION_GLYPHS, GROUP_GLYPHS, GlyphLabel, command_glyph, glyph_icon
from src.gui.window_glyphs import CLOSE, MAXIMIZE, MINIMIZE, RESTORE, UPDATE, TitleGlyphButton, readable_accent
from src.utils.helpers import format_shortcut_for_display
from src.utils.settings_manager import (
    CASE_ADAPT, CASE_KEY, DEFAULT_SEARCH_HOTKEY, DEFAULT_SETTINGS, SECRET_FROM_OTHER_ACCOUNT, SUGGESTED_SEARCH_HOTKEY,
    exportable_records, expansion_options, is_locked_secret, is_secret_record, item_key, normalize_excluded_apps,
    option_fields, register_saved_items, search_hotkey_uses_ctrl_alt, secret_count, valid_search_hotkey,
)
from src.core import win_focus
from src.core import snippets


class _ItemGone(Exception):
    """Satır numarasıyla seçilen öğe dosyada artık yok (bu arada komut satırı ya da elle düzenleme sildi)."""
from src.utils import startup
from src.core.clipboard_utils import private_mime_data

try:
    import winreg
except ImportError:
    winreg = None

# Kartın menüsünden kopyalanan gizli değer bu süre sonra panodan silinir (parola yöneticilerindeki gibi).
SECRET_CLIPBOARD_MS = 30_000
SECRET_MARKER_FORMAT = "application/x-flexikey-secret-copy"  # rastgele kimlik; değerin kendisi değil


def _feedback(window, text: str, kind: str = "success", action_text: str = "", action=None,
              duration_ms: int | None = None) -> None:
    """Uygulama içi bir işlemin sonucu (kaydedildi, silindi, dışa aktarıldı...).

    Pencere (ya da üstündeki Ayarlar gibi bir pencere) görünüyorsa pencere içinde kısa bir toast; görünmüyorsa
    (tepsideyken) masaüstü bildirimi (o da yalnızca kullanıcı bildirimleri açtıysa). Aynı şey iki kez söylenmez."""
    show = getattr(window, "show_toast", None)
    if callable(show) and show(text, kind, action_text, action, duration_ms):
        return
    notifier = getattr(window, "notification_manager", None)
    if notifier is not None:
        {"success": notifier.success, "error": notifier.error}.get(kind, notifier.info)(text)


def _open_containing_folder(path: str) -> None:
    """Dosyanın klasörünü açar; Windows'ta Gezgin dosyayı seçili gösterir."""
    path = os.path.normpath(os.path.abspath(path))
    if sys.platform == "win32" and os.path.exists(path):
        import subprocess
        try:
            subprocess.Popen(["explorer", "/select,", path])
            return
        except OSError:
            pass
    from PyQt6.QtCore import QUrl
    from PyQt6.QtGui import QDesktopServices
    QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))


class EnhancedKeySequenceEdit(QLineEdit):
    """Kısayol ve tek tuşları (Win tuşu, Scroll Lock, Esc vb.) temiz ve kullanıcı dostu yakalayan gelişmiş giriş alanı."""
    
    keySequenceChanged = pyqtSignal(str)
    
    def __init__(self, parent=None, lang: str | None = None):
        super().__init__(parent)
        self._shortcut = ""
        self.setReadOnly(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setClearButtonEnabled(True)
        self.setPlaceholderText(t("key_capture_placeholder", lang or get_active_language()))
        self.textChanged.connect(self._on_text_changed)
        
    def _on_text_changed(self, text: str):
        if not text:
            self._shortcut = ""
            self.keySequenceChanged.emit("")
            
    def set_shortcut(self, shortcut: str):
        """Kısayolu canonical formata çevirip kaydeder ve kullanıcı dostu görüntüler."""
        if not shortcut:
            self._shortcut = ""
            self.setText("")
            return
        
        raw = str(shortcut).strip()
        lower = raw.lower()
        lower = lower.replace('meta+', 'win+').replace('windows+', 'win+').replace('cmd+', 'win+')
        if lower.startswith('meta') and '+' not in lower:
            lower = 'win'
            
        single_norm = {
            'scrolllock': 'scroll lock', 'scroll_lock': 'scroll lock',
            'printscreen': 'print screen', 'print_screen': 'print screen',
            'pageup': 'page up', 'page_up': 'page up',
            'pagedown': 'page down', 'page_down': 'page down',
            'capslock': 'caps lock', 'caps_lock': 'caps lock',
            'numlock': 'num lock', 'num_lock': 'num lock',
        }
        if '+' not in lower and lower in single_norm:
            lower = single_norm[lower]
            
        self._shortcut = lower
        display = format_shortcut_for_display(self._shortcut)
        self.setText(display)
        self.keySequenceChanged.emit(self._shortcut)
        
    def get_shortcut(self) -> str:
        return self._shortcut

    def event(self, event):
        # Kısayol yakalanırken pencerenin kısayolları (Ctrl+Enter = Kaydet) tuşu kapmasın: Ctrl+Enter de kaydedilebilsin.
        if event.type() == QEvent.Type.ShortcutOverride:
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent):
        key = event.key()
        modifiers = event.modifiers()
        
        # Yalnızca modifier tuşuna basıldıysa anlık görsel geri bildirim ver
        if key in (
            Qt.Key.Key_Control,
            Qt.Key.Key_Shift,
            Qt.Key.Key_Alt,
            Qt.Key.Key_Meta,
            Qt.Key.Key_AltGr,
        ):
            mods = []
            if modifiers & Qt.KeyboardModifier.ControlModifier or key == Qt.Key.Key_Control:
                mods.append("Ctrl")
            if modifiers & Qt.KeyboardModifier.AltModifier or key == Qt.Key.Key_Alt:
                mods.append("Alt")
            if modifiers & Qt.KeyboardModifier.ShiftModifier or key == Qt.Key.Key_Shift:
                mods.append("Shift")
            if modifiers & Qt.KeyboardModifier.MetaModifier or key == Qt.Key.Key_Meta:
                mods.append("Win")
            if mods:
                self.setText(" + ".join(mods) + " + ...")
            event.accept()
            return
            
        # Modifier listesi oluştur
        mods_canonical = []
        mods_display = []
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            mods_canonical.append('ctrl')
            mods_display.append('Ctrl')
        if modifiers & Qt.KeyboardModifier.AltModifier:
            mods_canonical.append('alt')
            mods_display.append('Alt')
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            mods_canonical.append('shift')
            mods_display.append('Shift')
        if modifiers & Qt.KeyboardModifier.MetaModifier:
            mods_canonical.append('win')
            mods_display.append('Win')
            
        canonical_key, display_key = self._resolve_key(key, event)
        if not canonical_key:
            event.accept()
            return
            
        if mods_canonical:
            final_canonical = "+".join(mods_canonical) + "+" + canonical_key
            final_display = " + ".join(mods_display) + " + " + display_key
        else:
            final_canonical = canonical_key
            final_display = display_key
            
        self._shortcut = final_canonical
        self.setText(final_display)
        self.keySequenceChanged.emit(self._shortcut)
        event.accept()
        
    def _resolve_key(self, key: int, event: QKeyEvent) -> tuple:
        """(canonical_name, display_name) döndürür."""
        special_keys = {
            Qt.Key.Key_ScrollLock: ('scroll lock', 'Scroll Lock'),
            Qt.Key.Key_Pause: ('pause', 'Pause'),
            Qt.Key.Key_Print: ('print screen', 'Print Screen'),
            Qt.Key.Key_Insert: ('insert', 'Insert'),
            Qt.Key.Key_Delete: ('delete', 'Delete'),
            Qt.Key.Key_Home: ('home', 'Home'),
            Qt.Key.Key_End: ('end', 'End'),
            Qt.Key.Key_PageUp: ('page up', 'Page Up'),
            Qt.Key.Key_PageDown: ('page down', 'Page Down'),
            Qt.Key.Key_Up: ('up', '↑'),
            Qt.Key.Key_Down: ('down', '↓'),
            Qt.Key.Key_Left: ('left', '←'),
            Qt.Key.Key_Right: ('right', '→'),
            Qt.Key.Key_Enter: ('enter', 'Enter'),
            Qt.Key.Key_Return: ('enter', 'Enter'),
            Qt.Key.Key_Tab: ('tab', 'Tab'),
            Qt.Key.Key_Backspace: ('backspace', 'Backspace'),
            Qt.Key.Key_Escape: ('esc', 'Esc'),
            Qt.Key.Key_Space: ('space', 'Space'),
            Qt.Key.Key_CapsLock: ('caps lock', 'Caps Lock'),
            Qt.Key.Key_NumLock: ('num lock', 'Num Lock'),
        }
        if key in special_keys:
            return special_keys[key]
            
        if Qt.Key.Key_F1 <= key <= Qt.Key.Key_F24:
            n = key - Qt.Key.Key_F1 + 1
            return (f"f{n}", f"F{n}")
            
        try:
            native_vk = event.nativeVirtualKey()
            if native_vk:
                if 0x30 <= native_vk <= 0x39:
                    ch = chr(native_vk)
                    return (ch, ch)
                if 0x41 <= native_vk <= 0x5A:
                    ch = chr(native_vk)
                    return (ch.lower(), ch.upper())
                if 0x60 <= native_vk <= 0x69:
                    num = str(native_vk - 0x60)
                    return (f"numpad {num}", f"Num {num}")
                vk_punct = {
                    0xBE: ('.', '.'),
                    0xBC: (',', ','),
                    0xBF: ('/', '/'),
                    0xBA: (';', ';'),
                    0xDE: ("'", "'"),
                    0xDC: ('\\', '\\'),
                    0xDB: ('[', '['),
                    0xDD: (']', ']'),
                    0xBD: ('-', '-'),
                    0xBB: ('=', '='),
                    0xC0: ('`', '`'),
                    0x6E: ('.', 'Num .'),
                    0x6A: ('*', 'Num *'),
                    0x6B: ('+', 'Num +'),
                    0x6D: ('-', 'Num -'),
                    0x6F: ('/', 'Num /'),
                }
                if native_vk in vk_punct:
                    return vk_punct[native_vk]
        except Exception:
            pass
            
        try:
            t = event.text().strip()
            if t and len(t) == 1:
                return (t.lower(), t.upper())
        except Exception:
            pass
            
        if 32 <= key <= 126:
            ch = chr(key)
            return (ch.lower(), ch.upper())
            
        try:
            key_enum = Qt.Key(key)
            name = key_enum.name if hasattr(key_enum, 'name') else None
            if name and name.startswith('Key_'):
                clean = name[4:].lower().replace('_', ' ')
                return (clean, clean.title())
        except Exception:
            pass
            
        return ("", "")


def is_system_dark_mode():
    """Sistem koyu tema mı? Windows / macOS / Linux."""
    if sys.platform == "win32" and winreg is not None:
        try:
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
                0,
                winreg.KEY_READ
            )
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            winreg.CloseKey(key)
            return value == 0
        except Exception:
            return True   # okunamadı: varsayılan koyu (diğer uygulamalarla aynı)
    if sys.platform == "darwin":
        try:
            import subprocess
            out = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True, text=True, timeout=3,
            )
            return "Dark" in (out.stdout or "")
        except Exception:
            return True
    theme = os.environ.get("GTK_THEME", "") + " " + os.environ.get("QT_STYLE_OVERRIDE", "")
    return "dark" in theme.lower()


def is_windows_dark_mode():
    """Eski ad — is_system_dark_mode ile aynı."""
    return is_system_dark_mode()


def fade_in_window(widget, step: float = 0.1, interval: int = 15, delay: int = 0) -> None:
    """Pencereyi yumuşakça görünür yapar (opaklık 0 -> 1).

    Zamanlayıcı pencereden UZUN yaşayabilir (hemen kapatılan/silinen pencere, testler). Silinmiş C++ nesnesine dokunmak
    RuntimeError verir; PyQt6 bunu yakalanmamış slot istisnası sayıp uygulamayı abort() ile sonlandırır (Windows'ta çıkış kodu
    0xC0000409). Bu yüzden tik içinde korunur: pencere silindiyse zincir sessizce biter."""
    try:
        widget.setWindowOpacity(0)
    except RuntimeError:
        return

    def tick():
        try:
            opacity = widget.windowOpacity()
            if opacity < 1:
                widget.setWindowOpacity(opacity + step)
                QTimer.singleShot(interval, tick)
        except RuntimeError:      # pencere bu arada silindi
            return

    if delay:
        QTimer.singleShot(delay, tick)
    else:
        tick()


def polish_widget(widget):
    """Dinamik class özelliğinin QSS'te uygulanmasını sağlar."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def apply_window_rounding(window):
    """Windows 11 DWM pencere yuvarlama niteliğini ayarlar"""
    if sys.platform == "win32":
        try:
            import ctypes
            DWMWA_WINDOW_CORNER_PREFERENCE = 33
            DWMWCP_ROUND = 2
            hwnd = int(window.winId())
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, DWMWA_WINDOW_CORNER_PREFERENCE,
                ctypes.byref(ctypes.c_int(DWMWCP_ROUND)),
                ctypes.sizeof(ctypes.c_int)
            )
        except Exception:
            pass


def apply_rounded_mask(widget, radius: int = 16):
    """Frameless pencerede içerik köşelerini yuvarlatır."""
    from PyQt6.QtCore import QRectF
    from PyQt6.QtGui import QPainterPath, QRegion
    rect = widget.rect()
    if rect.width() <= 0 or rect.height() <= 0:
        return
    path = QPainterPath()
    path.addRoundedRect(QRectF(rect), radius, radius)
    widget.setMask(QRegion(path.toFillPolygon().toPolygon()))


def make_hint_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("hint_label")
    label.setWordWrap(True)
    label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
    return label


def wrap_field_with_hint(control: QWidget, hint_text: str) -> QWidget:
    wrap = QWidget()
    wrap.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
    layout = QVBoxLayout(wrap)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    layout.addWidget(control)
    layout.addWidget(make_hint_label(hint_text))
    return wrap


class FramelessResizableDialog(ChromeDialog):
    """Kenarlardan boyutlandırılabilen düzenleme penceresi (Kısayol / Genişletme): ortak `ChromeDialog` çerçevesi
    (özel başlık çubuğu, gölge payından sistem yeniden boyutlandırması) + Ctrl+Enter ile kaydetme."""

    def __init__(self, parent=None):
        super().__init__(parent, resizable=True)

    def _cd_bar_widget(self):
        bar = super()._cd_bar_widget()
        if self._cd_max is not None:
            self._cd_max.hide()   # bu pencereler boyutlandırılır ama büyütülmez (eskisi gibi yalnızca ✕)
        return bar

    def _setup_save_keys(self, save_btn: QPushButton, btn_layout: QHBoxLayout):
        """Ctrl+Enter kaydeder. Düz Enter kaydetmez: metin kutusunda alt satıra, tek satırlık alanda sonrakine geçer."""
        self._save_btn = save_btn
        for seq in ("Ctrl+Return", "Ctrl+Enter"):
            shortcut = QShortcut(QKeySequence(seq), self)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            shortcut.activated.connect(save_btn.click)
        save_btn.setToolTip(t("save_shortcut_tip", self.lang))
        hint = QLabel(t("save_shortcut_hint", self.lang))
        hint.setObjectName("hint_label")  # tema: soluk, küçük yazı
        hint.setProperty("save_hint", True)
        btn_layout.insertWidget(0, hint, 0, Qt.AlignmentFlag.AlignVCenter)
        # QDialog Enter'da "varsayılan" düğmeye basar (ilk düğme: Biçimsiz Yapıştır vb.); hiçbiri varsayılan olmasın.
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
            button.setDefault(False)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            event.modifiers() & Qt.KeyboardModifier.ControlModifier
        ):
            focus = self.focusWidget()
            if isinstance(focus, QPushButton) and focus.isEnabled():
                focus.click()
            elif isinstance(focus, (QLineEdit, QComboBox, QCheckBox)):
                self.focusNextChild()
            event.accept()
            return
        super().keyPressEvent(event)


class ImportExportDialog(ChromeDialog):
    """İçe/Dışa Aktarma seçim penceresi (ortak `ChromeDialog` çerçevesi)."""

    def __init__(self, parent, is_export=True):
        super().__init__(parent)
        self.is_export = is_export
        self.lang = get_active_language(
            parent.settings_manager.load_settings()
            if parent and hasattr(parent, "settings_manager")
            else None
        )
        self.setWindowTitle(
            t("ie_export_title", self.lang) if is_export else t("ie_import_title", self.lang)
        )
        self.setModal(True)
        self.setMinimumWidth(500)
        self.setMinimumHeight(440)

        self.setup_ui()

    def setup_ui(self):
        layout = QVBoxLayout(self.body_host)
        layout.setSpacing(12)
        layout.setContentsMargins(20, 16, 20, 16)

        header_text = t("ie_export_header", self.lang) if self.is_export else t("ie_import_header", self.lang)
        header = QLabel(header_text)
        header.setObjectName("section_header")
        layout.addWidget(header)

        card = QFrame()
        card.setObjectName("card_frame")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        card_layout.setSpacing(10)

        self.select_all_check = QCheckBox(t("ie_select_all", self.lang))
        self.select_all_check.setChecked(True)
        self.select_all_check.setStyleSheet("font-weight: 700;")
        self.select_all_check.toggled.connect(self.on_select_all_toggled)
        card_layout.addWidget(self.select_all_check)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        card_layout.addWidget(sep)

        self.hotkeys_check = QCheckBox(t("ie_cat_hotkeys", self.lang))
        self.hotkeys_check.setChecked(True)
        card_layout.addWidget(self.hotkeys_check)

        self.expansions_check = QCheckBox(t("ie_cat_expansions", self.lang))
        self.expansions_check.setChecked(True)
        card_layout.addWidget(self.expansions_check)

        self.theme_check = QCheckBox(t("ie_cat_theme", self.lang))
        self.theme_check.setChecked(True)
        card_layout.addWidget(self.theme_check)

        self.behavior_check = QCheckBox(t("ie_cat_behavior", self.lang))
        self.behavior_check.setChecked(True)
        card_layout.addWidget(self.behavior_check)

        self.update_check = QCheckBox(t("ie_cat_update", self.lang))
        self.update_check.setChecked(True)
        card_layout.addWidget(self.update_check)

        layout.addWidget(card)
        layout.addStretch()

        # Düğmeler: İptal solda, ana düğme en sağda
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(10)
        btn_layout.addStretch()

        cancel_btn = QPushButton(t("cancel", self.lang))
        cancel_btn.setProperty("class", "secondary")
        cancel_btn.setMinimumSize(90, 36)
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(cancel_btn)

        ok_btn = QPushButton(t("continue", self.lang))
        ok_btn.setProperty("class", "primary")
        ok_btn.setMinimumSize(110, 36)
        ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ok_btn.clicked.connect(self.accept)
        btn_layout.addWidget(ok_btn)

        layout.addLayout(btn_layout)

    def on_select_all_toggled(self, checked):
        """Tümünü seç/seçimi kaldır"""
        self.hotkeys_check.setChecked(checked)
        self.expansions_check.setChecked(checked)
        self.theme_check.setChecked(checked)
        self.behavior_check.setChecked(checked)
        self.update_check.setChecked(checked)
    
    def get_selected_options(self):
        """Seçilen seçenekleri döndür"""
        return {
            'hotkeys': self.hotkeys_check.isChecked(),
            'expansions': self.expansions_check.isChecked(),
            'theme': self.theme_check.isChecked(),
            'behavior': self.behavior_check.isChecked(),
            'update': self.update_check.isChecked()
        }


class SettingsDialog(ChromeDialog):
    """Ayarlar penceresi (ortak `ChromeDialog` çerçevesi; Lumina 1.3 düzeni): solda tek renk simgeli sekmeler (Genel,
    Görünüm, Yedekleme, Hakkında) ve altta sürüm; sağda sayfalar. Her sayfa bir başlık ve gruplanmış satırlardan oluşur:
    solda simge ya da onay kutusu, ortada başlık ve kısa açıklama, sağda kontrol (`settings_rows`). Tema ve renk canlı
    önizlenir; Kaydet kalıcı yapar, İptal/Esc/✕ eski görünüme döndürür."""

    ACCENT_DOT = 28   # vurgu rengi noktası (dört uygulamada 28 px)
    PAGE_GENERAL, PAGE_EXPANSION, PAGE_APPEARANCE, PAGE_BACKUP, PAGE_ABOUT = range(5)
    # (sekme adı anahtarı, simge). "Metin Genişletme" sayfası yalnızca Windows'ta (Hızlı Arama, program listesi ve
    # uzak masaüstü tespiti yalnızca orada var); diğer platformlarda sayfa yok, sonraki sayfalar bir öne kayar.
    NAV = (("settings_general", "general"), ("settings_expansion", "replace"), ("appearance", "appearance"),
           ("settings_backup", "backup"), ("about", "about"))

    def __init__(self, parent, settings_manager, theme_manager, notification_manager, update_checker=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self.theme_manager = theme_manager
        self.notification_manager = notification_manager
        self.update_checker = update_checker
        self.parent_window = parent

        self._saved_settings = self.settings_manager.load_settings()
        self.lang = get_active_language(self._saved_settings)
        self._initial_theme = self._saved_settings.get('theme', 'system')
        self._initial_accent = self._saved_settings.get('accent', DEFAULT_ACCENT)
        self.selected_accent = self._initial_accent

        self.setWindowTitle(t("settings_title", self.lang))
        self.setModal(True)
        self.setMinimumWidth(700)  # Lumina ile aynı genişlik (kenar çubuğu + sayfa)

        self._accent_buttons = {}
        self._rows = []            # simgeli satırlar: tema değişince simgeler yeniden boyanır
        if sys.platform != 'win32':
            self.NAV = tuple(item for item in type(self).NAV if item[0] != "settings_expansion")
            self.PAGE_EXPANSION = None
            self.PAGE_APPEARANCE, self.PAGE_BACKUP, self.PAGE_ABOUT = 1, 2, 3

        self.setup_ui()
        self.load_settings()
        self.finished.connect(self._cleanup_update_connection)
        self.ensurePolished()  # stil sayfasındaki yazı boyları ölçümde geçerli olsun
        fit_pages(self.stack, page_width(self.minimumWidth(), self.sidebar))

    def _fit_sidebar(self):
        """Seçili sekme kalın yazılır; en uzun ad kalınken de sığsın (Lumina ile aynı hesap)."""
        fit_sidebar(self.sidebar, self.nav_buttons)

    def _switch_tab(self, index):
        self.stack.setCurrentIndex(index)
        for i, btn in enumerate(self.nav_buttons):
            btn.setChecked(i == index)
        self._refresh_nav_icons()

    def _cleanup_update_connection(self):
        self._checking_updates = False
        if hasattr(self, "update_check"):
            self.update_check.cancel()
        if hasattr(self, "check_update_btn"):
            self.check_update_btn.setEnabled(True)
            self.check_update_btn.setText(t("check_updates", self.lang))
        if self.update_checker:
            try:
                self.update_checker.check_complete.disconnect(self.on_check_complete)
            except (TypeError, RuntimeError):
                pass
            try:
                self.update_checker.check_failed.disconnect(self.on_check_failed)
            except (TypeError, RuntimeError):
                pass

    def _current_version(self) -> str:
        if self.update_checker:
            return self.update_checker.get_current_version()
        from src.utils.updater import UpdateChecker
        return UpdateChecker.CURRENT_VERSION

    # ------------------------------------------------------------------ iskelet
    def setup_ui(self):
        root_layout = QVBoxLayout(self.body_host)
        root_layout.setContentsMargins(12, 12, 12, 14)
        root_layout.setSpacing(14)

        body_row = QHBoxLayout()
        body_row.setContentsMargins(0, 0, 0, 0)
        body_row.setSpacing(14)
        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        side_layout = QVBoxLayout(self.sidebar)
        side_layout.setContentsMargins(8, 8, 8, 10)
        side_layout.setSpacing(4)
        self.nav_buttons = []
        for index, (key, _icon) in enumerate(self.NAV):
            btn = make_nav_button(t(key, self.lang), self.sidebar)
            btn.clicked.connect(lambda _=False, i=index: self._switch_tab(i))
            side_layout.addWidget(btn)
            self.nav_buttons.append(btn)
        side_layout.addStretch()
        # Kenar çubuğunun dibinde sürüm (Windows 11 Ayarlar'daki gibi; Hakkında'yı açmadan görünür)
        self.lbl_sidebar_version = QLabel(f"FlexiKey {self._current_version()}", self.sidebar)
        self.lbl_sidebar_version.setObjectName("sidebar_version")
        self.lbl_sidebar_version.setContentsMargins(10, 0, 0, 0)
        side_layout.addWidget(self.lbl_sidebar_version)
        self._fit_sidebar()

        self.stack = QStackedWidget()
        self.stack.setObjectName("settingsStack")
        self.stack.addWidget(self._build_general_page())
        self.remote_expand_check = None
        self.search_check = self.search_key_edit = self.excluded_list = None
        if self.PAGE_EXPANSION is not None:
            self.stack.addWidget(self._build_expansion_page())
        self.stack.addWidget(self._build_appearance_page())
        self.stack.addWidget(self._build_backup_page())
        self.stack.addWidget(self._build_about_page())
        self.nav_buttons[0].setChecked(True)
        self.stack.setCurrentIndex(0)

        body_row.addWidget(self.sidebar)
        body_row.addWidget(self.stack, 1)
        root_layout.addLayout(body_row, 1)

        # ── Alt düğmeler (sabit): İptal solda, ana düğme (Kaydet) en sağda ──
        footer_layout = QHBoxLayout()
        footer_layout.setContentsMargins(0, 0, 0, 0)
        footer_layout.setSpacing(10)
        footer_layout.addStretch()

        cancel_btn = QPushButton(t("cancel", self.lang))
        cancel_btn.setProperty("class", "secondary")
        polish_widget(cancel_btn)
        cancel_btn.setMinimumSize(100, 36)
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject_and_restore)
        footer_layout.addWidget(cancel_btn)

        save_btn = QPushButton(t("save", self.lang))
        save_btn.setProperty("class", "primary")
        polish_widget(save_btn)
        save_btn.setMinimumSize(120, 36)
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self.save_and_close)
        footer_layout.addWidget(save_btn)

        root_layout.addLayout(footer_layout)
        self._refresh_icons()

    def _row(self, icon, title, desc="", control=None, control_top=False):
        row = SettingRow(icon, title, desc, control, control_top=control_top)
        self._rows.append(row)
        return row

    @staticmethod
    def _check(text_key, lang, tip_key=""):
        box = QCheckBox(t(text_key, lang))
        if tip_key:
            box.setToolTip(t(tip_key, lang))
        return box

    # ------------------------------------------------------------------ 1. Genel
    def _build_general_page(self):
        page, layout, self.general_header = make_page(t("settings_general", self.lang))

        self.lang_combo = QComboBox()
        self._populate_lang_combo()
        self.theme_manager.style_combo(self.lang_combo)
        self.lang_combo.setMinimumWidth(CONTROL_WIDTH)
        lang_group = SettingGroup()
        lang_group.add(self._row("globe", t("language", self.lang), t("settings_lang_desc", self.lang), self.lang_combo))
        layout.addWidget(lang_group)

        behavior = SettingGroup(t("behavior", self.lang))
        self.start_at_login_check = self._check("start_at_login", self.lang, "start_at_login_tip")
        behavior.add(CheckRow(self.start_at_login_check, t("start_at_login_tip", self.lang)))
        self.start_min_check = self._check("start_minimized", self.lang)
        behavior.add(CheckRow(self.start_min_check, t("start_minimized_desc", self.lang)))
        self.show_notif_check = self._check("show_notifications", self.lang, "show_notifications_tip")
        behavior.add(CheckRow(self.show_notif_check, t("show_notifications_tip", self.lang)))
        layout.addWidget(behavior)
        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------ 2. Metin Genişletme (yalnızca Windows)
    def _build_expansion_page(self):
        page, layout, self.expansion_header = make_page(t("settings_expansion", self.lang))

        search = SettingGroup(t("quick_search", self.lang))
        self.search_check = self._check("quick_search_enable", self.lang)
        search.add(CheckRow(self.search_check, t("quick_search_desc", self.lang)))
        self.search_key_edit = EnhancedKeySequenceEdit(lang=self.lang)
        self.search_key_edit.setMinimumWidth(CONTROL_WIDTH)
        self.search_key_edit.setMinimumHeight(34)
        self.search_key_row = search.add(self._row("layers", t("quick_search_key", self.lang),
                                                   t("quick_search_key_desc", self.lang), self.search_key_edit))
        self.search_check.toggled.connect(self._sync_search_row)
        self.search_check.clicked.connect(self._on_search_check_clicked)
        self.search_key_edit.keySequenceChanged.connect(self._sync_search_row)
        layout.addWidget(search)

        programs = SettingGroup(t("programs_group", self.lang))
        # Uzak masaüstü penceresi tespiti (eskiden Genel sayfasındaydı; ayar anahtarı aynı)
        self.remote_expand_check = self._check("expand_in_remote_windows", self.lang, "expand_in_remote_windows_tip")
        programs.add(CheckRow(self.remote_expand_check, t("expand_in_remote_windows_desc", self.lang)))
        self.excluded_add_btn = QPushButton(t("excluded_add", self.lang))
        self.excluded_add_btn.setProperty("class", "secondary")
        self.excluded_add_btn.setMinimumHeight(32)
        self.excluded_add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.excluded_menu = QMenu(self.excluded_add_btn)
        self.excluded_menu.aboutToShow.connect(self._fill_excluded_menu)
        self.excluded_add_btn.setMenu(self.excluded_menu)
        self.excluded_remove_btn = QPushButton(t("excluded_remove", self.lang))
        self.excluded_remove_btn.setProperty("class", "secondary")
        self.excluded_remove_btn.setMinimumHeight(32)
        self.excluded_remove_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.excluded_remove_btn.clicked.connect(self._remove_excluded)
        excluded_row = programs.add(self._row("apps", t("excluded_apps", self.lang), t("excluded_apps_desc", self.lang),
                                              self.excluded_add_btn, control_top=True))
        excluded_row.add_control(self.excluded_remove_btn)
        self.excluded_list = QListWidget()
        self.excluded_list.setObjectName("excluded_list")
        self.excluded_list.setFixedHeight(96)
        self.excluded_list.itemSelectionChanged.connect(self._sync_excluded_buttons)
        excluded_row.body.addWidget(self.excluded_list)
        self.excluded_empty = QLabel(t("excluded_apps_empty", self.lang))
        self.excluded_empty.setObjectName("row_desc")
        self.excluded_empty.setWordWrap(True)
        excluded_row.body.addWidget(self.excluded_empty)
        layout.addWidget(programs)
        layout.addStretch(1)
        return page

    def _on_search_check_clicked(self, checked: bool):
        """Kullanıcı kısayolu açtı: kutu boşsa önerilen kısayol yazılır ve kutuya odaklanılır (başka tuşlara basmak
        yeter)."""
        if not checked:
            return
        if not self.search_key_edit.get_shortcut().strip():
            self.search_key_edit.set_shortcut(SUGGESTED_SEARCH_HOTKEY)
        self.search_key_edit.setFocus()

    def _sync_search_row(self, *_):
        """Kısayol satırı: kısayol kapalıyken pasif; kayıtlı kısayol alınamadıysa açıklamada neden yazar; Ctrl+Alt
        birleşimi AltGr ile yazılan karakterlere karşı uyarılır."""
        if self.search_check is None:
            return
        on = self.search_check.isChecked()
        self.search_key_edit.setEnabled(on)
        desc = t("quick_search_key_desc", self.lang)
        manager = getattr(self.parent_window, "hotkey_manager", None)
        state = getattr(manager, "search_state", "")
        saved = getattr(manager, "search_shortcut", "")
        chosen = self.search_key_edit.get_shortcut()
        problem = None
        if on and saved and chosen == saved:
            problem = {"taken": t("quick_search_taken", self.lang),
                       "conflict": t("quick_search_conflict", self.lang),
                       "invalid": t("quick_search_invalid", self.lang)}.get(state)
        if problem is None and on and search_hotkey_uses_ctrl_alt(chosen):
            problem = t("quick_search_altgr", self.lang)
        if self.search_key_row.lbl_desc is not None:
            self.search_key_row.lbl_desc.setText(problem or desc)

    def excluded_apps(self) -> list:
        if self.excluded_list is None:
            return []
        return normalize_excluded_apps([self.excluded_list.item(i).text() for i in range(self.excluded_list.count())])

    def _set_excluded(self, names) -> None:
        self.excluded_list.clear()
        for name in normalize_excluded_apps(list(names or [])):
            self.excluded_list.addItem(name)
        self._sync_excluded_buttons()

    def add_excluded(self, name: str) -> None:
        names = self.excluded_apps()
        clean = normalize_excluded_apps([name])
        if clean and clean[0] not in names:
            self._set_excluded(names + clean)
        matches = self.excluded_list.findItems(clean[0], Qt.MatchFlag.MatchExactly) if clean else []
        if matches:
            self.excluded_list.setCurrentItem(matches[0])

    def _remove_excluded(self):
        for item in self.excluded_list.selectedItems():
            self.excluded_list.takeItem(self.excluded_list.row(item))
        self._sync_excluded_buttons()

    def _sync_excluded_buttons(self):
        has_items = self.excluded_list.count() > 0
        self.excluded_list.setVisible(has_items)
        self.excluded_empty.setVisible(not has_items)
        self.excluded_remove_btn.setEnabled(bool(self.excluded_list.selectedItems()))

    def _fill_excluded_menu(self):
        """Ekle menüsü: şu an açık pencereli programlar (listede olmayanlar) + Gözat…."""
        self.excluded_menu.clear()
        present = set(self.excluded_apps())
        programs = [(exe, title) for exe, title in win_focus.open_programs() if exe not in present]
        for exe, title in programs:
            label = f"{exe}  ·  {title}" if title else exe
            if len(label) > 70:
                label = label[:69] + "…"
            action = self.excluded_menu.addAction(label)
            action.triggered.connect(lambda _=False, name=exe: self.add_excluded(name))
        if not programs:
            empty = self.excluded_menu.addAction(t("excluded_none_open", self.lang))
            empty.setEnabled(False)
        self.excluded_menu.addSeparator()
        browse = self.excluded_menu.addAction(t("excluded_browse", self.lang))
        browse.triggered.connect(self._browse_excluded)

    def _browse_excluded(self):
        path, _ = QFileDialog.getOpenFileName(self, t("excluded_apps", self.lang), "", t("exe_files", self.lang))
        if path:
            self.add_excluded(path)

    def _style_excluded_list(self, pal: dict) -> None:
        if self.excluded_list is None:
            return
        self.excluded_list.setStyleSheet(
            f"QListWidget#excluded_list {{ background: {pal.get('surface2', '#262626')};"
            f" border: 1px solid {pal.get('border', '#2e2e2e')}; border-radius: 6px; padding: 4px;"
            f" color: {pal.get('text', '#e8e8e8')}; outline: none; }}"
            f" QListWidget#excluded_list::item {{ padding: 3px 6px; border-radius: 4px; }}"
            f" QListWidget#excluded_list::item:selected {{ background: {pal.get('accent_soft', '#244')};"
            f" color: {pal.get('text', '#e8e8e8')}; }}")

    # ------------------------------------------------------------------ 2. Görünüm
    def _build_appearance_page(self):
        page, layout, self.appearance_header = make_page(t("appearance", self.lang))

        self.theme_combo = QComboBox()
        self.theme_combo.addItems([        # Sistem / Koyu / Açık (her yerde aynı sıra); indeks eşlemesi THEME_BY_INDEX
            t("theme_system", self.lang),
            t("theme_dark", self.lang),
            t("theme_light", self.lang),
        ])
        self.theme_manager.style_combo(self.theme_combo)
        self.theme_combo.setMinimumWidth(CONTROL_WIDTH)
        self.theme_combo.currentIndexChanged.connect(self._preview_theme)
        group = SettingGroup()
        group.add(self._row("theme", t("theme", self.lang), t("settings_theme_desc", self.lang), self.theme_combo))

        # Renk (vurgu): 10 renk tek sırada; seçili rengin adı satırın sağında
        self.accent_name_label = QLabel()
        self.accent_name_label.setObjectName("row_value")
        accent_row = group.add(self._row("accent", t("accent_color", self.lang), t("accent_desc", self.lang),
                                         self.accent_name_label, control_top=True))
        accent_grid = QHBoxLayout()
        accent_grid.setContentsMargins(0, 6, 0, 2)
        accent_grid.setSpacing(8)
        for key in ORDERED_ACCENT_KEYS:
            spec = ACCENTS[key]
            btn = QPushButton(accent_row)
            btn.setFixedSize(self.ACCENT_DOT, self.ACCENT_DOT)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            label = spec.get("label_tr" if getattr(self, "lang", "tr") == "tr" else "label_en", spec.get("label", key))
            # varsayılan rengin ipucu bunu söyler: "Turkuaz (varsayılan)"
            btn.setToolTip(t("accent_default_tip", self.lang).format(label) if key == DEFAULT_ACCENT else label)
            btn.setAccessibleName(btn.toolTip())
            btn.clicked.connect(lambda checked, k=key: self._on_accent_selected(k))
            self._accent_buttons[key] = btn
            accent_grid.addWidget(btn)
        accent_grid.addStretch()
        accent_row.body.addLayout(accent_grid)
        layout.addWidget(group)
        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------ 3. Yedekleme
    def _build_backup_page(self):
        page, layout, self.backup_header = make_page(t("settings_backup", self.lang))
        group = SettingGroup(t("backup_restore", self.lang))
        self.export_btn = QPushButton(t("export_btn_short", self.lang))
        self.import_btn = QPushButton(t("import_btn_short", self.lang))
        for button, tip, slot in ((self.export_btn, "export_settings_btn", self._on_export_clicked),
                                  (self.import_btn, "import_settings_btn", self._on_import_clicked)):
            button.setProperty("class", "secondary")
            polish_widget(button)
            button.setMinimumHeight(36)
            button.setMinimumWidth(110)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(t(tip, self.lang))
            button.clicked.connect(slot)
        group.add(self._row("upload", t("export_settings_btn", self.lang), t("export_desc", self.lang), self.export_btn))
        group.add(self._row("download", t("import_settings_btn", self.lang), t("import_desc", self.lang), self.import_btn))
        layout.addWidget(group)
        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------ 4. Hakkında
    def _build_about_page(self):
        page, layout, _header = make_page()

        # Kimlik kartı: simge, ad, sürüm ve alt başlık, site bağlantısı
        self.hero = HeroCard(t("about_heading", self.lang),
                             f"{t('about_version', self.lang).format(self._current_version())} — "
                             f"{t('about_subtitle', self.lang)}")
        self.link_site = QLabel()
        self.link_site.setObjectName("about_link")
        self.link_site.setTextFormat(Qt.TextFormat.RichText)
        self.link_site.setOpenExternalLinks(True)
        self.link_site.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hero.add_line(self.link_site)
        layout.addWidget(self.hero)

        # Güncellemeler: iki kutu her uygulamada aynı ("Otomatik Kontrol Et" + "Otomatik Kur"; kur, kontrol kapalıyken
        # pasif), ortak kısa ipucu
        updates = SettingGroup(t("updates", self.lang))
        self.auto_update_check = self._check("auto_update_check", self.lang, "auto_update_tip")
        updates.add(CheckRow(self.auto_update_check))
        self.auto_update_install = self._check("auto_update_install", self.lang, "auto_update_tip")
        install_row = updates.add(CheckRow(self.auto_update_install, t("auto_update_tip", self.lang)))
        self.update_hint = install_row.lbl_desc
        self.auto_update_check.toggled.connect(self.auto_update_install.setEnabled)

        self._checking_updates = False
        status = QFrame()
        status.setObjectName("setting_row")
        up_btn_row = QHBoxLayout(status)
        up_btn_row.setContentsMargins(14, 11, 14, 11)
        up_btn_row.setSpacing(12)
        self.check_update_btn = QPushButton(t("check_updates", self.lang))
        self.check_update_btn.setProperty("class", "secondary")
        polish_widget(self.check_update_btn)
        self.check_update_btn.setMinimumHeight(36)
        self.check_update_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.check_update_btn.clicked.connect(self.check_for_updates)
        up_btn_row.addWidget(self.check_update_btn)

        # Durum satırı BOŞ başlar: denetim yapılmadan "Güncel" denmez (ilk sonuç "Kontrol Et"ten sonra yazılır)
        self.update_status = QLabel("")
        self.update_status.setObjectName("update_status")
        self.update_status.setWordWrap(True)
        from src.gui.update_check_ui import UpdateCheckAnimator
        self.update_check = UpdateCheckAnimator(self.check_update_btn, self.update_status, self)
        up_btn_row.addWidget(self.update_status, 1)
        # Yeni sürüm varsa durum metni yerine bu düğme görünür; güncelleme penceresini açar (tıklamak kurmaz)
        self.update_open_btn = QPushButton()
        self.update_open_btn.setProperty("class", "primary")
        polish_widget(self.update_open_btn)
        self.update_open_btn.setMinimumHeight(36)
        self.update_open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_open_btn.clicked.connect(self._open_pending_update)
        up_btn_row.addWidget(self.update_open_btn)
        up_btn_row.addStretch()
        updates.add(status)
        self.show_pending_update(getattr(self.parent_window, "update_version", ""))  # sessiz denetim zaten bulmuş olabilir
        layout.addWidget(updates)

        if self.update_checker:
            self.update_checker.check_complete.connect(self.on_check_complete)
            self.update_checker.check_failed.connect(self.on_check_failed)
        layout.addStretch(1)
        return page

    def _on_accent_selected(self, accent_key: str):
        """Kullanıcı yeni bir vurgu rengi seçtiğinde"""
        self.selected_accent = accent_key
        self._update_accent_buttons_ui()
        self._preview_theme()

    def _update_accent_buttons_ui(self):
        """Renk butonlarının görsel durumunu güncelle"""
        # the ring has to contrast with the card behind it: white vanished on the light theme
        ring = self.theme_manager.get_palette().get('text', '#ffffff') if self.theme_manager else '#ffffff'
        for key, btn in self._accent_buttons.items():
            spec = ACCENTS.get(key, ACCENTS[DEFAULT_ACCENT])
            color = spec["accent"]
            is_selected = (key == self.selected_accent)

            btn.setText("")
            # QSS min/max boyutu içerik kutusudur: 28 px nokta = içerik + 2 x kenar (genel QPushButton kuralının
            # 32 px yüksekliği noktayı 28x38'lik hapa çeviriyordu)
            def box(border: int) -> str:
                inner = self.ACCENT_DOT - 2 * border
                return (f"padding: 0px; min-width: {inner}px; max-width: {inner}px; "
                        f"min-height: {inner}px; max-height: {inner}px;")

            if is_selected:
                btn.setStyleSheet(f"""
                    QPushButton {{
                        background-color: {color};
                        border-radius: 14px;
                        border: 3px solid {ring};
                        {box(3)}
                    }}
                """)
            else:
                btn.setStyleSheet(f"""
                    QPushButton {{
                        background-color: {color};
                        border-radius: 14px;
                        border: 1px solid rgba(0,0,0,0.15);
                        {box(1)}
                    }}
                    QPushButton:hover {{
                        border: 2px solid {ring};
                        {box(2)}
                    }}
                """)

        current_spec = ACCENTS.get(self.selected_accent, ACCENTS[DEFAULT_ACCENT])
        self.accent_name_label.setText(current_spec.get('label_tr' if self.lang == 'tr' else 'label_en', current_spec['label']))

    # Tema listesi sırası Sistem / Koyu / Açık: indeks <-> ayar değeri eşlemesi TEK yerde (yükle, önizle, kaydet)
    THEME_BY_INDEX = ('system', 'dark', 'light')

    def _theme_index_for(self, theme: str) -> int:
        if theme == 'system':
            return 0
        return 2 if 'light' in theme else 1

    def _get_current_theme_target(self) -> str:
        theme = self.THEME_BY_INDEX[max(0, min(self.theme_combo.currentIndex(), 2))]
        if theme == 'system':
            return 'dark' if is_system_dark_mode() else 'light'
        return theme

    def _preview_theme(self):
        """Seçilen tema ve vurgu rengini anında canlı önizle"""
        target = self._get_current_theme_target()
        self.theme_manager.set_theme(target, self.selected_accent)
        if self._accent_buttons:
            self._update_accent_buttons_ui()  # the selection ring follows the theme's text colour
        self._refresh_icons()

    def _refresh_nav_icons(self):
        pal = self.theme_manager.get_palette()
        try:
            _tint, active = _nav_colors(pal)
        except Exception:
            active = pal.get("accent", "#00ACC1")
        idle = pal.get("text_muted", "#9e9e9e")
        for btn, (_key, icon) in zip(self.nav_buttons, self.NAV):
            btn.setIcon(settings_icon(icon, active if btn.isChecked() else idle))

    def _refresh_icons(self):
        """Sekme ve satır simgeleri, uygulama simgesi ve site bağlantısı güncel tema/vurgu rengiyle yeniden çizilir."""
        if not hasattr(self, "nav_buttons"):
            return
        pal = self.theme_manager.get_palette()
        self._refresh_nav_icons()
        for row in self._rows:
            row.set_icon_color(pal.get("text", "#e8e8e8"))
        self._style_excluded_list(pal)
        if hasattr(self, "hero"):
            icon = None
            getter = getattr(self.parent_window, "get_app_icon", None)
            if callable(getter):
                icon = getter()
            if icon is None or icon.isNull():
                icon = QApplication.windowIcon()
            self.hero.set_app_icon(icon)
            link = pal.get("accent_text", pal.get("accent", "#00ACC1"))
            self.link_site.setText(f"<a href='https://macik.com.tr' style='color:{link}'>macik.com.tr</a>")

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self._refresh_icons()  # ekranın ölçeği belli: simgeler bu DPR'de keskin çizilir

    def _palette_refreshed(self):
        """ChromeDialog: tema/vurgu pencere açıkken değişti; renge bağlı simgeler yenilenir."""
        self._refresh_icons()

    def load_settings(self):
        settings = self.settings_manager.load_settings()

        lang = settings.get('language', AUTO_LANGUAGE)
        self.lang_combo.blockSignals(True)
        self.theme_combo.blockSignals(True)
        lang_idx = self.lang_combo.findData(lang)
        if lang_idx >= 0:
            self.lang_combo.setCurrentIndex(lang_idx)

        theme = settings.get('theme', DEFAULT_SETTINGS['theme'])
        self.theme_combo.setCurrentIndex(self._theme_index_for(theme))
        self.lang_combo.blockSignals(False)
        self.theme_combo.blockSignals(False)

        self.selected_accent = settings.get('accent', DEFAULT_ACCENT)
        self._update_accent_buttons_ui()

        # yedek değerler DEFAULT_SETTINGS ile aynı (ayar anahtarı eksikse arayüz gerçek varsayılanı göstersin)
        self.start_min_check.setChecked(settings.get('start_minimized', DEFAULT_SETTINGS['start_minimized']))
        self.start_at_login_check.setChecked(self._is_startup_enabled())
        self.show_notif_check.setChecked(settings.get('show_notifications', DEFAULT_SETTINGS['show_notifications']))
        if self.remote_expand_check is not None:
            self.remote_expand_check.setChecked(
                settings.get('expand_in_remote_windows', DEFAULT_SETTINGS['expand_in_remote_windows']) is True)
        if self.search_check is not None:
            search_key = settings.get('search_hotkey', DEFAULT_SEARCH_HOTKEY)
            search_key = search_key.strip() if isinstance(search_key, str) else DEFAULT_SEARCH_HOTKEY
            self.search_check.setChecked(bool(search_key))
            self.search_key_edit.set_shortcut(search_key)
            self._sync_search_row()
        if self.excluded_list is not None:
            self._set_excluded(settings.get('excluded_apps') or [])
        self.auto_update_check.setChecked(settings.get('auto_update_check', DEFAULT_SETTINGS['auto_update_check']))
        self.auto_update_install.setChecked(settings.get('auto_update_install', DEFAULT_SETTINGS['auto_update_install']))
        self.auto_update_install.setEnabled(self.auto_update_check.isChecked())

    def _populate_lang_combo(self, selected: str | None = None):
        if not hasattr(self, 'lang_combo'):
            return
        if selected is None and self.lang_combo.count():
            selected = self.lang_combo.currentData()
        self.lang_combo.blockSignals(True)
        self.lang_combo.clear()
        self.lang_combo.setIconSize(QSize(22, 15))
        for code, label in language_choices(include_auto=True, lang=self.lang):
            self.lang_combo.addItem(create_language_icon(code), label, code)
        if selected is not None:
            idx = self.lang_combo.findData(selected)
            if idx >= 0:
                self.lang_combo.setCurrentIndex(idx)
        self.lang_combo.blockSignals(False)

    def reject(self):
        """İptal / ✕ / Esc: canlı önizlenen tema ve vurgu geri alınır (kaydedilmeyen değişiklik ekranda kalmaz)."""
        if self._initial_theme == 'system':
            actual = 'dark' if is_system_dark_mode() else 'light'
        else:
            actual = 'dark' if 'dark' in self._initial_theme else 'light'
        if (self.theme_manager.get_current_theme(), self.theme_manager.get_current_accent()) != (actual, self._initial_accent):
            self.theme_manager.set_theme(actual, self._initial_accent)
        super().reject()

    def reject_and_restore(self):
        """Eski ad: `reject` ile aynı."""
        self.reject()

    def check_for_updates(self):
        """Manuel güncelleme kontrolü"""
        if not self.update_checker:
            MessageBox.warning(self, t("error", self.lang), t("updater_not_found", self.lang))
            return
        if self._checking_updates or self.update_check.running:
            return
        self._checking_updates = True
        self.update_check.start(t("checking_updates", self.lang))
        self.update_checker.check_for_updates(show_message=True)

    def show_pending_update(self, version: str):
        """Yeni sürüm varsa "↑ Güncelle · vX" düğmesi durum metninin yerini alır (PulseTray'deki gibi)."""
        version = str(version or "")
        self.update_open_btn.setVisible(bool(version))
        self.update_status.setVisible(not version)
        if version:
            self.update_open_btn.setText("↑  " + t("update_pill", self.lang).format(version=version))
            self.update_open_btn.setToolTip(t("update_pill_tip", self.lang).format(version=version))

    def _open_pending_update(self):
        """Ayarlar kapanır (kaydedilmemiş değişiklikler uygulanmaz) ve güncelleme penceresi açılır: Ayarlar kalıcı
        (modal) olduğundan üstünde açılan güncelleme penceresi tıklanamazdı."""
        window = self.parent_window
        self.reject()
        if window is not None:
            QTimer.singleShot(0, window.show_pending_update)

    def on_check_complete(self, has_update):
        self._checking_updates = False
        from src.utils.updater import UpdateChecker
        version = UpdateChecker().get_current_version()
        if has_update:
            pending = getattr(self.parent_window, "update_version", "")
            if pending:
                self.update_check.cancel()
                self.show_pending_update(pending)
                return
            self.update_check.finish("new", t("update_available", self.lang))
        else:
            self.update_check.finish("ok", t("up_to_date", self.lang).format(version))

    def on_check_failed(self):
        self._checking_updates = False
        self.update_check.finish("fail", t("update_check_failed", self.lang))

    def save_and_close(self):
        lang_choice = self.lang_combo.currentData() or AUTO_LANGUAGE
        saved_theme = self.THEME_BY_INDEX[max(0, min(self.theme_combo.currentIndex(), 2))]
        values = dict(
            language=lang_choice,
            theme=saved_theme,
            accent=self.selected_accent,
            start_minimized=self.start_min_check.isChecked(),
            show_notifications=self.show_notif_check.isChecked(),
            auto_update_check=self.auto_update_check.isChecked(),
            auto_update_install=self.auto_update_install.isChecked(),
        )
        if self.remote_expand_check is not None:
            values['expand_in_remote_windows'] = self.remote_expand_check.isChecked()
        if self.search_check is not None:
            search_key = self.search_key_edit.get_shortcut().strip()
            if self.search_check.isChecked() and (not search_key or not valid_search_hotkey(search_key)):
                self._switch_tab(self.PAGE_EXPANSION)
                problem = "quick_search_invalid" if search_key else "quick_search_need_key"
                MessageBox.warning(self, t("quick_search", self.lang), t(problem, self.lang))
                self.search_key_edit.setFocus()
                return
            values['search_hotkey'] = search_key if self.search_check.isChecked() else ''
        if self.excluded_list is not None:
            values['excluded_apps'] = self.excluded_apps()
        self.settings_manager.update(**values)

        # Temayı kalıcı olarak uygula
        target = self._get_current_theme_target()
        self.theme_manager.set_theme(target, self.selected_accent)

        # Açılışta Başlat (Windows: Run kaydı; macOS/Linux: LaunchAgent / autostart)
        self._set_startup(self.start_at_login_check.isChecked())

        # Bildirimleri güncelle ("Kaydedildi" geri bildirimini pencere kapandıktan sonra ana pencere verir)
        self.notification_manager.set_enabled(self.show_notif_check.isChecked())
        self.accept()

    def _on_export_clicked(self):
        """Ayarları dışa aktar"""
        if hasattr(self.parent_window, 'export_settings'):
            self.parent_window.export_settings()

    def _on_import_clicked(self):
        """Ayarları içe aktar"""
        if hasattr(self.parent_window, 'import_settings'):
            self.parent_window.import_settings()
            self.load_settings()

    def _is_startup_enabled(self):
        return startup.is_enabled()

    def _set_startup(self, enable):
        try:
            startup.set_enabled(bool(enable), self.start_min_check.isChecked())
        except Exception as e:
            MessageBox.warning(self, t("error", self.lang), t("startup_error", self.lang).format(str(e)))


class CompactStackedWidget(QWidget):
    """Sadece aktif sayfayı layout'a dahil eden dinamik ve kompakt yığın widget'ı"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self._pages = []
        self._current_index = -1
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)

    def addWidget(self, widget):
        self._pages.append(widget)
        widget.hide()
        return len(self._pages) - 1

    def widget(self, index):
        return self._pages[index] if 0 <= index < len(self._pages) else None

    def currentWidget(self):
        return self._pages[self._current_index] if 0 <= self._current_index < len(self._pages) else None

    def indexOf(self, widget):
        try:
            return self._pages.index(widget)
        except ValueError:
            return -1

    def count(self):
        return len(self._pages)

    def currentIndex(self):
        return self._current_index

    def setCurrentIndex(self, index):
        if index == self._current_index or index < 0 or index >= len(self._pages):
            return
        if 0 <= self._current_index < len(self._pages):
            old = self._pages[self._current_index]
            self._layout.removeWidget(old)
            old.hide()
        self._current_index = index
        cur = self._pages[index]
        self._layout.addWidget(cur)
        cur.show()
        self.updateGeometry()


class SecretRow(QWidget):
    """Gizli (parola) değer satırı: noktalı giriş + Göster/Gizle + kısa açıklama. Kopyalama Qt tarafından zaten kapalıdır."""

    def __init__(self, lang, parent=None):
        super().__init__(parent)
        self.lang = lang
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.edit = QLineEdit()
        self.edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.edit.setPlaceholderText(t("secret_placeholder", lang))
        self.edit.setMinimumHeight(38)
        row.addWidget(self.edit, 1)
        self.toggle_btn = QPushButton(t("secret_show", lang))
        self.toggle_btn.setProperty('class', 'secondary')
        self.toggle_btn.setCheckable(True)
        self.toggle_btn.setMinimumHeight(38)
        self.toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_btn.toggled.connect(self._on_toggle)
        row.addWidget(self.toggle_btn)
        column.addLayout(row)
        column.addWidget(make_hint_label(t("secret_tip", lang)))

    def _on_toggle(self, shown):
        self.edit.setEchoMode(QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password)
        self.toggle_btn.setText(t("secret_hide" if shown else "secret_show", self.lang))

    def hide_value(self):
        self.toggle_btn.setChecked(False)

    def text(self) -> str:
        return self.edit.text()

    def setText(self, value: str):
        self.edit.setText(value)

    def clear(self):
        self.edit.clear()
        self.hide_value()


def _single_line(text: str) -> str:
    return text.replace("\r", "").replace("\n", "")


class HotkeyDialog(FramelessResizableDialog):
    """Kısayol penceresi (ortak `ChromeDialog` çerçevesi; kenarlardan boyutlandırılır)."""

    def __init__(self, parent=None, hotkey_data=None):
        super().__init__(parent)
        self.hotkey_data = hotkey_data
        self.is_edit = hotkey_data is not None
        self.lang = getattr(parent, "lang", None) or get_active_language()

        self.setWindowTitle(t("hotkey_edit_title", self.lang) if self.is_edit else t("hotkey_new_title", self.lang))
        self.setModal(True)
        self.setMinimumSize(480, 260)
        self.setMaximumHeight(900)
        self.resize(600, 420)

        self.setup_ui()

        if self.is_edit:
            self.load_data()

    def setup_ui(self):
        body_layout = QVBoxLayout(self.body_host)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setSpacing(12)
        layout.setContentsMargins(20, 16, 20, 8)
        
        form = QFormLayout()
        form.setSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
        
        self.shortcut_input = EnhancedKeySequenceEdit(lang=self.lang)
        self.shortcut_input.setFixedHeight(36)
        self.shortcut_input.setToolTip(t("hint_shortcut_key", self.lang))
        form.addRow(t("hotkey_label", self.lang), self.shortcut_input)
        
        tm = getattr(self.parent(), "theme_manager", None)
        p = tm.get_palette() if tm else {}
        self.action_type = QComboBox()
        self.action_type.setIconSize(QSize(16, 16))
        for kind in ("text", "command", "open_url", "open_file", "run_program", "shortcut"):
            self.action_type.addItem(glyph_icon(ACTION_GLYPHS[kind], p.get("text_secondary", "#a3a3a3"), 16),
                                     t(f"action_{kind}", self.lang))
        self.action_type.setFixedHeight(36)
        self.action_type.setToolTip(t("hint_action_type", self.lang))
        self.action_type.currentIndexChanged.connect(self.on_action_type_changed)
        form.addRow(t("action_type_label", self.lang), self.action_type)
        
        layout.addLayout(form)

        self.enabled_check = QCheckBox(t("enable_hotkey", self.lang))
        self.enabled_check.setChecked(True)
        layout.addWidget(self.enabled_check)

        params_header = QHBoxLayout()
        params_header.setSpacing(12)
        value_label = QLabel(t("params_label", self.lang))
        value_label.setObjectName("section_header")
        params_header.addWidget(value_label)
        params_header.addStretch()
        self.secret_check = QCheckBox(t("secret_label", self.lang))
        self.secret_check.setToolTip(t("secret_tip", self.lang))
        self.secret_check.toggled.connect(self.on_secret_toggle)
        params_header.addWidget(self.secret_check)
        self.rich_text_check = QCheckBox(t("rich_text_html", self.lang))
        self.rich_text_check.toggled.connect(self.on_rich_text_toggle)
        self.rich_text_check.setVisible(False)
        params_header.addWidget(self.rich_text_check)
        layout.addLayout(params_header)
        
        # Stack
        self.value_stack = CompactStackedWidget()
        
        # 1. Metin
        text_widget = QWidget()
        text_layout = QVBoxLayout(text_widget)
        text_layout.setContentsMargins(0, 0, 0, 0)
        self.text_input = QTextEdit()
        self.text_input.setPlaceholderText(t("text_placeholder", self.lang))
        self.text_input.setMinimumHeight(120)
        self.text_input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        # Border'ın görünmesi için frame shape ayarla
        self.text_input.setFrameShape(QFrame.Shape.Box)
        self.text_input.setFrameShadow(QFrame.Shadow.Plain)
        # Border için document margin ayarla
        self.text_input.document().setDocumentMargin(8)
        text_layout.addWidget(self.text_input, 1)
        apply_html_editor_style(self.text_input, False)
        self.secret_row = SecretRow(self.lang)
        self.secret_row.setVisible(False)
        text_layout.addWidget(self.secret_row)
        self.value_stack.addWidget(text_widget)
        
        # 2. Sistem Komutu (2 Sütunlu Komut Matrisi)
        cmd_widget = QWidget()
        cmd_layout = QVBoxLayout(cmd_widget)
        cmd_layout.setContentsMargins(0, 0, 0, 0)
        cmd_layout.setSpacing(8)

        accent = p.get("accent_text", "#00ACC1")
        accent_soft = p.get("accent_soft", "#1d464b")
        surface2 = p.get("surface2", "#262626")
        surface_active = p.get("surface_active", "#303030")
        border = p.get("border", "#2e2e2e")
        text_color = p.get("text", "#f5f5f5")
        icon_color = p.get("text_secondary", "#a3a3a3")

        # Üst Arama ve Seçilen Komut Durum Çubuğu
        matrix_top_row = QHBoxLayout()
        matrix_top_row.setSpacing(10)

        self.matrix_search = QLineEdit()
        self.matrix_search.setPlaceholderText(t("search_command", self.lang))
        self.matrix_search.setClearButtonEnabled(True)
        self.matrix_search.setFixedHeight(34)
        self.matrix_search.textChanged.connect(self._on_matrix_filter_changed)
        matrix_top_row.addWidget(self.matrix_search, 1)

        self._matrix_status_label = QLabel()
        self._matrix_status_label.setStyleSheet(f"""
            QLabel {{
                background-color: {accent_soft};
                color: {accent};
                border: 1px solid {accent};
                border-radius: 6px;
                padding: 4px 10px;
                font-weight: 600;
                font-size: 8.5pt;
            }}
        """)
        matrix_top_row.addWidget(self._matrix_status_label)
        cmd_layout.addLayout(matrix_top_row)

        # 2 Sütunlu Komut Matrisi için Kaydırılabilir Alan
        matrix_scroll = QScrollArea()
        matrix_scroll.setWidgetResizable(True)
        matrix_scroll.setFrameShape(QFrame.Shape.NoFrame)
        matrix_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        matrix_scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        matrix_scroll.setMinimumHeight(190)
        matrix_scroll.sizeHint = lambda: QSize(320, 220)

        matrix_container = QWidget()
        matrix_container_layout = QVBoxLayout(matrix_container)
        matrix_container_layout.setContentsMargins(2, 2, 8, 4)
        matrix_container_layout.setSpacing(8)

        self._matrix_button_group = QButtonGroup(self)
        self._matrix_button_group.setExclusive(True)
        self._matrix_categories = []
        self._matrix_buttons = {}
        self._selected_system_command = ""

        # kategori başlığı (çevrilmiş metin) -> simge
        group_glyphs = {t(key, self.lang): glyph for key, glyph in GROUP_GLYPHS.items()}

        # Komutlar
        commands = [
            (t("cmd_grp_power", self.lang), ""),
            (t("cmd_shutdown", self.lang), "bilgisayari_kapat"),
            (t("cmd_restart", self.lang), "yeniden_basla"),
            (t("cmd_sleep", self.lang), "uyku_modu"),
            (t("cmd_hibernate", self.lang), "hazirda_beklet"),
            (t("cmd_lock", self.lang), "kilitle"),
            (t("cmd_logout", self.lang), "oturumu_kapat"),
            (t("cmd_turn_off_screen", self.lang), "ekrani_kapat"),
            (t("cmd_empty_recycle_bin", self.lang), "cop_kutusunu_bosalt"),

            (t("cmd_grp_screen", self.lang), ""),
            (t("cmd_screenshot", self.lang), "ekran_goruntusu"),
            (t("cmd_snipping_tool", self.lang), "ekran_alintisi"),
            (t("cmd_clipboard_history", self.lang), "pano_gecmisi"),
            (t("cmd_emoji_panel", self.lang), "emoji_paneli"),
            (t("cmd_magnifier", self.lang), "buyutec"),
            (t("cmd_on_screen_keyboard", self.lang), "ekran_klavyesi"),

            (t("cmd_grp_apps", self.lang), ""),
            (t("cmd_task_mgr", self.lang), "gorev_yoneticisi"),
            (t("cmd_run_dialog", self.lang), "calistir"),
            (t("cmd_cmd", self.lang), "komut_istemi"),
            (t("cmd_powershell", self.lang), "powershell"),
            (t("cmd_explorer", self.lang), "dosya_gezgini"),
            (t("cmd_notepad", self.lang), "not_defteri"),
            (t("cmd_calc", self.lang), "hesap_makinesi"),
            (t("cmd_paint", self.lang), "paint"),
            (t("cmd_settings", self.lang), "ayarlar"),
            (t("cmd_control_panel", self.lang), "denetim_masasi"),
            (t("cmd_device_manager", self.lang), "aygit_yoneticisi"),
            (t("cmd_volume_mixer", self.lang), "ses_karistirici"),
            (t("cmd_services", self.lang), "hizmetler"),

            (t("cmd_grp_media", self.lang), ""),
            (t("cmd_play_pause", self.lang), "oynat_duraklat"),
            (t("cmd_next_track", self.lang), "sonraki_sarki"),
            (t("cmd_prev_track", self.lang), "onceki_sarki"),
            (t("cmd_stop", self.lang), "durdur"),

            (t("cmd_grp_volume", self.lang), ""),
            (t("cmd_volume_up", self.lang), "ses_ac"),
            (t("cmd_volume_down", self.lang), "ses_kis"),
            (t("cmd_volume_mute", self.lang), "sesi_kapat"),
            (t("cmd_volume_max", self.lang), "ses_maksimum"),
            (t("cmd_volume_min", self.lang), "ses_minimum"),

            (t("cmd_grp_windows", self.lang), ""),
            (t("cmd_show_desktop", self.lang), "masaustunu_goster"),
            (t("cmd_minimize_all", self.lang), "tum_pencereleri_kucult"),
            (t("cmd_task_view", self.lang), "gorev_gorunumu"),
            (t("cmd_new_vdesktop", self.lang), "yeni_sanal_masaustu"),
            (t("cmd_next_vdesktop", self.lang), "sonraki_masaustu"),
            (t("cmd_prev_vdesktop", self.lang), "onceki_masaustu"),
            (t("cmd_close_vdesktop", self.lang), "sanal_masaustu_kapat"),
            (t("cmd_snap_left", self.lang), "sola_yasla"),
            (t("cmd_snap_right", self.lang), "saga_yasla"),
            (t("cmd_maximize_window", self.lang), "pencereyi_buyut"),
            (t("cmd_close_window", self.lang), "pencereyi_kapat"),
            (t("cmd_switch_window", self.lang), "pencere_degistir"),

            (t("cmd_grp_browsers", self.lang), ""),
            (t("cmd_chrome", self.lang), "chrome"),
            (t("cmd_firefox", self.lang), "firefox"),
            (t("cmd_edge", self.lang), "edge"),

            (t("cmd_grp_browser_nav", self.lang), ""),
            (t("cmd_back", self.lang), "geri"),
            (t("cmd_forward", self.lang), "ileri"),
            (t("cmd_refresh_page", self.lang), "sayfayi_yenile"),
            (t("cmd_new_tab", self.lang), "yeni_sekme"),
            (t("cmd_close_tab", self.lang), "sekmeyi_kapat"),
            (t("cmd_reopen_tab", self.lang), "kapatilan_sekmeyi_ac"),
            (t("cmd_incognito", self.lang), "gizli_pencere"),

            (t("cmd_grp_quick_access", self.lang), ""),
            (t("cmd_this_pc", self.lang), "bu_bilgisayar"),
            (t("cmd_downloads", self.lang), "indirilenler"),
            (t("cmd_documents", self.lang), "belgelerim"),
            (t("cmd_pictures", self.lang), "resimlerim"),
            (t("cmd_music", self.lang), "muziklerim"),
            (t("cmd_videos", self.lang), "videolarim"),
            (t("cmd_desktop_folder", self.lang), "masaustu"),
            (t("cmd_recycle_bin", self.lang), "geri_donusum_kutusu"),

            (t("cmd_grp_text", self.lang), ""),
            (t("cmd_copy", self.lang), "kopyala"),
            (t("cmd_cut", self.lang), "kes"),
            (t("cmd_paste", self.lang), "yapistir"),
            (t("cmd_select_all", self.lang), "tumunu_sec"),
            (t("cmd_undo", self.lang), "geri_al"),
            (t("cmd_redo", self.lang), "yeniden_yap"),
            (t("cmd_find", self.lang), "bul"),
            (t("cmd_save", self.lang), "kaydet"),
            (t("cmd_print", self.lang), "yazdir"),
        ]

        cur_header = None
        cur_grid_widget = None
        cur_grid = None
        cur_items = []
        item_in_cat_count = 0
        first_valid_val = None

        for display, value in commands:
            if not value:
                if cur_header is not None and cur_grid_widget is not None:
                    self._matrix_categories.append((cur_header, cur_grid_widget, cur_items))

                cur_header = QWidget()
                header_row = QHBoxLayout(cur_header)
                header_row.setContentsMargins(0, 8, 0, 2)
                header_row.setSpacing(6)
                header_icon = GlyphLabel(group_glyphs.get(display, "gear"), 14)
                header_icon.setStyleSheet(f"color: {accent};")
                header_row.addWidget(header_icon)
                header_text = QLabel(display)
                header_text.setStyleSheet(f"font-weight: 700; font-size: 8.5pt; color: {accent};")
                header_row.addWidget(header_text, 1)
                matrix_container_layout.addWidget(cur_header)

                cur_grid_widget = QWidget()
                cur_grid = QGridLayout(cur_grid_widget)
                cur_grid.setContentsMargins(0, 0, 0, 0)
                cur_grid.setSpacing(6)
                cur_grid.setColumnStretch(0, 1)
                cur_grid.setColumnStretch(1, 1)
                cur_grid.setColumnStretch(2, 1)
                matrix_container_layout.addWidget(cur_grid_widget)

                cur_items = []
                item_in_cat_count = 0
            else:
                if first_valid_val is None:
                    first_valid_val = value

                row = item_in_cat_count // 3
                col = item_in_cat_count % 3
                item_in_cat_count += 1

                btn = QPushButton(display)
                btn.setIcon(glyph_icon(command_glyph(value), icon_color, 16, on_color=accent))
                btn.setIconSize(QSize(16, 16))
                btn.setCheckable(True)
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.setFixedHeight(34)
                btn.setToolTip(display)
                btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                btn.setStyleSheet(f"""
                    QPushButton {{
                        background-color: {surface2};
                        color: {text_color};
                        border: 1px solid {border};
                        border-radius: 7px;
                        padding: 4px 8px;
                        text-align: left;
                        font-size: 8.5pt;
                    }}
                    QPushButton:hover {{
                        background-color: {surface_active};
                        border-color: {accent};
                    }}
                    QPushButton:checked {{
                        background-color: {accent_soft};
                        color: {accent};
                        border: 1.5px solid {accent};
                        font-weight: 600;
                    }}
                """)
                self._matrix_button_group.addButton(btn)
                btn.clicked.connect(lambda _, v=value, d=display: self._on_matrix_btn_clicked(v, d))

                if cur_grid is not None:
                    cur_grid.addWidget(btn, row, col)
                cur_items.append((btn, display, value))
                self._matrix_buttons[value] = (btn, display)

        if cur_header is not None and cur_grid_widget is not None:
            self._matrix_categories.append((cur_header, cur_grid_widget, cur_items))

        matrix_container_layout.addStretch()
        matrix_scroll.setWidget(matrix_container)
        cmd_layout.addWidget(matrix_scroll, 1)
        cmd_layout.addWidget(make_hint_label(t("hint_system_cmd", self.lang)))

        if first_valid_val:
            self.set_matrix_selected(first_valid_val)

        self.value_stack.addWidget(cmd_widget)
        
        # 3. URL
        url_widget = QWidget()
        url_layout = QVBoxLayout(url_widget)
        url_layout.setContentsMargins(0, 0, 0, 0)
        url_layout.setSpacing(4)
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText(t("example_url", self.lang))
        self.url_input.setFixedHeight(36)
        # Stil temadan alınacak
        url_layout.addWidget(self.url_input)
        url_layout.addWidget(make_hint_label(t("hint_url", self.lang)))
        url_layout.addStretch()
        self.value_stack.addWidget(url_widget)
        
        # 4. Dosya
        file_widget = QWidget()
        file_layout = QVBoxLayout(file_widget)
        file_layout.setContentsMargins(0, 0, 0, 0)
        file_layout.setSpacing(4)
        file_row = QHBoxLayout()
        file_row.setSpacing(8)
        self.file_input = QLineEdit()
        self.file_input.setPlaceholderText(t("example_file", self.lang))
        self.file_input.setFixedHeight(36)
        # Stil temadan alınacak
        file_row.addWidget(self.file_input, 1)
        self.browse_btn = QPushButton(t("browse", self.lang))
        self.browse_btn.setFixedHeight(36)
        self.browse_btn.setProperty('class', 'primary')
        self.browse_btn.clicked.connect(self.browse_file)
        file_row.addWidget(self.browse_btn)
        file_layout.addLayout(file_row)
        file_layout.addWidget(make_hint_label(t("hint_file", self.lang)))
        file_layout.addStretch()
        self.value_stack.addWidget(file_widget)
        
        # 5. Program
        prog_widget = QWidget()
        prog_layout = QVBoxLayout(prog_widget)
        prog_layout.setContentsMargins(0, 0, 0, 0)
        prog_layout.setSpacing(4)
        self.program_input = QLineEdit()
        self.program_input.setPlaceholderText(t("example_program", self.lang))
        self.program_input.setFixedHeight(36)
        # Stil temadan alınacak
        prog_layout.addWidget(self.program_input)
        prog_layout.addWidget(make_hint_label(t("hint_program", self.lang)))
        prog_layout.addStretch()
        self.value_stack.addWidget(prog_widget)
        
        # 6. Kısayol - HAZIR WIDGET
        short_widget = QWidget()
        short_layout = QVBoxLayout(short_widget)
        short_layout.setContentsMargins(0, 0, 0, 0)
        short_layout.setSpacing(4)
        self.shortcut_value = EnhancedKeySequenceEdit(lang=self.lang)
        self.shortcut_value.setFixedHeight(36)
        # Stil temadan alınacak
        short_layout.addWidget(self.shortcut_value)
        short_layout.addWidget(make_hint_label(t("hint_key_sequence", self.lang)))
        short_layout.addStretch()
        self.value_stack.addWidget(short_widget)
        
        layout.addWidget(self.value_stack, 1)

        body_layout.addWidget(content, 1)

        footer = QWidget()
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(20, 8, 20, 16)
        footer_layout.setSpacing(0)
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(10)
        btn_layout.addStretch()
        
        cancel_btn = QPushButton(t("cancel", self.lang))
        cancel_btn.setProperty('class', 'secondary')
        cancel_btn.setMinimumSize(90, 36)
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(cancel_btn)
        
        save_btn = QPushButton(t("save", self.lang))
        save_btn.setProperty('class', 'primary')
        save_btn.setMinimumSize(110, 36)
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self.accept)
        btn_layout.addWidget(save_btn)
        footer_layout.addLayout(btn_layout)
        body_layout.addWidget(footer)
        
        self._setup_save_keys(save_btn, btn_layout)
        
        self.on_action_type_changed(0)
    
    def on_secret_toggle(self, checked):
        """Gizli (parola) kipi: değer noktalı tek satıra taşınır; kapatılınca düz metin kutusuna döner."""
        if checked:
            self.rich_text_check.setChecked(False)
            self.secret_row.setText(_single_line(self.text_input.toPlainText()))
            self.text_input.clear()
        else:
            self.text_input.setPlainText(self.secret_row.text())
            self.secret_row.clear()
        self.text_input.setVisible(not checked)
        self.secret_row.setVisible(checked)
        self.rich_text_check.setEnabled(not checked)

    def on_rich_text_toggle(self, checked):
        """Rich text aktif/pasif"""
        apply_html_editor_style(self.text_input, checked)
        if checked:
            self.text_input.setPlaceholderText(t("placeholder_rich_text", self.lang))
        else:
            self.text_input.setPlaceholderText(t("text_placeholder", self.lang))
    
    def on_action_type_changed(self, index):
        self.value_stack.setCurrentIndex(index)
        self.rich_text_check.setVisible(index == 0)
        self.secret_check.setVisible(index == 0)
        if hasattr(self, "browse_btn"):
            self.browse_btn.setEnabled(index == 3)
        self.updateGeometry()
        # Her zaman minimumSizeHint'i alt limit olarak kullan - Qt geometriyi reddetmesin
        min_h = self.minimumSizeHint().height()
        if index == 1:
            # Sistem Komutu: 3 sütunlu matris için geniş ve uzun ferah görünüm
            self.resize(780, max(min_h, 680))
        elif index == 0:
            # Metin: metin alanı için dengeli boyut
            self.resize(620, max(min_h, 450))
        else:
            # URL, Dosya, Program, Kısayol: kompakt tek satırlık görünüm
            self.resize(580, max(min_h, 380))

    def _on_matrix_filter_changed(self, text: str):
        q = text.strip().lower()
        for cat_hdr, cat_grid_w, items in self._matrix_categories:
            cat_any = False
            for btn, name, val in items:
                match = (not q) or (q in name.lower()) or (q in val.lower())
                btn.setVisible(match)
                if match:
                    cat_any = True
            cat_hdr.setVisible(cat_any)
            cat_grid_w.setVisible(cat_any)

    def _on_matrix_btn_clicked(self, value: str, display: str):
        self._selected_system_command = value
        self._matrix_status_label.setText(f"✓ {display}")

    def set_matrix_selected(self, value: str):
        self._selected_system_command = value
        if value in self._matrix_buttons:
            btn, display = self._matrix_buttons[value]
            btn.setChecked(True)
            self._matrix_status_label.setText(f"✓ {display}")
    
    def browse_file(self):
        if self.action_type.currentIndex() != 3:
            return
        file_path, _ = QFileDialog.getOpenFileName(
            self, t("select_file", self.lang), os.path.expanduser("~"), t("all_files", self.lang)
        )
        if file_path:
            self.file_input.setText(file_path)
    
    def load_data(self):
        # Kısayol yükleme
        shortcut_str = self.hotkey_data.get('shortcut', '')
        self.shortcut_input.set_shortcut(shortcut_str)
        
        type_map = {
            'text': 0, 'command': 1, 'open_url': 2,
            'open_file': 3, 'run_program': 4, 'shortcut': 5
        }
        
        action_type = self.hotkey_data['action_type']
        idx = type_map.get(action_type, 0)
        self.action_type.setCurrentIndex(idx)
        
        value = self.hotkey_data['action_value']
        is_rich = self.hotkey_data.get('is_rich', False)
        
        if action_type == 'text':
            if self.hotkey_data.get('is_secret') is True and not is_rich:
                self.secret_check.setChecked(True)
                self.secret_row.setText(value)
            elif is_rich:
                self.text_input.setHtml(value)
                self.rich_text_check.setChecked(True)
            else:
                self.text_input.setPlainText(value)
        elif action_type == 'command':
            self.set_matrix_selected(value)
        elif action_type == 'open_url':
            self.url_input.setText(value)
        elif action_type == 'open_file':
            self.file_input.setText(value)
        elif action_type == 'run_program':
            self.program_input.setText(value)
        elif action_type == 'shortcut':
            self.shortcut_value.set_shortcut(value)
        
        self.enabled_check.setChecked(self.hotkey_data.get('enabled', True))
    
    def accept(self):
        if not self.shortcut_input.get_shortcut():
            MessageBox.warning(self, t("error", self.lang), t("shortcut_required", self.lang))
            return
        super().accept()

    def get_data(self):
        type_map = ['text', 'command', 'open_url', 'open_file', 'run_program', 'shortcut']
        action_type = type_map[self.action_type.currentIndex()]
        
        idx = self.value_stack.currentIndex()
        is_rich = False
        
        is_secret = False
        if idx == 0 and self.secret_check.isChecked():
            is_secret = True
            value = self.secret_row.text()
        elif idx == 0:
            is_rich = self.rich_text_check.isChecked()
            if is_rich:
                value = self.text_input.toHtml().strip()
            else:
                value = self.text_input.toPlainText().strip()
        elif idx == 1:
            value = self._selected_system_command
        elif idx == 2:
            value = self.url_input.text().strip()
        elif idx == 3:
            value = self.file_input.text().strip()
        elif idx == 4:
            value = self.program_input.text().strip()
        else:
            value = self.shortcut_value.get_shortcut()
        
        shortcut_str = self.shortcut_input.get_shortcut()
        
        data = {
            'shortcut': shortcut_str,
            'action_type': action_type,
            'action_value': value,
            'enabled': self.enabled_check.isChecked(),
            'is_rich': is_rich
        }
        if is_secret:
            data['is_secret'] = True
        return data


class ExpansionDialog(FramelessResizableDialog):
    """Metin genişletme penceresi (ortak `ChromeDialog` çerçevesi; kenarlardan boyutlandırılır)."""

    def __init__(self, parent=None, expansion_data=None):
        super().__init__(parent)
        self.expansion_data = expansion_data
        self.is_edit = expansion_data is not None
        self.lang = getattr(parent, "lang", None) or get_active_language()

        self.setWindowTitle(t("expansion_edit_title", self.lang) if self.is_edit else t("expansion_new_title", self.lang))
        self.setModal(True)
        self.setMinimumSize(640, 400)
        self.resize(840, 600)

        self.setup_ui()

        if self.is_edit:
            self.load_data()

    def setup_ui(self):
        body_layout = QVBoxLayout(self.body_host)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setSpacing(12)
        layout.setContentsMargins(20, 16, 20, 8)
        
        form = QFormLayout()
        form.setSpacing(12)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        
        self.trigger_input = QLineEdit()
        self.trigger_input.setPlaceholderText(t("trigger_example", self.lang))
        self.trigger_input.setMinimumHeight(38)
        trigger_wrap = wrap_field_with_hint(
            self.trigger_input,
            t("hint_trigger", self.lang),
        )
        self.trigger_hint = trigger_wrap.findChildren(QLabel)[-1]
        form.addRow(t("trigger_label", self.lang), trigger_wrap)
        
        layout.addLayout(form)

        self.enabled_check = QCheckBox(t("enable_expansion", self.lang))
        self.enabled_check.setChecked(True)
        layout.addWidget(self.enabled_check)

        # Seçenekler: yazılışa göre büyük harf (yeni genişletmelerde açık) ve Boşluk beklemeden genişleme
        options_row = QHBoxLayout()
        options_row.setSpacing(18)
        self.case_check = QCheckBox(t("exp_case_adapt", self.lang))
        self.case_check.setChecked(True)
        options_row.addWidget(self.case_check)
        self.immediate_check = QCheckBox(t("exp_immediate", self.lang))
        self.immediate_check.setToolTip(t("exp_immediate_tip", self.lang))
        self.immediate_check.toggled.connect(self._sync_trigger_hint)
        options_row.addWidget(self.immediate_check)
        options_row.addStretch()
        layout.addLayout(options_row)
        self.trigger_input.textChanged.connect(self._sync_options)
        
        rep_header_layout = QHBoxLayout()
        rep_header_layout.setSpacing(12)
        rep_label = QLabel(t("expanded_label", self.lang))
        rep_label.setObjectName("section_header")
        rep_header_layout.addWidget(rep_label)
        rep_header_layout.addStretch()

        self.secret_check = QCheckBox(t("secret_label", self.lang))
        self.secret_check.setToolTip(t("secret_tip", self.lang))
        self.secret_check.toggled.connect(self.on_secret_toggle)
        rep_header_layout.addWidget(self.secret_check)

        self.rich_text_exp_check = QCheckBox(t("rich_text_html", self.lang))
        self.rich_text_exp_check.toggled.connect(self.on_rich_exp_toggle)
        rep_header_layout.addWidget(self.rich_text_exp_check)

        paste_plain_btn = self.paste_plain_btn = QPushButton(t("paste_plain", self.lang))
        paste_plain_btn.setProperty('class', 'secondary')
        paste_plain_btn.setToolTip(t("tip_paste_plain", self.lang))
        paste_plain_btn.setMaximumHeight(30)
        paste_plain_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        paste_plain_btn.clicked.connect(self.paste_plain_text)
        rep_header_layout.addWidget(paste_plain_btn)
        
        layout.addLayout(rep_header_layout)
        
        self.replacement_text = QTextEdit()
        self.replacement_text.setPlaceholderText(t("expansion_placeholder", self.lang))
        self.replacement_text.setMinimumHeight(160)
        self.replacement_text.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.replacement_text.document().setDocumentMargin(8)
        
        paste_plain_action = QAction(f"{t('paste_plain', self.lang)} (Ctrl+Shift+V)", self.replacement_text)
        paste_plain_action.setShortcut(QKeySequence("Ctrl+Shift+V"))
        paste_plain_action.triggered.connect(self.paste_plain_text)
        self.replacement_text.addAction(paste_plain_action)
        
        self.replacement_text.setToolTip(t("tip_expansion_text", self.lang))
        layout.addWidget(self.replacement_text, 1)
        apply_html_editor_style(self.replacement_text, False)
        self.secret_row = SecretRow(self.lang)
        self.secret_row.setVisible(False)
        layout.addWidget(self.secret_row)

        # Değişkenler: menüden eklenir; metinde varsa altta şimdiki değerleriyle önizlenir
        vars_row = QHBoxLayout()
        vars_row.setSpacing(12)
        self.vars_btn = QPushButton(t("var_insert", self.lang))
        self.vars_btn.setProperty('class', 'secondary')
        self.vars_btn.setToolTip(t("var_insert_tip", self.lang))
        self.vars_btn.setMaximumHeight(30)
        self.vars_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.vars_menu = QMenu(self.vars_btn)
        self.vars_menu.aboutToShow.connect(self._fill_vars_menu)
        self.vars_btn.setMenu(self.vars_menu)
        vars_row.addWidget(self.vars_btn)
        # Metinde değişken varsa: doldurulsun mu? (eski kayıtlardaki süslü parantezli metin olduğu gibi kalabilsin)
        self.vars_check = QCheckBox(t("exp_fill_vars", self.lang))
        self.vars_check.setToolTip(t("exp_fill_vars_tip", self.lang))
        self.vars_check.setChecked(True)
        self.vars_check.toggled.connect(self._update_preview)
        vars_row.addWidget(self.vars_check)
        self.preview_label = QLabel()
        self.preview_label.setObjectName("row_desc")
        self.preview_label.setTextFormat(Qt.TextFormat.PlainText)
        self.preview_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        vars_row.addWidget(self.preview_label, 1)
        layout.addLayout(vars_row)
        self.replacement_text.textChanged.connect(self._update_preview)
        self._update_preview()
        self._sync_options()

        body_layout.addWidget(content, 1)

        footer = QWidget()
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(20, 8, 20, 16)
        footer_layout.setSpacing(0)
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(10)
        btn_layout.addStretch()
        
        cancel_btn = QPushButton(t("cancel", self.lang))
        cancel_btn.setProperty('class', 'secondary')
        cancel_btn.setMinimumSize(90, 36)
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(cancel_btn)
        
        save_btn = QPushButton(t("save", self.lang))
        save_btn.setProperty('class', 'primary')
        save_btn.setMinimumSize(110, 36)
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self.accept)
        btn_layout.addWidget(save_btn)
        footer_layout.addLayout(btn_layout)
        body_layout.addWidget(footer)
        
        self._setup_save_keys(save_btn, btn_layout)
    
    def paste_plain_text(self):
        """Biçimsiz yapıştırma - HTML/biçim kodları olmadan"""
        clipboard = QApplication.clipboard()
        
        # Önce düz metin formatını kontrol et
        mime_data = clipboard.mimeData()
        
        # Düz metin varsa onu kullan
        if mime_data.hasText():
            text = mime_data.text()
        else:
            # HTML varsa düz metne çevir
            if mime_data.hasHtml():
                from PyQt6.QtGui import QTextDocument
                doc = QTextDocument()
                doc.setHtml(mime_data.html())
                text = doc.toPlainText()
            else:
                # Son çare olarak clipboard.text() kullan
                text = clipboard.text()
        
        if text:
            # Mevcut seçimi değiştir veya cursor pozisyonuna ekle
            cursor = self.replacement_text.textCursor()
            if cursor.hasSelection():
                cursor.removeSelectedText()
            # Düz metin olarak ekle (biçim olmadan)
            cursor.insertText(text)
            self.replacement_text.setTextCursor(cursor)
    
    def on_secret_toggle(self, checked):
        """Gizli (parola) kipi: değer noktalı tek satıra taşınır; kapatılınca düz metin kutusuna döner."""
        if checked:
            self.rich_text_exp_check.setChecked(False)
            self.secret_row.setText(_single_line(self.replacement_text.toPlainText()))
            self.replacement_text.clear()
        else:
            self.replacement_text.setPlainText(self.secret_row.text())
            self.secret_row.clear()
        self.replacement_text.setVisible(not checked)
        self.secret_row.setVisible(checked)
        self.rich_text_exp_check.setEnabled(not checked)
        self.paste_plain_btn.setEnabled(not checked)
        self._sync_options()
        self._update_preview()

    # ---------------------------------------------------------------- seçenekler ve değişkenler
    def _case_available(self) -> bool:
        """Harf uyumu yalnızca düz metinde (gizli değil) ve küçük harfli kısaltmada çalışır (boşken izin verilir)."""
        if self.secret_check.isChecked() or self.rich_text_exp_check.isChecked():
            return False
        trigger = self.trigger_input.text().strip()
        return not trigger or snippets.is_case_adaptable(trigger)

    def _sync_trigger_hint(self, *_):
        self.trigger_hint.setText(t("hint_trigger_immediate" if self.immediate_check.isChecked() else "hint_trigger",
                                    self.lang))

    def _sync_options(self, *_):
        available = self._case_available()
        self.case_check.setEnabled(available)
        self.case_check.setToolTip(t("exp_case_adapt_tip" if available else "exp_case_adapt_off_tip", self.lang))
        self.vars_btn.setEnabled(not self.secret_check.isChecked())

    def _variable_choices(self):
        """Menüdeki değişkenler: (ad, eklenecek metin, seçilecek kısım). Türkçe arayüzde Türkçe adlar."""
        tr = self.lang == "tr"
        now = datetime.datetime.now()
        lang = "tr" if tr else "en"

        def sample(token):
            return snippets.render(token, now=now)
        date, long_date = ("{{tarih}}", "{{tarih:d MMMM yyyy dddd}}") if tr else ("{{date}}", "{{date:MMMM d, yyyy}}")
        tomorrow, clock = ("{{tarih+1}}", "{{saat}}") if tr else ("{{date+1}}", "{{time}}")
        clip, cursor = ("{{pano}}", "{{imleç}}") if tr else ("{{clipboard}}", "{{cursor}}")
        field_label = t("var_field_default_label", self.lang)
        field = ("{{alan:%s}}" if tr else "{{field:%s}}") % field_label
        choice_label, _sep, choice_values = t("var_choice_default", self.lang).partition("=")
        choice = ("{{alan:%s=%s}}" if tr else "{{field:%s=%s}}") % (choice_label, choice_values)
        return [
            (f"{t('var_date', lang)}  ·  {sample(date)}", date, ""),
            (f"{t('var_date_long', lang)}  ·  {sample(long_date)}", long_date, ""),
            (f"{t('var_tomorrow', lang)}  ·  {sample(tomorrow)}", tomorrow, ""),
            (f"{t('var_time', lang)}  ·  {sample(clock)}", clock, ""),
            None,
            (t("var_clipboard", lang), clip, ""),
            (t("var_cursor", lang), cursor, ""),
            None,
            (t("var_field", lang), field, field_label),
            (t("var_choice", lang), choice, choice_label),
        ]

    def _fill_vars_menu(self):
        self.vars_menu.clear()
        for choice in self._variable_choices():
            if choice is None:
                self.vars_menu.addSeparator()
                continue
            label, token, select = choice
            action = self.vars_menu.addAction(label)
            action.triggered.connect(lambda _=False, tok=token, sel=select: self.insert_variable(tok, sel))

    def insert_variable(self, token: str, select: str = ""):
        """Değişkeni imlecin yerine ekler; alan adı gibi değiştirilmesi beklenen kısım seçili kalır."""
        editor = self.replacement_text
        cursor = editor.textCursor()
        cursor.insertText(token)
        self.vars_check.setChecked(True)      # menüden eklenen değişken doldurulmak içindir
        if select:
            start = cursor.position() - len(token) + token.index(select)
            cursor.setPosition(start)
            cursor.setPosition(start + len(select), QTextCursor.MoveMode.KeepAnchor)
        editor.setTextCursor(cursor)
        editor.setFocus()

    def _update_preview(self, *_):
        text = "" if self.secret_check.isChecked() else self.replacement_text.toPlainText()
        has_tokens = snippets.has_placeholders(text)
        self.vars_check.setVisible(has_tokens)
        dynamic = has_tokens and self.vars_check.isChecked()
        self.preview_label.setVisible(dynamic)
        if dynamic:
            shown = " ".join(snippets.preview(text, self.lang).split())   # tek satır
            self.preview_label.setText(t("var_preview", self.lang).format(shown))
            self.preview_label.setToolTip(snippets.preview(text, self.lang))

    def on_rich_exp_toggle(self, checked):
        """Rich text toggle"""
        self._sync_options()
        apply_html_editor_style(self.replacement_text, checked)
        if checked:
            self.replacement_text.setPlaceholderText(t("placeholder_rich_text", self.lang))
        else:
            self.replacement_text.setPlaceholderText(t("expansion_placeholder", self.lang))
    
    def load_data(self):
        self.trigger_input.setText(self.expansion_data['trigger'])
        
        is_rich = self.expansion_data.get('is_rich', False)
        if self.expansion_data.get('is_secret') is True and not is_rich:
            self.secret_check.setChecked(True)
            self.secret_row.setText(self.expansion_data['replacement'])
        elif is_rich:
            self.replacement_text.setHtml(self.expansion_data['replacement'])
            self.rich_text_exp_check.setChecked(True)
        else:
            self.replacement_text.setPlainText(self.expansion_data['replacement'])
        
        self.enabled_check.setChecked(self.expansion_data.get('enabled', True))
        # eski kayıtlarda seçenek yok: düzenlerken de kapalı gelir (davranış değişmez)
        self.case_check.setChecked(self.expansion_data.get(CASE_KEY) == CASE_ADAPT)
        self.immediate_check.setChecked(self.expansion_data.get('immediate') is True)
        # Değişken bayrağı yalnızca metinde değişken varken anlamlıdır: o zaman kayıttaki değer (eski kayıtta yok =
        # süslü parantezler olduğu gibi yazılır); yoksa yeni kayıttaki gibi açık (sonradan eklenen değişken dolsun)
        if snippets.has_placeholders(str(self.expansion_data.get('replacement') or '')):
            self.vars_check.setChecked(self.expansion_data.get('dynamic') is True)
        self._sync_options()
        self._update_preview()
    
    def get_data(self):
        is_secret = self.secret_check.isChecked()
        is_rich = False if is_secret else self.rich_text_exp_check.isChecked()
        if is_secret:
            replacement = self.secret_row.text()
        elif is_rich:
            replacement = self.replacement_text.toHtml().strip()
        else:
            replacement = self.replacement_text.toPlainText().strip()
        
        data = {
            'trigger': self.trigger_input.text().strip(),
            'replacement': replacement,
            'enabled': self.enabled_check.isChecked(),
            'is_rich': is_rich
        }
        if is_secret:
            data['is_secret'] = True
        # seçenekler yalnızca geçerli ve açıksa yazılır (eski sürümler bu alanları yok sayar)
        data.update(option_fields({
            **data,
            CASE_KEY: CASE_ADAPT if self.case_check.isChecked() and self._case_available() else None,
            'immediate': self.immediate_check.isChecked(),
            'dynamic': self.vars_check.isChecked() and snippets.has_placeholders(replacement),
        }))
        return data


class MainWindow(QMainWindow):
    """Ana pencere - Menü bar ile"""

    update_requested = pyqtSignal()
    
    def __init__(self, settings_manager, theme_manager, hotkey_manager, notification_manager, update_checker=None):
        super().__init__()
        
        self.settings_manager = settings_manager
        self.theme_manager = theme_manager
        self.hotkey_manager = hotkey_manager
        self.notification_manager = notification_manager
        self.update_checker = update_checker
        self.lang = get_active_language(self.settings_manager.load_settings())
        install_qt_translations(self.lang)
        if self.notification_manager:
            self.notification_manager.set_language(self.lang)
        if self.hotkey_manager:
            self.hotkey_manager.set_language(self.lang)
        
        self.hotkey_manager.action_executed.connect(self.on_action_executed)
        self.theme_manager.theme_changed.connect(self.on_theme_changed)
        
        self.setWindowTitle(f"{t('app_title', self.lang)} - {t('window_subtitle', self.lang)}")
        self.setMinimumSize(720, 460)  # toolbar + tabs need 667 px (Turkish) / 704 px (English); 600 let the content get cut off
        QTimer.singleShot(0, self._fit_min_width)  # asıl asgari genişlik başlık menüsünün gerçek ölçüsünden hesaplanır
        self.resize(840, 520)
        
        # Custom title bar için frameless window (kenarlardan boyutlandırılabilir)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Window
            | Qt.WindowType.WindowMinMaxButtonsHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        
        # İkon ayarla
        icon = self.get_app_icon()
        if icon:
            self.setWindowIcon(icon)
        
        self.setup_ui()
        self.setMouseTracking(True)
        self.setup_menu_bar()
        self.load_data()
        self._enable_mouse_tracking(self)
        self.animate_entry()
        try:  # follow Windows light/dark while the app is open (only matters when the theme is "system")
            QApplication.styleHints().colorSchemeChanged.connect(self._on_system_scheme_changed)
        except (AttributeError, TypeError):
            pass
        
        # Sürükle-bırak / kenar boyutlandırma
        self.dragging = False
        self.drag_position = None
        self._resize_edge = None
        self._resize_start = None
        self._resize_geom = None
        self._override_shape = None
        self._drag_press_global = None
        self._system_move_started = False
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

        # Boyut / konum / büyütülmüş durum bir önceki açılıştan; uygulama kısayolları (kılavuzdakiler)
        self._was_shown = False
        self._geometry_saved = None
        self._restore_window_geometry()
        # Ekran düzeni / ölçek değişince (ekran ekle-çıkar, "Ekranları genişlet" geri alındı, RDP) yeni ekrana oturur
        self.screen_refitter = ScreenRefitter(self, after_refit=self._after_screen_refit)
        self._install_window_shortcuts()
        
    def _on_system_scheme_changed(self, *_):
        settings = self.settings_manager.load_settings()
        if settings.get('theme', 'system') == 'system':
            actual = 'dark' if is_windows_dark_mode() else 'light'
            self.theme_manager.set_theme(actual, settings.get('accent', DEFAULT_ACCENT))

    def get_app_icon(self):
        """Uygulama ikonunu al - EXE uyumlu"""
        try:
            # PyInstaller için
            base_path = sys._MEIPASS
        except AttributeError:
            base_path = os.path.abspath(".")
        
        icon_path = os.path.join(base_path, 'assets', 'icons', 'keyboard.png')

        if os.path.exists(icon_path):
            return QIcon(icon_path)
        
        # Icon bulunamazsa sistem ikonu kullan
        from PyQt6.QtWidgets import QApplication, QStyle
        style = QApplication.style()
        if style:
            return style.standardIcon(QStyle.StandardPixmap.SP_ComputerIcon)
        
        return None
    
    def setup_menu_bar(self):
        """Menü çubuğu oluştur - title bar'a entegre (Uygulama, Tema, Dil, Renk, Ayarlar)"""
        if not hasattr(self, 'menu_bar_widget'):
            return
        
        menubar_layout = self.menu_bar_widget.layout()
        menubar_layout.setSpacing(4)
        
        # 1. Uygulama menüsü (Yeni kısayol / Yeni genişletme / Çıkış): dosya işlemi yok, bu yüzden "Dosya" değil uygulamanın adı
        self.file_menu_btn = QPushButton(t("menu_app", self.lang))
        self.file_menu_btn.setIcon(create_keyboard_icon())
        self.file_menu_btn.setIconSize(QSize(16, 16))
        self.file_menu_btn.setObjectName("title_menu_btn")
        self.file_menu = QMenu()
        self.create_file_menu(self.file_menu)
        self.file_menu_btn.setMenu(self.file_menu)
        settle_hover_after_menu(self.file_menu_btn, self.file_menu)
        menubar_layout.addWidget(self.file_menu_btn)
        
        # 2. Tema Menüsü (Doğrudan Sistem, Koyu, Açık)
        self.theme_menu_btn = QPushButton(t("theme", self.lang))
        self.theme_menu_btn.setIcon(create_theme_system_icon())
        self.theme_menu_btn.setIconSize(QSize(16, 16))
        self.theme_menu_btn.setObjectName("title_menu_btn")
        self.theme_menu = QMenu()
        self.create_theme_menu(self.theme_menu)
        self.theme_menu_btn.setMenu(self.theme_menu)
        settle_hover_after_menu(self.theme_menu_btn, self.theme_menu)
        menubar_layout.addWidget(self.theme_menu_btn)

        # 3. Dil Menüsü (Doğrudan bayraklarla)
        self.lang_menu_btn = QPushButton(t("language", self.lang))
        self.lang_menu_btn.setIcon(create_globe_icon())
        self.lang_menu_btn.setIconSize(QSize(16, 16))
        self.lang_menu_btn.setObjectName("title_menu_btn")
        self.lang_menu = QMenu()
        self.create_language_menu(self.lang_menu)
        self.lang_menu_btn.setMenu(self.lang_menu)
        settle_hover_after_menu(self.lang_menu_btn, self.lang_menu)
        menubar_layout.addWidget(self.lang_menu_btn)

        # 4. Renk Menüsü (Doğrudan 10 vurgu rengiyle)
        self.color_menu_btn = QPushButton(t("accent_color", self.lang))
        current_accent = self.settings_manager.load_settings().get('accent', DEFAULT_ACCENT)
        spec = ACCENTS.get(current_accent, ACCENTS[DEFAULT_ACCENT])
        self.color_menu_btn.setIcon(create_accent_swatch_icon(spec["accent"]))
        self.color_menu_btn.setIconSize(QSize(16, 16))
        self.color_menu_btn.setObjectName("title_menu_btn")
        self.color_menu = QMenu()
        self.create_accent_menu(self.color_menu)
        self.color_menu_btn.setMenu(self.color_menu)
        settle_hover_after_menu(self.color_menu_btn, self.color_menu)
        menubar_layout.addWidget(self.color_menu_btn)

        # 5. Ayarlar Menüsü (En sağda)
        self.settings_menu_btn = QPushButton(t("settings", self.lang))
        self.settings_menu_btn.setIcon(create_settings_gear_icon())
        self.settings_menu_btn.setIconSize(QSize(16, 16))
        self.settings_menu_btn.setObjectName("title_menu_btn")
        self.settings_menu = QMenu()
        self.create_settings_help_menu(self.settings_menu)
        self.settings_menu_btn.setMenu(self.settings_menu)
        settle_hover_after_menu(self.settings_menu_btn, self.settings_menu)
        menubar_layout.addWidget(self.settings_menu_btn)
    
    def create_file_menu(self, menu):
        """Uygulama menüsü (ilk menü): yeni kısayol, yeni genişletme, çıkış"""
        # Renkli menü simgeleri (Lumina ⋯ menüsüyle aynı anlam/renk); başlık düğmeleri tek renk kalır
        self.new_hotkey_action = QAction(menu_icon("add"), t("new_hotkey", self.lang), self)
        self.new_hotkey_action.setShortcut("Ctrl+N")
        self.new_hotkey_action.triggered.connect(self.add_hotkey)
        menu.addAction(self.new_hotkey_action)
        self.addAction(self.new_hotkey_action)
        
        self.new_expansion_action = QAction(menu_icon("rename"), t("new_expansion", self.lang), self)
        self.new_expansion_action.setShortcut("Ctrl+Shift+N")
        self.new_expansion_action.triggered.connect(self.add_expansion)
        menu.addAction(self.new_expansion_action)
        self.addAction(self.new_expansion_action)
        
        menu.addSeparator()
        
        self.exit_action = QAction(menu_icon("exit"), t("exit", self.lang), self)
        # Alt+F4 pencereyi kapatır (tepsiye gizler); uygulamayı tamamen kapatmak yalnızca Ctrl+Q / Çıkış / tepsi menüsü.
        self.exit_action.setShortcut(QKeySequence("Ctrl+Q"))
        self.exit_action.triggered.connect(self.close_app)
        menu.addAction(self.exit_action)
        self.addAction(self.exit_action)

    def create_theme_menu(self, menu):
        """Tema menüsü - doğrudan seçenekler"""
        self.theme_group = QActionGroup(self)
        self.theme_group.setExclusive(True)
        
        self.theme_system_act = QAction(create_theme_system_icon(), t("theme_system", self.lang), self)
        self.theme_system_act.setCheckable(True)
        self.theme_system_act.triggered.connect(lambda: self.apply_theme('system'))
        self.theme_group.addAction(self.theme_system_act)
        menu.addAction(self.theme_system_act)
        
        self.theme_dark_act = QAction(create_theme_dark_icon(), t("theme_dark", self.lang), self)
        self.theme_dark_act.setCheckable(True)
        self.theme_dark_act.triggered.connect(lambda: self.apply_theme('dark'))
        self.theme_group.addAction(self.theme_dark_act)
        menu.addAction(self.theme_dark_act)
        
        self.theme_light_act = QAction(create_theme_light_icon(), t("theme_light", self.lang), self)
        self.theme_light_act.setCheckable(True)
        self.theme_light_act.triggered.connect(lambda: self.apply_theme('light'))
        self.theme_group.addAction(self.theme_light_act)
        menu.addAction(self.theme_light_act)
        self._sync_theme_menu()

    def create_language_menu(self, menu):
        """Dil menüsü"""
        self.lang_group = QActionGroup(self)
        self.lang_group.setExclusive(True)
        self._lang_actions = {}
        for code, label in language_choices(include_auto=True, lang=self.lang):
            act = QAction(create_language_icon(code), label, self)
            act.setCheckable(True)
            act.triggered.connect(lambda checked=False, c=code: self.apply_language(c))
            self.lang_group.addAction(act)
            menu.addAction(act)
            self._lang_actions[code] = act
        self._sync_language_menu()

    def create_accent_menu(self, menu):
        """Vurgu rengi menüsü"""
        self.accent_group = QActionGroup(self)
        self.accent_group.setExclusive(True)
        self._accent_actions = {}
        current_accent = self.settings_manager.load_settings().get('accent', DEFAULT_ACCENT)
        for key in ORDERED_ACCENT_KEYS:
            spec = ACCENTS[key]
            is_cur = (key == current_accent)
            swatch_icon = create_accent_swatch_icon(spec["accent"])
            label = spec.get("label_tr" if self.lang == "tr" else "label_en", spec.get("label", key))
            act = QAction(swatch_icon, label, self)
            act.setCheckable(True)
            act.setChecked(is_cur)
            act.triggered.connect(lambda checked, k=key: self.apply_accent(k) if checked else None)
            self.accent_group.addAction(act)
            menu.addAction(act)
            self._accent_actions[key] = act
    
    def create_settings_help_menu(self, menu):
        """Ayarlar ve Yardım menüsü"""
        self.settings_action = QAction(menu_icon("settings"), t("settings", self.lang), self)
        self.settings_action.setShortcut("Ctrl+,")
        self.settings_action.triggered.connect(self.show_settings)
        menu.addAction(self.settings_action)
        self.addAction(self.settings_action)
        
        menu.addSeparator()
        
        # Yardım bölümü
        self.help_action = QAction(menu_icon("guide"), t("user_guide", self.lang), self)
        self.help_action.setShortcut("F1")
        self.help_action.triggered.connect(self.show_help)
        menu.addAction(self.help_action)
        self.addAction(self.help_action)
        
        self.about_action = QAction(menu_icon("info"), t("about", self.lang), self)
        self.about_action.triggered.connect(self.show_about)
        menu.addAction(self.about_action)
    
    def keyPressEvent(self, event: QKeyEvent):
        """Klavye olayları"""
        if event.key() == Qt.Key.Key_Escape and hasattr(self, 'tabs'):
            prefix = self._current_prefix()
            edit = getattr(self, f"{prefix}_filter", None)
            if edit is not None and (edit.isVisible() or edit.text()):
                self._close_filter(prefix)
                event.accept()
                return
        if event.key() == Qt.Key.Key_Space:
            focus_widget = self.focusWidget()
            if hasattr(self, 'hotkeys_list') and hasattr(self, 'expansions_list'):
                on_hotkeys = (
                    focus_widget is self.hotkeys_list
                    or self.hotkeys_list.isAncestorOf(focus_widget)
                )
                on_expansions = (
                    focus_widget is self.expansions_list
                    or self.expansions_list.isAncestorOf(focus_widget)
                )
                if on_hotkeys or on_expansions:
                    self.toggle_current_item()
                    event.accept()
                    return
        super().keyPressEvent(event)
    
    def animate_entry(self):
        fade_in_window(self, 0.05, 15, delay=100)
    
    def showEvent(self, event):
        super().showEvent(event)
        self._was_shown = True
        apply_window_rounding(self)
        if hasattr(self, 'app_chrome'):
            apply_rounded_mask(self.app_chrome, 12)
        QTimer.singleShot(0, self._settle_geometry)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'app_chrome'):
            apply_rounded_mask(self.app_chrome, 12)

    def event(self, event):
        # Ekran ölçeği değişti (ör. %150'de açılmış oturuma %100'lük RDP ile bağlanıldı): boyut sonra yeniden oturtulur
        if event.type() == QEvent.Type.DevicePixelRatioChange:
            QTimer.singleShot(0, self._settle_geometry)
            QTimer.singleShot(500, self._settle_geometry)
        return super().event(event)

    def _after_screen_refit(self):
        """Ekran düzeni / ölçek değişti (bkz. `screen_refit`): yuvarlak köşe maskesi yeni ölçekte yeniden kurulur (aynı
        bölge verilince Qt yerel maskeyi yenilemez; eski ölçekteki maske pencereyi kırpık gösteriyordu), asgari genişlik
        yeniden hesaplanır ve büyüt düğmesinin glifi güncellenir."""
        if hasattr(self, 'app_chrome'):
            self.app_chrome.clearMask()
            apply_rounded_mask(self.app_chrome, 12)
        if not (self.isMaximized() or self.isFullScreen()):
            self._fit_min_width()
            need = self.size().expandedTo(self.minimumSize())
            if need != self.size():
                self.resize(need)
        self._sync_maximize_button()

    def _settle_geometry(self):
        """Pencere asgari ölçüsünün altında ya da ekran dışında kalmasın.

        Ölçek değişirken (RDP bağlantısı, başka ölçekli ekrana geçiş; pencere tepsideyken de olabilir) pencere eski
        boyutunda kalıp asgari genişliğin altına düşebiliyordu: başlık menüsü ve düğme metinleri kesik, kartlar tek
        sütun. Asgari genişlik yeniden hesaplanır, pencere gerekirse büyütülür ve görünür alana alınır.
        """
        if not self.isVisible() or self.isMaximized() or self.isFullScreen() or self.isMinimized():
            return
        self._fit_min_width()
        # yalnız büyütülür; ekrandan küçültmek içeriği yine sıkıştırırdı
        need = self.size().expandedTo(self.minimumSize()).expandedTo(self.minimumSizeHint())
        screen = self.screen()
        avail = screen.availableGeometry() if screen is not None else None
        if need != self.size():
            self.resize(need)
        if avail is not None:
            frame = self.frameGeometry()
            # sol üst köşe her zaman görünür kalır (pencere ekrandan büyükse sağı/altı taşar, başlık çubuğu taşmaz)
            x = max(avail.left(), min(frame.x(), avail.right() - frame.width() + 1))
            y = max(avail.top(), min(frame.y(), avail.bottom() - frame.height() + 1))
            if (x, y) != (frame.x(), frame.y()):
                self.move(x, y)

    def _hit_resize_edges(self, pos):
        """Köşelerde geniş çapraz alan; kenarlarda ince şerit."""
        if self.isMaximized():
            return 0
        r = self.rect()
        x, y = pos.x(), pos.y()
        w, h = r.width(), r.height()
        if w <= 0 or h <= 0:
            return 0
        corner = 24
        edge = 10
        if x <= corner and y <= corner:
            return 1 | 4
        if x >= w - corner and y <= corner:
            return 2 | 4
        if x <= corner and y >= h - corner:
            return 1 | 8
        if x >= w - corner and y >= h - corner:
            return 2 | 8
        flags = 0
        if x <= edge:
            flags |= 1
        if x >= w - edge:
            flags |= 2
        if y <= edge:
            flags |= 4
        if y >= h - edge:
            flags |= 8
        return flags

    def _cursor_for_edge(self, edge):
        if edge in (1 | 4, 2 | 8):
            return Qt.CursorShape.SizeFDiagCursor
        if edge in (2 | 4, 1 | 8):
            return Qt.CursorShape.SizeBDiagCursor
        if edge in (1, 2):
            return Qt.CursorShape.SizeHorCursor
        if edge in (4, 8):
            return Qt.CursorShape.SizeVerCursor
        return Qt.CursorShape.ArrowCursor

    def _enable_mouse_tracking(self, widget):
        """Köşe imleci için tüm alt widget'larda hover mouse move üretilsin."""
        if widget is None or isinstance(widget, QMenu):
            return
        widget.setMouseTracking(True)
        widget.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        for child in widget.findChildren(QWidget):
            if isinstance(child, QMenu):
                continue
            child.setMouseTracking(True)
            child.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def _clear_resize_cursor(self):
        if getattr(self, "_override_shape", None) is not None:
            QApplication.restoreOverrideCursor()
            self._override_shape = None
        self.unsetCursor()

    def _apply_edge_cursor(self, local):
        edge = self._hit_resize_edges(local)
        shape = self._cursor_for_edge(edge)
        if not edge:
            self._clear_resize_cursor()
            return edge
        if self._override_shape != shape:
            if self._override_shape is None:
                QApplication.setOverrideCursor(QCursor(shape))
            else:
                QApplication.changeOverrideCursor(QCursor(shape))
            self._override_shape = shape
        self.setCursor(shape)
        return edge

    def _event_global_pos(self, event):
        if hasattr(event, "globalPosition"):
            return event.globalPosition().toPoint()
        if hasattr(event, "globalPos"):
            return event.globalPos()
        return QCursor.pos()

    def _apply_resize_delta(self, delta):
        geom = self._resize_geom
        if geom is None or not self._resize_edge:
            return
        x, y, w, h = geom.x(), geom.y(), geom.width(), geom.height()
        min_w, min_h = self.minimumWidth(), self.minimumHeight()
        if self._resize_edge & 1:
            x = min(geom.x() + delta.x(), geom.right() - min_w + 1)
            w = geom.right() - x + 1
        if self._resize_edge & 2:
            w = max(min_w, geom.width() + delta.x())
        if self._resize_edge & 4:
            y = min(geom.y() + delta.y(), geom.bottom() - min_h + 1)
            h = geom.bottom() - y + 1
        if self._resize_edge & 8:
            h = max(min_h, geom.height() + delta.y())
        self.setGeometry(x, y, w, h)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            edge = self._hit_resize_edges(event.position().toPoint())
            if edge:
                self._resize_edge = edge
                self._resize_start = event.globalPosition().toPoint()
                self._resize_geom = self.geometry()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        if self._resize_edge and self._resize_start is not None:
            self._apply_resize_delta(event.globalPosition().toPoint() - self._resize_start)
            event.accept()
            return
        self._apply_edge_cursor(pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._resize_edge = None
        self._resize_start = None
        self._resize_geom = None
        self._apply_edge_cursor(self.mapFromGlobal(self._event_global_pos(event)))
        super().mouseReleaseEvent(event)

    def hideEvent(self, event):
        self._clear_resize_cursor()
        self.save_window_geometry()  # tepsiye gizlenirken (ve simge durumuna küçülürken) boyut/konum saklanır
        super().hideEvent(event)

    # ------------------------------------------------------------------ boyut / konum hatırlama
    def _restore_window_geometry(self):
        """Kayıtlı boyut/konum/büyütülmüş durumu uygular; pencere görünür bir ekrana sığdırılır."""
        try:
            raw = self.settings_manager.load_settings().get(window_geometry.SETTINGS_KEY)
        except Exception:
            return
        saved = window_geometry.geometry_from_dict(raw)
        if saved is None:
            return
        rect, maximized = saved
        screens = []
        primary = QApplication.primaryScreen()
        if primary is not None:
            screens.append(primary.availableGeometry())
        screens += [screen.availableGeometry() for screen in QApplication.screens() if screen is not primary]
        rect = window_geometry.clamp_to_screens(rect, screens, (self.minimumWidth(), self.minimumHeight()))
        self.setGeometry(rect)
        if maximized:
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)
        self._geometry_saved = window_geometry.geometry_to_dict(rect, maximized)

    def _current_geometry(self) -> dict:
        state = self.windowState()
        maximized = bool(state & Qt.WindowState.WindowMaximized)
        rect = self.geometry()
        if state & (Qt.WindowState.WindowMaximized | Qt.WindowState.WindowMinimized | Qt.WindowState.WindowFullScreen):
            normal = self.normalGeometry()
            if normal.isValid() and not normal.isEmpty():
                rect = normal
        return window_geometry.geometry_to_dict(rect, maximized)

    def save_window_geometry(self):
        """Boyut/konum/büyütülmüş durumu ayarlara yazar (pencere hiç gösterilmediyse ya da değişmediyse yazmaz)."""
        if not getattr(self, '_was_shown', False):
            return
        current = self._current_geometry()
        if current == getattr(self, '_geometry_saved', None):
            return
        try:
            self.settings_manager.update(**{window_geometry.SETTINGS_KEY: current})
            self._geometry_saved = current
        except Exception:
            pass

    # ------------------------------------------------------------------ uygulama kısayolları
    def _install_window_shortcuts(self):
        """Kılavuzda yazan pencere kısayolları: Ctrl+T tema (açık/koyu), F5 listeyi yenile, Ctrl+F listede ara."""
        self._window_shortcuts = {}
        for seq, handler in (("Ctrl+T", self.toggle_theme), ("F5", self.refresh_current_list),
                             ("Ctrl+F", self.focus_filter)):
            shortcut = QShortcut(QKeySequence(seq), self)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            shortcut.activated.connect(handler)
            self._window_shortcuts[seq] = shortcut

    def refresh_current_list(self):
        """F5: açık sekmenin listesini ayarlardan yeniden yükler."""
        if self.tabs.currentIndex() == 0:
            self.load_hotkeys()
        else:
            self.load_expansions()

    # ------------------------------------------------------------------ pencere içi geri bildirim (toast)
    def _toast_host(self):
        """Toast'ın görüneceği yer: açık bir modal pencere (Ayarlar gibi) varsa onun içi, yoksa ana pencere.
        Hiçbiri görünmüyorsa (tepsideyken) None."""
        modal = QApplication.activeModalWidget()
        if modal is not None and modal is not self and modal.isVisible():
            return getattr(modal, "body_host", None) or modal   # ChromeDialog: gölge payının içindeki gövde
        if self.isVisible() and not self.isMinimized():
            return getattr(self, 'app_chrome', None) or self
        return None

    def show_toast(self, text: str, kind: str = "success", action_text: str = "", action=None,
                   duration_ms: int | None = None) -> bool:
        """Pencere içi kısa bildirim. Gösterecek görünür pencere yoksa False (çağıran masaüstü bildirimine düşer)."""
        host = self._toast_host()
        if host is None:
            return False
        toast_for(host).show_message(text, kind, action_text, action, duration_ms)
        return True

    def current_toast(self):
        host = self._toast_host()
        return getattr(host, "_flexikey_toast", None) if host is not None else None

    # ------------------------------------------------------------------ liste süzgeci (Ctrl+F)
    def _current_prefix(self) -> str:
        return "hotkey" if self.tabs.currentIndex() == 0 else "exp"

    def _list_for(self, prefix: str):
        return self.hotkeys_list if prefix == "hotkey" else self.expansions_list

    def _build_filter(self, prefix: str) -> QLineEdit:
        edit = QLineEdit()
        edit.setObjectName("list_filter")
        edit.setProperty("list_prefix", prefix)
        edit.setClearButtonEnabled(True)
        edit.setPlaceholderText(t("filter_placeholder", self.lang))
        edit.textChanged.connect(lambda _text, p=prefix: self._apply_filter(p))
        edit.setVisible(False)
        setattr(self, f"{prefix}_filter", edit)
        return edit

    def _apply_filter(self, prefix: str):
        edit = getattr(self, f"{prefix}_filter", None)
        if edit is None:
            return
        text = edit.text().strip()
        self._list_for(prefix).set_filter(
            text, t("filter_no_results", self.lang).format(text), t("filter_no_results_hint", self.lang))
        self._update_toolbar_state(prefix)

    def focus_filter(self):
        """Ctrl+F: açık sekmenin arama kutusunu gösterir ve odaklar."""
        edit = getattr(self, f"{self._current_prefix()}_filter", None)
        if edit is None:
            return
        edit.setVisible(True)
        edit.setFocus(Qt.FocusReason.ShortcutFocusReason)
        edit.selectAll()

    def _close_filter(self, prefix: str):
        """Esc: aramayı temizler, kutuyu gizler, odak listeye döner."""
        edit = getattr(self, f"{prefix}_filter", None)
        if edit is None:
            return
        edit.clear()
        edit.setVisible(False)
        self._list_for(prefix).setFocus(Qt.FocusReason.OtherFocusReason)

    def _reveal_row(self, prefix: str, row: int):
        """Yeni eklenen / geri getirilen öğe: süzgeç onu gizliyorsa süzgeç kalkar; kart seçilir, görünür alana
        kaydırılır ve kısa süre vurgulanır."""
        listing = self._list_for(prefix)
        if row not in listing.visible_indices():
            self._close_filter(prefix)
        listing.flash_row(row)

    def eventFilter(self, watched, event):
        et = event.type()
        if et == QEvent.Type.KeyPress and isinstance(watched, QLineEdit) and watched.objectName() == "list_filter" \
                and watched.window() is self:
            prefix = watched.property("list_prefix")
            key = event.key()
            if key == Qt.Key.Key_Escape:
                self._close_filter(prefix)
                return True
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._list_for(prefix).setFocus(Qt.FocusReason.TabFocusReason)  # oklar / Enter listede sürer
                return True
            return super().eventFilter(watched, event)
        if et not in (
            QEvent.Type.MouseMove,
            QEvent.Type.HoverMove,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
            QEvent.Type.Leave,
        ):
            return super().eventFilter(watched, event)
        if not isinstance(watched, QWidget) or watched.window() is not self:
            return super().eventFilter(watched, event)
        if et == QEvent.Type.Leave:
            if watched is self and not self._resize_edge:
                self._clear_resize_cursor()
            return super().eventFilter(watched, event)
        gp = self._event_global_pos(event)
        local = self.mapFromGlobal(gp)
        if et == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            edge = self._hit_resize_edges(local)
            if edge:
                self._resize_edge = edge
                self._resize_start = gp
                self._resize_geom = self.geometry()
                self._apply_edge_cursor(local)
                return True
        elif et in (QEvent.Type.MouseMove, QEvent.Type.HoverMove):
            if self._resize_edge and self._resize_start is not None:
                self._apply_resize_delta(gp - self._resize_start)
                return True
            self._apply_edge_cursor(local)
        elif et == QEvent.Type.MouseButtonRelease:
            self._resize_edge = None
            self._resize_start = None
            self._resize_geom = None
            self._apply_edge_cursor(local)
        return super().eventFilter(watched, event)

    def setup_ui(self):
        # Ana widget ve saydam dış layout
        root_widget = QWidget()
        self.setCentralWidget(root_widget)
        
        root_layout = QVBoxLayout(root_widget)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        
        # Rounded Chrome Container
        self.app_chrome = QFrame()
        self.app_chrome.setObjectName("app_chrome")
        self.app_chrome.setMouseTracking(True)
        self.app_chrome.installEventFilter(self)
        chrome_layout = QVBoxLayout(self.app_chrome)
        chrome_layout.setContentsMargins(0, 0, 0, 0)
        chrome_layout.setSpacing(0)
        
        # Custom title bar
        title_bar = self.create_custom_title_bar()
        chrome_layout.addWidget(title_bar)

        # Uzaktan duyuru satırı (sunucu bir duyuru verene kadar gizli)
        from src.gui.notice_bar import NoticeBar
        self.notice_bar = NoticeBar()
        self.notice_bar.dismissed.connect(self._on_notice_dismissed)
        notice_wrap = QHBoxLayout()
        notice_wrap.setContentsMargins(12, 8, 12, 0)
        notice_wrap.addWidget(self.notice_bar)
        chrome_layout.addLayout(notice_wrap)
        if self.update_checker:
            self.update_checker.notice_received.connect(self.show_notice)

        # İçerik widget'ı
        content_widget = QWidget()
        content_layout = QVBoxLayout(content_widget)
        content_layout.setContentsMargins(12, 10, 12, 10)
        content_layout.setSpacing(8)
        
        self.tabs = QTabWidget()
        
        self.hotkeys_widget = self.create_hotkeys_tab()
        self.tabs.addTab(self.hotkeys_widget, t("tab_hotkeys", self.lang))
        
        self.expansions_widget = self.create_expansions_tab()
        self.tabs.addTab(self.expansions_widget, t("tab_expansions", self.lang))
        self.tabs.setIconSize(QSize(16, 16))
        self._apply_tab_icons()
                
        content_layout.addWidget(self.tabs)
        chrome_layout.addWidget(content_widget, 1)
        
        root_layout.addWidget(self.app_chrome)
        
        # Durum çubuğu ayrık görünmemesi için kaldırıldı
        if self.statusBar():
            self.statusBar().hide()
    
    def create_custom_title_bar(self):
        """Custom title bar - menü bar ve window controls ile"""
        title_bar = QFrame()
        title_bar.setObjectName("title_bar")
        title_bar.setFixedHeight(38)
        title_bar.setMouseTracking(True)
        title_bar.mousePressEvent = self.title_bar_mouse_press
        title_bar.mouseMoveEvent = self.title_bar_mouse_move
        title_bar.mouseReleaseEvent = self.title_bar_mouse_release
        title_bar.mouseDoubleClickEvent = self.title_bar_double_click
        
        layout = QHBoxLayout(title_bar)
        layout.setContentsMargins(10, 0, 6, 0)   # MediaCompressor başlığıyla aynı kenar boşlukları
        layout.setSpacing(10)

        # Uygulama ikonu ve başlık: 22 px simge, simge ile ad arası 6 px (MediaCompressor ile aynı)
        brand = QHBoxLayout()
        brand.setContentsMargins(0, 0, 0, 0)
        brand.setSpacing(6)
        icon_label = QLabel()
        icon_label.setFixedSize(22, 22)
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon = self.get_app_icon()
        if icon:
            icon_label.setPixmap(icon.pixmap(22, 22))
        brand.addWidget(icon_label)

        title_label = QLabel("FlexiKey")
        title_label.setObjectName("title_label")
        brand.addWidget(title_label)
        layout.addLayout(brand)
        
        layout.addStretch(1)
        
        # Menü bar'ı title bar'a entegre et (Ortalanmış)
        self.menu_bar_widget = QWidget()
        menu_layout = QHBoxLayout(self.menu_bar_widget)
        menu_layout.setContentsMargins(0, 0, 0, 0)
        menu_layout.setSpacing(6)
        layout.addWidget(self.menu_bar_widget)
        
        layout.addStretch(1)
        
        # Bekleyen güncellemenin sürümü: başlıkta yalnızca küçük ↑ simgesi (metinli düğme menüyü sıkıştırıyordu);
        # sürümlü "Güncelle · vX" Ayarlar > Güncellemeler'de ve tepsi menüsünde gösterilir
        self.update_version = ""

        # Window controls: [↑] [─] [▢] [✕]
        controls_layout = QHBoxLayout()
        controls_layout.setSpacing(2)
        controls_layout.setContentsMargins(0, 0, 0, 0)

        # Güncelleme simgesi: yalnızca güncelleme beklerken görünür; vurgu renginde, Ayarlar/tepsiyle aynı pencereyi açar
        self.update_btn = TitleGlyphButton(UPDATE, lambda _hot: readable_accent(self._title_palette()))
        self.update_btn.clicked.connect(lambda _checked=False: self.show_pending_update())
        self.update_btn.setVisible(False)
        controls_layout.addWidget(self.update_btn)

        # Pencere düğmeleri dört uygulamada aynı: 34x28, 16 px ÇİZİM glif (metin glifi yok), 6 px köşe
        control_ink = lambda hot: self._title_palette()["text" if hot else "text_muted"]  # noqa: E731

        # Minimize button
        self.minimize_btn = TitleGlyphButton(MINIMIZE, control_ink)
        self.minimize_btn.setToolTip(t("minimize", self.lang))
        self.minimize_btn.setAccessibleName(t("minimize", self.lang))
        self.minimize_btn.clicked.connect(self.showMinimized)
        controls_layout.addWidget(self.minimize_btn)

        # Maximize/Restore button: glif ve ipucu pencere durumunu izler (changeEvent -> _sync_maximize_button)
        self.maximize_btn = TitleGlyphButton(MAXIMIZE, control_ink)
        self.maximize_btn.clicked.connect(self.toggle_maximize)
        controls_layout.addWidget(self.maximize_btn)
        self._sync_maximize_button()
        
        # Close button
        self.close_btn = TitleGlyphButton(
            CLOSE, lambda hot: "#ffffff" if hot else self._title_palette()["text_muted"], object_name="window_close_btn"
        )
        self.close_btn.setToolTip(t("close", self.lang))
        self.close_btn.setAccessibleName(t("close", self.lang))
        self.close_btn.clicked.connect(self.close)
        controls_layout.addWidget(self.close_btn)
        
        layout.addLayout(controls_layout)
        
        return title_bar
    
    def title_bar_double_click(self, event):
        """Title bar'a çift tıklandığında ekranı kapla / geri yükle"""
        if event.button() == Qt.MouseButton.LeftButton:
            self.toggle_maximize()
    
    def title_bar_mouse_press(self, event):
        """Title bar'a tıklandığında"""
        if event.button() == Qt.MouseButton.LeftButton:
            edge = self._hit_resize_edges(self.mapFromGlobal(event.globalPosition().toPoint()))
            if edge:
                self._resize_edge = edge
                self._resize_start = event.globalPosition().toPoint()
                self._resize_geom = self.geometry()
                event.accept()
                return
            self.dragging = True
            self._system_move_started = False
            self._drag_press_global = event.globalPosition().toPoint()
            self.drag_position = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def _start_system_move(self) -> bool:
        """Taşımayı Windows'a devreder: Aero Snap (kenara/köşeye yaslama, üste sürükleyince ekranı kaplama) ve
        sallayınca küçültme böylece çerçevesiz pencerede de çalışır. Desteklenmiyorsa False."""
        handle = self.windowHandle()
        if handle is None:
            return False
        try:
            return bool(handle.startSystemMove())
        except Exception:
            return False

    def title_bar_mouse_move(self, event):
        """Title bar'da sürüklenirken / köşeden boyutlandırırken"""
        if self._resize_edge and self._resize_start is not None:
            self._apply_resize_delta(event.globalPosition().toPoint() - self._resize_start)
            event.accept()
            return
        local = self.mapFromGlobal(event.globalPosition().toPoint())
        self._apply_edge_cursor(local)
        if self.dragging and event.buttons() == Qt.MouseButton.LeftButton:
            pos = event.globalPosition().toPoint()
            start = self._drag_press_global or pos
            # Tıklama / çift tıklama bozulmasın diye sistem taşıması ancak fare gerçekten sürüklenince başlar
            if not self._system_move_started and (pos - start).manhattanLength() >= QApplication.startDragDistance():
                self._system_move_started = True
                if self._start_system_move():
                    self.dragging = False  # bırakma olayını Windows yutar; durum burada sıfırlanır
                    event.accept()
                    return
            if not self.isMaximized():  # yedek yol (sistem taşıması yoksa): pencereyi kendimiz taşırız
                self.move(pos - self.drag_position)
            event.accept()

    def title_bar_mouse_release(self, event):
        """Title bar'dan bırakıldığında"""
        self.dragging = False
        self._system_move_started = False
        self._drag_press_global = None
        self._resize_edge = None
        self._resize_start = None
        self._resize_geom = None
        event.accept()
    
    def toggle_maximize(self):
        """Pencereyi büyüt/küçült (düğmenin glifi changeEvent'te durumdan güncellenir)"""
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        self._sync_maximize_button()

    def _title_palette(self) -> dict:
        """Başlık glifleri her çizimde o anki temayı/vurguyu okur (tema değişince ayrıca yenilemek gerekmez)."""
        return self.theme_manager.get_palette()

    def _sync_maximize_button(self):
        """Büyüt/geri yükle düğmesi: büyütülmüşse iki kare + "Geri Yükle", değilse tek kare + "Ekranı Kapla"."""
        button = getattr(self, "maximize_btn", None)
        if button is None:
            return
        maximized = self.isMaximized()
        button.set_glyph(RESTORE if maximized else MAXIMIZE)
        tip = t("restore_down" if maximized else "maximize", self.lang)
        button.setToolTip(tip)
        button.setAccessibleName(tip)

    def changeEvent(self, event):  # noqa: N802
        """Her pencere durumu değişiminde (düğme, başlığa çift tıklama, Win+↑/↓, Aero Snap, görev çubuğu) glifi yenile."""
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self._sync_maximize_button()
    
    def _build_toolbar(self, prefix, add_key, on_add, on_edit, on_delete, on_toggle, on_refresh):
        """Liste araç çubuğu: [Ekle]  [Düzenle | Aktif/Pasif | Sil]  ...boşluk...  [özet hapı]  [yenile simgesi].

        Düğmelere `<prefix>_add_btn/_edit_btn/_delete_btn/_toggle_btn/_refresh_btn/_summary/_actions_group`
        adlarıyla erişilir (eski kodla uyumlu). Simge ve metinler `_apply_toolbar_labels` ile verilir.
        """
        toolbar = QHBoxLayout()
        toolbar.setSpacing(12)
        toolbar.setContentsMargins(4, 2, 4, 8)

        add_btn = QPushButton()
        add_btn.setProperty('class', 'primary')
        add_btn.setFixedHeight(36)
        add_btn.setIconSize(QSize(14, 14))
        add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_btn.clicked.connect(lambda *_: on_add())
        toolbar.addWidget(add_btn)

        group = QFrame()
        group.setObjectName("btn_group")
        group_layout = QHBoxLayout(group)
        group_layout.setContentsMargins(3, 3, 3, 3)
        group_layout.setSpacing(0)

        def seg(css_class, handler):
            btn = QPushButton()
            btn.setProperty('class', css_class)
            btn.setFixedHeight(30)
            btn.setIconSize(QSize(15, 15))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda *_: handler())
            return btn

        edit_btn = seg('seg', on_edit)
        toggle_btn = seg('seg', on_toggle)
        delete_btn = seg('seg', on_delete)  # kardeşleri gibi nötr (silme onay sormaz; bildirimde "Geri Al" vardır)
        for index, btn in enumerate((edit_btn, toggle_btn, delete_btn)):
            if index:
                sep = QFrame()
                sep.setObjectName("btn_sep")
                sep.setFixedWidth(1)
                group_layout.addWidget(sep)
            group_layout.addWidget(btn)
        toolbar.addWidget(group)
        toolbar.addStretch()

        summary = QLabel("")
        summary.setObjectName("summary_chip")
        summary.setVisible(False)
        toolbar.addWidget(summary)

        refresh_btn = QPushButton()
        refresh_btn.setProperty('class', 'icon')
        refresh_btn.setFixedSize(36, 36)
        refresh_btn.setIconSize(QSize(16, 16))
        refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh_btn.clicked.connect(lambda *_: on_refresh())
        toolbar.addWidget(refresh_btn)

        setattr(self, f"{prefix}_add_btn", add_btn)
        setattr(self, f"{prefix}_edit_btn", edit_btn)
        setattr(self, f"{prefix}_toggle_btn", toggle_btn)
        setattr(self, f"{prefix}_delete_btn", delete_btn)
        setattr(self, f"{prefix}_refresh_btn", refresh_btn)
        setattr(self, f"{prefix}_summary", summary)
        setattr(self, f"{prefix}_actions_group", group)
        self._toolbar_add_keys = getattr(self, "_toolbar_add_keys", {})
        self._toolbar_add_keys[prefix] = add_key
        self._apply_toolbar_labels(prefix)
        if not getattr(self, "_toolbar_theme_hooked", False):
            self._toolbar_theme_hooked = True
            self.theme_manager.theme_changed.connect(lambda *_: self._apply_toolbar_labels())
        return toolbar

    def _toolbar_color(self) -> str:
        try:
            return self.theme_manager.get_palette()["text_secondary"]
        except Exception:
            return "#cbd5e1"

    def _apply_toolbar_labels(self, prefix=None, lang=None):
        """Araç çubuğu düğmelerinin metni (emojisiz) ve temaya uyan çizilmiş simgeleri."""
        lang = lang or self.lang
        for name in ((prefix,) if prefix else ("hotkey", "exp")):
            if not hasattr(self, f"{name}_add_btn"):
                continue
            color = self._toolbar_color()
            add_btn = getattr(self, f"{name}_add_btn")
            add_btn.setText(strip_symbols(t(self._toolbar_add_keys[name], lang)))
            add_btn.setIcon(toolbar_icon("plus", "#ffffff"))
            for suffix, key, kind in (("edit", "btn_edit", "edit"), ("toggle", "btn_toggle", "power"),
                                      ("delete", "btn_delete", "trash")):
                btn = getattr(self, f"{name}_{suffix}_btn")
                btn.setText(strip_symbols(t(key, lang)))
                btn.setIcon(toolbar_icon(kind, color))
            refresh = getattr(self, f"{name}_refresh_btn")
            refresh.setText("")
            refresh.setToolTip(strip_symbols(t("btn_refresh", lang)))
            refresh.setIcon(toolbar_icon("refresh", color))

    def _set_toolbar_has_items(self, prefix: str, has_items: bool):
        """Düğmeler her zaman görünür (keşfedilebilir); öğe/seçim yoksa pasif olur (`_update_toolbar_state`)."""
        getattr(self, f"{prefix}_actions_group").setVisible(True)
        getattr(self, f"{prefix}_refresh_btn").setVisible(True)
        self._update_toolbar_state(prefix)

    def _update_toolbar_state(self, prefix: str):
        """Seçili öğe yoksa Düzenle / Aktif-Pasif / Sil pasiftir ve ipucu ne yapılacağını söyler ("Düzenlemek için bir öğe
        seçin."). Basılınca diyalog açılmaz: düğme zaten basılamaz."""
        listing = getattr(self, "hotkeys_list" if prefix == "hotkey" else "expansions_list", None)
        if listing is None:
            return
        has_selection = listing.selected_index() >= 0
        for suffix, tip in (("edit", "select_to_edit"), ("toggle", "select_to_toggle"), ("delete", "select_to_delete")):
            button = getattr(self, f"{prefix}_{suffix}_btn", None)
            if button is None:
                continue
            button.setEnabled(has_selection)
            button.setToolTip("" if has_selection else t(tip, self.lang))

    def create_hotkeys_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setSpacing(12)
        layout.setContentsMargins(4, 4, 4, 4)
        
        toolbar = self._build_toolbar("hotkey", "btn_short_add", self.add_hotkey, self.edit_hotkey,
                                      self.delete_hotkey, self.toggle_hotkey, self.load_hotkeys)
        layout.addLayout(toolbar)
        layout.addWidget(self._build_filter("hotkey"))

        self.hotkeys_list = CardListWidget()
        self.hotkeys_list.activated.connect(lambda row: self.edit_hotkey(row))
        self.hotkeys_list.delete_requested.connect(lambda row: self.delete_hotkey(row))
        self._selected_hotkey_row = -1
        self.hotkeys_list.selection_changed.connect(self._on_hotkey_selection_changed)
        self.hotkeys_list.reordered.connect(self._on_hotkeys_reordered)
        self.hotkeys_list.context_menu_requested.connect(lambda row, pos: self._show_card_menu("hotkey", row, pos))
        layout.addWidget(self.hotkeys_list, 1)
        
        return widget
    
    def create_expansions_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setSpacing(12)
        layout.setContentsMargins(4, 4, 4, 4)
        
        toolbar = self._build_toolbar("exp", "btn_exp_add", self.add_expansion, self.edit_expansion,
                                      self.delete_expansion, self.toggle_expansion, self.load_expansions)
        layout.addLayout(toolbar)
        layout.addWidget(self._build_filter("exp"))

        self.expansions_list = CardListWidget()
        self.expansions_list.activated.connect(lambda row: self.edit_expansion(row))
        self.expansions_list.delete_requested.connect(lambda row: self.delete_expansion(row))
        self._selected_expansion_row = -1
        self.expansions_list.selection_changed.connect(self._on_expansion_selection_changed)
        self.expansions_list.reordered.connect(self._on_expansions_reordered)
        self.expansions_list.context_menu_requested.connect(lambda row, pos: self._show_card_menu("exp", row, pos))
        layout.addWidget(self.expansions_list, 1)
        
        return widget
    
    def show_settings(self):
        """Ayarlar dialog'unu göster"""
        dialog = SettingsDialog(self, self.settings_manager, self.theme_manager, self.notification_manager, self.update_checker)
        if dialog.exec():
            self._apply_remote_expand_setting()
            new_lang = get_active_language(self.settings_manager.load_settings())
            if new_lang != self.lang:
                self.lang = new_lang
                self._retranslate_ui()
            # Hızlı Arama kısayolu alınamadıysa hemen söylenir (Ayarlar'da da açıklamasında yazar)
            problem = {"taken": "quick_search_taken", "conflict": "quick_search_conflict"}.get(
                getattr(self.hotkey_manager, "search_state", ""))
            if problem:
                _feedback(self, t(problem, self.lang), "error")
            else:
                _feedback(self, t("settings_saved", self.lang))
    
    def _retranslate_ui(self):
        """Arayüz metinlerini seçili dile göre güncelle"""
        lang = self.lang
        install_qt_translations(lang)
        QTimer.singleShot(0, self._fit_min_width)  # dil değişince menü metinlerinin genişliği değişir
        self.tabs.setTabText(0, t("tab_hotkeys", lang))
        self.tabs.setTabText(1, t("tab_expansions", lang))
        
        if hasattr(self, 'file_menu_btn'):
            self.file_menu_btn.setText(t('menu_app', lang))
            self.file_menu_btn.setIcon(create_keyboard_icon())
        if hasattr(self, 'theme_menu_btn'):
            self.theme_menu_btn.setText(t("theme", lang))
        if hasattr(self, 'lang_menu_btn'):
            self.lang_menu_btn.setText(t("language", lang))
            self.lang_menu_btn.setIcon(create_globe_icon())
        if hasattr(self, 'settings_menu_btn'):
            self.settings_menu_btn.setText(t('menu_settings', lang))
            self.settings_menu_btn.setIcon(create_settings_gear_icon())
        if hasattr(self, 'new_hotkey_action'):
            self.new_hotkey_action.setText(t("new_hotkey", lang))
        if hasattr(self, 'new_expansion_action'):
            self.new_expansion_action.setText(t("new_expansion", lang))
        if hasattr(self, 'exit_action'):
            self.exit_action.setText(t("exit", lang))
        if hasattr(self, 'settings_action'):
            self.settings_action.setText(t("settings", lang))
            self.settings_action.setIcon(menu_icon("settings"))
        if hasattr(self, 'lang_menu'):
            self.lang_menu.setTitle(t('language', lang))
        if hasattr(self, 'color_menu_btn'):
            self.color_menu_btn.setText(t("accent_color", lang))
            current_accent = self.settings_manager.load_settings().get('accent', DEFAULT_ACCENT)
            spec = ACCENTS.get(current_accent, ACCENTS[DEFAULT_ACCENT])
            self.color_menu_btn.setIcon(create_accent_swatch_icon(spec["accent"]))
        if hasattr(self, 'accent_menu'):
            self.accent_menu.setTitle(t("accent_color", lang))
        self._sync_theme_menu()
        self._sync_language_menu()
        if hasattr(self, 'help_action'):
            self.help_action.setText(t("user_guide", lang))
        if hasattr(self, 'about_action'):
            self.about_action.setText(t("about", lang))
        self.setWindowTitle(f"{t('app_title', lang)} - {t('window_subtitle', lang)}")
        if hasattr(self, 'minimize_btn'):
            self.minimize_btn.setToolTip(t("minimize", lang))
            self.minimize_btn.setAccessibleName(t("minimize", lang))
        self._sync_maximize_button()
        self._sync_update_button()
        if hasattr(self, 'close_btn'):
            self.close_btn.setToolTip(t("close", lang))
            self.close_btn.setAccessibleName(t("close", lang))
            
        if hasattr(self, 'hotkey_add_btn'):
            self._apply_toolbar_labels("hotkey", lang)
            
        if hasattr(self, 'exp_add_btn'):
            self._apply_toolbar_labels("exp", lang)

        for prefix in ("hotkey", "exp"):
            self._update_toolbar_state(prefix)
            edit = getattr(self, f"{prefix}_filter", None)
            if edit is not None:
                edit.setPlaceholderText(t("filter_placeholder", lang))

        if hasattr(self, 'tray_manager') and self.tray_manager:
            self.tray_manager.retranslate(lang)
            
        self.load_hotkeys()
        self.load_expansions()
        for prefix in ("hotkey", "exp"):
            self._apply_filter(prefix)  # "sonuç yok" yazısı da yeni dilde

    def load_data(self):
        settings = self.settings_manager.load_settings()
        
        # Bildirim ayarını yükle ve uygula
        show_notif = settings.get('show_notifications', DEFAULT_SETTINGS['show_notifications'])
        self.notification_manager.set_enabled(show_notif)
        self._apply_remote_expand_setting(settings)
        
        # Tema yükle (sistem teması desteği - Registry'den)
        theme = settings.get('theme', 'system')
        accent = settings.get('accent', DEFAULT_ACCENT)
        if theme == 'system':
            is_dark = is_windows_dark_mode()
            actual_theme = 'dark' if is_dark else 'light'
            self.theme_manager.set_theme(actual_theme, accent)
        else:
            actual_theme = 'dark' if 'dark' in theme else 'light'
            self.theme_manager.set_theme(actual_theme, accent)
        
        self.load_hotkeys()
        self.load_expansions()
    
    def _apply_remote_expand_setting(self, settings=None):
        """Genişletmenin nerede yapılacağı ayarlarını kısayol yöneticisine iletir: uzak masaüstü pencereleri,
        genişletme yapılmayan programlar ve Hızlı Arama kısayolu."""
        if settings is None:
            settings = self.settings_manager.load_settings()
        enabled = settings.get('expand_in_remote_windows', DEFAULT_SETTINGS['expand_in_remote_windows'])
        setter = getattr(self.hotkey_manager, 'set_expand_in_remote_windows', None)
        if callable(setter):
            setter(enabled is True)
        excluded = settings.get('excluded_apps', DEFAULT_SETTINGS['excluded_apps'])
        setter = getattr(self.hotkey_manager, 'set_excluded_apps', None)
        if callable(setter):
            setter(normalize_excluded_apps(excluded if isinstance(excluded, list) else []))
        search_key = settings.get('search_hotkey', DEFAULT_SETTINGS['search_hotkey'])
        setter = getattr(self.hotkey_manager, 'set_search_hotkey', None)
        if callable(setter):
            setter(search_key if valid_search_hotkey(search_key) else DEFAULT_SEARCH_HOTKEY)

    def get_action_type_turkish(self, action_type: str) -> str:
        """Action type'ı dile göre çevir"""
        lang = getattr(self, 'lang', 'tr')
        type_map = {
            'text': t('action_text', lang),
            'command': t('action_command', lang),
            'open_url': t('action_open_url', lang),
            'open_file': t('action_open_file', lang),
            'run_program': t('action_run_program', lang),
            'shortcut': t('action_shortcut', lang),
        }
        return type_map.get(action_type, action_type)
    
    def get_category_name_turkish(self, category: str) -> str:
        """Kategori ismini dile göre çevir"""
        lang = getattr(self, 'lang', 'tr')
        category_map = {
            'hotkeys': t('cat_hotkeys', lang),
            'expansions': t('cat_expansions', lang),
            'theme': t('cat_theme', lang),
            'behavior': t('cat_behavior', lang),
            'update': t('cat_update', lang),
        }
        return category_map.get(category, category)
    
    def _on_hotkey_selection_changed(self, row: int):
        self._selected_hotkey_row = row
        self._update_toolbar_state("hotkey")

    def _on_expansion_selection_changed(self, row: int):
        self._selected_expansion_row = row
        self._update_toolbar_state("exp")

    def _resolve_hotkey_row(self, row=None) -> int:
        if isinstance(row, int) and not isinstance(row, bool) and row >= 0:
            return row
        idx = self.hotkeys_list.selected_index()
        if idx >= 0 or self.hotkeys_list.filter_text():
            return idx  # süzgeçte gizlenen kart seçili sayılmaz (görünmeyen öğe silinmesin / düzenlenmesin)
        return getattr(self, '_selected_hotkey_row', -1)

    def _resolve_expansion_row(self, row=None) -> int:
        if isinstance(row, int) and not isinstance(row, bool) and row >= 0:
            return row
        idx = self.expansions_list.selected_index()
        if idx >= 0 or self.expansions_list.filter_text():
            return idx
        return getattr(self, '_selected_expansion_row', -1)

    # ------------------------------------------------------------------ öğe kimliği (satır numarası değil)
    # Liste en son yüklendiği andaki dosyayı gösterir; komut satırı (ya da elle düzenleme) dosyayı bu arada değiştirmiş
    # olabilir (izleyici en geç bir saniye sonra yeniden yükler; açık menü / diyalog sırasında da). Bu yüzden eylemler
    # satır numarasıyla değil, gösterilen kartın kimliğiyle (kısayol / tetikleyici, bkz. item_key) çalışır: kimlik o anki
    # dosyada aranır; yoksa hiçbir şey yapılmaz, kısa bir uyarı gösterilir ve liste yenilenir.
    @staticmethod
    def _kind(prefix: str) -> str:
        return 'hotkeys' if prefix == "hotkey" else 'expansions'

    def _shown_key(self, prefix: str, row) -> str | None:
        """Listede `row` sırasında GÖSTERİLEN kartın kimliği (son yüklemedeki)."""
        keys = getattr(self, '_shown_keys', {}).get(prefix) or []
        if isinstance(row, int) and not isinstance(row, bool) and 0 <= row < len(keys):
            return keys[row]
        return None

    def _target(self, prefix: str, row=None, key: str | None = None):
        """Eylemin hedefi: (kimlik, satır ipucu) ya da seçim yoksa None. key verilmişse (kartın menüsü, menü açılırken
        alınmış) o kullanılır; yoksa satır (ya da seçili kart) gösterilen listedeki kimliğe çevrilir."""
        resolve = self._resolve_hotkey_row if prefix == "hotkey" else self._resolve_expansion_row
        hint = resolve(row)
        if key is None:
            if hint < 0:
                return None
            key = self._shown_key(prefix, hint)
            if key is None:
                return None
        return key, hint

    def _locate(self, prefix: str, items: list, key: str, hint: int = -1) -> int:
        """Kimliğin o anki kayıtlardaki yeri (-1: yok). Aynı kimlik birden çok kez varsa ipucundaki tercih edilir."""
        kind = self._kind(prefix)
        if 0 <= hint < len(items) and item_key(kind, items[hint]) == key:
            return hint
        for index, record in enumerate(items):
            if item_key(kind, record) == key:
                return index
        return -1

    def _row_of(self, prefix: str, key: str | None, last: bool = False) -> int:
        """Gösterilen listede kimliğin satırı (-1: yok)."""
        keys = getattr(self, '_shown_keys', {}).get(prefix) or []
        rows = [i for i, k in enumerate(keys) if k == key]
        if not rows:
            return -1
        return rows[-1] if last else rows[0]

    def _item_label(self, prefix: str, key: str) -> str:
        return format_shortcut_for_display(key) if prefix == "hotkey" else key

    def _item_gone(self, prefix: str, key: str) -> None:
        _feedback(self, t("item_gone", self.lang).format(self._item_label(prefix, key)), "error")
        self._reload_list(prefix)

    def _reload_list(self, prefix: str) -> None:
        (self.load_hotkeys if prefix == "hotkey" else self.load_expansions)()

    def _fresh_item(self, prefix: str, row=None, key: str | None = None):
        """Hedef öğe o anki dosyadan: (kimlik, satır, kayıt). Seçim yoksa None; öğe dosyada yoksa uyarı gösterilir, liste
        yenilenir ve None döner."""
        target = self._target(prefix, row, key)
        if target is None:
            return None
        key, hint = target
        items = self.settings_manager.load_settings().get(self._kind(prefix), [])
        index = self._locate(prefix, items, key, hint)
        if index < 0:
            self._item_gone(prefix, key)
            return None
        return key, index, items[index]

    def _restore_selection(self, prefix: str, keys: list, keep_row, keep_key, current_row: int) -> int:
        """Yeniden yüklemede seçilecek satır: önce kimlik (verilen ya da önceden seçili kartınki; aynı kimlik birden çok
        kez varsa istenen/önceki satırdaki), sonra satır."""
        if keep_key is not None and keep_key in keys:
            for row in (keep_row, current_row):
                if isinstance(row, int) and 0 <= row < len(keys) and keys[row] == keep_key:
                    return row
            return keys.index(keep_key)
        if keep_row is not None:
            return keep_row
        return current_row

    def _site_label(self, url: str) -> str:
        from urllib.parse import urlparse
        raw = (url or "").strip()
        if not raw:
            return ""
        candidate = raw if "://" in raw else f"https://{raw}"
        parsed = urlparse(candidate)
        host = (parsed.netloc or parsed.path or raw).strip("/")
        if host.startswith("www."):
            host = host[4:]
        return host.split("/")[0] or raw[:40]

    def _short_value(self, value: str, max_len: int = 28) -> str:
        text = (value or "").replace("\r", "").replace("\n", " ").strip()
        if len(text) > max_len:
            return text[: max_len - 1] + "…"
        return text

    def _format_command_display(self, cmd_value: str) -> str:
        cmd_keys = {
            # Sistem Gücü
            "bilgisayari_kapat": "cmd_shutdown", "yeniden_basla": "cmd_restart",
            "uyku_modu": "cmd_sleep", "hazirda_beklet": "cmd_hibernate",
            "kilitle": "cmd_lock", "oturumu_kapat": "cmd_logout",
            "ekrani_kapat": "cmd_turn_off_screen", "cop_kutusunu_bosalt": "cmd_empty_recycle_bin",

            # Ekran & Araçlar
            "ekran_goruntusu": "cmd_screenshot",
            "ekran_alintisi": "cmd_snipping_tool", "pano_gecmisi": "cmd_clipboard_history",
            "emoji_paneli": "cmd_emoji_panel", "buyutec": "cmd_magnifier",
            "ekran_klavyesi": "cmd_on_screen_keyboard",

            # Uygulamalar & Sistem Araçları
            "gorev_yoneticisi": "cmd_task_mgr", "calistir": "cmd_run_dialog",
            "komut_istemi": "cmd_cmd", "powershell": "cmd_powershell",
            "dosya_gezgini": "cmd_explorer", "not_defteri": "cmd_notepad",
            "hesap_makinesi": "cmd_calc", "paint": "cmd_paint",
            "ayarlar": "cmd_settings", "denetim_masasi": "cmd_control_panel",
            "aygit_yoneticisi": "cmd_device_manager", "ses_karistirici": "cmd_volume_mixer",
            "hizmetler": "cmd_services",

            # Tarayıcılar
            "chrome": "cmd_chrome", "firefox": "cmd_firefox", "edge": "cmd_edge",

            # Ses
            "ses_ac": "cmd_volume_up", "ses_kis": "cmd_volume_down",
            "sesi_kapat": "cmd_volume_mute", "ses_maksimum": "cmd_volume_max",
            "ses_minimum": "cmd_volume_min",

            # Medya
            "oynat_duraklat": "cmd_play_pause", "sonraki_sarki": "cmd_next_track",
            "onceki_sarki": "cmd_prev_track", "durdur": "cmd_stop",

            # Pencere & Masaüstü
            "masaustunu_goster": "cmd_show_desktop", "tum_pencereleri_kucult": "cmd_minimize_all",
            "gorev_gorunumu": "cmd_task_view", "yeni_sanal_masaustu": "cmd_new_vdesktop",
            "sonraki_masaustu": "cmd_next_vdesktop", "onceki_masaustu": "cmd_prev_vdesktop",
            "sanal_masaustu_kapat": "cmd_close_vdesktop", "sola_yasla": "cmd_snap_left",
            "saga_yasla": "cmd_snap_right", "pencereyi_buyut": "cmd_maximize_window",
            "pencereyi_kapat": "cmd_close_window", "pencere_degistir": "cmd_switch_window",

            # Tarayıcı Gezintisi
            "geri": "cmd_back", "ileri": "cmd_forward",
            "sayfayi_yenile": "cmd_refresh_page", "yeni_sekme": "cmd_new_tab",
            "sekmeyi_kapat": "cmd_close_tab", "kapatilan_sekmeyi_ac": "cmd_reopen_tab",
            "gizli_pencere": "cmd_incognito",

            # Hızlı Erişim
            "bu_bilgisayar": "cmd_this_pc", "indirilenler": "cmd_downloads",
            "belgelerim": "cmd_documents", "resimlerim": "cmd_pictures",
            "muziklerim": "cmd_music", "videolarim": "cmd_videos",
            "masaustu": "cmd_desktop_folder", "geri_donusum_kutusu": "cmd_recycle_bin",

            # Metin & Düzenleme
            "kopyala": "cmd_copy", "kes": "cmd_cut", "yapistir": "cmd_paste",
            "tumunu_sec": "cmd_select_all", "geri_al": "cmd_undo",
            "yeniden_yap": "cmd_redo", "bul": "cmd_find",
            "kaydet": "cmd_save", "yazdir": "cmd_print",
        }
        # simge ayrı çizilir (command_icons.command_glyph); burada yalnızca adı
        if cmd_value in cmd_keys:
            return t(cmd_keys[cmd_value], self.lang)
        return cmd_value or ""

    def load_hotkeys(self, keep_row: int | None = None, keep_key: str | None = None, settings: dict | None = None):
        """Kısayol listesini yeniden kurar. Seçim kimlikle korunur (keep_key ya da önceden seçili kartın kimliği; dosya
        bu arada değiştiyse de aynı öğe seçili kalır), bulunamazsa satırla. settings: izleyicinin katı okuduğu ayarlar."""
        current = self.hotkeys_list.selected_index()
        if current < 0:
            current = getattr(self, '_selected_hotkey_row', 0)
        if keep_key is None and keep_row is None:
            keep_key = self._shown_key("hotkey", current)
        if settings is None:
            settings = self.settings_manager.load_settings()
        hotkeys = settings.get('hotkeys', [])
        keys = [item_key('hotkeys', h) for h in hotkeys]
        if not hasattr(self, '_shown_keys'):
            self._shown_keys = {}
        self._shown_keys["hotkey"] = keys

        # actions on an entry only make sense once there is one
        self._set_toolbar_has_items("hotkey", bool(hotkeys))

        active_count = sum(1 for h in hotkeys if h.get('enabled', True))
        self.hotkey_summary.setText(t("summary_hotkeys", self.lang).format(n=len(hotkeys), a=active_count))
        self.hotkey_summary.setVisible(bool(hotkeys))

        if not hotkeys:
            empty_msg = t("empty_hotkeys", self.lang)
            self.hotkeys_list.show_empty(empty_msg, t("btn_short_add", self.lang), self.add_hotkey, "keyboard")
            self._selected_hotkey_row = -1
            self._update_toolbar_state("hotkey")
            return

        cards = []
        for hotkey in hotkeys:
            card = HotkeyCard()
            type_label = self.get_action_type_turkish(hotkey['action_type'])
            chip_glyph = ACTION_GLYPHS.get(hotkey['action_type'], "gear")
            detail_glyph = ""
            is_rich = bool(hotkey.get('is_rich', False) and hotkey['action_type'] == 'text')
            is_secret = hotkey['action_type'] == 'text' and is_secret_record(hotkey)
            if is_secret:
                type_label, chip_glyph = t('chip_secret', self.lang), ACTION_GLYPHS["secret"]
            elif is_rich:
                type_label, chip_glyph = t('chip_rich_expansion', self.lang), ACTION_GLYPHS["rich"]
            value = hotkey.get('action_value', '')
            if is_secret:
                primary = t("secret_mask", self.lang)
            elif hotkey['action_type'] == 'command':
                primary = self._format_command_display(value)
                detail_glyph = command_glyph(value)
            elif hotkey['action_type'] == 'open_url':
                primary = self._site_label(value) or value
            else:
                primary = self._short_value(value, 48) or value
            card.set_data(
                hotkey['shortcut'],
                type_label,
                primary,
                hotkey.get('enabled', True),
                is_rich=is_rich,
                state_text=t("state_active" if hotkey.get('enabled', True) else "state_passive", self.lang),
                chip_glyph=chip_glyph,
                detail_glyph=detail_glyph,
            )
            cards.append(card)
        select_row = self._restore_selection("hotkey", keys, keep_row, keep_key, current)
        if select_row < 0:
            select_row = 0
        self.hotkeys_list.set_cards(cards, select_row=select_row)
        self._selected_hotkey_row = select_row
        self._enable_mouse_tracking(self.hotkeys_list)
    
    def _expansion_plain_text(self, exp: dict) -> str:
        repl = exp['replacement']
        if exp.get('is_rich', False):
            from PyQt6.QtGui import QTextDocument
            doc = QTextDocument()
            doc.setHtml(repl)
            repl = doc.toPlainText()
        return repl

    def load_expansions(self, keep_row: int | None = None, keep_key: str | None = None, settings: dict | None = None):
        """Genişletme listesini yeniden kurar; seçim load_hotkeys'teki gibi kimlikle korunur."""
        current = self.expansions_list.selected_index()
        if current < 0:
            current = getattr(self, '_selected_expansion_row', 0)
        if keep_key is None and keep_row is None:
            keep_key = self._shown_key("exp", current)
        if settings is None:
            settings = self.settings_manager.load_settings()
        expansions = settings.get('expansions', [])
        keys = [item_key('expansions', e) for e in expansions]
        if not hasattr(self, '_shown_keys'):
            self._shown_keys = {}
        self._shown_keys["exp"] = keys

        self._set_toolbar_has_items("exp", bool(expansions))

        active_count = sum(1 for e in expansions if e.get('enabled', True))
        self.exp_summary.setText(t("summary_expansions", self.lang).format(n=len(expansions), a=active_count))
        self.exp_summary.setVisible(bool(expansions))

        if not expansions:
            empty_msg = t("empty_expansions", self.lang)
            self.expansions_list.show_empty(empty_msg, t("btn_exp_add", self.lang), self.add_expansion, "text")
            self._selected_expansion_row = -1
            self._update_toolbar_state("exp")
            return

        base_chip = t('chip_expansion', self.lang)
        rich_chip = t('chip_rich_expansion', self.lang)
        secret_chip = t('chip_secret', self.lang)
        cards = []
        for exp in expansions:
            card = ExpansionCard()
            is_rich = bool(exp.get('is_rich', False))
            is_secret = is_secret_record(exp)
            card.set_data(
                exp['trigger'],
                secret_chip if is_secret else (rich_chip if is_rich else base_chip),
                t("secret_mask", self.lang) if is_secret else self._short_value(self._expansion_plain_text(exp), 64),
                exp.get('enabled', True),
                is_rich=is_rich,
                state_text=t("state_active" if exp.get('enabled', True) else "state_passive", self.lang),
                chip_glyph=ACTION_GLYPHS["secret" if is_secret else ("rich" if is_rich else "expansion")],
            )
            cards.append(card)
        select_row = self._restore_selection("exp", keys, keep_row, keep_key, current)
        if select_row < 0:
            select_row = 0
        self.expansions_list.set_cards(cards, select_row=select_row)
        self._selected_expansion_row = select_row
        self._enable_mouse_tracking(self.expansions_list)
    
    def _on_hotkeys_reordered(self, old_row: int, new_row: int):
        """Kart sürüklenip bırakıldı: sıra kaydedilir (kısayolların çalışması sıradan bağımsız). Dosyadaki liste
        gösterilenle uyuşmuyorsa (bu arada komut satırı değiştirdi) hiçbir şey taşınmaz, liste yenilenir."""
        self._reorder("hotkey", old_row, new_row)

    def _on_expansions_reordered(self, old_row: int, new_row: int):
        self._reorder("exp", old_row, new_row)

    def _reorder(self, prefix: str, old_row: int, new_row: int):
        move = self.settings_manager.move_hotkey if prefix == "hotkey" else self.settings_manager.move_expansion
        load = self.load_hotkeys if prefix == "hotkey" else self.load_expansions
        expect = (self._shown_key(prefix, old_row), self._shown_key(prefix, new_row))
        if move(old_row, new_row, expect=expect) is False and old_row != new_row:
            _feedback(self, t("list_changed", self.lang), "error")
            load()
            return
        load(keep_row=new_row)

    def add_hotkey(self):
        dialog = HotkeyDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            data = dialog.get_data()
            
            if not data['shortcut'] or not data['action_value']:
                MessageBox.warning(self, t("invalid_input", self.lang), t("fill_all_fields", self.lang))
                return
            
            self.settings_manager.add_hotkey(
                data['shortcut'], data['action_type'],
                data['action_value'], data['enabled'],
                data.get('is_rich', False), is_secret=data.get('is_secret', False)
            )
            
            if data['enabled']:
                self.hotkey_manager.add_hotkey(
                    data['shortcut'], data['action_type'], data['action_value'],
                    data.get('is_rich', False), secret=data.get('is_secret', False)
                )
            
            key = item_key('hotkeys', data)
            self.load_hotkeys(keep_key=key)
            row = self._row_of("hotkey", key, last=True)   # yeni kayıt sona eklendi
            self.hotkeys_list.setCurrentRow(row)
            self._reveal_row("hotkey", row)
            _feedback(self, t("hotkey_added", self.lang).format(format_shortcut_for_display(data['shortcut'])))
    
    def edit_hotkey(self, row=None, key=None):
        found = self._fresh_item("hotkey", row, key)
        if found is None:
            return   # seçim yok (düğmeler pasif) ya da öğe bu arada silindi: diyalog açılmaz
        key, row, hotkey = found
        
        dialog = HotkeyDialog(self, hotkey)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            new_data = dialog.get_data()
            label = format_shortcut_for_display(hotkey['shortcut'])
            
            # Diyalog açıkken öğe başka yerden (komut satırı) silindiyse kayıt yapılmaz, kısayol da kurulmaz
            if self.settings_manager.update_hotkey(hotkey['shortcut'], new_data) is False:
                self.hotkey_manager.remove_hotkey(hotkey['shortcut'])
                _feedback(self, t("edit_conflict", self.lang).format(label), "error")
                self.load_hotkeys()
                return
            self.hotkey_manager.remove_hotkey(hotkey['shortcut'])
            
            if new_data['enabled']:
                self.hotkey_manager.add_hotkey(
                    new_data['shortcut'], new_data['action_type'], new_data['action_value'],
                    new_data.get('is_rich', False), secret=new_data.get('is_secret', False)
                )
            
            self.load_hotkeys(keep_row=row, keep_key=item_key('hotkeys', new_data))
            _feedback(self, t("hotkey_updated", self.lang).format(format_shortcut_for_display(new_data['shortcut'])))
    
    def delete_hotkey(self, row=None, key=None):
        found = self._fresh_item("hotkey", row, key)
        if found is None:
            return   # seçim yok (düğmeler pasif) ya da öğe bu arada silindi
        key, row, hotkey = found
        
        # Onay sorusu yok: silme hemen yapılır, güvenlik ağı bildirimdeki "Geri Al"dır.
        self.hotkey_manager.remove_hotkey(hotkey['shortcut'])
        self.settings_manager.remove_hotkey(hotkey['shortcut'])

        self.load_hotkeys()
        # "Geri Al": kayıt (gizli değer dahil, yalnızca bellekte) birkaç saniye tutulur, eski yerine geri konur
        _feedback(self, t("hotkey_deleted", self.lang).format(format_shortcut_for_display(hotkey['shortcut'])),
                  "info", t("toast_undo", self.lang), lambda h=hotkey, r=row: self._restore_hotkey(h, r))

    def _restore_hotkey(self, hotkey: dict, row: int):
        """Silinen kısayolu eski sırasına geri koyar (bu arada aynı kısayol yeniden eklendiyse dokunmaz)."""
        label = format_shortcut_for_display(hotkey.get('shortcut', ''))
        if any(h.get('shortcut') == hotkey.get('shortcut') for h in self.settings_manager.load_settings().get('hotkeys', [])):
            _feedback(self, t("restore_conflict", self.lang).format(label), "error")
            return
        with self.settings_manager.transaction() as settings:
            items = settings['hotkeys']
            row = max(0, min(row, len(items)))
            items.insert(row, hotkey)
        if hotkey.get('enabled', True) and not is_locked_secret(hotkey):
            self.hotkey_manager.add_hotkey(
                hotkey['shortcut'], hotkey['action_type'], hotkey['action_value'],
                hotkey.get('is_rich', False), secret=is_secret_record(hotkey)
            )
        key = item_key('hotkeys', hotkey)
        self.load_hotkeys(keep_row=row, keep_key=key)
        self._reveal_row("hotkey", row if self._shown_key("hotkey", row) == key else self._row_of("hotkey", key))
        _feedback(self, t("hotkey_restored", self.lang).format(label))
    
    def toggle_hotkey(self, row=None, key=None):
        target = self._target("hotkey", row, key)
        if target is None:
            return   # seçim yok: düğmeler pasif, diyalog açılmaz
        key, hint = target

        try:
            with self.settings_manager.transaction() as settings:
                index = self._locate("hotkey", settings['hotkeys'], key, hint)
                if index < 0:
                    raise _ItemGone()   # kaydetmeden çık
                hotkey = settings['hotkeys'][index]
                hotkey['enabled'] = not hotkey.get('enabled', True)
        except _ItemGone:
            self._item_gone("hotkey", key)
            return

        if hotkey['enabled']:
            if not is_locked_secret(hotkey):
                self.hotkey_manager.add_hotkey(
                    hotkey['shortcut'], hotkey['action_type'], hotkey['action_value'],
                    hotkey.get('is_rich', False), secret=is_secret_record(hotkey)
                )
            _feedback(self, t("hotkey_enabled", self.lang).format(format_shortcut_for_display(hotkey['shortcut'])))
        else:
            self.hotkey_manager.remove_hotkey(hotkey['shortcut'])
            _feedback(self, t("hotkey_disabled", self.lang).format(format_shortcut_for_display(hotkey['shortcut'])), "info")

        self.load_hotkeys(keep_row=index, keep_key=key)
    
    def add_expansion(self):
        dialog = ExpansionDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            data = dialog.get_data()
            
            if not data['trigger'] or not data['replacement']:
                MessageBox.warning(self, t("invalid_input", self.lang), t("fill_all_fields", self.lang))
                return
            
            self.settings_manager.add_expansion(
                data['trigger'], data['replacement'], data['enabled'],
                data.get('is_rich', False), is_secret=data.get('is_secret', False),
                adapt_case=data.get('case') == 'adapt', immediate=data.get('immediate') is True,
                dynamic=data.get('dynamic') is True,
            )
            
            if data['enabled']:
                self._register_expansion(data)
            
            key = item_key('expansions', data)
            self.load_expansions(keep_key=key)
            row = self._row_of("exp", key, last=True)   # yeni kayıt sona eklendi
            self.expansions_list.setCurrentRow(row)
            self._reveal_row("exp", row)
            _feedback(self, t("expansion_added", self.lang).format(data['trigger']))
    
    def edit_expansion(self, row=None, key=None):
        found = self._fresh_item("exp", row, key)
        if found is None:
            return   # seçim yok (düğmeler pasif) ya da öğe bu arada silindi: diyalog açılmaz
        key, row, exp = found
        
        dialog = ExpansionDialog(self, exp)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            new_data = dialog.get_data()
            
            # Diyalog açıkken öğe başka yerden (komut satırı) silindiyse kayıt yapılmaz, genişletme de kurulmaz
            if self.settings_manager.update_expansion(exp['trigger'], new_data) is False:
                self.hotkey_manager.remove_expansion(exp['trigger'])
                _feedback(self, t("edit_conflict", self.lang).format(exp['trigger']), "error")
                self.load_expansions()
                return
            self.hotkey_manager.remove_expansion(exp['trigger'])
            
            if new_data['enabled']:
                self._register_expansion(new_data)
            
            self.load_expansions(keep_row=row, keep_key=item_key('expansions', new_data))
            _feedback(self, t("expansion_updated", self.lang).format(new_data['trigger']))
    
    def _register_expansion(self, record: dict) -> None:
        """Kaydı kısayol yöneticisine ekler; seçenekleri (harf uyumu, boşluk beklemeden, değişkenler) yalnızca açıksa
        iletilir (seçeneksiz kayıt eskisi gibi kurulur)."""
        options = expansion_options(record)
        args = (record['trigger'], record['replacement'], record.get('is_rich', False))
        if options.is_default:
            self.hotkey_manager.add_expansion(*args)
        else:
            self.hotkey_manager.add_expansion(*args, options=options)

    def delete_expansion(self, row=None, key=None):
        found = self._fresh_item("exp", row, key)
        if found is None:
            return   # seçim yok (düğmeler pasif) ya da öğe bu arada silindi
        key, row, exp = found
        
        # Onay sorusu yok: silme hemen yapılır, güvenlik ağı bildirimdeki "Geri Al"dır.
        self.hotkey_manager.remove_expansion(exp['trigger'])
        self.settings_manager.remove_expansion(exp['trigger'])

        self.load_expansions()
        _feedback(self, t("expansion_deleted", self.lang).format(exp['trigger']),
                  "info", t("toast_undo", self.lang), lambda e=exp, r=row: self._restore_expansion(e, r))

    def _restore_expansion(self, exp: dict, row: int):
        """Silinen genişletmeyi eski sırasına geri koyar (bu arada aynı tetikleyici yeniden eklendiyse dokunmaz)."""
        trigger = exp.get('trigger', '')
        if any(e.get('trigger') == trigger for e in self.settings_manager.load_settings().get('expansions', [])):
            _feedback(self, t("restore_conflict", self.lang).format(trigger), "error")
            return
        with self.settings_manager.transaction() as settings:
            items = settings['expansions']
            row = max(0, min(row, len(items)))
            items.insert(row, exp)
        if exp.get('enabled', True) and not is_locked_secret(exp):
            self._register_expansion(exp)
        key = item_key('expansions', exp)
        self.load_expansions(keep_row=row, keep_key=key)
        self._reveal_row("exp", row if self._shown_key("exp", row) == key else self._row_of("exp", key))
        _feedback(self, t("expansion_restored", self.lang).format(trigger))
    
    def toggle_expansion(self, row=None, key=None):
        target = self._target("exp", row, key)
        if target is None:
            return   # seçim yok: düğmeler pasif, diyalog açılmaz
        key, hint = target

        try:
            with self.settings_manager.transaction() as settings:
                index = self._locate("exp", settings['expansions'], key, hint)
                if index < 0:
                    raise _ItemGone()   # kaydetmeden çık
                exp = settings['expansions'][index]
                exp['enabled'] = not exp.get('enabled', True)
        except _ItemGone:
            self._item_gone("exp", key)
            return

        if exp['enabled']:
            if not is_locked_secret(exp):
                self._register_expansion(exp)
            _feedback(self, t("expansion_enabled", self.lang).format(exp['trigger']))
        else:
            self.hotkey_manager.remove_expansion(exp['trigger'])
            _feedback(self, t("expansion_disabled", self.lang).format(exp['trigger']), "info")

        self.load_expansions(keep_row=index, keep_key=key)
    
    def toggle_current_item(self):
        """Mevcut tab'a göre toggle"""
        if self.tabs.currentIndex() == 0:
            self.toggle_hotkey()
        elif self.tabs.currentIndex() == 1:
            self.toggle_expansion()

    # ------------------------------------------------------------------ kartın sağ tık menüsü
    def _card_record(self, prefix: str, row: int, key: str | None = None):
        """`row` sırasında gösterilen kartın (ya da `key` kimliğinin) o anki dosyadaki kaydı: (kimlik, kayıt). Kart yoksa
        None; öğe bu arada dosyadan silindiyse uyarı gösterilir, liste yenilenir ve None döner."""
        if key is None and self._shown_key(prefix, row) is None:
            return None
        found = self._fresh_item(prefix, row, key)
        return None if found is None else (found[0], found[2])

    def card_menu(self, prefix: str, row: int) -> QMenu | None:
        """Kartın menüsü: Düzenle · Pasif Yap / Aktif Yap · Kopyala · — · Sil.

        Eylemler araç çubuğu, çift tık ve Delete tuşuyla aynı yöntemlere gider (silme onay sormaz; "Geri Al" vardır). Gizli öğe de
        kopyalanır ama pano geçmişine / buluta girmez ve SECRET_CLIPBOARD_MS sonra panodan silinir (copy_item);
        bu bilgisayarda açılamayan (kilitli) gizli öğede kopyalanacak değer yoktur: Kopyala pasif kalır.

        Eylemler kartın kimliğini (menü açılırken alınan) taşır: menü açıkken dosya değişip liste yeniden yüklense de
        menünün açıldığı öğeye gider; öğe silindiyse hiçbir şey yapılmaz."""
        found = self._card_record(prefix, row)
        if found is None:
            return None
        key, record = found
        if prefix == "hotkey":
            edit, toggle, delete = self.edit_hotkey, self.toggle_hotkey, self.delete_hotkey
        else:
            edit, toggle, delete = self.edit_expansion, self.toggle_expansion, self.delete_expansion
        menu = QMenu(self)
        menu.setObjectName("card_menu")
        menu.setToolTipsVisible(True)
        menu.addAction(menu_icon("rename"), strip_symbols(t("btn_edit", self.lang))).triggered.connect(
            lambda *_: edit(row, key=key))
        state_key = "card_disable" if record.get('enabled', True) else "card_enable"
        menu.addAction(menu_icon("bolt"), t(state_key, self.lang)).triggered.connect(lambda *_: toggle(row, key=key))
        copy_action = menu.addAction(menu_icon("copy"), t("card_copy", self.lang))
        if is_locked_secret(record):
            copy_action.setEnabled(False)
            copy_action.setToolTip(t("card_copy_locked_tip", self.lang))
        else:
            if is_secret_record(record):
                copy_action.setToolTip(t("card_copy_secret_tip", self.lang))
            copy_action.triggered.connect(lambda *_: self.copy_item(prefix, row, key=key))
        menu.addSeparator()
        menu.addAction(menu_icon("trash"), strip_symbols(t("btn_delete", self.lang))).triggered.connect(
            lambda *_: delete(row, key=key))
        return menu

    def _show_card_menu(self, prefix: str, row: int, global_pos):
        menu = self.card_menu(prefix, row)
        if menu is None:
            return
        listing = self._list_for(prefix)
        card = listing.card_at(row)
        try:
            menu.exec(global_pos)
        finally:
            menu.deleteLater()
        if card is not None and listing.card_at(row) is card:
            settle_hover(card)  # menü fareyi tuttu: dışarı tıklanıp kapanınca kart üzerine gelinmiş gibi kalmasın

    def copy_item(self, prefix: str, row: int, key: str | None = None) -> bool:
        """Kartın içeriğini (kartta kısaltılmış görünenin tamamı) panoya kopyalar; biçimli metin biçimiyle gider.
        Bildirimde yalnızca kısayol / tetikleyici adı olur, içerik olmaz.

        Gizli öğe düz metin olarak, gizlilik işaretleriyle gider (Win+V geçmişi, bulut panosu ve pano izleyen
        programlar almaz) ve SECRET_CLIPBOARD_MS sonra, pano hâlâ onu tutuyorsa silinir; uygulama kapanırken de.
        Kilitli (bu bilgisayarda açılamayan) gizli öğenin değeri yoktur: kopyalanmaz. Öğe kimliğiyle bulunur (bkz. card_menu)."""
        found = self._card_record(prefix, row, key)
        if found is None:
            return False
        record = found[1]
        if is_locked_secret(record):
            return False
        if is_secret_record(record):
            name = (format_shortcut_for_display(record.get('shortcut', '')) if prefix == "hotkey"
                    else record.get('trigger', ''))
            value = record.get('action_value' if prefix == "hotkey" else 'replacement', '') or ''
            token = uuid.uuid4().hex.encode("ascii")
            mime = private_mime_data(value)
            mime.setData(SECRET_MARKER_FORMAT, token)  # silerken "pano hâlâ bu kopyayı mı tutuyor" diye bakılır
            QApplication.clipboard().setMimeData(mime)
            self._arm_secret_clipboard_clear(token)
            _feedback(self, t("secret_copied", self.lang).format(name, SECRET_CLIPBOARD_MS // 1000))
            return True
        if prefix == "hotkey":
            value = record.get('action_value', '') or ''
            if record.get('action_type') == 'command':
                value = self._format_command_display(value)
            rich = bool(record.get('is_rich', False) and record.get('action_type') == 'text')
            message = t("hotkey_copied", self.lang).format(format_shortcut_for_display(record.get('shortcut', '')))
        else:
            value = record.get('replacement', '') or ''
            rich = bool(record.get('is_rich', False))
            message = t("expansion_copied", self.lang).format(record.get('trigger', ''))
        mime = QMimeData()
        if rich:
            mime.setHtml(value)
            mime.setText(self._expansion_plain_text({'replacement': value, 'is_rich': True}))
        else:
            mime.setText(value)
        QApplication.clipboard().setMimeData(mime)
        _feedback(self, message)
        return True

    def _arm_secret_clipboard_clear(self, token: bytes) -> None:
        """Gizli kopyayı SECRET_CLIPBOARD_MS sonra panodan kaldırır (yeni bir gizli kopya süreyi baştan başlatır)."""
        timer = getattr(self, "_secret_clip_timer", None)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self.clear_secret_clipboard)
            self._secret_clip_timer = timer
            app = QApplication.instance()
            if app is not None:  # süre dolmadan çıkılırsa gizli değer panoda kalmasın
                app.aboutToQuit.connect(self.clear_secret_clipboard)
        self._secret_clip_token = token
        timer.start(SECRET_CLIPBOARD_MS)

    def clear_secret_clipboard(self) -> bool:
        """Bekleyen gizli kopyayı panodan siler; pano artık o kopyayı tutmuyorsa (arada FlexiKey'den ya da başka bir
        programdan bir şey kopyalandı) dokunmaz. Silindiyse True."""
        pending = getattr(self, "_secret_clip_token", None)
        if pending is None:
            return False
        self._secret_clip_token = None
        timer = getattr(self, "_secret_clip_timer", None)
        if timer is not None:
            timer.stop()
        clipboard = QApplication.clipboard()
        current = clipboard.mimeData()
        if current is None or bytes(current.data(SECRET_MARKER_FORMAT)) != pending:
            return False
        clipboard.clear()
        return True

    def apply_theme(self, theme_name):
        """Tema uygula ve kaydet"""
        with self.settings_manager.transaction() as settings:
            settings['theme'] = theme_name

        accent = settings.get('accent', DEFAULT_ACCENT)
        if theme_name == 'system':
            is_dark = is_windows_dark_mode()
            target = 'dark' if is_dark else 'light'
        else:
            target = 'dark' if 'dark' in theme_name else 'light'
        
        self.theme_manager.set_theme(target, accent)
        self._sync_theme_menu()
        if hasattr(self, 'tray_manager') and self.tray_manager:
            self.tray_manager.update_theme_menu()

    def apply_language(self, lang_choice: str):
        """Dil tercihini kaydet ve arayüzü yenile."""
        with self.settings_manager.transaction() as settings:
            settings['language'] = lang_choice
        self.lang = get_active_language(settings)
        if hasattr(self, 'notification_manager') and self.notification_manager:
            self.notification_manager.set_language(self.lang)
        if hasattr(self, 'hotkey_manager') and self.hotkey_manager:
            self.hotkey_manager.set_language(self.lang)
        self._sync_language_menu()
        self._retranslate_ui()

    def _sync_theme_menu(self):
        if not hasattr(self, 'theme_system_act'):
            return
        theme = self.settings_manager.load_settings().get('theme', 'system')
        is_system = theme == 'system'
        is_dark = ('dark' in theme) and not is_system
        is_light = ('light' in theme) and not is_system
        items = (
            (self.theme_system_act, is_system, t("theme_system", self.lang), create_theme_system_icon),
            (self.theme_dark_act, is_dark, t("theme_dark", self.lang), create_theme_dark_icon),
            (self.theme_light_act, is_light, t("theme_light", self.lang), create_theme_light_icon),
        )
        for act, selected, label, icon_fn in items:
            act.setChecked(selected)
            act.setText(label)
            act.setIcon(icon_fn())

    def _populate_lang_combo(self, selected: str | None = None):
        if not hasattr(self, 'lang_combo'):
            return
        if selected is None and self.lang_combo.count():
            selected = self.lang_combo.currentData()
        self.lang_combo.blockSignals(True)
        self.lang_combo.clear()
        for code, label in language_choices(include_auto=True, lang=self.lang):
            self.lang_combo.addItem(label, code)
        if selected is not None:
            idx = self.lang_combo.findData(selected)
            if idx >= 0:
                self.lang_combo.setCurrentIndex(idx)
        self.lang_combo.blockSignals(False)

    def _sync_language_menu(self):
        if not hasattr(self, '_lang_actions'):
            return
        choice = self.settings_manager.load_settings().get('language', AUTO_LANGUAGE)
        labels = {code: label for code, label in language_choices(include_auto=True, lang=self.lang)}
        for code, act in self._lang_actions.items():
            act.setChecked(choice == code)
            act.setText(labels.get(code, code))
            act.setIcon(create_language_icon(code))
        if hasattr(self, 'lang_menu_btn'):
            self.lang_menu_btn.setText(t("language", self.lang))
            self.lang_menu_btn.setIcon(create_globe_icon())
        if hasattr(self, 'lang_menu'):
            self.lang_menu.setIcon(create_globe_icon())

    def apply_accent(self, accent_key):
        """Vurgu rengi uygula ve kaydet"""
        self.settings_manager.update(accent=accent_key)

        self.theme_manager.set_accent(accent_key)
        if hasattr(self, '_accent_actions'):
            for k, act in self._accent_actions.items():
                is_sel = (k == accent_key)
                act.setChecked(is_sel)
                spec = ACCENTS.get(k, ACCENTS[DEFAULT_ACCENT])
                act.setIcon(create_accent_swatch_icon(spec["accent"], is_selected=False))
                act.setText(spec.get("label_tr" if self.lang == "tr" else "label_en", spec["label"]))
        if hasattr(self, 'color_menu_btn'):
            spec = ACCENTS.get(accent_key, ACCENTS[DEFAULT_ACCENT])
            self.color_menu_btn.setIcon(create_accent_swatch_icon(spec["accent"]))
    
    def toggle_theme(self):
        """Ctrl+T: açık <-> koyu (o an görünen temanın tersi; "Sistem" seçiliyse de açıkça seçilmiş olur)."""
        current = self.theme_manager.get_current_theme()
        self.apply_theme('light' if current == 'dark' else 'dark')
    
    def on_theme_changed(self, theme, accent=None):
        """Tema/vurgu değiştiğinde: vurguya bağlı menü, sekme ve araç çubuğu simgeleri yeniden boyanır."""
        self._refresh_accent_icons()

    def _apply_tab_icons(self):
        """Sekme simgeleri (emoji yerine vektör, vurgu renginde)."""
        if hasattr(self, 'tabs'):
            self.tabs.setTabIcon(0, toolbar_icon("keyboard", accent_hex(), 16))
            self.tabs.setTabIcon(1, toolbar_icon("textdoc", accent_hex(), 16))

    def _refresh_accent_icons(self):
        """Seçili vurgu rengine göre başlık menüsü / eylem / sekme simgelerini yeniler (sabit renk yok)."""
        for name, make in (('file_menu_btn', create_keyboard_icon), ('theme_menu_btn', create_theme_system_icon),
                           ('lang_menu_btn', create_globe_icon), ('settings_menu_btn', create_settings_gear_icon)):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.setIcon(make())
        # menü eylemleri: renkli anlam simgeleri (mavi/gök aileden olanlar vurguyu izler)
        for name, icon in (('new_hotkey_action', 'add'), ('new_expansion_action', 'rename'), ('exit_action', 'exit'),
                           ('settings_action', 'settings'), ('help_action', 'guide'), ('about_action', 'info')):
            action = getattr(self, name, None)
            if action is not None:
                action.setIcon(menu_icon(icon))
        self._apply_tab_icons()
        if hasattr(self, 'theme_system_act'):
            self._sync_theme_menu()
        if hasattr(self, '_lang_actions'):
            self._sync_language_menu()
    
    # Sonucu zaten ekranda görünen kısayollar: metin yazıldı, adres / dosya / program açıldı. Bunlara her seferinde
    # balon çıkması gürültüydü (bildirimler varsayılan açık); hatalar ve sonucu görünmeyen komutlar bildirilir.
    VISIBLE_RESULT_ACTIONS = frozenset({'text', 'open_url', 'open_file', 'run_program'})

    def on_action_executed(self, action_type, description):
        self.last_activity = time.monotonic()  # otomatik güncelleme "kullanılmıyor" ölçütü
        if action_type == 'error':
            self.notification_manager.error(description)
        elif action_type not in self.VISIBLE_RESULT_ACTIONS:
            self.notification_manager.info(description, title=t("notif_action_done", self.lang))
    
    def reload_settings(self):
        # Sadece kısayolları temizle (genişletmeleri değil!)
        self.hotkey_manager.clear_all()
        self.hotkeys_suspended = False   # tepsideki "Tüm Kısayolları Devre Dışı Bırak" burada sona erer
        
        self.load_data()
        
        settings = self.settings_manager.load_settings()
        
        # Genişletmeleri temizle; kısayollar ve genişletmeler kayıt başına hata yalıtımıyla yeniden yüklenir
        self.hotkey_manager.worker.clear_expansions()
        register_saved_items(settings, self.hotkey_manager)

        self.notification_manager.success(t("settings_reloaded", self.lang))

    def reload_items(self, settings: dict | None = None):
        """Ayar dosyası dışarıdan değişti (komut satırı, elle düzenleme): kısayollar ve genişletmeler yeniden kaydedilir,
        listeler yenilenir (seçim kimlikle korunur). Tema ve dil yeniden uygulanmaz, bildirim gösterilmez (pencere yeniden
        boyanmaz). Tepsiden "Tüm Kısayolları Devre Dışı Bırak" denmişse kısayollar kapalı kalır (yalnızca genişletmeler
        yüklenir). settings: izleyicinin katı okuduğu ayarlar (dosya yeniden okunmaz; okunamayan dosya burada hiç
        kurtarılmaz/karantinaya alınmaz). Verilmezse dosya okunur."""
        if settings is None:
            settings = self.settings_manager.load_settings()
        self.hotkey_manager.clear_all()
        self.hotkey_manager.worker.clear_expansions()
        self._apply_remote_expand_setting(settings)
        suspended = getattr(self, 'hotkeys_suspended', False) is True
        register_saved_items(dict(settings, hotkeys=[]) if suspended else settings, self.hotkey_manager)
        self.load_hotkeys(settings=settings)
        self.load_expansions(settings=settings)

    def show_notice(self, notice):
        """Sunucudan gelen duyuruyu göster (kullanıcı bu duyuruyu daha önce kapattıysa gösterme)."""
        if self.settings_manager.load_settings().get('dismissed_notice', '') == notice.id:
            return
        self.notice_bar.show_notice(notice)

    def _on_notice_dismissed(self, notice_id: str):
        self.settings_manager.update(dismissed_notice=notice_id)

    def show_about(self):
        """Hakkında diyalogu"""
        # Versiyonu updater'dan al
        if self.update_checker:
            version = self.update_checker.get_current_version()
        else:
            from src.utils.updater import UpdateChecker
            version = UpdateChecker.CURRENT_VERSION
        
        MessageBox.about(
            self, t('about', self.lang),
            f"<h3>{t('about_heading', self.lang)}</h3>"
            f"<p>{t('about_version', self.lang).format(version)}</p>"
            f"<p><b>{t('about_subtitle', self.lang)}</b></p>"
            f"<p>{t('about_description', self.lang)}</p>"
            f"<p><span style='font-size: 8.5pt;'>{t('about_copyright', self.lang)}</span></p>"
            f"<p>{self._link_html()}</p>"
        )

    def _link_html(self) -> str:
        """macik.com.tr bağlantısı: rengi temanın vurgusundan (koyuda parlak, açıkta okunur derin ton)."""
        color = self.theme_manager.get_palette()["accent_text"]
        return f"<a href='https://macik.com.tr' style='color:{color}'>macik.com.tr</a>"

    def set_update_available(self, version: str = ""):
        """Bekleyen güncellemenin sürümü (boş: yok). Başlıktaki ↑ simgesi ve açık Ayarlar penceresindeki
        "Güncelle · vX" düğmesi hemen güncellenir."""
        self.update_version = version or ""
        self._sync_update_button()
        for dialog in self.findChildren(SettingsDialog):
            dialog.show_pending_update(self.update_version)

    def _sync_update_button(self):
        """Başlıktaki ↑: yalnızca güncelleme beklerken görünür; ipucu ve erişilebilir ad dile göre."""
        button = getattr(self, "update_btn", None)
        if button is None:
            return
        version = str(getattr(self, "update_version", "") or "")
        if version:
            button.setToolTip(t("update_pill_tip", self.lang).format(version=version))
            button.setAccessibleName(t("update_short", self.lang))
        if button.isHidden() == bool(version):
            button.setVisible(bool(version))
            QTimer.singleShot(0, self._fit_min_width)  # simge görününce başlık bir düğme genişler

    def _fit_min_width(self):
        """Pencere, başlık menüsü + güncelleme düğmesi sığacak genişliğin altına inemesin (İngilizce metinler daha uzun)."""
        chrome = getattr(self, 'app_chrome', None)
        layout = chrome.layout() if chrome is not None else None
        if layout is not None:
            self.setMinimumWidth(max(720, layout.minimumSize().width()))

    def show_pending_update(self):
        """Başlık çubuğu düğmesi / tepsi menüsü: güncelleme ayrıntı penceresini açtırır."""
        self.update_requested.emit()
    
    def show_help(self):
        """Kullanım Kılavuzu diyalogu"""
        help_html = (
            f"<h3>{t('help_heading', self.lang)}</h3>"
            f"<p><b>{t('help_section_hotkeys_title', self.lang)}</b><br>"
            f"{t('help_hotkeys_step1', self.lang)}<br>"
            f"{t('help_hotkeys_step2', self.lang)}<br>"
            f"{t('help_hotkeys_step3', self.lang)}<br>"
            f"{t('help_hotkeys_step4', self.lang)}</p>"
            f"<p><b>{t('help_section_expansion_title', self.lang)}</b><br>"
            f"{t('help_expansion_step1', self.lang)}<br>"
            f"{t('help_expansion_step2', self.lang)}<br>"
            f"{t('help_expansion_step3', self.lang)}<br>"
            f"{t('help_expansion_step4', self.lang)}<br>"
            f"{t('help_expansion_step5', self.lang)}<br>"
            f"{t('help_expansion_step6', self.lang)}<br>"
            f"{t('help_expansion_step7', self.lang)}</p>"
            f"<p><b>{t('help_section_shortcuts_title', self.lang)}</b><br>"
            f"{t('help_sc_add_hotkey', self.lang)}<br>"
            f"{t('help_sc_add_expansion', self.lang)}<br>"
            f"{t('help_sc_toggle_theme', self.lang)}<br>"
            f"{t('help_sc_settings', self.lang)}<br>"
            f"{t('help_sc_refresh', self.lang)}<br>"
            f"{t('help_sc_toggle', self.lang)}<br>"
            f"{t('help_sc_find', self.lang)}<br>"
            f"{t('help_sc_keys', self.lang)}<br>"
            f"{t('help_sc_guide', self.lang)}<br>"
            f"{t('help_sc_exit', self.lang)}</p>"
            f"<p>{self._link_html()}</p>"
        )
        MessageBox.about(self, t("help_title", self.lang), help_html)
    
    def export_settings(self):
        """Ayarları dışa aktar"""
        try:
            # Seçim dialog'u göster
            dialog = ImportExportDialog(self, is_export=True)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            
            options = dialog.get_selected_options()
            
            # Hiçbir şey seçilmemişse uyar
            if not any(options.values()):
                MessageBox.warning(
                    self,
                    t("warning", self.lang),
                    t("select_category", self.lang)
                )
                return
            
            from datetime import datetime
            
            # Dosya seç dialog'u
            file_path, _ = QFileDialog.getSaveFileName(
                self,
                t("ie_export_title", self.lang),
                t("export_filename", self.lang).format(datetime.now().strftime('%Y%m%d_%H%M%S')),
                t("json_files", self.lang)
            )
            
            if not file_path:
                return
            
            # Mevcut ayarları yükle
            settings = self.settings_manager.load_settings()
            
            # Gizli (parola) öğeler: değerleri dosyada açık yazılacağı için önce sorulur
            chosen = []
            if options['hotkeys']:
                chosen += settings.get('hotkeys', [])
            if options['expansions']:
                chosen += settings.get('expansions', [])
            include_secrets = False
            secrets = secret_count(chosen)
            if secrets:
                reply = MessageBox.question(
                    self, t("export_secret_title", self.lang),
                    t("export_secret_ask", self.lang).format(secrets),
                )
                include_secrets = reply == MessageBox.StandardButton.Yes

            # Seçilen ayarları filtrele
            filtered_settings = {}

            if options['hotkeys']:
                filtered_settings['hotkeys'] = exportable_records(settings.get('hotkeys', []), include_secrets)
            if options['expansions']:
                filtered_settings['expansions'] = exportable_records(settings.get('expansions', []), include_secrets)
            if options['theme']:
                filtered_settings['theme'] = settings.get('theme', 'system')
            if options['behavior']:
                filtered_settings['start_minimized'] = settings.get('start_minimized', DEFAULT_SETTINGS['start_minimized'])
                filtered_settings['show_notifications'] = settings.get('show_notifications', DEFAULT_SETTINGS['show_notifications'])
                filtered_settings['expand_in_remote_windows'] = settings.get(
                    'expand_in_remote_windows', DEFAULT_SETTINGS['expand_in_remote_windows'])
                filtered_settings['excluded_apps'] = list(settings.get('excluded_apps') or [])
                filtered_settings['search_hotkey'] = settings.get('search_hotkey', DEFAULT_SETTINGS['search_hotkey'])
            if options['update']:
                filtered_settings['update_url'] = settings.get('update_url', '')
                filtered_settings['auto_update_check'] = settings.get('auto_update_check', True)
                filtered_settings['auto_update_install'] = settings.get('auto_update_install', True)
                filtered_settings['last_update_check'] = settings.get('last_update_check', None)
            
            # Dosyaya atomik kaydet (yarım dosya / var olan dışa aktarmanın bozulması olmaz)
            from src.utils.helpers import atomic_write_json
            atomic_write_json(file_path, filtered_settings)

            # Başarı: pencere içi kısa bildirim + "Klasörü Aç" (dosyayı Gezgin'de seçili gösterir)
            _feedback(self, t("export_done_toast", self.lang).format(os.path.basename(file_path)), "success",
                      t("open_folder", self.lang), lambda path=file_path: _open_containing_folder(path),
                      duration_ms=7000)
        except Exception as e:
            MessageBox.critical(
                self,
                t("error", self.lang),
                f"{t('export_error', self.lang)}:\n{str(e)}"
            )
    
    def import_settings(self):
        """Ayarları içe aktar"""
        import json
        try:
            # Dosya seç dialog'u
            file_path, _ = QFileDialog.getOpenFileName(
                self,
                t("ie_import_title", self.lang),
                "",
                t("json_files", self.lang)
            )
            
            if not file_path:
                return
            
            # Dosyayı oku (Not Defteri'nin BOM'una toleranslı)
            with open(file_path, 'r', encoding='utf-8-sig') as f:
                imported_settings = json.load(f)
            
            # Seçim dialog'u göster
            dialog = ImportExportDialog(self, is_export=False)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            
            options = dialog.get_selected_options()
            
            # Hiçbir şey seçilmemişse uyar
            if not any(options.values()):
                MessageBox.warning(
                    self,
                    t("warning", self.lang),
                    t("select_category", self.lang)
                )
                return
            
            # Kayıtları doğrula (geçersiz/bilinmeyen eylem türleri elenir) ve eylem önizlemesi hazırla
            from src.utils.settings_manager import prepare_import
            from src.core.action_policy import build_import_preview
            plan = prepare_import(imported_settings, options)
            
            # Onay al - Türkçe kategori isimleriyle
            selected_categories = [k for k, v in options.items() if v]
            selected_items_turkish = [self.get_category_name_turkish(cat) for cat in selected_categories]
            
            info_lines = []
            detail_lines = []
            risky = 0
            if 'hotkeys' in plan['updates'] or 'expansions' in plan['updates']:
                info_lines.append(t("import_preview_summary", self.lang).format(
                    len(plan['hotkeys']), len(plan['expansions'])))
            skipped = len(plan['dropped_hotkeys']) + len(plan['dropped_expansions'])
            if skipped:
                info_lines.append(t("import_preview_skipped", self.lang).format(skipped))
                detail_lines.extend(
                    f"✖ #{index}: {reason}"
                    for index, reason in plan['dropped_hotkeys'] + plan['dropped_expansions'])
            if plan['rejected']:
                info_lines.append(t("import_preview_rejected", self.lang).format(', '.join(plan['rejected'])))
            foreign = plan.get('dropped_secrets') or []
            if foreign:   # ham config.json: başka hesapta/bilgisayarda şifrelenmiş gizli değerler (açılamaz, atlanır)
                info_lines.append(t("import_preview_foreign_secrets", self.lang).format(len(foreign)))
                detail_lines.extend(
                    f"✖ #{item['index']} {item['name']}: {t('import_secret_other_account', self.lang)}"
                    for item in foreign if item.get('reason') == SECRET_FROM_OTHER_ACCOUNT)
            if plan['hotkeys']:
                preview = build_import_preview(plan['hotkeys'], self.lang)
                risky = preview['risky']
                if risky:
                    info_lines.append(t("import_preview_risky", self.lang).format(risky))
                shown = preview['lines'][:12]
                info_lines.append(t("import_preview_list_header", self.lang))
                info_lines.extend(shown)
                if len(preview['lines']) > len(shown):
                    info_lines.append(t("import_preview_more", self.lang).format(len(preview['lines']) - len(shown)))
                detail_lines = preview['lines'] + detail_lines
            if 'update_url' in plan['updates'] and plan['updates']['update_url']:
                info_lines.append(t("import_preview_update_url", self.lang).format(plan['updates']['update_url']))
            
            box = MessageBox(self)
            box.setIcon(MessageBox.Icon.Warning if (risky or skipped or foreign) else MessageBox.Icon.Question)
            box.setWindowTitle(t("import_confirm_title", self.lang))
            box.setText(t("import_confirm_detail", self.lang).format(', '.join(selected_items_turkish)))
            if info_lines:
                box.setInformativeText("\n".join(info_lines))
            if detail_lines:
                box.setDetailedText("\n".join(detail_lines))
            box.setStandardButtons(MessageBox.StandardButton.Yes | MessageBox.StandardButton.No)
            box.setDefaultButton(MessageBox.StandardButton.No)
            
            if box.exec() != MessageBox.StandardButton.Yes:
                return
            
            # Yalnızca doğrulanmış değerleri, kilit altında yükle-değiştir-kaydet ile uygula
            with self.settings_manager.transaction() as current_settings:
                current_settings.update(plan['updates'])
            

            # Ayarları yeniden yükle
            self.reload_settings()
            
            # Türkçe kategori isimleriyle başarı mesajı
            selected_items_turkish_final = [self.get_category_name_turkish(cat) for cat in selected_categories]
            
            self.notification_manager.success(t("import_success", self.lang))
            MessageBox.information(
                self,
                t("info", self.lang),
                t("import_done_detail", self.lang).format(', '.join(selected_items_turkish_final))
            )
        except json.JSONDecodeError:
            MessageBox.critical(
                self,
                t("error", self.lang),
                t("invalid_json_detail", self.lang)
            )
        except Exception as e:
            MessageBox.critical(
                self,
                t("error", self.lang),
                f"{t('import_error', self.lang)}:\n{str(e)}"
            )
    
    def close_app(self):
        """Uygulamayı doğrudan kapat (onaysız)"""
        save_geometry = getattr(self, 'save_window_geometry', None)
        if save_geometry is not None:
            save_geometry()
        try:
            self.hotkey_manager.stop()
        except Exception:
            pass
        
        from PyQt6.QtWidgets import QApplication
        QApplication.instance().quit()
    
    def closeEvent(self, event):
        from PyQt6.QtGui import QGuiApplication
        gui_app = QGuiApplication.instance()
        if gui_app is not None and gui_app.isSavingSession():  # Windows kapanıyor/oturum bitiyor: kapanmayı engelleme
            save_geometry = getattr(self, 'save_window_geometry', None)  # testlerdeki sahte pencerelerde yok
            if save_geometry is not None:
                save_geometry()
            self._clear_resize_cursor()
            event.accept()
            return
        self._clear_resize_cursor()
        event.ignore()
        self.hide()
        # "Tepside çalışmaya devam ediyor" bir kez söylenir (uygulama açık kaldıkça); her kapatışta balon gürültüydü.
        if not getattr(self, '_tray_hint_shown', False):
            self._tray_hint_shown = True
            self.notification_manager.info(t("running_in_tray", self.lang), title=t("notif_in_tray", self.lang))
