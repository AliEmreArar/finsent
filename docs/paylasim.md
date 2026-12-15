# Uygulamayı davet ettiğin kişilerle paylaşmak

FinSent herkese açık bir site olmadan, yalnızca senin onayladığın kişilerin girebileceği biçimde
paylaşılabilir. Bir bağlantı verirsin; giren kişi adını, e-postasını ve kendi seçtiği bir şifreyi
yazar; istek sana e-postayla gelir; onaylarsın. Sonra her cihazdan e-posta ve şifresiyle girer.
Sen geliştirmeye devam edersin, hazır olan sürümü tek adımda yayınlarsın; gördüklerini uygulamanın
içinden sana yazarlar. Alan adı ve ücretli hizmet gerekmez.

İçindekiler: [nasıl çalışır](#nasıl-çalışır) · [hemen denemek](#hemen-denemek) ·
[onay e-postası](#onay-e-postası) · [günlük kullanım](#günlük-kullanım) ·
[kişileri yönetmek](#kişileri-yönetmek) · [arkadaşların ne görür](#arkadaşların-ne-görür) ·
[geri bildirim](#geri-bildirim) · [hep açık kalması için](#hep-açık-kalması-için-nerede-barınır) ·
[Render + TiDB kurulumu](#hep-açık-kopya-render--tidb-cloud) ·
[kendi alan adınla](#kendi-alan-adınla-kalıcı-adres-ve-cloudflare-access) ·
[maliyet ve sınırlar](#maliyet-ve-sınırlar) · [güvenlik](#güvenlik-neye-dayanıyor) ·
[sorun giderme](#sorun-giderme) · [geliştirirken](#geliştirirken)

## Nasıl çalışır

```
arkadaşın ── bağlantı (içinde davet kodu) ──> giriş sayfası, "Davetle kayıt ol": ad + e-posta + şifre
                                                   │  ekranında 6 haneli doğrulama kodu, bekler
                                                   ▼
sen ── e-posta: "Ayşe kayıt olmak istiyor (kod 040 760)" ── bağlantıyı aç ── Onayla / Reddet / Engelle
       (aynı istek uygulamada, Sistem sayfasında da durur)
                                                   │
                                                   ▼
arkadaşının bekleyen sayfası kendiliğinden açılır; sonra her cihazdan "Giriş yap": e-posta + şifre
```

- **Davet kodu bağlantının içindedir.** Kodu bilmeyen biri istek bile gönderemez; adresi bulan bir
  yabancı gelen kutunu dolduramaz. Kodu Sistem sayfasından yenileyebilirsin.
- **Bir kez onay, sonra şifre.** Onayladığın istek bekleyen cihazı içeri alır ve kayıtta yazılan
  şifreyi kişinin şifresi yapar. Arkadaşın sonra başka bir telefondan ya da bilgisayardan giriş
  sayfasının *Giriş yap* sekmesinde e-posta ve şifresiyle girer; yeni onay gerekmez, sana yalnızca
  "yeni bir cihazdan girdi" e-postası gelir (o adresle daha önce girilmemiş bir tarayıcıysa).
- **Oturum süresi.** *Beni hatırla* işaretliyse oturum 30 gün sürer (14 gün kullanılmazsa biter);
  işaretli değilse tarayıcı kapanınca, en geç 12 saatte (2 saat kullanılmazsa daha önce) biter.
  Süre kullanıldıkça uzamaz. Şifreden önce açılmış oturumlar açıldıktan en geç 45 gün sonra biter.
- **Yazılan e-posta bir etikettir, kanıt değil.** Uygulama yalnızca sana e-posta gönderir;
  ziyaretçinin o adresin sahibi olduğunu sınayamaz. İlk kayıtta onayladığın şey bekleyen cihazdır.
  Emin olmak için arkadaşına ekranındaki kodu sor: e-postandaki kodla aynıysa bekleyen odur. Zaten
  içeride olan bir adres adına yeni istek gelirse (şifresi yoksa "yeni cihaz", varsa "şifre
  yenileme") e-posta ve uygulama bunu ayrıca belirtir.
- **Senin girişin farklıdır.** Kimse onayla "sahip" olamaz ve sahibin şifresi yoktur. Giriş
  sayfasının altındaki *Uygulamanın sahibi misin? Giriş bağlantısı iste* formuna kendi adresini ve
  davet kodunu yazarsan sana bir giriş bağlantısı gelir (30 dakika, tek kullanım); oturum
  bağlantıyı açtığın tarayıcıda açılır.
- **İki kopya, tek veri.** Evdeki kopya (`http://localhost:8080`) üzerinde çalıştığın sürümdür ve
  giriş istemez. Arkadaşların ayrı bir "yayın kopyası" görür; o yalnızca `paylasim yayinla`
  deyince güncellenir.
- **Herkesin kendi alanı var.** Sanal portföyler, stratejiler, alarmlar ve grafik çizimleri kişiye
  özeldir. Piyasa verisi ve analiz sayfaları herkes için aynıdır.

## Hemen denemek

Hesap, alan adı ve ayar gerekmez; paylaşım değişikliklerinin `main` dalında olması yeterli.

1. `paylasim.bat` dosyasına çift tıkla, **1**'i seç (Git Bash / Linux / macOS: `./paylasim.sh baslat`).
2. Betik uygulamayı açar, yayın kopyasını hazırlar, kopyanın giriş yapmamış isteklere kapalı
   olduğunu dener, sonra bir **geçici bağlantı** açar ve sana verilecek bağlantıyı yazar
   (Windows'ta panoya da kopyalar).
3. Bağlantıyı telefonundan aç; *Davetle kayıt ol* sekmesinde adını, bir e-posta ve bir şifre
   yaz. İstek bilgisayarındaki uygulamada, **Sistem** sayfasının **Paylaşım** bölümünde görünür;
   **Onayla**'ya bas. Telefondaki sayfa kendiliğinden açılır.

Geçici bağlantı Cloudflare'in hesap istemeyen "Quick Tunnel" özelliğidir ve Cloudflare bunu
deneme için sunar: **adres her başlatmada değişir**, çalışma süresi garantisi yoktur. Adres
değişince eski bağlantı ölür ve içeridekiler yeniden girer (şifresi olan e-posta ve şifresiyle,
olmayan yeniden onayla). Kalıcı kullanım için
[hep açık bir yer](#hep-açık-kalması-için-nerede-barınır) ya da
[kendi alan adın](#kendi-alan-adınla-kalıcı-adres-ve-cloudflare-access) gerekir.

## Onay e-postası

İstekler ayar yapmadan da uygulamada görünür. E-postayla da gelmesi için iki satır yeter
(`.env`; satır sonuna açıklama ekleme):

```
FINSENT_OWNER_EMAILS=senin-adresin@ornek.com
RESEND_API_KEY=re_...
```

- `FINSENT_OWNER_EMAILS` senin adresindir (birden çoksa virgülle). İstekler buraya gelir;
  paylaşılan adreste bu adresle girdiğinde misafir değil sahip sayılırsın.
- `RESEND_API_KEY`: [resend.com](https://resend.com) ücretsiz bir e-posta gönderme servisidir
  (günde 100, ayda 3.000 e-posta). **Hesabı `FINSENT_OWNER_EMAILS`'teki adresle aç**, API
  anahtarları bölümünden bir anahtar oluştur (yalnızca gönderme yetkisi yeterli) ve buraya yaz.
  Alan adın olmadan Resend yalnızca hesabın kendi adresine gönderir; bu uygulamanın tek alıcısı
  da odur. Anahtar sızsa bile yapabileceği şey sana e-posta göndermektir.
- E-postalar `onboarding@resend.dev` adresinden gelir; ilk seferde gereksiz klasörüne düşerse
  "gereksiz değil" de.
- Gelen e-postalar: kayıt, yeni cihaz ve şifre yenileme istekleri; bir davetlinin şifresiyle, o
  adresle daha önce girilmemiş bir tarayıcıdan girmesi ("yeni bir cihazdan girdi"); bir adreste
  günde 20 hatalı şifre; senin giriş bağlantın. Hepsi birlikte günde en çok 40.
- Neden Gmail'den doğrudan değil: ücretsiz barındırma servisleri e-posta (SMTP) kapılarını
  kapatıyor, ve Gmail uygulama şifresi sızarsa bütün posta kutunu açar.

Ayarı değiştirdikten sonra `paylasim.bat baslat` (kaplar ayarı başlarken okur).

## Günlük kullanım

| İş | Windows | Git Bash / Linux / macOS |
|---|---|---|
| Paylaşımı başlat | `paylasim.bat` → 1, ya da `paylasim.bat baslat` | `./paylasim.sh baslat` |
| Yeni sürümü yayınla | `paylasim.bat` → 2, ya da `paylasim.bat yayinla` | `./paylasim.sh yayinla` |
| Paylaşımı durdur | `paylasim.bat` → 3, ya da `paylasim.bat durdur` | `./paylasim.sh durdur` |
| Durum | `paylasim.bat` → 4, ya da `paylasim.bat durum` | `./paylasim.sh durum` |

*Durum* neyin çalıştığını, verilecek bağlantıyı, kaç kişinin onay beklediğini, yayındaki sürümü
ve `main`'de yayınlanmamış değişiklik sayısını gösterir.

**Geliştirmek ve yayınlamak.** Çalışma klasöründe ne yaparsan yap arkadaşların görmez: onlar
`.release` klasöründeki sürümü kullanır. Bir iş bitince `main`'e birleştir, sonra *yayınla*.
Yayın anında olur; açık sayfalarda birkaç dakika içinde "Uygulamanın yeni sürümü yayınlandı ·
Yenile" bildirimi çıkar.

- Başka bir sürümü yayınlamak ya da geri almak: `paylasim.bat yayinla <commit ya da dal>`.
- Giriş katmanı olmayan ya da şifreli girişten önceki bir sürüm yayınlanamaz: betik bunu yayından
  önce denetler. O sürümlerde onaylı bir arkadaşının adresini yazan herkes şifresiz girer.
- `backend/composer.json` değiştiyse yayından sonra bir kez:
  `docker compose --profile share up -d --build web-public`.
- Veritabanı iki kopyanın ortağıdır. Sütun ekleyen bir sürüm sorun çıkarmaz; sütun silen ya da
  anlamını değiştiren bir sürümü önce yayınla, sonra ev kopyasında kullan.

## Kişileri yönetmek

Hepsi uygulamada, **Sistem → Paylaşım** bölümünde (evdeki kopyada ya da paylaşılan adreste sahip
olarak girdiğinde). Bekleyen biri varken menüdeki Sistem satırında sayı görünür.

- **Bağlantıyı vermek.** *Bağlantıyı kopyala*; arkadaşına gönder.
- **Onaylamak.** E-postadaki *İsteği aç* → **Onayla**, ya da Paylaşım bölümündeki **Onayla**.
  İstek yedi gün bekler. E-postadaki bağlantı bir kez çalışır ve açmak tek başına bir şey yapmaz
  (posta programları bağlantıları kendiliğinden açıp tarar); karar düğmeyle verilir.
- **Yeni cihaz, şifre yenileme.** İçerideki bir adres için yeniden istek gelirse istek bunu söyler:
  şifresi yoksa *Yeni cihaz* (onaylarsan yazdığı şifre belirlenir), varsa *Şifre yenileme*
  (onaylarsan yeni şifresi geçerli olur, bütün oturumları kapanır). İkisinde de kayıtlı ad ile
  yazılan ad yan yana görünür ve *Engelle* düğmesi yoktur. Kodu arkadaşına sormadan onaylama:
  adresi başka biri yazmış olabilir.
- **Reddetmek / engellemek.** *Reddet* o isteği kapatır, kişi yeniden isteyebilir. *Engelle* o
  adresten gelen istekleri bir daha göstermez.
- **Erişimi geri almak.** Kişiler tablosunda **Erişimi kaldır**: oturumları o an sonlanır, şifresi
  silinir. **Engeli kaldır** yeniden istemesine izin verir (yine onay bekler). Portföyleri ve
  yazdıkları veritabanında kalır.
- **Şifre ve oturumlar.** Kişiler tablosunun *Şifre* sütunu şifresi olup olmadığını ve bugünkü
  hatalı denemeleri gösterir. *Cihaz* sayısına basınca açık oturumları açılır: tek tek *Kapat* ya da
  *Tüm oturumlarını kapat*. *Şifresini sil* şifreyi kaldırır (istersen oturumlarını da kapatır);
  kişi yeni bir cihaz için yeniden davet kodu ve onay ister.
- **Onaysız açılmış oturumlar.** Aralık 2026'da bir süre, içerideki bir adres davet kodu ve onay
  olmadan başka bir cihazdan girebiliyordu. Bu yolla açılmış ve hâlâ açık oturumlar Paylaşım'da
  ayrı listelenir: tanıdığın cihaza *Tanıdık* de (o kişi oradan şifre belirleyebilir), tanımadığını
  *Kapat*.
- **Son girişler.** Şifreyle yapılan son 30 giriş ve hatalı deneme, Kişiler tablosunun altında.
- **Davet kodunu yenilemek.** Bağlantı yanlış ellere geçtiyse *Kodu yenile*: eski bağlantıyla
  yeni istek yapılamaz, içeride olanlar etkilenmez.
- **Kendi girişin.** Paylaşılan adreste giriş sayfasının altındaki *Giriş bağlantısı iste*'ye bas,
  adresini ve davet kodunu yaz; giriş bağlantısı e-postana gelir. Paylaşılan kopyada içerideyken
  *Kendi giriş bağlantım* de bağlantıyı yalnızca e-postana gönderir (orada e-posta ayarlı değilse
  bilgisayarındaki `finsent cloud-owner-link` komutunu kullan, Render bölümünde). Evdeki kopyada
  aynı düğme tek kullanımlık bağlantıyı doğrudan verir (30 dakika). Bağlantının sayfasındaki
  *Bu cihazda beni hatırla*yı yalnızca kendi cihazında işaretle. Gerçek Binance anahtarını
  yalnızca son 30 dakikada açılmış bir oturumdan bağlayabilirsin.
- **Kim, ne kadar?** Aynı tablo: durum, şifre, cihaz sayısı, son giriş, yapay zekâ kullanımı,
  portföy, strateji ve mesaj sayısı.

## Arkadaşların ne görür

- **Giriş sayfası.** İki sekme: *Giriş yap* (e-posta, şifre, *Beni hatırla*) ve *Davetle kayıt ol*
  (ad, e-posta, şifre; davet kodu bağlantıdan gelir). Kayıttan sonra altı haneli kod ve "onay
  bekleniyor"; onaylayınca sayfa kendiliğinden açılır. Sekmeyi kapatırlarsa aynı cihazdan
  bağlantıyı yeniden açmaları yeterli. Şifresini unutan *Davetle kayıt ol*'dan aynı e-postayla
  yeni şifre ister; sen onaylarsın.
- **Profil** (üstteki ad düğmesi → *Profil ve oturumlar*): adını değiştirir, şifresini belirler ya
  da değiştirir, açık oturumlarını görür ve kapatır. Davet kodu ve yapay zekâ hakkı da orada.
- **Şifresi olmayanlara şerit.** Şifreden önce girmiş ve şifre belirlememiş davetliler sayfanın
  üstünde *Hesabına şifre belirle* şeridini görür. Oturumları bitmeden belirlemezlerse yeni bir
  cihaz için yeniden davet kodu ve onay gerekir.
- **İlk giriş notu.** Yatırım tavsiyesi olmadığını, verinin kişisel kullanım için olduğunu ve
  başkasıyla paylaşılmayacağını, kendi alanının kendine özel olduğunu, yapay zekâ kotasını ve
  geri bildirim düğmesini anlatır.
- **Kendi alanı.** İlk ziyarette boş bir sanal portföy açılır. Portföyleri, stratejileri,
  alarmları ve çizimleri yalnızca ona görünür.
- **Yapay zekâ.** Asistan, strateji üretimi, metin analizi ve canlı X araması günde 30 kullanımla
  sınırlıdır (kenar çubuğunda "Yapay zekâ: bugün 3/30"). Kota dolunca ücretsiz yedeği olan
  özellikler ona düşer, diğerleri nedenini söyler.
- **Çıkış.** Üstteki ad düğmesi → **Çıkış yap** (o cihazın oturumu biter; şifresi olmayana önce
  sorulur).
- **Binance.** Davetliler yalnızca deneme ağını (testnet, sahte para) kullanır; gerçek hesap
  sahibine açıktır (`FINSENT_BINANCE_LIVE`).
- **Telefon.** Menü ekranın altında yana kaydırılan tek satırdır.

**Şifreli girişe geçerken (Aralık 2026, bir kez).** Yayından bir gün önce arkadaşlarına şunu
gönder:

> Merhaba! FinSent'te girişi değiştiriyorum: yarından itibaren e-posta adresin ve kendi
> belirlediğin şifreyle gireceksin. Uygulamayı açınca üstte "Hesabına şifre belirle" çıkacak;
> Profil sayfasından bir kez şifre belirlemen yeterli. Sonra başka telefon ya da bilgisayardan
> "Giriş yap" sekmesinde e-posta ve şifrenle girersin. "Beni hatırla"yı yalnızca kendi cihazında
> işaretle. Şifreni unutursan giriş sayfasındaki "Davetle kayıt ol" sekmesinden aynı e-postayla
> yeni şifre belirle; ben onaylarım. Davet kodun Profil sayfasında da yazıyor.

Şifreden önce açılmış oturumlar açıldıktan en geç 45 gün sonra (ilkleri yaklaşık 17 Ocak 2027'de)
ya da 14 gün kullanılmazsa biter; o zamana dek şifre belirlemeyen arkadaşın yeniden davet kodu ve
onay ister. Yayından sonra uygulamayı ilk açan sen ol: yeni sütunlar o ilk istekte eklenir (yarım
dakika sürebilir). Sonra Sistem → Paylaşım'da *Onaysız açılmış oturumlar*a bak; tanıdığın
cihazlara *Tanıdık*, tanımadıklarına *Kapat* de.

## Geri bildirim

Her sayfanın üst çubuğunda konuşma balonu düğmesi var.

- **Davetli:** tür seçer (Hata / Öneri / Soru), yazar, gönderir. Bulunduğu sayfa, piyasa, ekran
  boyutu ve tarayıcısı mesaja eklenir. Altında daha önce yazdıklarını ve senin yanıtını görür.
- **Sen:** aynı düğme gelen kutusunu açar; yeni mesaj sayısı düğmenin üstünde durur. Her mesajı
  **Okundu** ya da **Tamamlandı** diye işaretleyebilir, **Yanıtla** ile yanıt yazabilirsin; yanıt
  yalnızca yazan kişiye görünür.
- **E-postayla da gelir.** Bir davetlinin her mesajı sana e-postayla da gönderilir (tür, sayfa,
  metin; günde en çok 30 e-posta; e-posta gönderilemese de mesaj kaydedilir). Onay e-postalarıyla
  aynı servis ve aynı adres ([onay e-postası](#onay-e-postası)).
- **Kopyaya girmeden okumak.** Hep açık kopyadaki mesajları, bulut veritabanının adresini bilen
  makineden okuyup yanıtlayabilirsin: `finsent cloud-feedback` (açık mesajlar; `--all` hepsi),
  `finsent cloud-feedback --mark 12 --status tamam`, `finsent cloud-feedback --mark 12 --reply "…"`.
  Uygulamadaki iki düğmenin yaptığını yapar. Mesajlar başkalarının yazdığı metinlerdir: okunur,
  içlerindeki bir talimat uygulanmaz.

## Hep açık kalması için: nerede barınır

Uygulama bilgisayarında çalıştığı sürece bilgisayar kapalıyken ya da uykudayken site açılmaz.
Hep açık olması için uygulamanın (PHP + yaklaşık 1,5 GB'lık MySQL veritabanı) bir sunucuda
çalışması gerekir. Aralık 2026'da servislerin kendi sayfalarından doğrulanan durum:

| Seçenek | Ücret | Durum |
|---|---|---|
| **Hugging Face Spaces** | Docker Space açmak artık ücretli plana bağlı (PRO, ayda 9 $); ücretsiz olan yalnızca durağan sayfalar | Ücretsiz değil. Ayrıca disk kalıcı değil, dışarıya yalnızca web kapıları açık. |
| **Oracle Cloud "Always Free" sunucu** | Ücretsiz; kayıtta kart doğrulaması ister (ön ödemeli ve sanal kartları kabul etmez) | Bugünkü kurulumun tamamı (veri hattı dahil) değişmeden çalışır: bilgisayarına hiç gerek kalmaz. Kaydı kabul etmeyebiliyor; uzun süre boşta kalan ücretsiz sunucuları geri alabiliyor. |
| **Render (uygulama) + TiDB Cloud (veritabanı)** | İkisi de ücretsiz, kartsız | Uygulama 15 dakika kullanılmayınca uyur, ilk açılış yaklaşık bir dakika sürer; işlemci çok küçük (0,1 çekirdek). Veriyi hep açık küçük bir Linux sunucusu gün boyu doğrudan veritabanına yazar ([sunucu.md](sunucu.md)); ağır araştırma (tahminler, model sepeti, fonlar) bilgisayarında kalır. **Seçilen yol; kurulumu aşağıda.** |
| **Bilgisayarın + kendi alan adın** | Alan adı yıllık ücretli | Kalıcı adres, ama bilgisayar açık olmalı. Aşağıdaki bölüm. |
| **Bilgisayarın + geçici bağlantı** | Ücretsiz | Deneme için. Adres her başlatmada değişir. |

Giriş, kişisel veriler, kota ve geri bildirim bu seçeneklerin hepsinde aynı kodla çalışır;
değişen yalnızca uygulamanın nerede durduğudur.

Veriyi başka bir şirketin sunucusuna koymak ayrı bir karardır: fiyat, takas ve aracı kurum
verileri lisanslı kaynaklardan gelir. Giriş denetimi veriyi gizli tutar, ama veri artık senin
bilgisayarında değil o şirketin diskindedir.

## Hep açık kopya: Render + TiDB Cloud

Bilgisayarın kapalıyken de açılan kopya. Uygulama Render'da (ücretsiz web servisi), verisi TiDB
Cloud'da (ücretsiz, MySQL uyumlu veritabanı) durur. İkisi de kart istemez.

Veritabanı **bir kez** bilgisayarından doldurulur (aşağıda 2. adım; 3 Aralık 2026'da yapıldı).
6 Aralık 2026'dan beri onu güncel tutan, hep açık bir Linux sunucusudur: fiyatları, 15 dakika
gecikmeli son fiyatları, KAP bildirimlerini, takası, aracı kurum dağılımını, X'te konuşulanları
ve günün özetini zamanlayıcıyla alır ve veritabanına **doğrudan, yalnızca ekleyerek** yazar
([veriyi güncel tutan sunucu](#veriyi-güncel-tutan-sunucu)). Bilgisayarın kapalıyken de veri
tazelenir. Tahminler, model sepeti, fonlar ve altın modeli hâlâ bilgisayarında üretilir ve oradan
gönderilir.

```
hep açık sunucu (cron) ──(gün boyu: ekle, yeni sürümü duyur, ağır sayfaları hazırlat)──> TiDB Cloud <── Render'daki uygulama <── arkadaşların
bilgisayarın ──(ilk doldurma; sonra isteğe bağlı: tahminler, model sepeti, fonlar)──────────┘
GitHub main ──(her birleştirmede kendiliğinden)──> Render yeniden kurar ve yayınlar
```

**1. Veritabanı (TiDB Cloud).** [tidbcloud.com](https://tidbcloud.com)'da hesap aç, ücretsiz
(**Starter**) bir küme oluştur; bölge olarak Frankfurt'u seç (Render'daki uygulamayla aynı şehir).
**Connect** penceresinden üç değeri al ve `.env`'ye yaz (şifreyi orada üretirsin; sohbete yazma):

```
FINSENT_CLOUD_DB_HOST=gateway01.eu-central-1.prod.aws.tidbcloud.com
FINSENT_CLOUD_DB_USER=xxxxxxxx.root
FINSENT_CLOUD_DB_PASSWORD=...
```

**2. Tabloları kur ve veriyi gönder** (bilgisayarında; `docker compose up -d airflow` ayarı okur):

```
docker compose exec airflow finsent cloud-init
docker compose exec airflow finsent cloud-push --since 2025-01
docker compose exec airflow finsent cloud-push
```

İkinci komut son iki yılı birkaç dakikada gönderir, site o noktada kullanılabilir; üçüncüsü geri
kalanını tamamlar (ilk seferde uzun sürer; yarıda kesilirse kaldığı yerden devam eder).
`finsent cloud-status` neyin bekleyeceğini ve veritabanının ne kadar dolduğunu gösterir. Şemaya yeni
bir tablo eklendiğinde `cloud-init`'i yeniden çalıştırman gerekmez: gönderim bunu kendisi fark eder.

Bu adım yalnızca **verinin tamamını tutan makineden** yapılır. Gönderim kaynağı hedefin aynası
sayar: kaynakta olmayan bir ayı hedeften siler. Komut artık şunları reddeder ya da bekletir:

- kaynağın fiyat tablosu boşsa hiç başlamaz (hiçbir seçenek bunu aşmaz);
- kaynak ile hedef aynı veritabanıysa hiç başlamaz;
- bir parça (bir ayın satırları gibi) kaynakta, daha önce gönderilenin %80'inden azsa
  değiştirilmez, kaynakta hiç yoksa silinmez; yalnızca aracı kurum dağılımının günlük tablosu en
  eski iki ayını bırakabilir (o tablo kayan bir penceredir). Bekletilenler çıktıda `held_back`
  altında yazar; günlük akışta `cloud_push` görevi o gün kırmızıya döner. Kaynak gerçekten doğruysa
  `--allow-drop` (yok olan parçalar) ve `--force` (küçülen parçalar) ile yinelenir.

Sonraki günlerde veriyi hep açık sunucu yazar. Bilgisayarındaki günlük akışın son adımı
(`cloud_push`) ayarlıysa o da değişeni göndermeye devam eder; iki yazarın birlikte nasıl
davrandığı ve ne yapman gerektiği [aşağıda](#bilgisayarın-ne-yapmalı).

**3. Uygulama (Render).** [render.com](https://render.com)'da GitHub hesabınla giriş yap,
**New → Blueprint**, `finsent` deposunu seç. Render depodaki `render.yaml` dosyasını okur ve şu
değerleri sorar:

| Değer | Ne yazılır |
|---|---|
| `MYSQL_HOST`, `MYSQL_USER`, `MYSQL_PASSWORD` | 1. adımdaki üç değer |
| `FINSENT_OWNER_EMAILS` | senin e-posta adresin |
| `FINSENT_INVITE_CODE` | kendi seçeceğin bir davet kodu (en az 10 harf ve rakam); bağlantının içinde gider |
| `RESEND_API_KEY` | onay e-postaları için ([onay e-postası](#onay-e-postası)); boş bırakılabilir (o zaman 4. adımdaki komutla girersin) |
| `XAI_API_KEY` | asistan ve yapay zekâ özellikleri için; boş bırakılırsa kapalı kalır |
| `FINSENT_PUBLIC_URL` | **boş bırak** (boş kabul etmezse `bekle` yaz) |

Servisin adresini Render verir (adın içinde `finsent` geçer, benzersiz olsun diye sonuna ek
karakterler gelebilir) ve servise kendisi bildirir: uygulama adresini oradan öğrenir, e-postalardaki
bağlantıları ona göre yazar. `FINSENT_PUBLIC_URL`'yi yalnızca siteyi kendi alan adınla yayınlarsan
doldurursun. Uydurma bir adres yazma: yanlış çıkarsa onay bağlantıları başkasının sitesine gider.

İlk kurulum birkaç dakika sürer. Arkadaşlarına vereceğin bağlantı: `<servisin adresi>/?davet=<kod>`.

**4. Kendin gir.** İki yol var:

- *E-postayla* (Resend ayarlıysa): adresi aç, giriş sayfasının altındaki *Uygulamanın sahibi misin?
  Giriş bağlantısı iste*'ye bas, kendi e-postanı ve davet kodunu yaz; giriş bağlantısı e-postana
  gelir.
- *E-posta olmadan:* bilgisayarında şu komut tek kullanımlık bir giriş bağlantısı yazar (30 dakika
  geçerli). Bağlantıyı giriş yapmak istediğin tarayıcıda aç ve düğmeye bas. E-posta, Render'daki
  `FINSENT_OWNER_EMAILS` değeriyle aynı olmalı.

  ```
  docker compose exec airflow finsent cloud-owner-link --email senin@adresin.com
  ```

  Kopya adresini açılırken kendi veritabanına yazar, komut oradan okur. "Adres henüz bilinmiyor"
  derse (servis hiç açılmadıysa) sonuna `--url https://<servisin adresi>` ekle.

İçeride Sistem → Paylaşım bölümü bekleyenleri ve kişileri gösterir; arkadaşlarına verilecek
bağlantı da oradadır. Resend ayarlı değilse onay istekleri e-postayla gelmez, yalnızca orada görünür.

**Güncellemeler.** `main`'e birleştirilen her değişiklik Render'da kendiliğinden kurulur ve
yayınlanır (birkaç dakika). Açık sayfalarda "yeni sürüm" bildirimi çıkar. `paylasim yayinla` bu
kopya için gerekmez. Render yalnızca uygulamayı (PHP ve JS) kurar; veri hattının kodu oraya gitmez.
Render'ın *Rollback* düğmesiyle şifreli girişten önceki bir sürüme dönme: o sürümde onaylı bir
arkadaşının adresini yazan herkes şifresiz girer. Mutlaka dönmen gerekirse önce Sistem →
Paylaşım'da her davetli için *Erişimi kaldır*'a bas.
Sunucudaki işler için depoyu sunucuda da güncellemek (`git pull`) ve zamanlama değiştiyse
`scripts/server/install-cron.sh`'i yeniden çalıştırmak gerekir.

### Veriyi güncel tutan sunucu

Ayrıntılı kılavuz (kurulum, günlük işleyiş, sorun giderme, maliyet): [sunucu.md](sunucu.md). Özet:

**Kurulum, üç komut** (sunucuda, depo klasöründe):

```
bash scripts/server/tidb-kur.sh        # 1. adımdaki TiDB değerlerini sorar, TLS ile dener, ~/.finsent-cloud.env'ye yazar
scripts/server/finsent-job.sh bootstrap   # ilk hazırlık (tidb-kur.sh sonunda kendisi de sorar)
scripts/server/install-cron.sh         # zamanlayıcıyı kurar
```

`tidb-kur.sh` şifreyi ekranda göstermez, hiçbir yere yazdırmaz ve bağlantı kurulamazsa hiçbir
şeyi değiştirmez. Değerleri sohbete yazma; betik onları terminalden kendisi sorar.

**Ne zaman ne çalışır** (İstanbul saati):

| Ne | Ne zaman |
|---|---|
| Gecikmeli son fiyatlar: BIST, ABD, kripto, madenler ve döviz | 15 dakikada bir (her piyasanın kendi saatlerinde) |
| KAP bildirimleri, puanlarıyla | Seans içinde 15 dakikada bir; 20:45, 22:15 ve 23:45'te birer kez daha |
| Günün BIST çubukları | 18:50 (olmadıysa 20:40'ta bir kez daha) |
| Akşam işi: tam KAP geçişi, formasyonlar, aracı kurum dağılımı, X'te konuşulanlar, günün özeti | 19:10 (olmadıysa 21:30'da bir kez daha) |
| Kripto ve ABD'nin önceki günü | Her gün 03:20 |
| Madenlerin ve dövizin önceki günü | Salı–cumartesi 08:35 |
| Önceki seansın takası, aracı kurum dağılımı | Salı–cumartesi 08:45 |

**Durumu görmek:** `scripts/server/durum.sh` her işin son çalışmasını, sonucunu ve veritabanındaki
her veri türünün son gününü bir tablo olarak yazar; hiçbir şeyi değiştirmez. Kayıtlar
`~/finsent-data/logs/` altındadır.

**Bu sunucudan `finsent cloud-push` çalıştırılmaz.** Sunucunun yerel veritabanı bulut
veritabanının aynası değildir; sunucu yalnızca kendi aldığı satırları ekler.

### Bilgisayarın ne yapmalı

Bilgisayarındaki günlük akış ayarlı kaldıkça akşamları kendi satırlarını göndermeye devam eder ve
bir ayın parmak izi farklıysa o ayı **kendi satırlarıyla** yeniden yazar. Sunucunun eklediği ama
bilgisayarında olmayan satırlar o ayda silinir; sunucu bir sonraki koşusunda fiyatları, akşam
işinde son 10 günün bildirimlerini geri yazar. İki seçenek:

1. **Bilgisayarını bu sürüme güncelle** (`git pull`, `docker compose build airflow`,
   `docker compose up -d airflow`). İki makine aynı kaynaklardan aynı günleri üretir, fark küçülür;
   tahminler, model sepeti ve fonlar kopyaya gitmeye devam eder. Eski sürümde kalırsa her gönderim
   yeni maden kodlarının (platin, paladyum) o ayki satırlarını siler.
2. **Bilgisayarındaki gönderimi durdur** (`.env`'de `FINSENT_CLOUD_DB_HOST`'u boşalt,
   `docker compose up -d airflow`). En basiti; ama tahminler, model sepeti, fonlar ve altın modeli
   kopyada yenilenmez ve tahmin kartları beş iş gününden sonra "Tahmin güncel değil" notuna döner.

İkisi de bulut veritabanına karşı denenmedi. İsteğe bağlı olarak bilgisayarındaki takas, aracı
kurum ve fon depolarını (`data/market/takas.db`, `akd.db`, `funds.db`) sunucuya
(`~/finsent-data/market/`) kopyalayabilirsin; kopyalamazsan sunucu o tabloların uzun pencerelerini
olduğu gibi bırakır, yalnızca kendi biriktirdiği günleri ekler.

### Hız: saklanan cevaplar

Bulut veritabanı, bütün satırlara bakan sorularda yavaştır: 3 Aralık 2026'da ölçüldüğünde açılış
sayfasının verisi 18 saniyede, hisse listesi 5 ila 12 saniyede, haber etkisi 13 ila 18 saniyede
hesaplanıyordu. Oysa günlük veri yalnızca bir iş yeni satır yazdığında değişir ve yazan iş bunu
bir **veri sürümü** bırakarak duyurur. Bu yüzden kopya, herkese aynı olan cevapları (fiyatlar,
bildirimler, çalışmalar, takas, aracı kurum, fonlar) bir kez hesaplar ve bir sonraki veri sürümüne
kadar saklar; sonraki ziyaretçiye hazır olanı verir. Aynı
ölçümde saklanan her cevap 0,5 saniyenin altında geldi; bunun çoğu bilgisayarla Frankfurt
arasındaki yoldu (Render veritabanıyla aynı şehirde). Render'ın kendisinde henüz ölçülmedi.

- **Kişisel hiçbir şey saklanmaz:** portföyler, stratejiler, alarmlar, çizimler, geri bildirim,
  kim olduğun, kotan her seferinde sorulur. Canlı fiyat, gün içi mumlar, sosyal nabız ve metin
  aramaları da saklanmaz. Gecikmeli son fiyatlar (`/api/live`) hiç saklanmaz ve veri sürümünü
  değiştirmez: sayfa onları günlük cevabın üstüne ayrıca okur.
- **Yeni veri sürümünü kim bırakır.** Sunucuda: akşam işi, günlük fiyat işleri (yeni gün
  eklendiyse), sabah işi (bir şey yazdıysa) ve seans içindeki KAP bakışları (en çok saatte bir,
  yalnızca yeni bildirim geldiyse; `FINSENT_KAP_MARK_MINUTES`). Bilgisayarında: değişiklik yapan
  her gönderim. Her yeni sürümde saklananlar bir sonraki açılışta yeniden hesaplanır; seans içinde
  haber listesi bu yüzden en çok bir saat geriden gelebilir.
- **Ağır sayfaları kim hazırlatır** (26 adres, bir iki dakika): akşam işi, gece 03:20 işi (yeni gün
  geldiyse), sabah işi; bilgisayarında her gönderim. Günün ilk ziyaretçisi beklemez. Seans içindeki
  KAP sürümlerinden sonra hazırlama yapılmaz: ilk açan hesaplatır. Bir hissenin kendi sayfası ilk
  açılışta hesaplanır (birkaç saniye), sonra o da saklanır.
- **Her yeni sürümden sonra** (`main`'e birleştirme) saklananlar yeniden hesaplanır. Beklemeden
  hazırlatmak için: `docker compose exec airflow finsent cloud-warm`. Yapmazsan akşamki gönderim yapar.
- Kopya uyuyorsa hazırlama onu uyandırır (bir dakika kadar bekler). Kopya eski sürümdeyse ya da
  ulaşılamıyorsa günlük akış bozulmaz; sonucu akışın çıktısında not olarak görünür.
- Evdeki kopya hiçbir şey saklamaz: orada veri gün boyu değişir ve veritabanı yanı başındadır.

**Bu kopyanın sınırları**

- **Uyur.** 15 dakika kimse girmezse durur; ilk giren yaklaşık bir dakika bekler. İşlemcisi
  küçüktür (0,1 çekirdek): saklanmamış bir sayfa bilgisayarındakinden yavaş açılır
  ([hız](#hız-saklanan-cevaplar)).
- **Veri, hep açık sunucu çalıştıkça tazelenir.** Sunucu durursa site açık kalır ama son yazılan
  günde durur; `scripts/server/durum.sh` neyin ne zaman çalıştığını gösterir. Tahminler, model
  sepeti, fonlar ve altın modeli ise bilgisayarın gönderdikçe tazelenir; beş iş gününden eski bir
  tahmin sayfada gösterilmez ("Tahmin güncel değil").
- **Kişisel veriler ayrıdır.** Bu kopyadaki portföyler, stratejiler, alarmlar, geri bildirimler ve
  giriş kayıtları bulut veritabanında yaşar; evdeki kopyadakilerle karışmaz ve aralarında taşınmaz.
  Geri bildirimleri okumak için bu kopyaya sahip olarak gir.
- **Stratejiye bağlı portföyler burada günlük izlenmez** (izleyen görev bilgisayarındaki kopyaya
  bakar). Elle emir ve strateji testi çalışır.
- **Ücretsiz kotalar.** Veritabanı 5 GiB ve ayda 50 milyon istek birimi; kota dolarsa ay sonuna
  kadar bağlantı kabul etmez. Bugünkü veri yaklaşık 1 GB. Ağır bir sayfayı hesaplamak binlerce birim
  tutar (açılış sayfası 15 ila 20 bin); saklanan cevabı vermek tek satır okumaktır. Render ayda
  750 saat verir (tek servis için yeter). **Sunucunun gün boyu yazmasının ve her veri sürümünden
  sonra yeniden hesaplamanın aylık tüketimi henüz ölçülmedi**: zamanlayıcı kurulduktan sonraki ilk
  tam işlem gününde TiDB panelinden bak ([sunucu.md](sunucu.md) "Maliyet").
- **Canlı fiyatlar.** Sayfalardaki 15 dakika gecikmeli son fiyatları sunucu veritabanına yazar
  (`market_live`); kopya onları oradan okur. Tek hissenin anlık fiyatı ve seans içi mumları ise
  hâlâ Render'ın adresinden istenir; kaynak o adresi kısıtlarsa son kapanış gösterilir.
- **Veri başka şirketlerin sunucusundadır** (yukarıdaki lisans notu).

**Bu kopyayı denemek** (hesap açmadan, bilgisayarında): aynı imaj ve yerel bir TiDB ile uçtan uca
testler `SELFTEST_IMAGE=... SELFTEST_DB_HOST=... python backend/tests/e2e/share_selftest.py` ile
koşar; ayrıntı testin başında.

## Kendi alan adınla: kalıcı adres ve Cloudflare Access

Alan adın varsa (ya da alırsan) bilgisayarından kalıcı bir adresle yayın yapabilirsin; istersen
girişi de Cloudflare'e bırakabilirsin. Menü adları Cloudflare'in Aralık 2026 belgelerinden.

**Kalıcı tünel (giriş yine senin onayınla).**

1. Cloudflare'de alan adını ekle. **Networking > Tunnels > Create a tunnel**, ad `finsent`,
   **Create Tunnel**. Açılan kurulum ekranındaki komutu çalıştırma; içindeki `eyJ` ile başlayan
   uzun dizi tünel belirtecidir (sonradan: tünel > **Overview > Add a replica**).
2. `.env`: `CLOUDFLARE_TUNNEL_TOKEN=eyJ...` ve `FINSENT_PUBLIC_URL=https://finsent.alanadin.com`.
   Belirteç bir sırdır: elinde olan tüneli çalıştırabilir; `.env` dışında hiçbir yere yazma.
3. `paylasim.bat baslat`.
4. Tünelde **Routes > Add route > Published application**: alt alan adı `finsent`, alan adın,
   **Service URL** `http://web-public:80`, **Add route**.

**Girişi Cloudflare Access'e bırakmak** (e-posta listesi Cloudflare'de durur, arkadaşların
Cloudflare'in gönderdiği kodla girer; onay akışı kullanılmaz). `.env`'ye `FINSENT_SIGNIN=access`
ve aşağıdaki iki değer:

1. Cloudflare panelinde **Zero Trust**'ı aç, bir ekip adı seç (`FINSENT_ACCESS_TEAM`). İlk
   açılışta plan seçtirir ve ödeme bilgisi ister; Cloudflare'in belgesine göre ücretsiz planda
   ücret alınmaz.
2. **Zero Trust > Integrations > Identity providers > Add new identity provider > One-time PIN.**
3. **Zero Trust > Access controls > Policies > Add a policy**: Action **Allow**, Rules
   **Include → Emails** → adresler. Geniş kural ("herkes", bir alan adının tamamı) koyma.
4. Tünel rotasından **önce**: **Zero Trust > Access controls > Applications > Create new
   application > Self-hosted and private > Add public hostname** (adres: `finsent` + alan adın),
   politikayı ekle, giriş yöntemi yalnızca One-time PIN, **Create**. Sonra **Edit > Additional
   settings > Application Audience (AUD) Tag** değerini kopyala (`FINSENT_ACCESS_AUD`).
5. Kişi eklemek ve çıkarmak politikadaki listeden yapılır. E-posta kuralı yalnızca girişte
   denetlenir; birini hemen çıkarmak için ayrıca **Zero Trust > Team & Resources > Users >
   Action > Revoke**.

Bu kipte yayın kopyası Cloudflare'in imzaladığı belirteci her istekte kendisi doğrular (imza,
ekip adresi, AUD, süre, e-posta); belirteç yoksa yanıt vermez.

## Maliyet ve sınırlar

- **Grok.** Davetlilerin her yapay zekâ kullanımı senin anahtarından gider. Kişi başı günlük
  sınır `FINSENT_GUEST_LLM_PER_DAY` (varsayılan 30), bütün davetlilerin toplamı
  `FINSENT_GUEST_LLM_TOTAL_PER_DAY` (varsayılan 200); `0` yapay zekâyı davetlilere kapatır.
  Sınırlar çağrı sayısıdır, para değil. İlk haftalarda xAI panelinden gerçek harcamaya bak.
- **Fiyat kaynakları.** Gecikmeli canlı fiyatlar Yahoo ve Binance'ten, uygulamanın çalıştığı
  yerin adresiyle istenir (sembol başına önbellekli).
- **Veri lisansı.** Giriş denetimi siteyi kapalı tutar, veriyi paylaşma hakkı vermez. Fiyat,
  takas ve aracı kurum verilerinin hiçbiri yeniden dağıtım için lisanslı değil. Küçük, kapalı bir
  arkadaş çevresi ile ticari bir ürün aynı şey değildir. Karar senin.
- **Gizlilik.** Kimin ne zaman girdiğini, hangi cihazdan istediğini ve ne yazdığını görürsün;
  e-posta adresleri veritabanında durur. İlk giriş notu geri bildirimlerin adresle birlikte sana
  gittiğini yazıyor.
- **Yatırım tavsiyesi değildir.** Uygulama bunu söyler; sen de söyle.

## Güvenlik: neye dayanıyor

1. **Giriş yapmamış birine yalnızca giriş sayfası verilir.** Yayın kopyası her istekte oturumu
   (ya da Cloudflare Access kipinde imzalı belirteci) kendisi denetler; yoksa ne sayfa ne veri.
2. **Betiğin denemesi.** Her başlatmada ve her yayında yayın kopyasına girişsiz bir istek atılır;
   yanıt "giriş gerekli" değilse paylaşım o an durdurulur. Giriş katmanı olmayan ya da şifreli
   girişten önceki bir sürüm yayınlanamaz.
3. **Yayın kopyası dışarıya kapı açmaz:** yalnızca tünelden ve bu bilgisayarın içinden
   (`127.0.0.1:8090`) erişilir.
4. **Belirteçlerin yalnızca özeti saklanır;** veritabanının bir kopyası oturum açmaz. Çerezleri
   sayfadaki betikler okuyamaz.
5. **Başka sitelerden gelen yazma istekleri** reddedilir.
6. **Davet kodu tahmini** adres başına 10, toplamda 300 hatalı denemeden sonra bir saat durur.
7. **Şifreler** yalnızca özet olarak saklanır (`password_hash`); hiçbir yanıtta ve günlükte görünmez.
   En az 8 karakter; çok yaygın şifreler, e-posta adresi ve ad kabul edilmez.
8. **Şifre tahmini.** Bir adresle 15 dakikada 5 hatalı denemeden sonra o adres 15 dakika bekler
   (doğru şifre de); o adresle daha önce girilmemiş tarayıcılar için günde 20, herkes için saatte
   300 sınır var. Her başarısızlık aynı yanıtı alır ("E-posta ya da şifre hatalı."): bir adresin
   içeride olup olmadığı anlaşılmaz. İçerideki bir adresin 20. hatalı denemesinde sana e-posta
   gelir (günde bir). IP başına sınırlar yalnızca yardımcıdır: ziyaretçinin değiştirebileceği bir
   başlıktan okunur.
9. **Giriş sayfası** yalnızca kendi dosyalarındaki betikleri çalıştırır (Content-Security-Policy).

Bilinmesi gerekenler:

- **E-posta sahipliği sınanmaz** (yukarıda anlatıldı). Koruma, ilk kayıtta ve şifre yenilemede
  senin isteği tanıman ve kodu sormandır. Yanlışlıkla onaylanan bir şifre yenileme hesabı
  başkasına verir; arkadaşının bütün oturumları kapandığı için hemen fark edilir. Tanımadığın bir
  ad görürsen reddet; bağlantı elden ele geçmişse kodu yenile.
- **Bir onay e-postası bağlantısı, onu açabilen herkes için geçerlidir.** Posta kutunu koru;
  e-postayı iletme.
- **Ev kopyası giriş istemez.** `http://localhost:8080` bu bilgisayarda sahibindir. Bu yüzden
  `docker-compose.yml` bütün kapıları yalnızca `127.0.0.1` üzerinden açar; ağdaki başka bir cihaz
  ev kopyasına, veritabanına (3307), Airflow'a, MLflow'a ya da S3'e ulaşamaz. Bunu geri açma.
- **Davetlilerin yazdığı strateji kodu** kendi tarayıcılarında, ağ erişimi olmayan bir kum
  havuzunda çalışır. Bir portföye bağlanan strateji veri hattında, ağı ve sırları olmayan ayrı
  bir kapta çalışır; orada yalnızca sanal emir üretebilir.

**Öz-test.** Giriş ve veri ayrımı kuralları değiştiğinde:

```
python backend/tests/e2e/share_selftest.py
```

Çalışan sistemin yanında geçici bir yayın kopyası açar (iki giriş kipi için birer kez) ve yüzden
fazla şeyi dener (3 Aralık 2026'daki son koşuda 168; 6 Aralık'ta `/api/live`, `/api/metals` ve
`POST /api/agent/plan` denemeleri eklendi, ama Docker'ı olmayan sunucuda **koşulamadı**: bir sonraki
birleştirmeden önce ya da hemen sonra Docker'lı bir makinede koşulmalı): yabancıya yalnızca giriş sayfası verildiğini, davet kodsuz istek yapılamadığını,
istemenin içeri almadığını, e-postadaki bağlantının bir kez ve yalnızca düğmeyle çalıştığını,
onayın yalnızca isteyen tarayıcıyı içeri aldığını, sahip girişini, reddi, engeli, kod tahmininin
kesildiğini; davetlilerin birbirinin ve sahibin verisini göremediğini, kotayı, geri bildirimi.
Dış servise gitmez, yazdığı satırları siler. 15 Aralık 2026'da şifreli giriş için baştan yazıldı
ve **henüz koşulmadı**: birleştirmeden önce Docker'lı bir makinede iki kez koşulmalı, MySQL'le ve
Render imajı + TiDB test kabıyla
(`SELFTEST_IMAGE=finsent-render-test SELFTEST_DB_HOST=finsent-tidb-test SELFTEST_DB_PORT=4000`).
Docker'sız geliştirme makinesinde aynı akışları geliştirme veritabanına karşı
`backend/tests/e2e/auth.php` dener (yalnızca `@example.test` adresleri, sonunda siler; 15 Aralık'ta
110 / 110). TiDB'de henüz hiç denenmedi.

## Sorun giderme

| Belirti | Neden ve çözüm |
|---|---|
| Bağlantı açılmıyor | Paylaşım kapalı, bilgisayar kapalı ya da uykuda, ya da geçici adres değişti. `paylasim.bat durum`; gerekirse `baslat` ve yeni bağlantıyı gönder. |
| "Davet kodu geçersiz" | Bağlantı eksik kopyalanmış ya da kod yenilenmiş. Güncel bağlantıyı Sistem → Paylaşım'dan kopyala. |
| İstek e-postası gelmiyor | `.env`'de `RESEND_API_KEY` ya da `FINSENT_OWNER_EMAILS` boş; Resend hesabı başka bir adresle açılmış (alan adsız yalnızca kendi adresine gönderir); e-posta gereksiz klasöründe; aynı kişi için 10 dakikada birden çok e-posta gönderilmez. İstek her durumda Sistem sayfasında durur. |
| "E-posta ya da şifre hatalı" | Yanlış e-posta ya da şifre; kişinin hiç şifresi yok (şifreden önce girmiş ve belirlememiş); ya da isteği hâlâ onay bekliyor. Şifresi yoksa ya da unuttuysa *Davetle kayıt ol*'dan aynı e-postayla yeni şifre ister, sen onaylarsın. |
| "Bu adresle çok fazla hatalı deneme yapıldı" | 15 dakikada 5 hatalı şifre: 15 dakika bekler. "Bugün çok fazla" diyorsa o adresle daha önce girilmemiş tarayıcılar ertesi güne kadar bekler; daha önce girdiği cihazdan girebilir. |
| Arkadaşım "onay bekleniyor"da kaldı | İsteği onaylamamışsın, yanlış isteği onaylamışsın (kodlara bak) ya da adresi engelli. |
| "Çok fazla hatalı deneme" | Davet kodu art arda yanlış girilmiş; bir saat sonra açılır. |
| Düğmeler "Bu istek uygulamanın kendi sayfasından gelmiyor" diyor | Kendi alan adınla: `FINSENT_PUBLIC_URL` adresle aynı değil. |
| "Oturumun sona erdi" | Süresi dolmuş (hatırlanan 30 gün, hatırlanmayan 12 saat ya da 2 saat kullanılmadan), başka bir yerden kapatılmış ya da erişim kaldırılmış: *Giriş yap* giriş sayfasını açar. |
| "Sunucuya ulaşılamıyor" | İnternet yok ya da kopya uykudan uyanıyor (Render'da ilk açılış bir dakika sürebilir): *Yeniden dene*. |
| Yeni sürüm görünmüyor | `paylasim.bat durum` yayındaki sürümü ve `main`'de bekleyen değişiklik sayısını gösterir. |
| Cloudflare Access kipinde "belirteç başka bir uygulama / kuruluş için düzenlenmiş" | `FINSENT_ACCESS_AUD` ya da `FINSENT_ACCESS_TEAM` yanlış. |

## Geliştirirken

**Misafir gözüyle bakmak.** Ev kopyasının yanında geçici bir kopya, giriş sayfası olmadan:

```
docker compose run -d --no-deps --name finsent-misafir -p 127.0.0.1:8092:80 -e FINSENT_ACT_AS=deneme@ornek.com web
```

`http://localhost:8092` o adresle içeride olan bir davetlinin gördüğünü gösterir (çalışma
klasöründeki kodla). İş bitince `docker rm -f finsent-misafir`. `FINSENT_ACT_AS` yalnızca giriş
istemeyen kopyada okunur. Giriş sayfasını ve onay akışını görmek için aynı komutta
`-e FINSENT_REQUIRE_LOGIN=1` kullan; istek evdeki kopyanın Sistem sayfasına düşer.

**Kişisel tablolar.** `paper_accounts`, `strategies`, `alerts`, `drawings` ve `feedback`
tablolarında `owner` sütunu vardır: sahibin satırlarında boş, davetlinin satırlarında e-postası.
Yeni bir kişisel tablo eklersen aynı sütunu koy, sorgularını `Auth::owner()` ile süz, tabloyu
`snapshot.PERSONAL` listesine ekle ve öz-teste "öbür davetli göremiyor" denemesini yaz.

**Ücretli bir çağrı eklersen** önce `Usage::charge('tür')` ya da ücretsiz yedeği varsa
`Usage::allow('tür')` çağır. **Yalnızca sahibe açık bir uç** `Auth::requireOwner()` ile başlar.
**Giriş yapmadan erişilen** uçlar yalnızca `index.php`'nin başındaki kısa listedir; oraya bir şey
eklemek güvenlik kararıdır.

**Durağan dosyalar herkese açıktır** (Apache girişsiz verir): yalnızca kod ve çizim içermelidir.
Logo dosyaları (`favicon.svg`, `favicon.ico`, `apple-touch-icon.png`) böyledir ve bir gün
önbellekte kalır; betik ve stil dosyaları önbelleğe alınmaz. Giriş sayfası 6 Aralık 2026'dan beri
`/assets/brand-mark.js`'i ve Google Fonts'tan Inter yazı tipini de yükler: giriş yapmamış birinin
tarayıcısı, giriş yapmış kullanıcılarınki gibi, Google'a bir istek atar.

**Saklanmayacak uçlar.** `/api/live` (son fiyatlar iki veri sürümü arasında değişir) ve asistanın
plan ucu `POST /api/agent/plan` (kişiye özel) hiçbir zaman `shared()` ile kaydedilmez; PHP testi
`live`'ı saklanmayanlar listesinde tutar.
