"""Hiçbir test GERÇEK kayıt defterine (HKCU Run dahil) yazamaz: yazma girişimi AssertionError verir.

Bir kardeş uygulamada bir test, kullanıcının gerçek "Açılışta Başlat" kaydını (HKCU Run) sessizce değiştirmişti (kaynaktan
çalışan uygulamanın yolu yazıldı). Bu koruma bunu kökten engeller: gerçek `winreg` modülünün YAZMA işlevleri kilitlenir,
yazma erişimiyle anahtar açmak da reddedilir. Okuma (ör. sistem teması) serbesttir. Sahte `winreg` enjekte eden testler
(test_consistency.FakeWinreg gibi `mock.patch.object(startup, "winreg", sahte)`) etkilenmez.

Her test dosyası bunu doğrudan ya da `_support` üzerinden içe aktarır (içe aktarmak yeter; çağrı gerekmez).
"""

from __future__ import annotations

REGISTRY_WRITE_ATTEMPTS: list[tuple] = []   # reddedilen girişimler (testler bakabilir)

_WRITE_NAMES = ("SetValueEx", "SetValue", "DeleteValue", "DeleteKey", "DeleteKeyEx", "CreateKey", "CreateKeyEx")
# yalnızca YAZMA bitleri (KEY_READ'in paylaştığı READ_CONTROL 0x20000 sayılmaz): SET_VALUE, CREATE_SUB_KEY, CREATE_LINK, DELETE
_WRITE_MASK = 0x0002 | 0x0004 | 0x0020 | 0x10000


def install() -> bool:
    """Korumayı kurar (ikinci çağrı bir şey yapmaz). Windows dışında `winreg` yoktur: False."""
    try:
        import winreg
    except ImportError:
        return False
    if getattr(winreg, "_flexikey_test_guard", False):
        return True

    def refuse(name):
        def blocked(*args, **kwargs):
            REGISTRY_WRITE_ATTEMPTS.append((name, args[:2]))
            raise AssertionError(f"testler gerçek kayıt defterine yazamaz: winreg.{name}{args[:2]}")
        return blocked

    for name in _WRITE_NAMES:
        if hasattr(winreg, name):
            setattr(winreg, name, refuse(name))

    real_open = winreg.OpenKey

    def guarded_open(key, sub_key, reserved=0, access=winreg.KEY_READ):
        if access & _WRITE_MASK:
            REGISTRY_WRITE_ATTEMPTS.append(("OpenKey(write)", (sub_key, access)))
            raise AssertionError(f"testler gerçek kayıt defterini yazma erişimiyle açamaz: {sub_key!r}")
        return real_open(key, sub_key, reserved, access)

    winreg.OpenKey = guarded_open
    winreg.OpenKeyEx = guarded_open
    winreg._flexikey_test_guard = True
    return True


install()
