# Kripto ve ABD hisseleri: veri, uygulama ve ilk tarama

> Not, 2026-11-30. Kod: `pipeline/finsent/world.py` (veri), `backend/src/Markets.php` ve `WorldController.php` (uygulama), `scripts/world_scan.py` (tarama). Kaynaklar: [veri_kaynaklari.md](veri_kaynaklari.md).
> Geçmiş veriyle yapılmış sınamalardır. Yatırım tavsiyesi değildir.
> Güncelleme, 2026-12-06: gecikmeli canlı fiyat katmanı, arama, kıymetli madenler sayfası ve hep açık sunucunun komutları eklendi (§2, §6). Tarama sonuçları (§3) değişmedi.

## Kısa cevap

Soru şuydu: Borsa İstanbul'da bulunan örüntüler zayıf ve dağınık; aynı analizler kriptoda ya da ABD borsasında daha net bir şey gösterir mi?

1. **Kriptoda, BIST'tekinin aynısı ve daha güçlüsü var; ABD'de bir şey yok.** Aynı on dört ölçü, aynı sınama, üç piyasa. BIST ile kripto aynı yerde aynı şeyi söylüyor: oynak, "piyango" gibi, zirvesinden uzak varlıklar sonraki ay geride kalıyor. İlişki kriptoda BIST'tekinin iki katı (oynaklıkta −0,16'ya karşı −0,08) ve sekiz yılın sekizinde aynı yönde. ABD'nin büyük hisselerinde bu ölçülerin hiçbiri güvenilir bir şey göstermiyor.
2. **Sıralama modeli kriptoda da çalışıyor.** BIST model sepetinin arkasındaki model, yalnızca kriptonun kendi geçmişiyle eğitilince coinleri altı yılın altısında doğru yönde sıralıyor (ilişki 0,16; t = 7,1; BIST'te 0,10; t = 7,2). İki piyasada da modelin asıl bildiği şey kazananı değil **kaybedeni**: en kötü beşte bir 20 günde ortalamanın %2,9 (kripto) ve %1,4 (BIST) gerisinde kalıyor, en iyi beşte birin önde oluşu ise eşiği geçmiyor.
3. **Ama bu, kriptoda "al ve kazan"a dönüşmüyor.** Modelin en iyi 10 coininden kurulan sepet, 50 coinlik evrenin yılda %37 önünde (t = 3,3); çünkü o evren 2021'den beri yılda %19 kaybetti. Sepetin kendisi yılda +%11 getirdi ve zirvesinden %86 düştü. Aynı dönemde yalnızca Bitcoin'i tutmak yılda +%13 getirdi. Sepet Bitcoin'i açık farkla yalnızca 2021'de geçti.
4. **Piyasa filtresi umut verici görünüyor, ama tek bir yıla dayanıyor.** Sonuçlar görüldükten sonra eklenen ek sınamada aynı sepet, dört trend kuralının izin verdiği kadar piyasada tutulunca yılda +%43'e çıkıyor (en derin düşüş −%66). Bu sayının neredeyse tamamı 2021'den geliyor: 2021 çıkarılınca kalan beş yılın toplamı +%4; Bitcoin'i tutmak aynı beş yılda +%30. **Bir bulgu sayılmamalı.**
5. **ABD sonuçları veriden ötürü güvenilmez.** Evren, endeksin bugünkü üyeleri. Eşiği geçen tek şey "küçük ve az işlem gören daha iyi getirdi"; bu, tam da bugünkü üyelere bakmanın üreteceği sonuç (geçmişte küçük olup bugün endekste olanlar, büyümüş olanlardır).
6. **Sonuç.** Kolay bir açık yok. Elde olan, iki piyasada da tutarlı bir "kötüyü ayıklama" bilgisi. Bundan para kazanmanın dürüst yolu geriye bakıp parametre aramak değil, kuralı bugünden sabitleyip **sanal portföyle ileriye doğru izlemek**; altyapısı bu değişiklikle hazır.

## 1. Veri

`finsent world-update` iki piyasanın günlük mumlarını yerel bir depoya alır (`data/market/world.db`, 434 MB) ve uygulamanın veritabanına yükler.

| | Kripto | ABD |
|---|---|---|
| Kaynak | Binance, herkese açık piyasa verisi API'si (anahtarsız) | Wikipedia (üye listesi) + Yahoo Finance grafik ucu |
| Evren | Bütün USDT çiftleri, listeden çıkanlar dahil | S&P 500'ün bugünkü 503 üyesi + endeks |
| Geçmiş | 17 Ağustos 2017'den beri | 3 Ocak 2000'den beri |
| Depoda | 709 çiftin geçmişi, 819.586 gün. Çiftlerin 396'sı işlem gören coin, 194'ü listeden çıkmış; 4 sabit coin ve 118 hisse tokenı ayrıca işaretli | 504 sembol, 2.973.039 gün |
| Mumda ne var | Fiyat, işlem tutarı, işlem sayısı, alıcının fiyatı kabul ettiği tutar | Bölünmeye göre düzeltilmiş fiyat, hacim, temettü |
| İlk indirme | Yaklaşık 4 dakika | 504 istek, yaklaşık 3 dakika |
| Uygulamada | En çok işlem gören 150 çift | Bütün üyeler, 2015'ten beri |

Veriyle ilgili üç karar, hepsi veriden görülerek verildi:

- **Kriptoda bölünme olur.** Bir token 1'e 100 ya da 1'e 1000 değiştirildiğinde fiyat bir günde %99 düşmüş görünür (SUN, QUICK, BNX), tersinde yüz kat artmış (DREP, COCOS). Verideki bu tür on olayın onu da birkaç günlük işlem arasından sonra geliyor; gerçek çöküş (LUNA, Mayıs 2022) ise her gün işlem görerek oluyor. Kural: işlem arasından sonraki ilk mumun hareketi getiri sayılmaz (`world.returns`).
- **Sabit coinler ve hisse tokenları ad listesiyle ayıklanamıyor.** İlk koşuda listede olmayan iki sabit coin (RLUSD, "U") 2026 boyunca en büyük 50 çift arasındaydı; Binance ayrıca Haziran 2026'dan beri hisse ve fon izleyen tokenlar listeliyor (118 tane: NVDAB, SPYB…). İkisi de veriden bulunuyor (`world.classify_crypto`): kapanışı on günün dokuzunda 1 doların %3 yakınında duran çift sabittir; Haziran 2026'dan sonra listelenen ve adı "B" ile biten çift hisse tokenıdır (bu ikincisi bir sezgisel kural; borsanın listesi tokenın ne olduğunu söylemiyor). Düzeltme sonuçları az oynattı (modelde ilişki 0,160 → 0,162).
- **ABD'de temettü ve bölünme.** Getiri, temettü dahil hesaplanır. Yahoo şirket bölünmelerini (spin-off) o günün "temettüsü" olarak verir; fiyatla dağıtımın toplamı önceki kapanışı tutmuyorsa (26 yılda bir avuç gün) o günün getirisi sıfır sayılır. Hisse bölününce Yahoo bütün geçmişi yeniden ölçekler; güncelleme bunu görünce o hissenin geçmişini baştan alır.

## 2. Uygulamada ne değişti

Kenar çubuğunun başında bir piyasa seçimi var: **BIST · Kripto · ABD**.

- **BIST** seçiliyken her şey eskisi gibi.
- **Kripto / ABD** seçiliyken yalnızca fiyatla çalışan sayfalar görünür: piyasa sayfası (kıyas varlığı, yükselen/düşen sayısı, ortalamalarının üstündekilerin payı, en çok hareket edenler, sıralanabilir tam liste), varlık kartı (mum grafiği, çizim araçları, kıyasla karşılaştırma), çift grafiği, strateji laboratuvarı, sanal portföy ve tarama. KAP, takas, aracı kurum dağılımı, fonlar ve model sepeti yalnızca Borsa İstanbul'da var.
- **Fiyatlar dolar.** Grafikte ₺ / $ düğmesi çalışır (o günün kuruyla). Bir doların altındaki fiyatlar dört anlamlı basamakla gösterilir.
- **Anlık fiyat:** kriptoda Binance'in o anki fiyatı, ABD'de Yahoo'nun fiyatı. 15 dk / 1 saat / 4 saat mumları da var.
- **Gecikmeli canlı fiyat katmanı (2026-12-06).** Üç piyasanın sayfası (kıyas varlığı, yükselen / düşen sayısı, en çok hareket edenler, tam liste) ve açılış sayfasındaki kutucuklar, günlük kapanışın üstüne hep açık sunucunun 15 dakikada bir yazdığı son fiyatı koyar (`GET /api/live`, tablo `market_live`). Sayfa açıkken 180 saniyede bir yenilenir. Kurallar:
  - Canlı satır günlük değerin yerine yalnızca **çubuğu son günlük kapanıştan sonraki bir güne aitse** geçer (kriptoda aynı gün de sayılır). Seans kapalıysa son kapanış gösterilir.
  - Seans açıkken etiket "Gün içi · 15 dk gecikmeli", kapandıktan sonra "Son fiyat · seans kapalı"; üst çubuktaki tarih "Fiyatlar: 7 Ara 14:45 · 15 dk gecikmeli" biçimini alır. 45 dakikadan eski bir fiyat "seans kapalı" sayılır.
  - **Kriptoda "gün" sütunu son 24 saatin değişimidir**, günlük çubuklardaki UTC günü değil; tablo bunu yazar.
  - BIST ve ABD canlı satırlarında hacim yoktur: gün içi "en çok hareket edenler" son tam seansın hacmiyle süzülür (en az 50 mn TL), "en çok işlem görenler" günlük listede kalır.
  - 1 hafta … 5 yıl değişimleri, günün çubuğu gelene kadar günlük rakamın canlı fiyata oranlanmasıyla gösterilir (yaklaşık).
  - Hisse sayfası `/api/quote`'tan geçici bir günlük mum çizer ("gün içi · kesinleşmedi").
- **Arama kutusu** üç piyasanın sembollerini, şirket adlarını, enstrümanları ve sayfaları birlikte arar; Türkçe harfleri katlar ("gumus" = "gümüş"), takma adları bilir (altın, gold, dolar, usd, kur, euro, endeks, btc…). Başka piyasanın sonucu piyasa etiketiyle çıkar.
- **Kıymetli madenler sayfası** (`#/madenler`): altın, gümüş, platin, paladyum (gram TL ve ons dolar), dolar ve euro; ayrıntı README "Gold, FX and the index" bölümünde.
- **Strateji laboratuvarı** her piyasa için ayrı taslak tutar; kriptoda bir coinin milyonda birine kadar kesirli alım yapar.
- **Sanal portföy** bir piyasaya aittir: BIST (sanal TL, BIST 100'e karşı), kripto (sanal dolar, Bitcoin'e karşı, kesirli) ya da ABD (sanal dolar, S&P 500'e karşı). Bir portföy başka piyasanın varlığını alamaz. TL portföyü dolar fiyatlı serileri de (ons madenler, S&P 500 endeksi) alamaz; gram karşılıkları alınabilir (`PaperController::wrongCurrency`). **Hiçbir emir bu uygulamanın dışına çıkmaz.**
- **Tarama** sayfası (`#/tarama`) aşağıdaki sonuçları üç piyasa için yan yana gösterir.

Teknik olarak iki piyasa BIST'le aynı fiyat tablosunda durur (`market_daily`, `source` = `crypto` / `us`); BIST'e özgü bütün sorgular (piyasa genişliği, tarayıcılar, model, asistan) yalnızca BIST satırlarını görür (`Markets::BIST_ROWS`).

## 3. Tarama: aynı ölçüler, aynı sınama

`scripts/world_scan.py`. Ölçüler, beklenen yönler, evrenler, maliyetler ve eşik **ilk koşudan önce** commit edildi (`37ec881`).

- **Ölçüler:** yazından alınmış on dört fiyat ve hacim ölçüsü; yalnızca kripto mumlarının taşıdığı üç ölçü; yalnızca ABD verisinin taşıdığı bir ölçü. Hepsi raporlanır.
- **Sınama:** t gününün kapanışında bilinen ölçü, **t+1 kapanışından** sonraki 5 ve 20 günün getirisiyle karşılaştırılır (evren ortalamasına göre). Günler birbirinin üstüne binmez.
- **Evren, her gün o günün bilgisiyle:** BIST en çok işlem gören 200 hisse; ABD bir yıllık geçmişi olan bütün üyeler; kripto yarım yıllık geçmişi olan en çok işlem gören 50 çift.
- **Maliyet, tek yön:** BIST binde 1,5; ABD binde 0,5; kripto binde 1,5.
- **Eşik:** |t| ≥ 3. Piyasa başına elli kadar sınama var; |t| 2 düzeyinde birkaçı şansla çıkar.

### 3.1 Hangi ölçü hangi piyasada getiriyle ilişkili? (sonraki 20 gün)

Sıra korelasyonu; artı: ölçüsü yüksek olan daha iyi getirdi. Koyu: eşiği geçen.

| Ölçü | Yazındaki beklenti | BIST | t | ABD | t | Kripto | t |
|---|---|---|---|---|---|---|---|
| Son 5 günün getirisi | düşük olan iyi | +0,000 | 0,0 | −0,004 | −0,5 | +0,040 | 1,9 |
| Son 20 günün getirisi | düşük olan iyi | +0,018 | 1,9 | −0,013 | −1,4 | +0,012 | 0,6 |
| Son 60 günün getirisi | yüksek olan iyi | +0,018 | 1,7 | −0,004 | −0,4 | −0,023 | −1,2 |
| Momentum (250 → 20 gün) | yüksek olan iyi | +0,017 | 1,5 | +0,003 | 0,2 | +0,015 | 0,6 |
| Oynaklık (20 gün) | düşük olan iyi | **−0,076** | **−7,3** | +0,025 | 1,9 | **−0,155** | **−6,7** |
| En büyük günlük artış (20 gün) | düşük olan iyi | **−0,062** | **−7,2** | +0,014 | 1,3 | **−0,124** | **−6,2** |
| Piyasadan bağımsız oynaklık (60 gün) | düşük olan iyi | **−0,094** | **−7,4** | +0,026 | 2,2 | **−0,167** | **−7,9** |
| Beta (60 gün) | düşük olan iyi | +0,023 | 2,2 | +0,014 | 0,9 | −0,056 | −2,4 |
| Çarpıklık (60 gün) | düşük olan iyi | **−0,024** | **−3,2** | −0,003 | −0,5 | **−0,070** | **−4,1** |
| Likidite azlığı | yüksek olan iyi | −0,028 | −2,3 | **+0,037** | **5,4** | **−0,099** | **−5,0** |
| İşlem hacmi | düşük olan iyi | +0,008 | 0,7 | **−0,030** | **−5,1** | **+0,081** | **4,5** |
| Hacim sıçraması | ön beklenti yok | +0,007 | 0,9 | −0,006 | −1,3 | +0,018 | 1,1 |
| Zirveye yakınlık | yüksek olan iyi | **+0,077** | **5,8** | −0,023 | −1,8 | **+0,098** | **4,3** |
| 200 günlük ortalamaya uzaklık | yüksek olan iyi | +0,029 | 2,5 | −0,008 | −0,7 | −0,009 | −0,4 |
| Alıcı baskısı, 20 gün (yalnızca kripto) | ön beklenti yok | – | – | – | – | +0,037 | 2,3 |
| Alıcı baskısı, 5 gün (yalnızca kripto) | ön beklenti yok | – | – | – | – | +0,024 | 1,7 |
| İşlem büyüklüğü (yalnızca kripto) | ön beklenti yok | – | – | – | – | −0,040 | −2,9 |
| Temettü verimi (yalnızca ABD) | yüksek olan iyi | – | – | −0,019 | −1,8 | – | – |

Dönemler: BIST 2012 – 2026 (3.741 gün, günde 200 hisse); ABD 2005 – 2026 (günde ortanca 457 hisse); kripto Eylül 2019 – 2026 (2.647 gün, günde 50 coin).

Okuma:

- **BIST ve kripto aynı örüntüyü gösteriyor.** Oynaklık, piyango etkisi, çarpıklık ve zirveye yakınlık iki piyasada da aynı yönde ve eşiğin çok üstünde; BIST'te on beş yılın on beşinde, kriptoda sekiz yılın sekizinde. Kriptoda ilişki iki kat büyük.
- **Kriptoda büyük ve çok işlem gören coin daha iyi getiriyor** (yazının hisseler için beklediğinin tersi): küçük ve az işlem gören coinler geride kalıyor.
- **Momentum ve geri dönüş üç piyasada da eşiği geçmiyor.**
- **ABD'de eşiği geçen iki ölçü birbirinin aynısı** ("küçük olan iyi") ve hayatta kalma yanlılığının imzası. Evrende 2005'te küçük olan şirketler, bugün endekste oldukları için oradalar.
- **Kriptoya özgü ölçüler** (alıcı baskısı, işlem büyüklüğü) ilginç ama eşiğin altında.

### 3.2 Alınıp satılabilir mi?

Bir ilişkinin eşiği geçmesi, ondan para kazanılabildiği anlamına gelmez. Yazının iyi dediği beşte birden kurulan, yalnızca alım yapan, 20 günde bir yenilenen sepetin, aynı evrenin tamamını eşit ağırlıkla tutmaya göre maliyet sonrası yıllık farkı:

| Sepet | BIST | t | Önde olduğu yıl | Kripto | t | Önde olduğu yıl |
|---|---|---|---|---|---|---|
| En düşük oynaklık | −%1,5 | −0,7 | 7/15 | +%25,2 | 2,1 | 6/8 |
| En düşük bağımsız oynaklık | −%0,3 | −0,1 | 7/15 | +%24,2 | 2,0 | 6/8 |
| Zirvesine en yakın | +%6,9 | 2,8 | 13/15 | +%23,9 | 2,1 | 5/8 |
| Son 5 günün kaybedenleri | **−%12,6** | **−6,5** | 0/15 | **−%25,1** | **−4,7** | 1/8 |
| Son 20 günün kaybedenleri | **−%15,8** | **−6,7** | 0/15 | **−%22,2** | **−3,2** | 1/8 |
| En yüksek hacim sıçraması | **−%7,7** | **−6,0** | 0/15 | −%5,5 | −0,9 | 3/8 |
| İşlem büyüklüğü en çok artan (kripto) | – | – | – | **−%21,6** | **−3,0** | 0/8 |

- **Eşiği geçen sepetlerin hepsi kaybettiren sepetler.** "Düşeni al" iki piyasada da güvenilir biçimde kaybettiriyor: BIST'te on beş yılın on beşinde.
- **Kazandıran taraf eşiğin altında.** Kriptoda düşük oynaklıklı coinler evrenin yılda %25 önünde, ama t = 2,1; birkaç coin sonucu tek başına belirleyebiliyor. BIST'te düşük oynaklık, sıralamada çok güçlü olmasına karşın sepet olarak hiçbir şey kazandırmıyor: bilgi alt uçta, kötüyü ayıklamakta.
- **Evrenin kendisi:** BIST'in 200 hissesi eşit ağırlıkla yılda +%27 (TL), ABD +%16, kriptonun 50 coini yılda −%3.

ABD sepetleri tabloya alınmadı: eşiği geçen ikisi (+%8,5 ve +%5,6; 22 yılın 22'sinde ve 21'inde önde) yukarıda anlatılan yanlılığın ürünü.

### 3.3 Sıralama modeli, her piyasada kendi geçmişiyle

BIST model sepetinin arkasındaki model (aynı özellikler, aynı ayarlar, 20 günlük hedef) her piyasada yalnızca o piyasanın geçmişiyle eğitildi; her yıl, o yıldan önceki veriyle sınandı.

| | BIST | ABD | Kripto |
|---|---|---|---|
| Sınama dönemi | 2017 – 2026 | 2010 – 2026 | 2021 – 2026 |
| İlişki | **+0,098** | +0,018 | **+0,162** |
| t | **7,2** | 1,4 | **7,1** |
| Aynı yönlü yıl | 10/10 | 10/17 | 6/6 |
| En iyi − en kötü beşte bir (20 gün) | +%1,98 (t 2,9) | +%0,68 (t 2,5) | **+%4,00 (t 3,6)** |
| En kötü beşte bir, ortalamaya göre | −%1,38 | −%0,19 | −%2,93 |
| En iyi beşte bir, ortalamaya göre | +%0,60 (t 1,8) | +%0,49 (t 3,1) | +%1,07 (t 1,6) |
| Sepet | en iyi 20 | en iyi 50 | en iyi 10 |
| Sepet, yılda | +%47,2 (TL) | +%26,3 | +%10,7 |
| Evren, yılda | +%36,1 | +%17,9 | −%19,4 |
| Fark | +%8,2 (t 2,1) | +%7,1 (t 2,4) | **+%37,4 (t 3,3)** |
| Önde olduğu yıl | 9/10 | 15/17 | 5/6 |
| Sepetin en derin düşüşü | −%61 | −%45 | −%86 |

- BIST satırı, uygulamadaki model sepetiyle aynı model ama sadeleştirilmiş bir tarifle (eğitim 2012'den, dört başlangıç günü); üretimdeki sepetin kendi kanıtı model sayfasındadır.
- **Kriptoda model her yıl doğru yönde sıralıyor**, ama kazancı evrene göre. Eşit ağırlıklı coin evreni bu dönemde zirvesinden %95 düştü; ondan yılda %37 iyi olmak, yılda +%11 ve zirveden −%86 demek.
- **Bitcoin'e karşı yıl yıl** (sepet / Bitcoin): 2021 +%376 / +%60; 2022 −%75 / −%64; 2023 +%85 / +%156; 2024 +%127 / +%121; 2025 −%44 / −%6; 2026 −%34 / −%32. Sepet Bitcoin'i açık farkla yalnızca 2021'de geçti.
- **ABD'de model bir şey bulamıyor** (t = 1,4); sepetin evreni geçmesi büyük ölçüde aynı yanlılık.

### 3.4 Piyasa filtresi

Dört standart tek parametreli trend kuralı (EMA 20, ROC 60, Donchian 50, RSI 14) kıyas varlığına uygulandı: kuralların kaçı "al" diyorsa paranın o kadarı piyasada. Karar kapanışta, uygulama ertesi kapanışta; dolar cinsinden, nakit faizsiz.

| | BIST 100 (dolar) | S&P 500 | Bitcoin |
|---|---|---|---|
| Dönem | 2012 – 2026 | 2005 – 2026 | Eylül 2019 – 2026 |
| Filtreyle, yılda | −%0,1 | +%3,5 | +%33,8 |
| Elde tutarak, yılda | −%1,6 | +%8,6 | +%28,5 |
| Filtreyle en derin düşüş | −%48 | −%30 | −%61 |
| Elde tutarak en derin düşüş | −%77 | −%57 | −%77 |
| Piyasada geçen süre | %49 | %68 | %53 |

Filtre her piyasada düşüşü azaltıyor; getiriyi ABD'de düşürüyor, Bitcoin'de biraz artırıyor. Tek bir varlığın tek bir geçmişi olduğu için bu bir kanıt değil, bir gözlemdir. Bitcoin'de yıl yıl (filtre / elde tutma): 2020 +%201 / +%302; 2021 +%105 / +%60; 2022 −%50 / −%64; 2023 +%69 / +%156; 2024 +%71 / +%121; 2025 −%1 / −%6; 2026 −%2 / −%32.

### 3.5 Ek sınama: model sepeti, piyasa filtresinin arkasında

**Bu sınama ilk sonuçlar görüldükten sonra eklendi** (`53efadf`) ve öyle okunmalı. İlk koşu, modelin coinleri tutarlı sıraladığını ama sepetin %86 düştüğünü gösterince ayarlanacak hiçbir şeyi olmayan tek bir soru soruldu: aynı sepet, yalnızca 3.4'teki kuralların izin verdiği kadar piyasadayken.

| Ne tutuluyor? | BIST 2017 – 2026 | Düşüş | ABD 2010 – 2026 | Düşüş | Kripto 2021 – 2026 | Düşüş |
|---|---|---|---|---|---|---|
| Model sepeti, piyasa filtresiyle | +%39,1 | −%26 | +%14,3 | −%34 | +%43,3 | −%66 |
| Model sepeti, hep piyasada | +%47,2 | −%61 | +%26,3 | −%45 | +%10,7 | −%86 |
| Evrenin tamamı, eşit ağırlık | +%36,1 | −%51 | +%17,9 | −%38 | −%19,4 | −%95 |
| Kıyas varlığını elde tutmak | +%30,7 | −%32 | +%11,7 | −%34 | +%13,1 | −%77 |

- **Kriptodaki +%43 tek bir yılın işi.** Yıl yıl: 2021 +%708; 2022 −%51; 2023 +%66; 2024 +%80; 2025 −%27; 2026 −%2. 2021 çıkarılınca kalan beş yılın toplamı: filtreli sepet +%4, filtresiz sepet −%62, Bitcoin'i tutmak +%30. Yani son beş yılda filtreli sepet yerinde saydı ve Bitcoin'in gerisinde kaldı.
- **BIST'te filtre düşüşü yarıdan fazla azaltıyor** (−%61'den −%26'ya) ve getiriden sekiz puan götürüyor. Burada nakit faizsiz sayıldı; TL'de boşta duran para faiz getirdiği için filtre gerçekte bu tablodakinden iyi görünür. 2026'da (sonbahar düşüşü) filtreli sepet +%29, filtresiz −%35.
- **ABD'de filtre zarar.**

## 4. Sınırlar

1. **ABD evreni bugünkü üyelerdir.** Batan, satın alınan ve endeksten çıkan şirketler yok. ABD'deki her düzey olduğundan iyi görünür; bu veriyle ABD için sağlam bir şey söylenemez. Düzeltmek için endeksin geçmiş üyeleri ve onların fiyatları (lisanslı bir kaynak) gerekir.
2. **Kripto geçmişi kısa ve tek bir büyük döngü içeriyor** (2021 zirvesi ve sonrası). Altı sınama yılı, bağımsız altı gözlem değildir.
3. **Kripto evreni küçük** (50 coin); 10 coinlik bir sepette birkaç coin sonucu belirler.
4. **Listeden çıkan çiftin son mumu son fiyatı sayılır.** Elinde tutan gerçekte daha fazlasını kaybetti; kripto sepetleri bu yüzden bir miktar iyi görünür.
5. **Maliyet varsayımdır.** Binde 1,5, likit çiftlerde gerçekçidir; evrenin alt ucundaki coinlerde alış-satış farkı daha geniş olabilir.
6. **Hisse tokenlarını ayıran kural sezgiseldir** (ad "B" ile bitiyor, Haziran 2026'dan sonra listelenmiş). Bu tarihten sonra listelenen ve adı "B" ile biten gerçek bir coin yanlışlıkla dışarıda kalır.
7. **Ek sınama (3.5) sonradan eklendi** ve tek bir geçmişe dayanıyor.

## 5. Emir iletimi ve otomatik işlem: nerede duruyoruz

Bugün uygulamada **hiçbir gerçek emir iletilmiyor** ve bu değişiklik de iletmiyor. Var olan şey:

- **Sanal portföy:** üç piyasada, canlı ya da gecikmeli gerçek fiyatla, sanal parayla.
- **Strateji laboratuvarı:** kural Türkçe anlatılır, Grok koda döker, geçmişte sınanır.
- **Stratejiyi takip et:** kayıtlı bir strateji bir sanal portföye bağlanır; veri akışı her akşam o günün sinyallerini üretir ve sanal emirleri kendisi verir. Strateji kodu ağ erişimi olmayan ayrı bir kapta çalışır.

Yani "önce sanal parayla, gerçek ve güncel veriyle" adımı kripto ve ABD için de çalışıyor. Bir kuralı gerçek paraya bağlamadan önce yapılması gerekenler:

1. **Kuralı bugünden sabitleyip ileriye doğru izlemek.** Geriye dönük sınama burada tükendi; kriptodaki sonuçlar tek bir döngüye dayanıyor. En az birkaç ay sanal portföy kaydı, herhangi bir geriye dönük tablodan daha değerli.
2. **Sanal işlemi borsanın kendi deneme ortamına taşımak.** Binance'in resmî bir deneme ağı var (Spot Test Network): sanal bakiye, gerçek API. Hesabı ve API anahtarını kullanıcı kendisi açar (GitHub hesabıyla giriş); anahtar `.env`'de durur. Uygulamanın emir katmanı o zaman gerçek borsa kurallarıyla (adım büyüklüğü, en küçük emir, kısmi gerçekleşme) sınanmış olur.
3. **Risk sınırları kodda, kullanıcının elinde.** İşlem başına ve toplamda en çok risk, günlük zarar sınırı, tek tuşla durdurma. Bunlar olmadan otomatik emir açılmamalı.
4. **Hukuk ve vergi.** Türkiye'de kripto varlık hizmet sağlayıcıları SPK düzenlemesi altında; hangi platformun API ile işlem yapmaya uygun olduğu ve vergi yükümlülüğü kullanıcının kendi araştırması ve kararıdır.

Bu belge bir yatırım tavsiyesi değildir; yazan da lisanslı bir danışman değildir.

## 6. Komutlar

```bash
finsent world-update                          # iki piyasa: yeni günler, sonra uygulamanın tabloları
finsent world-update --market crypto --full   # bir piyasanın bütün geçmişini yeniden al
finsent world-load --full                     # yerel depodan uygulamanın tablolarını yeniden yaz
finsent world-status                          # yerel depoda ne var

python scripts/world_scan.py --save           # taramayı yeniden koştur ve Tarama sayfasına yaz
python scripts/world_scan.py --markets crypto --no-model

# hep açık sunucu (docs/sunucu.md): MYSQL_* ile gösterilen veritabanına doğrudan, yalnızca ekleyerek
finsent live-prices --market bist|us|crypto|instrument|all [--dry-run]   # gecikmeli son fiyatlar -> market_live
finsent daily-prices --market bist|instrument|crypto|us|all [--no-mark]  # bitmiş günlük çubuklar
python -m finsent.instruments --full          # enstrümanların bütün geçmişini yeniden yaz
```

Masaüstünde veri akışı (`finsent_ingest`, hafta içi 19:30) iki piyasayı kendiliğinden günceller (`world_markets` görevi). Hep açık sunucuda aynı işi zamanlayıcı yapar: `daily-world` her gün 03:20'de kripto ve ABD'nin önceki gününü, `live-crypto` / `live-us` 15 dakikada bir son fiyatları yazar. Sunucu yalnızca ekler (`world.load_serving_db(prune=False)`): ilk 150'den çıkan bir kripto çifti satırlarını korur ve güncellenmeye devam eder, yani oradaki kripto kümesi 150'nin biraz üstüne çıkabilir (6 Aralık'ta geliştirme veritabanında 152).

`finsent seed` fiyat tablosunu baştan yazar; ardından `finsent world-load --full` iki piyasayı yerel depodan geri yükler. `seed` ve `reset-disclosures`, hizmet veritabanı bu makinede değilse (TLS, `FINSENT_TARGET=cloud` ya da `MYSQL_*` = `FINSENT_CLOUD_DB_*`) çalışmayı reddeder; `--allow-remote` bu korumayı bilerek kaldırır.

## 7. Sıradaki işler

- **Kripto için kural sabitleyip sanal portföyle izlemek:** modelin en iyi 10 coini, Bitcoin trend filtresiyle; her akşam puanla, 20 günde bir yenile, sanal emirleri kendisi versin. BIST model sepetinin üretim hattının (`alpha.run`, `basket_follow`) kriptoya uyarlanması gerekir.
- **"Kötüyü ayıkla" bilgisini kullanmanın başka yolu:** en kötü beşte biri açığa satmak vadeli işlem gerektirir (fonlama maliyeti, tasfiye riski); ayrı bir sınama konusu.
- **Vadeli işlem verisi:** fonlama oranı ve açık pozisyon (Binance'in herkese açık arşivi); kriptoda en çok belgelenmiş etkilerden biri fonlama getirisidir.
- **ABD için sağlam evren:** endeksin geçmiş üyeleri olmadan ABD tarafında araştırma yapılmamalı.
- ~~BIST fiyat güncellemesini dürüst User-Agent yoluna çekmek~~: 6 Aralık 2026'da yapıldı (`market_refresh.py`, `instruments.py`); `yfinance` kullanan üç yer kaldı ([veri_kaynaklari.md](veri_kaynaklari.md)).
