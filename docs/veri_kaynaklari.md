# Veri kaynakları

FinSent'teki her verinin nereden, nasıl ve hangi kuralla geldiği. Tablo 14 Aralık 2026 durumunu gösterir.

Veriyi iki makine çeker. **Hep açık sunucu** (cron; [sunucu.md](sunucu.md)) fiyatları, gecikmeli son fiyatları, KAP bildirimlerini, takası, aracı kurum dağılımını, X'te konuşulanları, günün özetini, mali tabloları ve VİOP gün sonu bültenini alır ve arkadaşların girdiği kopyanın veritabanına doğrudan yazar. **Masaüstü** (Airflow, hafta içi 19:30) aynı kaynakları kendi veritabanı için çeker; ayrıca tahminleri, model sepetini, fonları ve altın modelini üretir. Aşağıdaki "Sıklık" sütunu sunucunun saatleridir (İstanbul).

## Kurallar (her kaynak için aynı)

- **Dürüst User-Agent.** İstekler kendini `finsent/1.0 (personal research project)` olarak tanıtır; tarayıcı taklidi yapılmaz.
- **Giriş yok, engel aşma yok.** Yalnızca oturum açmadan erişilen veriler kullanılır. Bot kontrolü, CAPTCHA ya da lisans duvarı çıkarsa o kaynak o iş için kullanılmaz.
- **Aralıklı istek.** Her kaynağa, yayımladığı sınırların çok altında ve aralıklı gidilir; sunucuda aynı kaynağa giden iki iş birbirini bekler (kaynak başına tek kilit). "Yavaşla" yanıtı (HTTP 418 / 429) ya da lisans isteği (`needLicence`) çalışmayı durdurur; yeniden denenmez, başka yoldan istenmez.
- **Yerelde kalan veri.** Takas ve aracı kurum dağılımı lisanslı piyasa verisidir: yerel depoda durur, herkese açık veri paketine (`finsent seed`) girmez. Yerel depolar masaüstünde `data/market/`, hep açık sunucuda `~/finsent-data/market/` altındadır. Kripto ve ABD fiyatları da pakete girmez; `finsent world-update` kaynağından yeniden alır. VİOP bülteni de pakete girmez (Borsa İstanbul'un gün sonu verisi lisanslı bir üründür): ham dosyalar `viop.db`'de durur, uygulamada kaynağıyla gösterilir, toplu dışa aktarılmaz.

## Borsa İstanbul

| Veri | Kaynak | Nasıl alınıyor | Sıklık | Yerel depo |
|---|---|---|---|---|
| Günlük fiyat geçmişi, 1996 – 21 Kasım 2025 (586 hisse; kapanış, en yüksek, en düşük, hacim, piyasa değeri, göstergeler) | Projenin başlangıçtaki hazır veritabanı (`bist_model_ready.db`) | Salt okunur açılır, hiç değiştirilmez | Sabit | `data/market/bist_model_ready.db` |
| Günlük fiyat, 24 Kasım 2025 sonrası; BIST 100; dolar kuru | Yahoo Finance grafik ucu (`v8/finance/chart`), doğrudan ve kendi adıyla (`yfinance` değil) | `finsent.market_refresh`: hisse başına bir istek (yaklaşık 650 istek, 4 dakika), 2 bağlantı. Bir seans, bitişinden 30 dakika sonra yazılır; alınamayan hisse sonraki koşuda yeniden sorulur | Her işlem günü 18:50 | `bist_updates.db` |
| Son fiyat, bütün BIST hisseleri (15 dk gecikmeli) | Yahoo Finance `v8/finance/spark` | `finsent live-prices`: istek başına 20 sembol, 0,35 sn arayla (32 istek, yaklaşık 11 sn). Hacim yok; gün içi en yüksek / en düşük 5 dakikalık kapanışlardan | Seans içinde 15 dakikada bir | MySQL `market_live` (hiçbir yere gönderilmez) |
| Tek hissenin anlık fiyatı ve seans içi mumları (15 dk gecikmeli) | Yahoo Finance grafik ucu | Uygulama ister, 60 sn önbellekte tutar | İstek üzerine | – |
| KAP bildirimleri (liste ve metin) | www.kap.org.tr, sitenin kendi arayüzünün kullandığı herkese açık uçlar | Bakış başına bir liste isteği; metinler yalnızca akşamki tam geçişte, 3–3,5 sn arayla. Kaçan günler tek pencerede, yalnızca listeyle tamamlanır | Seans içinde 15 dakikada bir, gece üç kez; tam geçiş 19:10 | Ham alan (sunucuda klasör, masaüstünde S3) + MySQL |
| Bildirimlerin duygu skoru | xAI Grok (ücretli API, yapılandırılmış çıktı) ya da Türkçe sözlük | Bildirim metni üzerinden | Her işlem günü | MySQL |
| X'te konuşulanlar, günün özeti | Grok'un X ve web araması | En hareketli hisseler için | Her işlem günü | MySQL |
| Takas (hangi kurumda kaç lot duruyor) | myfinans.net'in arkasındaki herkese açık WebSocket (`wss://myapi.agency`) | `takasanaliz,SEMBOL,TARİH`; 0,5 sn aralık, en çok 2 bağlantı | Her işlem günü (önceki seans, sabah 08:45); ay sonları 2021'den beri | `takas.db` |
| Aracı kurum dağılımı (kim aldı, kim sattı) | Aynı WebSocket | `akdk,KURUM,TARİH` ve `akdh,HİSSE,TARİH`; yalnızca bitmiş seanslar | Her işlem günü (28 Ağustos 2026'dan beri); aylık toplamlar 2021'den beri | `data/market/akd.db` |
| Fonların portföyleri | KAP'taki aylık "Portföy Dağılım Raporu" bildirimleri (PDF) | Rapor indirilir, tablo okunur (gerekirse OCR) | Aylık | `data/market/funds.db` |
| Mali tablolar (bilanço, gelir tablosu, nakit akışı; şirket, banka ve sigorta düzenleri), 2008'e kadar | İş Yatırım'ın şirket kartlarının arkasındaki `MaliTablo` yanıtı (KAP'a bildirilen raporların rakamları; MANAS 2026/9 KAP'ın XBRL tablosuyla liraya kadar tuttu) | `finsent.financials`: şirket ve dört çeyrek başına tek JSON, 3 sn arayla. Hangi şirketin rapor verdiği `kap-now`'un yazdığı "Finansal Rapor" bildirimlerinden bilinir; tutulan dönem bir daha istenmez. Resmî bir API değildir ve İş Yatırım'ın `robots.txt`'i bu yolu robotlara kapatır (`Disallow: /_layouts/`); hacim bu yüzden şirket başına dönemde birkaç istekle sınırlıdır, kaynak uygulamada adıyla ve bağlantısıyla gösterilir, veri paketine girmez | Her akşam 22:20, yalnızca yeni rapor verenler; ilk akşamlarda son beş yıl | `financials.db` |
| Fon getirileri, tür, risk değeri | TEFAS'ın herkese açık getiri sayfası | Tek istek; TEFAS'ın robotlara kapattığı `/api/` yolu kullanılmaz | Her işlem günü | `data/market/funds.db` |
| Altın, gümüş, platin, paladyum (ons), dolar, euro, BIST 100: günlük çubuklar | Yahoo Finance grafik ucu, doğrudan (`GC=F`, `SI=F`, `PL=F`, `PA=F`, `USDTRY=X`, `EURTRY=X`, `XU100.IS`) | `finsent.instruments`: 7 istek; yalnızca bitmiş seanslar, hafta sonu çubuğu yazılmaz. Gram fiyatlar (altın, gümüş, platin, paladyum) ons × dolar ÷ 31,1035 ile türetilir | Salı–cumartesi 08:35 (endeksin çubuğu akşam 18:50) | MySQL |
| Aynı 7 kodun son fiyatı (yaklaşık 15 dk gecikmeli) | Yahoo Finance `v8/finance/spark` | Tek istek; gram fiyatlar aynı anda türetilir | Hafta içi 15 dakikada bir, hafta sonu saatte bir | MySQL `market_live` |
| VİOP günlük bülteni: vadeli ve opsiyon gün sonu (her serinin uzlaşma fiyatı, işlem hacmi, açık pozisyonu; son iki yıl, en erken 4 Ocak 2021) | Borsa İstanbul, resmî, `data/vadeli/viop_YYYYMMDD.csv` (akşam 20:00 civarı yayımlanır) | `finsent.viop`: işlem günü başına 1 istek, 3 sn arayla; tutulan gün bir daha istenmez; 403/418/429'da durur ve 7 gün yalnızca günün dosyası istenir, art arda 3 hata koşuyu bitirir. BIST 30 spotu için 1 Yahoo isteği (`XU030.IS`); pay spotu aynı günün kapanışı, dolar spotu 18:50 kuru. Kaynak uygulamada adıyla ve bağlantısıyla gösterilir, veri paketine girmez | İş günleri 20:25 (21:55 ikinci deneme); ilk akşamlarda geçmişten 20'şer seans | `viop.db` + MySQL |

Bilinen sorunlar:

- **Yahoo hacmi 130 hisse-günde yanlış** (çok yüksek lotlu hisselerde hacim 0 ya da tam 2³⁰ lot eksik; en çok SASA). Aracı kurum dağılımıyla karşılaştırılarak bulundu; henüz onarılmadı ([araci_kurum_dagilimi.md](araci_kurum_dagilimi.md)).
- **`yfinance` kısmen kaldırıldı (6 Aralık 2026).** Kütüphanenin kurulu sürümü (1.8.0) Yahoo'ya kendini Chrome tarayıcısı gibi tanıtarak gidiyor (`impersonate="chrome"`): "dürüst User-Agent" kuralına aykırı. BIST günlük güncellemesi (`market_refresh.py`) ve altın / döviz / endeks serileri (`instruments.py`) artık Yahoo'ya doğrudan ve kendi adıyla gidiyor (`world.Http`), kripto ve ABD kodu gibi. **Hâlâ `yfinance` kullananlar:** altın modelinin makro verileri (`gold_forecast.py`), seans içi mumların toplanması (`intraday.py`) ve `market.load_from_yfinance`; üçü de yalnızca masaüstü akışında çalışır, hep açık sunucuda çalışmaz. Veri paketinin açıklama metni (`snapshot.py`) de hâlâ "via yfinance" diyor. Bunların da aynı yola çekilmesi açık bir iştir.
- **Platin ve paladyumda günlük mum çoğu gün tek fiyattır.** Yahoo'nun `PL=F` ve `PA=F` serileri çoğu gün yalnızca uzlaşma fiyatını verir (2026'da platin çubuklarının yaklaşık üçte ikisinde açılış = en yüksek = en düşük = kapanış). Grafik böyle bir seriyi kapanıştan kapanışa çizer ve bunu yazar. Geçmişleri de altınınkinden kısadır (gram platin 2005'ten beri 4.954 gün; gram altın 5.512).
- **Ons fiyatlar vadeli kontrat fiyatıdır** (COMEX / NYMEX), spot değil; spottan birkaç dolar ayrılabilir. Kuyumcu ve banka fiyatları makas ve işçilik kadar farklıdır. Sarrafiye kartındaki değerler bir kaynaktan alınmaz: gram altından ve Darphane ağırlıklarından hesaplanan has altın değeridir.
- **Bir hissede günlük ve gün içi veri çelişiyor** (DUNYH, 4 Aralık 2026: günlük çubuk 109,10 ve değişimsiz, gün içi akış 15,32 ve −%9,99). Hangisinin doğru olduğu belirlenmedi.
- **Seans açıkken hiçbir şey sınanmadı.** Canlı fiyat işleri bir hafta sonunda yazıldı; "seans açık" durumu, gerçek gecikme (ABD için 15 dakika ölçülmemiş, temkinli bir rakamdır) ve tatil günü davranışı yalnızca uydurma yanıtlarla birim testinde görüldü.
- **Yahoo'nun grafik ucu resmî bir API değildir** ve `robots.txt` dosyası tarayıcı robotlarına kapalıdır. Kişisel araştırma için kullanılıyor; satılacak bir ürün lisanslı bir fiyat kaynağı ister.
- **VİOP verisinin kullanım koşulu.** VİOP verisi Borsa İstanbul'un sitesinde girişsiz indirilebilen günlük bülten dosyasından (`viop_YYYYMMDD.csv`) alınır; ancak sitenin "Telif Hakkı ve Çekince İhbarı" bilgilerin yazılı izin olmadan kopyalanmasını, dağıtılmasını ve "ileride kullanılmak üzere saklanmasını" yasaklar, Veri Dağıtım Sözleşmesi de gün sonu VİOP verisinin dağıtımını lisanslı ve ücretli bir ürün olarak tanımlar (VİOP İşlem Tarafı Gün Sonu, 2026'da aylık 5.200 TL), ve sitenin `robots.txt` dosyası bu sunucuya 403 döndürdüğü için robot kuralları okunamamıştır. Bu yüzden veri yalnızca kişisel araştırma kapsamında, kaynağı adıyla ve bağlantısıyla gösterilerek kullanılır, veri paketine (`finsent seed`) girmez ve toplu dışa aktarılmaz; uygulama geniş kitleye açılacak ya da satılacaksa veri, Borsa İstanbul'un yetkilendirdiği bir veri dağıtıcısından lisansla alınmalıdır ve Borsa İstanbul'dan bir itiraz gelirse iş durdurulur.

## Kripto

| Veri | Kaynak | Nasıl alınıyor | Sıklık | Yerel depo |
|---|---|---|---|---|
| Hangi çiftler var (listeden çıkanlar dahil) | Binance, herkese açık piyasa verisi API'si: `/api/v3/exchangeInfo` | Anahtar gerekmez | Her çalışmada | `data/market/world.db` |
| Günlük mumlar, çiftin ilk gününden beri (fiyat, işlem tutarı, işlem sayısı, alıcının fiyatı kabul ettiği tutar) | Binance: `/api/v3/klines` | Saniyede ~8 istek (yayımlanan sınırın altıda biri) | Her gün 03:20 (UTC günü 03:00'te biter) | `data/market/world.db` |
| Uygulamadaki 150 çiftin son fiyatı | Binance: `/api/v3/ticker/24hr?type=MINI` | `finsent live-prices`: tek istek. Değişim **son 24 saatin** değişimidir (günlük çubuklardaki UTC günü değil); en yüksek, en düşük ve tutar da 24 saatliktir | 15 dakikada bir, her gün | MySQL `market_live` |
| Tek çiftin anlık fiyatı; 15 dk, 1 saat, 4 saat mumları | Binance: `/api/v3/ticker/24hr`, `/api/v3/klines` | Uygulama ister, 30–300 sn önbellekte tutar | İstek üzerine | – |

USDT çiftleri alınır. Dışarıda bırakılanlar: sabit coinler ve itibari paralar, başka bir varlığa endeksli tokenlar (WBTC, PAXG), kaldıraçlı tokenlar (BTCUP / BTCDOWN) ve Binance'in Haziran 2026'dan beri listelediği hisse ve fon tokenları (NVDAB, SPYB gibi 118 token). Ad listesi eskidiği için son iki tür veriden bulunur: kapanışı on günün dokuzunda 1 doların %3 yakınında duran çift sabit sayılır.

## ABD hisseleri

| Veri | Kaynak | Nasıl alınıyor | Sıklık | Yerel depo |
|---|---|---|---|---|
| S&P 500'ün bugünkü üyeleri (kod, şirket, sektör, endekse giriş tarihi) | Wikipedia, "List of S&P 500 companies" (MediaWiki API) | Tek istek | Her çalışmada | `data/market/world.db` |
| Günlük fiyat (bölünmeye göre düzeltilmiş), hacim, temettü ve bölünme tarihleri, 2000'den beri | Yahoo Finance grafik ucu | Hisse başına bir istek, 0,35 sn arayla; bölünme olursa hissenin bütün geçmişi yeniden alınır | Her gün 03:20 (önceki New York seansı) | `data/market/world.db` |
| Bütün üyelerin ve endeksin son fiyatı (gecikmeli) | Yahoo Finance `v8/finance/spark` | `finsent live-prices`: istek başına 20 sembol (26 istek, yaklaşık 9 sn); New York kapalıyken istek atılmaz | New York seansında 15 dakikada bir | MySQL `market_live` |
| Tek hissenin anlık fiyatı ve seans içi mumları | Yahoo Finance grafik ucu | Uygulama ister, önbellekte tutar | İstek üzerine | – |
| Mali tablolar (10-Q / 10-K'nın XBRL verisi, 2009'dan beri) | SEC EDGAR: `company_tickers.json` (kod → CIK) ve `data.sec.gov/api/xbrl/companyfacts/CIK….json` | Şirket başına tek istek, 1 sn arayla; resmî ve ücretsiz. Kavram adları şirkete göre değiştiği için her kalem için sırayla birkaç aday kavram denenir | Her akşam 22:20, yeni raporu beklenen en çok 40 şirket | `financials.db` |

Sınır: evren, endeksin **bugünkü** üyeleridir. Endeksten çıkmış, batmış ya da satın alınmış şirketler yoktur; geçmişe dönük ABD sonuçları bu yüzden olduğundan iyi görünür.

## Ne ücretli, ne değil

Ücretli tek dış hizmet xAI (Grok) API'sidir: bildirim skorları, X araması, günün özeti, asistan (kendi web ve X aramasıyla; X araması istek başına son 30 günle sınırlıdır) ve strateji üretimi onu kullanır. Günlük harcamanın ölçülen rakamları [sunucu.md](sunucu.md) "Maliyet" bölümündedir. Diğer bütün kaynaklar ücretsiz ve girişsizdir. Hiçbirinin verisi, satılacak bir ürünün içinde yeniden dağıtılmak üzere lisanslanmış değildir.
