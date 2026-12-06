# Hep açık sunucu: veriyi güncel tutan işler

> Not, 2026-12-06. Kod: `scripts/server/` (betikler), `pipeline/finsent/host.py` (işler),
> `live.py` (gecikmeli canlı fiyat), `daily.py` (bitmiş günlük çubuklar). Kararların gerekçesi
> ve neyin denendiği: [AGENT_HANDOFF.md](../AGENT_HANDOFF.md) §30. Kopyanın kendisi (Render +
> TiDB Cloud, giriş, saklanan cevaplar): [paylasim.md](paylasim.md).
>
> Bu belge yazıldığında işler yalnızca **yerel geliştirme veritabanına** karşı çalıştırıldı.
> Bulut veritabanına (TiDB Cloud) hiçbir şey yazılmadı, crontab kurulmadı; aşağıdaki "bulut"
> adımları koddan ve sahte dosyalarla yapılan denemelerden yazıldı.

## Ne işe yarar

Arkadaşlarının girdiği kopya Render'da çalışır ve verisini TiDB Cloud'dan okur. Render'da veri
hattı yoktur (Python yok, zamanlayıcı yok). Eskiden veriyi yalnızca masaüstü bilgisayar, akşamları
`finsent cloud-push` ile gönderiyordu; bilgisayar kapalıyken kopya son gönderilen günde duruyordu.

Artık bu Linux sunucusu (hep açık, Docker'sız) veriyi **doğrudan bulut veritabanına** yazar:

```
bu sunucu (cron) ── fiyat, KAP, takas, aracı kurum, X, günün özeti ──> TiDB Cloud <── Render'daki uygulama <── arkadaşların
masaüstü (isteğe bağlı) ── tahminler, model sepeti, fonlar, altın modeli: cloud-push ──┘
GitHub main ── her birleştirmede ──> Render yeniden kurar (PHP ve JS)
```

İki kural, ikisi de kesin:

- **Bu sunucu yalnızca ekler ve düzeltir.** Var olan satırı aynı anahtarla yeniden yazar, yeni
  günü ekler; bir tabloyu boşaltıp baştan kurmaz.
- **Bu sunucudan `finsent cloud-push` çalıştırılmaz.** Gönderim, kaynağı hedefin tam aynası sayar:
  kaynakta olmayan ayı hedeften siler. Bu sunucunun yerel veritabanı tam bir ayna değildir. Komut
  artık boş bir kaynağı ve kendi kendine gönderimi reddeder, eksilen parçaları da bekletir; yine de
  kural değişmedi.

## Kurulum

Gerekenler: depo (`git clone`), `pipeline/.venv` (Python sanal ortamı ve `finsent` paketi), depo
kökünde `.env` (içinde `XAI_API_KEY`; yoksa bildirimler sözlükle puanlanır ve iş "HATA" yazar),
`~/finsent-data/market/` altında BIST fiyat dosyaları (`bist_model_ready.db`,
`bist_updates.db`: bir veri sürümünden ya da masaüstünden). Bu sunucuda hepsi hazır.

**1. Bulut veritabanının adresini gir.**

```bash
bash scripts/server/tidb-kur.sh
```

Betik TiDB Cloud'un "Connect" penceresindeki değerleri sorar (sunucu adı, port, kullanıcı, şifre,
veritabanı adı). Soruları doğrudan terminalden okur; şifre yazarken görünmez, ekrana ya da kayda
yazılmaz. Boş, boşluklu ya da Türkçe karakterli bir değeri kabul etmez. Değerleri önce geçici bir
dosyaya yazar, **TLS ile bağlanmayı dener** ve yalnızca bağlantı kurulursa `~/.finsent-cloud.env`
dosyasına (yalnızca senin okuyabildiğin, kip 600) taşır. Bağlantı kurulamazsa ya da veritabanında
fiyat verisi yoksa hiçbir şeyi değiştirmez. Değerleri sohbete ya da `.env`'ye yazma.

O dosya var oldukça işler bulut veritabanına yazar; silinirse yerel geliştirme veritabanına
(127.0.0.1:3307) dönerler.

**2. İlk hazırlık (bootstrap).** `tidb-kur.sh` sonunda sorar; elle:

```bash
scripts/server/finsent-job.sh bootstrap
```

Hedefte veri olduğunu doğrular (boş bir veritabanına hiçbir şey yazmaz: önce verinin durduğu
makineden doldurulmalı), KAP dizinini ve son 30 günün bildirimlerini oradan hazırlar (daha önce
alınmış bildirimler yeniden indirilip puanlanmasın diye) ve yoksa kripto / ABD deposunu
(`world.db`, yaklaşık 8 dakika, 580 MB) kurar. Hedef değiştiğinde (yerel → bulut) yeniden
çalışması gerekir; çalışmazsa KAP işleri "önce bootstrap çalışmalı" diye durur.

**3. Zamanlayıcıyı kur.**

```bash
scripts/server/install-cron.sh            # kur ya da yenile
scripts/server/install-cron.sh --print    # ne yazacağını göster, değiştirme
scripts/server/install-cron.sh --uninstall
```

Yalnızca iki işaret satırı arasındaki bloğu yazar; crontab'daki başka satırlara dokunmaz. Depo
güncellenip `scripts/server/crontab.txt` değiştiğinde yeniden çalıştırılır (şu an 19 satır).

**4. Dosya izinleri ve saat.** `.env` ve `grok` dosyaları bu makinenin başka hesaplarınca
okunabiliyorsa kurulum betiği uyarır: `chmod 600 .env grok` (Docker kurulumunu aynı klasörden
başka bir hesap çalıştırmıyorsa). Zamanlama İstanbul saatine göredir; `timedatectl` 6 Aralık
2026'da "System clock synchronized: no" diyordu, saat eşitlemesi düzeltilmeli.

## Günlük işleyiş

Saatler İstanbul saatidir. Her iş `scripts/server/finsent-job.sh <iş>` ile çalışır.

| İş | Ne zaman | Ne yapar | Yeni veri sürümü / ısıtma |
|---|---|---|---|
| `live-bist` | Hafta içi 10:00–18:30, 15 dakikada bir | BIST hisselerinin 15 dakika gecikmeli son fiyatı (`market_live`) | Yok |
| `live-us` | Hafta içi 16:00–00:30, 15 dakikada bir | ABD hisseleri; New York kapalıysa istek atmadan çıkar | Yok |
| `live-crypto` | Her gün, 15 dakikada bir | Binance'ten tek istekle 150 çift | Yok |
| `live-instrument` | Hafta içi 15 dakikada bir, hafta sonu saatte bir | Ons ve gram madenler, dolar, euro, BIST 100 | Yok |
| `kap-now` | Hafta içi 09:30–18:45 arası 15 dakikada bir; ayrıca 20:45, 22:15, 23:45 | Günün KAP listesi, yeni bildirimler, Grok puanı | En çok saatte bir, yalnızca yeni bildirim geldiyse; ısıtma yok |
| `daily-bist` | Hafta içi 18:50 (ikinci deneme 20:40) | Biten seansın günlük çubukları ve endeksin kendi çubuğu | Yeni gün eklendiyse sürüm; ısıtmayı `evening` yapar |
| `evening` | Hafta içi 19:10 (ikinci deneme 21:30) | Günün tam KAP geçişi (metinlerle), formasyonlar, aracı kurum dağılımı, X'te konuşulanlar (10 hisse), günün özeti | Bir sürüm, ardından ısıtma |
| `daily-world` | Her gün 03:20 | Kripto ve ABD'nin bir önceki günü | Yeni gün eklendiyse sürüm ve ısıtma |
| `daily-instrument` | Salı–cumartesi 08:35 | Madenlerin ve dövizin bir önceki günü | Yeni gün eklendiyse sürüm; ısıtmayı `morning` yapar |
| `morning` | Salı–cumartesi 08:45 | Önceki seansın takası, aracı kurum dağılımı bir kez daha | Bir şey yazıldıysa sürüm ve ısıtma |
| `bootstrap` | Elle | İlk hazırlık | – |

Bilmen gerekenler:

- **Canlı fiyat işleri veri sürümünü değiştirmez**; sayfa onları `/api/live`'dan ayrıca okur.
  Günlük tablolar (`market_daily`) yalnızca **bitmiş** günleri tutar: bir BIST çubuğu seans
  bittikten 30 dakika sonra yazılır.
- **Madenler neden sabah?** Kaynak, vadeli kontratın gününü New York'ta gece yarısından gece
  yarısına sayar (İstanbul'da kışın 08:00, yazın 07:00) ve çubuk günü bittikten 30 dakika sonra
  alınır. 03:20'de dünkü çubuk henüz bitmemiş sayıldığı için bir gün geç yazılıyordu.
- **Akşam geçen bildirimler.** Hafta içi bildirimlerin yaklaşık beşte biri 19:00'dan sonra
  yayımlanır. Üç gece bakışı bunları aynı gece gösterir; ertesi akşamın geçişi dünün listesini
  bir kez daha (yalnızca liste) sorar ve eksik kalanı tamamlar.
- **İkinci deneme (`--if-not-done`)** yalnızca günün ilk koşusu işini yapamadıysa çalışır (sunucu
  kapalıydı, veritabanına ulaşılamadı, süre doldu, bir parça hata verdi, alınamayan hisse kaldı).
  İlk koşu temiz bittiyse ya da bir kaynak "yavaşla / dur" dediyse istek atmadan çıkar.
- **Alınamayan hisse.** Bir hissenin fiyat isteği başarısız olursa o hisse borç olarak kaydedilir
  (`bist_updates.db`, `owed` tablosu) ve sonraki koşuda o günden itibaren yeniden sorulur.
  `daily-bist` o gün "HATA" yazar ve notunda "N hisse alınamadı, yeniden sorulacak" der.
- **Aynı iş iki kez başlamaz; aynı kaynağa iki iş birden gitmez.** İş başına bir kilit, kaynak
  başına (Yahoo, Binance, KAP, takas servisi) ortak bir kilit vardır. Her işin bir süre sınırı
  vardır (canlı fiyatlar 2–5 dakika, `kap-now` 14 dakika, `daily-bist` 30 dakika, `daily-world`
  60 dakika, `evening` 90 dakika, `morning` 120 dakika).
- **Bulut dosyası yokken** (hedef yerel veritabanı) cron'dan yalnızca fiyat işleri (`live-*`,
  `daily-*`) çalışır; `kap-now`, `evening` ve `morning` "atlandı" yazıp çıkar (model çağrısı ve
  KAP / takas isteği boşa gitmesin diye). `.env`'de `FINSENT_LOCAL_ALL_JOBS=1` hepsini çalıştırır.
- **Bu sunucunun yapmadıkları.** Yön tahminleri, fiyat aralıkları, model sepeti, altın modeli,
  fon raporları ve Spark işleri masaüstünde kalır; kopyaya oradan `cloud-push` ile gider. Masaüstü
  uzun süre çalışmazsa tahmin kartları "Tahmin güncel değil" notuna döner (5 iş gününden eski
  tahmin gösterilmez).

### Durumu görmek

```bash
scripts/server/durum.sh          # tablo
scripts/server/durum.sh --json   # aynı rakamlar, tek JSON
```

```
FinSent sunucu işleri · hedef: yerel geliştirme veritabanı

İş               Son çalışma         Süre  Sonuç        Not
live-bist        12-06 03:01        11 sn  tamam        seans kapalı · 624 sembol · fiyat 12-04 18:00
daily-bist       12-06 04:19         4 sn  tamam        yeni gün yok
kap-now          12-06 04:18         0 sn  atlandı      atlandı: hedef yerel veritabanı: burada yalnız fiyat işleri çalışır
...
Verinin son günü (hedef veritabanında)
BIST günlük              2026-12-04
KAP bildirimi            2026-12-04 23:27
...
Zamanlayıcı: kurulu değil. Kurmak için: scripts/server/install-cron.sh
```

Sonuç sütunu: `tamam`, `HATA` (bir parça başarısız; verinin geri kalanı yine yazılmıştır),
`ZAMAN AŞIMI`, `meşgul` (kaynağın kilidi süresinde boşalmadı), `atlandı` (iş bu hedef için değil).

Dosyalar `~/finsent-data/` altındadır (başka yer için `.env`'de `FINSENT_DATA_DIR`):

| Klasör | İçinde |
|---|---|
| `market/` | `bist_model_ready.db`, `bist_updates.db`, `world.db`, `takas.db`, `akd.db`, `funds.db` |
| `lake/` | Ham ve işlenmiş dosyalar (S3 yerine klasör), `state/kap_dedup_index.json`, `state/host.json` |
| `logs/` | `<iş>.log` (5 MB'ı geçince `<iş>.log.1` olur, bir öncekisi silinir) |
| `status/` | `<iş>.json`: başlangıç, bitiş, süre, çıkış kodu, tek satırlık özet |
| `locks/` | Kilit dosyaları |

Yeni yazılan dosyalar yalnızca senin hesabınca okunur (`umask 077`).

### Elle çalıştırmak

```bash
scripts/server/finsent-job.sh live-bist      # bir işi şimdi çalıştır (cron'la aynı kilit ve kayıt)
scripts/server/finsent-job.sh evening --if-not-done

# tek tek komutlar (önce ortam):
cd pipeline && . ../scripts/server/env.sh
.venv/bin/python -m finsent.cli live-prices --market all --dry-run   # çek ve göster, hiçbir şey kaydetme
.venv/bin/python -m finsent.cli daily-prices --market bist
.venv/bin/python -m finsent.cli kap-day --day 2026-12-04              # bir günün tam geçişi
.venv/bin/python -m finsent.cli kap-day --start 2026-11-30 --day 2026-12-04   # kaçan günler: tek pencere, yalnızca liste
.venv/bin/python -m finsent.cli social-now --symbols THYAO,GARAN
.venv/bin/python -m finsent.cli brief-now
.venv/bin/python -m finsent.cli host check      # hedefe ulaşılıyor mu, içinde ne var (yalnızca tarihler)
```

**Dikkat:** `env.sh` okunmuş bir kabukta `MYSQL_*` değerleri bulut veritabanını gösterir. `finsent
seed` ve `finsent reset-disclosures` böyle bir kabukta çalışmayı reddeder (tabloları boşaltırlar);
`--allow-remote` bu korumayı bilerek kaldırır. `finsent cloud-push` bu sunucuda hiç çalıştırılmaz.

## Masaüstü bilgisayar ne yapmalı

Masaüstündeki günlük akışın son adımı (`cloud_push`) eskisi gibi çalışmaya devam ederse iki yazar
olur: masaüstü, parmak izi değişen her ayı **kendi satırlarıyla** yeniden yazar. Bu sunucunun
eklediği ama masaüstünde olmayan satırlar (yeni maden kodları, masaüstünün kapalı olduğu günler,
gece gelen bildirimler) o ayda silinir; sunucu bir sonraki koşusunda fiyatları (son 45 günün eksik
günleri), akşam geçişinde de son 10 günün bildirimlerini geri yazar. Arada saatler süren bir boşluk
olur. Seçenekler:

1. **Masaüstünü bu sürüme güncelle** (`git pull`, sonra `docker compose build airflow && docker
   compose up -d airflow`). O zaman masaüstü de aynı kaynaklardan aynı günleri üretir, fark
   küçülür; eksilen bir parçayı göndermek yerine bekletir ve `cloud_push` görevi kırmızıya döner
   (aşağıda). Tahminler, model sepeti ve fonlar kopyaya gitmeye devam eder.
2. **Masaüstünün `cloud_push` görevini durdur** (`.env`'den `FINSENT_CLOUD_DB_HOST`'u boşalt, sonra
   `docker compose up -d airflow`; görev ayar yokken atlar).
   En basiti; ama tahminler, model sepeti, fonlar ve altın modeli kopyada o günden sonra
   yenilenmez. Bunları elle göndermek için: `finsent cloud-push --tables forecasts,model_scores,…`
   (önce `--dry-run`).

Karar kullanıcıdadır; ikisi de TiDB'ye karşı denenmedi.

İsteğe bağlı: masaüstündeki `data/market/takas.db`, `akd.db` ve `funds.db` dosyalarını bu
sunucuda `~/finsent-data/market/` altına kopyalamak. Buradaki depolar gençtir (birkaç seans);
aracı kurum dağılımının 21 ve 63 seanslık pencereleri ve fon tabloları, yerel depo onları yeniden
kurabilecek kadar dolana dek kopyada **olduğu gibi bırakılır** (silinmez, ama yenilenmez).

## Sorun giderme

| Belirti | Bak / yap |
|---|---|
| Bir iş `HATA` | `~/finsent-data/logs/<iş>.log` son satırları; `durum.sh` notu hangi parçanın düştüğünü söyler. Çoğu iş tekrar çalıştırılabilir: `scripts/server/finsent-job.sh <iş>` |
| `kap-now` / `evening`: "önce bootstrap çalışmalı" | Hedef değişmiş: `scripts/server/finsent-job.sh bootstrap` |
| Notta `lexicon_fallbacks=N` | Model yerine sözlük puanlamış (anahtar yok, API hatası). Satırlar yüklendi; onarmak için `python -m finsent.rescore` |
| "N hisse alınamadı, yeniden sorulacak" | Kendiliğinden yeniden sorulur (20:40 denemesi ve ertesi gün) |
| Kaynak "yavaşla" dedi (HTTP 418 / 429) | O koşu o kaynakta durur ve yeniden denemez; kural gereği beklenir |
| Takas servisi `needLicence` dedi | İş durur, başka yoldan denenmez (kural) |
| Bağlantı hatası 2013 "Lost connection" | TiDB boşta kalan bağlantıyı 340 saniyede, 30 dakikayı aşanı da kesebilir; TLS bağlantısı üç kez denenir. Tekrarlıyorsa TiDB panelinde kotaya bak |
| Kopya eski veriyi gösteriyor | `durum.sh` "Veri sürümü" satırı değişti mi? Değiştiyse sayfa yeni cevabı ilk açılışta hesaplar; beklemeden hazırlatmak için `finsent cloud-warm` (bu sunucuda `env.sh` okunmuş kabukta ya da masaüstünde; gönderim değildir, yalnızca kopyaya sayfalarını hesaplatır) |
| Masaüstünde `cloud_push` kırmızı, mesajda "held back" | Masaüstünün veritabanı, daha önce gönderdiğinden belirgin biçimde az satır tutuyor (bir ayın %80'inden azı ya da hiç). Masaüstü eksikse önce onu tamamla; masaüstü doğruysa `finsent cloud-push --allow-drop` (yok olan parçalar) ya da `--force` (küçülen parçalar) |
| Zamanlayıcı çalışmıyor | `crontab -l` içinde "finsent server jobs" bloğu var mı; depo yolunda boşluk ya da `%` olmamalı |

## Maliyet

**Model harcaması (xAI).** 6 Aralık 2026'da yerel veritabanına karşı ölçülenler:

| İş | Ölçüm | Not |
|---|---|---|
| Günün tam KAP geçişi (`kap-day`) | Yaklaşık 6 dakika, 130 bildirim, 129 hızlı model çağrısı | Hızlı modelde bildirim başına yaklaşık 0,0005–0,001 dolar |
| `kap-now`, yeni bildirim yokken | 2 saniye, model çağrısı yok | |
| X'te konuşulanlar (`social-now`) | 2 hisse için 169 saniye, 0,485 dolar | Hisse başına yaklaşık 0,24 dolar; **10 hisse için günde yaklaşık 2,4 dolar, bu rakam 2 hisseden uzatıldı** |
| Günün özeti (`brief-now`) | 65 saniye, 0,14 dolar | Günde bir |

Yani bir işlem günü kabaca 2,5–3 dolar; en büyük kalem X araması. Azaltmak için `.env`'de
`FINSENT_SOCIAL_TOP_N` (varsayılan 10) düşürülür. Asistanın harcaması ayrıdır ve kullanıma
bağlıdır: her model adımı yaklaşık 17,7 bin giriş belirteci taşır, bir planlama turu 35–63 bin
belirteç tutar; API maliyeti yalnızca arama yapılan turlarda bildirir, o yüzden harcama belirteç
sayısından izlenir (PHP hata kaydındaki `[finsent] agent turn: …` satırı).

**Veritabanı istek birimi (TiDB Cloud, ücretsiz plan: ayda 50 milyon; dolunca ay sonuna kadar
bağlantı kabul etmez).** Bu sunucunun gerçek tüketimi **ölçülmedi**: TiDB'ye karşı hiçbir iş
çalıştırılmadı. Bilinenler ve tahminler:

- Saklanan bir cevabı vermek tek satır okumaktır; ağır bir sayfayı hesaplamak binlerce birim
  tutar (açılış sayfası 15–20 bin, 3 Aralık ölçümü).
- **Her yeni veri sürümü** kopyanın sakladığı cevapları boşaltır; sayfalar bir sonraki açılışta
  (ya da ısıtmada) yeniden hesaplanır. Bütün sayfaların bir kez yeniden hesaplanması yaklaşık
  70 bin birim **tahmin edildi** (ölçüm değil).
- Bir işlem gününde sürüm sayısı: `kap-now` en çok saatte bir (seans içinde yaklaşık 10, gece
  bakışlarıyla 3 daha), `daily-bist`, `evening`, `daily-world`, `daily-instrument`, `morning`.
  Isıtma: `evening`, yeni gün geldiğinde `daily-world`, `morning`.
- Canlı fiyat işlerinin (15 dakikada bir 624 + 503 + 150 + 11 satır) birim tüketimi bilinmiyor.

Yapılacak: zamanlayıcı kurulduktan sonraki **ilk tam işlem gününün** tüketimini TiDB panelinden
oku; siteyi arkadaşlarına ondan sonra aç. Yüksekse `.env`'de `FINSENT_KAP_MARK_MINUTES=180`
(seans içinde haber listesi en çok 3 saat geriden gelir) ve gece `kap-now` satırlarını
`crontab.txt`'den çıkarıp `install-cron.sh`'i yeniden çalıştırmak ilk iki ayardır.

## Ayarlar

Hepsi `.env`'de, hepsinin çalışan bir varsayılanı var (`.env.example` açıklamalarıyla):

| Değişken | Varsayılan | Ne |
|---|---|---|
| `FINSENT_DATA_DIR` | `~/finsent-data` | Depolar, göl klasörü, kayıtlar, durum dosyaları |
| `FINSENT_CLOUD_ENV` | `~/.finsent-cloud.env` | `tidb-kur.sh`'in yazdığı dosya |
| `FINSENT_LOCAL_DB_HOST`, `FINSENT_LOCAL_DB_PORT` | `127.0.0.1`, `3307` | Bulut dosyası yokken hedef |
| `FINSENT_LOCAL_ALL_JOBS` | `0` | `1`: yerel hedefte de `kap-now`, `evening`, `morning` |
| `FINSENT_KAP_MARK_MINUTES` | `60` | `kap-now` iki veri sürümü arasında en az kaç dakika bekler |
| `FINSENT_SOCIAL_TOP_N`, `FINSENT_SOCIAL_SYMBOLS` | `10`, boş | Akşam X araması kaç hisse için / hangi hisseler için |
| `FINSENT_LLM_EFFORT` | `low` | Grok'un yapılandırılmış metinlerinde düşünme düzeyi |

`.env` düz metin olarak (ANAHTAR=DEĞER) okunur, kabuk kodu olarak çalıştırılmaz; değerin
çevresindeki tırnaklar atılır. `MYSQL_HOST`, `MYSQL_TLS`, `FINSENT_LAKE_DIR`, `FINSENT_TARGET` gibi
değerleri işler için `env.sh` kendisi belirler; `.env`'ye yazılmaz.
