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
güncellenip `scripts/server/crontab.txt` değiştiğinde yeniden çalıştırılır (şu an 29 satır).

**4. Dosya izinleri ve saat.** `.env` ve `grok` dosyaları bu makinenin başka hesaplarınca
okunabiliyorsa kurulum betiği uyarır: `chmod 600 .env grok` (Docker kurulumunu aynı klasörden
başka bir hesap çalıştırmıyorsa). Zamanlama İstanbul saatine göredir; `timedatectl` 6 Aralık
2026'da "System clock synchronized: no" diyordu, saat eşitlemesi düzeltilmeli.
9 Aralık 2026'da saat hâlâ yaklaşık 130 saniye ilerideydi; canlı bot motoru mumun kapandığını Binance'in
işaretinden anladığı için işlemler etkilenmez, yalnızca her dakika bir uyarı yazar. Bu sunucuya herkes aynı
hesapla (`bghacettepe`, sudo yetkili) girdiği için dosya izinleri o kişilere karşı koruma sağlamaz.
Okul ağı dışarıya NTP'yi (UDP 123) kapatıyor, `ntp.ubuntu.com` hiç cevap vermez; ağ geçidi `10.199.2.254`
ise NTP sunar. Saatin eşitlenmesi için:

```bash
sudo mkdir -p /etc/systemd/timesyncd.conf.d
printf '[Time]\nNTP=10.199.2.254\nFallbackNTP=ntp.ubuntu.com\n' | sudo tee /etc/systemd/timesyncd.conf.d/okul.conf
sudo systemctl restart systemd-timesyncd
timedatectl | grep synchronized          # "yes" olmalı
```

**5. Bu sunucudaki Docker kurulumu.** Eski yerel geliştirme kapları (test veritabanı 3307, ev kopyası
8080, Airflow 8081, MLflow 5000, S3 8333) bu makinede çalışır; canlı sistem bunları kullanmaz (yalnızca
PHP testleri 8080'deki kopyada koşar). Ev kopyası giriş istemez ve sahip gibi davranır (Grok anahtarı
dahil), veritabanlarının şifreleri de geliştirme şifreleridir. Bu yüzden `docker-compose.yml` her kapıyı
yalnızca `127.0.0.1` üzerinden açar. 9 Aralık 2026'ya kadar kapılar okul ağına açıktı; değişikliğin geçmesi
için kaplar sudo ile yeniden kurulmalıdır (bu hesap `docker` grubunda değil):

```bash
cd ~/Desktop/ali/finsent
sudo docker compose up -d --no-deps mysql web     # kapıları 127.0.0.1'e taşır (veri silinmez)
sudo docker compose stop airflow mlflow s3 strategy-runner   # canlı sistem kullanmaz
sudo ss -tlnp | grep -E ':(3307|8080|8081|5000|8333) '   # hepsi 127.0.0.1 ya da hiç görünmemeli
```

## Günlük işleyiş

Saatler İstanbul saatidir. Her iş `scripts/server/finsent-job.sh <iş>` ile çalışır.

| İş | Ne zaman | Ne yapar | Yeni veri sürümü / ısıtma |
|---|---|---|---|
| `live-bist` | Hafta içi 10:00–18:45, 15 dakikada bir | BIST hisselerinin 15 dakika gecikmeli son fiyatı (`market_live`) | Yok |
| `live-us` | Hafta içi 16:00–00:30, 15 dakikada bir | ABD hisseleri; New York kapalıysa istek atmadan çıkar | Yok |
| `live-crypto` | Her gün, 15 dakikada bir | Binance'ten tek istekle 150 çift | Yok |
| `live-instrument` | Hafta içi 15 dakikada bir, hafta sonu saatte bir | Ons ve gram madenler, dolar, euro, BIST 100 | Yok |
| `kap-now` | Her gün 07:00–24:00 arası 15 dakikada bir, gece saatte bir (:10) | KAP listesi; yalnızca yeni bildirimler Grok'la puanlanır ve iki cümlelik Türkçe yorum alır | Yok: açık sayfalar yeni bildirimleri `/api/kap-live`'dan 3 dakikada bir kendileri alır |
| `x-now` | Hafta içi 12:45 | X'te en çok konuşulan BIST hisseleri (tek Grok çağrısı, `social_trending`) | Borç bırakır |
| `funds-returns` | Hafta içi 11:20 ve 19:40 | TEFAS getiri tablosu (tek istek), yalnızca değişen fonlar | Borç bırakır |
| `daily-bist` | Hafta içi 18:50 (ikinci deneme 20:40) | Biten seansın günlük çubukları | Yeni gün eklendiyse sürüm |
| `research` | Hafta içi 18:58 (ikinci deneme 20:50) | Yön tahmini ve fiyat aralıkları, model sepeti ve sıralama; 30 günden eski tahminleri siler | Borç bırakır |
| `evening` | Hafta içi 19:10 (ikinci deneme 21:30) | Günün tam KAP geçişi, formasyonlar, aracı kurum dağılımı, X (keşif + ilk 5 hisseyi okuma), günün özeti | Bir sürüm (bekleyenler dahil), ardından ısıtma |
| `follow` | Hafta içi 20:15 | Model sepetini izleyen sanal portföyleri kopyada sepete getirir (tek kullanımlık anahtarla) | Yok |
| `bots` | Her gün 03:50, 10:50 | Binance botları: kopyadan işleri alır, stratejileri ağsız, sırsız ve dosya erişimsiz bir korumalı alanda (`unshare --net` + Node `--permission`) çalıştırır, yalnızca hedef ağırlıkları kopyaya geri verir; emirleri kopya verir | Yok |
| `bots-live` | Her dakika başlatılır, durdurulana kadar çalışır | Canlı botlar (1 saniyeden 4 saate mumlar, Grok'un karar verdiği yapay zekâ botları): Binance'in herkese açık mumlarını websocket'ten izler, her kapanan mumda stratejiyi bot başına ayrı, kalıcı bir korumalı süreçte (`runner.js --serve`) ya da Grok'la değerlendirir; ağırlıklar değişince kopyaya gönderir, emirleri kopya verir. Ayrıntı ve durdurma aşağıda | Yok |
| `financials` | Her gün 22:20 | Mali tablolar: son on günde KAP'a finansal rapor veren şirketler (`kap-now`'un yazdığı bildirimlerden okunur, KAP'a ayrıca gidilmez), son tarihi geçmiş çeyreği eksik olanlar, yeni şirketler ve son beş yılın eksik çeyrekleri; İş Yatırım'a 3 sn arayla en çok 300 istek, ardından sırası gelen en çok 40 ABD şirketi (SEC). Dönem dışında çoğu akşam hiç istek atmaz | Borç bırakır |
| `funds-reports` | Salı–cumartesi 00:30 | KAP'taki yeni fon portföy raporları, OCR, saklama, fon ve ay başına ekleyerek yükleme | Borç bırakır |
| `daily-world` | Her gün 03:20 | Kripto ve ABD'nin bir önceki günü | Bir sürüm (bekleyenler dahil), ısıtma |
| `daily-instrument` | Salı–cumartesi 08:35 | Madenlerin ve dövizin bir önceki günü | Borç bırakır |
| `gold` | Salı–cumartesi 08:40 | Altın ve gümüş tahmini (kendi HTTP istemcisiyle, yfinance yok) | Borç bırakır |
| `morning` | Salı–cumartesi 08:45 | Önceki seansın takası, aracı kurum dağılımı bir kez daha | Bir sürüm (bekleyenler dahil), ısıtma |
| `research-weekly` | Cumartesi 04:30 | Modeli yeniden eğitir, aralık ve altın çalışmaları, KAP konu çalışması (yalnızca BIST fiyatlarıyla) | Borç bırakır |
| `watch` | Her saat :05 | Yazar işareti (heartbeat), günde bir eksik tabloları kurar, Sistem sayfasının "Veri tazeliği" raporu | Yok |
| `bootstrap` | Elle | İlk hazırlık: tablolar, KAP dizini, yazar işareti | – |

"Borç bırakır": iş kendi veri sürümünü bırakmaz, `host.mark_pending` ile bir sürüm borcu yazar;
bir sonraki `evening`, `morning` ya da `daily-world` hepsi için **tek** sürüm bırakıp kopyayı ısıtır.
Böylece bir hafta içi günü birkaç sürümle geçer (her sürüm saklanan cevapları boşaltır ve TiDB
istek birimi harcar).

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
  60 dakika, `financials` 60 dakika, `evening` 90 dakika, `morning` 120 dakika).
- **Bulut dosyası yokken** (hedef yerel veritabanı) cron'dan yalnızca ücretsiz işler çalışır
  (`live-*`, `daily-*`, `research`, `research-weekly`, `gold`, `watch`); `kap-now`, `evening`,
  `morning`, `x-now`, `funds-*`, `financials`, `follow` ve `bots` "atlandı" yazıp çıkar. `.env`'de
  `FINSENT_LOCAL_ALL_JOBS=1` hepsini çalıştırır.
- **Canlı botlar (`bots-live`).** Bir iş değil, sürekli çalışan bir süreçtir (`pipeline/finsent/host_live.py`).
  Cron her dakika başlatmayı dener; çalışırken bu sessizce hiçbir şey yapmaz (tek kopya), çökerse ya da makine
  yeniden açılırsa en çok bir dakikada geri gelir. Süre sınırı yoktur; kendi kaydını 4 MB'ta döndürür
  (`~/finsent-data/logs/bots-live.log`). Yalnızca bulut hedefinde çalışır (kopyayı sürer). Dakikada bir kopyadan
  planı ister (bedava Render hizmetini de uyanık tutar) ve kopyanın veritabanına `app_settings['bots_live']`
  kalp atışını yazar; uygulamanın Binance sayfası "motor çalışıyor" bilgisini oradan okur.
  - **Durum:** `tail ~/finsent-data/logs/bots-live.log`; `pgrep -af "finsent.cli bots-live"`; işçi süreçleri
    `pgrep -af "runner.js --serve"` (bot başına bir tane). Kuru deneme: `env.sh` okunmuş kabukta
    `cd pipeline && .venv/bin/python -m finsent.cli bots-live --once-plan` (planı bir kez sorar, sayıları yazar;
    hiçbir şey çalışmaz, işlem yapılmaz).
  - **Durdurma:** kalıcı olarak `touch ~/finsent-data/bots-live.off` (çalışan süreç bir dakika içinde temizce
    çıkar, cron yeniden başlatmaz; geri açmak için dosyayı sil). Hemen durdurmak için ayrıca
    `pkill -TERM -f "finsent.cli bots-live"` (yalnız bu komut bir dakika sonra yeniden başlatılır). Kopyadan
    (sunucuya girmeden) beklemeye almak için veritabanında `app_settings['bots_live_off'] = '1'`: süreç çalışır ama
    akış, işçi ve işlem yoktur; kalp atışı "off" der.
  - **Grok botları:** bot başına UTC günde en çok `FINSENT_AI_BOT_DAILY_CALLS` (varsayılan 300) çağrı (sayaç
    `~/finsent-data/status/ai-bot-calls.json`), çağrı başına 60 saniye, en kısa mum 5 dakika. Haber izni olan bot
    saatte en çok bir kez web ve X'te arar (`FINSENT_AI_BOT_NEWS_MINUTES`). Model `XAI_MODEL`
    (`FINSENT_AI_BOT_MODEL` ile ayrıca seçilebilir).
  - Kod botları `unshare --user --net` olmadan hiç çalışmaz (günlük `bots` işiyle aynı korumalı alan, 160 MB bellek).
- **X harcaması.** Zamanlanmış X işleri ve sayfadaki "Şimdi ara" düğmesi günlük ortak bir dolar
  sınırını paylaşır (`FINSENT_SOCIAL_DAILY_USD`, varsayılan 3; misafirler en çok yarısını
  kullanır). Harcama `social_spend` tablosunda tutulur.
- **Tek yazar.** Bu sunucu kopyanın veritabanına `app_settings.writer` işaretini bırakır ve `watch`
  her saat yeniler. Başka bir makinenin `finsent cloud-push`'u işaret 3 günden tazeyse reddedilir
  (`--force` ile geçilir). Eski kodla çalışan bir masaüstü işareti okumaz: onun push'unu elle kapatmak
  gerekir (aşağıda).

## Masaüstü bilgisayar ne yapmalı

Artık **kopyanın tek yazarı bu sunucudur**: fiyatlar, KAP, X, takas, aracı kurum dağılımı, tahminler,
model sepeti, altın tahmini, fonlar ve çalışmalar buradan yazılır. Masaüstünün push'u kapatılmalıdır:

1. Masaüstündeki `.env`'de `FINSENT_CLOUD_DB_HOST=` satırının başına `#` koy.
2. `docker compose up -d` (ayarı değişen kaplar yeniden kurulur; veri silinmez).

Bundan sonra masaüstündeki DAG çalışsa bile `cloud_push` adımı "skipped" der. Masaüstü bu sürüme
güncellenirse (`git pull` ve imajı yeniden kurmak) push, sunucunun yazar işaretini görüp kendiliğinden
reddeder. Push'u yeniden açmak yalnızca bu sunucu kalıcı olarak kapatılırsa anlamlıdır.

Bir kerelik geçmiş: aracı kurum dağılımı (2026-08-28'den beri), takas (27 ve 30 Kasım) ve Kasım fon
raporlarının bir kısmı 2026-12-06'da bu sunucunun depolarına indirildi; kalan Kasım raporlarını gece
`funds-reports` tamamlar. Masaüstündeki `funds.db`, `akd.db`, `takas.db` dosyalarını buraya kopyalamak
artık gerekmiyor; kopyalanırsa daha eski aylar da buradan yeniden kurulabilir.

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
| Grok botu (`bots-live`) | **Ölçülmedi.** Bir çağrının girdisi 5 coinle yaklaşık 16 bin karakter (5–6 bin belirteç), tek coinle yaklaşık 4 bin karakter | 15 dakikalık bot günde 96, 5 dakikalık bot 288 çağrı yapar (üst sınır 300); haber araması ayrıca X gönderisi başına ücretlidir |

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
| `FINSENT_AI_BOT_DAILY_CALLS` | `300` | Bir Grok botunun UTC günde en çok kaç çağrı yapacağı |
| `FINSENT_AI_BOT_NEWS_MINUTES` | `60` | Haber izni olan Grok botunun iki arama arasında en az kaç dakika bekleyeceği |
| `FINSENT_AI_BOT_MODEL` | `XAI_MODEL` | Grok botlarının modeli |
| `FINSENT_FINANCIALS_BUDGET`, `FINSENT_FINANCIALS_US_PER_RUN` | `300`, `40` | `financials` işinin bir akşamda İş Yatırım'a ve SEC'e en çok kaç istek atacağı |
| `FINSENT_FINANCIALS_INTERVAL_S`, `FINSENT_SEC_INTERVAL_S` | `3`, `1` | İki istek arasındaki saniye (İş Yatırım, SEC) |
| `FINSENT_FINANCIALS_MINUTES` | `40` | `financials` işinin kaç dakika istek atacağı: İş Yatırım bitimden on dakika önce, SEC bitimde durur; sonrası sunucu veritabanına yüklemedir (işin sınırı 60 dakika) |
| `FINSENT_FINANCIALS_USER_AGENT` | `finsent/1.0 (personal research project)` | İş Yatırım'a giden isteklerin tarayıcı adı; genel bir ad, kişisel bilgi yok |
| `FINSENT_SEC_USER_AGENT` | `finsent/1.0 (personal research project)` | SEC bir gün genel adı reddederse buraya bir iletişim adresi eklenebilir (SEC'in adil kullanım kuralı bunu ister); varsayılan kişisel bilgi göndermez |

`.env` düz metin olarak (ANAHTAR=DEĞER) okunur, kabuk kodu olarak çalıştırılmaz; değerin
çevresindeki tırnaklar atılır. `MYSQL_HOST`, `MYSQL_TLS`, `FINSENT_LAKE_DIR`, `FINSENT_TARGET` gibi
değerleri işler için `env.sh` kendisi belirler; `.env`'ye yazılmaz.
