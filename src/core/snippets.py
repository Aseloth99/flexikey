"""Metin genişletmelerinin dinamik içeriği (değişkenler) ve yazılan büyük/küçük harfe uyum.

Qt'siz, saf mantık: klavye kancası (genişletme anında), pencere (önizleme), Hızlı Arama ve komut satırı aynı işlevleri
kullanır.

Değişkenler çift süslü parantezle yazılır; adlar Türkçe ya da İngilizce olabilir, büyük/küçük harf ve Türkçe harf farkı
gözetilmez::

    {{tarih}}  {{tarih:d MMMM yyyy}}  {{tarih+1}}  {{tarih-1a}}     bugünün / yarının / bir ay önceki tarih
    {{saat}}   {{saat:HH:mm:ss}}                                   şimdiki saat
    {{pano}}                                                       panodaki düz metin
    {{imleç}}                                                      metin yazıldıktan sonra imleç buraya döner
    {{alan:Ad}}  {{alan:Şehir=Ankara}}  {{alan:Ünvan=Bay|Bayan}}    genişletirken küçük bir pencerede sorulur

İngilizce adlar: date, time, clipboard, cursor, field (input da olur). Türkçe adla yazılan tarih Türkçe ay/gün adları,
İngilizce adla yazılan İngilizce adlar verir. Biçim harfleri Qt'ninkilerdir (d dd ddd dddd M MM MMM MMMM yy yyyy
H HH h hh m mm s ss AP ap); tek tırnak içindeki metin olduğu gibi yazılır ('' tek tırnaktır). Tarihe eklenen sayı gün
sayısıdır; harfle hafta (h/w), ay (a/m) ya da yıl (y) olur. Tanınmayan ``{{...}}`` olduğu gibi kalır.

Bir kayıtta değişkenler yalnızca ``dynamic: true`` işaretliyse doldurulur: eski sürümlerde kaydedilmiş metinlerdeki
"{{...}}" kendiliğinden değişmez. Pencere, komut satırı ve içe aktarma kaydederken işareti metne bakarak koyar
(``has_placeholders``).

Harf uyumu (``case: "adapt"``): küçük harfli bir tetikleyici ("imza") baş harfi büyük ("İmza") ya da tamamı büyük
("İMZA") yazılınca metin de öyle gelir. Türkçe i/İ ve ı/I doğru çevrilir; tetikleyicide i/ı yoksa metinde Türkçeye
özgü harf olup olmadığına, o da yoksa arayüz diline bakılır.
"""

from __future__ import annotations

import calendar
import datetime as _dt
import html as _html
import re
import unicodedata
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, Iterator, List, NamedTuple, Optional, Sequence, Tuple

# ------------------------------------------------------------------------------------------------ sözdizimi
TOKEN_RE = re.compile(r"\{\{([^{}\r\n]{1,200})\}\}")
CURSOR_MARK = ""          # özel kullanım alanı: imleç yeri (asla yazılmaz)
MAX_CLIPBOARD_CHARS = 10_000    # {{pano}} en çok bu kadar karakter (uzun pano yazımı uzatmasın)
MAX_FIELD_LABEL = 60
MAX_CHOICES = 30

_FOLD = str.maketrans({"ı": "i", "ç": "c", "ş": "s", "ğ": "g", "ö": "o", "ü": "u", "â": "a", "î": "i", "û": "u"})


def fold(text: str) -> str:
    """Ad karşılaştırması için: büyük/küçük harf ve Türkçe harf farkı yok ("İmleç" = "imlec" = "IMLEC")."""
    return str(text or "").strip().replace("İ", "i").replace("I", "i").lower().translate(_FOLD)


_DATE_NAMES = {"tarih": "tr", "date": "en"}
_TIME_NAMES = {"saat": "tr", "time": "en"}
_CLIP_NAMES = {"pano": "tr", "clipboard": "en"}
_CURSOR_NAMES = {"imlec": "tr", "cursor": "en"}
_FIELD_NAMES = {"alan": "tr", "field": "en", "input": "en"}

DEFAULT_DATE_FORMAT = {"tr": "dd.MM.yyyy", "en": "yyyy-MM-dd"}
DEFAULT_TIME_FORMAT = "HH:mm"

_UNITS = {
    "": "d", "g": "d", "gun": "d", "d": "d", "day": "d", "days": "d",
    "h": "w", "hafta": "w", "w": "w", "week": "w", "weeks": "w",
    "a": "m", "ay": "m", "m": "m", "month": "m", "months": "m",
    "y": "y", "yil": "y", "year": "y", "years": "y",
}
_HEAD_RE = re.compile(r"^\s*([^\W\d_]+)\s*(?:([+-])\s*(\d{1,5})\s*([^\W\d_]*))?\s*$")


@dataclass(frozen=True)
class Token:
    """Ayrıştırılmış değişken. kind: 'date' (tarih ve saat), 'clipboard', 'cursor', 'field'."""
    kind: str
    lang: str = "tr"
    fmt: str = ""
    amount: int = 0
    unit: str = "d"
    label: str = ""
    default: str = ""
    choices: Tuple[str, ...] = ()


@dataclass(frozen=True)
class Field:
    """Doldurulacak alan: aynı etiket metinde birden çok geçse de bir kez sorulur."""
    label: str
    default: str = ""
    choices: Tuple[str, ...] = ()

    @property
    def key(self) -> str:
        return fold(self.label)


def _field_token(lang: str, arg: str) -> Optional[Token]:
    label, sep, default = arg.partition("=")
    label = label.strip()
    if not label or len(label) > MAX_FIELD_LABEL:
        return None
    choices: Tuple[str, ...] = ()
    if sep and "|" in default:
        seen: List[str] = []
        for part in default.split("|"):
            part = part.strip()
            if part and part not in seen:
                seen.append(part)
        choices = tuple(seen[:MAX_CHOICES])
        default = choices[0] if choices else ""
    return Token("field", lang, label=label, default=default.strip() if not choices else default, choices=choices)


def parse_token(body: str) -> Optional[Token]:
    """"{{...}}" içindeki metin -> Token; tanınmıyorsa None (metin olduğu gibi kalır)."""
    head, sep, arg = str(body).partition(":")
    match = _HEAD_RE.match(head)
    if not match:
        return None
    name = fold(match.group(1))
    sign, amount, unit = match.group(2), match.group(3), match.group(4)
    if name in _FIELD_NAMES:
        return None if sign or not sep else _field_token(_FIELD_NAMES[name], arg)
    if name in _DATE_NAMES:
        lang = _DATE_NAMES[name]
        steps = 0
        unit_key = "d"
        if sign:
            unit_key = _UNITS.get(fold(unit))
            if unit_key is None:
                return None
            steps = int(amount) * (-1 if sign == "-" else 1)
        fmt = arg if sep and arg.strip() else DEFAULT_DATE_FORMAT[lang]
        return Token("date", lang, fmt=fmt, amount=steps, unit=unit_key)
    if sign:
        return None
    if name in _TIME_NAMES:
        lang = _TIME_NAMES[name]
        return Token("date", lang, fmt=arg if sep and arg.strip() else DEFAULT_TIME_FORMAT)
    if sep:
        return None   # pano / imleç argüman almaz
    if name in _CLIP_NAMES:
        return Token("clipboard", _CLIP_NAMES[name])
    if name in _CURSOR_NAMES:
        return Token("cursor", _CURSOR_NAMES[name])
    return None


def tokens(text: str) -> Iterator[Tuple["re.Match[str]", Token]]:
    for match in TOKEN_RE.finditer(str(text or "")):
        token = parse_token(match.group(1))
        if token is not None:
            yield match, token


def has_placeholders(text: str) -> bool:
    """Metinde en az bir tanınan değişken var mı? (kaydederken ``dynamic`` işareti buna göre konur)"""
    return next(tokens(text), None) is not None


def fields_of(text: str) -> List[Field]:
    """Sorulacak alanlar, ilk geçtikleri sırayla (aynı etiket bir kez; ilk geçişin varsayılanı/seçenekleri geçerli)."""
    seen: Dict[str, Field] = {}
    for _match, token in tokens(text):
        if token.kind == "field":
            field = Field(token.label, token.default, token.choices)
            seen.setdefault(field.key, field)
    return list(seen.values())


def uses_clipboard(text: str) -> bool:
    return any(token.kind == "clipboard" for _m, token in tokens(text))


# ------------------------------------------------------------------------------------------------ tarih biçimi
_MONTHS = {
    "tr": ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım",
           "Aralık"),
    "en": ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"),
}
_MONTHS_SHORT = {
    "tr": ("Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"),
    "en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
}
_DAYS = {   # Pazartesi = 0 (datetime.weekday)
    "tr": ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"),
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
}
_DAYS_SHORT = {
    "tr": ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"),
    "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
}
_AMPM = {"tr": ("ÖÖ", "ÖS"), "en": ("AM", "PM")}


def _strip_quoted(fmt: str) -> str:
    return re.sub(r"'[^']*'?", "", fmt)


def _date_part(moment: _dt.datetime, ch: str, run: int, lang: str, twelve: bool) -> str:
    if ch == "d":
        if run >= 4:
            return _DAYS[lang][moment.weekday()]
        if run == 3:
            return _DAYS_SHORT[lang][moment.weekday()]
        return f"{moment.day:02d}" if run == 2 else str(moment.day)
    if ch == "M":
        if run >= 4:
            return _MONTHS[lang][moment.month - 1]
        if run == 3:
            return _MONTHS_SHORT[lang][moment.month - 1]
        return f"{moment.month:02d}" if run == 2 else str(moment.month)
    if ch == "y":
        return f"{moment.year % 100:02d}" if run == 2 else f"{moment.year:04d}"
    if ch in "Hh":
        hour = moment.hour
        if ch == "h" and twelve:
            hour = hour % 12 or 12
        return f"{hour:02d}" if run >= 2 else str(hour)
    value = moment.minute if ch == "m" else moment.second
    return f"{value:02d}" if run >= 2 else str(value)


def format_datetime(moment: _dt.datetime, fmt: str, lang: str = "tr") -> str:
    """Qt biçim harfleriyle tarih/saat (ay ve gün adları `lang` dilinde: 'tr' ya da 'en')."""
    lang = "en" if lang == "en" else "tr"
    twelve = "AP" in _strip_quoted(fmt) or "ap" in _strip_quoted(fmt)
    out: List[str] = []
    i, n = 0, len(fmt)
    while i < n:
        ch = fmt[i]
        if ch == "'":
            end = fmt.find("'", i + 1)
            if end == i + 1:            # '' -> '
                out.append("'")
                i += 2
                continue
            if end < 0:
                out.append(fmt[i + 1:])
                break
            out.append(fmt[i + 1:end])
            i = end + 1
            continue
        if fmt.startswith("AP", i) or fmt.startswith("ap", i):
            marker = _AMPM[lang][0 if moment.hour < 12 else 1]
            out.append(marker if ch == "A" else lower_text(marker, lang == "tr"))
            i += 2
            continue
        if ch in "dMyHhms":
            end = i
            while end < n and fmt[end] == ch:
                end += 1
            out.append(_date_part(moment, ch, end - i, lang, twelve))
            i = end
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def shift_date(moment: _dt.datetime, amount: int, unit: str) -> _dt.datetime:
    """Tarihe gün (d), hafta (w), ay (m) ya da yıl (y) ekler; ay sonu taşmaz (31 Ocak + 1 ay = 28/29 Şubat)."""
    if not amount:
        return moment
    if unit == "d":
        return moment + _dt.timedelta(days=amount)
    if unit == "w":
        return moment + _dt.timedelta(weeks=amount)
    months = amount * (12 if unit == "y" else 1)
    total = moment.year * 12 + (moment.month - 1) + months
    year, month0 = divmod(total, 12)
    if not 1 <= year <= 9999:
        raise OverflowError("tarih aralık dışında")
    day = min(moment.day, calendar.monthrange(year, month0 + 1)[1])
    return moment.replace(year=year, month=month0 + 1, day=day)


# ------------------------------------------------------------------------------------------------ doldurma
def normalize_newlines(text: str) -> str:
    return str(text or "").replace("\r\n", "\n").replace("\r", "\n")


def is_word_char(ch: str) -> bool:
    """Kelimenin parçası mı (harf, rakam, alt çizgi)? Boşluk beklemeyen kısaltma bunların hemen ardından genişlemez."""
    return bool(ch) and (ch.isalnum() or ch == "_")


def _joins_previous(ch: str) -> bool:
    """Önceki karakterle tek görünen karakter olur mu (birleşen işaret, varyant seçici, ten rengi, etiket)?"""
    cp = ord(ch)
    return (unicodedata.category(ch) in ("Mn", "Me") or 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF
            or 0x1F3FB <= cp <= 0x1F3FF or 0xE0020 <= cp <= 0xE007F)


def cluster_count(text: str) -> int:
    """Görünen karakter sayısı (imleci sona kadar götüren sol ok sayısı): birleşen işaretler, varyant seçiciler, ten
    renkleri, ZWJ ile birleşen emojiler ve bayrak çiftleri tek sayılır; satır sonu tek adımdır."""
    count = 0
    join_next = False
    flag_open = False
    for ch in normalize_newlines(text):
        cp = ord(ch)
        if join_next:               # ZWJ'den sonraki karakter öncekine bağlı
            join_next = False
            continue
        if cp == 0x200D:
            join_next = True
            continue
        if _joins_previous(ch):
            continue
        if 0x1F1E6 <= cp <= 0x1F1FF:  # bölgesel gösterge: ikisi bir bayrak
            flag_open = not flag_open
            if flag_open:
                count += 1
            continue
        flag_open = False
        count += 1
    return count


def render(text: str, *, now: Optional[_dt.datetime] = None, clipboard: Optional[Callable[[], Optional[str]]] = None,
           values: Optional[Dict[str, str]] = None, rich: bool = False) -> str:
    """Değişkenleri doldurur. İmleç yeri ``CURSOR_MARK`` olarak kalır (en çok bir tane; bkz. ``split_cursor``).

    clipboard: panodaki düz metni veren işlev (yalnızca metinde {{pano}} varsa, bir kez çağrılır).
    values: alan anahtarı (``Field.key``) -> girilen değer; verilmeyen alan varsayılanını alır.
    rich: metin HTML'dir; doldurulan değerler HTML olarak kaçışlanır, satır sonları <br> olur."""
    now = now or _dt.datetime.now()
    values = values or {}
    text = str(text or "").replace(CURSOR_MARK, "")
    defaults = {field.key: field.default for field in fields_of(text)}   # aynı alan her yerde aynı değeri alır
    clip_box: List[str] = []
    cursor_used = [False]

    def clip() -> str:
        if not clip_box:
            try:
                value = clipboard() if clipboard is not None else ""
            except Exception:  # noqa: BLE001 - pano okunamadı: boş
                value = ""
            value = normalize_newlines(value or "").replace(CURSOR_MARK, "")
            clip_box.append(value[:MAX_CLIPBOARD_CHARS])
        return clip_box[0]

    def escape(value: str) -> str:
        if not rich:
            return value
        return _html.escape(value, quote=False).replace("\n", "<br>")

    def replace(match: "re.Match[str]") -> str:
        token = parse_token(match.group(1))
        if token is None:
            return match.group(0)
        if token.kind == "date":
            try:
                moment = shift_date(now, token.amount, token.unit)
                return escape(format_datetime(moment, token.fmt, token.lang))
            except (OverflowError, ValueError):
                return match.group(0)
        if token.kind == "clipboard":
            return escape(clip())
        if token.kind == "cursor":
            if cursor_used[0]:
                return ""
            cursor_used[0] = True
            return CURSOR_MARK
        key = fold(token.label)
        value = normalize_newlines(values[key]) if key in values else defaults.get(key, token.default)
        return escape(str(value).replace(CURSOR_MARK, ""))

    return TOKEN_RE.sub(replace, text)


def split_cursor(text: str) -> Tuple[str, int]:
    """İmleç işaretini çıkarır: (metin, metin yazıldıktan sonra imlecin kaç adım sola gideceği). Satır sonu tek adım."""
    head, sep, tail = str(text or "").partition(CURSOR_MARK)
    if not sep:
        return head, 0
    tail = tail.replace(CURSOR_MARK, "")
    return head + tail, cluster_count(tail)


def preview(text: str, lang: str = "tr", now: Optional[_dt.datetime] = None) -> str:
    """Düzenleme penceresindeki önizleme: tarih/saat şimdiki değerle, pano ve alanlar köşeli parantezli adlarıyla,
    imleç "│" ile gösterilir (panonun içeriği okunmaz)."""
    clip_label = "[Pano]" if lang == "tr" else "[Clipboard]"
    filled = {field.key: f"[{field.label}]" for field in fields_of(text)}
    rendered = render(text, now=now, clipboard=lambda: clip_label, values=filled)
    return rendered.replace(CURSOR_MARK, "│")


# ------------------------------------------------------------------------------------------------ harf uyumu
_TR_SPECIFIC = frozenset("ğĞşŞıİçÇöÖüÜ")   # Türkçe metin belirtisi (İngilizce metinde bulunmaz)


def upper_text(text: str, turkish: bool) -> str:
    if turkish:
        text = text.replace("i", "İ").replace("ı", "I")
    return text.upper()


def lower_text(text: str, turkish: bool) -> str:
    if turkish:
        text = text.replace("I", "ı")
    return text.replace("İ", "i").lower()


def _first_cased(text: str) -> int:
    for index, ch in enumerate(text):
        if ch.lower() != ch.upper():
            return index
    return -1


def capitalize_first(text: str, turkish: bool) -> str:
    """İlk harfi büyütür (baştaki boşluk/işaretler atlanır); geri kalan olduğu gibi kalır."""
    index = _first_cased(text)
    if index < 0:
        return text
    return text[:index] + upper_text(text[index], turkish) + text[index + 1:]


def is_case_adaptable(trigger: str) -> bool:
    """Harf uyumu yalnızca küçük harfli (en az bir harf içeren, hiç büyük harfi olmayan) tetikleyicide anlamlıdır."""
    trigger = str(trigger or "")
    return _first_cased(trigger) >= 0 and not any(ch.isupper() for ch in trigger)


class CaseForm(NamedTuple):
    mode: str                    # 'cap' (baş harf büyük) | 'upper' (tamamı büyük)
    turkish: Optional[bool]      # bu biçim Türkçe kuralla mı yazıldı; iki kuralda aynıysa None


def case_variants(trigger: str) -> Dict[str, CaseForm]:
    """Tetikleyicinin büyük harfli yazılışları -> biçim. "imza": İmza/Imza (cap), İMZA/IMZA (upper)."""
    out: Dict[str, CaseForm] = {}
    if not is_case_adaptable(trigger):
        return out
    for mode, make in (("cap", capitalize_first), ("upper", upper_text)):
        turkish_form, plain_form = make(trigger, True), make(trigger, False)
        if turkish_form == plain_form:
            if turkish_form != trigger:
                out.setdefault(turkish_form, CaseForm(mode, None))
            continue
        for value, rule in ((turkish_form, True), (plain_form, False)):
            if value != trigger:
                out.setdefault(value, CaseForm(mode, rule))
    return out


_NOT_TURKISH = frozenset("qwxQWX")   # Türk alfabesinde olmayan harfler


def turkish_rules(form: CaseForm, text: str, default_turkish: bool) -> bool:
    """Metni büyütürken Türkçe kural mı (i -> İ)? Önce metnin kendisi: Türkçeye özgü harf (ğ, ş, ı…) varsa Türkçe,
    Türk alfabesinde olmayan harf (q, w, x) varsa değil. Metin söylemiyorsa tetikleyicinin yazılışı (Türkçe klavyede
    "İMZA", ABD klavyesinde "IMZA"); o da söylemiyorsa arayüz dili."""
    if any(ch in _TR_SPECIFIC for ch in text):
        return True
    if any(ch in _NOT_TURKISH for ch in text):
        return False
    if form.turkish is not None:
        return form.turkish
    return default_turkish


_ADDRESS_RE = re.compile(r"^(?:[^\s@]+@[^\s@]+\.[^\s@]+|(?:https?|ftp)://\S+|www\.\S+)$", re.IGNORECASE)


def looks_like_address(text: str) -> bool:
    """Metin tek bir e-posta ya da web adresi mi? Bunların harfleri değiştirilmez (adres bozulur)."""
    return bool(_ADDRESS_RE.match(str(text or "").strip()))


def adapt_case(text: str, form: Optional[CaseForm], default_turkish: bool = True) -> str:
    """Metni yazılan tetikleyicinin biçimine uydurur (form None: olduğu gibi). E-posta ve web adresleri olduğu gibi
    kalır."""
    if form is None or looks_like_address(text):
        return text
    turkish = turkish_rules(form, text, default_turkish)
    if form.mode == "upper":
        return upper_text(text, turkish)
    return capitalize_first(text, turkish)


# ------------------------------------------------------------------------------------------------ tetikleyici çözümü
class Options(NamedTuple):
    """Bir genişletmenin seçenekleri (kayıttaki ``dynamic``, ``case: "adapt"``, ``immediate``)."""
    dynamic: bool = False
    adapt_case: bool = False
    immediate: bool = False

    @property
    def is_default(self) -> bool:
        return not (self.dynamic or self.adapt_case or self.immediate)


class Hit(NamedTuple):
    trigger: str                 # kaydın tetikleyicisi
    typed: str                   # kullanıcının yazdığı biçim (geri silinecek)
    form: Optional[CaseForm]     # harf uyumu (birebir yazıldıysa None)


class TriggerIndex:
    """Yazılan kelime -> genişletme. Önce birebir tetikleyici, sonra harf uyumlu kayıtların büyük harfli biçimleri
    (Türkçe kuralla ya da iki kuralda aynı olan biçim, ABD kuralıyla olandan önce; eşitlikte önce eklenen).

    Boşlukla tetiklenenler kelimenin TAMAMIYLA eşleşir (eski davranış: "(mail1" genişlemez). Boşluk beklemeyenler
    (``immediate``) yazılan karakter dizisinin SONUYLA eşleşir; harf/rakam/alt çizgiyle başlayan tetikleyiciden önce
    bunlardan biri varsa eşleşmez (kelimenin ortasında genişlemez). İşaretle başlayan tetikleyici (";imza") kendi
    sınırını taşır, her yerde genişler. İmlecin önü bilinmiyorsa çağıran diziye ``"_"`` ekler. Değişmez nesne: kayıt
    eklenip çıkınca yenisi kurulur (iş parçacığı güvenli)."""

    def __init__(self, entries: Sequence[Tuple[str, bool, bool]] = ()):
        """entries: (tetikleyici, harf_uyumu, boşluk_beklemeden) sırayla."""
        self.on_space: Dict[str, Hit] = {}
        self.immediate: Dict[str, Hit] = {}
        ranked_space: Dict[str, Tuple[int, int]] = {}
        ranked_now: Dict[str, Tuple[int, int]] = {}
        for order, (trigger, adapt, immediate) in enumerate(entries):
            if not trigger:
                continue
            table, ranked = (self.immediate, ranked_now) if immediate else (self.on_space, ranked_space)
            self._put(table, ranked, trigger, Hit(trigger, trigger, None), (0, order))
            if adapt:
                for typed, form in case_variants(trigger).items():
                    rank = 2 if form.turkish is False else 1
                    self._put(table, ranked, typed, Hit(trigger, typed, form), (rank, order))
        self.longest_immediate = max((len(key) for key in self.immediate), default=0)

    @staticmethod
    def _put(table: Dict[str, Hit], ranked: Dict[str, Tuple[int, int]], key: str, hit: Hit,
             rank: Tuple[int, int]) -> None:
        if key not in ranked or rank < ranked[key]:
            ranked[key] = rank
            table[key] = hit

    def match_word(self, word: str) -> Optional[Hit]:
        """Boşluk basıldı: kelimenin tamamı bir tetikleyici mi?"""
        return self.on_space.get(word)

    def match_suffix(self, typed: str) -> Optional[Hit]:
        """Karakter yazıldı: dizinin sonu boşluk beklemeyen bir tetikleyici mi? (en uzun eşleşme)"""
        if not self.longest_immediate or not typed:
            return None
        for size in range(min(len(typed), self.longest_immediate), 0, -1):
            hit = self.immediate.get(typed[-size:])
            if hit is None:
                continue
            before = typed[-size - 1] if len(typed) > size else ""
            if is_word_char(typed[-size]) and is_word_char(before):
                continue
            return hit
        return None


def build_index(entries: Iterable[Tuple[str, bool, bool]]) -> TriggerIndex:
    return TriggerIndex(list(entries))
