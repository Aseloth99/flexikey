"""Hızlı Arama ve alan doldurma pencereleri, ve onları kısayol yöneticisine bağlayan denetleyici (``SnippetUI``).

* Hızlı Arama (tepsi menüsünden ya da Ayarlar'da atanan kısayolla; kısayol varsayılan olarak kapalı): genişletmeler
  aranır, seçilen metin kullanıcının yazdığı pencereye yazılır. Kısaltmayı hatırlamak gerekmez.
* Alan doldurma: ``{{alan:Ad}}`` içeren bir genişletme tetiklenince (ya da Hızlı Arama'dan seçilince) alanlar küçük bir
  pencerede sorulur; "Yaz" ile metin doldurulup yazılır, İptal'de silinen kısaltma geri yazılır.

İki pencere de açılmadan önceki ön pencereyi saklar; kapanınca o pencere öne getirilip metin oraya yazılır
(``HotkeyManager.insert_text``). Pencereler açıkken kısaltmalar genişlemez (``set_popup_active``): kullanıcının
pencereye yazdığı metin genişlemesin.

Pencereler engellemeyen biçimde açılır (``show``): Hızlı Arama isteği işletim sisteminin kısayol iletisinin içinden
gelir; orada iç içe olay döngüsü (``exec``) açılmaz.
"""

from __future__ import annotations

import html
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence

from PyQt6.QtCore import QEvent, QObject, QRect, QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
    QSizePolicy, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from src.core import snippets
from src.core import win_focus
from src.core.hotkey_manager import FillInRequest
from src.gui.chrome_dialog import ChromeDialog
from src.gui.message_box import current_palette
from src.utils.helpers import log_error, log_info
from src.utils.locales import get_active_language, t
from src.utils.settings_manager import expansion_options, is_locked_secret, is_secret_record

ENTRY_ROLE = Qt.ItemDataRole.UserRole + 1
SECRET_MASK = "••••••••"
MAX_PREVIEW = 200


# ------------------------------------------------------------------------------------------------ arama mantığı
@dataclass(frozen=True)
class SearchEntry:
    trigger: str
    replacement: str
    is_rich: bool
    enabled: bool
    secret: bool
    dynamic: bool
    plain: str            # aranan düz metin (gizlide boş)
    preview: str = ""     # değişkenli metnin şimdiki değerlerle önizlemesi (listede gösterilir)

    @property
    def shown_text(self) -> str:
        if self.secret:
            return SECRET_MASK
        return " ".join((self.preview or self.plain).split())[:MAX_PREVIEW]


def build_entries(records: Sequence, html_to_plain: Callable[[str], str], lang: str = "tr") -> List[SearchEntry]:
    """Kayıtlı genişletmeler -> arama listesi (sırası korunur). Bu hesapta açılamayan gizli değerler listede yer almaz
    (yazılacak değer yok); kapalı genişletmeler de seçilebilir (yalnızca kendiliğinden genişlemezler). Değişkenli
    metinler listede önizlemeleriyle görünür (tarih bugünkü, alanlar köşeli parantezli adlarıyla; pano okunmaz)."""
    entries: List[SearchEntry] = []
    for record in records or ():
        if not isinstance(record, dict) or is_locked_secret(record):
            continue
        trigger, replacement = record.get("trigger"), record.get("replacement")
        if not isinstance(trigger, str) or not isinstance(replacement, str) or not trigger or not replacement:
            continue
        rich = bool(record.get("is_rich"))
        secret = is_secret_record(record)
        plain = ""
        if not secret:
            try:
                plain = html_to_plain(replacement) if rich else replacement
            except Exception:
                plain = replacement
        dynamic = expansion_options(record).dynamic
        preview = ""
        if dynamic and not secret:
            try:
                preview = snippets.preview(plain, lang)
            except Exception:
                preview = ""
        entries.append(SearchEntry(trigger, replacement, rich, record.get("enabled", True) is not False, secret,
                                   dynamic, plain, preview))
    return entries


def rank_entries(entries: Sequence[SearchEntry], query: str) -> List[SearchEntry]:
    """Aramaya uyanlar, en iyi eşleşme önce: kısaltmanın başı > kısaltmanın içi > metnin içi > (birden çok kelimede)
    her kelime bir yerde. Büyük/küçük harf ve Türkçe harf farkı gözetilmez ("imza" = "İMZA"). Gizli metinlerin
    içinde arama yapılmaz. Boş arama: hepsi, kayıtlı sırayla."""
    query = snippets.fold(query)
    if not query:
        return list(entries)
    words = query.split()
    ranked = []
    for order, entry in enumerate(entries):
        trigger = snippets.fold(entry.trigger)
        text = "" if entry.secret else snippets.fold(entry.plain + " " + entry.preview)
        if trigger.startswith(query):
            rank = (0, len(trigger))
        elif query in trigger:
            rank = (1, trigger.index(query))
        elif query in text:
            rank = (2, text.index(query))
        elif len(words) > 1 and all(word in trigger or word in text for word in words):
            rank = (3, 0)
        else:
            continue
        ranked.append((rank, order, entry))
    ranked.sort(key=lambda item: (item[0], item[1]))
    return [entry for _rank, _order, entry in ranked]


# ------------------------------------------------------------------------------------------------ ortak
def _palette(provider: Optional[Callable[[], dict]]) -> dict:
    pal = None
    if provider is not None:
        try:
            pal = provider()
        except Exception:
            pal = None
    base = current_palette()
    if isinstance(pal, dict):
        base.update({k: v for k, v in pal.items() if isinstance(v, str)})
    return base


def _present(dialog: ChromeDialog, focus_api=None, attach: bool = False) -> None:
    """Pencereyi gösterir ve öne getirir. attach=True: başka bir programa yazılırken (kısaltmayla) açılan pencere;
    Windows'un "başka programın penceresini öne alma" engeline takılmasın."""
    dialog._prepare_geometry()
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    try:
        win_focus.bring_to_front(int(dialog.winId()), api=focus_api, attach=attach)
    except Exception:
        pass


# ------------------------------------------------------------------------------------------------ alan doldurma
class FillInDialog(ChromeDialog):
    """Değişkenli metnin alanlarını sorar: her alan bir satır (seçenekliyse açılır liste). Enter "Yaz"dır."""

    def __init__(self, request: FillInRequest, lang: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.request = request
        self.lang = lang
        self.setWindowTitle(t("fill_title", lang))
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setMinimumWidth(420)
        self.editors: Dict[str, QWidget] = {}

        layout = QVBoxLayout(self.body_host)
        layout.setContentsMargins(20, 14, 20, 16)
        layout.setSpacing(12)
        name = html.unescape(request.trigger) if request.trigger else t("search_title", lang)
        self.heading = QLabel(t("fill_heading", lang).format(name))
        self.heading.setObjectName("row_desc")
        self.heading.setTextFormat(Qt.TextFormat.PlainText)
        self.heading.setWordWrap(True)
        layout.addWidget(self.heading)

        form = QFormLayout()
        form.setSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        for field in request.fields:
            label = html.unescape(field.label) if request.is_rich else field.label
            if field.choices:
                editor = QComboBox()
                editor.addItems([html.unescape(c) if request.is_rich else c for c in field.choices])
                editor.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            else:
                editor = QLineEdit(html.unescape(field.default) if request.is_rich else field.default)
                editor.setClearButtonEnabled(True)
            editor.setMinimumHeight(34)
            caption = QLabel(label)
            caption.setTextFormat(Qt.TextFormat.PlainText)
            form.addRow(caption, editor)
            self.editors[field.key] = editor
        layout.addLayout(form)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch()
        self.cancel_btn = QPushButton(t("cancel", lang))
        self.cancel_btn.setProperty("class", "secondary")
        self.cancel_btn.setMinimumSize(90, 36)
        self.cancel_btn.setAutoDefault(False)
        self.cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_btn)
        self.insert_btn = QPushButton(t("fill_insert", lang))
        self.insert_btn.setProperty("class", "primary")
        self.insert_btn.setMinimumSize(110, 36)
        self.insert_btn.setDefault(True)
        self.insert_btn.clicked.connect(self.accept)
        buttons.addWidget(self.insert_btn)
        layout.addLayout(buttons)

        first = next(iter(self.editors.values()), None)
        if isinstance(first, QLineEdit):
            first.selectAll()
        if first is not None:
            QTimer.singleShot(0, first.setFocus)

    def values(self) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for key, editor in self.editors.items():
            out[key] = editor.currentText() if isinstance(editor, QComboBox) else editor.text()
        return out


# ------------------------------------------------------------------------------------------------ Hızlı Arama
class _EntryDelegate(QStyledItemDelegate):
    """İki satırlı öğe: kısaltma (kalın, vurgu rengi; kapalıysa soluk + "kapalı") ve metnin ilk satırı (soluk)."""

    ROW_HEIGHT = 48

    def __init__(self, popup: "QuickSearchPopup"):
        super().__init__(popup)
        self.popup = popup

    def sizeHint(self, option, index):  # noqa: N802
        return QSize(option.rect.width(), self.ROW_HEIGHT)

    def paint(self, painter: QPainter, option, index) -> None:
        entry: SearchEntry = index.data(ENTRY_ROLE)
        if entry is None:
            return super().paint(painter, option, index)
        pal = self.popup.palette_dict
        rect = option.rect.adjusted(4, 2, -4, -2)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if selected or hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(pal.get("accent_soft" if selected else "surface_active", "#303030")))
            painter.drawRoundedRect(rect, 6, 6)

        inner = rect.adjusted(12, 5, -12, -5)
        half = inner.height() // 2
        title_font = QFont(option.font)
        title_font.setWeight(QFont.Weight.DemiBold)
        muted = QColor(pal.get("text_muted", "#9e9e9e"))
        tag = "" if entry.enabled else t("search_off_tag", self.popup.lang)
        tag_width = QFontMetrics(option.font).horizontalAdvance(tag) + 8 if tag else 0
        painter.setFont(title_font)
        painter.setPen(QColor(pal.get("accent_text", pal.get("accent", "#00ACC1"))) if entry.enabled else muted)
        top = QRect(inner.left(), inner.top(), inner.width() - tag_width, half)
        painter.drawText(top, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                         QFontMetrics(title_font).elidedText(entry.trigger, Qt.TextElideMode.ElideRight, top.width()))
        if tag:
            painter.setFont(option.font)
            painter.setPen(muted)
            painter.drawText(QRect(inner.right() - tag_width, inner.top(), tag_width, half),
                             int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), tag)
        painter.setFont(option.font)
        painter.setPen(QColor(pal.get("text_secondary", pal.get("text", "#d2d2d2"))) if entry.enabled else muted)
        bottom = QRect(inner.left(), inner.top() + half, inner.width(), inner.height() - half)
        painter.drawText(bottom, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                         QFontMetrics(option.font).elidedText(entry.shown_text, Qt.TextElideMode.ElideRight,
                                                              bottom.width()))
        painter.restore()


class QuickSearchPopup(ChromeDialog):
    """Arama kutusu + sonuç listesi. Yazarken liste süzülür; Yukarı/Aşağı seçer, Enter (ya da çift tık) seçileni
    yazar, Esc kapatır. Seçilen öğe ``chosen``."""

    VISIBLE_ROWS = 7

    def __init__(self, entries: Sequence[SearchEntry], lang: str, palette_provider=None,
                 parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.entries = list(entries)
        self.lang = lang
        self.chosen: Optional[SearchEntry] = None
        self._palette_provider = palette_provider
        self.palette_dict = _palette(palette_provider)
        self.setWindowTitle(t("search_title", lang))
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self.body_host)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)
        self.search = QLineEdit()
        self.search.setPlaceholderText(t("search_placeholder", lang))
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumHeight(38)
        self.search.textChanged.connect(self._refilter)
        self.search.installEventFilter(self)
        layout.addWidget(self.search)

        self.list = QListWidget()
        self.list.setObjectName("quick_search_list")
        self.list.setFrameShape(QListWidget.Shape.NoFrame)
        self.list.setMouseTracking(True)
        self.list.setUniformItemSizes(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setItemDelegate(_EntryDelegate(self))
        self.list.setFixedHeight(_EntryDelegate.ROW_HEIGHT * self.VISIBLE_ROWS + 4)
        self.list.itemActivated.connect(self._pick_item)
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)   # odak arama kutusunda kalır
        layout.addWidget(self.list)

        self.empty_label = QLabel()
        self.empty_label.setObjectName("row_desc")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setFixedHeight(self.list.height())
        layout.addWidget(self.empty_label)

        self.hint = QLabel(t("search_hint", lang))
        self.hint.setObjectName("row_desc")
        self.hint.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.hint)
        self._style_list()
        self._refilter("")

    def _style_list(self) -> None:
        pal = self.palette_dict
        self.list.setStyleSheet(
            f"QListWidget#quick_search_list {{ background: transparent; border: none; outline: none;"
            f" color: {pal.get('text', '#e8e8e8')}; }}")

    def _palette_refreshed(self) -> None:
        self.palette_dict = _palette(self._palette_provider)
        self._style_list()
        self.list.viewport().update()

    def visible_entries(self) -> List[SearchEntry]:
        return [self.list.item(i).data(ENTRY_ROLE) for i in range(self.list.count())]

    def _refilter(self, text: str) -> None:
        results = rank_entries(self.entries, text)
        self.list.clear()
        for entry in results:
            item = QListWidgetItem()
            item.setData(ENTRY_ROLE, entry)
            item.setToolTip("" if entry.secret else entry.plain[:1000])
            self.list.addItem(item)
        if results:
            self.list.setCurrentRow(0)
        has_rows = bool(results)
        self.list.setVisible(has_rows)
        self.empty_label.setVisible(not has_rows)
        self.empty_label.setText(t("search_no_match" if self.entries else "search_no_items", self.lang))

    def eventFilter(self, obj, event):  # noqa: N802
        if obj is self.search and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            count = self.list.count()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_PageDown, Qt.Key.Key_PageUp) and count:
                step = {Qt.Key.Key_Down: 1, Qt.Key.Key_Up: -1,
                        Qt.Key.Key_PageDown: self.VISIBLE_ROWS, Qt.Key.Key_PageUp: -self.VISIBLE_ROWS}[key]
                row = max(0, min(count - 1, self.list.currentRow() + step))
                self.list.setCurrentRow(row)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.accept_current()
                return True
        return super().eventFilter(obj, event)

    def _pick_item(self, item: QListWidgetItem) -> None:
        self.list.setCurrentItem(item)
        self.accept_current()

    def accept_current(self) -> None:
        item = self.list.currentItem()
        entry = item.data(ENTRY_ROLE) if item is not None and self.list.isVisible() else None
        if entry is None:
            return
        self.chosen = entry
        self.accept()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self.search.setFocus()

    def event(self, event):  # noqa: A003
        # Başlatıcılar gibi: başka bir yere tıklanınca (pencere etkinliğini yitirince) kapanır
        if event.type() == QEvent.Type.WindowDeactivate and self.isVisible() and self.chosen is None:
            QTimer.singleShot(0, self._close_if_inactive)
        return super().event(event)

    def _close_if_inactive(self) -> None:
        if self.isVisible() and not self.isActiveWindow() and self.chosen is None:
            self.reject()


# ------------------------------------------------------------------------------------------------ denetleyici
class SnippetUI(QObject):
    """Kısayol yöneticisinin istekleri (Hızlı Arama kısayolu, alan doldurma) ile pencereler arasındaki bağ."""

    def __init__(self, hotkey_manager, settings_manager, lang_provider: Optional[Callable[[], str]] = None,
                 palette_provider: Optional[Callable[[], dict]] = None, focus_api=None, parent=None):
        super().__init__(parent)
        self.hotkey_manager = hotkey_manager
        self.settings_manager = settings_manager
        self._lang_provider = lang_provider
        self._palette_provider = palette_provider
        self._focus_api = focus_api        # testler sahte Windows API'si verir
        self.search_popup: Optional[QuickSearchPopup] = None
        self.fill_dialog: Optional[FillInDialog] = None
        self._search_target = 0
        hotkey_manager.fill_in_requested.connect(self.on_fill_in_requested)
        hotkey_manager.search_requested.connect(self.show_search)
        tray_signal = getattr(hotkey_manager, "tray_search_requested", None)
        if tray_signal is not None:
            tray_signal.connect(self.show_search_from_tray)
        hotkey_manager.enable_fill_in(True)

    @property
    def lang(self) -> str:
        if self._lang_provider is not None:
            try:
                return self._lang_provider() or get_active_language()
            except Exception:
                pass
        return get_active_language()

    def _sync_active(self) -> None:
        self.hotkey_manager.set_popup_active(self.search_popup is not None or self.fill_dialog is not None)

    # ---------------------------------------------------------------- Hızlı Arama
    def show_search_from_tray(self) -> None:
        """Tepsi menüsünden: öndeki pencere görev çubuğudur; metin, kullanıcının en son kullandığı programa yazılır."""
        self.show_search(target=win_focus.last_app_window(self._focus_api))

    def show_search(self, target: Optional[int] = None) -> None:
        if self.fill_dialog is not None:
            return                       # alan penceresi açık: önce o bitsin
        if self.search_popup is not None:
            _present(self.search_popup, self._focus_api)
            return
        self._search_target = target if target is not None else win_focus.foreground_window(self._focus_api)
        try:
            records = self.settings_manager.load_settings().get("expansions") or []
        except Exception as exc:
            log_error("Hızlı Arama: ayarlar okunamadı", exc)
            records = []
        entries = build_entries(records, self.hotkey_manager.worker._html_to_plain_text, self.lang)
        popup = self.search_popup = QuickSearchPopup(entries, self.lang, self._palette_provider)
        popup.finished.connect(self._on_search_finished)
        self._sync_active()
        _present(popup, self._focus_api)

    def _on_search_finished(self, result: int) -> None:
        popup, self.search_popup = self.search_popup, None
        if popup is None:
            return
        entry = popup.chosen if result == QDialog.DialogCode.Accepted else None
        popup.deleteLater()
        self._sync_active()
        if entry is not None:
            self.insert_entry(entry, self._search_target)

    def insert_entry(self, entry: SearchEntry, target: int) -> None:
        """Hızlı Arama'da seçilen genişletmeyi hedef pencereye yazar (alanları varsa önce sorar)."""
        fields = snippets.fields_of(entry.replacement) if entry.dynamic else []
        if fields:
            self.open_fill_in(FillInRequest(
                trigger=entry.trigger, replacement=entry.replacement, is_rich=entry.is_rich, fields=fields,
                target=target, source="search", dynamic=True))
            return
        composed = self.hotkey_manager.worker.compose(entry.replacement, entry.is_rich, entry.dynamic)
        log_info("Hızlı Arama: genişletme yazılıyor")
        self.hotkey_manager.insert_text(target, composed.text, composed.left, entry.is_rich, paste=composed.paste)

    # ---------------------------------------------------------------- alan doldurma
    def on_fill_in_requested(self, request: FillInRequest) -> None:
        if self.fill_dialog is not None or self.search_popup is not None:
            # başka bir pencere açık: silinen kısaltma geri yazılır (yazılan kaybolmasın)
            if request.restore:
                self.hotkey_manager.insert_text(request.target, request.restore, quiet=True)
            return
        self.open_fill_in(request)

    def open_fill_in(self, request: FillInRequest) -> None:
        dialog = self.fill_dialog = FillInDialog(request, self.lang)
        dialog.finished.connect(self._on_fill_finished)
        self._sync_active()
        _present(dialog, self._focus_api, attach=request.source != "search")

    def _on_fill_finished(self, result: int) -> None:
        dialog, self.fill_dialog = self.fill_dialog, None
        if dialog is None:
            return
        request = dialog.request
        values = dialog.values()
        dialog.deleteLater()
        self._sync_active()
        if result == QDialog.DialogCode.Accepted:
            composed = self.hotkey_manager.worker.complete_fill_in(request, values)
            self.hotkey_manager.insert_text(request.target, composed.text, composed.left, request.is_rich,
                                            paste=composed.paste)
        elif request.restore:
            self.hotkey_manager.insert_text(request.target, request.restore, quiet=True)
