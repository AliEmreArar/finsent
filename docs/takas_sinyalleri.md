# Takas verisi getiriyi öngörüyor mu?

> Araştırma notu, 2026-11-28. Betikler: `scripts/takas_study.py` (önceden belirlenmiş 12 sinyal), `scripts/takas_overlay_lab.py` (öne çıkan tek sinyalin sağlaması). Veri: `pipeline/finsent/takas.py`.
> Geçmiş veriyle yapılmış bir sınamadır. Yatırım tavsiyesi değildir.

## Kısa cevap

1. **En çok izlenen sinyal işe yaramıyor.** Yabancı saklama payındaki aylık değişim, sonraki ayın getirisi hakkında hiçbir şey söylemiyor (ilişki 0,001; t = 0,1).
2. **Değişimler değil, düzeyler bilgi taşıyor.** Fonların (emeklilik + yatırım fonları) takastaki payı, altı yılın altısında da sonraki ayın getirisiyle aynı yönde ilişkili (ilişki 0,10; t = 7,2). Likidite, oynaklık ve momentum hesaba katılınca da kalıyor (t = 3,0).
3. **Ama bu bir "fonların tuttuğunu al" sinyali değil.** Bilgi alt uçta: fonların hiç tutmadığı ya da çok az tuttuğu hisseler geride kalıyor. Fon payı en yüksek 20 hisseden kurulan sepet ise evrenin gerisinde kaldı ve 2026 sonbaharında %82 düştü.
4. **Model sepetine eklenmedi.** Fon payı düşük hisseleri sepetten çıkarmak yılda +%1,3 kazandırdı (t = 1,0): yön doğru, ama istatistiksel olarak anlamlı değil.
5. **Asıl işe yarayan şey iki risk göstergesi:** emeklilik fonlarının tuttuğu hisseler sert düşüşlere belirgin biçimde daha dayanıklı; takasının %30'dan fazlası yatırım fonlarında olan hisseler ise en kırılgan grup.

## Veri ve yöntem

- **Veri:** 2021-01 ile 2026-11 arasında 71 ay sonu; her ay sonunda o tarihte en çok işlem gören 300 hisse (bugünün değil, o günün listesi). 21.119 hisse-ay, ayda ortanca 297 hisse.
- **Paylar** saklamadaki lotların yüzdesidir. "Yabancı": kaynağın yabancı diye etiketlediği saklama hesapları (Citibank, Deutsche Bank). "Fon": kaynağın tek satır olarak verdiği üç kalem: Emeklilik Fonları (XEM), Yatırım Fonları (XYA) ve Yatırım Ortaklıkları (XYO). Temmuz 2026 sonunda ortalama bir hissede takasın %11,8'i yatırım fonlarında, %3,2'si emeklilik fonlarındaydı.
- **Değişimler** ardışık ay sonlarındaki *pay* farkıdır; bedelsiz gibi herkesin lotunu aynı oranda artıran işlemler alım gibi görünmez. Saklamadaki toplam lot %3'ten fazla değiştiyse o ayın değişim sinyalleri boş bırakılır.
- **Getiri**, takas dosyasının yayımlanmasından *sonraki günün kapanışından* ölçülür (D gününün dosyası D+1 açılmadan önce bilinir; işlem D+1 kapanışında). Sonraki 20 işlem günü, o ayın hisse ortalamasına göre.
- **12 sinyal baştan belirlendi** ve hepsi raporlandı. 12 sinyal birden sınandığı için |t| < 3 olan sonuçlar şansla açıklanabilir.

## 1. On iki sinyal

"İlişki": sinyal ile sonraki 20 işlem gününün getirisi arasındaki sıra korelasyonunun ay ortalaması. "Üst − alt": sinyale göre en yüksek beşte birin getirisi eksi en düşük beşte birinki.

| Sinyal | İlişki | t | Aynı yönlü yıl | Üst − alt (20 gün) | t |
|---|---|---|---|---|---|
| Yabancı payı, 1 aylık değişim | +0,001 | 0,1 | 4/6 | +%0,3 | 0,7 |
| Yabancı payı, 3 aylık değişim | −0,018 | −1,9 | 4/6 | −%0,2 | −0,6 |
| **Yabancı payı, düzey** | **+0,090** | **5,3** | **6/6** | +%1,6 | 2,1 |
| Fon payı, 1 aylık değişim | +0,019 | 2,2 | 6/6 | +%0,6 | 1,3 |
| **Fon payı, düzey** | **+0,101** | **7,2** | **6/6** | **+%2,4** | **4,1** |
| Yabancı + fon, 1 aylık değişim | +0,013 | 1,2 | 5/6 | +%0,4 | 0,8 |
| İlk 5 kurum payı, 1 aylık değişim | +0,004 | 0,4 | 2/6 | +%0,2 | 0,4 |
| Yoğunlaşma (HHI), 1 aylık değişim | +0,007 | 0,9 | 4/6 | +%0,8 | 1,7 |
| Yoğunlaşma (HHI), düzey | +0,033 | 2,4 | 5/6 | −%0,1 | −0,2 |
| Artıran − azaltan kurum oranı | −0,017 | −1,5 | 3/6 | −%0,5 | −1,0 |
| Bank of America payı, 1 aylık değişim | −0,013 | −1,8 | 5/6 | −%0,6 | −0,8 |
| Midas payı, 1 aylık değişim | −0,015 | −1,3 | 3/5 | −%0,7 | −1,2 |

Okuması:
- "Yabancı aldı / sattı", "büyük kurumlar topluyor", "Bank of America giriyor" gibi **değişim** sinyallerinin hiçbiri |t| 3'e yaklaşmıyor. Tek istisna adayı fon payının aylık değişimi (t = 2,2; her yıl aynı yönde), ama o da şansla açıklanabilir sınırın altında.
- İki **düzey** değişkeni güçlü: fon payı ve yabancı payı. İkisi birbiriyle ilişkili (sıra korelasyonu 0,44).

Fiyat modeliyle birlikte (her ay, getiri = model skoru sırası + takas sinyali sırası): fon payı düzeyi **+%2,5 (t = 3,0)** ile anlamlı kalan tek sinyal; aynı regresyonda fiyat modeli +%2,1 (t = 1,7). Yabancı payı düzeyi +%1,2 (t = 1,5) ile kalmıyor.

## 2. Fon payı başka bir şeyin vekili mi?

Fon payı likiditeyle (+0,29), düşük oynaklıkla (−0,28) ve fiyat modelinin skoruyla (+0,28) ilişkili. Bunlar hesaba katılınca ne kalıyor? Her ay ayrı regresyon; katsayı, o değişkende en üst ile en alt sıra arasındaki 20 günlük getiri farkı:

| Regresyonda başka ne var | Fon payı katsayısı | t | 2021–2023 | 2024–2026 |
|---|---|---|---|---|
| Hiçbir şey | +%3,1 | 4,4 | +%3,0 (3,8) | +%3,2 (2,7) |
| Likidite | +%3,2 | 4,5 | +%3,0 (3,7) | +%3,5 (2,9) |
| Likidite, oynaklık, tavan yapma, momentum | **+%2,2** | **3,0** | +%1,6 (2,0) | +%2,8 (2,2) |
| Yukarıdakiler + yabancı payı | +%2,0 | 2,6 | +%1,2 (1,5) | +%2,8 (2,1) |
| Yukarıdakiler + fiyat modeli (en likit 200) | +%1,9 | 2,3 | +%1,6 (1,9) | +%2,2 (1,5) |

Likidite etkisi değil (likidite eklenince katsayı değişmiyor). Oynaklık bir kısmını açıklıyor, ama üçte ikisi kalıyor. Dönemin iki yarısında da pozitif.

Üç olağan şüpheli daha sınandı (piyasa değeri verisi 2025 sonuna kadar olduğu için ilk üç satır 58 ayı kapsıyor):

| Soru | Fon payı katsayısı | t |
|---|---|---|
| Şirket büyüklüğü mü? Piyasa değeri ve halka açıklık oranı eklenince | +%3,4 | 5,2 |
| Hepsi birden: piyasa değeri, halka açıklık, likidite, oynaklık, tavan, momentum | +%2,0 | 3,3 |
| Mekanik bir etki mi? Fon payı halka açık kısma oranlanınca | +%2,3 | 3,6 |
| Yeni halka arzlar mı? Yalnızca 500 işlem gününden eski hisseler | +%2,4 | 3,2 |
| Yalnızca 500 işlem gününden yeni hisseler (hisse-ayların %26'sı) | +%4,6 | 3,3 |

Fon payı piyasa değeriyle ilişkili (+0,46), halka açıklık oranıyla değil (−0,06); ikisi de etkiyi açıklamıyor. Yeni hisselerde daha güçlü, eskilerde de var.

Likidite dilimlerinin her birinde de var; en çok işlem gören üçte birde üst − alt farkı daha küçük ve anlamsız (+%1,5; t = 1,3), ama alt beşte birin geride kalması orada da görülüyor (−%1,2).

## 3. Sepete çevrilince

Projenin sepet benzetimcisiyle (sinyal kapanışta, işlem ertesi kapanışta, işlem başına %0,15 maliyet, tavan/taban kilidi, 20 başlangıç gününün ortalaması), en çok işlem gören 200 hissede, 2021-03 ile 2026-11 arası:

| Sepet (20 hisse, 20 günde bir) | Yıllık | Evrene göre | t | En büyük düşüş | Model sepetine göre |
|---|---|---|---|---|---|
| Evren (200 hisse, eşit ağırlık) | +%27,7 | | | | |
| Model sepeti | +%46,2 | +%14,5 | 3,2 | −%51 | |
| Model sepeti, fon payı en düşük beşte bir çıkarılmış | +%48,0 | +%15,9 | 3,4 | −%51 | **+%1,3 (t = 1,0)** |
| Model sepeti, yalnızca fon payı ortancanın üstünde olanlar | +%45,0 | +%13,6 | 2,4 | −%58 | −%0,8 (t = −0,3) |
| Model sırası ile fon payı sırasının ortalaması | +%43,7 | +%12,6 | 2,0 | −%64 | −%1,7 (t = −0,4) |
| **Yalnızca fon payı** | +%20,4 | **−%5,7** | −0,6 | **−%82** | −%17,6 (t = −1,9) |

Maliyet %0,30 olunca sıralama değişmiyor (model sepeti +%12,2; alt beşte bir çıkarılınca +%13,7).

- Fon payı düşük hisseleri çıkarmak sepete yılda 1,3 puan ekliyor; 6 yılın 3'ünde. **Anlamlı değil**, çünkü model sepeti bu hisseleri zaten nadiren seçiyor.
- Fon payını *olumlu* bir seçici olarak kullanmak (ortalama almak, üst yarıyla sınırlamak) sonucu kötüleştiriyor ve düşüşü büyütüyor.
- Yalnızca fon payına göre kurulan sepet 2021–2025'in beş yılının dördünde evrenin önündeydi, 2026'da çöktü (sepet −%66, evren −%32). Yıllarca kazandırıp tek bir dönemde hepsini geri veren bir profil.

Bu yüzden **model sepetinin seçimine fon payı eklenmedi.** Model sepeti sayfasındaki tabloda yalnızca bilgi olarak gösteriliyor.

## 4. Neden "fonların tuttuğunu al" değil: iki ayrı fon, iki ayrı anlam

Fon payını oluşturan iki kalem ayrı ayrı incelendi. Sütunlar: sonraki 20 işlem gününde o ayın ortalamasına göre fark; 2026 Ağustos'undan **önceki** aylarda "bir ayda %30'dan fazla değer kaybetme" sıklığı; Ağustos ve Eylül 2026 sonundaki paya göre, izleyen düşüşte ortalamaya göre fark.

**Yatırım fonlarının payı (XYA)**

| Pay | Hisse-ay | Ortalama fark | t | %30+ kayıp sıklığı (Ağu 2026 öncesi) | 2026 düşüşünde |
|---|---|---|---|---|---|
| Yok | 2.572 | −%1,73 | −3,2 | %2,3 | +%3 |
| %0–1 | 5.465 | −%0,88 | −3,7 | %1,2 | +%0,5 |
| %1–3 | 2.888 | +%0,04 | 0,1 | %1,2 | +%5 |
| %3–7 | 3.723 | +%0,64 | 2,3 | %0,8 | +%5 |
| %7–15 | 3.451 | +%1,07 | 3,3 | %0,7 | +%8 |
| %15–30 | 1.497 | +%1,11 | 2,4 | %1,3 | −%3 |
| **%30'un üzeri** | 923 | **+%2,47** | 1,8 | **%4,5** | **−%26** |

**Emeklilik fonlarının payı (XEM)**

| Pay | Hisse-ay | Ortalama fark | t | %30+ kayıp sıklığı (Ağu 2026 öncesi) | 2026 düşüşünde |
|---|---|---|---|---|---|
| **Yok** | 6.240 | −%0,81 | −2,2 | **%2,3** | **−%9** |
| %0–0,5 | 5.624 | −%0,29 | −1,3 | %1,4 | −%4 |
| %0,5–2 | 2.294 | +%1,13 | 2,7 | %1,3 | +%9 |
| %2–5 | 2.242 | +%0,55 | 1,4 | %0,6 | +%3 |
| **%5'in üzeri** | 4.119 | +%0,97 | 2,2 | **%0,3** | **+%11** |

Okuması:
- **Yatırım fonu payı %30'u aşan hisseler** ortalamada en çok kazandıran gruptu, ama en kırılganı da. Bir ayda %30'dan fazla kayıp, 2026 düşüşünden önce bile öteki grupların yaklaşık dört katı sıklıkla görüldü (%4,5'e karşı %1,2). Düşüş geldiğinde ortalamanın 26 puan gerisinde kaldılar; bu aylarda grubun %73'ü 20 işlem gününde %30'dan fazla kaybetti. 5 Ağustos 2026'da fon payı en yüksek 20 hissenin (takasın %44–78'i fonlarda) 12'si 3 Kasım'a kadar %85'ten fazla değer kaybetti; aynı sürede evren ortalaması −%41.
- **Emeklilik fonları** tersini gösteriyor. Payları %5'i aşan hisselerde %30'dan fazla aylık kayıp neredeyse hiç görülmedi (%0,3) ve bu hisseler düşüşte ortalamanın 11 puan önünde kaldı. Emeklilik fonlarının hiç tutmadığı hisseler ise 9 puan geride.
- Getiri açısından iki kalemi ayırmak bir şey kazandırmıyor: aynı regresyonda yatırım fonu payı +%1,9 (t = 1,8), emeklilik fonu payı +%0,9 (t = 0,8). Fark risk tarafında.

### Eylül 2026'da ne oldu?

Veride görünen: 16 Eylül'den itibaren her gün onlarca hisse tabana kilitlendi (16 Eylül'de en likit 200 hissenin 58'i), eşit ağırlıklı evren Eylül'de %35, Ekim'de %26 düştü. En sert düşenler takasının büyük kısmı yatırım fonlarında olan hisselerdi; bir kısmı 76 işlem gününün 40'tan fazlasında tabandan kapandı.

Kullanıcının aktardığı ve basında yer alan haberlere göre bu dönemde, portföy yönetim şirketleri ve fonlar üzerinden manipülasyon yapıldığı iddiasıyla soruşturmalar yürütüldü ve gözaltılar oldu ([Yenibaşkent](https://yenibaskentgazetesi.com/haber/fon-sorusturmasinda-yeni-operasyon--21611), [Anadolu Ajansı](https://www.aa.com.tr/tr/gundem/borsa-istanbulda-manipulasyon-iddiasiyla-4-supheli-gozaltina-alindi/4051620), [A Haber](https://www.ahaber.com.tr/gundem/2026/09/22/borsada-manipulasyon-operasyonu-11-supheli-gozaltina-alindi), [Ekonomist](https://www.ekonomist.com.tr/gundem/borsa-istanbul-da-manipulasyon-operasyonu-11-zanli-yakalandi-79006)). Bu haberler bir arama özetinden derlendi, tek tek doğrulanmadı; kaynaklar tarih ve sayılarda birbirini tutmuyor. Bu not iddiaların doğruluğu hakkında hüküm vermez ve kişi ya da kurum adı anmaz.

Bulgunun okunmasını iki yönden değiştirir:

- **"Fon yoğun" göstergesi bir dolandırıcılık iddiası olayının takas verisindeki izini yakalamış olabilir.** Yani gösterge "fonlar çok tutuyorsa risklidir" demekten çok, "fiyatı birkaç fonun elinde oluşan hisse, o fonlar çekildiğinde çöker" diyor. Düşüşten önceki sıklık farkı (%4,5'e karşı %1,2) bunun yalnızca bu olaya özgü olmadığını düşündürüyor, ama kanıt zayıf.
- **Bu grubun düşüşten önceki yüksek getirisi de aynı sürecin parçası olabilir.** Yatırım fonu payı %30'u aşan hisselerin Ağustos 2026 öncesi ortalama +%3,4'lük farkı, iddia edilen fiyat şişirmenin kendisi olabilir. Fon payı ile getiri arasındaki genel ilişki yalnızca bu gruptan gelmiyor (pay %3–30 arasındaki bantlar da pozitif, payı olmayanlar negatif), ama en üst bandın "iyi getirisi" kalıcı bir özellik sayılmamalı.

Emeklilik fonlarının tuttuğu hisselerin dayanıklılığı için akla yatkın açıklama: emeklilik fonları mevzuat ve büyüklük gereği daha likit ve yerleşik şirketlerde durur. Bu bir yorumdur, sınanmadı.

## Uygulamada ne değişti

- **Takas sayfası** (`#/takas`): 12 sinyalin tablosu ve altında "Fon payı ne söylüyor?" bölümü (iki fon kalemi için yukarıdaki tablolar, çubuk grafik olarak).
- **Hisse sayfasındaki takas kartı:** hissenin durumu dikkat çekiciyse tek cümlelik not. Öncelik sırası: yatırım fonu payı %30'un üzerinde → fonlar neredeyse hiç tutmuyor → emeklilik fonu payı %5'in üzerinde.
- **Model sepeti tablosu:** "Fon payı" sütunu; "yoğun" (yatırım fonu payı %30'un üzeri) ve "düşük" (fon payı %1'in altı) işaretleri. Yalnızca bilgi; sepetin seçimine girmez.
- **Fonlar sayfası** (`#/fonlar`, ayrıntı: [fonlar.md](fonlar.md)): takastaki "yatırım fonları" satırının arkasında hangi fonların olduğunu, fonların KAP'a bildirdiği portföy raporlarından gösterir; "fon yoğun" işareti orada da kullanılır.

## Sınırları

1. **Fon payı sonradan öne çıkarıldı.** 12 sinyalin sonucu görüldükten sonra, aynı 71 ay üzerinde incelendi. Bağımsız bir dönemde doğrulanmadı. Kaynağın geçmişi 2015'e iniyor; 2015–2020'yi indirip aynı sınamayı orada tekrarlamak bu bulgunun asıl sağlaması olur (yaklaşık 3 saatlik indirme).
2. **"2026 düşüşü" tek bir olay.** Yatırım fonu yoğunluğunun kırılganlık göstergesi olduğu sonucu büyük ölçüde Eylül–Ekim 2026'ya dayanıyor. Düşüşten önceki sıklık farkı (%4,5'e karşı %1,2) aynı yönü gösteriyor, ama 923 hisse-aylık küçük bir gruptan geliyor.
3. **Takas T+2 yansır ve virmanları içerir.** Bir kalemin payındaki değişim alım-satımla aynı şey değildir; bu çalışma zaten değişimlerin bilgi taşımadığını gösteriyor.
4. **Kaynağın etiketleri.** Fon kalemleri kaynağın verdiği toplu satırlardır; içlerinde hangi fonların olduğu görülmez. Kaynak yatırım fonları satırını "(Yabancı)" notuyla veriyor; ne anlama geldiği belgelenmemiş.
5. **Aylık veri.** Sinyaller ay sonu görüntülerinden kuruldu. Günlük takas, akşamki veri akışıyla yeni birikmeye başlıyor; günlük sinyaller ancak yeterli geçmiş oluşunca sınanabilir.
6. **Lisans.** Takas lisanslı piyasa verisidir; üçüncü bir site yeniden yayımlıyor. Kişisel araştırma için kullanılıyor; ürün olarak satılacaksa kendi veri lisansı gerekir.
