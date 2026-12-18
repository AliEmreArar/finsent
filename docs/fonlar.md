# Fonlar: hangi fon neyi tutuyor?

> Not, 2026-11-29. Kod: `pipeline/finsent/funds.py`, `fund_reports.py`, `fund_ocr.py`, `backend/src/Controllers/FundController.php`, `backend/public/assets/funds.js`.
> Bilgi amaçlıdır. Yatırım tavsiyesi değildir.

## Ne gösteriyor

- **Fonlar sayfası** (`#/fonlar`): portföyü okunan ve raporu güncel olan fonların toplamı; fonların en çok tuttuğu hisseler; **fonların son iki rapor arasında artırdığı ve azalttığı hisseler**; tek bir fonun bir hissenin takasında en büyük paya sahip olduğu pozisyonlar; hacmine göre en büyük pozisyonlar; para girişi ve çıkışı en yüksek fonlar; aranabilir, sıralanabilir fon listesi; portföy yönetim şirketleri; **fon sepeti analizi**.
- **Fon sayfası** (`#/fonlar/KOD`): büyüklük, getiriler (1 ay … 1 yıl, türünün ortancasıyla yan yana), dönem sonu birim fiyatının seyri, **rapor geçmişi** (her raporun tarihi, büyüklüğü, birim fiyatı, hisse payı, net para girişi), risk özeti, portföydeki hisseler (ağırlık, tutar, lot, önceki rapora göre değişim, hacim karşılığı, takastaki payı), varlık dağılımı. Portföyü yoksa nedeni yazar (aşağıda "Rapor durumu").
- **Portföy şirketi sayfası** (`#/fonlar/sirket/…`): şirketin bütün fonları (kaçının portföyü okundu, okunmayanların nedeni) ve fonlarının birlikte tuttuğu hisseler. Şirketin güncel raporu yoksa fonlarının **son** raporları gösterilir ve hangi aydan olduğu yazar.
- **Hisse sayfası:** "Bu hisseyi tutan fonlar" kartı; altında, varsa, "rapor vermeyi bırakan fonların son raporlarında" bölümü (toplamlara katılmaz).
- **Asistan (Grok):** fon sayfalarındayken bağlamı görür (açık olan fon, şirket, kurduğun fon sepeti). Araçları: `get_fund`, `search_funds`, `get_fund_holders`, `get_fund_company`, `analyze_fund_basket`, `funds_overview`. Sayfalardaki "Grok'a sor" düğmeleri hazır soruyu panele gönderir.

## Veri nereden geliyor

| Ne | Kaynak | Sıklık |
|---|---|---|
| Fonun elindeki hisseler, büyüklüğü, birim fiyatı, para girişi ve çıkışı | Fonun KAP'a bildirdiği **Portföy Dağılım Raporu** (PDF eki) | Ayda bir, izleyen ayın ilk günlerinde. Serbest fonlar haftalık bildirir (aşağıda "Rapor tarihi"). |
| Getiriler (1 ay … 5 yıl), fon türü, risk değeri | TEFAS'ın herkese açık "Fon Getirileri" sayfası (tek istek, 2.135 fon) | Her akşam |
| Hissenin tipik günlük işlem hacmi, kapanış fiyatı | Uygulamanın fiyat verisi (hacim: son 60 işlem gününün ortancası) | |
| Hissenin saklamadaki toplam lotu, yatırım fonları satırının payı | Takas verisi: rapor tarihindeki (ya da ondan önceki son) görüntü | Rapor yüklenince |

Kurallar, öteki kaynaklarla aynı: dürüst User-Agent, istekler arasında bekleme (KAP için 3 sn), her yanıt saklanır ve bir daha istenmez. KAP hız sınırı (429) verirse istemci bekler; üst üste verirse iş durur ve kaldığı yerden sonra sürer.

- **TEFAS'ın `/api/` yolu `robots.txt` ile otomatik erişime kapalı; kullanılmıyor.** Yalnızca izin verilen herkese açık sayfa okunuyor. Bu yüzden fonların günlük fiyat geçmişi yok; fiyat seyri raporlardaki dönem sonu fiyatlarından oluşur.
- KAP'ın rapor **listesi gün gün** alınır ve her gün bir kez kaydedilir (`listed_day`); bir ayın raporları için o ayın son cumasının ertesi gününden izleyen ayın 14'üne kadarki günlere bakılır.
- Bir bildirimde iki PDF olabilir (rapor ve dönem içi alım-satım listeleri). İlk sayfası fonu tanıtan blokla açılan dosya rapordur; öteki alınmaz.
- İndirilen PDF'ler ve metinleri `data/market/funds.db` içinde saklanır; ayrıştırıcı değişince yeniden indirmeden okunur (`finsent funds-reparse`). Yeniden okuma önce bütün dosyaları okur, sonra depoyu tek adımda yazar: eski, daha gevşek ayrıştırıcının aldığı ama yenisinin reddettiği bir dosyadan geriye satır kalmaz.
- **Takas ay sonlarında yalnızca en çok işlem gören 300 hisse için duruyordu.** Fonların tuttuğu öteki hisselerin rapor tarihindeki takası `finsent funds-custody` ile tamamlanır. Bu adım olmadan "tek fonun takastaki payı" tam da en büyük olduğu küçük hisselerde boş kalıyordu.
- MySQL'deki beş fon tablosu her yüklemede yerel deponun birebir kopyası olarak yeniden kurulur (tek işlem; yükleme sürerken sayfalar eski hâli gösterir).

## Kapsam (Ağustos–Ekim 2026)

| | Ağustos 2026 | Eylül 2026 | Ekim 2026 |
|---|---|---|---|
| KAP'ta raporu listelenen fon | 1.239 | 1.076 | 1.144 |
| İndirilen bildirim | 678 (hisse tutabilecek türler) | 575 (hisse tutabilecek türler) | 1.144 (her tür) |
| Dosyası olan | 609 | 547 | 1.112 |
| **Okunan rapor** | **587** | **541** | **1.102** |
| – ay sonu tarihli / cuma tarihli | 546 / 41 | 358 / 183 | 848 / 254 |
| Dosyası gelip okunamayan fon | 22 | 9 | 13 |
| Rapor yerine muafiyet notu bildiren fon | 66 | 26 | 20 |
| Dosyasız ve açıklamasız bildirim | 3 | 2 | 12 |
| Bilerek indirilmeyen (hisse tutmayan tür) | 561 | 501 | – |
| Okunan fonların toplam büyüklüğü | 1.120,1 mr ₺ | 671,6 mr ₺ | 5.434,8 mr ₺ |
| BIST hisselerindeki tutar | 590,8 mr ₺ | 428,9 mr ₺ | 152,8 mr ₺ |
| – hisse tutan fon / hisse / pozisyon | 530 / 533 / 11.236 | 480 / 522 / 9.590 | 542 / 453 / 9.931 |
| Yabancı hisse tutan fon (tutar) | 119 (26,2 mr ₺) | 114 (21,3 mr ₺) | 163 (60,7 mr ₺) |

Üç ayda 2.310 dosya indirildi, **2.230 rapor** okundu (1.151 fon): 2.095'i düz metinden, 48'i ince okumayla, 87'si OCR ile. BIST pozisyonlarının 30.757'sinden 30.698'inde takastaki pay, 30.458'inde hacim karşılığı hesaplanabiliyor.

**Aylar birbiriyle doğrudan karşılaştırılmaz.** Ekim'in büyüklüğü para piyasası ve döviz serbest fonlarını da içerir (en büyükleri 100–210 mr ₺); Ağustos ve Eylül içermez. BIST hisselerindeki tutarın Ağustos'tan Ekim'e düşüşünün büyük kısmı, Ağustos ve Eylül'de raporu olup Ekim'de rapor vermeyen fonlardan gelir (aşağıda "Rapor vermeyi bırakan fonlar"); kalanı fiyat düşüşü ve fon çıkışıdır.

- **Ekim'de her fon türü indirildi**; para piyasası, borçlanma araçları, altın, döviz, yabancı ve fon sepeti fonlarının büyüklüğü ve varlık dağılımı da görünür. Ağustos ve Eylül'de yalnızca hisse tutabilecek türler (hisse senedi, değişken, katılım, karma, serbest) indirildi. Günlük akış artık her türü alır.
- Rapor **dönem sonunu** gösterir ve günler sonra yayımlanır. Fon o günden beri portföyünü değiştirmiş olabilir.
- Yalnızca hisse satırları kalem kalem okunuyor (BIST ve yabancı). Tahvil, repo, türev ve fon payları varlık dağılımında toplam olarak görünür.
- **Açığa satış ve ödünç alınan paylar** bazı serbest fonların raporunda ayrı bölümlerdedir; pozisyon sayılmaz, gösterilmez.
- **Hisse grubunda listelenen ama hisse olmayan kalemler** (borsa yatırım fonu payları, altın sertifikası) grup toplamına sayılır, hisse pozisyonu olarak gösterilmez. Ayrım ISIN'den yapılır (`funds.only_shares`): fon payının ISIN'i `TRY…`, sertifikanınki `TRX…` ile başlar; hisseninki `TRA…` / `TRE…` (İstanbul'da kote yabancı şirkette kendi ülkesinin koduyla). Bir kodu herhangi bir rapor böyle bir ISIN'le gösteriyorsa o kod, ISIN basmayan düzenlerde de hisse sayılmaz. Ekim raporlarında bu yolla 3,6 mr ₺'lik kalem ayrıldı (en büyüğü bir gümüş borsa yatırım fonu); hiçbir raporda ISIN'i görünmeyen üç küçük borsa yatırım fonu kodu hisse listesinde kalıyor (toplamı on milyon liranın altında).
- Emeklilik fonları yok (KAP'ta ayrı fon türü; aynı raporlar, eklenebilir).

### Rapor düzenleri

Her şirket raporu kendi yazılımının düzeninde basıyor. Düzen, başlıktan değil, raporun ilk bloğundaki ("FONU TANITICI BİLGİLER") etiketlerin yazılışından tanınır; başlıklar şirketten şirkete değişiyor, etiketler yazılımla geliyor. Altı düzen okunuyor (`fund_reports.py`):

| Düzen | Nasıl tanınır | Okunan rapor |
|---|---|---|
| 1. Saklama kuruluşunun şablonu | `A-)` etiketleri | 1.544 (10'u resimden, OCR ile) |
| 2. İkinci muhasebe sistemi | `1-` başlığı altında `A.` etiketleri; Türkçe ya da İngilizce sayı biçimi | 234 |
| 3. Üçüncü | başlık "YATIRIM FONLARI PORTFÖY DAĞILIM RAPORU" ve "Rapor Dönemi"; fon kodu dosyada yok | 136 |
| 4. Dördüncü | romen `I-` etiketleri, "… RAPORUDUR." başlığı; fon kodu dosyada yok | 151 |
| 5. Beşinci | `A - ` etiketleri; aylık baskısı çizgili tablo, haftalığı numaralı satırlar | 88 |
| 6. Resim düzeni | `A-FONUN ADI` (iki nokta yok); sayfalar resim | 77 |

Bir dosya üç yoldan okunabilir; sırayla denenir:

1. **Düz okuma:** PDF'in metni.
2. **İnce okuma** (düz okuma ayrışmaz ya da sağlamadan geçmezse): 2–5 puntoluk baskılarda satırlar varsayılan satır aralığından sık olduğu için komşu satırlar harf harf birbirine karışıyor; satır aralığı sayfanın yazı boyutundan hesaplanır. Çizgili tablolarda (beşinci düzen) hücreler çizgilerden okunur.
3. **OCR** (dosyada hiç metin yoksa): birkaç şirket raporunu sayfa resmi olarak yüklüyor. Bunlar RapidOCR ile okunur (`fund_ocr.py`; açık kaynak, isteğe bağlı bağımlılık: `pip install finsent[ocr]`). Sayfa başına 15–60 saniye sürdüğü için ayrı bir toplu adımdır (`finsent funds-ocr`), indirme sırasında yapılmaz. Tablonun satırları çizgilerden ayrılır: adı üç satıra yayılan bir hücre kendi satırında kalır.

### Okuma nasıl doğrulanıyor

Okunan bir rapor, kendi içinde tutarlı değilse **okunmamış** sayılır; eksik ya da yanlış satırla yüklenmez.

- **Grup toplamı:** hisse satırlarının tutarları, raporun o grup için bastığı toplamı tutmalı (binde beş pay). Bozuk baskıda kaybolan bir satır böyle yakalanır. Bu denetim eklenince, daha önce "okundu" sayılan yaklaşık 40 Ekim raporunda sessizce eksik kalan satırlar ortaya çıktı ve tamamlandı.
- **Satırın kendisi:** lot × günün birim değeri = toplam tutar. Tutarı doğru ama lotu yanlış okunmuş bir satır grup toplamından geçerdi; buradan geçmez. (Beşinci düzende sütununa sığmayan sekiz haneli lotların ilk hanesi yandaki hücreye taşıyordu; bu denetimle bulundu, taşan hane geri eklenir.)
- **Numaralı satırlar** (beşinci düzenin haftalık baskısı): numaralar ardışık olmalı.
- **Resimden okunan raporlar** için daha sıkı: **fon toplam değeri = pay sayısı × birim fiyat** olmalı (baskının yuvarlaması kadar pay), tutarların ve lotların toplamı kuruşu kuruşuna tutmalı, geniş tabloda her satır kendi içinde tutmalı, her hisse kodu bilinen bir BIST kodu olmalı. İlk sağlama, ilk bloğu OCR'da tek satıra akmış ve fon büyüklüğü tam 1 milyar lira okunmuş bir raporu yakaladı. Resimde kodu çıkmayan satırın kodu, başka raporların aynı ISIN için gösterdiği koddan bulunur. OCR'ın ikiye böldüğü sayılar birleştirilir; iki kez okunan bir rakam onarılmaz, rapor okunmamış kalır. **Yabancı hisseler** bu düzende D grubunda ("D.Yab.Ser.Piy.Araçları") yabancı tahvil ve fonlarla birlikte, kendilerine ait bir toplamı olmadan basılıyor ve resimden yalnızca A grubu ("A.Pay") ayrıştırılıyor; OCR da ilk grup toplamının sayfasında duruyor. Varlık dağılımında yabancı hisse ("Hisse Senedi.YABANCI") gösteren rapor, tablosu sonuna kadar okunmuş ve D grubu olmadan grup toplamları portföy değerini kuruşu kuruşuna tutmuyorsa okunmamış sayılır (yoksa yabancı hisseleri sessizce düşerdi).
- **Saklama şablonu resim olarak yüklenmişse** (birkaç şirket; `_custodian_picture`): OCR etiketlerin iki noktasını düşürüyor, harf karıştırıyor ("Sayısl", "0-)Yatırım Fonu") ve ondalık virgülü nokta okuyabiliyor. Satırlar şablonun bilinen baskısına geri çevrilir (etiketler ve varlık sınıfları şablonun kendi yazımıyla; bu düzende tutarlar iki, fiyatlar altı ondalıklıdır, son ayraç ondalık ayracıdır). Okunanlardan şunlar istenir: **fon toplam değeri = pay sayısı × birim fiyat**, hisse satırlarının lot ve tutar toplamları grup toplamını kuruşu kuruşuna tutmalı, portföydeki ve fon değerindeki payları da grup toplamı satırının yüzdelerini (her satırın yuvarlaması kadar payla) tutmalı, her satırda lot × birim değer = tutar, her BIST kodu bilinen bir kod olmalı; grup toplamına sayılan ama kodu çıkmayan satır (OCR'ın "AL TIN" diye böldüğü altın sertifikası) da raporu okunmamış bırakır (metin baskısında fon payı ve sertifika bu grupta basılır ve dışarıda bırakılır; resimde bunun kanıtı yok). OCR'ın düşürdüğü eksi işareti lotta ve yüzdelerde satırın tutarından geri konur (ikisinin de işareti tutarınkidir). Dönem getirisi yalnızca iki birim fiyatın verdiği getiriyle aynıysa tutulur. Şirket adı, ihraççı adı ve ISIN resimden alınmaz (yanlış okunan bir harf şirketin yazımı olurdu).
- **Fiyat uyumu** (`look_through`): raporun birim fiyatları, rapor tarihindeki piyasa kapanışlarıyla karşılaştırılır. Çoğu tutmuyorsa raporun tarihi yanlış okunmuş demektir; günlükte uyarı olarak yazılır (`misdated`). Aşağıdaki tarih kuralı ve lot düzeltmesi bu karşılaştırmadan çıktı.

### Okunamayanlar

Üç ayda 2.310 dosyanın **44'ü** okunamıyor (Ağustos 22, Eylül 9, Ekim 13 fon). Hepsi nedeniyle kayıtlı:

**Resim dosyaları (23):** EMAA Blue 9, Nurol 8, Strateji 2, Piramit 2, İş 1, Albaraka 1.
- 8 dosyada lotların toplamı raporun toplamını tutmuyor: OCR bir satırı kaçırmış ya da bir rakamı yanlış okumuş.
- 7 dosyada rapor hisse tuttuğunu söylüyor ama hisse tablosu okunamıyor.
- 5 dosyada fon değeri, pay sayısı ve birim fiyat birbirini tutmuyor (ilk blok OCR'da tek satıra akmış).
- 3 dosyada fon toplam değeri ya da tablonun toplam satırı okunamıyor, ya da bir satır kendi içinde tutmuyor.

**Metin dosyaları (21):**
- 6: Aktif Portföy'ün 34. hafta bildirimlerine eklenen dosya portföy dağılım raporu değil (muhasebe yazılımının günlük rapor çıktısı).
- 6: hisse satırlarının toplamı raporun grup toplamını tutmuyor (baskıda bir satır kayıp; Global MD, Ata, Hedef, Re-Pie, Tuna, Garanti).
- 4: Global MD'nin baskısında harfler üst üste; satırlar hisse koduyla eşleşmiyor.
- 3: hisse tablosu ayrı bir biçimde basılmış, okunamıyor (Garanti 2, Yapı Kredi 1).
- 1: bildirime başka fonun dosyası eklenmiş (Rota: RPT bildiriminde RRA'nın raporu).
- 1: fon toplam değeri okunamıyor (Garanti).

**Kasım 2026 (2026-12-15).** 1.128 dosyanın 1.118'i okunuyor. Bu ay çıkan baskılar ve okunuşları:
- Bir şirket sayfalarına "Kurum İçi Sınırsız Kullanım / Kişisel Veri Değil" damgasını ilk başlığın hizasında basıyor; ikisi harf harf karışıyor. Başlık ilk kelimelerinden tanınır, düzeni alttaki etiket söyler.
- Beşinci düzeni saklama şablonunun etiketleriyle ("D - TOPLAM DEĞER/NET VARLIK DEĞERİ", "E - KATILMA PAYI SAYISI") basan bir şirket.
- İkinci düzenin bir baskısı birim değer sütununa ve tutarın başına boşluk karakterleri seriyor; ikisi harf harf çıkıyor ("5 9 . 4 5 1 ,783,500.00"). Birim değer iki ondalıklı: ondan sonraki haneler tutarın başıdır. Aynı baskıda nominal satın alma fiyatına yapışabiliyor ("64.001,436.00").
- Sayfaya sığmayan ikinci düzen tablosu: satırlar repo sütunlarında bitiyor, son sütunlar dosyanın sonunda yalnız rakamlardan oluşan satırlar olarak geliyor. İki yarı birebir eşleşirse birleştirilir; liralık hisse satırı lot × birim değer = tutar şartını sağlamalı.
- Saklama şablonunda kod kendi satırında (para birimi satırı ile rakamlar arasında; yalnızca bilinen bir BIST kodu), yabancı fonun "KOD - AD" hücresi rakamların altında; ISIN taşıyan ihraççı satırı bir üstteki satıra aittir ve kod olarak alınmaz (önceden bir satır sessizce yanlış koda yazılıyordu). Grup toplamına yapışık birden çok yüzde tek tek ayrılır.
- Dördüncü düzende yabancı hisse kendi borsasının koduyla ("MU", "V US", "AAPL.O", "MOGa.N"); önceden bunlar sessizce düşüyordu (12 rapor). Dördüncü düzenin hisse grupları artık basılan "TOPLAM" satırını tutmalı.
- Resim düzeni: hisse grubu olmayan tablo (varlık listesindeki "Hisse Senedi" fon payı) yalnızca grup toplamları portföy değerini kuruşu kuruşuna tutuyorsa "hisse tablosu yok" sayılır; varlık listesinde yabancı hisse olan rapor da ancak tablosu D grubu olmadan böyle tutuyorsa okunur (yabancı hisseler D grubunda, resimden okunmuyor); OCR'ın karıştırdığı ayraçlar ("2.203,300.00") düzeltilir. Sayfalar artık 300 dpi'da okunur (144 dpi resimler 216 dpi'da okununca dar sütunlarda rakam bölünüp çiftleniyordu); eski çözünürlükle okunmuş dosyalar `finsent funds-ocr --again IDX ...` ile yeniden okunur.
- Resim olarak gelen saklama şablonunda ilk blok (aralarında çizgi yok) tek satıra akıyor: önce yedi etiket, sonra değerler. Fon değeri ile pay sayısı, ardışık iki ondalıklı tutar ve üç ondalıklı sayı olarak alınır ve fiyatla tutmalıdır.

Okunamayan 10 dosya:
- 7 resim raporu yabancı hisse tutuyor (D grubu; resimden okunmuyor, OCR metni çoğunda D grubuna ulaşmıyor): MOZ, CKF (fon değerinin ~%32'si), SGK (ortalama %68,84), TVE, AN1, SVB, EGR. AN1, SGK ve TVE önceki okumada yalnızca A grubuyla "okundu" sayılıyordu; şimdi okunmamış ve ek yükleme sunumdaki Kasım satırlarını kaldırıyor (aşağıda).
- PIR: hisse grubundaki tek satır altın sertifikası ("ALTIN", ISIN TRX…); OCR "AL TIN" diye bölmüş, kodu bilinen bir BIST kodu değil.
- EPI (OCR bir satırın kodunu hiç vermemiş ve ISIN'i yanlış okumuş), GNH (iki satır PDF metninde birbirine karışık; düz ve ince okumada da).

**Okunmayan rapor sunumdan da çıkar** (`funds.drop_unread`): ek yükleme (`load_months`) bir fonun bir ayına ait dosyayı depoda tutup artık okuyamıyorsa ve o ay için başka raporu yoksa, o fon-ayın sunum satırlarını (`fund_monthly`, `fund_holdings`, `fund_assets`) siler; fonun en yeni raporu o aysa rapor sütunları boşalır ve durumu `unread` olur (sonuçta `withdrawn`). Deposunun ayın fonlarının %80'inden azını tuttuğu ay (`kept`) yazılmadığı gibi bundan da muaftır; dosyası depoda olmayan fonun satırlarına dokunulmaz.

**Dosyasız bildirimler (141):** 123'ünün açıklamasında muafiyet notu var (aşağıda "Muafiyet"); 18'i dosyasız ve açıklamasız.

Bunlar `failed` tablosuna nedenleriyle yazılır, sayılır ve gizlenmez.

## Rapor tarihi

- Aylık rapor ayın son gününü gösterir.
- **Serbest fonlar haftalık bildirir.** Bir ayın kapanışı olarak ayın **son cumasıyla biten hafta** alınır; izleyen aya sarkan hafta o ayın ilk haftasıdır. Hangi hafta numarasının o haftaya denk geldiği hesaplanmaz, KAP listesinden okunur (o cumadan sonraki günlerde en çok bildirilen hafta).
- Dosya iki tarih basıyorsa (ör. `26/10/2026 - 30/10/2026`) o esas alınır; hafta sonuna uzanan aralık cumaya çekilir.
- **Aylık bildirim listelendiği ayın raporu olmalı; hiçbir rapor bildirildiği günden sonraki bir güne ait olamaz.** KAP'ın aylık diye listelediği bir dosya bildirim gününden sonraki bir ayı ya da tarihleri basıyorsa (7 Aralık 2026'da bildirilen bir Kasım raporunun başlığında "KASIM-2027"; fiyatları 30 Kasım 2026 kapanışları) baskı yanlıştır ve ay, bozuk ay adında olduğu gibi KAP listesinden alınır; bu her düzende böyledir (`fund_reports._dated`). Basılan gün bildirimden önceyse baskı doğru da olabilir: şirketler raporu başka bir ayın altında da listeliyor (bir para piyasası fonu aynı Kasım raporunu önce aysız, sonra Kasım, sonra Ekim diye bildirdi). O zaman listenin ayını yalnızca raporun kendi fiyatları verebilir (`funds.settle_day`, adaylar basılan gün ve listenin ay sonu): fiyatlar listenin ayının kapanışlarıysa o ayın raporudur; basılan günün kapanışlarıysa ya da fiyatlı hisse satırı yoksa (hangisinin doğru olduğunu hiçbir şey söylemiyor) rapor okunmamış sayılır, yanlış aya yazılmaz. Okunan tarih yine de bildirim gününden sonraysa (ör. haftalık bir bildirimde ileri bir tarih aralığı) rapor okunmamış sayılır (`funds.read_stored`). Sunumda da bu aydan sonraki bir ay "en yeni ay" sayılmaz (`FundController::newest`); ek yükleme (`load_months`) böyle bir ayı yazmaz, sunum tablolarında bulursa siler (`drop_future_months`).
- **Tarih basmayan haftalık dosyalar.** Bazı haftalık bildirimlerin dosyası yalnızca ay adıyla ("Ağustos-2026"), baskıda bozulmuş bir ay adıyla ("A-2026") ya da hafta numarasıyla başlıklı. Fiyatları listelenen haftanın cumasına da, bir ay sonuna da ait olabilir: haftalık bildiren fonlar ay sonu rakamlarını da hafta numarasıyla bildiriyor. Hangisi olduğunu başlık da liste de söylemiyor. 2026'nın 34. haftası diye listelenen ve hisse fiyatı okunabilen raporlardan 99'u 31 Ağustos pazartesinin, 36'sı 28 Ağustos cumasının kapanışlarını taşıyor; bir dosya da, "Eylül-2026" başlığıyla, 2 Eylül çarşambanın. Bildirim günü de ayırmıyor: 2 Eylül'de bildirilenler arasında iki günden de var.
  - **Karar raporun kendi fiyatlarından çıkar** (`funds.settle_day`): hisse satırlarının birim değeri aday günlerin piyasa kapanışlarıyla karşılaştırılır. Adaylar: listelenen haftanın cuması, başlıktaki ayın sonu, bildirimden önceki son ay sonu. Fiyatlı satırların en az %60'ı bir adayın kapanışını (binde beş içinde) tutuyor ve öteki adaylardan en az 20 puan fazla tutuyorsa rapor o günündür.
  - Hiçbir aday tutmuyorsa haftanın pazartesisinden bildirimin önceki gününe kadarki öteki işlem günlerine bakılır; biri satırların en az %80'ini tutuyor ve başka hiçbir gün yaklaşmıyorsa o gün alınır.
  - Bunlar en az üç fiyatlı hisse satırı ister. Bir ya da iki satırı olan raporda aday gün yalnızca satırların hepsi o günün kapanışını taşıyor ve hiçbiri öteki adayınkini taşımıyorsa alınır; öteki işlem günlerine bakılmaz.
  - Karar çıkmazsa (hisse tutmayan fon, fiyat verisi yok) başlıktaki ayın sonu, o da cumadan sonra ve bildirimden önce değilse cuma alınır. Hisse tutmayan bir serbest fonun raporu bu yüzden bir işlem günü kayık tarihlenmiş olabilir.
  - Aynı kapanışları taşıyan günler (ay cumartesi ya da pazar bitiyorsa cuma ile ay sonu) tek gün sayılır; başlıktaki ay geçerli olur.
- Yalnızca hafta numarası basan dosyalarda ("43. HAFTA") tarih KAP listesinden gelir. KAP haftaları yılın ilk pazartesisinden sayar (2026'nın 43. haftası 30 Ekim'de biter).

## Bedelsiz ve bölünme düzeltmesi

İki rapor arasında bedelsiz sermaye artırımı ya da bölünme olan hissede herkesin lotu kendiliğinden katlanır; düzeltilmezse bütün fonlar o hisseyi almış görünür. Ağustos sonu ile Kasım sonu 2026 arasında böyle 12 hisse var (KORDS 19 kat, HRKET 14, BLCYT 10, MEGMT 9,6, AKFYE 6, ONRYT 4, MERCN 3, INFO 2, KLRHO 1,8, LIDFA 1,5, MHRGY 1,5, DUNYH 1,33). Fonların kendi lotları da aynı katı gösteriyor: KORDS'u hem Ağustos hem Eylül raporunda tutan 13 fonun lot oranının ortancası 18,999; ONRYT'de 14 fonda 4,000; INFO'da 9 fonda 2,000.

- Kat iki yerden gelir. **Takas:** saklamadaki toplam lot iki görüntü arasında %10'dan fazla değişmiş ve kapanış aynı aralıkta (takas yeni lotları piyasadan birkaç seans sonra sayar, o yüzden önceki görüntüden 10 gün geriye de bakılır) aynı oranda düşmüşse bu bir bedelsiz ya da bölünmedir (`funds.share_events`): fiyatın düştüğü gün hak kullanım günü, takasın yeni lotu saydığı gün ayrı tutulur. Lotu artıp fiyatı aynı oranda düşmeyen hisse (bedelli, birleşme) sayılmaz. Raporun günü hak kullanımından önceyse lotu o olayların oranıyla çarpılır. **Düzeltilmiş kapanış:** başka bir makinenin fiyat geçmişi sonraki sermaye artırımlarına göre düzeltilmişse raporun birim fiyatı kapanışın katıdır (fark %10'dan büyük); o zaman kat budur ve takastaki olay ikinci kez sayılmaz. Bu sunucunun fiyat deposu düzeltilmemiştir (PKART 26 Kasım'da 82,00, 27 Kasım'da 5,83): Kasım 2026'ya kadar ekim satırlarının katı 1 kalmış, Kasım'daki 1.991.222 lot 151.001 lotun 13 katı alım gibi görünmüştü.
- Yüklenmiş eski bir ay sonradan gelen bir bedelsizi bilemez: eklemeli yükleme eski ayı yeniden yazmaz. `finsent funds-restate` (elle; `--dry-run` yalnızca söyler) sunumdaki eski satırların yalnızca `adj` sütununu bilinen olaylara getirir: değer 1 ya da olayların bir kısmının çarpımıysa tamamına çıkarılır, başka bir değer (düzeltilmiş kapanıştan gelmiş) tahmin edilmez, adıyla bildirilir. İkinci çalıştırma hiçbir şey değiştirmez. Gece `funds-reports` işi bunu yalnızca kuru çalıştırır ve değişecek satır sayısını `restate_owed` olarak yazar: olaylar takastan ve fiyattan çıkarılır, yanlış bir olay eski ayların hepsini çarpardı, o yüzden olaylar gözden geçirilip yazma elle yapılır. Olay sayılmak için kapanıştaki düşüş tavan/taban bandının (±%10) dışında olmalı: art arda iki taban günü %10'luk bir lot artışıyla eşleşir ama bedelsiz değildir (BRMEN, Aralık 2026: bedelli).
- **Takastaki pay** (`custody_pct`) da aynı payda ölçülür: ay sonu raporu hak kullanımından sonraysa yeni lotları sayar, aynı günün takas görüntüsü henüz saymaz; lot o görüntünün payına çevrilir (TTE / PKART Kasım: %18,02 değil %1,37). Takasın tamamından büyük çıkan pay boş bırakılır.
- **Yanlış sütundan okunan satır:** birim değeri (tutar ÷ lot) günün kapanışının elli katı ya da ellide biri olan satır hisse sayılmaz; bir raporun fiyatlı satırlarının yarısı böyleyse rapor bütünüyle okunmamış sayılır ve sunumdan çekilir (`look_through` → `misread`). Bedelsizlerde görülen en büyük kat 19 (KORDS) olduğu için sınır 50.
- Bu kat `fund_holdings.adj` sütununda tutulur: "bu rapordaki lot, bugünkü payla şu kadar eder". Lot karşılaştırmaları (genel görünümdeki artıran/azaltan listeleri, fon sayfasındaki "Değişim", hisse kartı) iki raporun katsayısıyla yapılır. Fon sayfasında düzeltme yapılan hücrede `*` ve açıklama vardır. Raporda görünen lot değişmez.
- Küsurat lotlar (1 lottan küçük) düzeltilmez: tutarı kuruşlarla ölçülür, "fiyatı" yuvarlamadan ibarettir.

## Rapor durumu: bir fonun portföyü neden yok?

Her fonda en yeni ayın raporunun durumu tutulur (`funds.report_status`) ve fon ile şirket sayfalarında sözle yazar. "Okunamadı" nedenlerden yalnızca biri:

| Durum | Ekim 2026'da fon | Anlamı |
|---|---|---|
| `read` | 1.102 | Rapor okundu; portföy görünür. |
| `unread` | 12 | Dosya geldi, okunamadı (nedenleri yukarıda). |
| `exempt` | 20 | Fon rapor yerine muafiyet notu bildirdi. |
| `no_file` | 12 | Bildirim dosyasız ve açıklamasız. |
| `pending` | 0 | Bildirim listede, dosya henüz indirilmedi. |
| `skipped` | 0 | Bilerek indirilmeyen tür (Ekim'de her tür indirildi). |
| `not_filed` | 993 | KAP'ta o ay için portföy raporu yok (çoğu serbest fon). |

Toplam 2.139 fon: getiri tablosundaki ve raporu okunan fonların birleşimi. "En yeni ay", KAP'ta listesi alınmış son aydır (`newest_month`): bir serbest fonun ertesi ayın ilk günlerinin fiyatını taşıyan tek bir raporu ayı kaydırmaz.

**Muafiyet.** Paylarını yalnızca nitelikli yatırımcıya satan fonlar portföy dağılım raporu hazırlamak zorunda değil. Bu fonların bir kısmı KAP'a dosyasız bir bildirim yapıp açıklama alanına bunu yazıyor (dayanak olarak II-14.2 sayılı Tebliğ'in 19/2 maddesini gösteriyorlar); çoğu hiç bildirim yapmıyor. Getiri tablosundaki 1.313 serbest fonun büyük kısmının portföyü bu yüzden kamuya açık değil.

## Rapor vermeyi bırakan fonlar

Bir ayın raporları izleyen ayın ilk iki haftasında gelir. Bu süre dolunca (ayın 17'sinden sonra) **piyasa geneli toplamlara yalnızca o ayın raporu olan fonlar girer.** Süre dolmadan bir önceki ayın raporu da güncel sayılır; yoksa ayın ilk günlerinde sayfa birkaç fona düşerdi. Kural `FundController::freshFrom` içindedir.

Daha eski bir son raporu olan fon kaybolmaz, ama güncelmiş gibi de görünmez:

- kendi sayfasında portföyü durur; başında "Eski rapor" notu, tarihi ve en yeni ayın raporuna ne olduğu yazar;
- şirketinin sayfasında, şirketin hiç güncel raporu yoksa, fonların son raporları "güncel değil" etiketiyle gösterilir;
- hisse sayfalarında ayrı bir bölümde listelenir ("rapor vermeyi bırakan fonların son raporlarında"), üstteki toplamlara katılmaz;
- fon sepetine eklenirse sepet notu hangi fonun eski rapordan geldiğini söyler.

**Veride görünen durum (Kasım 2026 sonu).** Son raporu Ekim'den eski 49 fon var (32'sinin son raporu Ağustos, 17'sinin Eylül); 12 portföy şirketine dağılıyor. En büyük grup tek bir şirket: 12 fonundan 10'unun raporu var, Ekim için hiçbiri bildirim yapmamış.

- Hisse ağırlıklı üç serbest fonunun son raporu 9 Eylül'de bildirilen 35. hafta dosyaları. Başlıklarında "Ağustos-2026" yazıyor; fiyatları 31 Ağustos'un değil **4 Eylül cumasının** kapanışları (yukarıdaki fiyat karşılaştırmasıyla).
- Hisse fonu ile iki para piyasası fonunun son raporu 31 Ağustos. Dört küçük fon (borçlanma araçları, fon sepeti, iki döviz serbest) 30 Eylül raporunu da bildirmiş.
- Son raporlarda toplam büyüklük 603,8 mr ₺, BIST hisseleri 340,0 mr ₺ (91 hisse).
- En büyük beş hissede bu fonlar takastaki lotların %38–63'ünü tutuyordu; pozisyonlar hisselerin 27–117 günlük tipik işlem hacmi kadardı; aynı hisselerde takasın "yatırım fonları" satırı %49–84 idi.

Bu tutarlar piyasa geneli toplamlara girmez; fon, şirket ve hisse sayfalarında tarihiyle ve "güncel değil" etiketiyle görünür. Raporun neden gelmediği veriden çıkmaz; burada yalnızca raporlarda yazan var.

## Para girişi ve çıkışı: sıfır mı, bilinmiyor mu?

Raporun "katılma payı ihraçlarından nakit girişi" ve "iadelerinden nakit çıkışı" satırlarını bazı şirketler **bütün fonlarında 0,00** bırakıyor (Ekim 2026'da raporu okunan 60 şirketin 17'si, 1.102 raporun 443'ü; Ağustos'ta 58 şirketin 14'ü, Eylül'de 57 şirketin 14'ü). Milyarlarca liralık bir hisse fonuna bir ayda hiç para girip çıkmaması gerçekçi değil; satır doldurulmuyor. Kural: bir şirketin o dönemdeki fonlarının hiçbirinde giriş ya da çıkış yoksa, o şirketin o dönemki girişleri ve çıkışları **bilinmiyor** sayılır ve "–" gösterilir. Satırı dolduran şirketlerin sıfırları gerçek sıfır olarak kalır.

## Portföy şirketi adları

Raporlar aynı şirketi onlarca biçimde yazıyor ("AK PORTFÖY YÖNETİMİ A.Ş.", "AKPORTFÖY YÖNETIMI A.S.", "Ak Portföy Yönetimi"); bazı dosyalarda bu satıra başka bir fonun adı ya da taşan bir etiket düşüyor, bazı dosyaların yazı tipi İ ve Ş'yi "Ġ", "ġ" olarak veriyor. Kural (`funds.company_columns`): **şirketi fonun adı belirler** (ad şirketle başlar ve raporu olmayan fonun da adı vardır); raporların kurucu satırı şirketin tam unvanını verir, şirketin bütün fonlarında en çok geçen yazım kullanılır. 2.139 fonun hepsi 62 şirketten birine oturuyor (2.135'i getiri tablosunda, 4'ü yalnızca raporlardan biliniyor).

## Risk ölçüleri ne anlama geliyor

| Ölçü | Nasıl hesaplanıyor | Nasıl okunur |
|---|---|---|
| İlk 5, en büyük pozisyon | Hisselerin fonun toplam değerindeki payı | Yoğunlaşma. Birkaç hisseye bağlı fon, o hisselerle birlikte düşer. |
| **Hacim karşılığı** | Pozisyon tutarı ÷ hissenin tipik günlük işlem hacmi | "1 gün": fon o hissede bir günlük hacim kadar pozisyon tutuyor. Büyük ve az işlem gören pozisyon, fon satmak zorunda kalırsa fiyatı kendi düşürür. |
| Bir günlük hacmi aşan pozisyonlar | Hacim karşılığı 1 günden büyük pozisyonların fondaki toplam payı | Fonun ne kadarının "ağır" pozisyonlarda olduğu. |
| **Takastaki payı** | Fonun lotu ÷ hissenin saklamadaki toplam lotu | Tek bir fonun bir hissenin ne kadarını elinde tuttuğu. |
| **Fon yoğun** hisse | Takasının %30'undan fazlası yatırım fonlarında | Takas çalışmasının en üst bandı: ortalamada en çok kazandıran, sert düşüşte en çok kaybeden grup ([takas_sinyalleri.md](takas_sinyalleri.md)). |
| Örtüşme (fon sepeti) | İki fonun ortak hisselerdeki paylarından küçük olanların toplamı | %50'nin üzeri: iki fon büyük ölçüde aynı portföy; ikisini almak çeşitlendirmez. |

Bu ölçüler geçmişi ve bugünkü yapıyı tarif eder; hangi fonun iyi gideceğini söylemez. Eşikler (1 gün, %30) tek bir sayfada tutarlı olsun diye seçildi; sınanmış "tehlike sınırları" değildir.

## Komutlar

```
finsent funds-tefas                       # getiri tablosu (tek istek)
finsent funds-reports --period 2026-10 [--all]   # bir ayın portföy raporları (kaldığı yerden sürer; ~7 sn / rapor)
finsent funds-extract                     # indirilen PDF'lerin metnini çıkar (birkaç işlemle; yavaş adım bu)
finsent funds-ocr [--workers 3]           # metni olmayan (resim) dosyaları OCR ile oku; sonra funds-reparse --unread
finsent funds-reparse [--unread]          # saklanan metinleri yeniden oku (ayrıştırıcı değişince)
finsent funds-recheck                     # rapor çıkmayan bildirimleri KAP'a bir kez daha sor (öteki ek dosya, muafiyet notu)
finsent funds-custody                     # tutulan hisselerin rapor tarihindeki eksik takas görüntülerini çek
finsent funds-load                        # MySQL'deki fon tablolarını yerel depodan yeniden kur
finsent funds-status
```

Günlük akışta `funds` görevi (takas görevinden sonra): getiri tablosunu yeniler, önceki ayın o güne kadar yayımlanmış raporlarını (her fon türü) indirir, resim dosyalarını okur, eksik takas görüntülerini tamamlar, MySQL'i yeniler. Ayın ilk iki haftası dışında KAP'a gitmez.

Büyük bir birikimi indirirken dosyalar önce yalnızca saklanır (`fetch_reports(read=False)`), sonra toplu okunur: bir PDF'i okumak onu indirmek kadar sürüyor. İndirme her rapordan sonra depoya yazar; yanında çalışan metin ve OCR işlerini bekletmez.

Toplu iş ve denetim betikleri (`scripts/`):

```
python scripts/fund_backfill.py list:2026-08-29:2026-11-28 2026-08 2026-10:all   # KAP listesini gün gün al, ayların dosyalarını indir (yalnızca saklar)
finsent funds-recheck && finsent funds-extract && finsent funds-ocr && finsent funds-reparse && finsent funds-custody && finsent funds-load
python scripts/fund_coverage.py      # bu belgedeki kapsam, düzen ve okunamayan sayıları
python scripts/fund_date_check.py    # her raporun fiyatları kendi gününün kapanışları mı? (beklenen: başka güne uyan rapor 0)
```

## Sıradaki işler

- **Ağustos ve Eylül'ün hisse tutmayan fon türleri** (para piyasası, borçlanma, altın, döviz, yabancı, fon sepeti): indirilmedi. `finsent funds-reports --period 2026-08 --all` ve `--period 2026-09 --all` ile gelir (581 + 502 = 1.083 rapor, KAP hızında 2 saat 15 dakika kadar); bu fonların sayfasında fiyat seyri ve rapor geçmişi o zaman üç aya çıkar.
- **Emeklilik fonları:** KAP'ta ayrı fon türü (`EYF`); aynı raporlar, aynı ayrıştırıcı. Eklenmedi.
- **Serbest fonların ara haftaları:** yalnızca ayın kapanış haftası indiriliyor. Ara haftaların listesi kayıtlı (5.227 haftalık bildirim); istenirse haftalık seyir çıkar.
- **Okunamayan dosyalar** (yukarıdaki liste): OCR'ı kendi içinde tutmayan resim dosyaları ve birkaç şirketin bozuk baskısı. Her biri ayrı iş; sayıları az.
- **Üçüncü düzenin Kasım 2026 baskısı yüzdeleri "0,01 %" diye (boşlukla) basıyor** ve ayrıştırıcı bu satırlarda son yüzdeyi satırın tutarı sanıyor; "Ana Grup Toplamı … 99,97 %" satırı da tanınmadığı için grup toplamı denetimi çalışmıyor. Bu baskıdaki 63 rapordan hisse grubu olan 39'unun hepsinde saklanan hisse tutarları basılan grup toplamını tutmuyor (basılan 10,71 mr ₺, saklanan 7 mn ₺); `look_through`'un fiyat uyumu uyarısında 33'ü görünüyor (2026-12-15'te bulundu, düzeltilmedi; ayrı iş).
- **Fon portföylerinden sinyal sınaması:** üç aylık geçmiş bir sınama için az. Rapor geçmişi biriktikçe takas çalışmasındaki yöntemle (ileriye dönük getiri, maliyet, yıl yıl) bakılabilir: fonların topluca artırdığı hisseler sonradan ne yapıyor?
- **Günlük fon fiyatı ve yatırımcı sayısı:** TEFAS'ın fon başına herkese açık sayfası (`/tr/fon-detayli-analiz/KOD`) bunları taşıyor ve `robots.txt` izin veriyor; fon başına bir istek demek, şimdilik kullanılmıyor.
