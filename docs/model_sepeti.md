# Model sepeti: Borsa İstanbul'da işlem yapılabilir bir avantaj var mı?

> Araştırma notu, 2026-11-28. Kod: `pipeline/finsent/alpha.py`. Deneyler: `scripts/edge_lab.py`, `scripts/edge_robust.py`, `scripts/edge_profile.py`.
> Burada yazan her şey geçmiş veriyle yapılmış bir sınamadır. Yatırım tavsiyesi değildir.

## Kısa cevap

Evet, ama sınırlı ve koşullu.

- En çok işlem gören 200 hisse içinde, her 20 işlem gününde bir modelin en yüksek puan verdiği 20 hisseyi eşit ağırlıkla tutan sepet, 2017–2026 arasında aynı 200 hisseyi eşit ağırlıkla tutmaktan **yılda %12,6 daha fazla** kazandırdı (işlem başına %0,15 maliyet düşülmüş; t = 3,8; 10 yılın 10'unda önde).
- Maliyet iki katına (%0,30) çıkınca fark %9,9'a iniyor (t = 3,0).
- Farkın büyüklüğü modele bağlı: başka model ayarlarıyla yılda **+%4 ile +%13** arasında çıktı (aşağıda §4). Bütün ayarlarda değişmeyen şey, en düşük puanlı hisselerin geride kalması.
- Sepet bir hisse portföyüdür: en kötü dönemde **%51** düştü; evrenin kendisi de %51 düştü. Piyasa riskinden korumaz.
- Avantaj en çok işlem gören 100 hissede belirgin biçimde küçülüyor (yılda +%3,5, t = 1,0: şanstan ayırt edilemez). Asıl katkı 100–200. sıradaki hisselerden geliyor.
- Dolar bazında 2017–2026: sepet yılda **+%17,0**, evren +%3,9, BIST 100 −%0,3. Lira getirilerinin çoğu enflasyon.

Modelin asıl becerisi kazananı bulmak değil, **kaybedeni ayıklamak**: en düşük puanlı beşte birlik dilim sonraki 20 işlem gününde evrenin ortalama %1,5 gerisinde kaldı; en yüksek puanlı dilim %1,0 önünde. Düşük puanlılar tipik olarak oynak, yakın zamanda tavan yapmış, zirvesinden uzak hisseler. Bireysel yatırımcının ağırlıkta olduğu bir piyasada "piyango" tipi hisselerin pahalı fiyatlanması, literatürde de bilinen bir etkidir; burada BIST'te ölçülmüş hâli var.

## Neden yeni bir test düzeni?

`forecast.py` (v2) hisse başına olasılık üretiyor ve sıralama gücü (IC ≈ 0,10) zaten biliniyordu. Bilinmeyen şey şuydu: bu sıralamayla **gerçek emirlerle** para kazanılabilir miydi? Dört kural bunu ölçmek için eklendi:

| Kural | Neden |
|---|---|
| **Bir gün gecikme.** Sinyal t günü kapanışından sonra bilinir; pozisyon t+1 kapanışında açılır, getiri oradan ölçülür. | t kapanışından ölçülen getirinin bir kısmı alış-satış fiyatı arasındaki sıçramadır; kimse işlem yapamaz. |
| **Likit evren.** Her gün, o güne kadarki 60 günlük medyan işlem hacmine göre en büyük 200 hisse. | Sığ hisselerde ekrandaki fiyat bir emri kaldırmaz. Seçim o günün bilgisiyle yapılır. |
| **Sermaye işlemi.** Günlük ±%25'i aşan hareket gerçek olamaz (fiyat limiti); bedelsiz/bölünme sayılır, getirisi sıfırlanır. | Geçmiş veri düzeltilmemiş. |
| **Emir gerçekleşmesi.** Tavanda kilitli kapanan hisse o kapanışta alınamaz, tabanda kilitli olan satılamaz. | BIST'te tavan/taban kilidi sık görülür. |

Değerlendirme ileri yürüyerek yapılır: her test yılının modeli yalnızca hedefi o yıl başlamadan önce tamamen bilinen satırlarla eğitilir (arada elde tutma süresi kadar boşluk). Ardından maliyetli bir portföy simülasyonu koşulur ve evrenin eşit ağırlıklı hâliyle karşılaştırılır. Sonuç tek bir başlangıç gününe bağlı kalmasın diye 20 farklı başlangıç gününün ortalaması alınır.

## Bulgular

### 1. Bir gün gecikince kısa vadeli "dönüş" kayboluyor

Tek tek etkenlerin sonraki getiriyle sıra korelasyonu (2011–2026, likit 200 hisse, çakışmayan dönemler):

| Etken | 5 gün IC (t) | 20 gün IC (t) | Aynı yönlü yıl |
|---|---|---|---|
| Son 1 gün getirisi (dönüş) | −0,007 (−1,8) | +0,010 (1,3) | 12/16 |
| Son 5 gün getirisi (dönüş) | −0,006 (−1,4) | +0,007 (0,9) | 10/16 |
| 20 günlük oynaklık | −0,059 (−13,1) | −0,076 (−7,7) | 16/16 |
| Piyasadan arındırılmış oynaklık (60 gün) | −0,072 (−13,8) | −0,094 (−7,9) | 16/16 |
| Son 20 günün en yüksek günlük getirisi | −0,049 (−12,7) | −0,061 (−7,3) | 16/16 |
| Son 20 günde tavan sayısı | −0,048 (−12,9) | −0,065 (−8,1) | 16/16 |
| 52 haftalık zirveye yakınlık | +0,055 (10,0) | +0,079 (6,3) | 15/16 |
| 6 aylık momentum | +0,015 (3,2) | +0,027 (2,6) | 12/16 |

Kısa vadeli dönüş, literatürde BIST için güçlü bulunan etkidir; bir gün beklenince ve likit hisselerle sınırlanınca sıfıra iniyor. Geriye kalan güçlü ve her yıl aynı yönde olan grup oynaklık / piyango etkileri.

Önemli bir ayrım: oynaklık etkenlerinde sıra korelasyonu güçlü, ama en düşük ve en yüksek dilimin **ortalama** getiri farkı küçük. Oynak hisselerin çoğu geride kalıyor, birkaçı çok büyük kazanıyor; ortalama birbirini götürüyor. Tek başına "sakin hisse al" kuralı bu yüzden evreni geçmiyor (aşağıda).

### 2. Beş günlük model maliyeti kaldırmıyor, yirmi günlük kaldırıyor

İleri yürüyen gradient boosting (63 özellik; hedef: sonraki getirinin o günkü evrendeki sırası), 2017–2026:

| Hedef | Örneklem dışı IC (t) | Beşte birlik dilimlerin evrene göre getirisi (dönem başına) |
|---|---|---|
| 5 gün, gecikmesiz | 0,110 (19,8) | −%0,83 … +%0,47 |
| 5 gün, 1 gün gecikmeli | 0,092 (15,8) | −%0,62 … +%0,26 |
| 20 gün, 1 gün gecikmeli | 0,110 (8,2) | −%1,49 … +%0,97 |

Gecikme IC'nin altıda birini götürüyor: bu kısım işlem yapılamayan mikro yapı etkisiydi.

| Sepet (20 hisse, eşit ağırlık) | Maliyet | Yıllık | Evren üstü | t | Yıllık el değiştirme | Önde yıl |
|---|---|---|---|---|---|---|
| 5 günde bir | 0 | %52,7 | +%12,1 | 2,5 | 53× | 8/10 |
| 5 günde bir | %0,15 | %41,0 | +%3,5 | 0,7 | 53× | 6/10 |
| 5 günde bir | %0,30 | %30,2 | −%4,4 | −1,0 | 53× | 5/10 |
| **20 günde bir** | 0 | %57,2 | +%15,4 | 4,6 | 16,5× | 10/10 |
| **20 günde bir** | **%0,15** | **%53,3** | **+%12,6** | **3,8** | 16,5× | **10/10** |
| **20 günde bir** | %0,30 | %49,6 | +%9,9 | 3,0 | 16,5× | 9/10 |

Evren (eşit ağırlık, 200 hisse) yılda %36,2, BIST 100 %30,8.

Yıl yıl (20 günde bir, %0,15 maliyet): sepet / evren / fark

| 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|---|---|
| +60 / +47 / **+9,2** | −17 / −18 / **+2,1** | +81 / +74 / **+4,2** | +181 / +125 / **+25,1** | +18 / +7 / **+10,0** | +256 / +210 / **+14,8** | +41 / +26 / **+11,6** | +53 / +24 / **+23,9** | +36 / +26 / **+8,2** | −20 / −32 / **+17,3** |

### 3. Sonucu kırma denemeleri

| Soru | Yapılan | Sonuç |
|---|---|---|
| Simülatör kendiliğinden fark üretiyor mu? | 20 rastgele sepet aynı simülatörden geçirildi | Ortalama **−%4,8** (−%6,1 … −%3,7). Rastgele seçim, el değiştirme maliyeti kadar geride kalıyor; yukarı yönlü yanlılık yok. |
| Düzeltilmemiş fiyatlar mı yanıltıyor? | Aynı işlemler Yahoo'nun bölünme ve temettü düzeltmeli fiyatlarıyla değerlendi (evrenin %98'i) | Fark **+%12,6** (t 3,8); %0,30 maliyetle +%9,9. Değişmedi. |
| Model, basit bir kuralın süslenmiş hâli mi? | Sakin hisse, zirveye yakın hisse ve ikisinin bileşimi aynı düzenle sınandı | Sakin: −%1,1. Zirveye yakın: +%7,6 (t 1,7). Bileşim: +%2,8. Modelin farkının yalnızca %23'ü bileşimle açıklanıyor; kalan +%11,6/yıl (t 3,8). |
| Sepet boyutuna bağlı mı? | 10 / 20 / 30 / 50 hisse | +%12,5 / +%12,6 / +%11,3 / +%9,2 (hepsi t ≥ 2,9) |
| Yenileme sıklığına bağlı mı? | 10 / 20 / 40 işlem günü | +%14,2 / +%12,6 / +%10,8 |
| Dönemlere eşit dağılıyor mu? | 2017–19 / 2020–22 / 2023–26 | +%5,2 (t 1,0) / +%16,5 (t 2,9) / +%15,6 (t 2,6). **İlk dönemde zayıf.** |
| En likit hisselerde de var mı? | Evren en çok işlem gören 100 hisseye daraltıldı | **+%3,5 (t 1,0), 10 yılın 4'ünde önde.** Zayıf. |
| Sepet sığ hisselere mi kayıyor? | Sepetteki hisselerin likidite sırası | Ortalama sıra 101 / 200; sepetin %48'i ilk 100'de. Sığlığa kayma yok. |

Likidite dilimine göre en yüksek puanlı beşte birin, kendi dilimine göre 20 günlük getirisi: 1–100. sıra +%0,61 (t 1,7), 101–200. sıra +%0,90 (t 2,7). En düşük puanlı dilim her iki grupta da −%1,5 civarında: **kaçınma tarafı likit hisselerde de çalışıyor**, alım tarafı daha zayıf.

### 4. Sonuç tek bir modele mi bağlı?

`scripts/edge_sensitivity.py`: aynı sınama, önceden yazılmış dokuz model ayarıyla (hepsi raporlanıyor).

| Model | IC (t) | Evren üstü, yıllık (t) | Önde yıl | En yüksek / en düşük dilim (20 gün) |
|---|---|---|---|---|
| Temel model | 0,110 (8,2) | +%12,6 (3,8) | 10/10 | +%0,97 / −%1,49 |
| Başka rastgele tohumlar (3 deneme) | 0,107–0,109 | +%11,6 … +%12,8 | 10/10 | +%0,80…+%0,95 / −%1,41…−%1,66 |
| Daha küçük model (7 yaprak) | 0,109 (8,0) | +%12,6 (3,8) | 10/10 | +%0,78 / −%1,43 |
| Çok daha büyük model (600 ağaç, 31 yaprak) | 0,106 (8,1) | **+%7,1 (1,8)** | 9/10 | +%0,85 / −%1,55 |
| Yalnızca kesitsel yüzdelikler (ham düzeyler yok) | 0,105 (7,9) | +%9,1 (2,7) | 7/10 | +%0,85 / −%1,35 |
| Oynaklık özellikleri olmadan | 0,099 (7,7) | +%11,7 (3,6) | 10/10 | +%1,03 / −%1,40 |
| Doğrusal model (yüzdelikler üzerinde ridge) | 0,098 (6,8) | **+%4,1 (1,1)** | 5/10 | +%0,34 / −%1,21 |

Üç sonuç:
- **Alt uç her modelde aynı.** En düşük puanlı beşte bir, doğrusal model dahil bütün ayarlarda evrenin %1,2–%1,7 gerisinde kaldı. Bu, çalışmanın en sağlam bulgusu.
- **Üst uç modele bağlı.** 20 hisselik sepetin evren üstü farkı +%4 ile +%13 arasında değişiyor. Doğrusal model kaybedeni buluyor ama kazananı bulamıyor; kazanan tarafı doğrusal olmayan etkileşimlerden geliyor, bu da onu daha kırılgan yapıyor.
- Manşet rakam (+%12,6) bu aralığın üst ucuna yakın. Gerçekçi beklenti için aralığın tamamına bakılmalı.

### 5. Sepet neye benziyor?

Puanın etkenlerle sıra korelasyonu (2017–2026): piyasadan arındırılmış oynaklık −0,52, 20 günlük oynaklık −0,42, son 20 günün en yüksek günü −0,37, tavan sayısı −0,33, zirveye yakınlık +0,33. Getiri ve momentum etkenleriyle korelasyon sıfıra yakın.

Ortalamada sepet evrenin daha sakin üçte birinden (oynaklık yüzdeliği 35) ve zirvesine daha yakın hisselerden (yüzdelik 66) oluşuyor; en düşük puanlı dilim tam tersi (78 ve 38). Bu bir ortalamadır: tek bir dönemin sepeti bundan sapabilir (Kasım 2026 sepeti, sert düşüş sonrası zirvesinden uzak hisselerden oluşuyor).

## Bilinen zayıflıklar

1. **Hayatta kalma yanlılığı.** Fiyat geçmişindeki 586 hisseden yalnızca 2'si borsadan çıkmış; çıkanların neredeyse hiçbiri veride yok. Batan hisseler tipik olarak oynak olduğu için bunun sepetten çok evreni şişirmesi beklenir (yani fark olduğundan küçük ölçülmüş olabilir), ama doğrulanamadı.
2. **Dönem.** Etki 2020 sonrasında güçlü: bu, bireysel yatırımcı sayısının patladığı dönem. Yatırımcı yapısı değişirse zayıflayabilir.
3. **Kapasite.** 150. sıradaki hissenin günlük işlem hacmi bugün ~76 mn ₺, 200. sıradakinin ~46 mn ₺. Birkaç milyon liralık bir portföy için sorun değil; büyüdükçe alım-satım farkı avantajı yer.
4. **Sıklık.** Her yenilemede sepetin yaklaşık üçte ikisi değişir (yılda 16,5× el değiştirme). Komisyon ve makas gerçek hayatta varsayılandan yüksekse fark küçülür.
5. **Piyasa riski.** Sepet endeksle birlikte düşer. "Pasif gelir" değil, evrenin üzerinde bir getiri **eğilimi**.
6. **Tek başlangıç günü.** Canlı izlemede tek bir başlangıç günü kullanılır; sınamadaki rakam 20 başlangıcın ortalamasıdır. Tek bir yol bundan iyi ya da kötü çıkabilir.
7. **Model seçimi.** İki ufuk (5 ve 20 gün) ve iki sepet tanımı denendi, hiperparametre ayarı yapılmadı. Yine de 20 günlük ufuk sonuç görüldükten sonra öne çıkarıldı; ve §4'teki gibi, farkın büyüklüğü model ayarına duyarlı.

Sepetin piyasa riskini azaltmak için basit trend kurallarının piyasa filtresi olarak denenmesi ayrı bir notta: [kural_sepeti.md](kural_sepeti.md).

Takas (saklama) verisinin sepete katkısı da ayrı bir notta: [takas_sinyalleri.md](takas_sinyalleri.md). Özeti: fonların takastaki payı fiyat modelinin yanında da bilgi taşıyor (t = 2,3–3,0), ama fon payı düşük hisseleri sepetten çıkarmak yılda yalnızca +%1,3 kazandırdı (t = 1,0); bu yüzden sepetin seçimine eklenmedi. Sepet tablosundaki "Fon payı" sütunu yalnızca bilgidir.

## Finansa özel temel model (Kronos)

2026 itibarıyla yayımlanan karşılaştırmalar, zaman serisi temel modellerinin (Chronos-2, TimesFM 2.5, TiRex, Moirai 2.0, Kronos) finansal **getiri** tahmininde basit kıyasları nadiren geçtiğini, iyi ayarlanmış ağaç modellerinin hâlâ önde olduğunu gösteriyor ([arXiv 2511.18578](https://arxiv.org/abs/2511.18578), [arXiv 2611.12141](https://arxiv.org/abs/2611.12141), [FinVerse](https://arxiv.org/abs/2608.03259)).

Mum verisiyle ön-eğitilmiş Kronos ([arXiv 2508.02739](https://arxiv.org/abs/2508.02739), MIT lisanslı) yine de bu veride sınandı (2026-11-28). Kod `data/research/kronos_src`, ağırlıklar `data/research/kronos_weights` (Kronos-small, 24,7 M parametre), test betiği `scripts/kronos_lab.py`.

**Düzen.** Model hiç eğitilmeden (sıfır atış) kullanıldı. Her 5 işlem gününde bir, o gün en çok işlem gören 200 hisseden 400 günlük geçmişi olanların her biri için sonraki 6 günün mumları üretildi (5 örneğin ortalaması); tahmin, ertesi günün kapanışından 5 gün sonrasına beklenen getiridir (bir gün gecikme, sepet sınamasıyla aynı kural). 2023-01 ile 2026-11 arası 194 sinyal günü, 35.775 tahmin; RTX 4060 Ti'de 63 dakika. Ağırlıklar Ağustos 2025'te yayımlandığı için yalnızca Eylül 2025 sonrası günler kesin olarak modelin eğitim verisinin dışındadır; öncesi ayrı gösteriliyor.

**Sonuç: Kronos bu veride hisseleri sıralayamıyor; işareti ters.**

| Aynı hisse-günlerde, sonraki 5 gün | Eylül 2025 sonrası (61 gün) | 2023-01 … 2025-08 (133 gün) |
|---|---|---|
| Kronos: ilişki (t) | −0,031 (−1,6) | −0,029 (−2,7) |
| Kronos: en yüksek − en düşük beşte bir (t) | −%0,18 (−0,3) | −%0,73 (−3,2) |
| Ağaç modeli (5 günlük skor): ilişki (t) | +0,098 (4,5) | +0,097 (7,3) |
| 20 günlük getiri (momentum): ilişki (t) | +0,050 (2,4) | +0,015 (1,3) |
| 20 günlük oynaklık: ilişki (t) | −0,103 (−4,8) | −0,064 (−5,3) |
| İkisi aynı regresyonda: ağaç modeli / Kronos | +%1,0 (1,3) / −%0,2 (−0,4) | +%1,0 (3,3) / −%0,9 (−3,7) |

- Temiz dönemde Kronos'un sıralama gücü sıfırdan ayırt edilemiyor ve nokta tahmini negatif; önceki dönemde anlamlı biçimde negatif. Aynı günlerde ağaç modelinin ilişkisi +0,10.
- **Nedeni görülebiliyor:** Kronos'un tahmini son 20 günün getirisiyle −0,35 ilişkili, yani düşenlerin toparlanacağını bekliyor. BIST'te bu dönemde tersi oldu: düşen düşmeye devam etti, hele art arda tabana kilitlenen hisselerde.
- **Sepete çevrilince** (Kronos'un en çok beğendiği 20 hisse, 5 günde bir, işlem başına %0,15): bütün dönemde yılda −%31,9; aynı hisselerin eşit ağırlıklı ortalaması +%3,9 (fark −%34, t = −3,9). Eylül 2025 sonrasında −%72'ye karşı −%34.
- Kronos'un işaretini ters çevirmek de işe yaramıyor: ağaç modelinin yanında temiz dönemde ek katkısı yok (t = −0,4).

**Sınırları.** Sınanan, ailenin en küçük modeli (Kronos-small) ve hiç ince ayar yapılmadı; daha büyük modeller ya da BIST verisiyle ince ayar farklı sonuç verebilir, sınanmadı. Açılış fiyatı geçmiş veride olmadığı için bir önceki kapanıştan (günün aralığına sıkıştırılarak) türetildi. Tek ufuk (5 gün), günlük mumlar.

Bu, 2026 literatürünün bulgusuyla aynı yönde: genel amaçlı bir zaman serisi temel modeli, bu piyasaya özgü basit etkenleri (oynaklık, momentum) bilen küçük bir ağaç modelini geçemiyor. Üretimdeki model değiştirilmedi.

Yeniden çalıştırmak için (tahminler saklanır; `--reuse` yalnızca karşılaştırmayı yeniden üretir):

```
HF_HUB_OFFLINE=1 python scripts/kronos_lab.py --kronos-src data/research/kronos_src --model data/research/kronos_weights/Kronos-small --tokenizer data/research/kronos_weights/Kronos-Tokenizer-base
python scripts/kronos_lab.py --model data/research/kronos_weights/Kronos-small --reuse
```

## Üretimde

- `finsent model-basket`: evreni puanlar, sepeti ve kanıtı yeniler (`research_results['model_basket']`, `model_scores`). Günlük DAG'da `model_basket` görevi.
- Yıllık modeller `data/models/alpha_basket_v1.joblib` içinde saklanır; geçmiş yılların modeli değişmez, içinde bulunulan yılın modeli yıl başlamadan önceki veriyle eğitilmiştir (sınamadaki kuralın aynısı).
- Sinyal günleri 2017-01-02'den itibaren her 20. işlem günüdür. Sepet sinyal günü akşamı seçilir, **ertesi işlem gününün kapanışında** geçerli olur.
- `finsent.basket_follow`: "model sepetini izle" seçili sanal portföyleri sinyalden sonraki ilk çalışmada eşit ağırlığa getirir (tavan kilidindeki alınmaz, taban kilidindeki satılmaz, aynı sinyal iki kez uygulanmaz). Gerçek emir gönderilmez.
- Arayüz: `#/model` (kanıt, sepet, uzak durulanlar), hisse sayfasında model sırası.

Asıl test bundan sonrası: sanal portföy, model hiçbir şekilde görmediği günlerde ne yapıyor? En az birkaç yenileme dönemi izlenmeden gerçek parayla denenmemeli.
