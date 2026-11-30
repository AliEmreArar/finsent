# Veri kaynakları

FinSent'teki her verinin nereden, nasıl ve hangi kuralla geldiği. Tablo 30 Kasım 2026 durumunu gösterir.

## Kurallar (her kaynak için aynı)

- **Dürüst User-Agent.** İstekler kendini `finsent/1.0 (personal research project)` olarak tanıtır; tarayıcı taklidi yapılmaz.
- **Giriş yok, engel aşma yok.** Yalnızca oturum açmadan erişilen veriler kullanılır. Bot kontrolü, CAPTCHA ya da lisans duvarı çıkarsa o kaynak o iş için kullanılmaz.
- **Aralıklı istek.** Her kaynağa, yayımladığı sınırların çok altında ve aralıklı gidilir. "Yavaşla" yanıtı (HTTP 418 / 429) ya da lisans isteği (`needLicence`) çalışmayı durdurur; yeniden denenmez, başka yoldan istenmez.
- **Yerelde kalan veri.** Takas ve aracı kurum dağılımı lisanslı piyasa verisidir: yerel depoda durur, herkese açık veri paketine (`finsent seed`) girmez. Kripto ve ABD fiyatları da pakete girmez; `finsent world-update` kaynağından yeniden alır.

## Borsa İstanbul

| Veri | Kaynak | Nasıl alınıyor | Sıklık | Yerel depo |
|---|---|---|---|---|
| Günlük fiyat geçmişi, 1996 – 21 Kasım 2025 (586 hisse; kapanış, en yüksek, en düşük, hacim, piyasa değeri, göstergeler) | Projenin başlangıçtaki hazır veritabanı (`bist_model_ready.db`) | Salt okunur açılır, hiç değiştirilmez | Sabit | `data/market/bist_model_ready.db` |
| Günlük fiyat, 24 Kasım 2025 sonrası; BIST 100; dolar kuru | Yahoo Finance (`yfinance` kütüphanesi) | `finsent.market_refresh` | Her işlem günü 19:30 | `data/market/bist_updates.db` |
| Anlık fiyat ve seans içi mumlar (15 dk gecikmeli) | Yahoo Finance grafik ucu | Uygulama ister, 60 sn önbellekte tutar | İstek üzerine | – |
| KAP bildirimleri (liste ve metin) | www.kap.org.tr, sitenin kendi arayüzünün kullandığı herkese açık uçlar | Günde bir liste isteği; metinler 3–3,5 sn arayla | Her işlem günü | S3 ham alan + MySQL |
| Bildirimlerin duygu skoru | xAI Grok (ücretli API, yapılandırılmış çıktı) ya da Türkçe sözlük | Bildirim metni üzerinden | Her işlem günü | MySQL |
| X'te konuşulanlar, günün özeti | Grok'un X ve web araması | En hareketli hisseler için | Her işlem günü | MySQL |
| Takas (hangi kurumda kaç lot duruyor) | myfinans.net'in arkasındaki herkese açık WebSocket (`wss://myapi.agency`) | `takasanaliz,SEMBOL,TARİH`; 0,5 sn aralık, en çok 2 bağlantı | Her işlem günü; ay sonları 2021'den beri | `data/market/takas.db` |
| Aracı kurum dağılımı (kim aldı, kim sattı) | Aynı WebSocket | `akdk,KURUM,TARİH` ve `akdh,HİSSE,TARİH`; yalnızca bitmiş seanslar | Her işlem günü (28 Ağustos 2026'dan beri); aylık toplamlar 2021'den beri | `data/market/akd.db` |
| Fonların portföyleri | KAP'taki aylık "Portföy Dağılım Raporu" bildirimleri (PDF) | Rapor indirilir, tablo okunur (gerekirse OCR) | Aylık | `data/market/funds.db` |
| Fon getirileri, tür, risk değeri | TEFAS'ın herkese açık getiri sayfası | Tek istek; TEFAS'ın robotlara kapattığı `/api/` yolu kullanılmaz | Her işlem günü | `data/market/funds.db` |
| Altın, gümüş, dolar, euro, BIST 100 (grafik ve altın modeli) | Yahoo Finance | `finsent.instruments` | Her işlem günü | MySQL |

Bilinen sorunlar:

- **Yahoo hacmi 130 hisse-günde yanlış** (çok yüksek lotlu hisselerde hacim 0 ya da tam 2³⁰ lot eksik; en çok SASA). Aracı kurum dağılımıyla karşılaştırılarak bulundu; henüz onarılmadı ([araci_kurum_dagilimi.md](araci_kurum_dagilimi.md)).
- **BIST fiyat güncellemesi "dürüst User-Agent" kuralına uymuyor.** Güncelleme `yfinance` kütüphanesiyle yapılıyor ve kurulu sürüm (1.8.0) Yahoo'ya kendini Chrome tarayıcısı gibi tanıtarak gidiyor (`impersonate="chrome"`). Bu, kütüphanenin kendi davranışı; proje kodunda böyle bir ayar yok, ama sonuç kurala aykırı. Etkilenen yerler: BIST günlük güncellemesi, altın / döviz / endeks serileri, altın modelinin makro verileri ve seans içi mumların toplanması. Kripto ve ABD için yazılan yeni kod Yahoo'ya doğrudan ve kendi adıyla gider (`finsent.world`); BIST tarafının da aynı yola çekilmesi açık bir iştir.
- **Yahoo'nun grafik ucu resmî bir API değildir** ve `robots.txt` dosyası tarayıcı robotlarına kapalıdır. Kişisel araştırma için kullanılıyor; satılacak bir ürün lisanslı bir fiyat kaynağı ister.

## Kripto

| Veri | Kaynak | Nasıl alınıyor | Sıklık | Yerel depo |
|---|---|---|---|---|
| Hangi çiftler var (listeden çıkanlar dahil) | Binance, herkese açık piyasa verisi API'si: `/api/v3/exchangeInfo` | Anahtar gerekmez | Her çalışmada | `data/market/world.db` |
| Günlük mumlar, çiftin ilk gününden beri (fiyat, işlem tutarı, işlem sayısı, alıcının fiyatı kabul ettiği tutar) | Binance: `/api/v3/klines` | Saniyede ~8 istek (yayımlanan sınırın altıda biri) | Her işlem günü akışında | `data/market/world.db` |
| Anlık fiyat; 15 dk, 1 saat, 4 saat mumları | Binance: `/api/v3/ticker/24hr`, `/api/v3/klines` | Uygulama ister, 30–300 sn önbellekte tutar | İstek üzerine | – |

USDT çiftleri alınır. Dışarıda bırakılanlar: sabit coinler ve itibari paralar, başka bir varlığa endeksli tokenlar (WBTC, PAXG), kaldıraçlı tokenlar (BTCUP / BTCDOWN) ve Binance'in Haziran 2026'dan beri listelediği hisse ve fon tokenları (NVDAB, SPYB gibi 118 token). Ad listesi eskidiği için son iki tür veriden bulunur: kapanışı on günün dokuzunda 1 doların %3 yakınında duran çift sabit sayılır.

## ABD hisseleri

| Veri | Kaynak | Nasıl alınıyor | Sıklık | Yerel depo |
|---|---|---|---|---|
| S&P 500'ün bugünkü üyeleri (kod, şirket, sektör, endekse giriş tarihi) | Wikipedia, "List of S&P 500 companies" (MediaWiki API) | Tek istek | Her çalışmada | `data/market/world.db` |
| Günlük fiyat (bölünmeye göre düzeltilmiş), hacim, temettü ve bölünme tarihleri, 2000'den beri | Yahoo Finance grafik ucu | Hisse başına bir istek, 0,35 sn arayla; bölünme olursa hissenin bütün geçmişi yeniden alınır | Her işlem günü akışında | `data/market/world.db` |
| Anlık fiyat ve seans içi mumlar | Yahoo Finance grafik ucu | Uygulama ister, önbellekte tutar | İstek üzerine | – |

Sınır: evren, endeksin **bugünkü** üyeleridir. Endeksten çıkmış, batmış ya da satın alınmış şirketler yoktur; geçmişe dönük ABD sonuçları bu yüzden olduğundan iyi görünür.

## Ne ücretli, ne değil

Ücretli tek dış hizmet xAI (Grok) API'sidir: bildirim skorları, X araması, günün özeti, asistan ve strateji üretimi onu kullanır. Diğer bütün kaynaklar ücretsiz ve girişsizdir. Hiçbirinin verisi, satılacak bir ürünün içinde yeniden dağıtılmak üzere lisanslanmış değildir.
