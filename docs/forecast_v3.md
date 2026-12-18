# Hisse tahmini v3: hisseler arası sıralama (2026-12-16)

Kod: `pipeline/finsent/forecast3.py` (üretim), `scripts/forecast3_lab.py` + `pipeline/finsent/f3lab.py` (deney
düzeneği), `pipeline/finsent/factors/` (özellik blokları). Sonuç dosyaları:
`~/finsent-data/models/research/forecast3/<koşu>/` (`summary.md`, `results.json`).

## Neden v2 kaldırıldı

2026-12-15 kartlarında 630 hissenin 615'i 1 günde, 626'sı 20 günde "▼ Düşüş" diyordu. 20 günlük yükseliş olasılığı her
hissede aynıydı (0,4037). Aynı kartta "en güçlü %10" ile "▼ Düşüş %41" yan yanaydı. Sebepler:

- Mutlak yön modeli aslında bir piyasa zamanlama modeliydi: puan farkının %50–80'i her hisse için ortaktı.
  Piyasanın yönü öngörülemiyor (Welch & Goyal); 20 günlük AUC 0,506'ydı.
- İzotonik kalibrasyon düşüş yılına (son 365 gün) uydurulmuştu. 20 günlük kalibrasyon 0,40–0,78 arası ham puanları tek
  bir değere eşliyordu.
- Ok bir modelden (`p_abs`), sıra başka bir modelden (`p_beat`) geliyordu.

Sıralama bilgisi ise vardı: ham puanların 2026 sıra korelasyonu (IC) yaklaşık 0,09'du.

## Ne gösteriyor

v3'te yön oku yok. Her ufuk (1 hafta = 5, 1 ay = 20 işlem günü) için gösterilenler:

- **Sıra:** hissenin bugünkü yüzdeliği.
- **Dilimin geçmişi:** örneklem dışı yıllarda o ondalık dilimdeki hisselerin ne sıklıkla BIST 100'ü geçtiği ve günün
  ortalamasına göre ortalama fazla getirisi. Karşılaştırma için tüm hisselerin oranı da var.
- **Güvenilirlik:** son 3 yılın örneklem dışı IC'si ve t değeri. Sinyal net değilse sayı gösterilmez. Modelin tüm
  hisselerdeki değeri olduğu için sayfada kartın altında bir kez, nötr bir cümleyle yazılıyor (hisse başına yeşil
  "iyi" etiketi yok); 4–7. dilimde ya da dilim tüm hisselerden 2 puandan az ayrışıyorsa "belirgin ayrışma yok" deniyor.
- **Etkenler:** 20 günlük modelin ridge katsayıları × (yüzdelik − ½). Aynı şeyi ölçen özellikler (`GROUPS`: 3–12 aylık
  momentum ve 52 haftalık zirveye yakınlık, kısa vadeli getiri ile RSI ve Bollinger yeri, oynaklık, ucuzluk) toplanıp tek etken olarak adlandırılıyor: ridge eş doğrusal girdilerde
  bir etkiyi büyük bir artı ve büyük bir eksi ağırlığa bölüyor ("12 aylık momentum" yukarı, "son 1 yılın getirisi"
  aşağı). Etkenler yalnız 1 aylık sırayı açıklar: açıklama metni 1 haftalık sıraya etken yazmıyor, sayfa da 1 aylık
  ufuk gösterilmiyorsa etkenleri göstermiyor.

## Deney protokolü

- **Etiket:** t+1 kapanışından h gün sonraki getirinin günlük gauss sırası (en likit 300 hisse arasında).
- **Model:** HistGradientBoosting (3 tohum), ridge (yüzdelikler) ve ikisinin günlük sıra ortalaması (blend).
- **Yıllık ileri yürüyüş:** Y yılının modeli, etiketi yıldan önce biten satırlarla eğitilir; ambargo h+5 gün. Model
  yıl boyunca değişmez.
- **Ölçüm:** günlük Spearman IC (Newey-West t), ondalık dilim tablosu, en iyi 20 hisselik sepet (%0,15 maliyet).

## Sonuçlar

**Yalnız fiyat, 2017–2026, 20 gün, U300:**

| Model | IC | Sepet fazlası (yıllık) |
|---|---|---|
| hgb | 0,108 | +%16,2 (t 4,8) |
| blend | 0,113 | – |
| Üretimdeki alpha modeli | 0,110 (U200) | +%12,4 |

**Blok karşılaştırması, 2023–2026, aynı satırlar, U300 IC:**

| Blok seti | 5 gün hgb | 20 gün hgb | 20 gün blend |
|---|---|---|---|
| fiyat | 0,100 | 0,109 | 0,114 |
| + ek fiyat (`price_extra`) | **0,104** | 0,110 | **0,115** |
| + bilanço (`fundamentals`) | 0,100 | 0,104 | 0,110 |
| + takas/KAP (`ownership`) | 0,099 | 0,104 | 0,112 |

**Karar:** üretimde fiyat + ek fiyat blokları; 5 günde hgb, 20 günde blend.

Bilanço ve sahiplik bloklarının verisi 2021–22'de başlıyor. Ağaçlar bu kısa geçmişten kazanç çıkaramadı. Tek başına
bazı bilanço özellikleri anlamlı:

- Kâr/piyasa değeri (ep) 20 günlük IC 0,073.
- Takas yabancı payı ve brüt kârlılık 2025 permütasyon öneminde üst sıralarda.

Ama modele eklemek toplam IC'yi artırmadı. Blok kodu testli olarak depoda duruyor. Veri biriktikçe (2028 sonrası)
yeniden denenmeli. `fundamentals.py` KAP "Finansal Rapor" saatine göre tarihleniyor; denetimde IAS 29 geçişindeki geç
dosyalamalar düzeltildi.

**Üretim modülünün kendi kanıtı** (`forecast3.evidence`, 2017–2026, her yıl kendi modeliyle):

| Ufuk | IC | t | Son 3 yıl IC | t |
|---|---|---|---|---|
| 5 gün | 0,095 | 22 | 0,099 | 9,8 |
| 20 gün | 0,114 | 12 | 0,111 | 4,8 |

Endeksi geçme oranı en üst ondalıkta %51, en alt ondalıkta %38–39, tüm hisselerde %45.

## Sınırlar

- Fiyat geçmişinde borsadan çıkmış hisse yok (hayatta kalma yanlılığı); rakamlar biraz şişkin olabilir.
- t değerleri örtüşen getiriler yüzünden iyimser; 5'in üstü "çok anlamlı" diye okunmalı.
- Ondalık dilim sonuçları ortalama: tek tek hisselerde model sık yanılır. Açığa satış yasakları yüzünden alt dilim
  "kaçın" uyarısıdır, satış sinyali değildir.
- Blok ve model seçimi 2023–2026 sonuçlarına bakılarak yapıldı; son 3 yılın IC'si bu yüzden binde birkaç iyimser olabilir
  (adaylar arası fark ~0,005, güvenilirlik eşiklerini değiştirmez).
- Model yılda bir eğitilir (yılın ilk gecesi, birkaç dakika). Kanıt haftalık işte yenilenir.
