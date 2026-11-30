# Aracı kurum dağılımı: kim aldı, kim sattı?

> Not, 2026-11-29. Kod: `pipeline/finsent/akd.py`, `backend/src/Controllers/AkdController.php`, `backend/public/assets/akd.js`.
> Bilgi amaçlıdır. Yatırım tavsiyesi değildir.

## Ne gösteriyor

Her hisse ve her işlem günü için: borsa üyesi her aracı kurumun o hissede kaç lot aldığı, kaç lot sattığı ve bunların tutarı. Uygulama bunu son 1 gün, 1 hafta (5 işlem günü), 1 ay (21) ve 3 ay (63) için toplar.

- **Hisse sayfası**, "Aracı kurum dağılımı: kim aldı, kim sattı?" kartı: dönemin hacmi, kurumlar arasında el değiştiren lotların payı, en çok net alan ve net satan kurumlar (net lot, net tutar, ortalama alış ya da satış fiyatı, el değiştiren lotlardaki payı) ve gün gün en çok alan ile en çok satan kurum.
- **AKD sayfası** (`#/akd`): en büyük net alımlar ve satışlar (kurum × hisse), alımı ya da satışı tek kurumda toplanan hisseler, kurumların dönemdeki alış, satış ve net tutarı.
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

**Bu veriyle yapılmış bir getiri sınaması yok.** "Şu kurum alıyorsa yükselir" türü bir çıkarımın kanıtı burada yoktur. Takas için yapılan çalışmada pay *değişimleri* sonraki getiriyi öngörmedi ([takas_sinyalleri.md](takas_sinyalleri.md)); aynı sınama bu veriyle de yapılmadan bir sinyal gibi kullanılmamalıdır.

## Veri nereden geliyor

Takas verisinin geldiği girişsiz WebSocket (bkz. [takas_sinyalleri.md](takas_sinyalleri.md) ve `pipeline/finsent/takas.py`). Bağlantı başına tek metin komutu, tek JSON yanıt:

| Komut | Yanıt |
|---|---|
| `akdk,YKR,20261127/to/20261127` | Bir kurumun o günkü işlemleri, araç başına bir satır: `code` (`ASELS.E.BIST`), `tba` / `tsa` alınan ve satılan lot, `tbv` / `tsv` tutarları. |
| `akdh,ASELS,20261127/to/20261127` | Bir hissenin o günkü dağılımı, kurum başına bir satır (`KVY.B`). |

- **Tarih aralığı verilirse yanıt aralığın toplamıdır**, gün gün değil. Bu yüzden günler tek tek istenir ve dönem toplamları yerelde hesaplanır.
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

### Lisans

Bu veriler, takas gibi, lisanslı piyasa verisidir; site yeniden yayımlıyor. Kişisel araştırma için bu istek hızında kullanılıyor. **Ürün olarak satılacak bir uygulamada kendi veri lisansı gerekir.** Veri herkese açık veri sürümüne konmaz; depoda yalnızca kod vardır.

## Kapsam (2026-11-29)

- **65 işlem günü:** 28 Ağustos – 27 Kasım 2026 (29 Ekim tatil). 628 hisse, 61 kurum, 1,54 milyon satır; yerel depo 203 MB (günde yaklaşık 3 MB büyür).
- **4.012 istek** (ilk beş gün 91–92, sonrasında günde ortanca 60); 65 gün yaklaşık 40 dakikada, 0,5 saniye aralıkla alındı.
- **Bütün günler dengeli:** her hissede alış lotu satış lotuna eşit. Denetim yolda kurum listesinde olmayan beş üye kodu buldu (`ALM`, `ANC`, `BLS`, `TVM`, `XRM`) ve iki hissede bir kurumun yanıtındaki yanlış sayımı hissenin kendi tablosuyla düzeltti (9 Kasım JANTS, 18 Eylül KPEKS).
- **Çapraz denetim:** bir kurumun Ekim 2026 toplamı tek istekle alındı (aralık toplamı); saklanan 22 günün toplamı 628 hissenin 628'inde aynı çıktı.
- **Günlük hacim:** ortanca 154,9 mr ₺ (en az 59,4, en çok 412,4).
- **İşlem payı en yüksek kurumlar** (üç ayda, alış ve satışların toplamında): Yapı Kredi Yatırım %16,7, Bank of America %14,9, Ak Yatırım %8,2, İş Yatırım %8,2, Tacirler %4,9, Midas %4,0, QNB %3,6, Ziraat %3,1.
- **Adı bilinmeyen kodlar:** yukarıdaki beş kodun adı kurum listesinde yok; arayüzde kodlarıyla görünürler. Dördünün işlem payı toplam %1,4 (`BLS` %0,75, `ANC` %0,26, `ALM` %0,24, `TVM` %0,14); `XRM` birkaç lotluk satışlardan ibaret.

## Komutlar

```
finsent akd-update                        # eksik bitmiş seansları çek (son 5 işlem günü), sonra MySQL'i yenile
finsent akd-backfill --start 2026-08-28 --end 2026-11-26   # bir aralığın bütün seansları; kaldığı yerden sürer
finsent akd-load                          # MySQL'deki üç tabloyu yerel depodan yeniden kur
finsent akd-status
```

Günlük akışta `akd` görevi zincirin sonundadır (`takas` → `funds` → `akd`): aynı kaynağı kullanan görevler sırayla çalışır. Uzun bir geçmiş çekimi sürerken günlük görevler bekler (`akd.backfill.lock`, `takas.backfill.lock`).

Yerel depo `data/market/akd.db` (SQLite): `trade` (gün × hisse × kurum), `asked` (yanıtlanan her gün × kurum), `day` (tam alınan günler ve dengesiz hisse sayısı), `closed` (işlem olmayan hafta içi günler). MySQL'de `akd_flows` (hisse × dönem × kurum), `akd_daily` (hisse × gün özeti), `akd_windows` (dönemlerin kapsadığı günler); her yüklemede yerel deponun kopyası olarak yeniden kurulur.


## Sıradaki işler

- **Getiri sınaması.** Kaynak bir tarih aralığının toplamını tek yanıtta verdiği için, kurum başına ayda bir istekle 2021'den beri aylık net akışlar alınabilir (yaklaşık 60 kurum × 71 ay ≈ 4.300 istek, bir saat kadar; Ekim 2026 için denendi). Takas çalışmasındaki yöntemle sınanabilir: sinyaller baştan belirlenir, sonraki 20 işlem gününün getirisine bakılır, maliyet düşülür, yıl yıl ayrı raporlanır.
- **28 Ağustos'tan eski günler** (`finsent akd-backfill`): yılda yaklaşık 15.000 istek ve 780 MB.
- **Adı bilinmeyen dört üye kodunun adları.**
- **Varantlar ve fon payları** alınmıyor; yanıtlarda var.
