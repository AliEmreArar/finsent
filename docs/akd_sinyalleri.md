# Aracı kurum dağılımı getiriyi öngörüyor mu?

> Araştırma notu, 2026-11-30. Betikler: `scripts/akd_study.py` (önceden belirlenmiş 12 ölçü, ileriye dönük bir sınama, günlük ön bakış), `scripts/akd_overlay_lab.py` (öne çıkan ölçünün sağlaması). Veri: `pipeline/finsent/akd.py` (`finsent akd-months`).
> Geçmiş veriyle yapılmış bir sınamadır. Yatırım tavsiyesi değildir.

> **Güncelleme, 30 Kasım 2026 akşamı.** Aşağıdaki tablolar 70 aylık ilk koşunun sonuçlarıdır. Aynı akşam üç şey eklendi ve çalışma yeniden koşturuldu; uygulamadaki tablo (AKD sayfası) güncel sonucu gösterir.
>
> - **Kasım 2026** ayı eklendi: saklı 21 seansın toplamından yazıldı, kaynağa istek gitmedi (ay, seanslarının toplamıdır; Ekim 2026 iki yoldan da alınıp bütün satırlarda eşit bulunmuştu). Ekim ayının 20 günlük sonucu da 30 Kasım kapanışıyla doldu.
> - **Kodu değişen dört hisse** eşlendi (kaynakta TRALT / TRMET / TRENJ, fiyat verisinde Kasım 2025'e kadar KOZAL / KOZAA / IPEKE; kaynakta Temmuz 2025'e kadar PEHOL, fiyat verisinde TEHOL). Evren kapsaması %98,9'dan %100'e çıktı; bu üç hissenin eksik ay sonu takas kayıtları da alındı (177 istek).
> - **Sonuçlar biraz zayıfladı, yön ve yorum değişmedi.** Öne çıkan ölçüde (kurumlar arasında el değiştiren lot ÷ hacim) ilişki 0,093 → 0,088 (t 6,4 → 5,9; yine 6/6 yıl), üst − alt beşte bir +%2,5 → +%2,3 (t 3,6 → 3,4), kontrollerle t 4,0 → 3,7, modelin yanında t 3,1 → 3,0. %2'nin altındaki bantta −%1,9 → −%1,8 (t −3,3 → −3,1). İleriye dönük kurum sınaması: t 2,1 → 2,0 (kontrollerle 0,9). 71 ay, 20.570 hisse-ay.
>
> Bundan sonra bir ay, son seansı saklandığında kendiliğinden yazılır (`akd.complete_months`), ve veri akışı çalışmayı o zaman yeniden koşturur (`akd_study` görevi).

## Kısa cevap

1. **"Kim alıyor" bir şey söylemiyor.** Alımın birkaç kurumda toplanması, alan kurumların satanlardan kalabalık olması, Bank of America'nın ya da yabancı sermayeli kurumların net alımı, Midas'ın net alımı, büyük alıcıların iki aydır alıyor olması, büyük alıcıların ucuzdan almış olması: sonraki ayın getirisiyle ilişkisi olan yok (hepsinde |t| < 3; çoğunda 1'in altında).
2. **Bilgi taşıyan şey kimin aldığı değil, hacmin nasıl döndüğü.** Ayın hacminin ne kadarının bir kurumdan ötekine geçtiğini ölçen dört ölçü (birbirinin yakın eşi) altı yılın altısında da sonraki ayın getirisiyle aynı yönde ilişkili (ilişki 0,09; t = 6,4). Alıcı tarafıyla satıcı tarafı aynı sonucu veriyor: yön bilgisi yok.
3. **Bilgi alt uçta.** Bir ayda hacminin %2'sinden azı kurumlar arasında el değiştiren hisseler (hisse-ayların %11'i) sonraki 20 işlem gününde ortalamanın %1,9 gerisinde kaldı (t = −3,3). Bunlar hacmi neredeyse tamamen aynı kurumların içinde alınıp satılan hisseler: ayda saklamadaki lotlarının 2,2 katı işlem görüyorlar (ortanca) ve fonlar neredeyse hiç tutmuyor (ortanca fon payı %0,5).
4. **Yeni bir etki olduğu söylenemez.** Likidite, oynaklık ve momentum hesaba katılınca fark %2,8'den %1,8'e iniyor (t = 2,4); takastaki fon payı da eklenince %1,4 (t = 1,8). Fon payıyla (takas çalışmasının bulgusu) kısmen aynı şeyi ölçüyor. Düz devir hızı ise tek başına bir şey söylemiyor.
5. **Bir "al" sinyali değil, bir uyarı işareti.** Hacmi en çok kendi içinde dönen 20 hisseden kurulan sepet evrenin yılda %23 gerisinde kaldı, altı yılın altısında da. En az dönen 20 hisse ise evreni anlamlı biçimde geçemedi (+%3,8; t = 0,6). Model sepetine katkısı yok (+%0,1; t = 0,1): sepet bu hisseleri zaten seçmiyor. Sepetin seçimine eklenmedi.
6. **Kurumları geçmiş isabetlerine göre izlemek** (ileriye dönük sınama) eşiği geçmedi (ilişki 0,026; t = 2,1; kontrollerle 0,8).
7. **Günlük veride (65 gün) bir şey görünmüyor.** İlk bakıştaki güçlü ters ilişki, 2026 sonbaharındaki taban kuyruklarının izi; tavan ya da tabanda kapanan hisse-günler ayrılınca kayboluyor.

## Veri ve yöntem

- **Veri:** 2021-01 ile 2026-10 arasındaki 70 ayın her biri için, borsa üyesi her kurumun her hissede aldığı ve sattığı lot ile tutarı (`finsent akd-months`: ay, kurum başına tek istekle, toplam olarak alınır; ayrıntı [araci_kurum_dagilimi.md](araci_kurum_dagilimi.md)). 1,80 milyon satır, 70 kurum kodu, 636 hisse; 4.762 istek. Her ayda her hissenin alış lotu satış lotuna eşit. Ekim 2026'nın aylık toplamı, ayrıca saklanan 21 günün toplamıyla 31.215 satırın tamamında aynı; aylık tutarlar fiyat verisindeki aylık hacimle hisse-ayların %96,7'sinde %2 içinde tutuyor.
- **Evren:** her ay sonunda o tarihte en çok işlem gören 300 hisse (60 günlük ortanca işlem hacmi; bugünün değil, o günün listesi). Evrendeki hisse-ayların %98,9'unda dağılım var; eksikler kodu değişen dört hisse (aşağıda, "Sınırları"). Sınanan: 20.052 hisse-ay, ayda ortanca 287 hisse.
- **Ölçüler ayın toplamından kurulur** ve hepsi ayın hacmine oranlanır (her lot bir kez sayılır), böylece büyük ve küçük hisseler karşılaştırılabilir. Bir kurumun *net*'i aldığı lot eksi sattığı lottur; ay içinde alıp sattıkları birbirini götürür.
- **Getiri**, ayın son işlem gününden *sonraki günün kapanışından* ölçülür (günün tablosu o akşam bilinir; işlem ertesi günün kapanışında). Sonraki 20 işlem günü, o ayın hisse ortalamasına göre. 5 günlük getiri de raporlandı.
- **Bölünme ve bedelsiz:** lotla ölçülen bir ölçü, ay içinde lotun birimi değişirse anlamını yitirir. Takas deposunda iki ay sonu arasında saklamadaki toplam lotu %10'dan fazla değişen hisse o ay dışarıda bırakıldı (723 hisse-ay, %3,5). Bir önceki ay sonunda takas görüntüsü olmayan 1.416 hisse-ay (%6,8) hakkında bir şey bilinmediği için içeride. İlk sürümde bu, fiyattaki %25'lik günlük sıçramalarla aranıyordu; fiyat verisinin geçmişi bölünmelere göre düzeltilmiş olduğu için işlemediği, sonuçlara bakılmadan önce fark edildi ve değiştirildi.
- **On iki ölçü ve sınama biçimi, sonuçlar görülmeden önce belirlendi ve commit edildi** (`7730b0b`); hepsi raporlandı. Dönemin iki yarısı, ileriye dönük sınama ve günlük ön bakış da koşulmadan önce eklendi (`bb00cde`, `39d2883`, `0ef0ea9`). Bu kadar sınama birden yapıldığı için |t| < 3 olan sonuçlar şansla açıklanabilir.
- **Güç:** 69–70 ayla, ölçüsüne göre yaklaşık 0,03–0,04'ten zayıf bir ilişki bu eşikle sıfırdan ayırt edilemez. "Etki yok" denen ölçülerde küçük bir etki olabilir; görülen, işe yarar büyüklükte bir etkinin olmadığıdır.

### Ölçüler

| Ölçü | Ne ölçüyor | Yaygın okuması |
|---|---|---|
| İlk 5 net alıcının alımı ÷ hacim | En çok net alan beş kurumun topladığı lot | "Birkaç kurum topluyor" |
| En büyük net alıcının alımı ÷ hacim | Aynısı, tek kurum | "Tek kurum topluyor" |
| İlk 5 net satıcının satışı ÷ hacim | En çok net satan beş kurumun çıkardığı lot | "Birkaç kurum boşaltıyor" |
| Kurumlar arasında el değiştiren lot ÷ hacim | Hacmin ne kadarı bir kurumdan ötekine geçti | Düşükse işlem aynı kurumların içinde dönüyor |
| Net alan − net satan kurum sayısı | Alan taraf mı kalabalık, satan taraf mı | "Mal az elden çok ele dağılıyor" (ya da tersi) |
| Net alımın yoğunlaşması (HHI) | Net alım kaç kurumda toplanmış | "Alım tek elden" |
| Alımın yoğunlaşması − satışın yoğunlaşması | İlk 5 alıcının payı eksi ilk 5 satıcının payı | "Toplayan az, satan çok" |
| Bank of America'nın net alımı ÷ hacim | Yabancı kurumsal akışın en büyük kanalı | "BofA alıyor" |
| Yabancı sermayeli kurumların net alımı ÷ hacim | On yabancı sermayeli üyenin toplamı | "Yabancı alıyor" |
| Midas'ın net alımı ÷ hacim | Bireysel yatırımcı uygulaması (Ağustos 2022'den beri) | "Küçük yatırımcı alıyor" |
| Bu ayın ilk 5 alıcısının önceki aydaki neti | Aynı kurumlar iki aydır mı alıyor | "Toplama sürüyor" |
| İlk 5 alıcının alış fiyatı ÷ ayın ortalama fiyatı | Büyük alıcılar pahalıdan mı aldı, ucuzdan mı | "Büyükler dipten topladı" |

İlk dört ölçü neredeyse aynı şey (aralarındaki sıra korelasyonu 0,80–0,97): on iki ölçü, on iki bağımsız fikir değil. Bank of America ile yabancı sermayeli kurumlar da öyle (0,89).

## 1. On iki ölçü

"İlişki": ölçü ile sonraki getiri arasındaki sıra korelasyonunun ay ortalaması. "Üst − alt": ölçüye göre en yüksek beşte birin getirisi eksi en düşük beşte birinki. "Kontrollü t": ayın kendi getirisi ve hissenin likiditesi sabit tutulduğunda. "Modelle t": fiyat modelinin skoruyla aynı regresyonda (en çok işlem gören 200 hisse).

| Ölçü | İlişki (5 gün) | t | İlişki (20 gün) | t | Aynı yönlü yıl | Üst − alt (20 gün) | t | Kontrollü t | Modelle t |
|---|---|---|---|---|---|---|---|---|---|
| **İlk 5 net alıcının alımı ÷ hacim** | +0,050 | 3,5 | **+0,087** | **6,0** | 6/6 | +%2,1 | 3,0 | 3,5 | 3,0 |
| **En büyük net alıcının alımı ÷ hacim** | +0,037 | 2,7 | **+0,076** | **5,6** | 6/6 | +%2,1 | 3,4 | 3,2 | 2,9 |
| **İlk 5 net satıcının satışı ÷ hacim** | +0,064 | 4,8 | **+0,090** | **6,6** | 6/6 | +%2,2 | 3,4 | 4,2 | 3,0 |
| **Kurumlar arasında el değiştiren lot ÷ hacim** | +0,062 | 4,4 | **+0,093** | **6,4** | 6/6 | +%2,5 | 3,6 | 4,0 | 3,1 |
| Net alan − net satan kurum sayısı | +0,023 | 2,4 | −0,009 | −0,8 | 4/6 | −%1,1 | −2,2 | 1,1 | −1,0 |
| Net alımın yoğunlaşması (HHI) | −0,024 | −2,6 | +0,010 | 1,0 | 5/6 | +%0,0 | 0,0 | −0,3 | 1,2 |
| Alımın yoğunlaşması − satışın yoğunlaşması | −0,028 | −3,5 | +0,001 | 0,1 | 4/6 | +%0,1 | 0,1 | −1,5 | 1,2 |
| Bank of America'nın net alımı ÷ hacim | −0,007 | −0,9 | −0,003 | −0,4 | 2/6 | −%0,2 | −0,4 | −0,7 | 0,2 |
| Yabancı sermayeli kurumların net alımı ÷ hacim | −0,009 | −1,1 | −0,005 | −0,6 | 4/6 | −%0,3 | −0,7 | −1,2 | −0,5 |
| Midas'ın net alımı ÷ hacim | +0,000 | 0,0 | −0,019 | −1,8 | 4/5 | −%1,2 | −2,5 | −0,9 | −1,0 |
| Bu ayın ilk 5 alıcısının önceki aydaki neti | −0,003 | −0,5 | +0,020 | 2,4 | 6/6 | +%0,3 | 0,6 | 0,4 | 0,2 |
| İlk 5 alıcının alış fiyatı ÷ ayın ortalama fiyatı | −0,017 | −2,3 | −0,009 | −1,1 | 4/6 | +%0,1 | 0,2 | −1,3 | 0,1 |

Okuması:

- **Dört ölçü eşiği açık farkla geçiyor ve dördü de aynı şey.** "İlk 5 alıcının alımı" ile "ilk 5 satıcının satışı" aynı büyüklükte ve aynı yönde: yani "toplayan var, yükselir" okuması değil bu. Alıcı tarafı da satıcı tarafı da, hacmin ne kadarının kurumlar arasında el değiştirdiğinin birer ölçüsü.
- **Yön bildiren ölçülerin hiçbiri 20 günde eşiğe yaklaşmıyor:** alan mı kalabalık satan mı (t = −0,8), alım mı daha yoğun satış mı (0,1), alım tek elde mi (1,0).
- **"Yabancı alıyor" ve "BofA alıyor" bir şey söylemiyor** (t = −0,6 ve −0,4). Takas çalışmasında yabancı payındaki *değişim* de aynı sonucu vermişti.
- **Midas'ın net alımı** olumsuz yönde ama eşiğin altında (t = −1,8; kontrollerle −0,9).
- **"Aynı kurumlar iki aydır alıyor"** altı yılın altısında da olumlu, ama küçük (0,020; t = 2,4) ve üst − alt farkı yok (+%0,3; t = 0,6): eşiğin altında.
- **Tek 5 günlük bulgu ters yönde:** alımın satıştan daha yoğun olduğu hisseler izleyen hafta hafifçe *geride* kalıyor (−0,028; t = −3,5); 20 günde iz kalmıyor.

Dönemin iki yarısında ve evrenin iki yarısında (sonraki 20 işlem günü, ilişki):

| Ölçü | 2021–2023 | t | 2024–2026 | t | En çok işlem gören 150 | t | Kalan 150 | t |
|---|---|---|---|---|---|---|---|---|
| İlk 5 net alıcının alımı ÷ hacim | +0,063 | 4,5 | +0,113 | 4,4 | +0,092 | 4,9 | +0,088 | 5,4 |
| En büyük net alıcının alımı ÷ hacim | +0,055 | 4,2 | +0,099 | 4,2 | +0,080 | 4,6 | +0,077 | 4,9 |
| İlk 5 net satıcının satışı ÷ hacim | +0,071 | 5,3 | +0,112 | 4,6 | +0,095 | 5,2 | +0,093 | 6,0 |
| Kurumlar arasında el değiştiren lot ÷ hacim | +0,072 | 5,1 | +0,116 | 4,5 | +0,099 | 5,2 | +0,095 | 5,9 |
| Net alan − net satan kurum sayısı | +0,006 | 0,4 | −0,024 | −1,7 | −0,009 | −0,7 | −0,004 | −0,3 |
| Net alımın yoğunlaşması (HHI) | −0,006 | −0,5 | +0,027 | 1,8 | +0,008 | 0,7 | +0,012 | 1,0 |
| Alımın yoğunlaşması − satışın yoğunlaşması | −0,014 | −1,2 | +0,017 | 1,3 | +0,004 | 0,3 | −0,004 | −0,3 |
| Bank of America'nın net alımı ÷ hacim | −0,001 | −0,1 | −0,006 | −0,5 | −0,009 | −0,8 | +0,000 | 0,0 |
| Yabancı sermayeli kurumların net alımı ÷ hacim | −0,001 | −0,1 | −0,009 | −0,7 | −0,008 | −0,7 | −0,003 | −0,3 |
| Midas'ın net alımı ÷ hacim | −0,007 | −0,4 | −0,025 | −2,0 | −0,020 | −1,5 | −0,015 | −1,1 |
| Bu ayın ilk 5 alıcısının önceki aydaki neti | +0,005 | 0,5 | +0,036 | 2,8 | +0,018 | 1,4 | +0,026 | 2,4 |
| İlk 5 alıcının alış fiyatı ÷ ayın ortalama fiyatı | −0,016 | −1,6 | −0,000 | 0,0 | +0,014 | 1,3 | −0,031 | −3,0 |

"Kurumlar arasında el değiştiren" yıl yıl: 2021 +0,113, 2022 +0,041, 2023 +0,063, 2024 +0,171, 2025 +0,095, 2026 +0,071.

## 2. Kurumları geçmiş isabetlerine göre izlemek (ileriye dönük)

Soru: bazı kurumların net alımını getiri izliyor mu, ve bu sürüyor mu? Her ay ve her kurum için, kurumun işlem yaptığı evren hisselerinde net pozisyonu (hissenin hacmine oranı) ile hissenin sonraki 20 işlem günündeki getirisi arasındaki sıra korelasyonu hesaplandı. Bir kurumun t ayı sonundaki *sicili*, bu aylık korelasyonların t−2 ayına kadarki t değeridir (o gün sonucu belli olan son ay), en az 24 ay olunca. Hissenin ölçüsü, kurumların o ayki net pozisyonlarının sicilleriyle (±3'te kesilerek) ağırlıklı toplamıdır. Hiçbir ayın ölçüsü o aydan sonrasını bilmez; ayarlanacak bir parametre yok.

- 45 ay (2023-02 – 2026-10), 56 kurum. **İlişki +0,026 (t = 2,1; dört yılın dördünde olumlu)**, üst − alt +%0,8 (t = 1,3); ayın getirisi ve likiditeyle birlikte t = 0,8; fiyat modeliyle birlikte t = 0,9. **Eşiği geçmiyor.**
- Son ayda 56 kurumun 3'ünün sicilinde |t| 3'ü, 7'sinde 2'yi aşıyor: şansla beklenenden fazla, yani kimi kurumların akışı gerçekten bir yöne eğilimli olabilir. Ama bunları izleyerek kurulan ölçü kontrollerle kayboluyor. Kurum adı verilmedi: anlamlı çıkmayan bir sınamadan "şu kurum isabetli" listesi çıkarmak yanıltıcı olurdu.

## 3. Öne çıkan ölçü başka bir şeyin vekili mi?

Buradan sonrası, 1. bölümün sonucu görüldükten sonra aynı aylar üzerinde yapıldı (`scripts/akd_overlay_lab.py`; betik koşulmadan önce commit edildi, `22a60ff`). Ailenin en yalın üyesi incelendi: **kurumlar arasında el değiştiren lot ÷ hacim**.

Ne ölçüyor: bir kurumun müşterileri bir hisseyi ay içinde hem alıp hem satıyorsa bu işlemler kurumun net'inde birbirini götürür. Oran düşükse hacmin çoğu böyle, aynı kurumların içinde dönmüştür (al-sat, kısa vadeli işlem); yüksekse paylar bir grup kurumdan ötekine gerçekten geçmiştir. Evrende beşte birlik dilimlerin ortancası: %2,0 / %3,3 / %4,7 / %6,6 / %10,9. En alt dilimdeki hisseler ayda saklamadaki lotlarının 1,69 katı işlem görüyor, en üstteki 0,41 katı.

Neyle birlikte hareket ediyor (aylık sıra korelasyonlarının ortalaması): devir hızı (ayın lotu ÷ saklamadaki lot) −0,54, oynaklık −0,25, tavan yapma (son 20 günün en yüksek günlük getirisi) −0,18, likidite −0,17, olağandışı hacim (ayın günlük hacmi ÷ önceki 60 günün ortancası) −0,11, momentum +0,16, ayın getirisi +0,02, **takastaki fon payı +0,39**, fiyat modelinin skoru +0,27.

Her ay ayrı regresyon; katsayı, o değişkende en üst ile en alt sıra arasındaki 20 günlük getiri farkı:

| Regresyonda başka ne var | Katsayı | t | 2021–2023 | 2024–2026 | 2026 düşüşünden önce |
|---|---|---|---|---|---|
| Hiçbir şey | +%2,8 | 3,6 | +%2,2 (2,9) | +%3,4 (2,5) | +%3,2 (4,3) |
| Likidite | +%2,9 | 3,6 | +%2,3 (3,1) | +%3,5 (2,4) | +%3,3 (4,4) |
| Devir hızı ve olağandışı hacim | +%3,2 | 4,0 | +%3,0 (3,7) | +%3,4 (2,3) | +%3,9 (5,6) |
| Likidite, oynaklık, tavan yapma, momentum | **+%1,8** | **2,4** | +%1,0 (1,7) | +%2,8 (1,9) | +%2,2 (2,9) |
| Yukarıdaki dördü + devir hızı ve olağandışı hacim | +%2,3 | 3,0 | +%1,7 (2,4) | +%2,9 (2,1) | +%2,6 (3,7) |
| Yukarıdaki dördü + takastaki fon payı | **+%1,4** | **1,8** | +%0,7 (1,0) | +%2,2 (1,5) | +%1,6 (2,2) |
| Hepsi + ayın getirisi | +%1,8 | 2,4 | +%1,3 (1,6) | +%2,3 (1,7) | +%2,0 (2,6) |
| Hepsi + fiyat modeli (en likit 200) | +%2,2 | 2,4 | +%1,9 (1,9) | +%2,5 (1,6) | +%2,5 (2,7) |

- **Devir hızı değil.** Devir hızı aynı regresyona girince katsayı büyüyor (+%3,2; t = 4,0); devir hızı tek başına, aynı kontrollerle hiçbir şey söylemiyor (−%0,2; t = −0,2). Yani bilgi "çok işlem görmek"te değil, işlemin kurumların *içinde* dönmesinde.
- **Oynaklık bir kısmını açıklıyor.** Dört fiyat kontrolüyle katsayı üçte bir küçülüyor ve eşiğin altına iniyor (t = 2,4).
- **Fon payıyla örtüşüyor.** Fon payı eklenince ikisi de eşiğin altında kalıyor (ölçü +%1,4, t = 1,8; fon payı +%1,3, t = 2,0). Takas çalışmasının bulgusu ile bu bulgu büyük ölçüde aynı ayrımın iki görüntüsü: fonların tuttuğu, payları kurumlar arasında el değiştiren hisseler ile fonların tutmadığı, hacmi aynı kurumların içinde dönen hisseler.
- Dönemin iki yarısında da olumlu; 2026 düşüşü çıkarılınca daha güçlü.

Likidite dilimlerinde (beşte birler, dilimin kendi ortalamasına göre):

| Dilim | İlişki | t | Üst − alt | t | En alt beşte bir | En üst beşte bir |
|---|---|---|---|---|---|---|
| Az işlem gören üçte bir | +0,080 | 4,6 | +%2,4 | 2,7 | −%1,4 | +%1,1 |
| Orta | +0,124 | 7,1 | **+%4,3** | **5,9** | −%2,5 | +%1,8 |
| En çok işlem gören üçte bir | +0,087 | 3,9 | +%1,2 | 1,1 | −%1,1 | +%0,1 |

Üçünde de aynı yönde ve üçünde de en alt beşte bir geride; en çok işlem gören hisselerde üst − alt farkı küçük ve anlamsız.

Onda birlik dilimlerde (o ayın ortalamasına göre): en alt onda bir **−%2,2 (t = −4,2;** ortanca düzey %1,6; ayların dörtte üçünde ortalamanın altında**)**, ikinci −%0,8, üçüncü −%0,4, dördüncü −%0,3; üst altı dilim +%0,1 ile +%1,4 arasında. En üst − en alt onda bir: +%3,6 (t = 3,9).

## 4. Sepete çevrilince

Projenin sepet benzetimcisiyle (sinyal kapanışta, işlem ertesi kapanışta, işlem başına %0,15 maliyet, tavan/taban kilidi, 20 başlangıç gününün ortalaması), en çok işlem gören 200 hissede, 2021-03 ile 2026-11 arası (ölçü evrenin %95'ini kapsıyor):

| Sepet (20 hisse, 20 günde bir) | Yıllık | Evrene göre | t | Önde olduğu yıl | En büyük düşüş | Model sepetine göre |
|---|---|---|---|---|---|---|
| Evren (200 hisse, eşit ağırlık) | +%27,7 | | | | | |
| Model sepeti | +%46,2 | +%14,5 | 3,2 | 6/6 | −%51 | |
| Model sepeti, ölçüde en alt beşte bir çıkarılmış | +%46,3 | +%14,6 | 3,2 | 6/6 | −%52 | **+%0,1 (t = 0,1)** |
| Model sepeti, yalnızca ölçüsü ortancanın üstünde olanlar | +%44,7 | +%13,3 | 2,8 | 5/6 | −%57 | −%1,0 (t = −0,4) |
| Model sırası ile ölçü sırasının ortalaması | +%43,0 | +%12,0 | 2,1 | 5/6 | −%66 | −%2,1 (t = −0,5) |
| Yalnızca ölçü: en yüksek 20 | +%32,5 | +%3,8 | 0,6 | 3/6 | −%71 | −%9,3 (t = −1,5) |
| **Yalnızca ölçü, tersten: en düşük 20** | **−%1,9** | **−%23,2** | **−5,3** | **0/6** | −%79 | −%32,9 (t = −5,3) |

Maliyet %0,30 olunca tablo değişmiyor (en düşük 20: evrene göre −%24,5, t = −5,7; model sepeti +%12,2).

- **Hacmi en çok kendi içinde dönen 20 hisse** her yıl evrenin gerisinde kaldı: 2021 −%19'a karşı −%3, 2022 +%204 / +%210, 2023 +%7 / +%26, 2024 −%16 / +%24, 2025 −%12 / +%26, 2026 −%54 / −%32.
- **Tersi geçerli değil.** En az dönen 20 hisse evreni anlamlı biçimde geçemedi ve en büyük düşüşü %71.
- **Model sepetine katkısı yok.** En alt beşte biri çıkarmak sepetin getirisini değiştirmiyor: sepet bu hisseleri zaten seçmiyor. Ölçüyü olumlu bir seçici olarak kullanmak (ortalama almak, üst yarıyla sınırlamak) sonucu kötüleştiriyor.

Bu yüzden **model sepetinin seçimine eklenmedi.**

## 5. Düzeyin kendisi: bantlar

Sıra yerine oranın kendisine göre (hisse kartındaki uyarı bu bantları kullanır). Sütunlar: sonraki 20 işlem gününde o ayın ortalamasına göre fark; 2026 Ağustos'undan önceki aylarda aynı fark; "bir ayda %30'dan fazla değer kaybetme" sıklığı (Ağustos 2026 öncesi).

| Ayın hacminde kurumlar arasında el değiştiren pay | Hisse-ay | Payı | Ortalama fark | t | Ağu 2026 öncesi | t | %30+ kayıp (Ağu 2026 öncesi) |
|---|---|---|---|---|---|---|---|
| **%2'nin altı** | 2.108 | %10,7 | **−%1,93** | **−3,3** | −%1,87 | −3,2 | %1,5 |
| %2–3 | 3.107 | %15,7 | −%0,77 | −2,4 | −%0,81 | −2,4 | %0,9 |
| %3–5 | 5.544 | %28,1 | +%0,01 | 0,0 | −%0,06 | −0,3 | %1,0 |
| %5–8 | 4.916 | %24,9 | +%0,59 | 2,6 | +%0,47 | 2,1 | %1,4 |
| %8'in üzeri | 4.081 | %20,7 | +%1,03 | 2,7 | +%1,22 | 3,4 | %1,7 |

- Yalnızca en alt bant eşiği geçiyor; etki 2026 düşüşünden önce de aynı büyüklükte.
- Fon payının tersine bu bir kuyruk riski göstergesi değil: sert aylık kayıp sıklığı bantlar arasında belirgin biçimde farklı değil.
- 2026 düşüşündeki aylarda en alt banda yalnızca 14 hisse-ay düşüyor; bir şey söylemek için az. En üst bant (%8'in üzeri, 204 hisse-ay) düşüşte ortalamanın 5,5 puan gerisinde kaldı: o aylarda bu banttaki hisse-ayların %23'ünde takasın %30'dan fazlası fonlardaydı (öteki bantlarda %5–14); takas çalışmasında düşüşte en çok kaybeden grup buydu.

## 6. Günlük ön bakış (65 işlem günü)

Aynı on iki ölçü, saklanan 65 günün (28 Ağustos – 27 Kasım 2026) her biri için tek günün tablosundan hesaplandı ve ertesi günün kapanışından bir sonraki günün kapanışına getiriyle karşılaştırıldı. Dönem kısa ve tek bir piyasa rejiminden (2026 sonbaharındaki düşüş ve toparlanma) oluşuyor; bu yüzden bir sonuç değil, daha uzun geçmiş çekmeye değer mi sorusunun ön bakışı.

- **Koşulduğu gibi:** el değiştiren pay ile ertesi günün getirisi arasında güçlü *ters* ilişki (−0,061; t = −3,3), alan − satan kurum sayısında −0,093 (t = −5,7), Midas'ın net alımında −0,075 (t = −6,3). Üst − alt farkı günde −%1,1 ile −%1,5: gerçek olamayacak kadar büyük.
- **Nedeni:** hisse-günlerin %8'i tabanda, %4'ü tavanda kapanmış. Tabana kilitlenen bir hissede satış kuyruğu ile birkaç alıcı vardır; az sayıdaki işlemin büyük kısmı kurumlar arasındadır (tabanda kapanan hisse-günlerde el değiştiren payın ortancası %49, ötekilerde %20) ve ardından yine düşüş gelir (iki gün sonraki seansın ortalama getirisi −%5,6; ötekilerde −%0,7). Ölçü, satılamayan hisseleri "işaretliyor".
- **Tablonun günü tavan ya da tabanda kapanan hisse-günler çıkarılınca** (o akşam bilinen bir şey) ilişki kayboluyor: el değiştiren pay +0,025 (t = 1,8; üst − alt günde +%0,08, t = 0,6), alan − satan −0,002, Midas −0,006. Eşiğe en çok yaklaşan Bank of America'nın net alımı (+0,021; t = 2,2).
- Sonraki iki günde kilitlenen hisse-günler de çıkarılırsa ilişki olumluya dönüyor (+0,042; t = 3,6), ama bu geleceğe bakarak seçim yapmaktır (kilidi açılan hisseler kalır) ve bir şey kanıtlamaz; yalnızca bunu göstermek için hesaplandı.

**Sonuç: 65 günde ertesi gün için bir işaret görünmüyor.** Günlük bir sınama için hem daha uzun geçmiş hem de kilitleri işleyen benzetimci gerekir.

## Uygulamada ne değişti

- **AKD sayfası** (`#/akd`): 13 sınamanın tablosu (ilişki, t, aynı yönlü yıl, üst − alt, kontrollü t, yorum) ve altında "Hacim kurumların içinde mi dönüyor?" bölümü: bantlar çubuk grafik olarak, yukarıdaki sonuçların özeti ve **bugün en alt bantta olan hisseler** (son 21 işlem gününde hacminin %2'sinden azı kurumlar arasında el değiştiren, günde ortalama 25 mn ₺ üzerinde işlem görenler).
- **Hisse sayfasındaki aracı kurum kartı:** dönem "1 ay" seçiliyken hisse en alt banttaysa tek cümlelik not. Bantlar yalnızca 21 işlem günlük dönemle okunur (çalışma ayları ölçtü; bir günde ya da bir haftada oran doğal olarak daha yüksektir).
- **Asistan:** `get_akd` yanıtı çalışmanın kanıtını (13 ölçü, sağlama, hissenin bandı) taşır; "bu bir sinyal mi" sorusuna tahminle değil bununla yanıt verir.
- **Model sepeti:** değişmedi.

## Sınırları

1. **Öne çıkan ölçü sonradan seçildi.** On iki ölçünün sonucu görüldükten sonra, aynı 70 ay üzerinde incelendi; bağımsız bir dönemde doğrulanmadı. Ailenin dört üyesi de önceden belirlenmişti ve dördü de aynı sonucu veriyor; yine de bantlar, sepetler ve kontroller sonradan yapılan işlerdir. Kaynağın geçmişi en az 2021 başına iniyor; daha eskisi varsa orada tekrarlamak asıl sağlama olur.
2. **Yeni bir etki olduğu gösterilemedi.** Oynaklık ve fon payı hesaba katılınca eşiğin altında kalıyor. "Fonların tutmadığı, kısa vadeli al-sat yapılan hisseler geride kalıyor" cümlesinin iki ayrı ölçümü olabilir.
3. **Bir kurumun işlemi müşterilerinin toplamıdır.** "Aynı kurumun içinde dönen hacim" aynı kişilerin al-satı olabileceği gibi, aynı kurumun farklı müşterileri arasındaki işlemler de olabilir; veri ikisini ayırmaz. Büyük kurumlarda ikincisi daha olasıdır; ölçü bu yüzden hissenin hangi kurumlarda işlem gördüğüne de bağlıdır.
4. **Kısa satış yok.** Bulgunun işe yarayan yarısı "geride kalanlar"; açığa satmadan bundan getiri elde edilmez. Kullanımı kaçınmaktır.
5. **Aylık veri.** Ölçüler ayın toplamından kuruldu; ay içinde ne zaman olduğu bilinmez. Günlük veri 65 gün; günlük sinyaller için yetmiyor.
6. **Bölünme ayları** takastaki lot değişimiyle ayıklandı; takas görüntüsü olmayan hisse-aylarda (%6,8) ayıklama yapılamadı.
7. **Kodu değişen dört hisse bu tablolarda yok** (evrenin %1,1'i); 30 Kasım 2026 güncellemesinde eşlendiler (baştaki not). Kaynak üç hisseyi geçmişte de bugünkü koduyla veriyor (TRALT, TRMET, TRENJ; fiyat verisinde Kasım 2025'e kadar KOZAL, KOZAA, IPEKE), birini ise o günkü koduyla (Temmuz 2025'e kadar PEHOL; fiyat verisinde baştan beri TEHOL); iki taraf artık bugünkü kodda birleştiriliyor (`akd.rename_prices`, `akd.month_flows`). Fiyat verisinin geçmişinde hiç bulunmayan birkaç hisse (ör. CEMAS, LYDHO, ISYAT) ise evrene hâlâ giremiyor; bu, evreni fiyat verisinden kuran bütün çalışmaların ortak sınırı.
8. **Lisans.** Aracı kurum dağılımı lisanslı piyasa verisidir; üçüncü bir site yeniden yayımlıyor. Kişisel araştırma için kullanılıyor; ürün olarak satılacaksa kendi veri lisansı gerekir.

## Yeniden üretmek

```
finsent akd-months --start 2021-01 --end 2026-10     # 70 ay, yaklaşık 50 dakika (kaldığı yerden sürer)
python scripts/akd_study.py --end 2026-11-27 --save
python scripts/akd_overlay_lab.py --end 2026-11-27 --save
```

Sonuçlar `data/research/edge/akd_study.json` ve `akd_overlay.json` dosyalarına, `--save` ile MySQL'de `research_results` tablosuna (`akd_study`, `akd_overlay`) yazılır. Ana makineden çalıştırırken MySQL bağlantısı için `MYSQL_HOST=127.0.0.1 MYSQL_PORT=3307` gerekir.
