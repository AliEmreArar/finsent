# Uygulamayı davet ettiğin kişilerle paylaşmak

FinSent herkese açık bir site olmadan, yalnızca seçtiğin kişilerin girebileceği biçimde paylaşılabilir.
Sen geliştirmeye devam edersin; hazır olan sürümü tek adımda yayınlarsın, arkadaşların aynı adreste
yenisini görür; gördüklerini uygulamanın içinden sana yazarlar.

İçindekiler: [nasıl çalışır](#nasıl-çalışır) · [bir kerelik kurulum](#bir-kerelik-kurulum) ·
[günlük kullanım](#günlük-kullanım) · [kişi eklemek ve çıkarmak](#kişi-eklemek-ve-çıkarmak) ·
[arkadaşların ne görür](#arkadaşların-ne-görür) · [geri bildirim](#geri-bildirim) ·
[maliyet ve sınırlar](#maliyet-ve-sınırlar) · [güvenlik](#güvenlik-neye-dayanıyor) ·
[sorun giderme](#sorun-giderme) · [geliştirirken](#geliştirirken)

## Nasıl çalışır

```
arkadaşının tarayıcısı
        │  https://finsent.alanadin.com
        ▼
Cloudflare Access ── e-postasına gelen tek kullanımlık kodla giriş; listede yoksa içeri alınmaz
        │
Cloudflare Tunnel ── senin bilgisayarından Cloudflare'e giden bağlantı (modemde port açılmaz)
        │
        ▼
senin bilgisayarın (Docker)
  ├─ web-public   yayın kopyası: yalnızca yayınladığın sürümü sunar, imzalı giriş olmadan yanıt vermez
  ├─ web          ev kopyası: http://localhost:8080, giriş yok, üzerinde çalıştığın sürüm
  └─ mysql, veri hattı …   ikisi aynı veriyi kullanır
```

- **İki kopya, tek veri.** Ev kopyası (`web`) çalışma klasöründeki kodu sunar: yarım kalmış işler
  yalnızca sana görünür. Yayın kopyası (`web-public`) `.release` klasöründeki kodu sunar; orası
  deponun yayınlanmış sürümüdür ve yalnızca `paylasim yayinla` deyince ilerler.
- **Kimin gireceğine Cloudflare'deki liste karar verir.** Arkadaşın adresi açar, e-postasını yazar,
  gelen altı haneli kodu girer. Şifre, hesap, uygulama kurulumu yok.
- **Uygulama Cloudflare'e körü körüne güvenmez.** Yayın kopyası her istekte Cloudflare'in imzaladığı
  giriş belirtecini kendisi doğrular; belirteç yoksa ya da geçersizse ne sayfa ne veri verir.
  Cloudflare tarafında bir ayar yanlış yapılsa bile kopya açık kalmaz.
- **Herkesin kendi alanı var.** Sanal portföyler, stratejiler, alarmlar ve grafik çizimleri kişiye
  özeldir. Piyasa verisi, analizler, takas, AKD, fon sayfaları herkes için aynıdır.

## Bir kerelik kurulum

Yarım saat kadar sürer. Adımlardaki menü adları Cloudflare'in Aralık 2026'daki belgelerinden
alındı; Cloudflare menüleri zaman zaman yeniden adlandırıyor, bir ad bulunamazsa aynı işi yapan
komşu menüye bak.

**Gerekenler**

- Bir Cloudflare hesabı (ücretsiz). Cloudflare hesapta iki adımlı doğrulamayı açmanı ister.
- **Cloudflare'e eklenmiş bir alan adı.** Adresin (`finsent.alanadin.com`) bunun altında olur.
  Alan adı yıllık ücretlidir; fiyatı satın alırken görürsün. Cloudflare'in kendi kayıt hizmetinden
  alınırsa ayrıca eklemek gerekmez.
- Cloudflare **Zero Trust** (ücretsiz plan). İlk açılışta bir plan seçtirir ve ödeme bilgisi
  ister; Cloudflare'in belgesine göre ücretsiz planda bu adım yine vardır ama ücret alınmaz.
- Paylaşım değişikliklerinin `main` dalında olması (yayın kopyası `main`'i sunar).

**1. Zero Trust'ı aç.** Cloudflare panelinde **Zero Trust**'ı seç, bir **ekip adı** (team name)
belirle. Giriş ekranının adresi `https://<ekip-adı>.cloudflareaccess.com` olur; ekip adını sonra
**Zero Trust > Settings** altında bulursun. Not et: `.env`'ye yazılacak.

**2. Tek kullanımlık kodla girişi ekle.** **Zero Trust > Integrations > Identity providers >
Add new identity provider > One-time PIN.** Yeni hesaplarda bu yöntem kendiliğinden gelmiyor;
eklemezsen arkadaşların Cloudflare hesabı olmadan giremez.

**3. Davet listesini oluştur.** **Zero Trust > Access controls > Policies > Add a policy.**

- Policy name: `FinSent davetliler`
- Action: **Allow**
- Rules: **Include** → seçici **Emails** → kendi adresin ve davet edeceğin kişilerin adresleri
- **Save**

Listeye "herkes" ya da bir alan adının tamamı gibi geniş kurallar koyma: buraya adı yazılmayan
kimse içeri alınmaz, ve öyle kalmalı.

**4. Access uygulamasını oluştur (tünel rotasından önce).** **Zero Trust > Access controls >
Applications > Create new application > Self-hosted and private > Add public hostname.**

- Alan adını seç, alt alan adı olarak örneğin `finsent` yaz (adres: `finsent.alanadin.com`).
- Access policies: 3. adımdaki politikayı ekle.
- Giriş yöntemi olarak yalnızca **One-time PIN** seçili olsun; tek yöntem varken
  **Apply instant authentication** açılırsa arkadaşların yöntem seçme ekranını görmez.
- Session Duration: oturumun ne kadar süreceği (varsayılan 24 saat).
- **Create.**

Sonra uygulamayı **Edit** ile aç, **Additional settings** altındaki **Application Audience (AUD)
Tag** değerini kopyala: `.env`'ye yazılacak.

Sıra önemli: Cloudflare'in belgesi Access uygulamasının rotadan önce kurulmasını ister, çünkü
önce rota kurulursa adres o an herkese açık olur. (FinSent o durumda da kapalı kalır, çünkü
belirteci kendisi doğrular; yine de sırayı bozma.)

**5. Tüneli oluştur.** **Networking > Tunnels > Create a tunnel**, ad olarak `finsent` yaz,
**Create Tunnel.** Açılan kurulum ekranında bir komut gösterilir. **Komutu çalıştırma**; içindeki
`eyJ` ile başlayan uzun dizi tünel belirtecidir, yalnızca onu kopyala. (Sonradan yeniden görmek
için: **Networking > Tunnels > tünel > Overview > Add a replica**.)

Bu belirteç bir sırdır: elinde olan herkes tüneli çalıştırabilir. `.env` dışında hiçbir yere
yazma, sohbete yapıştırma, kimseye gönderme. Sızdığını düşünürsen aynı sayfadaki **Refresh
token** ile yenile ve `.env`'yi güncelle.

**6. Değerleri `.env`'ye yaz** (depo klasöründeki `.env`; yoksa `finsent.bat` bir kez çalışınca
oluşur). Satırların sonuna açıklama ekleme:

```
CLOUDFLARE_TUNNEL_TOKEN=eyJ...
FINSENT_ACCESS_TEAM=ekip-adın
FINSENT_ACCESS_AUD=4. adımda kopyaladığın AUD değeri
FINSENT_PUBLIC_URL=https://finsent.alanadin.com
FINSENT_OWNER_EMAILS=senin-adresin@ornek.com
```

`FINSENT_OWNER_EMAILS` senin giriş adresindir (birden çoksa virgülle). Paylaşılan adresten bu
adresle girdiğinde misafir değil sahip sayılırsın: evdeki portföylerini, stratejilerini ve Sistem
sayfasındaki Paylaşım kartını görürsün.

**7. Paylaşımı başlat.** `paylasim.bat` dosyasına çift tıkla, **1**'i seç. Betik uygulamayı
açar, yayın kopyasını hazırlar, kopyanın girişsiz isteklere kapalı olduğunu dener ve ancak ondan
sonra tüneli başlatır. Cloudflare'deki tünel ekranı birkaç saniye içinde bağlantıyı görür.

**8. Rotayı ekle.** **Networking > Tunnels > tünel > Routes > Add route > Published
application.**

- Alt alan adı ve **Domain**: 4. adımdaki adresin aynısı (`finsent` + alan adın)
- **Service URL**: `http://web-public:80`
- **Add route**

İstersen rotanın **Additional application settings** bölümündeki **Protect with Access**
seçeneğini de aç: tünel de belirteci denetler, üçüncü bir kat olur.

**9. Dene.** Adresi tarayıcının gizli penceresinde aç: Cloudflare'in giriş ekranı gelmeli. Kendi
adresini yaz, gelen kodu gir; uygulama açılmalı. Sonra listede olmayan bir adresle dene: kod
gelmemeli. `paylasim.bat` içindeki **4 (Durum)** tünelin bağlı olduğunu ve yayındaki sürümü
gösterir.

## Günlük kullanım

| İş | Windows | Git Bash / Linux / macOS |
|---|---|---|
| Paylaşımı başlat | `paylasim.bat` → 1, ya da `paylasim.bat baslat` | `./paylasim.sh baslat` |
| Yeni sürümü yayınla | `paylasim.bat` → 2, ya da `paylasim.bat yayinla` | `./paylasim.sh yayinla` |
| Paylaşımı durdur | `paylasim.bat` → 3, ya da `paylasim.bat durdur` | `./paylasim.sh durdur` |
| Durum | `paylasim.bat` → 4, ya da `paylasim.bat durum` | `./paylasim.sh durum` |

**Geliştirmek ve yayınlamak.** Çalışma klasöründe ne yaparsan yap arkadaşların görmez: onlar
`.release` klasöründeki sürümü kullanır. Bir iş bitince `main`'e birleştir, sonra *yayınla*.
Yayın anında olur (PHP derleme istemez); açık sayfalarda birkaç dakika içinde "Uygulamanın yeni
sürümü yayınlandı · Yenile" bildirimi çıkar, sayfayı yeni açanlar doğrudan yeni sürümü görür.

- Başka bir sürümü yayınlamak ya da geri almak: `paylasim.bat yayinla <commit ya da dal>`.
- Giriş katmanı olmayan eski bir sürüm yayınlanamaz: betik bunu yayından önce denetler.
- `backend/composer.json` değiştiyse (yeni PHP kütüphanesi) yayından sonra bir kez:
  `docker compose --profile share up -d --build web-public`.
- Veritabanı iki kopyanın ortağıdır. Bir sürüm tabloya sütun ekliyorsa sorun olmaz; sütun silen
  ya da anlamını değiştiren bir sürümü önce yayınla, sonra ev kopyasında kullan.

**Bilgisayar açık olmalı.** Site senin bilgisayarında çalışır: bilgisayar kapalıyken ya da
uykudayken adres açılmaz, arkadaşların Cloudflare'in hata sayfasını görür. Paylaşım açıkken
Windows'un uyku ayarını buna göre seç. Docker yeniden başladığında yayın kopyası, tünel ve
veritabanı kendiliğinden kalkar (Docker Desktop'ın "oturum açılınca başlat" ayarı açıksa
bilgisayar yeniden başladıktan sonra da); veri hattı için yine `finsent.bat` gerekir.

**Tüneli güncel tutmak.** Arada bir: `docker compose --profile share pull tunnel`, sonra
`paylasim.bat baslat`.

## Kişi eklemek ve çıkarmak

**Eklemek.** **Zero Trust > Access controls > Policies > FinSent davetliler > Edit**, **Emails**
kuralına adresi ekle, **Save**. Kişiye adresi gönder; başka bir şey yapması gerekmez.

**Çıkarmak.** Aynı yerden adresi sil. E-posta kuralı yalnızca girişte denetlenir, bu yüzden açık
bir oturum süresi dolana kadar (varsayılan 24 saat) sürer. Hemen kesmek için:
**Zero Trust > Team & Resources > Users**, kişiyi seç, **Action > Revoke**.

Kişinin portföyleri, stratejileri ve yazdıkları veritabanında kalır; yeniden eklenirse bıraktığı
yerden devam eder.

**Kim girmiş?** Evdeki ya da paylaşılan kopyada **Sistem** sayfasının altındaki **Paylaşım**
kartı: giriş yapan her adres, ilk ve son girişi, yapay zekâ kullanımı, portföy, strateji ve mesaj
sayısı. Tanımadığın bir adres görürsen politikadaki listeyi gözden geçir.

## Arkadaşların ne görür

- **Giriş.** Adresi açınca Cloudflare'in ekranı: e-posta → **Send login code** → kod. Kod 10
  dakika geçerlidir ve `noreply@notify.cloudflare.com` adresinden gelir (gereksiz klasörüne
  düşebilir). Listede olmayan bir adrese kod gönderilmez, ama ekran yine "kod gönderildi" der:
  "kod gelmedi" diyen birinin adresini önce listede ara.
- **İlk giriş notu.** Yatırım tavsiyesi olmadığını, verinin kişisel kullanım için olduğunu ve
  başkasıyla paylaşılmayacağını, kendi alanının kendine özel olduğunu, yapay zekâ kotasını ve
  geri bildirim düğmesini anlatır.
- **Kendi alanı.** İlk ziyarette boş bir sanal portföy açılır. Portföyleri, stratejileri,
  alarmları ve çizimleri yalnızca ona görünür; senin ve diğer davetlilerin olanlarını göremez.
  Bir stratejiyi portföyüne bağlarsa günlük veri hattı onu da izler.
- **Yapay zekâ.** Asistan, strateji üretimi, metin analizi ve canlı X araması günde 30 kullanımla
  sınırlıdır (kenar çubuğunda "Yapay zekâ: bugün 3/30"). Kota dolunca ücretsiz yedeği olan
  özellikler ona düşer (kural tabanlı strateji çevirici, sözlük, çevrimdışı değerlendirme),
  diğerleri nedenini söyler.
- **Çıkış.** Üstteki ad düğmesi → **Çıkış yap.**
- **Telefon.** Menü ekranın altında yana kaydırılan tek satırdır.

## Geri bildirim

Her sayfanın üst çubuğunda konuşma balonu düğmesi var.

- **Davetli:** tür seçer (Hata / Öneri / Soru), yazar, gönderir. Bulunduğu sayfa, piyasa, ekran
  boyutu ve tarayıcısı mesaja eklenir. Altında daha önce yazdıklarını ve senin yanıtını görür.
- **Sen:** aynı düğme gelen kutusunu açar; yeni mesaj sayısı düğmenin üstünde durur. Her mesajı
  **Okundu** ya da **Tamamlandı** diye işaretleyebilir, **Yanıtla** ile yanıt yazabilirsin; yanıt
  yalnızca yazan kişiye görünür ve düğmesinde bir işaret çıkar.

Mesajlar `feedback` tablosunda durur.

## Maliyet ve sınırlar

- **Grok.** Davetlilerin her yapay zekâ kullanımı senin anahtarından gider. Kişi başı günlük
  sınır `FINSENT_GUEST_LLM_PER_DAY` (varsayılan 30), bütün davetlilerin toplamı
  `FINSENT_GUEST_LLM_TOTAL_PER_DAY` (varsayılan 200). `0` yazarsan yapay zekâ davetlilere
  kapanır. Sınırlar çağrı sayısıdır, para değil: bir asistan mesajı birkaç adım ve web araması
  içerebilir. İlk haftalarda xAI panelinden gerçek harcamaya bak, sınırı ona göre ayarla.
  Davetli canlı X aramasını zorlayamaz: o gün yapılmış arama varsa onu görür.
- **Fiyat kaynakları.** Gecikmeli canlı fiyatlar Yahoo ve Binance'ten senin bilgisayarının
  adresiyle istenir (sembol başına önbellekli). Kişi sayısı arttıkça istek de artar.
- **Veri lisansı.** Giriş denetimi siteyi kapalı tutar, veriyi paylaşma hakkı vermez. Fiyat,
  takas ve aracı kurum verileri lisanslı kaynaklardan gelir ve hiçbiri yeniden dağıtım için
  lisanslı değil. Küçük, kapalı bir arkadaş çevresi ile ticari bir ürün aynı şey değildir; ücret
  almak ya da çevreyi büyütmek veri lisansı gerektirir. Karar senin.
- **Gizlilik.** Kimin ne zaman girdiğini ve ne yazdığını görürsün; e-posta adresleri
  veritabanında (`app_users`, `feedback` ve kişisel tabloların `owner` sütunu) durur.
  Davetlilerine bunu söylemek iyi olur; ilk giriş notu geri bildirimlerin adresle birlikte sana
  gittiğini yazıyor.
- **Yatırım tavsiyesi değildir.** Uygulama bunu söyler; sen de söyle.

## Güvenlik: neye dayanıyor

1. **Cloudflare Access** listede olmayanı kenarda durdurur; listede olan e-postasına gelen kodla
   girer.
2. **Uygulamanın kendi doğrulaması** (`FinSent\Auth`, `FinSent\AccessToken`): yayın kopyası
   Cloudflare'in imzaladığı belirteci her istekte doğrular: imza (ekibinin anahtarlarıyla), ekip
   adresi, uygulamanın AUD değeri, süre ve e-posta. Biri eksikse yanıt 401'dir.
3. **Betiğin denemesi:** her başlatmada ve her yayında yayın kopyasına girişsiz bir istek atılır;
   yanıt 401 değilse paylaşım o an durdurulur.
4. **Yayın kopyası dışarıya port açmaz:** yalnızca tünelden ve bu bilgisayarın içinden
   (`127.0.0.1:8090`) erişilir.
5. **Başka sitelerden gelen yazma istekleri** reddedilir (bir sayfa, ziyaretçinin oturumuyla emir
   veremez).

Bilinmesi gerekenler:

- **Ev kopyası giriş istemez.** `http://localhost:8080` bu bilgisayarda sahibindir. Docker bu
  portu ağdaki diğer cihazlara da açabilir (Windows güvenlik duvarına bağlı); ortak bir ağdaysan
  bunu aklında tut.
- **Davetlilerin yazdığı strateji kodu** kendi tarayıcılarında, ağ erişimi olmayan bir kum
  havuzunda çalışır. Bir portföye bağlanan strateji veri hattında, ağı ve sırları olmayan ayrı
  bir kapta çalışır; orada yalnızca sanal emir üretebilir.
- **Tünel belirteci** `.env`'dedir; `.env` depoya girmez.

**Öz-test.** Giriş ve veri ayrımı kuralları değiştiğinde:

```
python backend/tests/e2e/share_selftest.py
```

Çalışan sistemin yanında geçici bir yayın kopyası açar, kendi ürettiği anahtarla imzaladığı
belirteçlerle üç uydurma ziyaretçi olarak girer ve 76 şeyi dener: belirteçsiz hiçbir şeyin
açılmadığını, geçersiz belirteçlerin reddedildiğini, davetlilerin birbirinin ve sahibin verisini
göremediğini, sahibin görebildiğini, geri bildirimi, başka siteden gelen yazmayı ve kotayı. Dış
servise gitmez, yazdığı satırları siler.

## Sorun giderme

| Belirti | Neden ve çözüm |
|---|---|
| Adres açılmıyor, Cloudflare hata sayfası | Tünel bağlı değil: bilgisayar kapalı ya da uykuda, Docker kapalı, ya da paylaşım durdurulmuş. `paylasim.bat durum`, gerekirse `baslat`. |
| Giriş ekranı gelmeden uygulama "Giriş gerekli" diyor | Adres için Access uygulaması yok ya da başka bir adrese kurulmuş (4. adım). Uygulama kapalı kalır; Access uygulamasını düzelt. |
| "Giriş doğrulanamadı: belirteç başka bir uygulama için düzenlenmiş" | `.env`'deki `FINSENT_ACCESS_AUD` bu Access uygulamasının değeri değil. |
| "Giriş doğrulanamadı: belirteç başka bir kuruluş için düzenlenmiş" | `FINSENT_ACCESS_TEAM` ekip adınla aynı değil. |
| Betik "ayarlarını kabul etmedi" diyor | `FINSENT_ACCESS_TEAM` ya da `FINSENT_ACCESS_AUD` boş ya da biçimi yanlış (satır sonunda açıklama kalmış olabilir). |
| Kod e-postası gelmiyor | Adres politikada yok (Cloudflare o durumda e-posta göndermez), ya da e-posta gereksiz klasöründe. |
| Düğmeler "Bu istek uygulamanın kendi sayfasından gelmiyor" diyor | `FINSENT_PUBLIC_URL` adresle aynı değil; düzeltip `paylasim.bat baslat`. |
| "Bağlantı kesildi ya da oturumun sona erdi" | Oturum süresi dolmuş: **Yeniden giriş yap**. Sık oluyorsa Access uygulamasındaki Session Duration'ı uzat. |
| Yeni sürüm görünmüyor | `paylasim.bat durum` yayındaki sürümü ve `main`'de bekleyen değişiklik sayısını gösterir; `yayinla` unutulmuş olabilir. |
| `.env`'yi değiştirdim, etkisi yok | Kaplar ayarı başlarken okur: `paylasim.bat baslat`. |

## Geliştirirken

**Misafir gözüyle bakmak.** Cloudflare olmadan, ev kopyasının yanında geçici bir kopya:

```
docker compose run -d --no-deps --name finsent-misafir -p 127.0.0.1:8092:80 -e FINSENT_ACT_AS=deneme@ornek.com web
```

`http://localhost:8092` o adresle giriş yapmış bir davetlinin gördüğünü gösterir (çalışma
klasöründeki kodla). İş bitince `docker rm -f finsent-misafir`. `FINSENT_ACT_AS` yalnızca giriş
istemeyen kopyada okunur; yayın kopyası onu hiç dikkate almaz.

**Kişisel tablolar.** `paper_accounts`, `strategies`, `alerts`, `drawings` ve `feedback`
tablolarında `owner` sütunu vardır: sahibin satırlarında boş, davetlinin satırlarında e-postası.
Yeni bir kişisel tablo eklersen aynı sütunu koy, sorgularını `Auth::owner()` ile süz ve öz-teste
"öbür davetli göremiyor" denemesini ekle.

**Ücretli bir çağrı eklersen** önce `Usage::charge('tür')` ya da ücretsiz yedeği varsa
`Usage::allow('tür')` çağır.

**Yalnızca sahibe açık bir uç** `Auth::requireOwner()` ile başlar.

## Sonraki adım: hep açık bir adres

Bilgisayarın kapalıyken de açık kalsın istersen aynı kurulum küçük bir Linux sunucuda ya da hep
açık duran bir cihazda çalışır: depo ve `.env` oraya kopyalanır, `./paylasim.sh baslat`
çalıştırılır; Cloudflare tarafında hiçbir şey değişmez (tünel belirteci aynıdır). Veri hattının
da orada çalışması gerekir; 16 GB'lık bu bilgisayarda tek seferde bir ağır iş kuralı orada da
geçerlidir. Bu, ayrı bir iş olarak planlanmalı.
