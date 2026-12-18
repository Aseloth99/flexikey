"""
Settings Manager - Ayar yönetimi ve JSON kaydı

Güvenlik/dayanıklılık kuralları:
  * Kayıt atomiktir (geçici dosya + flush + fsync + os.replace); yarım dosya oluşmaz.
  * Başarılı bir kayıttan önce geçerli eski dosya ``config.json.bak`` olarak saklanır.
  * Bozuk dosya sessizce varsayılanla ezilmez: ``config.json.corrupt-<zaman>`` olarak
    ayrılır, varsa ``.bak``'tan geri yüklenir, yoksa varsayılana dönülür ve kullanıcıya
    gösterilebilecek bir uyarı biriktirilir (``pop_warnings``).
  * Yükle-değiştir-kaydet dizileri ``transaction()`` ile tek (süreç genelinde paylaşılan)
    RLock altında yapılır; Windows'ta ayrıca süreçler arası adlı mutex altında (açık pencere ile komut satırı
    aynı anda yazarsa biri ötekinin değişikliğini ezmez).
  * Şemaya uymayan kısayol/genişletme kayıtları atlanır (tek bozuk kayıt hepsini öldürmez).
  * Dosyanın başka bir süreçten (komut satırı, elle düzenleme) değiştiği ``consume_external_change()`` ile anlaşılır:
    açık pencere bunu düzenli sorar ve listeyi/kısayolları yeniden yükler.
  * Komut satırı ``load_settings_strict()`` / ``transaction(strict=True)`` kullanır: okunamayan ya da bozuk dosyada
    yedeğe/varsayılana dönülüp üzerine yazılmaz, hata verilir. Süreçler arası kilit alınamazsa da yazılmaz ('busy');
    şifrelenemeyen gizli değer de düz metin yazılmaz (SecretNotSealed). İlk değişiklikten önce günün bir kopyası
    (``config.json.daily.bak``) saklanır.
  * Açık pencerenin izleyicisi dış değişikliği ``read_external_change()`` ile katı okur: bozuk/okunamayan dosyada
    yedeğe dönülmez, karantinaya alınmaz ve değişiklik tüketilmez (bir sonraki tur yeniden dener).
"""

import copy
import glob
import hashlib
import json
import os
import shutil
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from src.core import snippets
from src.utils import secret_store
from src.utils.helpers import (
    log_error, log_warning, resolve_user_config, APP_ID,
    get_application_path, atomic_write_bytes,
)

# Hızlı Arama kısayolu varsayılan olarak KAPALI (tepsi menüsünden açılır). Ctrl+Alt birleşimi AltGr'li klavyelerde
# (Türkçe Q: AltGr = sol Ctrl + sağ Alt) yazılan karakterleri yutabileceği için önerilmez.
DEFAULT_SEARCH_HOTKEY = ''
SUGGESTED_SEARCH_HOTKEY = 'ctrl+shift+space'

DEFAULT_SETTINGS: Dict[str, Any] = {
    'language': 'auto',
    'theme': 'system',
    'accent': 'cyan',
    'start_minimized': True,
    'show_notifications': True,
    # Uzak masaüstü penceresi (RDP, AnyDesk...) öndeyken de genişlet. Kapalı: karşı bilgisayardaki FlexiKey genişletir
    'expand_in_remote_windows': False,
    # Bu programlar öndeyken kısaltmalar genişletilmez (küçük harfli .exe adları)
    'excluded_apps': [],
    # Hızlı Arama penceresinin kısayolu ('' = kapalı)
    'search_hotkey': DEFAULT_SEARCH_HOTKEY,
    'hotkeys': [],
    'expansions': [],
    'update_url': '',
    'auto_update_check': True,
    'auto_update_install': True,
'last_update_check': None,
    'declined_update_version': None,
    'dismissed_notice': '',
}

# Uygulamanın bildiği eylem türleri (içe aktarmada katı doğrulama için)
VALID_ACTION_TYPES = ('text', 'command', 'shortcut', 'open_url', 'open_file', 'run_program')

HOTKEY_REQUIRED_KEYS = ('shortcut', 'action_type', 'action_value')
EXPANSION_REQUIRED_KEYS = ('trigger', 'replacement')

_MAX_QUARANTINE_COPIES = 5


def validate_hotkey_record(record: Any, strict: bool = False) -> Optional[str]:
    """Kısayol kaydı geçerliyse None, değilse nedenini döndürür.

    strict=False: yalnızca yapısal doğrulama (yükleme; ileri uyumluluk için bilinmeyen
    eylem türleri korunur). strict=True: içe aktarma — bilinen eylem türü ve boş olmayan değer.
    """
    if not isinstance(record, dict):
        return "kayıt bir sözlük değil"
    for key in HOTKEY_REQUIRED_KEYS:
        if key not in record:
            return f"'{key}' anahtarı eksik"
        if not isinstance(record[key], str):
            return f"'{key}' metin değil"
    if not record['shortcut'].strip():
        return "'shortcut' boş"
    if strict:
        if record['action_type'] not in VALID_ACTION_TYPES:
            return f"bilinmeyen eylem türü: {record['action_type']!r}"
        if not record['action_value'].strip():
            return "'action_value' boş"
    return None


def validate_expansion_record(record: Any, strict: bool = False) -> Optional[str]:
    """Genişletme kaydı geçerliyse None, değilse nedenini döndürür."""
    if not isinstance(record, dict):
        return "kayıt bir sözlük değil"
    for key in EXPANSION_REQUIRED_KEYS:
        if key not in record:
            return f"'{key}' anahtarı eksik"
        if not isinstance(record[key], str):
            return f"'{key}' metin değil"
    if not record['trigger'].strip():
        return "'trigger' boş"
    if strict and not record['replacement']:
        return "'replacement' boş"
    return None


def split_valid_records(records: Any, validator: Callable[..., Optional[str]],
                        strict: bool = False) -> Tuple[List[dict], List[Tuple[int, str]]]:
    """Kayıt listesini (geçerli kayıtlar, [(indeks, neden), ...]) olarak ayırır."""
    if not isinstance(records, list):
        return [], [(-1, "liste değil")]
    valid: List[dict] = []
    dropped: List[Tuple[int, str]] = []
    for index, record in enumerate(records):
        reason = validator(record, strict)
        if reason is None:
            valid.append(record)
        else:
            dropped.append((index, reason))
    return valid, dropped


class _CorruptConfig(Exception):
    """Dosya okundu ama içeriği geçerli bir ayar sözlüğü değil."""


class SettingsUnavailable(Exception):
    """Katı yükleme/yazma (komut satırı, izleyici): ayar dosyası yok, okunamıyor, bozuk ya da başka bir FlexiKey süreci
    onu kilitli tutuyor. reason: 'missing' | 'unreadable' | 'corrupt' | 'busy'; detail: yol ya da hata metni."""

    def __init__(self, reason: str, detail: str = ''):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail
        self.signature: Any = None   # izleyici: okunamayan dosyanın imzası (aynı bozuk hal için tek uyarı)


class SecretNotSealed(Exception):
    """Katı yazma: işaretli bir gizli değer bu sistemde şifrelenemedi; düz metin yazılmaz, hiçbir şey kaydedilmez."""


class _Abort(Exception):
    """transaction() bloğundan kaydetmeden çıkmak için (iç kullanım)."""


def shortcut_key(shortcut: Any) -> str:
    """Kısayolun karşılaştırma anahtarı: büyük/küçük harf ve boşluk fark etmez (Ctrl+Alt+P = ctrl+alt+p)."""
    return "".join(str(shortcut or '').split()).casefold()


def item_key(kind: str, record: Any) -> str:
    """Kaydın kimliği: kısayolda normalleştirilmiş kısayol, genişletmede tetikleyici (genişletici gibi harfe duyarlı).
    kind: 'hotkeys' | 'expansions'."""
    if not isinstance(record, dict):
        return ''
    if kind == 'hotkeys':
        return shortcut_key(record.get('shortcut', ''))
    return str(record.get('trigger', ''))


def _file_signature(path: str) -> Optional[Tuple[int, int, int]]:
    """Dosyanın o anki kimliği (değişiklik zamanı, boyut, dosya numarası) ya da dosya yoksa None. Atomik kayıt her
    seferinde yeni bir dosya oluşturduğu için aynı saat dilimindeki iki kayıt da ayırt edilir."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino)


_UNSET = object()
_SHARED_LOCK_WAIT = 5.0   # süreçler arası kilit için en uzun bekleme (sn); dolarsa kilitsiz sürülür
_kernel32 = None


def _mutex_api():
    global _kernel32
    if _kernel32 is None:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        k32.CreateMutexW.restype = wintypes.HANDLE
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.ReleaseMutex.argtypes = [wintypes.HANDLE]
        k32.ReleaseMutex.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        _kernel32 = k32
    return _kernel32


def _canonical_path(path: str) -> str:
    """Aynı dosyanın her yazılışı için aynı metin: kısa (8.3) adlar, bağlantılar ve büyük/küçük harf farkı giderilir."""
    try:
        full = os.path.realpath(path)
    except (OSError, ValueError):
        full = os.path.abspath(path)
    return os.path.normcase(full)


def shared_lock_name(path: str) -> str:
    """Ayar dosyasının süreçler arası kilit adı (oturuma özel ad alanı; aynı dosya -> aynı ad, nasıl yazılırsa yazılsın)."""
    digest = hashlib.sha1(_canonical_path(path).encode('utf-8'), usedforsecurity=False)
    return "Local\\FlexiKey.settings." + digest.hexdigest()[:20]


# Bu iş parçacığında şu an içinde bulunulan kilitler (ad -> alındı mı). İç içe girişte (transaction + _write) ikinci kez
# beklenmez: dış giriş kilidi aldıysa iç giriş de sahiptir; zaman aşımıyla vazgeçtiyse iç giriş yeniden 5 sn beklemez.
_held_locks = threading.local()


@contextmanager
def _shared_file_lock(path: str, timeout: Optional[float] = None, required: bool = False) -> Iterator[bool]:
    """Aynı ayar dosyasını kullanan SÜREÇLER arası kilit (açık pencere ve komut satırı): birinin yükle-değiştir-kaydet
    dizisi ötekinin kaydını ezmesin. Windows'ta adlı mutex: dosya bırakmaz, sahibi ölürse kendiliğinden düşer, aynı iş
    parçacığında iç içe alınabilir. En çok `timeout` sn beklenir; alınamazsa pencere kilitsiz sürdürür (asla takılmaz),
    required=True (komut satırı) ise SettingsUnavailable('busy') yükselir ve hiçbir şey yazılmaz. Diğer sistemlerde
    yalnızca süreç içi kilit vardır. Verdiği değer: kilit alındı mı."""
    active = getattr(_held_locks, 'names', None)
    if active is None:
        active = _held_locks.names = {}
    name = shared_lock_name(path)
    if name in active:   # iç içe giriş: dış girişin sonucu geçerli, yeniden beklenmez
        if required and not active[name]:
            raise SettingsUnavailable('busy', path)
        yield active[name]
        return
    handle = None
    if os.name == 'nt':
        try:
            k32 = _mutex_api()
            handle = k32.CreateMutexW(None, False, name)
        except Exception:
            handle = None
    if not handle:
        yield False
        return
    owned = False
    try:
        wait = _SHARED_LOCK_WAIT if timeout is None else timeout
        owned = k32.WaitForSingleObject(handle, int(wait * 1000)) in (0, 0x80)  # WAIT_OBJECT_0, WAIT_ABANDONED
        if not owned:
            if required:
                log_warning("Ayar dosyası kilidi alınamadı (başka bir FlexiKey süreci meşgul); kaydedilmedi")
                raise SettingsUnavailable('busy', path)
            log_warning("Ayar dosyası kilidi alınamadı (başka bir FlexiKey süreci meşgul); kilitsiz sürdürülüyor")
        active[name] = owned
        try:
            yield owned
        finally:
            active.pop(name, None)
    finally:
        if owned:
            k32.ReleaseMutex(handle)
        k32.CloseHandle(handle)


def _parse_config_bytes(raw: bytes) -> Dict[str, Any]:
    try:
        data = json.loads(raw.decode('utf-8-sig'))  # Not Defteri'nin BOM'una toleranslı
    except (UnicodeDecodeError, ValueError) as exc:
        raise _CorruptConfig(str(exc)) from exc
    if not isinstance(data, dict):
        raise _CorruptConfig("kök nesne bir sözlük değil")
    return data


def _is_valid_config_bytes(raw: bytes) -> bool:
    try:
        _parse_config_bytes(raw)
        return True
    except _CorruptConfig:
        return False


def _read_config_file(path: str, attempts: int = 3) -> Dict[str, Any]:
    """Dosyayı okuyup ayrıştırır. Bozuk içerik -> _CorruptConfig; G/Ç hatası -> OSError."""
    last_error: Optional[OSError] = None
    for attempt in range(attempts):
        try:
            with open(path, 'rb') as handle:
                raw = handle.read()
            break
        except OSError as exc:  # geçici kilit (antivirus vb.) olabilir
            last_error = exc
            if attempt < attempts - 1:
                time.sleep(0.05)
    else:
        raise last_error  # type: ignore[misc]
    return _parse_config_bytes(raw)


# Gizli (parola vb.) kayıtlar: bellekte ve arayüzde düz metin, diskte DPAPI ile şifreli ("dpapi1:...").
# Çözülemeyen değer (başka hesap/makine) kaydı silmez: şifreli hali bellekte 'secret_blob' olarak taşınır ve
# yeniden yazılırken olduğu gibi geri konur; değer ise boş görünür.
SECRET_FLAG = 'is_secret'
LOCKED_BLOB = 'secret_blob'
# İçe aktarmada atlanan gizli öğenin nedeni (komut satırında skipped[].reason, pencerede yerelleştirilmiş metin)
SECRET_FROM_OTHER_ACCOUNT = 'secret_from_another_account'


def _secret_slots(settings: Dict[str, Any]) -> Iterator[Tuple[Dict[str, Any], str]]:
    """Gizli olabilecek (kayıt, değer anahtarı) çiftleri: düz metin yazan kısayollar ve düz genişletmeler."""
    for record in settings.get('hotkeys') or []:
        if isinstance(record, dict) and record.get('action_type') == 'text' and not record.get('is_rich'):
            yield record, 'action_value'
    for record in settings.get('expansions') or []:
        if isinstance(record, dict) and not record.get('is_rich'):
            yield record, 'replacement'


def is_secret_record(record: Any) -> bool:
    return isinstance(record, dict) and record.get(SECRET_FLAG) is True and not record.get('is_rich')


def is_locked_secret(record: Any) -> bool:
    """Değeri bu hesapta çözülemeyen gizli kayıt: yazılacak bir şey yok."""
    if not is_secret_record(record) or not record.get(LOCKED_BLOB):
        return False
    return not record.get('replacement', record.get('action_value'))


def secret_count(records: Any) -> int:
    """Değeri okunabilen gizli kayıt sayısı (dışa aktarmadan önce kullanıcıya sorulur)."""
    return sum(1 for r in records or [] if is_secret_record(r) and not is_locked_secret(r))


def exportable_records(records: Any, include_secrets: bool) -> List[Dict[str, Any]]:
    """Dosyaya yazılacak kayıtlar: gizliler yalnızca izin verilirse; çözülemeyenler ve iç alanlar hiç."""
    out: List[Dict[str, Any]] = []
    for record in records or []:
        if is_secret_record(record) and (not include_secrets or is_locked_secret(record)):
            continue
        out.append({k: v for k, v in record.items() if k != LOCKED_BLOB} if isinstance(record, dict) else record)
    return out


def _seal(settings: Dict[str, Any], strict: bool = False) -> Dict[str, Any]:
    """Diske yazılacak kopya: gizli değerler şifrelenir.

    Şifreleme deposu olmayan sistemlerde (Windows dışı) değer belgelendiği gibi olduğu gibi kalır. Windows'ta DPAPI
    bir değeri şifreleyemezse: pencere (strict=False) kaydı kaybetmemek için değeri olduğu gibi yazar ve günlüğe not
    düşer; komut satırı (strict=True) SecretNotSealed yükseltir ve hiçbir şey yazılmaz."""
    sealed = copy.deepcopy(settings)
    failed = 0
    for record, key in _secret_slots(sealed):
        blob = record.pop(LOCKED_BLOB, None)
        if record.get(SECRET_FLAG) is not True:
            continue
        value = record.get(key, '')
        if value:
            token = secret_store.protect(value)
            if token:
                record[key] = token
            elif secret_store.available():
                failed += 1
        elif blob:
            record[key] = blob
    if failed:
        if strict:
            raise SecretNotSealed(f"{failed} gizli değer şifrelenemedi")
        log_warning(f"{failed} gizli değer şifrelenemedi; şifrelenmeden kaydedildi")
    return sealed


def _unseal(settings: Dict[str, Any]) -> int:
    """Okunan ayarlardaki gizli değerleri çözer (yerinde). Çözülemeyenlerin sayısını döndürür."""
    locked = 0
    for record, key in _secret_slots(settings):
        if record.get(SECRET_FLAG) is not True or not secret_store.is_blob(record.get(key)):
            continue
        plain = secret_store.unprotect(record[key])
        if plain is None:
            record[LOCKED_BLOB] = record[key]
            record[key] = ''
            locked += 1
        else:
            record[key] = plain
    return locked


# Genişletme seçenekleri (yoksa eski davranış: tetikleyici birebir, Boşlukla, metin olduğu gibi)
CASE_KEY = 'case'               # "adapt": yazılan büyük/küçük harfe uy (yalnızca küçük harfli tetikleyici, düz metin)
CASE_ADAPT = 'adapt'
IMMEDIATE_KEY = 'immediate'     # true: Boşluk beklemeden genişlet
DYNAMIC_KEY = 'dynamic'         # true: {{tarih}}, {{pano}}, {{imleç}}, {{alan:...}} değişkenleri doldurulur

MAX_EXCLUDED_APPS = 200


def expansion_options(record: Any) -> snippets.Options:
    """Kaydın genişleme seçenekleri (geçersiz/eksik alanlar yok sayılır: eski kayıtlar eskisi gibi genişler)."""
    if not isinstance(record, dict):
        return snippets.Options()
    rich = bool(record.get('is_rich'))
    secret = is_secret_record(record)
    trigger = record.get('trigger', '')
    return snippets.Options(
        dynamic=record.get(DYNAMIC_KEY) is True and not secret,
        adapt_case=(record.get(CASE_KEY) == CASE_ADAPT and not rich and not secret
                    and snippets.is_case_adaptable(trigger if isinstance(trigger, str) else '')),
        immediate=record.get(IMMEDIATE_KEY) is True,
    )


def option_fields(record: Dict[str, Any]) -> Dict[str, Any]:
    """Kayda yazılacak seçenek alanları (yalnızca açık olanlar; eski sürüm bunları bilmese de kaydı yükler)."""
    options = expansion_options(record)
    out: Dict[str, Any] = {}
    if options.adapt_case:
        out[CASE_KEY] = CASE_ADAPT
    if options.immediate:
        out[IMMEDIATE_KEY] = True
    if options.dynamic:
        out[DYNAMIC_KEY] = True
    return out


def new_expansion_record(trigger: str, replacement: str, enabled: bool = True, is_rich: bool = False,
                         is_secret: bool = False, *, adapt_case: bool = False, immediate: bool = False,
                         dynamic: Optional[bool] = None) -> Dict[str, Any]:
    """Yeni genişletme kaydı: pencere ve komut satırı aynı biçimi yazar (gizlilik yalnızca düz metinde).
    dynamic=None: metinde tanınan bir değişken varsa açılır (gizli değerde hiç açılmaz)."""
    expansion = {
        'trigger': trigger,
        'replacement': replacement,
        'enabled': enabled,
        'is_rich': is_rich
    }
    if is_secret and not is_rich:
        expansion[SECRET_FLAG] = True
    if dynamic is None:
        dynamic = snippets.has_placeholders(replacement)
    requested = {CASE_KEY: CASE_ADAPT if adapt_case else None, IMMEDIATE_KEY: bool(immediate),
                 DYNAMIC_KEY: bool(dynamic)}
    expansion.update(option_fields({**expansion, **requested}))   # yalnızca geçerli ve açık olanlar yazılır
    return expansion


def normalize_excluded_apps(value: Any) -> List[str]:
    """Genişletme yapılmayan programlar: küçük harfli .exe adları, tekrar yok, en çok MAX_EXCLUDED_APPS (klasör yolu
    verilse de yalnızca dosya adı tutulur). Geçersiz girdi boş liste."""
    if not isinstance(value, list):
        return []
    out: List[str] = []
    for item in value:
        if not isinstance(item, str):
            continue
        name = item.replace('/', '\\').rsplit('\\', 1)[-1].strip().lower()
        if not name or len(name) > 260 or any(ch in name for ch in '<>:"|?*\x00') or name in out:
            continue
        out.append(name)
        if len(out) >= MAX_EXCLUDED_APPS:
            break
    return out


def search_hotkey_uses_ctrl_alt(value: Any) -> bool:
    """Kısayolda hem Ctrl hem Alt var mı? (AltGr ile yazılan karakterlerle çakışabilir.)"""
    if not isinstance(value, str):
        return False
    parts = {p.strip().lower() for p in value.split('+')}
    return bool(parts & {'ctrl', 'control'}) and 'alt' in parts


def valid_search_hotkey(value: Any) -> bool:
    """Hızlı Arama kısayolu ayarı: '' (kapalı) ya da en az bir değiştirici + bir tuş ("ctrl+alt+space")."""
    if not isinstance(value, str) or len(value) > 64:
        return False
    if not value.strip():
        return True
    parts = [p.strip().lower() for p in value.split('+') if p.strip()]
    modifiers = {'ctrl', 'control', 'alt', 'shift', 'win', 'windows', 'cmd', 'meta', 'super'}
    keys = [p for p in parts if p not in modifiers]
    return len(keys) == 1 and len(parts) >= 2


def _secret_flag(record: Dict[str, Any], can_be_secret: bool) -> Dict[str, Any]:
    """Temizlenmiş kayda eklenecek gizlilik işareti (yalnızca düz metin yazan kayıtlarda geçerlidir)."""
    if can_be_secret and record.get(SECRET_FLAG) is True and not record.get('is_rich'):
        return {SECRET_FLAG: True}
    return {}


def _clean_hotkey(record: Dict[str, Any]) -> Dict[str, Any]:
    return {
        'shortcut': record['shortcut'].strip(),
        'action_type': record['action_type'],
        'action_value': record['action_value'],
        'enabled': bool(record.get('enabled', True)),
        'is_rich': bool(record.get('is_rich', False)),
        **_secret_flag(record, record['action_type'] == 'text'),
    }


def _clean_expansion(record: Dict[str, Any]) -> Dict[str, Any]:
    return {
        'trigger': record['trigger'].strip(),
        'replacement': record['replacement'],
        'enabled': bool(record.get('enabled', True)),
        'is_rich': bool(record.get('is_rich', False)),
        **_secret_flag(record, True),
        **option_fields(record),
    }


def prepare_import(imported: Any, options: Dict[str, bool]) -> Dict[str, Any]:
    """İçe aktarılacak dosyayı doğrular; diske/belleğe hiçbir şey yazmaz.

    options: ImportExportDialog seçimleri (hotkeys/expansions/theme/behavior/update).
    Dönen sözlük:
      updates            -> ayarlara uygulanacak üst düzey anahtarlar (yalnızca geçerli değerler)
      hotkeys/expansions -> geçerli (temizlenmiş) kayıtlar (seçildiyse)
      dropped_hotkeys/dropped_expansions -> [(indeks, neden), ...]
      dropped_secrets    -> [{kind, index, name, reason}, ...]: değeri başka bir hesapta/bilgisayarda DPAPI ile
                            şifrelenmiş gizli öğeler (ham config.json); reason = SECRET_FROM_OTHER_ACCOUNT
      rejected           -> geçersiz olduğu için yoksayılan anahtarlar
    Kayıtlar katı doğrulanır: bilinen eylem türü, boş olmayan değer, doğru tipler.
    """
    if not isinstance(imported, dict):
        raise ValueError("İçe aktarılan dosyanın kökü bir sözlük değil")

    plan: Dict[str, Any] = {
        'updates': {}, 'hotkeys': [], 'expansions': [],
        'dropped_hotkeys': [], 'dropped_expansions': [], 'rejected': [],
        'dropped_secrets': [],
    }
    updates = plan['updates']

    for kind, validator, clean, value_key, name_key in (
            ('hotkeys', validate_hotkey_record, _clean_hotkey, 'action_value', 'shortcut'),
            ('expansions', validate_expansion_record, _clean_expansion, 'replacement', 'trigger')):
        if not (options.get(kind) and kind in imported):
            continue
        records = imported[kind]
        if not isinstance(records, list):
            plan['dropped_' + kind] = [(-1, "liste değil")]
            plan[kind] = updates[kind] = []
            continue
        kept: List[Dict[str, Any]] = []
        for index, record in enumerate(records):
            reason = validator(record, True)
            if reason is not None:
                plan['dropped_' + kind].append((index, reason))
                continue
            cleaned = clean(record)
            value = cleaned.get(value_key)
            if is_secret_record(cleaned) and secret_store.is_blob(value):
                # Ham config.json: değer bir hesabın DPAPI ile şifrelediği metin. Bu hesapta açılırsa düz metne çevrilir
                # (kaydederken bir kez şifrelenir); açılmazsa (başka hesap/bilgisayar) şifreli metin değer olarak
                # yazılmasın diye öğe atlanır.
                plain = secret_store.unprotect(value)
                if not plain:
                    plan['dropped_secrets'].append({
                        'kind': kind, 'index': index, 'name': cleaned.get(name_key, ''),
                        'reason': SECRET_FROM_OTHER_ACCOUNT,
                    })
                    continue
                cleaned[value_key] = plain
            kept.append(cleaned)
        plan[kind] = updates[kind] = kept

    def accept(key: str, check: Callable[[Any], bool]) -> None:
        if key not in imported:
            return
        if check(imported[key]):
            updates[key] = imported[key]
        else:
            plan['rejected'].append(key)

    is_bool = lambda v: isinstance(v, bool)
    if options.get('theme'):
        accept('theme', lambda v: isinstance(v, str) and 0 < len(v) <= 32)
    if options.get('behavior'):
        accept('start_minimized', is_bool)
        accept('show_notifications', is_bool)
        accept('expand_in_remote_windows', is_bool)
        if 'excluded_apps' in imported:
            if isinstance(imported['excluded_apps'], list):
                updates['excluded_apps'] = normalize_excluded_apps(imported['excluded_apps'])
            else:
                plan['rejected'].append('excluded_apps')
        accept('search_hotkey', valid_search_hotkey)
    if options.get('update'):
        # Güncelleme adresi yalnızca https olabilir (güncelleme akışı bu adresten indirir)
        accept('update_url', lambda v: isinstance(v, str) and (v == '' or v.lower().startswith('https://')))
        accept('auto_update_check', is_bool)
        accept('auto_update_install', is_bool)  # dışa aktarma bunu da yazar
        accept('last_update_check', lambda v: v is None or isinstance(v, str))
    return plan


def format_settings_warning(kind: str, detail: str, lang: Optional[str] = None) -> str:
    """SettingsManager.pop_warnings() çıktısını kullanıcıya gösterilecek metne çevirir."""
    from src.utils.locales import t
    key = f"settings_warn_{kind}"
    template = t(key, lang)
    if template == key:  # bilinmeyen tür: ham ayrıntıyı göster
        return detail
    if kind == 'invalid_records':
        count, _, path = detail.partition('|')
        return template.format(count, path)
    return template.format(detail)


def register_saved_items(settings: Dict[str, Any], hotkey_manager: Any) -> Dict[str, int]:
    """Kayıtlı kısayol ve genişletmeleri yöneticiye ekler.

    Kayıt başına hata yalıtımı: tek bozuk kayıt (eksik anahtar, geçersiz kısayol...) diğerlerinin
    yüklenmesini engellemez; hata loglanır. (Log'a kayıt içeriği yazılmaz: genişletmeler
    parola/e-posta gibi hassas metin içerebilir.)
    """
    counts = {'hotkeys': 0, 'hotkeys_failed': 0, 'expansions': 0, 'expansions_failed': 0}

    for index, record in enumerate(settings.get('hotkeys') or []):
        try:
            if isinstance(record, dict) and not record.get('enabled', True):
                continue
            reason = validate_hotkey_record(record)
            if reason is not None:
                raise ValueError(reason)
            if is_locked_secret(record):
                continue
            hotkey_manager.add_hotkey(
                record['shortcut'], record['action_type'], record['action_value'],
                record.get('is_rich', False), **({'secret': True} if is_secret_record(record) else {}),
            )
            counts['hotkeys'] += 1
        except Exception as exc:
            counts['hotkeys_failed'] += 1
            name = record.get('shortcut') if isinstance(record, dict) else None
            log_error(f"Kısayol kaydı #{index} ({name!r}) yüklenemedi, atlandı", exc)

    for index, record in enumerate(settings.get('expansions') or []):
        try:
            if isinstance(record, dict) and not record.get('enabled', True):
                continue
            reason = validate_expansion_record(record)
            if reason is not None:
                raise ValueError(reason)
            if is_locked_secret(record):
                continue
            options = expansion_options(record)
            hotkey_manager.add_expansion(
                record['trigger'], record['replacement'], record.get('is_rich', False),
                **({} if options.is_default else {'options': options}),
            )
            counts['expansions'] += 1
        except Exception as exc:
            counts['expansions_failed'] += 1
            name = record.get('trigger') if isinstance(record, dict) else None
            log_error(f"Genişletme kaydı #{index} ({name!r}) yüklenemedi, atlandı", exc)

    return counts


class SettingsManager:
    """Uygulama ayarlarını JSON ile yöneten sınıf"""

    # Süreçteki tüm SettingsManager örnekleri (UpdateChecker kendi örneğini yaratır) aynı
    # dosyayı paylaştığı için kilit ve uyarı listesi sınıf düzeyindedir.
    _lock = threading.RLock()
    _pending_warnings: List[Tuple[str, str]] = []
    _seen_warnings: set = set()
    # Dosyanın bu süreçteki son kendi kaydından / son "dışarıdan değişti mi?" sorusundan kalan imzası (yol -> imza) ve
    # kendi kaydımızdan hemen önce fark edilen dış değişiklikler (bkz. consume_external_change).
    _known_signatures: Dict[str, Any] = {}
    _external_pending: set = set()

    def __init__(self, settings_file: str = 'config.json', *, settings_path: Optional[str] = None):
        """settings_path verilirse (test/özel kurulum) doğrudan o dosya kullanılır;
        kullanıcı dizini çözümlemesi ve tohum dosyası atlanır."""
        self._is_primary = not settings_path
        if settings_path:
            self.settings_file = os.path.abspath(settings_path)
            self._seed_file = None
        else:
            user_path, seed_path = resolve_user_config(
                settings_file, APP_ID, get_application_path()
            )
            self.settings_file = user_path
            self._seed_file = seed_path

        self.default_settings = copy.deepcopy(DEFAULT_SETTINGS)
        self._quarantine_keys: set = set()
        # Son yüklemede atlanan geçersiz kayıt ve bu hesapta çözülemeyen gizli değer sayısı (komut satırı bildirir)
        self.last_load_info: Dict[str, int] = {'invalid_records': 0, 'locked_secrets': 0}

    # ------------------------------------------------------------------ yollar / uyarılar
    @property
    def backup_file(self) -> str:
        return self.settings_file + '.bak'

    def _signature_key(self) -> str:
        return os.path.normcase(self.settings_file)

    @classmethod
    def pop_warnings(cls) -> List[Tuple[str, str]]:
        """Kullanıcıya gösterilmeyi bekleyen (tür, ayrıntı) uyarılarını alır ve temizler."""
        with cls._lock:
            warnings, cls._pending_warnings = cls._pending_warnings, []
            return warnings

    @classmethod
    def _warn(cls, kind: str, detail: str) -> None:
        with cls._lock:
            key = (kind, detail)
            if key in cls._seen_warnings:
                return
            cls._seen_warnings.add(key)
            cls._pending_warnings.append(key)

    def _defaults(self) -> Dict[str, Any]:
        return copy.deepcopy(self.default_settings)

    # ------------------------------------------------------------------ yükleme
    def load_settings(self) -> Dict[str, Any]:
        """Ayarları kullanıcı config'inden yükle; yoksa dizindeki tohumu bir kez oku."""
        settings = self._load_settings()
        self._remember_language(settings)
        return settings

    def _remember_language(self, settings: Dict[str, Any]) -> None:
        """Kullanıcının dil seçimini locales'a bildirir (dil verilmeyen `t(anahtar)` çağrıları buna bakar).
        Yalnızca gerçek kullanıcı ayar dosyası sayılır: `settings_path` ile verilen test/özel dosyalar sızmaz."""
        if self._is_primary:
            from src.utils.locales import set_preferred_language
            set_preferred_language(settings.get('language'))

    def is_first_run(self) -> bool:
        """"İlk kurulum": ne kullanıcı ayar dosyası ne de (okunacak) tohum dosyası var. İlk `load_settings()` /
        `save_settings()` çağrısından ÖNCE sorulmalıdır (sonrasında dosya oluşur). `settings_path` ile verilen
        özel/test dosyaları hiçbir zaman ilk kurulum sayılmaz."""
        if not self._is_primary or os.path.isfile(self.settings_file):
            return False
        return not (self._seed_file and os.path.isfile(self._seed_file))

    def _load_settings(self) -> Dict[str, Any]:
        with self._lock:
            if os.path.isfile(self.settings_file):
                return self._load_user_file()

            if self._seed_file and os.path.isfile(self._seed_file):
                try:
                    settings = self._normalize(
                        _read_config_file(self._seed_file), self._seed_file, quiet=True
                    )
                except (_CorruptConfig, OSError) as exc:
                    log_error("Tohum ayar dosyası okunamadı, varsayılan kullanılıyor", exc)
                    return self._defaults()
                self.save_settings(settings)
                return settings

            return self._defaults()

    def load_settings_strict(self, quiet: bool = False) -> Dict[str, Any]:
        """Komut satırının okuması: kullanıcı ayar dosyası olduğu gibi okunur. Yoksa, okunamıyorsa ya da bozuksa
        SettingsUnavailable; tohum, yedek ya da varsayılan KULLANILMAZ ve dosyaya dokunulmaz (kurtarmayı uygulama
        açılırken kendisi yapar). quiet=True: salt okuma, geçersiz kayıtlar için uyarı ve yedek kopya yok."""
        with self._lock:
            path = self.settings_file
            if not os.path.isfile(path):
                raise SettingsUnavailable('missing', path)
            try:
                data = _read_config_file(path)
            except _CorruptConfig as exc:
                raise SettingsUnavailable('corrupt', str(exc)) from None
            except OSError as exc:
                raise SettingsUnavailable('unreadable', str(exc)) from None
            return self._normalize(data, path, quiet=quiet)

    def consume_external_change(self) -> bool:
        """Ayar dosyası bu sürecin dışından (komut satırı, elle düzenleme) değişti mi? Bu sürecin son kendi kaydından ya
        da son sorudan beri bakılır; ilk soru yalnızca başlangıç noktasını kaydeder (False). Kendi kaydımızdan hemen önce
        fark edilen dış değişiklik de sayılır (kayıt onu içerse de kısayollar henüz yüklenmedi). Uygulama açılışta
        başlangıç noktasını bununla alır; izleyicinin her turu read_external_change'i kullanır (değişikliği yalnızca
        dosya okunabildiyse tüketir)."""
        key = self._signature_key()
        with self._lock:
            current = _file_signature(self.settings_file)
            known = self._known_signatures.get(key, _UNSET)
            pending = key in self._external_pending
            self._external_pending.discard(key)
            self._known_signatures[key] = current
            return pending or (known is not _UNSET and current != known)

    def read_external_change(self) -> Optional[Dict[str, Any]]:
        """Açık pencerenin izleyicisi: dosya bu sürecin dışından değiştiyse onu KATI ve sessiz okur (bkz.
        load_settings_strict) ve ayarları döndürür; değişiklik yoksa None. Değişiklik yalnızca okuma başarılı olunca
        tüketilir. Dosya yoksa, okunamıyorsa (kilit) ya da bozuksa (elle düzenlemede yazım hatası, yarım yazılmış dosya)
        SettingsUnavailable yükselir (``signature``: o anki imza); yedeğe dönülmez, karantinaya alınmaz, dosyaya
        dokunulmaz ve imza tüketilmez: bir sonraki tur yeniden dener. İlk soru yalnızca başlangıç noktasını kaydeder."""
        key = self._signature_key()
        with self._lock:
            current = _file_signature(self.settings_file)   # okumadan ÖNCE: arada gelen yazma bir sonraki turda görünür
            known = self._known_signatures.get(key, _UNSET)
            if known is _UNSET:
                self._known_signatures[key] = current
                return None
            if key not in self._external_pending and current == known:
                return None
            try:
                settings = self.load_settings_strict(quiet=True)
            except SettingsUnavailable as exc:
                exc.signature = current
                raise
            self._external_pending.discard(key)
            self._known_signatures[key] = current
            return settings

    def _load_user_file(self) -> Dict[str, Any]:
        path = self.settings_file
        try:
            return self._normalize(_read_config_file(path), path)
        except _CorruptConfig as exc:
            return self._recover_from_corrupt(path, exc)
        except OSError as exc:
            # Dosya okunamadı (kilit/izin). Dosyaya DOKUNMA; yedeği ya da varsayılanı kullan.
            log_error("Ayar dosyası okunamadı", exc)
            restored = self._read_backup()
            if restored is not None:
                self._warn('read_failed_backup', path)
                return restored
            self._warn('read_failed_defaults', path)
            return self._defaults()

    def _read_backup(self) -> Optional[Dict[str, Any]]:
        backup = self.backup_file
        if not os.path.isfile(backup):
            return None
        try:
            return self._normalize(_read_config_file(backup), backup, quiet=True)
        except (_CorruptConfig, OSError) as exc:
            log_error("Yedek ayar dosyası da okunamadı", exc)
            return None

    def _recover_from_corrupt(self, path: str, exc: Exception) -> Dict[str, Any]:
        """Bozuk dosyayı sakla (üzerine yazılmasın), yedekten dön, olmazsa varsayılan."""
        log_error(f"Ayar dosyası bozuk: {path}", exc)
        saved_as = self._quarantine(path, 'corrupt', move=True)

        restored = self._read_backup()
        if restored is not None:
            log_warning("Bozuk ayar dosyası yerine .bak yedeğinden geri yüklendi")
            self._warn('corrupt_restored', saved_as or path)
            if saved_as is not None:  # config.json artık yok; geri yüklenen içerikle yeniden oluştur
                try:
                    self._write(restored)
                except Exception as write_exc:
                    log_error("Geri yüklenen ayarlar yazılamadı", write_exc)
            return restored

        log_warning("Bozuk ayar dosyası ve kullanılabilir yedek yok: varsayılan ayarlar kullanılıyor")
        self._warn('corrupt_defaults', saved_as or path)
        return self._defaults()

    def _quarantine(self, path: str, tag: str, move: bool) -> Optional[str]:
        """Dosyayı ``<path>.<tag>-<zaman>`` olarak saklar (taşır veya kopyalar); yolu döndürür."""
        try:
            stat = os.stat(path)
            key = (tag, stat.st_size, stat.st_mtime_ns)
            if not move and key in self._quarantine_keys:
                return None  # aynı içerik için tekrar tekrar kopya üretme
            stamp = time.strftime('%Y%m%d-%H%M%S')
            dest = f"{path}.{tag}-{stamp}"
            counter = 1
            while os.path.exists(dest):
                dest = f"{path}.{tag}-{stamp}-{counter}"
                counter += 1
            if move:
                try:
                    os.replace(path, dest)
                except OSError:
                    shutil.copy2(path, dest)  # taşınamadıysa (kilit) en azından kopyala
            else:
                shutil.copy2(path, dest)
            self._quarantine_keys.add(key)
            self._prune_quarantine(path, tag)
            log_warning(f"Ayar dosyası saklandı: {dest}")
            return dest
        except Exception as exc:
            log_error("Ayar dosyası saklanamadı", exc)
            return None

    @staticmethod
    def _prune_quarantine(path: str, tag: str) -> None:
        copies = sorted(glob.glob(glob.escape(f"{path}.{tag}-") + "*"))
        for old in copies[:-_MAX_QUARANTINE_COPIES]:
            try:
                os.remove(old)
            except OSError:
                pass

    def _normalize(self, data: Dict[str, Any], source: str, quiet: bool = False) -> Dict[str, Any]:
        """Varsayılanlarla birleştirir (derin kopya) ve geçersiz kayıtları ayıklar."""
        settings = {**self._defaults(), **copy.deepcopy(data)}

        dropped_total = 0
        for key, validator in (('hotkeys', validate_hotkey_record),
                               ('expansions', validate_expansion_record)):
            valid, dropped = split_valid_records(settings.get(key), validator)
            if dropped:
                dropped_total += len(dropped)
                for index, reason in dropped:
                    log_error(f"Geçersiz '{key}' kaydı atlandı (#{index}): {reason}")
            settings[key] = valid

        # Elle bozulmuş yeni ayarlar varsayılana döner (eski dosyalarda hiç yoktur: varsayılan zaten gelir)
        if not isinstance(settings.get('excluded_apps'), list):
            settings['excluded_apps'] = []
        else:
            settings['excluded_apps'] = normalize_excluded_apps(settings['excluded_apps'])
        if not valid_search_hotkey(settings.get('search_hotkey')):
            settings['search_hotkey'] = DEFAULT_SEARCH_HOTKEY

        locked = _unseal(settings)
        self.last_load_info = {'invalid_records': dropped_total, 'locked_secrets': locked}
        if locked and not quiet:
            self._warn('secret_locked', str(locked))

        if dropped_total and not quiet:
            # Sonraki kayıt bu kayıtları diskten silecek; önce bir kopyasını sakla.
            self._quarantine(source, 'invalid', move=False)
            self._warn('invalid_records', f"{dropped_total}|{source}")
        return settings

    # ------------------------------------------------------------------ kaydetme
    def _write(self, settings: Dict[str, Any], strict: bool = False) -> None:
        """strict=True (komut satırı): kilit şart, şifrelenemeyen gizli değer düz yazılmaz, günün ilk kaydından önce
        günlük kopya alınır."""
        # Önce bellekte serileştir: serileştirme (ve katı kipte şifreleme) hatası mevcut dosyaya hiç dokunmaz.
        payload = json.dumps(_seal(settings, strict=strict), indent=4, ensure_ascii=False).encode('utf-8')
        key = self._signature_key()
        with self._lock, _shared_file_lock(self.settings_file, required=strict):
            known = self._known_signatures.get(key, _UNSET)
            if known is not _UNSET and _file_signature(self.settings_file) != known:
                self._external_pending.add(key)   # dosya dışarıdan değişmişti: açık pencere yine de yeniden yüklesin
            if strict:
                self._keep_daily_copy()
            atomic_write_bytes(
                self.settings_file, payload,
                backup_path=self.backup_file, backup_validator=_is_valid_config_bytes,
            )
            self._known_signatures[key] = _file_signature(self.settings_file)

    def save_settings(self, settings: Dict[str, Any]) -> bool:
        """Ayarları kullanıcı dizinine atomik olarak kaydet (uygulama klasörüne yazılmaz)."""
        if not isinstance(settings, dict):
            log_error("Ayar kaydetme reddedildi: ayarlar sözlük değil")
            return False
        with self._lock:
            try:
                self._write(settings)
                self._remember_language(settings)
                return True
            except Exception as e:
                log_error("Ayar kaydetme hatası", e)
                return False

    @contextmanager
    def transaction(self, *, strict: bool = False) -> Iterator[Dict[str, Any]]:
        """Yükle-değiştir-kaydet dizisini kilit altında yapar; blok hatasız biterse kaydeder. Kilit süreçler arasıdır
        da: açık pencere ile komut satırı aynı anda yazarsa biri ötekinin değişikliğini ezmez.

            with settings_manager.transaction() as settings:
                settings['theme'] = 'dark'

        strict=True (komut satırı): dosya yoksa, okunamıyorsa ya da bozuksa ya da süreçler arası kilit beklenen sürede
        alınamazsa ('busy') blok çalışmadan SettingsUnavailable (yedekten ya da varsayılandan devam edilip, ya da kilitsiz
        üzerine yazılmaz); gizli bir değer şifrelenemezse SecretNotSealed, kayıt başarısızsa OSError yükselir (sessizce
        geçilmez). Kayıttan önce, o gün henüz alınmadıysa dosyanın bir kopyası ``config.json.daily.bak`` olarak saklanır.
        """
        with self._lock, _shared_file_lock(self.settings_file, required=strict):
            settings = self.load_settings_strict() if strict else self.load_settings()
            yield settings
            if strict:
                self._write(settings, strict=True)
            else:
                self.save_settings(settings)

    @property
    def daily_backup_file(self) -> str:
        return self.settings_file + '.daily.bak'

    def _keep_daily_copy(self) -> None:
        """Komut satırı yazmadan önce: bugün henüz alınmadıysa geçerli dosyanın bir kopyası (tek kopya; ertesi günün ilk
        değişikliği onu yeniler). ``.bak`` yalnızca bir kayıt geriye gider; bir ajanın art arda yaptığı değişikliklerden
        önce de geri dönülebilsin. Kopya alınamaması kaydı engellemez."""
        daily = self.daily_backup_file
        try:
            try:
                if time.localtime(os.stat(daily).st_mtime)[:3] == time.localtime()[:3]:
                    return
            except FileNotFoundError:
                pass
            with open(self.settings_file, 'rb') as handle:
                raw = handle.read()
            if _is_valid_config_bytes(raw):
                atomic_write_bytes(daily, raw)
        except OSError as exc:
            log_warning(f"Günlük ayar yedeği alınamadı: {exc}")

    def update(self, **values: Any) -> None:
        """Birkaç üst düzey anahtarı tek işlemde güncelle."""
        with self.transaction() as settings:
            settings.update(values)

    # ------------------------------------------------------------------ kısayollar
    def add_hotkey(self, shortcut: str, action_type: str, action_value: str, enabled: bool = True, is_rich: bool = False,
                   is_secret: bool = False):
        """Yeni kısayol ekle"""
        hotkey = {
            'shortcut': shortcut,
            'action_type': action_type,
            'action_value': action_value,
            'enabled': enabled,
            'is_rich': is_rich
        }
        if is_secret and action_type == 'text' and not is_rich:
            hotkey[SECRET_FLAG] = True
        with self.transaction() as settings:
            settings['hotkeys'].append(hotkey)

    def remove_hotkey(self, shortcut: str):
        """Kısayol sil"""
        with self.transaction() as settings:
            settings['hotkeys'] = [h for h in settings['hotkeys'] if h['shortcut'] != shortcut]

    def update_hotkey(self, old_shortcut: str, new_hotkey: Dict[str, Any]) -> bool:
        """Mevcut kısayolu güncelle. Kayıt bu arada (ör. komut satırından) silindiyse hiçbir şey kaydedilmez: False."""
        return self._replace('hotkeys', 'shortcut', old_shortcut, new_hotkey)

    def _replace(self, kind: str, field: str, old_value: str, new_record: Dict[str, Any]) -> bool:
        try:
            with self.transaction() as settings:
                items = settings[kind]
                for i, record in enumerate(items):
                    if record.get(field) == old_value:
                        items[i] = new_record
                        break
                else:
                    raise _Abort()
        except _Abort:
            return False
        return True

    def move_hotkey(self, old_index: int, new_index: int, expect: Optional[Tuple[str, str]] = None) -> bool:
        """Kısayolun listedeki yerini değiştir (sürükleyerek sıralama). Bkz. _move."""
        return self._move('hotkeys', old_index, new_index, expect)

    def _move(self, key: str, old_index: int, new_index: int, expect: Optional[Tuple[str, str]] = None) -> bool:
        """old_index'teki kaydı new_index'e taşır; taşındıysa True. expect=(taşınan kaydın, hedefteki kaydın item_key'i):
        pencerenin gösterdiği liste dosyadakiyle uyuşmuyorsa (bu arada komut satırı değiştirdi) dokunulmaz ve
        kaydedilmez."""
        try:
            with self.transaction() as settings:
                items = settings[key]
                if not (old_index != new_index and 0 <= old_index < len(items) and 0 <= new_index < len(items)):
                    raise _Abort()
                if expect is not None and (item_key(key, items[old_index]), item_key(key, items[new_index])) != tuple(expect):
                    raise _Abort()
                items.insert(new_index, items.pop(old_index))
        except _Abort:
            return False
        return True

    # ------------------------------------------------------------------ genişletmeler
    def add_expansion(self, trigger: str, replacement: str, enabled: bool = True, is_rich: bool = False,
                      is_secret: bool = False, *, adapt_case: bool = False, immediate: bool = False,
                      dynamic: Optional[bool] = None):
        """Yeni metin genişletme ekle (seçenekler: bkz. new_expansion_record)"""
        expansion = new_expansion_record(trigger, replacement, enabled, is_rich, is_secret,
                                         adapt_case=adapt_case, immediate=immediate, dynamic=dynamic)
        with self.transaction() as settings:
            settings['expansions'].append(expansion)

    def remove_expansion(self, trigger: str):
        """Metin genişletme sil"""
        with self.transaction() as settings:
            settings['expansions'] = [e for e in settings['expansions'] if e['trigger'] != trigger]

    def update_expansion(self, old_trigger: str, new_expansion: Dict[str, Any]) -> bool:
        """Mevcut metin genişletmeyi güncelle. Kayıt bu arada silindiyse hiçbir şey kaydedilmez: False."""
        return self._replace('expansions', 'trigger', old_trigger, new_expansion)

    def move_expansion(self, old_index: int, new_index: int, expect: Optional[Tuple[str, str]] = None) -> bool:
        """Metin genişletmenin listedeki yerini değiştir (sürükleyerek sıralama). Bkz. _move."""
        return self._move('expansions', old_index, new_index, expect)

    # ------------------------------------------------------------------ basit ayarlar
    def set_theme(self, theme: str):
        """Tema ayarla"""
        self.update(theme=theme)

    def set_start_minimized(self, enabled: bool):
        """Küçültülmüş başlat seçeneği"""
        self.update(start_minimized=enabled)

    def set_show_notifications(self, enabled: bool):
        """Bildirim göster seçeneği"""
        self.update(show_notifications=enabled)

    def set_update_url(self, url: str):
        """Güncelleme URL'si ayarla"""
        self.update(update_url=url)

    def set_auto_update_check(self, enabled: bool):
        """Otomatik güncelleme kontrolü"""
        self.update(auto_update_check=enabled)
