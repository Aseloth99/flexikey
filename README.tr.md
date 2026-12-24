<div align="center">

# FlexiKey

**Kısa tetikleyicileri uzun metinlere çevirin, tuş birleşimlerine işler bağlayın; hepsi sistem tepsisinden.**

![Lisans: MIT](https://img.shields.io/badge/lisans-MIT-blue)
![Platform: Windows](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D6)
![Built with Rust](https://img.shields.io/badge/built%20with-Rust-B7410E?logo=rust&logoColor=white)
![Tauri 2](https://img.shields.io/badge/Tauri-2-24C8DB?logo=tauri&logoColor=white)
![Svelte 5](https://img.shields.io/badge/Svelte-5-FF3E00?logo=svelte&logoColor=white)

[English](README.md) | Türkçe

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/flexikey-dark.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/flexikey-light.webp">
  <img src="docs/images/flexikey-dark.webp" alt="FlexiKey ana penceresi" width="860">
</picture>

</div>

FlexiKey bir Windows masaüstü uygulamasıdır. `@mail` gibi kısa bir tetikleyici yazdığınızda, her programda kaydettiğiniz
metne dönüşür; düz ya da biçimli. Bir tuş birleşimi kaydettiğinizde de bir web sitesi açar, bir program başlatır, bir
sistem komutu çalıştırır, bir metin yazar ya da başka tuşlar gönderir. Uygulama sistem tepsisinde durur ve Windows ile
birlikte başlayabilir.

2. sürüm Rust ile baştan yazıldı (Tauri 2, Svelte 5 arayüz). 1. sürümün ayarlarını olduğu gibi okur; güncelleme bütün
kısayolları, genişletmeleri ve gizli metinleri korur.

## Öne çıkanlar

- Düz ve zengin (HTML) metin genişletme: tetikleyiciyi yazıp **Boşluk**'a basın ya da hemen genişlesin. Tetikleyici
  nasıl yazıldıysa metin de öyle yazılır (`imza`, `İmza`, `İMZA`); Türkçe i/İ ve ı/I doğru çevrilir.
- **Geri Silme ile Geri Al**: genişlemenin hemen ardından Geri Silme'ye basın, yazdığınız tetikleyici geri gelir.
- Değişkenler: istediğiniz biçimde ve kaydırmalı bugünün tarihi, saat, pano, imlecin duracağı yer ve genişlerken küçük bir
  formda sorulan alanlar. Listelerde küçük etiketler olarak görünürler.
- Kısayol başına altı iş türü: web sitesi aç, dosya ya da klasör aç, program çalıştır, yerleşik bir sistem komutu çalıştır
  (on grupta 75 komut), metin yaz (zengin metin ve değişkenler burada da çalışır) ya da başka tuşlar gönder.
- Tepsiden ya da kendi kısayolunuzla **Tümünü Duraklat**: devam edene kadar hiçbir şey genişlemez, hiçbir kısayol
  çalışmaz; tepsi simgesi bu sırada griye döner.
- **Hızlı Arama**: tetikleyiciyi hatırlamadan, tetikleyicisinden ya da metninden bir genişletmeyi bulup yazdırın.
- Her kartta kullanım sayısı (son kullanım ipucunda) ve kendi sürükle-bırak sıranızın yanında **En Çok Kullanılan**
  sırası.
- **Eşitleme**: OneDrive, Google Drive ya da ağınızdaki kendi klasörünüz üzerinden bütün bilgisayarlarınızda aynı kısaltmalar.
  Son değişiklik kalır, silinen her yerde silinir, kısayollar yalnızca isterseniz; bize ait bir sunucu yoktur.
- Değişikliklerden önce ayarların **otomatik yedekleri**; Ayarlar'da geri yükleme sayfası.
- Parolalar için gizli metin: listelerde, bildirimlerde ve günlükte hiç görünmez, Windows hesabınıza şifrelenerek
  saklanır.
- İsterseniz genişletme yapılmayan programlar (oyunlar, kod düzenleyiciler) ve uzak masaüstü pencereleri.
- İki tasarım, **Neumorfik** ve **Cam**; her biri açık, koyu ya da sistem temasıyla, on vurgu rengiyle; Türkçe ve
  İngilizce arayüz.
- Kısayolların, genişletmelerin ve ayarların yedeklenmesi ve taşınması; içe aktarmadan önce riskli işleri işaretleyen
  önizleme.
- Kendini güncelleyen exe: indirilen dosya sunucunun SHA-256 özetiyle denetlenir, yeni sürüm açılamazsa önceki sürüm
  kendiliğinden geri gelir.
- Betikler ve yapay zekâ ajanları için komut satırı (`--cli`, JSON Lines).

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/flexikey-dark-cam.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/flexikey-light-cam.webp">
  <img src="docs/images/flexikey-dark-cam.webp" alt="Cam tasarımı" width="860">
</picture>
</div>

## Özellikler

### Metin genişletme

| Tür | Davranış |
|---|---|
| Düz | Tetikleyiciyi yazıp **Boşluk**'a basar basmaz tetikleyici silinir, yerine metin yazılır. |
| Zengin (HTML) | Kalın, italik, altı çizili ve renk gibi biçimleri korur. Pano üzerinden yapıştırılır; panoda önceden ne varsa (metin, resim, dosya) sonra geri konur ve geri konan kopya pano geçmişine girmez. |

**Genişletme seçenekleri.** *Yazılışa Göre Büyük Harf*: `imza` metni yazıldığı gibi, `İmza` ilk harfi büyük, `İMZA`
tamamı büyük verir; adresler (e-posta, web) hiç değiştirilmez. *Boşluk Beklemeden Genişlet*: son harf yazılır yazılmaz
genişler ama bir kelimenin ortasında asla; bir işaretle başlayan tetikleyici (`;imza`) her yerde genişler.

**Geri alma.** Genişlemenin hemen ardından Geri Silme onu geri alır ve yazdığınız tetikleyiciyi bırakır (Ayarlar → Yazma
→ *Geri Silme ile Geri Al*, varsayılan olarak açık). Tuşun kendisi programa hiç ulaşmaz; hızlı basılan bir Geri Silme
metnin yarısını geride bırakamaz.

**Değişkenler.** Genişletme düzenleyicisindeki *Değişken Ekle* ekler; canlı önizleme o anki değerleri gösterir.

| Değişken | Verdiği |
|---|---|
| `{{tarih}}`, `{{date}}` | Bugünün tarihi (`18.12.2026`, İngilizce adıyla `2026-12-18`); `{{tarih:d MMMM yyyy, dddd}}` gibi bir biçim `d dd ddd dddd M MM MMM MMMM yy yyyy` harflerini kullanır, ay ve gün adları Türkçe ya da İngilizce |
| `{{tarih+1}}`, `{{tarih-2h}}`, `{{tarih+1a}}` | Gün, hafta (`h`/`w`), ay (`a`/`m`) ya da yıl (`y`) kaydırılmış tarih |
| `{{saat}}`, `{{time}}` | Şu anki saat (`HH:mm`, ya da `{{saat:h:mm AP}}` gibi bir biçim) |
| `{{pano}}`, `{{clipboard}}` | Panodaki düz metin |
| `{{imleç}}`, `{{cursor}}` | Metin yazıldıktan sonra imlecin duracağı yer |
| `{{alan:Ad}}`, `{{field:Name}}` | Genişlerken küçük bir formda sorulan değer; `{{alan:Unvan=Bay\|Bayan}}` seçenek sunar, `{{alan:Şehir=Ankara}}` varsayılan verir. Vazgeç tetikleyiciyi geri yazar. |

Tanınmayan `{{...}}` metni olduğu gibi kalır; gizli metinler değişken kullanmaz. *Değişkenleri Doldur* kapatılınca
süslü parantezler olduğu gibi yazılır. Pano metni en çok 10.000 karakter alınır; satır sonu içeren metin yazılmak yerine
yapıştırılır, böylece sohbet programları her Enter'da mesaj göndermez.

**Hızlı Arama.** Tepsi menüsünden ya da atadığınız bir kısayolla (Ayarlar → Yazma; önerilen: Ctrl+Shift+Boşluk). En iyi
eşleşme önce gelir (tetikleyicinin başı, sonra tetikleyicinin içi, sonra metin), Türkçe harfler düz karşılıklarıyla da
eşleşir, gizli değerler ne gösterilir ne aranır. **Enter** seçileni yazdığınız pencereye yazar.

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/flexikey-dark-hizli-arama.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/flexikey-light-hizli-arama.webp">
  <img src="docs/images/flexikey-dark-hizli-arama.webp" alt="Genişletmelerde Hızlı Arama" width="620">
</picture>
</div>

**Gizli (parola).** Metin yazan bir kısayolda ya da düz bir genişletmede işaretleyin. Değer her metin gibi yazılır; ama
listede noktalar görünür, bildirim yalnızca gizli bir metin yazıldığını söyler, günlük onu hiç tutmaz. Ayar dosyası onu
Windows DPAPI ile kullanıcı hesabınıza bağlı olarak şifreli saklar. Başka bir hesabın açtığı ayar dosyası şifreli
değerlere dokunmaz ve o öğeleri kilitli gösterir. Dışa aktarırken gizli değerlerin düz metin olarak yazılıp
yazılmayacağı sorulur; Hayır derseniz o öğeler dosyaya girmez.

**Yazarken gizlilik.** FlexiKey yalnızca son yazılan birkaç karakteri (en uzun tetikleyicinin bir fazlası kadar) tutar,
hiç genişletme yokken hiçbir şey tutmaz; iki saniyeden uzun bir aradan sonra yeni bir kelime başlar. **Enter** ve
**Tab** bir tetikleyiciyi asla genişletmez.

### Kısayol işleri

| İş | Yaptığı |
|---|---|
| Web Sitesi Aç | Adresi varsayılan tarayıcıda açar (`https://` yoksa eklenir). |
| Dosya/Klasör Aç | Dosyayı ya da klasörü varsayılan uygulamasıyla açar. |
| Program Çalıştır | Bir program başlatır; değer bağımsız değişken içerebilir. |
| Sistem Komutu | 75 yerleşik komuttan biri: güç, ekran, uygulamalar, medya, ses, pencereler ve masaüstleri, tarayıcılar, tarayıcı gezinmesi, hızlı erişim klasörleri, metin düzenleme. |
| Metin Yaz | Odaktaki pencereye bir metin yazar (düz ya da zengin, değişkenler dahil). |
| Klavye Kısayolu Gönder | Başka bir tuş birleşimi gönderir. |

Kapat, yeniden başlat, oturumu kapat ve geri dönüşüm kutusunu boşalt her zaman önce sorar (varsayılan yanıt **Hayır**).
İçe aktarılan kısayollar önce önizlenir; yıkıcı komutlar, program başlatmalar ve özel komut satırları işaretlenir.

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/flexikey-dark-genisletme.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/flexikey-light-genisletme.webp">
  <img src="docs/images/flexikey-dark-genisletme.webp" alt="Canlı önizlemeli genişletme düzenleyicisi" width="860">
</picture>
</div>

### Uygulama

| Alan | Ayrıntı |
|---|---|
| Listeler | İki sekme (Metin Genişletme, Klavye Kısayolları); tuşlar tuş kapağı biçiminde, bir kart çalıştığında "basılır". Arama, çoklu seçim, sürükle-bırak sırası ya da En Çok Kullanılan. Silinen bir öğe ardından gelen bildirimden geri getirilebilir. |
| Tepsi | Pencereyi kapatmak uygulamayı tepside tutar. Simgeye tıklamak pencereyi açar; menüde Göster/Gizle, Ayarlar, Tümünü Duraklat, Hızlı Arama, Yeniden Yükle, Tema ve Çıkış vardır. |
| Tek kopya | İkinci bir kopya açmak ilkinin penceresini öne getirir. |
| Açılışta Başlat | `HKCU\...\Run` altında bir değer (Tepside Simge Durumunda Başlat açıksa `--minimized` ile). |
| Ayarlar | Genel (dil, tasarım, tema, vurgu rengi, başlangıç seçenekleri, bildirimler), Yazma (geri alma, Hızlı Arama ve Tümünü Duraklat kısayolları, genişletme yapılmayan programlar, uzak masaüstü pencereleri, kullanım sayıları), Yedekleme (dışa aktar, içe aktar, otomatik yedekler), Eşitleme (klasör, diğer bilgisayarlar, kısayollar da), Güncellemeler, Hakkında. |

## Kurulum

**Resmî sürüm.** `FlexiKey.exe`'yi [macik.com.tr](https://macik.com.tr) adresinden indirin. Tek dosyadır, kurulum
gerektirmez. Güncellemelerin onu değiştirebilmesi için yazabildiğiniz bir klasöre (örneğin Masaüstü) koyun. Microsoft Edge
WebView2 Runtime gerekir; Windows 10 ve 11'de zaten vardır.

Her [GitHub sürümünde](https://github.com/Aseloth99/flexikey/releases/latest) bu deponun o sürüm etiketindeki kaynağından
derlenmiş bir exe de bulunur. Güncellemelerini resmî sürümle aynı kanaldan alır.

**Katılımsız kurulum:** aynı exe `FlexiKey-Katılımsız.exe` adıyla kaydedilirse (adında "Katılımsız" ya da "Katilimsiz"
geçen her ad olur) açıldığında FlexiKey'i soru sormadan ve yönetici izni istemeden geçerli kullanıcıya kurar:
`%LOCALAPPDATA%\Programs\FlexiKey` klasörüne gider, Başlat menüsü ve masaüstü kısayolları ile Ayarlar > Uygulamalar'da
bir kaydı olur; oradan kaldırılabilir (ya da `FlexiKey.exe --kaldir`, sessiz kaldırma için `--sessiz` ile). Başka her
adla exe taşınabilir uygulama olarak çalışır.

Yönetici olarak çalışan bir pencere kısayollarınızı ve genişletmelerinizi ancak FlexiKey de yönetici olarak çalışırken
alır.

Nerede ne saklanır:

| Ne | Nerede |
|---|---|
| Ayarlar | `%APPDATA%\FlexiKey\config.json` (önceki sağlam kopya `config.json.bak` olarak tutulur; 1. sürümle aynı dosya) |
| Otomatik yedekler | `%APPDATA%\FlexiKey\backups\` |
| Kullanım sayıları | `%APPDATA%\FlexiKey\usage.json` |
| Günlük | `%APPDATA%\FlexiKey\flexikey.log` (yazılan ya da gizli metin asla girmez) |
| Güncellemeden sonra önceki sürüm | Yeni sürüm bir dakika çalışana kadar `%LOCALAPPDATA%\FlexiKey\update\` |

## Kullanım

**Metin genişletme oluşturun**

1. **Metin Genişletme** sekmesinde **Yeni Genişletme**'ye tıklayın (`Ctrl+N`).
2. `@mail` gibi bir tetikleyici ve yazılacak metni girin (biçim ve değişkenler olabilir).
3. Kaydedin (`Ctrl+Enter`). Herhangi bir programda tetikleyiciyi yazıp **Boşluk**'a basın.

**Kısayol oluşturun**

1. **Klavye Kısayolları** sekmesinde **Yeni Kısayol**'a tıklayın (`Ctrl+N`).
2. Tuş kutusuna tıklayıp istediğiniz birleşime basın, örneğin `Ctrl+Shift+M`.
3. İşi seçip değerini girin, sonra kaydedin. Kısayol hemen çalışır.

### Penceredeki klavye kısayolları

| Tuşlar | İş |
|---|---|
| `Ctrl+N` | Geçerli sekmede yeni öğe |
| `Ctrl+F` | Listede ara |
| `Ctrl+A` | Bütün kartları seç |
| `Enter` | Odaktaki kartı düzenle |
| `Delete` | Seçili kartları sil (bildirimden geri getirilebilir) |
| `Esc` | Menüyü kapat, seçimi kaldır, sonra aramayı temizle |
| `Ctrl+Enter` | Düzenleyicide kaydet (`Esc` değişiklik yoksa düzenleyiciyi kapatır) |
| `Ctrl+Shift+V` | Metin düzenleyicide: biçimsiz yapıştır |

## Güncellemeler ve duyurular

FlexiKey açılıştan kısa süre sonra ve dört saatte bir `https://macik.com.tr/api/updates/check` adresini denetler
(Ayarlar → Güncellemeler'den kapatılabilir ya da oradaki **Güncellemeleri Denetle** ile hemen denetlenir). İstekte
uygulamanın adı ve sürümü vardır, başka bir şey yoktur. Daha yeni bir sürüm varsa başlık çubuğunda ve tepsi menüsünün
en üstünde **Güncelle · vX** düğmesi belirir; sürümü, boyutu ve notları gösteren bir pencere açar.

- İndirme adresi `https` olmalı ve `macik.com.tr`'ye ait olmalıdır; dosya bu işlemci için bir Windows programı olmalı ve
  sunucunun gönderdiği SHA-256 özetiyle eşleşmelidir.
- Çalışan exe yerinde değiştirilir ve uygulama yeniden başlar (pencere açıktıysa açık, değilse tepside). Yeni sürüm iki
  kez açılamazsa önceki sürüm geri gelir ve o sürüm bir daha önerilmez.
- **Güncellemeleri Otomatik Kur** açıksa (varsayılan), güncelleme uygulama boştayken kendiliğinden kurulur; yalnızca
  özet varsa.
- Exe'nin klasörü yazılabilir olmalıdır (Masaüstü olur; Program Files olmaz).

Sunucu bir duyuru da gönderebilir: pencerenin üstünde tek satır, düz metin; kapatılınca bir daha görünmez.

## Komut satırı (betikler ve yapay zekâ için)

`FlexiKey.exe --cli <komut> [seçenekler]` pencere açmadan genişletmeleri ve kısayolları listeler, ekler, siler, dışa ve
içe aktarır: tepsi simgesi, bildirim, güncelleme denetimi, klavye kancası, yazma ya da pano yoktur. FlexiKey açıkken de
çalışır; açık olan uygulama değişikliği yaklaşık bir saniye içinde yükler.

Standart çıktıdaki her satır bir JSON nesnesidir: ilerleme satırları `{"event":"progress",...}` ve en sonda tam olarak bir
sonuç, `{"ok":true,...}` ya da `{"ok":false,"error":{"code":"...","message":"..."}}`. Anahtarlar İngilizcedir. Çıkış
kodları: `0` başarılı, `1` iş başarısız, `2` yanlış komut, seçenek ya da değer. `--result DOSYA` sonucu bir dosyaya da
yazar.

| Komut | Yaptığı |
| --- | --- |
| `list` | `id`, `enabled` ve metin ya da işiyle genişletmeler ve kısayollar (`--kind expansions` ya da `--kind hotkeys`) |
| `add-expansion --trigger METİN --text METİN` | Metin genişletme ekler. `--text-stdin` metni standart girdiden okur; `--secret` gizli öğe olarak kaydeder |
| `remove --id ID` | `list`'teki `id` ile bir öğeyi siler (`expansion:<tetikleyici>` ya da `hotkey:<kısayol>`) |
| `export --out DOSYA` | Genişletmeleri ve kısayolları gizli öğeler olmadan bir dışa aktarma dosyasına yazar |
| `import DOSYA` | Dışa aktarma dosyasındaki, henüz olmayan öğeleri ekler. `--allow-risky` program başlatan, dosya açan, özel komut çalıştıran ya da kapatan, yeniden başlatan, oturumu kapatan veya geri dönüşüm kutusunu boşaltan kısayolları da alır |
| `status` | FlexiKey çalışıyor mu, ayar dosyası ve kaç öğe var |
| `help [komut]` | Bütün komutlar, seçenekler ve örnekler, JSON olarak |
| `version` | Uygulamanın sürümü |

```powershell
PS> .\FlexiKey.exe --cli add-expansion --trigger /imza --text "Saygılarımla" | ConvertFrom-Json | Select-Object ok
   ok
   --
 True
PS> Get-Content parola.txt | .\FlexiKey.exe --cli add-expansion --trigger /pw --secret --text-stdin
```

Gizli değerler hiçbir çıktıda görünmez. Gizli metin için `--text-stdin` tercih edin; `--text` değeri işlem listesinde ve
kabuk geçmişinde görünür. Standart çıktıdaki ASCII dışı karakterler `\uXXXX` olarak yazılır, böylece Windows PowerShell
5.1 onları doğru okur. Git Bash'te `/` ile başlayan bir tetikleyici için `//imza` yazın.

## Kaynaktan derleme

Gerekenler: Windows 10 ya da 11, [Rust](https://rustup.rs) (araç zinciri `rust-toolchain.toml`'da sabitlenmiştir; rustup
kendisi kurar), [Node.js](https://nodejs.org) 22 ya da daha yenisi.

```powershell
git clone https://github.com/Aseloth99/flexikey.git
cd flexikey
npm ci
npm run build
cargo build --release -p flexikey --features custom-protocol
```

Program `target\release\flexikey.exe`'dir. Geliştirirken `npm run tauri dev` arayüzü canlı yenilemeyle açar; tek başına
`npm run dev` arayüzü örnek verilerle tarayıcıda sunar. Geliştirme derlemesi kendini asla güncellemez.

Testler:

```powershell
cargo test --workspace
cargo clippy --workspace --all-targets
npm run check
npm test
cargo run -p fk-win --example clip_isolated
```

`cargo test` hiçbir şey yazmaz, panoya dokunmaz ve ayarlarınızı değiştirmez; Windows katmanının testleri zararsız tuşlar
kullanır. Pano gidiş-dönüş denemesi kendine ait özel bir pencere istasyonunda çalışır (son komut); panonuz olduğu gibi
kalır.

## Mimari

```
flexikey/
├── crates/
│   ├── fk-core/       saf mantık, Windows çağrısı yok: ayar modeli, kayıtlar, kısayol dilbilgisi, değişkenler,
│   │                  büyük/küçük harf uyumu, kelime izleyici ve tetikleyici dizini, Hızlı Arama sıralaması,
│   │                  içe/dışa aktarma, 75 sistem komutu, yedekler, kullanım sayıları
│   ├── fk-win/        Windows katmanı: klavye kancası, tuş adları, SendInput, pano (CF_HTML, saklama ve geri
│   │                  koyma), RegisterHotKey, DPAPI, atomik ayar dosyası, öndeki pencere, sistem komutları,
│   │                  kanca bekçisi
│   └── fk-engine/     motor iş parçacığı: her tuşa karar verir, genişletmeleri yazar, yapıştırır ve geri alır,
│                      işleri çalıştırır
├── src-tauri/         uygulama: pencereler, tepsi, açılır pencereler (Hızlı Arama, doldurma formu, onay),
│                      bildirimler, güncelleyici, katılımsız kurulum, açılışta başlatma, --cli
├── src/               Svelte 5 arayüz: ana pencere, düzenleyiciler, ayarlar, açılır pencereler, tepsi menüsü;
│                      app.css (Neumorfik) ve glass.css (Cam)
├── tests/             arayüz mantığının testleri (node --test)
└── docs/              README görselleri ve simge üreticisi (make_icons.py)
```

Klavye kancası tuş olaylarını yalnızca motor iş parçacığına iletir ve hemen döner; bir tuşu yalnızca Windows'un kayıt
edemediği bir kısayol (kilit tuşları gibi) için ve bir genişlemeyi geri almak için tutar. Motorun yazdığı her şey
işaretlidir; FlexiKey kendi tuşlarına asla tepki vermez.

## Lisans

[MIT](LICENSE) © 2026 Mustafa Açık
