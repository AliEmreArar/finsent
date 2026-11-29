# Tek parametreli kurallardan sepet: algotrader yaklaşımı işe yarıyor mu?

> Araştırma notu, 2026-11-28. Betik: `scripts/trend_ensemble_lab.py`. Kurallar: `pipeline/finsent/alpha.py` (`TREND_RULES`).
> Geçmiş veriyle yapılmış bir sınamadır. Yatırım tavsiyesi değildir.

## Fikir

Bireysel algotraderların anlattığı yöntem şu:

1. Her biri **tek parametreli** birkaç basit kural seç. Örnek: "fiyat EMA 20'nin üzerindeyse alımda ol, altındaysa nakitte".
2. Bunlardan 4–5 tanesini **aynı anda** çalıştır.
3. Sermayeyi kurallar arasında **eşit böl**. Dört kuraldan üçü alımdaysa paranın %75'i yatırımda, %25'i nakitte.

Gerekçesi makul: tek parametreli kuralın geçmişe aşırı uydurulacak yeri azdır; birkaç kuralı birleştirince "yanlış parametreyi seçmiş olma" riski dağılır.

Sınanan kurallar (hepsi "alımda ya da nakitte", açığa satış yok):

| Kural | Alımda olma koşulu | Parametre |
|---|---|---|
| EMA n | fiyat, n günlük üstel ortalamanın üzerinde | n |
| SMA n | fiyat, n günlük basit ortalamanın üzerinde | n |
| ROC n | fiyat, n gün önceki fiyatın üzerinde | n |
| Donchian n | son n günün en yüksek kapanışı aşıldıysa alım; en düşük kapanışın altına inildiyse çıkış; arada değişmez | n |
| RSI n | RSI(n) 50'nin üzerinde | n |

## Nasıl sınandı

- Sinyal t günü kapanışında oluşur, işlem **t+1 kapanışında** yapılır.
- Her pozisyon değişikliğinde işlem tutarının %0,15'i maliyet düşülür (%0,30 ile de tekrarlandı).
- **Kıyas yalnızca al-tut değil.** Zamanın yarısında nakitte duran her kural düşüşü azaltır; bu beceri değildir. Asıl soru şu: kural, *aynı ortalama oranda her zaman yatırımda kalmaktan* ("hep %55 hisse, %45 nakit") daha iyi mi? Aşağıda buna **zamanlama katkısı** deniyor.
- Nakit iki türlü gösterilir: hiç getirmiyor, ve yılın politika faizine yakın getiriyor (yaklaşık rakamlar, betikte `CASH_RATE`). Türkiye'de nakitte beklemek son yıllarda yılda %40–50 getirdi; bu, "nakitte bekleyen" her stratejinin lehine büyük bir fark.
- Hiçbir parametre ayarlanmadı: bilinen standart değerler ve yanında bir parametre ızgarası.
- Dönem: 2011–2026.

## Sonuçlar

### 1. BIST 100 endeksinde: zamanlama becerisi yok

24 kural/parametre çiftinden **11'i** sabit karışımı geçti, **13'ü** geçemedi. Ortanca zamanlama katkısı yılda **−%0,5**. Hiçbiri istatistiksel olarak anlamlı değil (en iyisi EMA 20: +%3,1, t = 1,0).

| | Yatırımda | Yıllık (nakit faiziyle) | Yıllık (nakit getirisiz) | En büyük düşüş | Zamanlama katkısı (t) |
|---|---|---|---|---|---|
| Al-tut | %100 | +%19,4 | +%19,4 | −%34 | |
| Sabit karışım (%59 endeks) | %59 | +%19,2 | | −%20 | 0 |
| EMA 20, tek başına | %59 | +%22,8 | +%15,2 | −%29 | +%3,1 (1,0) |
| 4 hız: EMA 20/50/100/200 | %64 | +%20,3 | +%14,1 | −%26 | +%0,9 (0,3) |
| 4 farklı kural: EMA 20, ROC 60, Donchian 50, RSI 14 | %59 | +%20,0 | +%12,8 | −%24 | +%0,7 (0,3) |
| 5 kural (+ SMA 200) | %61 | +%19,7 | +%12,9 | −%24 | +%0,4 (0,2) |

Dikkat çeken iki şey:
- Kuralların düşüşü (−%24 … −%29), hiçbir şey yapmadan %59 endeks tutmanın düşüşünden (−%20) **daha kötü**. Endekste kural, riski sabit karışım kadar bile azaltmadı.
- Maliyet %0,30 olunca 24 çiftten yalnızca 1'i pozitif kalıyor (ortanca −%2,7).

### 2. Tek tek hisselerde: orta düzeyde, maliyete duyarlı bir katkı var

En çok işlem gören 100 hissenin her biri kendi kuralıyla yönetildi, hisseler eşit ağırlıklı.

- 24 kural/parametre çiftinin **24'ü** sabit karışımı geçti. Ortanca zamanlama katkısı yılda **+%3,9**; 9'u t > 2.
- En iyiler orta hızlı kurallar: Donchian 20 (+%7,4, t 3,1), SMA 50 (+%6,3), ROC 20 (+%6,2), SMA 20 ve RSI 14 (+%5,7), EMA 20 (+%5,4). Yavaş kurallar (100–250 gün) zayıf: +%1,3 … +%4,3.

| | Yatırımda | Yıllık (nakit faiziyle) | Yıllık (nakit getirisiz) | En büyük düşüş | Zamanlama katkısı (t) | Yılda işlem |
|---|---|---|---|---|---|---|
| Al-tut (100 hisse, eşit ağırlık) | %100 | +%17,1 | +%17,1 | **−%59** | | |
| Sabit karışım (%56 hisse) | %56 | +%17,8 | | −%36 | 0 | |
| EMA 20, tek başına | %53 | +%24,1 | +%15,1 | −%18 | +%5,4 (2,3) | 30 |
| 4 hız: EMA 20/50/100/200 | %58 | +%23,1 | +%15,1 | −%22 | +%4,5 (2,1) | 18 |
| 4 farklı kural | %56 | +%23,3 | +%14,9 | **−%19** | **+%4,6 (2,2)** | 18 |
| 5 kural | %57 | +%22,9 | +%14,9 | −%21 | +%4,3 (2,2) | 16 |

Okuması:
- **Asıl kazanç risk tarafında:** düşüş −%59'dan −%19'a iniyor; sabit karışımın −%36'sından da belirgin biçimde iyi.
- **Getiri farkının çoğu nakit faizinden geliyor:** nakit hiç getirmeseydi kurallar al-tut'un gerisinde kalırdı (+%14,9'a karşı +%17,1). Hisse bazında bakınca da öyle: nakit hesaba katılmadan kurallar 141 hissenin yalnızca üçte birinde al-tut'u geçti.
- **Maliyete duyarlı:** kurallar hisse başına yılda 16–30 kez işlem yapıyor. Maliyet %0,30 olunca dört kurallı sepetin katkısı +%4,6'dan **+%1,8'e (t 0,9)** düşüyor; EMA 20'ninki +%0,7'ye.

### 3. Birkaç kuralı birleştirmek ne kazandırıyor?

Getiri kazandırmıyor: sepetin sonucu, içindeki kuralların ortalamasına yakın. Kazandırdığı şey **öngörülebilirlik**. Hisselerde tek kurallar +%1,3 ile +%7,4 arasında dağılırken, dört kurallı sepetler hep +%4,3 … +%4,6 bandında kaldı. Hangi parametrenin iyi çıkacağını önceden bilemeyeceğiniz için bu gerçek bir fayda: "en iyi parametreyi seçme" kumarını oynamamış oluyorsunuz. Algotraderların sezgisi bu kısımda doğru.

### 4. Model sepetine piyasa filtresi olarak

Model sepetinin ([model_sepeti.md](model_sepeti.md)) en zayıf yanı piyasayla birlikte %51 düşmesiydi. Aynı kurallar BIST 100'e uygulanıp "kaç kural alımdaysa sepetin o kadarı yatırımda" denirse (2017–2026):

| | Yatırımda | Yıllık (nakit faiziyle) | Yıllık (nakit getirisiz) | En büyük düşüş | Zamanlama katkısı (t) |
|---|---|---|---|---|---|
| Sepet, her zaman yatırımda | %100 | +%53,4 | +%53,4 | **−%51** | |
| Sabit karışım (%65 sepet) | %65 | +%43,1 | | −%35 | 0 |
| Sepet + EMA 20 filtresi | %62 | +%52,7 | +%40,5 | −%29 | +%7,3 (1,4) |
| Sepet + 4 farklı kural | %65 | +%51,4 | +%40,0 | **−%24** | +%5,9 (1,2) |

Düşüş yarıya iniyor. Nakit politika faizi kadar getirdiğinde yıllık getiri neredeyse aynı kalıyor; nakit getirmezse yılda 13 puan daha az. Zamanlama katkısı istatistiksel olarak anlamlı değil (t ≈ 1,2; 10 yıl). Dürüst özeti: **bu bir getiri artırıcı değil, risk azaltıcı.** Uygulamada Model sepeti sayfasında bilgi olarak gösteriliyor, otomatik uygulanmıyor.

## Sonuç

1. Yöntemin "birkaç basit kuralı birleştir, parayı böl" kısmı sağlam bir mühendislik sezgisi: parametre şansına bağımlılığı azaltıyor.
2. Ama birleştirmek beceri üretmiyor. Beceri varsa kuralların kendisinden gelir: **endekste yok, tek tek hisselerde orta düzeyde var.**
3. Hisselerdeki katkı düşük maliyete bağlı (işlem başına ≤ %0,15) ve getirinin önemli kısmı nakitte beklerken kazanılan faizden geliyor. Faiz düşerse bu avantaj küçülür.
4. En güvenilir faydası düşüşü azaltması. "Para kazandıran sistem" olarak değil, "riski yarıya indiren sistem" olarak görmek daha doğru.
5. Sınanmayanlar: VİOP'ta açığa satış tarafı, gün içi sinyaller, tavan/taban kilidinin çıkışı geciktirmesi (sonucu biraz kötüleştirir), ve borsadan çıkmış hisseler (veride yok; al-tut'u olduğundan iyi gösterir, yani kurallar lehine değil aleyhine bir yanlılık).

Kendi kurallarınızı denemek için Strateji Laboratuvarı (`#/strateji`) aynı kuralları tek tek hisselerde, nakit faizi ayarıyla sınayabiliyor.
