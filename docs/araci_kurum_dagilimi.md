# Aracı kurum dağılımı: kim aldı, kim sattı?

> Not, 2026-11-29; aylık toplamlar, fiyat verisiyle karşılaştırma ve getiri sınaması 2026-11-30. Kod: `pipeline/finsent/akd.py`, `backend/src/Controllers/AkdController.php`, `backend/public/assets/akd.js`.
> Bilgi amaçlıdır. Yatırım tavsiyesi değildir.

## Ne gösteriyor

Her hisse ve her işlem günü için: borsa üyesi her aracı kurumun o hissede kaç lot aldığı, kaç lot sattığı ve bunların tutarı. Uygulama bunu son 1 gün, 1 hafta (5 işlem günü), 1 ay (21) ve 3 ay (63) için toplar.

- **Hisse sayfası**, "Aracı kurum dağılımı: kim aldı, kim sattı?" kartı: dönemin hacmi, kurumlar arasında el değiştiren lotların payı, en çok net alan ve net satan kurumlar (net lot, net tutar, ortalama alış ya da satış fiyatı, el değiştiren lotlardaki payı) ve gün gün en çok alan ile en çok satan kurum.
- **AKD sayfası** (`#/akd`): en büyük net alımlar ve satışlar (kurum × hisse), alımı ya da satışı tek kurumda toplanan hisseler, kurumların dönemdeki alış, satış ve net tutarı; altında getiri sınamasının tablosu ve bugün hacmi en çok kendi içinde dönen hisseler ([akd_sinyalleri.md](akd_sinyalleri.md)).
- **Kurum sayfası** (`#/akd/kurum/KOD`): kurumun dönemde en çok net aldığı ve sattığı hisseler; her birinin hissenin hacmindeki payı.
- **Asistan (Grok):** `get_akd` (bir hissede kim aldı, kim sattı) ve `get_broker_trades` (bir kurum ne aldı, ne sattı).

## Takastan farkı

| | Takas | Aracı kurum dağılımı |
|---|---|---|
| Ne | Payların hangi kurumda **durduğu** | O gün yapılan **alım ve satım** |
| Ne zaman | İşlemden iki gün sonra (T+2) | Aynı gün, seans bittikten sonra |
| Neleri içerir | Virman, bedelsiz, rüçhan gibi hareketleri de | Yalnızca borsadaki işlemleri |
| Satırlar | Saklama hesapları: aracı kurumlar, yabancı saklama bankaları, fonlar | Borsa üyesi aracı kurumlar |

İkisi birbirini tamamlar: takas "kimde duruyor"u, bu veri "bugün kim aldı"yı söyler. Bir kurum bir hisseyi çok alıp iki gün sonra takasta payı artmıyorsa, aldığı paylar başka bir saklama hesabına (örneğin bir fonun ya da yabancı bir bankanın hesabına) gitmiştir.

## Nasıl okunur

- **Bir kurumun işlemi, bütün müşterilerinin toplamıdır.** Alanın kim olduğunu ya da neden aldığını söylemez. Yabancı yatırımcıların yoğun kullandığı kurumlar vardır, ama o kurumdan yapılan her işlem yabancıya ait değildir.
- **Net alım**, alınan lot eksi satılan lottur. Bir kurumun kendi müşterileri arasında dönen işlemler net'e girmez; net, o kurumun öteki kurumlardan aldığı fazladır.
- **Kurumlar arasında el değiştiren**, net alan kurumların net satanlardan aldığı lotların hacme oranıdır. Düşükse, işlemlerin çoğu aynı kurumların içinde dönmüştür; yüksekse paylar bir grup kurumdan ötekine geçmiştir.
- **İlk 5 alıcının (satıcının) payı**, el değiştiren lotların ne kadarının beş kurumda toplandığını gösterir.
- **Ortalama alış / satış fiyatı**, kurumun dönemdeki alışlarının (satışlarının) tutarının lota bölümüdür.
- **Dönem toplamı günlerin toplamıdır.** Bir kurum pazartesi alıp cuma sattıysa haftalık net'i sıfıra yakın çıkar; günlük tabloda ikisi de görünür.
- "Tek kurumda toplanan" listeleri, dönemde günde ortalama 25 milyon liranın üzerinde işlem gören hisselerle sınırlıdır: az işlem gören bir hissede tek bir emir de listeyi doldururdu.

**Getiri sınaması yapıldı** ([akd_sinyalleri.md](akd_sinyalleri.md); 70 ay, 2021-01 – 2026-10). "Şu kurum alıyorsa yükselir" türü okumaların hiçbiri sınamayı geçmedi: alımın birkaç kurumda toplanması, alan kurumların kalabalık olması, Bank of America'nın, yabancı sermayeli kurumların ya da Midas'ın net alımı sonraki ayın getirisi hakkında bir şey söylemiyor. Bilgi taşıyan tek şey kimin aldığı değil, hacmin ne kadarının kurumlar arasında el değiştirdiği: bir ayda bu oranı %2'nin altında kalan hisseler sonraki 20 işlem gününde ortalamanın %1,9 gerisinde kaldı (t = −3,3). Bu da bir "al" sinyali değil, bir uyarı işareti; oynaklık ve takastaki fon payı hesaba katılınca zayıflıyor ve model sepetine katkısı yok.

## Veri nereden geliyor

Takas verisinin geldiği girişsiz WebSocket (bkz. [takas_sinyalleri.md](takas_sinyalleri.md) ve `pipeline/finsent/takas.py`). Bağlantı başına tek metin komutu, tek JSON yanıt:

| Komut | Yanıt |
|---|---|
| `akdk,YKR,20261127/to/20261127` | Bir kurumun o günkü işlemleri, araç başına bir satır: `code` (`ASELS.E.BIST`), `tba` / `tsa` alınan ve satılan lot, `tbv` / `tsv` tutarları. |
| `akdh,ASELS,20261127/to/20261127` | Bir hissenin o günkü dağılımı, kurum başına bir satır (`KVY.B`). |

- **Tarih aralığı verilirse yanıt aralığın toplamıdır**, gün gün değil. Bu yüzden günler tek tek istenir ve dönem toplamları yerelde hesaplanır. Aynı özellik geçmişi ucuza getirir: bir kurumun bir ayı tek istekle alınır (aşağıda "Aylık toplamlar").
- **Bir gün, kurum kurum istenir** (yaklaşık 90 istek, sonraki günlerde 55–60), hisse hisse değil (630 istek): aynı tablo, yedide bir bağlantı. O gün pay işlemi olmayan kurum boş yanıt verir; beş gün üst üste boş yanıt veren kurum sonraki günlerde ilk turda sorulmaz.
- Yalnızca pay senetleri (`.E.BIST`) saklanır. Varantlar, fon payları ve rüçhan hakları alınmaz; ham yanıtlar saklanmaz.
- İşlem günü olmayan gün `{}` döner.

**Kurallar** (takas modülününkiler; veri başkasının ücretsiz hizmeti): dürüst User-Agent, giriş yapılmaz, hiçbir koruma aşılmaz; istekler aralıklıdır (varsayılan 0,5 sn, en çok iki bağlantı); yanıtlanan her (gün, kurum) kaydedilir ve bir daha sorulmaz; art arda 15 hata olursa iş durur.

**Yalnızca bitmiş seanslar istenir.** Kaynak, gün içindeki canlı veri için `{"needLicence": true}` yanıtını veriyor. Günün tablosu kapanış seansı bittikten sonra (İstanbul saatiyle 18:45) istenir; bu yanıt gelirse iş orada durur, yeniden denenmez, başka bir yoldan da istenmez. Kaynak aynı akşam da lisans isterse (bir işlem gününde henüz denenmedi) o gün, son beş işlem gününe bakan ertesi günkü çalışmada alınır.

### Tablo kendini doğrular

Alınan her lotu biri satmıştır: bir hissede kurumların alış lotlarının toplamı satış lotlarının toplamına eşit olmalıdır. Bir günün tablosu alındıktan sonra her hisse için bu denetlenir.

- Dengesiz bir hisse çıkarsa hissenin kendi dağılımı (`akdh`) sorulur. Orada, henüz sorulmamış bir kurum görünüyorsa o kurum da sorulur (kurum listesinde olmayan üyeler böyle bulunur).
- Bir kurumun yanıtı bir hisseyi yanlış sayıyorsa (görüldü: 9 Kasım 2026'da bir kurumun yanıtında bir hisse iki kat sayılmıştı) hissenin kendi tablosu, o da dengeliyse, o hissenin satırlarının yerini alır.
- Yine de dengelenmeyen hisse olursa gün "dengesiz hisse var" diye kaydedilir, gizlenmez; bir sonraki çalışmada yeniden bakılır.

### Aylık toplamlar (geçmiş için)

Getiri sınaması yıllarca geçmiş ister; gün gün çekmek yılda yaklaşık 15.000 istek demektir. Kaynak bir aralığın toplamını tek yanıtta verdiği için ay, kurum başına tek istekle alınır (`akdk,YKR,20261001/to/20261031`): ayda 60–96 istek, 40–60 saniye.

- Günlük çekimle aynı kod, aynı denetim: her hissede ayın alış lotu satış lotuna eşit olmalı; dengesiz hissede hissenin kendi aylık tablosu sorulur.
- Yalnızca **bitmiş aylar** istenir (ayın son günü bugünden önceyse); içinde canlı seans olan ay istenmez.
- Kendi tablolarında saklanır (`month_trade`, `month_asked`, `month`); günlük tablolara dokunmaz. Arayüz bunları kullanmaz; yalnızca çalışma betiği (`scripts/akd_study.py`) okur.
- Uzun çekim, günlük geçmiş çekimi gibi kaynağı tutar: sürerken günlük `takas` ve `akd` görevleri bekler.

### Fiyat verisiyle karşılaştırma

Aracı kurum dağılımındaki toplam lot, borsadaki işlem hacminin kendisidir; bu yüzden fiyat verisindeki (Yahoo) hacmi sınamak için bağımsız bir ölçüdür. 28 Ağustos – 27 Kasım 2026 arasındaki 40.656 hisse-günde:

- **40.311'inde (%99,15) lot sayısı birebir aynı.**
- 215 hisse-günde (23 hisse) fiyat verisindeki hacim, işlem gören lotun sabit bir katı: sonradan bölünen ya da bedelsiz veren hisselerde Yahoo geçmiş hacmi yeniden ölçekliyor. Tutar olarak tutarlı.
- **130 hisse-günde fiyat verisi yanlış.** 91'inde hacim 0 görünüyor (DUNYH 65 günün hepsinde, SASA 25, USHOL 1); 39'unda tam 2³⁰ (1.073.741.824) lot eksik (SASA 27, ISCTR 4, CANTE, HEKTS, KTLEV 2'şer, HEDEF, PEKGY 1'er). Günde bir milyar lotu aşan hisselerde Yahoo'nun hacim alanı başa dönüyor. Bu 130 hisse-günde 488 mr ₺ işlem görmüş, fiyat verisi 56 mr ₺ gösteriyor.
- Etkisi: SASA'nın 60 günlük ortanca işlem hacmi gerçekte günde 2,9 mr ₺ (13. sıra), fiyat verisinde 0,28 mr ₺ (61. sıra); DUNYH gerçekte en çok işlem gören 200 hissenin içinde (180. sıra), fiyat verisinde hacmi olmadığı için model evreninin dışında. **Henüz düzeltilmedi**: fiyat verisindeki hacmi bu depodan onarmak ayrı bir iş (bkz. "Sıradaki işler").

### Lisans

Bu veriler, takas gibi, lisanslı piyasa verisidir; site yeniden yayımlıyor. Kişisel araştırma için bu istek hızında kullanılıyor. **Ürün olarak satılacak bir uygulamada kendi veri lisansı gerekir.** Veri herkese açık veri sürümüne konmaz; depoda yalnızca kod vardır.

## Kapsam (2026-11-30)

- **65 işlem günü:** 28 Ağustos – 27 Kasım 2026 (29 Ekim tatil). 628 hisse, 61 kurum, 1,54 milyon satır; yerel depo 203 MB (günde yaklaşık 3 MB büyür).
- **4.012 istek** (ilk beş gün 91–92, sonrasında günde ortanca 60); 65 gün yaklaşık 40 dakikada, 0,5 saniye aralıkla alındı.
- **Bütün günler dengeli:** her hissede alış lotu satış lotuna eşit. Denetim yolda kurum listesinde olmayan beş üye kodu buldu (`ALM`, `ANC`, `BLS`, `TVM`, `XRM`) ve iki hissede bir kurumun yanıtındaki yanlış sayımı hissenin kendi tablosuyla düzeltti (9 Kasım JANTS, 18 Eylül KPEKS).
- **Çapraz denetim:** bir kurumun Ekim 2026 toplamı tek istekle alındı (aralık toplamı); saklanan günlerin toplamı 628 hissenin 628'inde aynı çıktı. Ayın bütünü böyle alındığında (60 kurum) 31.215 satırın hepsi 21 günün toplamıyla aynı.
- **Aylık toplamlar:** 70 ay (2021-01 – 2026-10), 1.803.561 satır, 70 kurum kodu, 636 hisse; 4.762 istek, yaklaşık 50 dakika. Ayda 400 (2021 başı) ile 628 hisse, 52–61 kurum. **Bütün aylar dengeli**; denetim üç ayda (2023-05, 2023-08, 2025-06) ilk turda sorulmamış birer kurumu buldu. Yerel depo 298 MB oldu.
- **Günlük hacim:** ortanca 154,9 mr ₺ (en az 59,4, en çok 412,4).
- **İşlem payı en yüksek kurumlar** (üç ayda, alış ve satışların toplamında): Yapı Kredi Yatırım %16,7, Bank of America %14,9, Ak Yatırım %8,2, İş Yatırım %8,2, Tacirler %4,9, Midas %4,0, QNB %3,6, Ziraat %3,1.
- **Adı bilinmeyen kodlar:** yukarıdaki beş kodun adı kurum listesinde yok; arayüzde kodlarıyla görünürler. Dördünün işlem payı toplam %1,4 (`BLS` %0,75, `ANC` %0,26, `ALM` %0,24, `TVM` %0,14); `XRM` birkaç lotluk satışlardan ibaret.

## Komutlar

```
finsent akd-update                        # eksik bitmiş seansları çek (son 5 işlem günü), sonra MySQL'i yenile
finsent akd-backfill --start 2026-08-28 --end 2026-11-26   # bir aralığın bütün seansları; kaldığı yerden sürer
finsent akd-load                          # MySQL'deki üç tabloyu yerel depodan yeniden kur
finsent akd-months --start 2021-01 --end 2026-10            # her ayı kurum başına tek toplam olarak al (çalışma için); kaldığı yerden sürer
finsent akd-status
python scripts/akd_study.py --end 2026-11-27 --save         # sinyal çalışması; sonucu AKD sayfasındaki tabloya yazar
```

Günlük akışta `akd` görevi zincirin sonundadır (`takas` → `funds` → `akd`): aynı kaynağı kullanan görevler sırayla çalışır. Uzun bir geçmiş çekimi sürerken günlük görevler bekler (`akd.backfill.lock`, `takas.backfill.lock`).

Yerel depo `data/market/akd.db` (SQLite): `trade` (gün × hisse × kurum), `asked` (yanıtlanan her gün × kurum), `day` (tam alınan günler ve dengesiz hisse sayısı), `closed` (işlem olmayan hafta içi günler); aylık toplamlar için aynı üçlü: `month_trade`, `month_asked`, `month`. MySQL'de `akd_flows` (hisse × dönem × kurum), `akd_daily` (hisse × gün özeti), `akd_windows` (dönemlerin kapsadığı günler); her yüklemede yerel deponun kopyası olarak yeniden kurulur.


## Sıradaki işler

- **Fiyat verisindeki hacmi onarmak.** 130 hisse-günde Yahoo'nun hacmi yanlış (yukarıda); bu depodaki günlük toplam doğru değeri veriyor. Günlük deponun başladığı 28 Ağustos 2026'dan öncesi için (fiyat verisinin Yahoo'dan geldiği 22 Kasım 2025'ten itibaren) aylık toplamlar hangi hisse-ayların bozuk olduğunu gösteriyor; o hisselerin günleri `akdh` ile tek tek alınabilir.
- ~~Kasım 2026 ve sonraki aylar~~ **(yapıldı, 30 Kasım 2026):** bir ay, son seansı saklandığında seanslarının toplamından kendiliğinden yazılır (`akd.complete_months`; kaynağa istek gitmez) ve veri akışındaki `akd_study` görevi iki çalışma betiğini o zaman yeniden koşturur. Kasım 2026 böyle eklendi. Günlük deponun kapsamadığı bir ay için `finsent akd-months` hâlâ geçerli.
- **Günlük sinyaller.** 65 günlük ön bakış bir şey göstermedi; sınamak için bir iki yıllık günlük geçmiş (yılda yaklaşık 15.000 istek) ve tavan/taban kilitlerini işleyen benzetimci gerekir.
- ~~Kodu değişen hisseler~~ **(yapıldı, 30 Kasım 2026):** kaynak üç hisseyi geçmişte de bugünkü koduyla veriyor (TRALT, TRMET, TRENJ; fiyat verisinde Kasım 2025'e kadar KOZAL, KOZAA, IPEKE), birini o günkü koduyla (Temmuz 2025'e kadar PEHOL; fiyat verisinde baştan beri TEHOL). Çalışmada iki taraf bugünkü kodda birleştiriliyor (`akd.PRICE_RENAMES`, `akd.SOURCE_RENAMES`); üç hissenin 2021–2025 ay sonu takas kayıtları da alındı. Uygulamanın sayfaları (son 63 seans) bundan etkilenmiyordu.
- **28 Ağustos'tan eski günler** (`finsent akd-backfill`): yılda yaklaşık 15.000 istek ve 780 MB.
- **Adı bilinmeyen üye kodlarının adları.** Son 63 seansta işlem yapan 20 kodun adı kurum listesinde yok (ALM, ALQ, ANC, AXM, BLS, BSK, DET, DMD, ERM, FBY, GMK, KVP, MBS, PPR, TEB, TVM, VMD, XRM, YTM ve "diğer" toplamı); sayfalarda kodlarıyla görünüyorlar. Adlar tahminle değil, Borsa İstanbul'un üye listesinden alınmalı.
- **Varantlar ve fon payları** alınmıyor; yanıtlarda var.
