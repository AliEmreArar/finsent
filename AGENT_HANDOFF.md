# FinSent: agent devir dosyası (handoff)

> Bu dosya, projeyi devralacak bir yapay zekâ ajanı ya da geliştirici için yazıldı. Projede ne var, neler yapıldı, neler denendi ve tutmadı, açık işler neler ve nelere dokunulmamalı, hepsi burada.
> Son güncelleme: 2026-11-29 (aracı kurum dağılımı §26; fonlar §25: Ağustos–Eylül raporları ve Ekim'de her fon türü, altı düzen ve OCR, fiyatla tarihleme, bedelsiz düzeltmesi, muafiyet durumu). Önceki: 2026-11-28 (model sepeti §20, takas ve takas sinyalleri §21, eksik gün tamamlama ve gün içi KAP akışı §22, Kronos §23, tek parametreli kural sepeti §24, fonlar §25), 2026-11-26 (§14–§18).
> Kavramların açıklamalı eğitim versiyonu [docs/EGITIM.md](docs/EGITIM.md) dosyasındadır.

---

## 1. Proje tek paragrafta

FinSent, Borsa İstanbul (BIST) hisseleri için bir **finansal duygu ve örüntü analizi platformudur**. Platform şunları yapar:

- **Veri toplama:** fiyat verisini Yahoo Finance'ten, şirket bildirimlerini KAP'tan (Kamuyu Aydınlatma Platformu) çeker.
- **Duygu puanlama:** bildirimleri xAI Grok LLM'iyle olumlu/olumsuz/nötr olarak puanlar.
- **Örüntü tespiti:** teknik örüntüleri yakalar (kırılım, hacim patlaması, RSI vb.).
- **Tahmin:** hisseler için kalibre edilmiş yön olasılıkları, altın için fiyat aralığı üretir.
- **Veri gölü ve hat:** her şeyi Airflow ile S3 veri gölüne (SeaweedFS, S3 uyumlu) ve Delta Lake katmanlarına (bronze/silver/gold, PySpark) taşır. ML deneylerini MLflow'a kaydeder.
- **Arayüz:** PHP + MySQL backend üzerinde koyu temalı bir arayüz sunar. İçinde sağda, araç kullanan bir **Grok ajan paneli**, çizim araçları ve alarmlar vardır.

Proje başlangıçta bir CV proje tanımından yola çıktı. Kullanıcı Türkçe konuşur, **yanıtlar Türkçe olmalıdır**.

---

## 2. Kesin kurallar (ihlal etmeyin)

| Kural | Neden |
|---|---|
| `finsent/.env` içindeki `XAI_API_KEY` **asla** yazdırılmaz, loglanmaz, commit edilmez. `.env` gitignore'dadır, şablon `.env.example`'dır. | Gerçek, ücretli anahtar |
| `../bist_model_ready.db` (repo dışında, üst klasörde) **değiştirilmez**. Uygulama artık birebir kopyasını kullanır: `data/market/bist_model_ready.db` (salt-okunur açılır, `finsent seed` ile de gelir). | Kullanıcının orijinal geçmiş veritabanı (≤ 2025-11-21) |
| KAP'a **dürüst User-Agent** ile gidilir: `finsent/1.0 (personal research project)`. Bot korumasını aşma ya da sahte UA yok. Rate-limit'e (429) uyulur. | Kullanıcı isteği ve etik |
| Grok harcaması kullanıcı tarafından onaylandı ("para sorun değil"), ama israf edilmez. | Toplu işlerde hızlı model kullanılır |
| Yön tahminleri dürüst raporlanır. AUC ≈ 0.5 ise "yazı-tura" denir. | Kullanıcı "53% yazı tura, güvenemem" dedi; şeffaflık istiyor |
| UI: siyah/koyu, **mavi ve mor yok**, rengârenk değil, ham JSON gösterilmez. | Kullanıcı tasarım isteği |
| Takas ve aracı kurum dağılımı kaynağına (myfinans WebSocket'i) **dürüst User-Agent** ve seyrek istekle gidilir (varsayılan 0,5 sn aralık, en çok 2 bağlantı). Her yanıt yerel depoya (`data/market/takas.db`, `akd.db`) yazılır; aynı şey iki kez istenmez. **Gün içi canlı veri istenmez:** kaynak `needLicence` derse iş durur, başka yoldan denenmez. Bu veriler herkese açık veri sürümüne (GitHub Release) **konmaz**. | Başkasının ücretsiz servisi; veri lisanslı (bkz. §21, §26) |
| Veri boşlukları **toplu** doldurulur: tek pencere, yalnızca KAP listesi, toplu Grok skoru. Gün gün, metin indirerek oynatılmaz. | Kullanıcı 2026-11-28'de yavaş yolu reddetti (§22) |
| TEFAS'ın **`/api/` yolu kullanılmaz** (`robots.txt` ile otomatik erişime kapalı). Fon getirileri yalnızca herkese açık `/tr/fon-getirileri` sayfasından, fon portföyleri KAP'taki portföy dağılım raporlarından okunur (KAP hızında: 3 sn aralık). | Kaynağın kendi kuralı; kullanıcı "istediğin kaynaktan çek" dedi, bu en düzgün yol (§25) |
| Kişi ve kurumlar hakkındaki **suçlama içeren iddialar** (dolandırıcılık, manipülasyon) belgelere ya da arayüze ad vererek yazılmaz; asistan da yalnızca bulduğu haberi kaynağıyla ve "iddia" diyerek aktarır. | Doğrulanamayan bilgi; itibar ve hukuk riski |
| Model sepeti ve benzeri sonuçlar **sınırlarıyla birlikte** gösterilir; "al/sat tavsiyesi" diye sunulmaz. Gerçek emir gönderen kod yazılmaz. | Dürüstlük kuralının devamı; kullanıcının aracı kurumunun (Midas) API'si de yok |
| Paylaşılan kopya (**`FINSENT_REQUIRE_LOGIN=1`**) giriş yapmamış birine giriş sayfasından başka **hiçbir şey** vermez (onaylı oturum ya da Access belirteci); kişisel tablolar `owner` sütunuyla süzülür. Bu ikisine dokunan her değişiklikten sonra `python backend/tests/e2e/share_selftest.py` çalıştırılır. Tünel belirteci (`CLOUDFLARE_TUNNEL_TOKEN`) bir sırdır: yazdırılmaz, sohbete istenmez. | Kullanıcı uygulamayı yalnızca seçtiği kişilere açıyor (§29); bir sızıntı hem gizlilik hem veri lisansı sorunu |

---

## 3. Çalıştırma

```bash
cd finsent
cp .env.example .env          # XAI_API_KEY girilir (anahtar yoksa lexicon'a düşer)
docker compose up -d --build
docker compose exec airflow finsent seed   # veri: GitHub Release data-* (~730 MB)
```

**Sonraki açılışlar tek adımda:** Windows'ta `finsent.bat` (çift tıkla; kullanıcının masaüstünde `FinSent` kısayolu var), Git Bash / macOS / Linux'ta `./finsent.sh`. Docker çalışmıyorsa başlatır, servisleri kaldırır, `/api/health` yanıt verince `http://localhost:8080/app.html` adresini açar. **Docker Desktop'ı bir aracın içinden çocuk süreç olarak başlatmayın** (`Start-Process`, `start ""`, `docker desktop start`): Claude masaüstü uygulamasının araçları kendi kapsayıcısında (job) çalışır; oradan doğan Docker arka ucu, önceki oturumdan kalan soket dosyalarını (`%LOCALAPPDATA%\Docker\run\sailor-ingest.sock`) açamaz (Windows hatası 1920), çöker ve hata penceresini gösterir (29 Kasım, 30 Kasım ve 1 Aralık 2026'da oldu). Betikler Docker'ı masaüstü kabuğu üzerinden başlatır (`explorer.exe "C:\Program Files\Docker\Docker\Docker Desktop.exe"`); elle de böyle başlatın. `.bat` dosyası CRLF satır sonu ister (`.gitattributes`'ta tanımlı); LF ile `goto` etiketleri bozulabilir.

**Veri dağıtımı:**

- Veri, GitHub Releases'ta `data-YYYY-MM-DD` etiketiyle yayınlanır (`pipeline/finsent/snapshot.py`).
- Yeni snapshot için önce `finsent export-snapshot --out data/snapshot_release` (host'ta çalıştırılacaksa `MYSQL_PORT=3307` gerekir), sonra `gh release create data-… data/snapshot_release/*` çalıştırılır.
- `seed` MySQL tablolarını **TRUNCATE eder**. Kullanıcının canlı veritabanında, onayı olmadan çalıştırmayın.
- `alerts` ve `drawings` (kişisel) export edilmez.
- Fiyat verisinin yayınlanmasına kullanıcı karar verdi (Yahoo koşulları riski kendisine bildirildi).
- `backend/sql/schema.sql` içinde `USE finsent;` var. Başka bir veritabanına uygulamak için önce `sed` ile değiştirin.

| Servis | Adres | Not |
|---|---|---|
| Web arayüz + API | http://localhost:8080 | PHP 8.3 Apache. `backend/public` ve `backend/src` salt-okunur bind-mount edilir, değişiklik anında yansır |
| Airflow | http://localhost:8081 | admin / admin. `standalone` modu, LocalExecutor, metadata DB MySQL'de |
| MLflow | http://localhost:5000 | Deneyler: `finsent-forecast`, `finsent-forecast-research`, `finsent-gold-forecast`, sentiment benchmark |
| MySQL | localhost:3307 | DB `finsent`. Şifreler `.env` içinde |
| S3 (SeaweedFS) | http://localhost:8333 | Bucket `finsent-lake`, anahtarlar `finsent` / `finsent-dev-secret` (`infra/seaweedfs/s3.json`) |

**Bellek:** Docker Desktop (WSL2) ~8 GB. `mem_limit` değerleri: airflow 5g, mysql 1536m. Hisse tahmin modelinin yeniden eğitimi ~3 GB kullanır. Eskiden VM'i kilitliyordu, çözümü slim float32 frame ve joblib kaydıydı. VM kilitlenirse: `wsl --shutdown` ve Docker Desktop'ı yeniden başlatın.

**Testler:**
- Python: depo kökündeki `.venv` içinde `python -m pytest pipeline/tests -q` (144 test; model sepeti, takas, sepet takibi, fonlar, aracı kurum dağılımı ve kripto / ABD verisi dahil). `test_paper_follow::test_run_job_round_trip_and_timeout` zamanlamaya duyarlı: makine yük altındayken (GPU işi sürerken) bir kez kaldı, tek başına ve yeniden koşunca geçti.
- Strateji motoru (JS): `node --test 'backend/tests/js/*.test.js'` (Node 18+, bağımlılık yok).
- Strateji backend (PHP): `php backend/tests/php/run.php` (19 test; `backend/vendor` gerekir: `cd backend && composer install`). Ana makinede PHP yoksa: `web` konteynerine yalnızca `public`, `src`, `vendor`, `sql` bağlı olduğu için `tests/` klasörü `docker cp` ile konteynere kopyalanıp orada koşulur.

**Konteynere hızlı kod aktarımı:** airflow imajı `finsent` paketini site-packages'a kurar. İmajı yeniden derlemeden denemek için:

```bash
MSYS_NO_PATHCONV=1 docker compose cp pipeline/finsent/X.py airflow:/home/airflow/.local/lib/python3.11/site-packages/finsent/X.py
```

Kalıcı olması için `docker compose build airflow && docker compose up -d airflow` gerekir. **Şu an birkaç dosya docker cp ile atılmış durumda. Bir sonraki adımda imaj yeniden derlenmeli** (bkz. §10).

**Windows notu:** Git Bash'te `docker compose exec ... /tmp/x` yolları dönüştürülür. Önüne `MSYS_NO_PATHCONV=1` konur. İçinde `'''` olan uzun heredoc'lar Bash aracını bozabiliyor; dosyayı scratchpad'e yazıp çalıştırmak daha güvenli.

---

## 4. Mimari

```mermaid
flowchart LR
  subgraph Kaynaklar
    Y[Yahoo Finance<br/>günlük + intraday]
    K[KAP API<br/>bildirimler]
    S[(bist_model_ready.db<br/>geçmiş, salt-okunur)]
    X[xAI Grok<br/>LLM + X/web arama]
  end
  subgraph Airflow["Airflow: finsent_ingest (hafta içi 19:30)"]
    A1[refresh_market] --> A2[ingest_market]
    A3[ingest_kap] --> A4[score_sentiment]
    A2 --> A5[detect_patterns]
    A2 & A3 & A4 & A5 --> A6[load_serving_db]
    A6 --> A7[direction_forecast]
    A6 --> A8[social_sentiment / market_brief]
    A9[refresh_instruments] --> A10[gold_forecast]
    A11[collect_intraday]
    A6 --> A12[trigger finsent_lakehouse]
  end
  subgraph Lake["S3 veri gölü (SeaweedFS)"]
    R[raw/market, raw/kap]
    C[curated/sentiment, curated/patterns]
    Q[quality/ raporlar]
    D[state/kap_dedup_index.json]
  end
  subgraph Spark["finsent_lakehouse (PySpark + Delta)"]
    B[bronze] --> SV[silver] --> G[gold features] --> EV[evaluate]
  end
  M[(MySQL serving DB)]
  W[PHP API + UI<br/>Grok ajan paneli]
  ML[MLflow]
  Y --> A1
  S --> A2
  K --> A3
  X --> A4
  A2 & A3 & A4 & A5 --> R & C & Q
  A6 --> M
  A7 & A10 --> M
  A7 & A10 & EV --> ML
  R & C --> B
  M --> W
  X <--> W
```

### Klasörler

| Yol | İçerik |
|---|---|
| `docker-compose.yml` | mysql, s3 (SeaweedFS), mlflow, web, airflow |
| `pipeline/finsent/` | Python paketi: veri toplama, temizlik, duygu, örüntü, tahmin |
| `pipeline/tests/` | pytest (moto ile S3 mock'u) |
| `airflow/dags/` | `finsent_ingest.py` (günlük), `finsent_lakehouse.py` (tetiklenen Spark işi) |
| `airflow/Dockerfile` | Java 17, pyspark 3.5.3, delta-spark 3.2.1, yfinance, finsent paketi |
| `databricks/` | Spark/Delta kodu ve Databricks Asset Bundle (`databricks.yml`, job yml). Lokalde airflow içinde çalışır |
| `backend/` | PHP 8.3: `public/index.php` (router), `src/Controllers`, `src/Services`, `sql/schema.sql`, `public/assets` (SPA) |
| `scripts/` | Araştırma betikleri (tahmin laboratuvarı, çift analizi, altın laboratuvarı) |
| `docs/` | `forecast_research.md` (hisse tahmin araştırması), `EGITIM.md` (eğitim dokümanı) |
| `data/` | **Git'e girmez.** `market/bist_updates.db` (Yahoo güncellemeleri), `market/intraday.db`, `models/*.joblib`, `research/` (backfill logları, feature parquet) |

---

## 5. Python paketi (`pipeline/finsent`)

| Modül | Görev |
|---|---|
| `config.py` | `Settings`: tüm env değişkenleri. `market_source` varsayılanı `auto` = sqlite geçmiş + Yahoo güncellemeleri |
| `market.py` | `load_from_sqlite`, `load_from_updates`, `load_auto`, `compute_indicators` (SMA, RSI, hacim z-skoru vb.) |
| `market_refresh.py` | Yahoo → `data/market/bist_updates.db`. `symbol_universe()` |
| `kap.py` | Bildirim modeli, `content_hash(symbol, subject, summary, body, day)`, gürültü filtresi, `load_live` |
| `kap_live.py` | `KapLiveClient`: KAP API, dürüst UA, `KapRateLimited` (429 / Retry-After), `extract_body_text` (RSC payload temizliği), `NOISE_SUBJECTS` (varant, piyasa yapıcılığı vb.) |
| `dedup.py` | İki katmanlı tekilleştirme: KAP id'si ve gün-farkında içerik hash'i. Durum S3'te `state/kap_dedup_index.json` |
| `quality.py` | Veri kalitesi kontrolleri: null, OHLC tutarlılığı, tatil günleri (`BIST_HOLIDAYS` 2024–2026), fiyat sıçramaları. Raporlar S3 `quality/` ve MySQL `dq_reports` |
| `storage.py` | `Lake`: boto3 S3 parquet okuma/yazma. Şemalar pyarrow ile sabitlenmiş |
| `jobs.py` | DAG görevlerinin gövdeleri: `ingest_market`, `ingest_disclosures`, `score_sentiment`, `detect_patterns`, `load_serving_db` (hash çakışma koruması), `refresh_market`, `social_sentiment`, `market_brief` |
| `mysql_sink.py` | Toplu upsert (`INSERT … ON DUPLICATE KEY UPDATE`). numpy tip temizliği |
| `patterns.py` | Örüntü dedektörleri ve `event_returns` (olay sonrası 1/5/20 gün getirisi) |
| `sentiment/` | `schema.py` (yapılandırılmış çıktı şeması), `lexicon.py` (Türkçe sözlük tabanlı yedek), `llm.py` (Claude, anahtar yok, kullanılmıyor), `grok.py` (GrokClient + GrokAnalyzer), `__init__.py` (`active_provider`: anthropic → xai → lexicon) |
| `forecast.py` | Hisse yön modeli v2 (bkz. §7) |
| `gold_forecast.py` | Altın aralık modeli (bkz. §8) |
| `instruments.py` | XAUUSD, XAGUSD, USDTRY, EURTRY, XU100. Türetilmiş ALTIN/GUMUS = ons × USDTRY ÷ 31,1035. `market_daily`'ye `source='instrument'` olarak yazılır |
| `intraday.py` | 1m/5m/15m çubuklar → `data/market/intraday.db` |
| `rescore.py` | xai skoru olmayan tüm geçmiş bildirimleri toplu Grok ile puanlar |
| `lake_rebuild.py` | S3 gölünü MySQL + fiyat kaynaklarından aynı düzen ve şemayla yeniden yazar (`finsent rebuild-lake`) |
| `snapshot.py` | `export-snapshot` (tablo başına Parquet, şema MySQL tiplerinden; gz SQLite; modeller; sha256 manifest) ve `seed` (release indir, doğrula, yükle, gölü kur) |
| `cli.py` | `finsent run`, `analyze`, `patterns`, `reset-disclosures`, `rebuild-lake`, `export-snapshot`, `seed`, `backfill-kap` (`--retry-from-log`, 429'da 300 sn bekleme, 4 deneme, 6 sn aralık) |

### Grok kullanımı (`sentiment/grok.py`)

- **Uç noktalar:** `chat/completions` ile `response_format: json_schema` (strict) ve `/v1/responses` ile `x_search`, `web_search`, function tools, `previous_response_id`.
  - **Dikkat:** `instructions` ile `previous_response_id` aynı istekte gönderilemez; instructions yalnızca ilk istekte gider.
- **Modeller:** `grok-4.7` arama, ajan ve içgörüler için; `grok-4.20-0309-non-reasoning` toplu puanlama için.
- **Maliyet:** `usage.cost_in_usd_ticks / 1e10` USD.
- **Toplu puanlama:** `analyze_batch` 40 bildirimi tek istekte puanlar; tekli puanlamayla 37/40 uyum ölçüldü. `FINSENT_LLM_WORKERS=8` paralel çalışır, hız ~18–75 öğe/sn.

---

## 6. Veri durumu (2026-11-08)

| Tablo | Kayıt | Aralık |
|---|---|---|
| `market_daily` | 2.359.058 | 1996-12-27 → 2026-11-07. 642 sembol (hisseler + enstrümanlar) |
| `disclosures` | 254.119 | 2021-01-04 → 2026-11-06. Geçmiş backfill tamamlandı, boşluk taraması temiz (yalnızca bayram arifeleri düşük) |
| `disclosure_sentiment` | xai: tüm bildirimler + lexicon | `v_sentiment` görünümü lexicon dışı sağlayıcıyı tercih eder |

Diğer tablolar: `companies`, `event_returns`, `patterns`, `llm_insights`, `pipeline_runs`, `dq_reports`, `model_evaluations`, `social_sentiment`, `market_briefs`, `forecasts`, `research_results`, `alerts`, `drawings`. Şema: `backend/sql/schema.sql`.

**2026-11-28 güncellemesi (yerel makine):** `market_daily` hisse satırları ve `disclosures` 2026-11-27'ye kadar tam (10–27 Kasım boşluğu dolduruldu, §22); tüm yeni bildirimler Grok skorlu. Yeni tablolar: `model_scores` (2017'den beri günlük model sırası, ~496 bin satır), `brokers`, `takas_daily`, `takas_holdings`; `paper_accounts.model_basket` sütunu. `research_results` içinde yeni anahtarlar: `model_basket`, `takas_study`, `takas_overlay`. Takas deposu (`data/market/takas.db`, 212 MB): 71 ay sonu (2021-01-29 … 2026-11-27), 591 hisse, 21.119 görüntü, 1,44 mn satır; indirme 3 saat 8 dakikada hatasız bitti, kilit dosyası kaldırıldı, MySQL'e yüklendi (`takas_daily` 21.119, `takas_holdings` 39.010 satır).

---

## 7. Hisse yön tahmini (forecast v2)

Ayrıntılar `docs/forecast_research.md` dosyasında.

- **Model:** `HistGradientBoostingClassifier`. Parametreler: `max_iter` 200, `learning_rate` 0.03, 15 yaprak, `min_samples_leaf` 3000, L2 5.
- **Kalibrasyon:** önceki yıla isotonic kalibrasyon.
- **Hedefler:** mutlak yön (yukarı/aşağı) ve BIST 100'ü geçme. Ufuklar 1/5/20 gün.
- **Özellikler:** ~40 genişletilmiş özellik ve bunların günlük kesitsel yüzdelikleri. Momentum, kısa vadeli dönüş, likidite, büyüklük, beta, artık momentum, piyasa rejimi, USD/TRY.
- **Değerlendirme:** yıllık walk-forward (2022, 2023, 2024, 2025–26), 1,5 × ufuk boşlukla.
- **Sonuçlar:**
  - mutlak AUC .554 / .560 / .565;
  - endeksi geçme sıralama IC ≈ 0.10;
  - en iyi %10'luk dilimin %51'i endeksi geçiyor, en kötü %10'luk dilimin %37'si (taban oran %44).
- **Analog yöntemi ölçüldü, beceri yok:** AUC ≈ taban oran. Yalnızca bağlam olarak gösterilir.
- **Üretim:**
  - `forecast.run()` haftada bir yeniden eğitir (`retrain_after_days=7`), diğer günler `data/models/forecast_v2.joblib` ile yalnızca tahmin yapar;
  - son 365 gün holdout'u MLflow `finsent-forecast` deneyine yazılır;
  - `forecasts` tablosuna payload `version: "v2"` olarak kaydedilir.
- **KAP haber özellikleri test edildi, eklenmedi.** `scripts/forecast_news_lab.py` sonuçlarına göre AUC ve IC farkı ±0,001. Olay çalışması: `scripts/news_event_study.py`.

## 8. Altın tahmini (`gold_forecast.py`, payload `gold-v1`)

- **Semboller:** XAUUSD (2001+) ve ALTIN (2006+).
- **Özellikler (28):** altın getirileri, RSI, SMA uzaklıkları, oynaklık; DXY, US10Y, VIX, petrol, S&P 500, bakır, altın/gümüş oranı; gram altın için USD/TRY.
- **Araştırma bulgusu** (her yıl 2012–2026, yalnızca önceki veriyle eğitilmiş modelle test):
  - **Yön tahmin edilemiyor.** Logit, GBM ve ortalamaları AUC 0,48–0,53 aldı. İsabet "hep yukarı" demekten düşük.
  - **Hiçbir zamanlama kuralı al-tut stratejisini geçemedi.** Gram altın al-tut yıllık +%32,9.
  - **Oynaklık tahmin edilebiliyor.** %90 bant gerçekleşenlerin %88–90'ını, %68 bant %65–70'ini kapsadı.
- **Üretim yöntemi:**
  - log-oynaklık regresyonu (5/20/60 g oynaklık + VIX);
  - son 10 yılın ölçeklenmiş getiri dağılımının ampirik kantilleri;
  - sonuç: p05/p16/p50/p84/p95 fiyat bantları (1/5/20 gün), makro tablo, kural backtestleri, yön çalışması.
- **DAG görevi:** `gold_forecast`, `refresh_instruments`'tan sonra çalışır. Her gün yeniden fit eder, haftada bir araştırmayı tekrarlar (`data/models/gold_study.json`).
- **UI:** altın sayfasındaki "Sırada ne olabilir?" kartı. Buton bantları grafiğe çizer.
- **Ajan:** `get_forecast` altın için yön iddiası yapmaz.

## 9. Diğer araştırmalar

- **PGSUS–THYAO ilişkisi:**
  - Engle-Granger eşbütünleşme ve Granger nedensellik testleri yapıldı (`scripts/pairs_analysis.py`, `pairs_backtest.py`); sonuçlar `research_results` tablosunda.
  - Günlük çift ticareti: örneklem dışında yılda +%2,4. Değiştirme stratejisi THYAO'yu tutmaktan kötü.
  - 5 dakikalık "yetişme" stratejisi: işlem başı brüt +%0,17, konfigürasyonların %98'i pozitif. Ancak IS–OOS sıra korelasyonu −0,32, başabaş maliyeti işlem başı ~8 bp.
  - Kullanıcının aracı kurumu Midas komisyonsuz ama API'si yok; otomatikleştirilemez.
- **Altın analizi:**
  - BIST 100 2005'te ~25 gram altın ediyordu, bugün 1,75 gram.
  - Son 1 yılda gram altın +%21,6, BIST altın bazında −%14,7.
  - Altın ile USD/TRY korelasyonu ≈ 0.

---

## 10. Açık işler (sıralı)

Tamamlananlar (2026-11-08):

- KAP geçmiş backfill'i bitti: 122 pencere, 193.499 yeni bildirim. Tek hata veren gün (2021-01-01) boş DataFrame'de `.dt` hatasıydı; `jobs.py` düzeltildi ve gün yeniden çekildi.
- Rescore bitti: tüm bildirimler (~252 bin, 2021-01-04 → bugün) Grok skorlu.
- Airflow imajı yeniden derlendi; docker cp ile atılan dosyalar artık imajda.
- Haber özellikli tahmin A/B testi yapıldı: **iyileştirme yok**, haber özellikleri eklenmedi. Olay çalışması yapıldı (`docs/forecast_research.md` → "KAP news"). Bulgu: olumlu haber aynı gün fiyatlanıyor; olumsuz haberde 20 günde −%0,5'lik gecikmeli tepki var.
- **S3 deposu LocalStack'ten SeaweedFS'e taşındı.** LocalStack community S3'ü bellekte tutuyordu; Docker yeniden başlayınca veri gölü silinmişti ve lakehouse `PATH_NOT_FOUND` veriyordu. Docker Hub'da MinIO imajı artık yok, bu yüzden SeaweedFS seçildi (`chrislusf/seaweedfs:3.97`, kalıcı `s3-data` volume'u, kimlik bilgileri `infra/seaweedfs/s3.json`). boto3 path-style adreslemeye geçirildi (`storage.py`).
- **Eylül 2026 boşluğu dolduruldu.** 7 Eylül – 2 Ekim 2026 arasında günde ~20 bildirim vardı. Eski S3 dedup indeksi, MySQL'de olmayan bildirimleri "görüldü" saymıştı. İndeks MySQL'den yeniden kurulunca aralık yeniden çekildi: +2.169 bildirim, hepsi Grok skorlu. Boşluk kontrolü için iş günü başına sayı, 41 günlük medyanın %40'ının altında mı diye bakıldı.
- **Göl MySQL'den yeniden kuruldu.** Komut: `finsent rebuild-lake --start 2021-01-01 --end 2026-11-07` (`lake_rebuild.py`). Sonuç: 1.462 fiyat bölümü, 251.950 bildirim, 499.405 duygu satırı, 319.505 örüntü ve dedup indeksi. Bunun için `quality.BIST_HOLIDAYS`'e 2021–2023 tatilleri ve 8–14 Şubat 2023 deprem kapanışı eklendi.
- Lakehouse DAG yeniden kurulan gölle tekrar çalıştırıldı (run id `lakehouse_after_s3_rebuild`).

- **Jarvis entegrasyonu (2026-11-08):** `pipeline/finsent/jarvis_push.py` + `finsent jarvis-push` komutu. Günlük DAG'ın sonunda `jarvis_push` görevi (`trigger_rule=all_done`; tahmin, altın, sosyal duygu ve brief'ten sonra) çalışır. Bu görev, kullanıcının bulutta çalışan sesli asistanı Jarvis'e (ayrı repo `AliEmreArar/jarvis`, Cloudflare Worker) özet veri yükler. Genel özet (`/finsent/snapshot`, ~14 KB) piyasa, enstrümanlar, genişlik, en çok yükselen/düşenler, brief, altın aralıkları, önemli KAP bildirimleri ve 5 günlük model sıralamasını içerir. Hisse başına satırlar (`/finsent/stocks`, 100'lük parçalar, ~628 hisse) fiyat, teknikler, tahmin olasılıkları, X duygu analizi ve son KAP bildirimlerini içerir. `.env` içinde `JARVIS_URL` / `JARVIS_TOKEN` yoksa görev atlanır (token gizlidir, yazdırılmaz). Airflow imajı bu modülle yeniden derlendi.

Açık kalanlar:

1. **Test alarmı:** id 2 (THYAO fiyat > 310) hâlâ aktif. Kullanıcıya söylendi.
2. Fikir havuzundan kullanıcının seçeceği iş.

### Fikir havuzu (yapılmadı)


---

## 11. Arayüz ve ajan

- **SPA:** `backend/public/app.html` ve `assets/app.js` (hash yönlendirme, sayfalar aşağıda), `assets/app.css`, `assets/agent.js` (ajan paneli), `assets/draw.js` (çizim motoru).
- **Sayfalar:**
  - `#/piyasa`: genel görünüm ve enstrüman kutucukları;
  - `#/hisse/SYM`: grafik, tahmin, KAP, sinyaller;
  - `#/cift`: çift analizi;
  - `#/bildirimler`: haber akışı ve etki;
  - `#/sinyaller`;
  - `#/model`: model sepeti, kanıtı ve sınırları (§20; `assets/model.js`);
  - `#/takas`, `#/takas/kurum/{kod}`: takas görünümü, 12 sinyalin sınaması, "Fon payı ne söylüyor?" bölümü ve tek kurumun pozisyonları (§21);
  - `#/fonlar`, `#/fonlar/{KOD}`, `#/fonlar/sirket/{anahtar}`: fonların portföyleri, getirileri, risk ölçüleri ve fon sepeti analizi (§25; `assets/funds.js`);
  - `#/strateji`, `#/strateji/{id}`, `#/strateji/t-{şablon}`: Strateji Laboratuvarı (§13);
  - `#/stratejiler`: kayıtlı stratejiler;
  - `#/analiz`: serbest metin analizi;
  - `#/sistem`: pipeline sağlığı ve veri kalitesi.
- **Grafik:** TradingView Lightweight Charts v4.2. Atıf linki zorunlu, kaldırılmasın. Mumlar 15dk/1S/4S/G/H/A, para birimi ₺/$.
- **Renk paleti** (dataviz validator ile doğrulandı):
  - yükseliş `#35ad6e`, düşüş `#c2413b`;
  - vurgu `#bf8a2e` (metin `#dcae57`);
  - yüzey `#141416`.
- **Çizim araçları:** trend, yatay, kanal, fib, dikdörtgen. Çizimler `drawings` tablosunda tutulur (zaman naive-UTC ms + fiyat).
- **Ajan** (`AgentController.php` + `Services/AgentTools.php`):
  - NDJSON akışı, en fazla 8 adım, `grok-4.7`.
  - **Araçlar:** fiyat geçmişi, göstergeler, destek/direnç, örüntüler, KAP, haber etkisi çalışması, tahmin, sosyal duygu, karşılaştırma, tarama, strateji backtesti, piyasa özeti, `chart_actions` (grafiğe çizer), `get_user_drawings`, alarm oluşturma/listeleme/silme, `web_search`, `x_search`.
  - **Görsel girdi:** grafik ekran görüntüsü ve kullanıcı çizimlerinin birleşimi.
  - Kullanıcının çizimleri sayısal anlamlarıyla bağlama eklenir.

---

## 12. Bilinen tuzaklar (yaşandı, çözüldü)

- **Parquet şema uyuşmazlığı:** null tipli `key_points` ve INT32 `market_cap_try` sorun çıkardı. Çözüm: pyarrow şemaları sabitlendi.
- **Sızıntı:** gold katmanında aynı gün teknik özellikler AUC'yi 0,68'e şişiriyordu. Özellikler bir gün geciktirilince AUC 0,58'e indi.
- **content_hash çakışması:** rutin günlük bildirimlerde FK hatası çıkıyordu. Çözüm: hash'e gün eklendi ve `load_serving_db`'ye çakışma koruması kondu.
- **S3 verisi kayboldu:** LocalStack community kalıcı değil. SeaweedFS'e geçildi. Göl kaybolursa `finsent rebuild-lake` kullanılır; doğruluk kaynağı MySQL'dir.
- **Gürültü bildirimleri:** raw'dan tekrar giriyordu. Çözüm: `_read_raw_disclosures` ve `extract_disclosures` içinde filtre.
- **KAP gövde metni:** RSC payload içeriyordu. Regex ile temizlendi, 702 satır düzeltildi.
- **USD dönüşümü:** döngü değişkeni çakışması vardı; ayrıca yavaştı (6,5 sn). Şimdi kur, sembolün kendi satırlarından okunuyor.
- **Breadth hesabı:** cumartesi EURTRY satırları yüzünden boş dönüyordu. `MAX(trade_date)` artık enstrümanları hariç tutuyor.
- **PHP ve MySQL:** tek tırnaklı PHP içinde MySQL `"instrument"` literal'i çift tırnakla yazılır.
- **Hızlı sayfa geçişi:** null element hataları veriyordu. Çözüm: `$()` bulamazsa ayrık bir div döndürür.
- **Açılış yarışı (2026-11-28):** `app.js` içindeki `boot()` `/health` yanıtını bekleyip `route()` çağırıyordu; sonraki betikler (`lab.js`, `paper.js`, `model.js`) o anda yüklenmemişse `#/takas`, `#/model`, `#/strateji`, `#/portfoy` sayfalarına doğrudan girişte "window.pageTakas is not a function" hatası çıkıyordu (betik değişip önbellekten gelmediğinde görüldü). Çözüm: `boot()` artık `DOMContentLoaded`'ı da bekliyor (`scriptsReady`).
- **Tahmin görevi 5 GB sınırında öldürülüyordu (2026-11-28):** `forecast.build_features` tüm geçmişi (2,3 mn satır × ~110 sütun, float64) tek parça hesaplıyordu; airflow konteyneri `OOMKilled` (çıkış kodu 137) oluyordu ve hisse tahminleri 6 Kasım'da kalmıştı. Çözüm: `build_features(raw, chunk_symbols=80, dtype="float32")`. Kesitsel yüzdelikler dışındaki her şey hisse bazında olduğu için hisseler 80'lik gruplar hâlinde işlenir ve her parça float32 saklanır; sonuç tek parça hesapla aynıdır (`test_features_in_pieces_equal_features_at_once`). Ayrıca fiyat aralıkları dört sütunluk bir kopyadan, özellik tablosu küçültüldükten sonra hesaplanır ve büyük silmelerden sonra `malloc_trim` çağrılır (`forecast._release_memory`). Yine de aynı anda başka ağır bir iş (yerelde model sepeti, Spark) koşturmayın. Not: geçmişin bağlama noktası üzerinden SQLite'tan okunması Windows'ta ~7 dakika sürüyor.

---

## 13. Strateji Laboratuvarı (2026-11-25)

Kullanıcı stratejisini doğal dille anlatır, Grok bunu çalıştırılabilir JavaScript'e çevirir, kod ekranda gösterilir ve düzenlenebilir, geçmiş verilerle sanal parayla test edilir.

**Mimari kararı:** backtest **tarayıcıda, Web Worker içinde** çalışır, sunucuda değil. Böylece LLM'in veya kullanıcının yazdığı kod sunucuda çalışmaz (güvenlik) ve PHP'ye ağır hesap binmez. Worker'da `fetch`/`XMLHttpRequest`/`importScripts` kapatılır; sonsuz döngüde sayfa worker'ı öldürür (45 sn backtest, 5 dk tarama).

| Dosya | Görev |
|---|---|
| `backend/public/assets/strategy/engine.js` | UMD (tarayıcı + Node). `ta` göstergeleri (sma, ema, rsi, macd, bollinger, atr, stochastic, adx, obv, highest/lowest, roc, zscore, ref, crossover/under), olay güdümlü günlük backtester, metrikler, `sweep` (parametre ızgarası), `walkForward` (eğitim/test ayrımı), `adjustCorporateActions` |
| `strategy/worker.js` | Kodu worker'da çalıştırır: `inspect`, `backtest`, `sweep`, `walkforward` mesajları |
| `strategy/templates.js` | 9 hazır strateji (SMA kesişimi, RSI dipten alım, Donchian/Turtle, MACD+trend, Bollinger, momentum rotasyonu, KAP haber duygusu, al-tut, düzenli birikim). Grok'a da örnek olarak gider |
| `strategy/nlp.js` | Anahtar yoksa / Grok hata verirse: Türkçe metinden en yakın şablonu ve sayıları çıkaran kural tabanlı çevirici (zarar kes / kâr al / iz süren stop parametrelerini gerekirse koda enjekte eder) |
| `assets/lab.js` | Arayüz (`window.pageLab`, `window.pageStrategies`). CodeMirror 5 (CDN, yüklenmezse düz textarea) |
| `src/Controllers/StrategyController.php` | `GET /api/strategy/status`, `GET /api/strategy/data` (çoklu sembol, sütunsal; ısınma için 420 gün ek geçmiş; kıyas serisi; günlük KAP duygu), `GET /api/strategy/universe?n&as_of` (o tarihteki en likit hisseler: hayatta kalma yanılgısı yok), `POST /api/strategy/generate|fix|review`, `GET/POST /api/strategies`, `GET /api/strategies/{id}`, `POST /api/strategies/{id}/delete` |
| `src/Services/StrategyAi.php` | Grok istemleri (`API_DOC` motorla senkron tutulmalı; PHP testi bunu denetler), json_schema yapılandırılmış çıktı, kural tabanlı `offlineReview` |
| `sql/schema.sql` → `strategies`, `paper_accounts`, `paper_trades` | Kayıtlı stratejiler (kod, ayarlar, son sonuç özeti). Eski veritabanlarında controller tabloyu `CREATE TABLE IF NOT EXISTS` ile kendisi kurar |

**Strateji API'si** (Grok'un yazdığı kod): `const strategy = { name, description, params: { k: { label, default, min, max, step } }, indicators(s, p, ta, sym), onBar(ctx, p) }`. Emirler `ctx.buy/sell/targetPercent/closeAll`, seçenekler `stopLoss/takeProfit/trailingStop/reason`. Tam liste: `StrategyAi::API_DOC` ve arayüzdeki "API" düğmesi.

**Simülasyon kuralları (dürüstlük için önemli):**
- Sinyal bar kapanışında, işlem **ertesi bar açılışında** (varsayılan; "sinyal kapanışı" seçeneği de var). Geçmişteki açılış fiyatı tahmini (= önceki kapanış), yani ertesi açılış pratikte sinyal kapanışıdır.
- Komisyon ve kayma her iki yönde; tam sayı lot; nakit eksiye düşmez; yalnızca alım (long).
- Stoplar bar içi yüksek/düşükle kontrol edilir; boşlukla açılışta açılış fiyatından çıkar; aynı barda stop ve hedef ikisi de değerse stop varsayılır (muhafazakâr).
- **Sermaye işlemi düzeltmesi:** BIST günlük limiti ±%10 olduğundan gece −%30 / +%75 üzeri sıçramalar bedelsiz/bölünme sayılır ve geçmiş fiyatlar ölçeklenir (enstrümanlarda kapalı). Ham veri düzeltilmemiş olduğu için gereklidir.
- KAP duygusu `event_returns.event_date` gününe (yoksa yayım gününe; 18:00 sonrası ertesi seansa) yazılır, işlem bir gün sonra olur: geleceği görme yok.
- Al-tut kıyası aynı hisselerin eşit ağırlıklı al-tut'udur; ek olarak BIST 100 / gram altın / USD kıyası.

**Arayüz özellikleri:** sohbetle yinelemeli düzenleme ("stop'u %5 yap"), hata satırı vurgusu ve "Grok ile düzelt", parametrelerden otomatik kaydırıcılar, TL/USD, en likit 10/20 sepeti, KPI'lar (CAGR, Sharpe, Sortino, maks. düşüş ve süresi, Calmar, kâr faktörü, piyasada kalma), sermaye ve düşüş eğrileri (log ölçek), fiyat grafiğinde AL/SAT işaretleri, "bugün ne yapardı?" sinyalleri, işlem listesi + CSV, aylık ısı haritası ve yıllık çubuklar, 1–2 parametre taraması (ısı haritası + aşırı uyum notu), eğitim/test, Grok (yoksa kural tabanlı) değerlendirme, kaydetme/listeleme. Taslak `localStorage`'da tutulur.

**Test ortamı notu:** Bulut oturumunda MariaDB kurulup snapshot tabloları (market_daily, disclosures, sentiment, event_returns, companies) yüklendi ve `php -S` ile Playwright uçtan uca testi yapıldı (CDN kütüphaneleri npm'den yerel servis edildi). Gerçek THYAO verisiyle SMA 50/200 (2021-11 → 2026-11): strateji yıllık +%52, al-tut +%76, BIST 100 +%45. Kazancın neredeyse tamamı tek işlemden geldi, sonra üç zararlı işlem oldu. Bu da al-tut'un neden zor geçildiğini gösteriyor.

**Nakit faizi ve risk:**
- "Nakit faizi (yıllık %)" ayarı (yalnızca TL'de): boştaki nakit takvim günü başına bileşik faiz kazanır. Aynı oranla "Mevduat" kıyas eğrisi çizilir.
- Sharpe ve Sortino, bu oranın üzerindeki **fazla getiriyle** hesaplanır; faizsizde ham getiriyle. Saf mevduatın Sharpe'ı ≈ 0.
- "Risk (Monte Carlo)" sekmesi: günlük getiriler 20 günlük bloklarla 1.000 kez yeniden örneklenir. Sonuçta p5/p50/p95 getiri, zarar olasılığı, olası en büyük düşüş, 60 örnek yol ve dağılım histogramı gösterilir.

**Sanal portföy (`#/portfoy`, `PaperController`, `assets/paper.js`):**
- Tablolar: `paper_accounts` (başlangıç bakiyesi, komisyon) ve `paper_trades`. Pozisyonlar işlemlerden yeniden oynatılarak hesaplanır (`replay`, ortalama maliyet, gerçekleşen K/Z).
- Emir fiyatı: Yahoo gecikmeli fiyatı (yalnızca son kapanıştan yeniyse), yoksa son kapanış.
- Değerleme günlük kapanışla yapılır; BIST 100 ile kıyaslanır.
- API: `GET/POST /api/paper`, `GET /api/paper/{id}`, `POST /api/paper/{id}/order` (`preview: true` ile önizleme), `/reset`, `/delete`.
- Laboratuvarda "Sanal portföye uygula" düğmesi bugünün sinyallerini portföye emir olarak gönderir.

**Asistan entegrasyonu:**
- Yeni ajan araçları: `open_strategy_lab` (NDJSON `type: lab` olayı; tarayıcı `#/strateji`'ye gider, açıklamayı koda döktürür ve test eder), `get_saved_strategies`, `get_paper_portfolio`.
- Asistan → laboratuvar akışı sahte bir xAI sunucusuyla uçtan uca test edildi.

**Ek özellikler (2. tur):**
- "Tutarlılık" sekmesi (`engine.rollingWindows`): her günü başlangıç sayıp 1 ve 3 yıllık kayan pencerelerde al-tut'u geçme oranını, kârlı pencere oranını ve en kötü/ortanca/en iyi pencereyi gösterir. Kayan 1 yıllık getiri grafiği de var.
- Dışa/içe aktarma: `.finsent.json` (`format: finsent-strategy`, kod + ayarlar) veya düz `.js` dosyası. Dosya adları ASCII'ye çevrilir; Chromium ASCII olmayan adları "download" olarak kaydedebiliyor.
- Kayıtlı stratejiler sayfasında birden fazla strateji seçilip ortak bir dönemde yan yana test edilir (logaritmik ölçekte, 100'e endekslenmiş eğriler).
- Zaman dilimi: günlük / haftalık / aylık (`engine.aggregateBars`, `config.timeframe`, `ctx.timeframe`). Haftalık mum haftanın son işlem günüyle etiketlenir, böylece emirler dönem kapandıktan sonra gerçekleşir. Grok şeması `timeframe` alanı döndürür. Veri ucu `warmup_days` ile daha uzun ısınma geçmişi verir (haftalık 1800, aylık 4500 gün). Düşüş süresi takvim günüyle ölçülür.
- Kod kontrolü ve backtest ayrı worker'larda çalışır; yazarken yapılan kontrol uzun bir taramayı öldürmez.

- Endekse göre ölçümler (`engine.relativeMetrics`): beta, yıllık Jensen alfası, korelasyon, takip hatası, bilgi oranı. "Ayrıntılı ölçümler"de ve Grok değerlendirme raporunda yer alır.
- Risk tabanlı büyüklük: `ctx.buy(sym, { riskPercent: 1, stopLoss: 0.05 })` stop olursa sermayenin %1'ini kaybettirecek büyüklükte alır (nakitle sınırlı).
- Push 403 verdiği için kullanıcıya `finsent-strateji-lab.bundle` (git bundle) gönderildi; GitHub erişimi düzelince commit'ler doğrudan push'lanmalı.

- Otomatik düzeltme: Grok'un ürettiği kod derlenmez veya ilk backtest'te çalışma hatası verirse hata mesajıyla `/api/strategy/fix` **bir kez** otomatik çağrılır, sonra test yeniden çalışır (sohbette "Kod hata verdi, Grok otomatik düzeltti" görünür). Zaman aşımı (sonsuz döngü) otomatik düzeltilmez. Sahte xAI sunucusuyla uçtan uca test edildi.

**Kod incelemesi (bağımsız ajan) ve düzeltmeler:**
- *Yeniden dengeleme:* `targetPercent` emirlerinin yönü (azaltma/artırma) gerçekleşme anında belirlenir. Azaltmalar satışlarla birlikte önce çalışır (`executeBatch`). Önceden rotasyon stratejilerinde nakit atıl kalıyordu ve sonuçlar yanlıştı.
- *Stop değerleri:* `normPct` ile stop/hedef değerleri tek yerde yorumlanır: `1` = %1, `0.05` = %5. `setStop` de yüzde kabul eder. `riskPercent` stop olmadan emri atlar ve uyarı verir; önceden tüm nakitle alım yapıyordu.
- *Paylaşılan durum:* `ta` dondurulmuştur. `sweep` her kombinasyonu yeniden derler, böylece üst düzey değişkenler kombinasyonlar arasında taşınmaz. `fill: close` modunda da "bugünün sinyalleri" dolu gelir. Sinyaller `side: 'target'`, `targetPercent`, `shares` ve `amount` taşır; "Sanal portföye uygula" bunları aynı anlamla emre çevirir.
- *Sandbox:* Strateji kodu `/assets/strategy/sandbox.js` içinde çalışır. Bu dosya `public/index.php` tarafından engine.js ile worker.js birleştirilerek üretilir ve `CSP: default-src 'none'; script-src 'unsafe-eval'; connect-src 'none'; worker-src 'none'` başlığıyla sunulur. fetch, XHR, iç içe Worker, EventSource ve `import()` engellidir; bu, tarayıcıda kaçış denemeleriyle doğrulandı. Worker'ın `postMessage`'ı strateji kodundan gizlenir.
- *XSS:* Parametreler worker'da yalnızca sayı ve mantıksal değer olarak dışarı çıkar ve öznitelikler sayıya zorlanır. Kayıtlı listede `trades` biçimlendirilir.
- *Sanal portföy:* Emirler hesap satırı kilitlenerek (`FOR UPDATE`) işlemde yazılır. Fiyat kaynağı etiketi sütuna sığacak şekilde kısaltıldı.

**Stratejiyi takip et (sanal portföy):**
- Portföy sayfasında kayıtlı bir strateji portföye bağlanabilir (`POST /api/paper/{id}/link {strategy_id}`, `paper_accounts.strategy_id`).
- Sayfa her açıldığında strateji kendi ayarlarıyla son 1 yıl + ısınma verisinde tarayıcıda çalıştırılır (`window.labSignalsFor`) ve bugünün sinyalleri listelenir.
- "Sinyalleri uygula", laboratuvarla ortak `window.labApplySignals` fonksiyonunu kullanır: hedef ağırlık, kısmi satış ve tutar aynı anlamla emre çevrilir.
- Aynı gün aynı stratejiden işlem varsa "bugün zaten uygulandı" gösterilir ve düğme kapatılır.

**Sunucu tarafında günlük takip (tarayıcı kapalıyken):**
- Yeni `strategy-runner` servisi (`node:22-alpine`, `strategy-runner/runner.js`): `network_mode: none`, `read_only`, `cap_drop: ALL`, `no-new-privileges`, 512 MB ve 64 süreç sınırı. Veritabanı şifresi yok.
- Airflow ile tek bağlantısı `strategy-jobs` volume'üdür. Airflow `in/<id>.json` yazar (geçici dosya + rename), runner `out/<id>.json` döndürür.
- Strateji kodu Node `vm` ile **boş bir bağlamda** çalışır: içeri yalnızca JSON metni girer; `process`, `require`, zamanlayıcı ve dosya sistemi yoktur; zaman aşımı 60 sn. Testlerde constructor üzerinden kaçış denemeleri de doğrulandı.
- Airflow görevi `paper_follow` (`load_serving_db`'den sonra) `finsent.paper_follow.run()`'ı çağırır. Bağlı her hesap için PHP API'den strateji, veri ve hesabı alır, runner'a iş gönderir, dönen emirleri `/api/paper/{id}/order` ile verir (önce satışlar). Aynı gün aynı stratejiden işlem varsa atlar. Elle çalıştırma: `finsent paper-follow`.
- Sinyal→emir çevirisi `assets/strategy/apply.js` ile laboratuvar, portföy sayfası ve runner'da ortaktır.
- Yerelde gerçek runner + PHP + MariaDB ile entegrasyon testi yapıldı (hedef %40 → %39,8; ikinci çalıştırma atlandı). Docker daemon olmadığı için compose servisi bu oturumda ayağa kaldırılamadı. **İlk kurulumda `docker compose build airflow && docker compose up -d` gerekir** (yeni modül imaja girer, runner servisi başlar).
- Testler: `backend/tests/js/runner.test.js`, `pipeline/tests/test_paper_follow.py`.

**Açık fikirler:** gün içi bar desteği, açığa satış, sanal portföyü bir stratejiye bağlayıp her gün otomatik uygulamak (DAG görevi).

---

## 14. Hisse fiyat aralıkları (2026-11-26, `stock_range.py`, payload `ranges` / `range-v1`)

Yön yazı-turaya yakın, ama oynaklık kalıcı olduğu için tahmin edilebilir. Altın aralık modeli tüm hisse kesitine genişletildi.

- **Model:** tek, havuzlanmış log-lineer regresyon: sonraki 20 günün gerçekleşen oynaklığı ~ hissenin 5/20/60 günlük oynaklığı + BIST 100'ün 20 günlük oynaklığı. Standart getiri `z = fwd_h / (vf·√(h/252))` için son 10 yılın ampirik kantilleri, tahmin oynaklığının üç dilimine (sakin / orta / oynak) göre ayrı.
- **Sermaye işlemi:** |günlük hareket| > %25 olan günler oynaklık hesabına girmez; çevresindeki pencereler (`clean`) fit'ten çıkarılır.
- **İleri yürüyen test (2012–2026, yalnızca önceki veriyle fit), 1,5 M gözlem:**

| Ufuk | %90 bant kapsaması | %68 bant kapsaması | Ort. %90 genişlik | Naif (20g oynaklık + normal) %90 kapsama |
|---|---|---|---|---|
| 1 gün | %89,0 | %65,8 | %9,5 | %87,6 |
| 5 gün | %89,0 | %65,1 | %22,0 | %85,9 |
| 20 gün | %88,7 | %65,2 | %48,0 | %82,8 |

  Oynaklık dilimine göre %90 kapsama: sakin %90,2, orta %88,7, oynak %87,7 (20 gün). Zayıf yıllar: 2020 (COVID) %77, 2026 %82; rejim kırılmalarında bant dar kalıyor.
- **Üretim:** `forecast.run()` aralıkları her gün hesaplar (628 hisse ~2,5 sn) ve her hissenin v2 payload'una `ranges` olarak ekler. Kapsama çalışması model yeniden eğitildiğinde (haftalık) ya da dosya yoksa yenilenir: `data/models/stock_range_study.json`. Hata olursa yalnızca bantlar düşer, yön tahmini yazılır.
- **UI:** hisse sayfasındaki tahmin kartında "Olası fiyat aralığı" (altın kartıyla ortak `rangeBlock` / `drawRange`), "1 aylık aralığı grafikte göster" düğmesi.
- **Ajan:** `get_forecast` hisseler için `price_ranges` döndürür; "fiyat nereye gidebilir" sorularında yön yerine aralık kullanması istenir.
- **Testler:** `pipeline/tests/test_stock_range.py` (kalibrasyon, sermaye işlemi, geleceği görmeme, önbellek).

## 15. Gümüş aralık modeli (2026-11-26)

- `gold_forecast.TARGETS` artık `XAUUSD`, `ALTIN`, `XAGUSD` (ons gümüş), `GUMUS` (gram gümüş = SI=F × USD/TRY ÷ 31,1035). Her hedefte `metal` ve `tl` alanı var. Özellikler hedef metalin kendi fiyatından hesaplanır; makro girdiler aynıdır. Payload'da `metal: "GOLD"|"SILVER"`.
- **İleri yürüyen sonuç (2012–2026):** yön AUC 0,48–0,53, yani gümüşte de yön tahmin edilemiyor. %90 bant kapsaması: XAGUSD %89,4 / %89,9 / %90,5, GUMUS %89,1 / %88,9 / %88,7 (1/5/20 gün). Ortalama 1 aylık %90 bant genişliği ~%28 (altında ~%15-18).
- **Kurallar:** ons gümüşte "12 ay momentum > 0" (yıllık %5,1, düşüş −%57) ve "DXY < 200g" (%3,8) al-tut'u (%2,3, düşüş −%68) geçti. Gram gümüşte hiçbiri geçmedi. Arayüz bu cümleyi artık veriden üretiyor ve "olası şans" uyarısı ekliyor.
- DAG: `gold_study.json`'da bir hedef eksikse çalışma haftayı beklemeden yeniden yapılır.
- UI: `GOLD_FC` gümüşleri de içerir; metin metal adına göre değişir ("gümüşe destek / baskı"). Fiyat ekseni: USD fiyatı ≥ 100 ise 2 ondalık (`priceDec`), küçük USD fiyatlarında 3.

## 16. Olumsuz KAP bildirimi rozeti (2026-11-26)

- **Olay çalışması** (`scripts/negative_news_study.py <release klasörü>`): BIST 100'e göre anormal getiri, aynı aydaki nötr bildirimlere göre arındırılmış, t değeri aylara göre kümelenmiş.

| Grup | n | 5 gün | 20 gün | t (ay) | Negatif yıl |
|---|---|---|---|---|---|
| Güçlü olumsuz (skor ≤ −0,7) | 565 | −%0,9 | **−%1,6** | −2,3 | 5/6 |
| Diğer olumsuz | 8.436 | %0,0 | −%0,4 | −1,1 | 4/6 |
| Olumlu | 36.712 | +%0,1 | +%0,1 | 0,0 | – |

  Önceki "olumsuzlarda −%0,5" bulgusunun büyük kısmı güçlü olumsuzlardan geliyor. Ani tepki (olay günü) neredeyse sıfır; etki yavaş yayılıyor. Hafif olumsuzlar rozet göstermez.
- `Services/NewsAlert.php`: son 20 işlem gününde skor ≤ −0,7 olan (lexicon dışı) bildirimler. Çalışma rakamları `NewsAlert::STUDY` sabitinde; veri yenilenince betik tekrar çalıştırılıp sabit güncellenmeli.
- API: `GET /api/news-alert/{symbol}` → `{active, items[], study}`.
- UI: hisse sayfası başlığının altında kırmızı kenarlı uyarı kutusu (konu, kaç işlem günü önce, Grok'un ana noktaları, etki büyüklüğü, "satış sinyali değil" notu, KAP linki yalnızca `https://` ise).
- Ajan: `get_disclosures` çıktısında `negative_news_alert` alanı (kanıt ve "risk notu, satış sinyali değil" talimatıyla).
- Veritabanı boşken uç doğrulandı (`active:false`). Veri yüklendikten sonra gerçek bir hissede gözle kontrol edilmeli.

## 17. KAP konu bazında olay çalışması (2026-11-26, `kap_topics.py`)

- **Konular:** KAP konu satırından ("Yeni İş İlişkisi", "İhale Süreci / Sonucu", "Payların Geri Alınması"…). Sermaye artırımı metinden bedelsiz / bedelli diye ayrılır (Türkçe `İ` için `tr_lower`: Python `"BEDELSİZ".lower()` eşleşmiyordu). Genel "Özel Durum Açıklaması" Grok'un `event_type`'ıyla ayrılır.
- **Ölçüler:** olay günü tepkisi ve olay günü kapanışından sonraki 5/20 işlem günündeki kayma (haberi gördükten sonra hâlâ yakalanabilecek fark). BIST 100'e göre anormal getiri, ayın **tüm hisse-günlerindeki** ortalama anormal getiri × pencere uzunluğuyla arındırılır. Bildirim günlerinin ortalamasıyla arındırmak büyük etkileri diğer konulara bulaştırıyordu (testte görüldü). t değeri aylık ortalamalarla hesaplanır. Sözlü yorum (`verdict`): |t| ≥ 3 tepki → "aynı gün fiyatlanıyor"; |t| ≥ 2,5 kayma ve en fazla bir yıl ters yön → "sonrasında…".
- **Sonuçlar (2021–2026):**

| Konu | n | Olay günü | 20 gün sonra | Yorum |
|---|---|---|---|---|
| Bedelsiz sermaye artırımı | 1.872 | +%1,0 (t 7,5) | **−%2,4** (t −3,0, 6/6 yıl) | sonrasında geri veriyor |
| Yeni iş ilişkisi | 2.999 | +%1,2 (t 13) | +%0,7 (t 1,0) | aynı gün fiyatlanıyor |
| Olağan dışı fiyat hareketi | 1.315 | +%1,9 | +%0,8 | aynı gün |
| İhale | 1.203 | +%0,8 (t 6) | +%1,2 (t 1,2) | aynı gün |
| Bedelli sermaye artırımı | 846 | −%1,2 (t −5) | −%1,5 (t −0,7) | aynı gün |
| Pay geri alımı | 9.947 | +%0,3 (t 4,4) | +%1,6 (t 2,2, 4/6 yıl) | aynı gün; kayma sınırda |
| Temettü, genel kurul, dava, kredi notu, içeriden alım-satım | – | ~0 | anlamlı değil | belirgin etki yok |

  Sonuç: haberlerin çoğu aynı gün fiyatlanıyor. Kalıcı ve tutarlı tek kayma bedelsiz sonrası geri verme. Maliyetler dahil değil.
- **Üretim:** `finsent kap-topics` → `research_results['kap_topics']`. DAG görevi `kap_topics`, `direction_forecast`'tan sonra çalışır (ikisi de tüm fiyat geçmişini yüklüyor; bellek), `trigger_rule=all_done`, haftada bir (sonuç 7 günden yeniyse atlar). Betik: `scripts/kap_event_type_study.py <release klasörü>`.
- **API/UI:** `GET /api/kap-topics`. Bildirimler → Etki sekmesinde "Konuya göre: tepki ve sonrası" tablosu (t değerleri, yıl tutarlılığı, yorum etiketi).
- **Ajan:** `news_impact_study` çıktısında `topic_study`.
- **Testler:** `pipeline/tests/test_kap_topics.py` (sentetik aynı gün tepkisi ve kayma ayrımı, bedelsiz/bedelli ayrımı, sağlayıcı önceliği).

## 18. Bedelsiz sinyali tahmin modeline eklendi mi? Hayır (2026-11-26)

- `scripts/forecast_bonus_lab.py <release klasörü> <çalışma klasörü>`: `bonus_since` (bedelsiz bildiriminden bu yana işlem günü, en fazla 60) ve `bonus_20` özellikleri. Endeksi geçme hedefi, 2023 / 2024 / 2025–26 katmanları, 2021'den eğitim (haber laboratuvarıyla aynı düzen).
- **Sonuç:** BONUS ve BASE metrikleri 1/5/20 gün için **birebir aynı** (20 gün AUC .5231, IC .091). Model özellikleri hiç kullanmadı: `min_samples_leaf=3000` iken eğitimdeki bedelsiz penceresi satırları (her 3 satırdan 1'i) birkaç bin, bölünme oluşmuyor.
- **Pencere kontrolü (20 gün, endeksi geçme oranı, test katmanlarında):** 2023 pencere %42,9 / diğer %45,3; 2024 %40,3 / %45,4; 2025–26 **%45,7 / %40,8** (ters). Model penceredeki ve dışındaki satırlara neredeyse aynı olasılığı veriyor.
- **Karar:** eklenmedi. Olay ortalamasındaki −%2,4 gerçek, ama satır düzeyinde 2025–26'da yön değiştirdi ve model kapasitesiyle yakalanamıyor. Kullanıcıya yalnızca bilgi olarak gösteriliyor (Etki sekmesi, ajan). Yaprak sınırını düşürmek aşırı uyum riskiyle bütün modeli değiştirir; denenmedi.
- Not: `data/` klasörü Linux sunucuda uid 50000'e ait; ajan oraya yazamıyor. Laboratuvar dosyaları scratchpad'de üretildi.

## 19. Kod incelemesi düzeltmeleri (2026-11-26)

Bağımsız inceleme (`/code-review`) bulguları ve yapılanlar:
- **Tatilde çift emir (sanal portföy takibi):** `already_applied` yalnızca "bugün işlem var mı"ya bakıyordu. Hafta içi bir tatilde son bar hâlâ dünkü olduğu için aynı emirler tekrar veriliyordu. Emir notlarına artık sinyalin veri günü yazılıyor: `"<strateji>: [veri YYYY-AA-GG] <neden>"`. Bu not laboratuvar, portföy sayfası ve günlük takip görevinde ortak. Aynı veri gününün sinyalleri ikinci kez uygulanmıyor. Portföy sayfasındaki "uygulandı" kontrolü de UTC tarihi yerine bu işarete bakıyor.
- **Portföy sayfası:** sinyal yokken `#pp-apply` null olduğu için hata kutusu çıkıyordu; giderildi.
- **Günlük takip:** JSON olmayan hata sayfası (502 / PHP fatal) kalan emirleri durdurup verilenleri özetten düşürüyordu. Artık hata kaydediliyor ve döngü devam ediyor.
- **Olumsuz KAP rozeti:** istek sürerken başka hisseye geçilirse rozet yanlış sayfaya yazılabiliyordu. Artık yazmadan önce adres kontrol ediliyor. Ayrıca iki LLM sağlayıcısının skorladığı bildirim iki kez sayılıyordu; artık tekilleştiriliyor.
- **Kural tabanlı çevirici:** "endekste düşüşte gümüşe geç" gümüşü riskli bacak yapıyordu. Güvenli limanlar (ALTIN, XAUUSD, GUMUS, XAGUSD, USDTRY) artık hiçbir zaman riskli bacak olmuyor; kullanıcının söylediği liman güvenli bacak oluyor.
- **Gümüş kartı:** altına göre tanımlı "destek / baskı" etiketleri gümüşte gizlendi.
- Testler: `test_paper_follow.py` (tatil, HTML hata sayfası), JS çevirici testi.

---

## 20. Model sepeti (2026-11-28, `alpha.py`, payload `basket-v1`)

Kullanıcının isteği: "BIST'in bir açığını yakala, otonom strateji". Ayrıntılı araştırma notu: [docs/model_sepeti.md](docs/model_sepeti.md).

**Soru:** v2 tahminlerinin sıralama gücü biliniyordu (IC ≈ 0,10); bununla gerçek emirlerle para kazanılabilir mi?

**Test kuralları (`alpha.py` başlığında da yazılı, değiştirmeyin):**
- Sinyal t kapanışından sonra bilinir; pozisyon **t+1 kapanışında** açılır.
- Evren: her gün, 60 günlük medyan işlem hacmine göre en büyük 200 hisse (o günün bilgisiyle).
- |günlük hareket| > %25 sermaye işlemidir, getirisi sıfırlanır. Tavanda kilitli hisse alınmaz, tabanda kilitli satılmaz.
- İleri yürüyen eğitim: test yılının modeli, hedefi yıl başlamadan önce tamamen bilinen satırlarla eğitilir. Hedef: sonraki 20 işlem günü getirisinin evrendeki sırası. Model: `HistGradientBoostingRegressor`, 33 özellik + kesitsel yüzdelikleri, hiperparametre ayarı **yapılmadı**.
- Sepet: en yüksek puanlı 20 hisse, eşit ağırlık, 20 işlem gününde bir; el değiştirme maliyeti düşülür; 20 başlangıç gününün ortalaması.

**Sonuç (2017–2026, işlem başına %0,15):** sepet yılda %53,3, evren %36,2, BIST 100 %30,8. Evren üstü **+%12,6** (t 3,8; 10/10 yıl); %0,30 maliyetle +%9,9 (t 3,0). En büyük düşüş −%51 (evren de −%51). Dolar bazında +%17,0 / +%3,9 / −%0,3.

**Sağlamlık (`scripts/edge_robust.py`, `edge_profile.py`):**
- Rastgele sepetler −%4,8 (simülatör şişirmiyor). Yahoo düzeltilmiş fiyatlarla sonuç aynı. Sepet boyutu 10–50 ve yenileme 10–40 gün aralığında +%9 … +%14.
- Basit kurallar açıklamıyor: "sakin hisse" −%1,1, "zirveye yakın" +%7,6 (t 1,7); modelin farkının %23'ü.
- **Zayıf yerler:** en likit 100 hissede +%3,5 (t 1,0); 2017–2019'da +%5,2 (t 1,0); veride borsadan çıkan hisse yok (586'da 2).
- Beceri alt uçta: en düşük puanlı beşte bir −%1,5 / 20 gün, en yüksek +%1,0. Düşük puanlılar oynak, yeni tavan yapmış, zirvesinden uzak.
- 5 günlük model: maliyetsiz +%12,1, %0,15 ile +%3,5 (t 0,7). **Kullanılmıyor.**
- 1 gün gecikme, 5 günlük IC'yi 0,110'dan 0,092'ye indiriyor; tek başına kısa vadeli dönüş etkeni gecikmeyle sıfırlanıyor.

**Üretim:**
- `alpha.run()` (DAG görevi `model_basket`, `kap_topics`'ten sonra; CLI `finsent model-basket [--refit] [--full-history] [--no-follow]`). İlk çalıştırma ~4 dk (10 yıllık model + 496 bin skor satırı), sonrakiler ~1 dk. ~2 GB bellek.
- Yıllık modeller `data/models/alpha_basket_v1.joblib`. Geçmiş yılın modeli değişmez; yeni yıl gelince yeni model eğitilir.
- Çıktı: `research_results['model_basket']` (kanıt, eğriler, yürürlükteki sepet, giren/çıkan, en düşük 20, tavan/taban kilitleri) ve `model_scores`.
- Sinyal günleri: 2017-01-02'den itibaren her 20. işlem günü (`alpha.signal_days`). Sepet sinyal günü akşamı seçilir, bir sonraki işlem gününün kapanışında geçerli olur.
- `basket_follow.py`: `paper_accounts.model_basket = 1` olan sanal portföyleri PHP API üzerinden eşit ağırlığa getirir. Sinyal gününde emir vermez; aynı sinyali iki kez uygulamaz (not etiketi `[sinyal YYYY-AA-GG]`); hedefin %10 yakınındaki pozisyona dokunmaz; %0,5 nakit bırakır.
- API: `GET /api/model-basket`, `GET /api/model-score/{symbol}`, `POST /api/paper/{id}/link {model_basket: true}`.
- UI: `#/model`; hisse sayfasında tahmin kartının üstünde model sırası; portföy sayfasında "Model sepeti (otomatik)" seçeneği.
- Ajan: `get_model_basket` (kanıt ve sınırlarla; "tavsiye değil" talimatıyla).
- Testler: `pipeline/tests/test_alpha.py` (gecikme, sermaye işlemi, kilit, ileriyi görmeme, eğitim kesimi, simülatör), `test_basket_follow.py`.

**Model ayarına duyarlılık (`scripts/edge_sensitivity.py`, dokuz ayar, hepsi raporlandı):** başka tohumlar +%11,6 … +%12,8; daha küçük model +%12,6; çok daha büyük model **+%7,1 (t 1,8)**; yalnızca yüzdelikler +%9,1; oynaklık özellikleri olmadan +%11,7; doğrusal model **+%4,1 (t 1,1)**. Yani sepetin evren üstü farkı modele göre **+%4 ile +%13** arasında. Her ayarda değişmeyen: en düşük puanlı beşte bir %1,2–%1,7 geride. Rakamlar `alpha.SENSITIVITY` sabitinde tutulur ve Model sayfasında tablo olarak gösterilir; model değişince betik yeniden çalıştırılıp sabit güncellenmeli.

**Sanal izleme başladı (2026-11-28):** "Model sepeti" adlı sanal portföy (id 2, 100.000 ₺, binde 1,5 komisyon, `model_basket = 1`) oluşturuldu ve 26 Kasım sinyali 27 Kasım kapanışıyla uygulandı (20 emir). Bundan sonra günlük DAG kendiliğinden yeniler.

**Açık sorular:** canlı (sanal) izleme sonuçları birikince sınamayla karşılaştırılmalı. Evren 100 hisseye daraltılırsa kullanılacak ayrı bir model denenmedi. Kısa satış (VİOP) tarafı denenmedi.

## 21. Takas verisi (2026-11-28, `takas.py`)

**Kaynak:** myfinans.net'in girişsiz WebSocket'i `wss://myapi.agency:443`. Bağlantı başına tek metin komutu, tek JSON yanıt; sunucu yanıttan sonra bağlantıyı kapatır.

| Komut | Yanıt |
|---|---|
| `takasanaliz,ASELS,20261127` | `p` fiyat, `t` saklamadaki toplam lot, `i[]`: `rc` kurum kodu (`CIY.B`), `a` lot, `dd`/`wd`/`md`/`qd` 1 gün / 1 hafta / 1 ay / 3 ay değişim. İşlem günü değilse ya da sembol yoksa `{}`. Geçmiş en az 2015'e iniyor. |
| `akdh,ASELS,20261127/to/20261127` | Bir hissenin aracı kurum dağılımı: kurum başına alış / satış lotu ve tutarı. Tarih aralığı verilirse **aralığın toplamı** döner, gün gün değil. §26'da dengesiz hisseyi çözmek için kullanılıyor. |
| `akdk,YKR,…/to/…` | Bir kurumun bütün araçlardaki alış / satışı (paylar `KOD.E.BIST`, varantlar `.V.BIST`). §26'nın asıl komutu: bir gün ~90 istekle tam alınıyor. |
| `paragiris` | Her hissenin sunucuda önbellekte duran **son `akdh` yanıtı** (hangi tarih aralığı sorulduysa o; başkalarının isteğiyle değişir), tek yanıtta 4,6 MB. Gün içinde canlı veri sorulmuş hisselerde `needLicence` kalıyor. **Güvenilir değil, kullanılmıyor.** |
| `piyasa` | Endeks ve döviz özeti. |

Kurum adları `pipeline/finsent/resources/brokers_tr.json` içinde (113 kod; sitenin kendi etiketleri). `kind`: `foreign` yalnızca kaynağın "Yabancı" diye etiketlediği saklama hesapları (CIY, DBY); `fund` XEM / XYA / XYO.

**Kurallar:** dürüst UA, 0,5 sn aralık, en çok 2 eşzamanlı bağlantı, her yanıt ham + ayrıştırılmış olarak `data/market/takas.db`'ye (SQLite: `snapshot`, `holding`, `empty`, `raw`), art arda 15 hata olursa durur. Uzun geçmiş çekimi `takas.backfill.lock` dosyası bırakır; günlük görev bu varken çalışmaz (tek SQLite yazarı, kaynağa tek istek akışı).

**Geçmiş:** `finsent takas-backfill --start 2021-01-01 --end 2026-11-27 --freq M --top 300` (her ay sonu, o tarihte en likit 300 hisse; ~21 bin istek, ~3 saat). Yeniden çalıştırılabilir: eksikleri tamamlar. Haftalık / günlük için `--freq W|D`.

**Günlük:** DAG görevi `takas` (`takas.run`): son 5 işlem gününden eksik olanları tüm işlem gören hisseler için çeker (~630 istek/gün), sonra MySQL'i yeniler. Günün dosyası akşam geç yayımlanır; deneme sembolleri (THYAO, GARAN, ASELS) boş dönerse gün "henüz yayımlanmadı" sayılır ve bir sonraki çalışmaya bırakılır (boş olarak kaydedilmez).

**Türetilen değerler (`takas.features`):** yabancı saklama payı, fon payı, ilk 1 / 5 kurum payı, HHI, artıran / azaltan kurum sayısı, bir ay önceki ilk 5 kurumun pay değişimi. Saklamadaki toplam lot %3'ten fazla değiştiyse (bedelsiz, bedelli, yeni pay) değişim değerleri boş bırakılır: herkesin lotu birlikte arttığı için "kim aldı" sorusunu yanıtlamaz.

**Sunum:** `takas_daily` (hisse × gün), `takas_holdings` (her hissenin en güncel dökümü; her yüklemede yenilenir), `brokers`. API: `GET /api/takas`, `/api/takas/{symbol}` (`fund_lines`: hissenin fon payı bantları), `/api/takas/broker/{code}`, `/api/takas-study` (`overlay`: fon payı sağlaması). UI: `#/takas`, hisse sayfasında "Takas: hisse kimde duruyor?" kartı, model sepeti tablosunda "Fon payı" sütunu. Ajan: `get_takas`.

**Sinyal çalışması (71 ay sonu, 2021-01 … 2026-11; ayrıntı [docs/takas_sinyalleri.md](docs/takas_sinyalleri.md)):**
- `scripts/takas_study.py --end 2026-11-27 --save`: baştan belirlenmiş 12 sinyal, sonraki 20 işlem günü. **Değişim sinyalleri işe yaramıyor** (yabancı payı 1 aylık değişim: ilişki 0,001, t 0,1). **Düzeyler bilgi taşıyor:** fon payı ilişki 0,101 (t 7,2; 6/6 yıl), yabancı payı 0,090 (t 5,3). Fiyat modeliyle birlikte anlamlı kalan tek sinyal fon payı düzeyi (t 3,0).
- `scripts/takas_overlay_lab.py --end 2026-11-27 --save` (sonuç `research_results['takas_overlay']`): fon payı likidite / oynaklık / momentum kontrolüyle de kalıyor (+%2,2 / 20 gün, t 3,0). Bilgi alt uçta: fonların tutmadığı ya da %1'den az tuttuğu hisseler (hisse-ayların %35'i) ayda %1,1–1,8 geride.
- **Sepete eklenmedi:** fon payı en düşük beşte biri çıkarmak model sepetine yılda +%1,3 (t 1,0); ortalama almak ya da üst yarıyla sınırlamak kötüleştiriyor. Yalnızca fon payına göre sepet evrenin −%5,7 gerisinde, düşüş −%82.
- **İki risk göstergesi (uygulamada bilgi olarak):** yatırım fonu (XYA) payı %30'u aşan hisseler ortalamada en iyi grup ama en kırılganı (aylık %30+ kayıp sıklığı 2026 Ağustos'undan önce %4,5, ötekilerde %1,2; Eylül–Ekim 2026 düşüşünde ortalamanın 26 puan gerisinde). Emeklilik fonu (XEM) payı %5'i aşanlarda aynı sıklık %0,3; düşüşte 11 puan önde.
- **Sınır:** fon payı sonuçlar görüldükten sonra öne çıkarıldı; bağımsız dönemde doğrulanmadı. Kaynak 2015'e iniyor: 2015–2020'yi indirip (`takas-backfill --start 2015-01-01 --end 2020-12-31`, ~3 saat) aynı betikleri koşmak asıl sağlama olur. Kullanıcıya önerildi.
- Bantların sınırları betikte; PHP `TakasController::fundBand` kayıtlı sonuçtaki `upper` değerlerini kullanır (birim testi `backend/tests/php/run.php`). Betik yeniden koşulmadıkça arayüzdeki rakamlar değişmez.

**Dikkat:**
- Takas T+2 yansır ve virmanları içerir; pay değişimi alım-satımla aynı şey değildir.
- "Yabancı" saklama hesapları yurt dışından işlem yapan yerlileri ("bıyıklı yabancı") de içerir.
- **Lisans:** bu veriler lisanslı piyasa verisidir, site yeniden yayımlıyor. Kişisel araştırma için bu istek hızında kullanılıyor; ürün olarak satılacaksa kendi veri lisansı gerekir. Kullanıcıya söylendi.
- Windows'ta `data/` bağlama noktası üzerinden aynı SQLite dosyasına hem ana makineden hem konteynerden aynı anda yazmayın.

## 22. Eksik günlerin tamamlanması (2026-11-28)

**Sorun:** stack kapalıyken kaçan günler hiç yüklenmiyordu. DAG yalnızca kendi gününü işler, `catchup=False`. Yahoo çubukları `bist_updates.db`'ye geliyordu ama MySQL'e yalnızca o günün penceresi yüklendiği için hisse fiyatları ve KAP 9 Kasım'da kalmıştı (14 işlem günü eksik).

**Çözüm:** `jobs.catch_up` (DAG görevi `catch_up`, `refresh_market`'tan sonra, `ingest_market` / `ingest_kap`'tan önce; CLI `finsent catch-up`).
- `jobs.missing_days`: son 45 günde, MySQL'de hisse çubuğu olmayan işlem günleri.
- Boşluk **tek pencere** olarak yüklenir (uzun boşlukta en çok 14 günlük parçalar): fiyat, KAP **yalnızca liste verisi** (günde bir istek, bildirim metni yok), toplu Grok skoru, örüntüler, MySQL. Kaynağında çubuğu olmayan gün (takvimde olmayan tatil) atlanır, pencere o günde bölünür.
- Hata fırlatmaz; KAP hız sınırına takılırsa durur, kalan günler sonraki çalışmaya kalır. Açık pencere verilen (parametreli) çalıştırmalarda atlanır.
- 10 işlem günü ~9 dakikada yüklendi (KAP listesi 30 sn, 1.370 bildirimin Grok skoru ~7 dk).

**Ders:** ilk sürüm her günü ayrı ayrı, günde 150 bildirim metni indirerek oynatıyordu (KAP metinleri zaten hız sınırına takıldı). 20 dakikada 4 gün yüklenince kullanıcı itiraz etti; tarihçenin nasıl kurulduğuna (`cli.backfill_kap` + `rescore.py`) bakılıp aynı yol kullanıldı.

**Yan düzeltmeler:**
- `market_refresh.updates_last_date`: Yahoo'nun yalnızca birkaç sembol döndürdüğü yarım gün (26 Kasım'da 3 sembol) artık "son gün" sayılmıyor; sonraki yenileme o günü yeniden çekiyor.
- SeaweedFS `mem_limit` 512m → 768m: yük altında volume sunucusu kalp atışını kaçırıp "no writable volumes" veriyordu.
- Yarım kalmış bir DAG çalışması stack yeniden açılınca devam eder. DAG tanımı o sırada değiştiyse aynı görev iki kez başlayabiliyor; elle `finsent catch-up` çalıştırmadan önce `airflow dags pause finsent_ingest` yapın.

**Gün içi KAP akışı (`airflow/dags/finsent_live.py`, `jobs.live_kap`):** hafta içi 09:00–18:45 arası 15 dakikada bir bugünün KAP listesi çekilir (tek istek), yeni olanlar puanlanır ve MySQL'e yüklenir. Akşam DAG'ı (19:30) günün tam çalışması olmaya devam eder; ikisi aynı anda KAP'a gitmesin ve dedup indeksine yazmasın diye canlı DAG 18:45'te biter. Yükleme `jobs._load_disclosures` ile akşamki yüklemeyle ortaktır; `pipeline_runs`'a satır yazmaz (Sistem sayfası dolmasın). DAG **duraklatılmış** olarak oluşturulur (`is_paused_upon_creation=True`): gün içinde Grok çağırdığı için açmak kullanıcının kararıdır (Airflow arayüzü ya da `airflow dags unpause finsent_live`). 2026-11-28 itibarıyla bu makinede kapalı; kullanıcıya soruldu. `jobs.live_kap` konteynerde bir kez elle çalıştırıldı (27 Kasım: 138 bildirim listelendi, hepsi zaten kayıtlı, 4,7 sn) ve birim testi var (`test_live_kap_loads_only_when_something_is_new`); DAG'ın kendisi zamanlanmış olarak henüz koşmadı.

## 23. Kronos (finansa özel temel model): sınandı, sıralama gücü yok

- 2026 literatürü: zaman serisi temel modelleri getiri tahmininde basit kıyasları nadiren geçiyor, ağaç modelleri hâlâ önde (kaynaklar `docs/model_sepeti.md`'de).
- Yine de sınamak için hazırlandı: resmî depo `data/research/kronos_src` (shiyu-coder/Kronos, MIT; `model/kronos.py` ve `module.py` gözden geçirildi: yalnızca numpy / torch / einops), ağırlıklar `data/research/kronos_weights/{Kronos-small, Kronos-Tokenizer-base}` (yalnızca safetensors + config), `.venv`'de PyTorch 2.14.1+cu130 (RTX 4060 Ti görülüyor).
- `scripts/kronos_lab.py`: §20 kurallarıyla (likit 200 hisse, 1 gün gecikme, 5 günlük ufuk) Kronos'un sıralama IC'sini ölçer; aynı günlerde `scores.parquet`'teki gradient boosting skoruyla ve basit etkenlerle karşılaştırır. Eylül 2025 sonrası (ağırlıklar yayımlandıktan sonra) ayrı raporlanır.
- **Çalıştırıldı (2026-11-28, kullanıcı onayıyla):** önce kod okundu (yalnızca numpy / pandas / torch / einops / huggingface_hub; ağ, kabuk, dosya ya da `exec` çağrısı yok), ağırlıklar safetensors, koşu `HF_HUB_OFFLINE=1` ile çevrimdışı. Kronos-small, 2023-01 … 2026-11, 194 sinyal günü, 35.775 tahmin, 63 dk, GPU tepe 1,7 GiB.
- **Sonuç:** sıralama ilişkisi Eylül 2025 sonrası (temiz dönem, 61 gün) −0,031 (t −1,6), öncesi −0,029 (t −2,7); aynı hisse-günlerde ağaç modeli +0,097 (t 8,5). Tahmin son 20 günün getirisiyle −0,35 ilişkili (toparlanma bekliyor). En beğendiği 20 hisse sepeti evrenin yılda 34 puan gerisinde (t −3,9). Ağaç modelinin yanında ek katkı yok. Üretim modeli değiştirilmedi; ayrıntı `docs/model_sepeti.md`.
- **Tuzaklar:** `--batch 100` (× 5 örnek) 8 GB'lık kartı doldurdu ve Windows hata vermek yerine sistem belleğine taşıp çok yavaşladı; varsayılan artık 25. Yerel klasör yolu ters eğik çizgiyle verilince çıktı dosya adı bozuluyordu (düzeltildi). Tahminler `data/research/edge/kronos_kronos-small.parquet` içinde; `--reuse` yalnızca karşılaştırmayı yeniden üretir.
- **Sınanmayan:** Kronos-base / large, BIST verisiyle ince ayar, başka ufuklar.

## 24. Tek parametreli kural sepeti (2026-11-28, kullanıcı isteği)

Kullanıcı: "algotraderlar 4–5 tek parametreli stratejiyi aynı anda kullanıp parayı aralarında bölüyor, bunu test et". Ayrıntı: [docs/kural_sepeti.md](docs/kural_sepeti.md). Betik: `scripts/trend_ensemble_lab.py` (`--cost 0.003 --tag cost30` ile maliyet tekrarı). Kurallar `alpha.TREND_RULES` içinde (EMA, SMA, ROC, Donchian, RSI > 50; hepsi alımda / nakitte).

**Ölçüt:** al-tut değil, kuralın *kendi ortalama yatırım oranını her zaman tutmak* (sabit karışım). Zamanın yarısında nakitte duran her kural düşüşü azaltır; beceri sayılan, sabit karışımı geçen kısımdır ("zamanlama katkısı"). Sinyal t, işlem t+1 kapanışı, işlem başına %0,15. Nakit hem getirisiz hem yaklaşık politika faiziyle (betikteki `CASH_RATE`: elle girilmiş yaklaşık yıllık oranlar, kesin değil).

**Sonuç (2011–2026):**
- **BIST 100:** 24 kural/parametrenin 11'i pozitif, ortanca −%0,5, hiçbiri anlamlı değil. 4 farklı kural: +%0,7 (t 0,3). Kuralların düşüşü (−%24) sabit karışımınkinden (−%20) kötü.
- **En likit 100 hisse, hisse başına kural:** 24/24 pozitif, ortanca +%3,9, 9'u t > 2. 4 farklı kural: +%4,6 (t 2,2), düşüş −%19 (al-tut −%59, sabit karışım −%36). Maliyet %0,30 olunca +%1,8 (t 0,9). Nakit getirisiz bakılınca kurallar al-tut'un gerisinde: getirinin önemli kısmı nakit faizinden.
- **Birleştirmenin etkisi:** getiri eklemiyor; tek kurallar +%1,3 … +%7,4 arasında dağılırken sepet hep +%4,3 … +%4,6. Parametre şansını ortadan kaldırıyor.
- **Model sepetine piyasa filtresi (2017–):** düşüş −%51 → −%24; nakit faiziyle yıllık +%51,4 (filtresiz +%53,4), nakit getirisiz +%40,0; zamanlama katkısı +%5,9 (t 1,2), anlamlı değil. Risk azaltıcı, getiri artırıcı değil.

**Uygulamada:** `alpha.MARKET_FILTER` (EMA 20, ROC 60, Donchian 50, RSI 14; BIST 100 üzerinde) ve `payload['market_filter']`: kuralların bugünkü durumu, bugünkü yatırım oranı, filtreli / filtresiz düşüş ve nakit getirisiz yıllık getiri. Model sayfasında "Piyasa filtresi" kartı olarak **yalnızca bilgi**; sanal portföy takibi filtreyi uygulamaz (sanal portföyde nakit faiz kazanmadığı için uygulanırsa çalışmadaki sonuçla karşılaştırılamaz). Testler: `test_alpha.py` (kurallar 0/1, ileriyi görmez, Donchian durumunu korur).

## 25. Fonlar (2026-11-28 / 29, kullanıcı isteği; `funds.py`, `fund_reports.py`, `fund_ocr.py`)

Kullanıcı: "fonların ellerinde neler tuttuklarını, getirilerini, grafiklerini görebileceğimiz bilgilendirici bir sayfa olsun; yan tarafta Grok'a onlar hakkında soru sorup fon sepeti, risk analizi yapabilelim" ve "istediğin kaynaktan çekebilirsin, güncel olsun". 2026-11-29: "Tamam indir onları da, eksik olan her şeyi tamamla" (Ağustos ve Eylül raporları, okunamayan dosyalar). Ayrıntı ve sayılar: [docs/fonlar.md](docs/fonlar.md).

**Kaynak seçimi (denenip elenenler dahil):**
- myfinans'ın fon sayfaları kendi Firestore'undan besleniyor ve girişsiz değer göstermiyor: kullanılmadı.
- TEFAS'ın eski `api/DB/...` uçları 404 veriyor, yeni sitenin `/api/` yolu `robots.txt` ile kapalı (yapay zekâ tarayıcıları adıyla sayılmış): kullanılmadı. Herkese açık `/tr/fon-getirileri` sayfası tabloyu HTML'in içinde (Next.js RSC yükü) taşıyor: tek istekle 2.135 fonun getirileri, türü, risk değeri. Fon başına `/tr/fon-detayli-analiz/KOD` sayfası da açık (fiyat, yatırımcı sayısı, varlık dağılımı), şimdilik kullanılmıyor.
- **KAP:** `POST /tr/api/disclosure/funds/byCriteria {"fromDate","toDate","fundTypeList":["YF"]}` fon bildirimlerini listeler. **Gün gün sorulur** (`list_days`; her gün bir kez, `listed_day` tablosu). Önce yalnızca bildirim pencerelerinin günleri listeleniyordu; şimdi 29 Ağustos – 27 Kasım 2026 arasındaki 91 günün hepsi kayıtlı: 7.536 bildirim (2.309 aylık, 5.227 haftalık; çoğu haftalık bildirimlerin ara haftaları, bunların dosyaları indirilmez). Satırda `fundCode`, `year`, `period`, `ruleType` (**"10. Ay" / "43. Hafta": aylık mı haftalık mı buradan okunur**, sayıdan tahmin edilmez), `attachmentCount`. Ek: `GET /tr/api/notification/attachment-detail/{index}` → ekler (`objId`) ve `disclosureBody` (bildirimi yapanın açıklaması, HTML içinde `text-block-value`); dosya: `GET /tr/api/file/download/{objId}`. **Dosya Java'nın serileştirilmiş bayt dizisi olarak gelir; PDF `%PDF` işaretinden başlar** (`funds.unwrap_pdf`). KAP'ın `robots.txt`'i hata sayfası döndürüyor (okunamıyor); mevcut 3 sn aralıklı istemci kullanılıyor.
- KAP hakkında bu turda öğrenilenler: (1) bir bildirimde **iki PDF** olabilir (rapor + dönem içi alım-satım listeleri "…A.pdf"); ilk sayfası fonu tanıtan blokla açılan dosya rapordur (`report_file`, `looks_like_report`). (2) **Dosyasız bildirimler rapor değil, muafiyet notudur**: "paylarını sadece nitelikli yatırımcılara satan fonlar portföy dağılım raporu hazırlama yükümlülüğünden muaftır" (II-14.2 Tebliğ m.19/2). Not `failed.reason` içine `note:` ile yazılır, durum `exempt` olur. (3) **KAP haftaları yılın ilk pazartesisinden sayar** (2026'nın 43. haftası 30 Ekim cuması biter); `listed_week_end` bunu yayım tarihiyle sınar. (4) 429 gelirse istemci bekler; toplu indirmede aralık 3,5 sn tutuldu.

**Rapor düzenleri (`fund_reports.parse_report(text, code, period, week_end, tickers, isins, published)`):** her şirket kendi yazılımının düzeninde basıyor. Düzen **başlıktan değil, ilk bloktaki ("FONU TANITICI BİLGİLER") etiketlerin yazılışından** tanınır. Altı düzen:
1. **Saklama kuruluşunun şablonu** (çoğunluk; `A-)` etiketleri; birkaç şirkette sayfalar resim, o zaman `_custodian_picture`): başlık `KOD-AD`, ikinci satır `Ekim-2026` ya da tarih aralığı. Hisse satırları `Hisse Türk` / `Hisse Yabancı` ile `GRUP TOPLAMI` arasında; satır sonu günlük birim değer, toplam değer, üç yüzde. Aynı hissenin birden çok satırı (ayrı lotlar, takası bekleyen satışlar eksi işaretli) toplanır; ihraççı adı ve ISIN alt satırlara taşar; kod bazen satırın üstünde ya da altında tek başına basılır. Bazı şirketlerde aynı şablon İngilizce sayı biçimiyle basılıyor ve ay adı bozuluyor (`E-2026`). "AÇIĞA SATIŞ" ve "ÖDÜNÇ" bölümleri pozisyon sayılmaz.
2. **İkinci muhasebe sistemi** (`1-` altında `A.` etiketleri): Türkçe ya da İngilizce sayı biçimi (toplam değer satırından anlaşılır), yüzdeler `-8.61%`, `-%10.02`, `%1.31`. Satır: `TRY <ad> [0] <KOD> ... nominal fiyat tarih ... değer g% p% t`; kısa tablo çeşidi de var (`_compact_row`).
3. **Üçüncü düzen** (`YATIRIM FONLARI PORTFÖY DAĞILIM RAPORU` + `Rapor Dönemi`): her alım lotu ayrı satır; **fon kodu dosyada yok**, KAP listesinden gelir.
4. **Dördüncü düzen** (romen `I-` etiketleri, `… PORTFÖY DAĞILIM RAPORUDUR.` ya da `AĞUSTOS 2026 AYLIK RAPORUDUR.` başlığı): etiketler değerin altına taşıyor; fon kodu listeden.
5. **Beşinci düzen** (`A - FONUN ADI`): aylık baskı çizgili tablo (hücreler çizgilerden okunur, "ince okuma" gerekir), haftalık baskı numaralı satırlar.
6. **Resim düzeni** (`A-FONUN ADI`, iki nokta yok): sayfalar resim; OCR ile okunur.

**Bir dosyanın üç okunuşu** (`read_stored` sırayla dener): düz metin (pdfplumber) → **ince metin** (`pdf_text(fine=True)`: satır aralığı sayfanın yazı boyutundan; 2–5 puntoluk baskılarda komşu satırlar karışıyordu; çizgili tablolar hücre hücre `¦ a | b ¦` satırları olarak) → **OCR metni** (`fund_ocr.py`, RapidOCR/onnxruntime, isteğe bağlı `finsent[ocr]`; yalnızca toplu adım `ocr_scans` üretir, `extracted_fine` tablosunda durur). OCR ayarları deneyerek bulundu: `max_side_len=4000` (kütüphanenin 2000 sınırında kod sütunu kayboluyordu), sayfa kendi çözünürlüğünün 1,5 katında okunur (yoksa dar sütunlarda rakam bölünüyor ya da çiftleniyor), tablo satırları çizgilerden ayrılır (`bands`: gölgeli toplam satırları ayrı).

**Okuma kendi kendini doğrular; tutmayan rapor okunmamış sayılır** (`_checked`, `_add_up`, `_lots_agree`, `_value_agrees`): hisse satırlarının toplamı raporun bastığı grup toplamını tutmalı; her satırda lot × birim değer = tutar; numaralı satırlar ardışık olmalı; resimden okunan raporlarda ayrıca **fon toplam değeri = pay sayısı × birim fiyat**, toplamlar (tutar ve lot) kuruşu kuruşuna, her kod bilinen bir BIST kodu (takas deposundaki kodlar), kodu çıkmayan satır başka raporların ISIN→kod eşlemesinden. Saklama şablonu resimden okunurken (`_custodian_picture`) OCR'ın düşürdüğü iki noktalar ve karıştırdığı harfler şablonun kendi yazımına geri çevrilir, sayıların ayraçları düzeltilir (`_picture_number`: bu düzende tutar iki, fiyat altı ondalıklı); şirket adı, ihraççı adı ve ISIN resimden alınmaz. Metin dosyalarında fon değeri = pay × fiyat şartı aranmaz: pay sayısı ve fiyatı basan raporların %95'inde binde bir, %97'sinde yüzde bir içinde tutuyor; kalanı baskı farkı görünüyor (bir şirketin 50 raporunda %1–5 sapma var, nedeni belli değil; bir döviz serbest fonunda birim fiyat dolar cinsinden). Bu denetimler eklenince daha önce "okundu" sayılan raporlarda sessiz hatalar çıktı: yabancı hisselerin hepsi "EQUITY" adlı tek satırda toplanmış 5 fon, satır kaybetmiş ~40 Ekim raporu, ilk hanesi yan hücreye taşmış sekiz haneli lotlar (10 kat küçük okunuyordu).

**Rapor tarihi:** aylık rapor ay sonu. Serbest fonlar haftalık bildirir; ayın kapanışı **ayın son cumasıyla biten hafta**dır (`closing_friday`), hangi hafta numarasının ona denk geldiği KAP listesinden okunur (o cumadan sonraki 8 günde en çok bildirilen hafta). Dosya iki tarih basıyorsa o esas. **Tarih basmayan haftalık dosyalarda** (yalnızca ay adı, bozuk ay adı, hafta numarası) fiyatlar haftanın cumasına ya da bir ay sonuna ait olabilir ve bunu ne başlık ne liste söyler; **karar raporun kendi fiyatlarından çıkar** (`funds.settle_day`, `Closes`): hisse satırlarının birim değeri aday günlerin piyasa kapanışlarıyla karşılaştırılır. Önce "bildirimde geçmiş olan iki günden sonraki" diye bir yayım tarihi kuralı denendi, piyasa fiyatlarıyla sınanınca tutmadı (34. haftanın dosyalarından 39'unu yanlış güne koyuyordu). Şimdiki kural: adaylar haftanın cuması, başlıktaki ayın sonu ve bildirimden önceki son ay sonu; fiyatlı satırların en az %60'ı bir adayın kapanışını tutuyor ve öteki adaylardan en az 20 puan öndeyse o gün alınır; hiçbir aday tutmazsa bildirim penceresindeki öteki işlem günlerine bakılır (en az %80 ve başka gün yaklaşmıyorsa); bir-iki fiyatlı satırı olan raporda yalnızca oybirliği sayılır; karar çıkmazsa ayrıştırıcının tahmini kalır. Sonuç: hisse fiyatı okunabilen 1.415 raporun hepsi kendi gününün kapanışlarını taşıyor (34. hafta: 99'u 31 Ağustos, 36'sı 28 Ağustos, biri "Eylül-2026" başlığıyla 2 Eylül çarşamba). Denetim: `python scripts/fund_date_check.py` (her raporun birim fiyatlarını kendi gününün ve çevresindeki günlerin kapanışlarıyla karşılaştırır; beklenen: başka güne uyan rapor 0). `look_through` içindeki `misdated` uyarısı bunun günlük akıştaki karşılığıdır.

**Bedelsiz / bölünme** (`restated`, `fund_holdings.adj`): rapor kendi gününün fiyatını basar, piyasa verisindeki kapanışlar sonraki sermaye artırımlarına göre düzeltilmiştir. Oran %10'dan fazla ayrışıyorsa `adj` = rapor fiyatı ÷ düzeltilmiş kapanış (yoksa 1; kapanış yoksa NULL). Lot karşılaştırmaları (genel görünümdeki artıran/azaltan, fon sayfasındaki "Değişim", hisse kartı) PHP'de `FundController::restate` ile yapılır. Fonların kendi lotları da doğruluyor (KORDS'u iki ayda da tutan 13 fonun lot oranı ortancası 18,999).

**Kapsam:** KAP'ta raporu listelenen fon: Ağustos 1.239, Eylül 1.076, Ekim 1.144. Ağustos ve Eylül hisse tutabilecek türler için (ad süzgeci `NOT_EQUITY`), Ekim her tür için indirildi: 609, 547 ve 1.112 dosya. **Okunan rapor 587, 541 ve 1.102; toplam 2.230** (1.151 fon; düz metin 2.095, ince okuma 48, OCR 87; düzenlere göre saklama şablonu 1.544, ikinci 234, dördüncü 151, üçüncü 136, beşinci 88, resim 77). Okunan fonların büyüklüğü 1.120,1 / 671,6 / 5.434,8 mr ₺ (Ekim para piyasası ve döviz serbest fonlarını da içerir), BIST hisseleri 590,8 / 428,9 / 152,8 mr ₺. Okunamayan dosya 44 (23'ü resim; 6'sı portföy raporu olmayan dosya); dosyasız bildirim 141, bunların 123'ü muafiyet notu. Ekim'de fon durumları: `read` 1.102, `not_filed` 993, `exempt` 20, `unread` 12, `no_file` 12. Ağustos ve Eylül'ün hisse tutmayan türleri indirilmedi (581 + 502 rapor).

**Kurallar (hepsi gerçek veride bulunan hatalardan):**
- **Yeniden okuma tek adımda yazar** (`reparse`): önce bütün metinler okunur, sonra depo tek işlemde yeniden yazılır.
- **MySQL fon tabloları birebir kopya:** `load_serving_db` beş tabloyu silip tek işlemde yeniden kurar; eksik sütunlar `ALTER TABLE` ile eklenir; metin sütunları genişliğine kırpılır (`TEXT_WIDTHS`).
- **Şirket adı** (`clean_company`, `company_columns`): şirketi fonun adı belirler, raporların kurucu satırı tam unvanı verir, en çok geçen yazım bütün fonlara uygulanır.
- **Para girişi/çıkışı** (`_unreported_flows`): bir şirketin o dönemdeki hiçbir fonunda akış yoksa akışlar NULL olur; arayüz "–", ajan "bildirilmemiş" der.
- **Takas tamamlama** (`fill_custody`, `finsent funds-custody`): tutulan hisselerin rapor tarihindeki eksik takas görüntüsü çekilir; depoda yakın görüntü yoksa dönem sonunun kendisi istenir.
- **Rapor durumu** (`report_status`): `read`, `unread` (dosya geldi, okunamadı), `exempt` (muafiyet notu), `no_file` (dosyasız, notsuz), `pending`, `skipped`, `not_filed`. "En yeni ay" KAP'ta listesi alınmış son aydır (`newest_month`): tek bir serbest fonun ertesi ayın ilk günlerinin fiyatını taşıyan raporu ayı kaydırmasın.
- **Güncellik** (`FundController::freshFrom` / `currentFrom` / `held()`): bir ayın bildirim süresi (izleyen ayın 16. günü) dolunca piyasa geneli toplamlara yalnızca o ayın raporu olan fonlar girer. Daha eski son raporu olan fon kendi sayfasında "Eski rapor" notuyla, şirket sayfasında "güncel değil" etiketiyle, hisse sayfasında ayrı bölümde görünür.
- `plan()` `period_disclosures()` üstünden çalışır; aylık ve haftalık raporlar ayın bildirim penceresinden alınır (`listing_window`: ayın son cumasının ertesi gününden izleyen ayın 14'üne).

**Rapor vermeyi bırakan fonlar (veri):** son raporu Ekim'den eski 49 fon var (12 şirket). En büyük grup tek bir şirket: 12 fonundan 10'unun raporu var, Ekim'de hiçbiri bildirim yapmamış. Hisse ağırlıklı üç serbest fonunun son raporu 9 Eylül'de bildirilen 35. hafta dosyaları ve **4 Eylül** kapanışlarını taşıyor (başlıkta "Ağustos-2026"; önceki turda 31 Ağustos sanılmıştı); hisse fonu ile iki para piyasası fonunun son raporu 31 Ağustos; dört küçük fonu 30 Eylül'ü de bildirmiş. Son raporlarda 603,8 mr ₺ büyüklük, 340,0 mr ₺ BIST hissesi; en büyük beş hissede takasın %38–63'ü bu fonlarda, pozisyonlar 27–117 günlük hacim kadar. Belgelerde ve arayüz metinlerinde ad verilmez, hüküm yazılmaz (§2); veri sayfalarında şirket ve fon adları KAP'ta yazdığı gibi görünür.

**Hisse olmayan kalemler** (`funds.only_shares`): bazı raporlar borsa yatırım fonu paylarını ve altın sertifikasını hisse grubunda verir. ISIN'i `TRY…` (fon payı) ya da `TRX…` (sertifika) ile başlayan kalem hisse pozisyonu sayılmaz; bir kodu herhangi bir rapor böyle gösteriyorsa o kod ISIN basmayan düzenlerde de çıkarılır (Ekim: 3,6 mr ₺). Depoda satırlar durur, yalnızca sunuma girmez.

**Türetilenler (`look_through`, `fund_stats`):** pozisyon ÷ hissenin 60 günlük ortanca işlem hacmi (`days_adv`), pozisyon lotu ÷ takastaki toplam lot (`custody_pct`), hissede yatırım fonları satırının payı (`funds_line_pct`; %30 üzeri "fon yoğun", §21'deki bant), `adj`. Fon düzeyinde: hisse payı, ilk 1 / 5, HHI, ağırlıklı hacim karşılığı, bir günlük hacmi aşan pozisyonların payı, fon yoğun hisselerdeki pay, takastaki en büyük pay.

**Sunum:** MySQL `funds`, `fund_monthly`, `fund_holdings` (+`adj`), `fund_assets`, `fund_peers` (`funds.SERVING_DDL` ve `backend/sql/schema.sql`). API: `/api/funds`, `/api/funds/list`, `/api/funds/{code}`, `/api/funds/stock/{symbol}`, `/api/funds/founder/{key}`, `POST /api/funds/basket`. UI: `assets/funds.js` (`#/fonlar`, `#/fonlar/KOD`, `#/fonlar/sirket/anahtar`, hisse sayfasında `#fh-card`); fon sayfasında fiyat seyri ve **rapor geçmişi** tablosu, genel görünümde fonların artırdığı / azalttığı hisseler. Ajan: `Services/FundTools.php` (6 araç), bağlam `AgentController::fundContext`.

**Günlük:** DAG görevi `funds` (`takas`'tan sonra; KAP'a aynı anda tek görev gitsin diye): getiri tablosu, önceki ayın o güne kadarki raporları (her fon türü), resim dosyalarının OCR'ı (tek işlemle), eksik takas görüntüleri, MySQL. `docker-compose.yml` içinde `FINSENT_FUNDS_DB`; imajda `pdfplumber` ve OCR katmanı (`numpy<2`, `opencv-python-headless<4.12`, `onnxruntime`, `rapidocr-onnxruntime` bağımlılıksız kurulur: yoksa OpenCV numpy 2'yi PySpark ve MLflow'un altına çekiyordu). Airflow imajı 2026-11-29 16:49'da bu kodla yeniden kuruldu; konteynerde `fund_ocr.available()` True (numpy 1.26.4, onnxruntime 1.32.0), depo, piyasa kapanışları ve takas kodları oradan da okunuyor.

**Bu turda yaşananlar (tekrarlanmasın):**
- **Makine boştayken uyuyor**: 28 Kasım 21:52'den ertesi gün 11:50'ye kadar uyudu, bütün işler 14 saat durdu. Uzun işten önce uyanık tutma istenir.
- **Öldürülen bir SQLite yazıcısı sıcak günlük (journal) bırakır**; salt-okunur açılışlar "attempt to write a readonly database" ile düşer. `connect(readonly=True)` artık tek bir yazılabilir açılışla kendisi toparlar.
- İndirici on raporda bir commit ediyordu ve yanındaki metin çıkarma işini dakikada 4 dosyaya düşürdü; artık her rapordan sonra commit eder. Büyük birikimde dosyalar önce yalnızca saklanır (`fetch_reports(read=False)`), sonra `funds-extract` (birkaç işlem) ve `funds-reparse`.
- `funds.db` konteynerle bind-mount üstünden paylaşılır: WAL kullanılmaz.
- Fon testleri piyasa veritabanına dokunmaz (`no_market` fikstürü); dokunduklarında 32 test 3 dakika sürüyordu, şimdi 2 saniye.

**Betikler:** `scripts/fund_backfill.py` (toplu indirme: gün gün liste, bir şirketin bütün bildirimleri, bir ayın raporları; dosyaları yalnızca saklar), `scripts/fund_coverage.py` (belgedeki kapsam, düzen ve okunamayan sayıları), `scripts/fund_date_check.py`. Toplu indirmeden sonraki sıra: `funds-recheck` → `funds-extract` → `funds-ocr` → `funds-reparse` → `funds-custody` → `funds-load`.

**Yapılmayanlar:** emeklilik fonları (`fundTypeList: ["EYF"]`), Ağustos ve Eylül'ün hisse tutmayan fon türleri (581 + 502 rapor, yaklaşık 2 saat 15 dakika), serbest fonların ara haftaları, okunamayan 44 dosya (liste `docs/fonlar.md` içinde: 23'ü OCR'ı kendi içinde tutmayan resim), fon portföylerinden sinyal sınaması (rapor geçmişi birikince, §21 kurallarıyla).

## 26. Aracı kurum dağılımı (2026-11-29, kullanıcı isteği; `akd.py`)

Kullanıcı: "aracı kurum dağılımı da getirebilir miyiz, ona da bak, onu da çekelim". Ayrıntı: [docs/araci_kurum_dagilimi.md](docs/araci_kurum_dagilimi.md).

**Ne:** her hisse ve işlem günü için borsa üyesi her kurumun aldığı ve sattığı lot ile tutarı. Takas (§21) payların iki gün sonra nerede durduğunu, bu veri o günkü alım-satımı gösterir.

**Kaynak:** §21'deki WebSocket (aynı kurallar, aynı `TakasFeed`, aynı aralık ayarı `FINSENT_TAKAS_INTERVAL_S`). Kullanılan komutlar `akdk,KURUM,GÜN/to/GÜN` (bir kurumun o günkü bütün işlemleri) ve `akdh,HİSSE,GÜN/to/GÜN` (bir hissenin dağılımı).
- **Tarih aralığı toplamı verir**, gün gün satır vermez: günler tek tek istenir, dönemler yerelde toplanır. (Aynı özellik ileride işe yarar: bir kurumun bir aylık toplamı tek istekle alınabilir; aylık bir sinyal çalışması için gün gün indirmek gerekmez.)
- **Gün, kurum kurum alınır:** kurum listesindeki 91 aracı kurum sorulur (ilk günlerde ~91 istek); beş gün üst üste pay işlemi çıkmayan kurum sonraki günlerde ilk turda sorulmaz (~56 istek/gün). Hisse hisse almak 630 istek olurdu.
- **Yalnızca bitmiş seans:** kaynak gün içi canlı veri için `{"needLicence": true}` döndürüyor. `akd.ready()` günü ancak İstanbul saatiyle 18:45'ten sonra "bitti" sayar; bu yanıt gelirse `LicenceNeeded` işi durdurur, yeniden denenmez. **Bu sınırı aşmaya çalışmayın.**
- `paragiris` komutu kullanılmaz (§21 tablosu: başkalarının isteğiyle değişen bir önbellek).

**Kendini doğrulama (`fetch_day`):** alınan her lotu biri satmıştır; bir hissede kurumların alış lotu toplamı satış lotu toplamına eşit olmalı (`unbalanced`). Dengesiz hisse için `akdh` sorulur: (1) orada henüz sorulmamış bir kurum varsa o da sorulur (kurum listesinde olmayan beş üye kodu böyle bulundu: `ALM`, `ANC`, `BLS`, `TVM`, `XRM`; adları bilinmiyor, kodlarıyla gösteriliyor; dördünün işlem payı toplam %1,4, `XRM` birkaç lotluk satış); (2) hissenin kendi tablosu dengeliyse o hissenin satırlarının yerini alır (9 Kasım 2026'da bir kurumun yanıtı JANTS'ı iki kat saymıştı; 18 Eylül'de KPEKS'te de aynı türden bir fark vardı). Dengelenmeyen kalırsa `day.unbalanced` > 0 olur ve gün sonraki çalışmada yeniden ele alınır. **Durum (2026-11-29):** 65 işlem günü (28 Ağustos – 27 Kasım 2026; 29 Ekim tatil), 628 hisse, 61 kurum, 1.536.163 satır, 4.012 istek (ilk beş gün 91–92, sonra günde ortanca 60; 65 gün ~40 dakika), depo 203 MB, **bütün günler dengeli**. İşlem payı: Yapı Kredi %16,7, Bank of America %14,9, Ak %8,2, İş %8,2. Çapraz denetim: `akdk,YKR,20261001/to/20261031` (tek istek, ayın toplamı) saklanan 22 günün toplamıyla 628 hissenin 628'inde aynı.

**Depo:** `data/market/akd.db` (SQLite; `FINSENT_AKD_DB`): `trade` (gün × hisse × kurum: alış/satış lotu ve tutarı), `asked` (yanıtlanan her gün × kurum; iki kez sorulmaz), `day` (tam alınan günler), `closed` (işlem olmayan hafta içi günler). Yalnızca paylar (`.E.BIST`) saklanır; ham yanıt saklanmaz. Herkese açık veri sürümüne girmez (`snapshot.TABLES` açık listedir, `akd_*` orada yok). Ana makinede bir çekim yazarken konteynerden okumak "attempt to write a readonly database" hatası verir (görüldü: bağlama noktası üzerinden dosya kilitleri görünmüyor); çekimin bitmesi beklenir, okuyan taraf günlüğü geri sarmaya zorlanmaz.

**Sunum:** MySQL `akd_flows` (hisse × dönem × kurum; dönemler son 1 / 5 / 21 / 63 işlem günü), `akd_daily` (hisse × gün: hacim, kurumlar arasında el değiştiren lot, en çok alan ve satan), `akd_windows` (dönemlerin kapsadığı günler; geçmiş kısaysa `sessions` dönemden küçük olur ve arayüz bunu yazar). Her yüklemede yerel deponun kopyası olarak yeniden kurulur. API: `GET /api/akd?w=5`, `/api/akd/{symbol}?w=`, `/api/akd/broker/{code}?w=` (`AkdController`; saf hesap `summarise()` PHP testinde). UI: `assets/akd.js` (`#/akd`, `#/akd/kurum/KOD`, hisse sayfasında `#akd-card`), takas kurum sayfasından bağlantı. Ajan: `get_akd`, `get_broker_trades` (toplam 32 araç); `get_takas` artık "aracı kurum dağılımı" sorularını üstlenmiyor.

**Günlük:** DAG görevi `akd` zincirin sonunda (`takas` → `funds` → `akd`). Uzun çekim (`akd-backfill`) hem kendi hem takasın kilit dosyasını tutar; günlük görevler o sürerken bekler.

**Testler:** `pipeline/tests/test_akd.py` (sahte akış; `no_network` fikstürü gerçek `TakasFeed`'in kurulmasını engeller. İlk sürümde bir test `update()`'i sahte akış vermeden çağırdı ve gerçek kaynağa bir dakikada ~185 istek gitti: akış artık parametreyle verilir).

**Yapılmayanlar:** 28 Ağustos 2026'dan eski günler (aylık toplamlar 2021'e kadar var, §27), varantlar, adı bilinmeyen üye kodlarının adları. Getiri sınaması §27'de yapıldı.

## 27. Aracı kurum dağılımı getiriyi öngörüyor mu? (2026-11-30, kullanıcı isteği: "devam da et sinyalden")

Ayrıntı ve bütün tablolar: [docs/akd_sinyalleri.md](docs/akd_sinyalleri.md). Betikler: `scripts/akd_study.py`, `scripts/akd_overlay_lab.py`.

**Veri: aylık toplamlar (`akd.months`, `finsent akd-months --start 2021-01 --end 2026-10`).** Kaynak bir tarih aralığının toplamını tek yanıtta verdiği için bir ay, kurum başına tek istekle alınır (`akdk,YKR,20261001/to/20261031`). Çekim kodu artık bir *aralık* üzerinde çalışır (`_Span`: bir gün ya da bir ay; `_fetch` ikisinin ortak gövdesi, `fetch_day` / `fetch_month` sarmalayıcı): aynı kurum listesi, aynı denge denetimi (her hissede alış lotu = satış lotu), aynı onarım. Aylar kendi tablolarında durur (`month_trade`, `month_asked`, `month`; `date` sütunu `2026-10`), günlük tablolara dokunmaz. Yalnızca bitmiş aylar istenir (ayın son günü bugünden önce). Uzun çekim iki kilit dosyasını da tutar; sürerken günlük `takas` / `akd` görevleri bekler.
- **Durum:** 70 ay (2021-01 – 2026-10), 1.803.561 satır, 70 kurum kodu, 636 hisse, 4.762 istek, ~50 dakika; **bütün aylar dengeli**; depo 298 MB. Ekim 2026'nın aylık toplamı saklanan 21 günün toplamıyla 31.215 satırın hepsinde aynı.
- **Kasım 2026 ve sonrası (§28'de kapatıldı):** bir ay artık seanslarından kendiliğinden yazılıyor ve çalışma DAG'da yenileniyor. Elle: `finsent akd-months --start 2026-11 --end 2026-11` (60 istek), ardından iki betik `--save` ile. Ana makineden `--save` için `MYSQL_HOST=127.0.0.1 MYSQL_PORT=3307` ve `.env`'deki parola ortam değişkeni olarak verilir (yazdırmadan).

**Yöntem (takas çalışmasıyla aynı):** her ay sonunda o günün en çok işlem gören 300 hissesi; getiri ayın son seansından *sonraki günün kapanışından*, sonraki 5 ve 20 işlem günü; aylık sıra korelasyonu, t, yıl yıl işaret, beşte birlik fark; ayın getirisi + likidite kontrolü; fiyat modeliyle birlikte. **On iki ölçü (`akd.month_features`) ve sınama biçimi sonuçlar görülmeden commit edildi (`7730b0b`)**; dönemin iki yarısı (`bb00cde`), ileriye dönük "kurum izleme" sınaması (`39d2883`) ve günlük ön bakış (`0ef0ea9`) da koşulmadan önce. |t| < 3 kanıt sayılmaz.
- **Bölünme ayları takastan bulunur** (`unit_changes`): iki ay sonu arasında saklamadaki lot %10'dan fazla değiştiyse hisse o ay dışarıda (723 hisse-ay, %3,5). İlk sürüm fiyattaki %25'lik sıçramayı arıyordu; **fiyat verisinin geçmişi bölünmelere göre düzeltilmiş olduğu için bu çalışmaz** (22 Kasım 2025'teki iki dosyanın ek yerinde 67 sahte "sıçrama" bulur, gerçek bölünmeleri bulmaz). Sonuçlara bakılmadan düzeltildi (`bebdb1e`). Lotla çalışan her yeni ölçüde bu akılda tutulmalı.

**Sonuç:**
- **"Kim alıyor" okumalarının hiçbiri geçmedi:** alımın yoğunlaşması (t 1,0), alan − satan kurum sayısı (−0,8), alım − satım yoğunluğu farkı (0,1), Bank of America (−0,4), yabancı sermayeli kurumlar (−0,6), Midas (−1,8), aynı alıcıların iki aydır alması (2,4; üst − alt farkı yok), büyük alıcıların alış fiyatı (−1,1).
- **Geçen dört ölçü aynı şey** (aralarındaki sıra korelasyonu 0,80–0,97): ayın hacminin ne kadarı kurumlar arasında el değiştirdi (`turn_between`; ilişki 0,093, t 6,4, 6/6 yıl, iki yarıda t 5,1 / 4,5, kontrollü t 4,0, modelle t 3,1). Alıcı tarafı ile satıcı tarafı aynı sonucu veriyor: yön bilgisi yok.
- **İleriye dönük kurum izleme:** 45 ay, ilişki 0,026 (t 2,1; kontrollerle 0,8). Geçmedi. Kurum adı yazılmadı.
- **Günlük ön bakış (65 gün):** koşulduğu haliyle güçlü ters ilişki (t −3,3 … −6,3) çıktı; bu, 2026 sonbaharındaki taban kuyruklarının izi (tabanda kapanan hisse-günlerde el değiştiren pay ortancası %49, ötekilerde %20; ardından yine düşüş). Tablonun günü tavan/tabanda kapanan hisse-günler çıkarılınca bir şey kalmıyor (t 1,8). **Sonraki günlerin kilidine bakarak ayıklamak geleceğe bakmaktır** (işareti tersine çevirir); betikte yalnızca bunu göstermek için duruyor.

**Sağlama (`akd_overlay_lab.py`, sonradan; betik koşulmadan commit edildi, `22a60ff`):**
- Devir hızı değil (devir hızı aynı kontrollerle t −0,2; ölçü onunla birlikte +%3,2, t 4,0). Likidite + oynaklık + tavan yapma + momentum ile **+%1,8 (t 2,4)**; takastaki fon payı eklenince **+%1,4 (t 1,8)**, fon payı +%1,3 (t 2,0): §21'deki fon payı bulgusuyla büyük ölçüde aynı ayrım (sıra korelasyonu +0,39).
- Bilgi alt uçta: en alt onda bir −%2,2 (t −4,2). **Bant: ayın hacminde el değiştiren pay %2'nin altında** (hisse-ayların %10,7'si; ortanca devir hızı 2,2×, ortanca fon payı %0,5) → sonraki 20 günde −%1,93 (t −3,3), 2026 düşüşünden önce de −%1,87 (t −3,2).
- Sepet (en likit 200, 20 hisse, 20 günde bir, %0,15 maliyet, kilitler): **en düşük 20 → evrenin yılda %23,2 gerisinde (t −5,3; 0/6 yıl önde)**; en yüksek 20 → +%3,8 (t 0,6), düşüş −%71; model sepetinden en alt beşte biri çıkarmak +%0,1 (t 0,1). **Model sepetine eklenmedi.**
- Yani: bir "al" sinyali değil, bir uyarı işareti; bağımsız dönemde doğrulanmadı.

**Sunum:** `research_results['akd_study']` ve `['akd_overlay']`. `GET /api/akd-study` (`AkdController::study`: çalışma + `overlay` + `lowest_band_now`: son 21 işlem gününde en alt bantta olan, günde 25 mn ₺ üzeri işlem gören hisseler). `GET /api/akd/{symbol}?w=21` yanıtında `band` (`AkdController::band`, saf; PHP testi var). Bantlar **yalnızca 21 günlük dönemle** okunur ve dönem en az 18 seans içeriyorsa (`MONTH`, `MONTH_MIN_SESSIONS`): çalışma ayları ölçtü, bir günde oran doğal olarak yüksektir (günlük ortanca %20, aylık %5). UI (`assets/akd.js`): AKD sayfasında 13 satırlık tablo + "Hacim kurumların içinde mi dönüyor?" bölümü (`renderStudy`, `followUp`; metindeki bütün rakamlar kayıtlı sonuçtan gelir), hisse kartında en alt bant için tek cümle (`bandNote`). Yorum sütunu kuralı: "anlamlı" yalnızca hem ham hem kontrollü |t| ≥ 3 ve aynı yönlüyse. Ajan: `get_akd` yanıtında `evidence` (13 ölçü, `follow_up`, `this_stock_over_the_last_month`).

**Yan bulgu: fiyat verisindeki hacim hatası (düzeltilmedi).** Dağılımdaki toplam lot borsanın hacmidir; 28 Ağu – 27 Kas 2026'daki 40.656 hisse-günün %99,15'inde Yahoo'nun hacmiyle lotu lotuna aynı. 215 hisse-günde Yahoo sonradan bölünen hisselerin hacmini yeniden ölçeklemiş (tutar tutarlı). **130 hisse-günde yanlış:** 91'inde hacim 0 (DUNYH 65 günün hepsi, SASA 25, USHOL 1), 39'unda tam 2³⁰ lot eksik (SASA 27, ISCTR 4, CANTE / HEKTS / KTLEV 2'şer, HEDEF / PEKGY 1'er): günde ~1,07 milyar lotu aşan hisselerde alan başa dönüyor. Bu günlerde 488 mr ₺ işlem görmüş, `volume_try` 56 mr ₺ gösteriyor. SASA'nın 60 günlük ortanca hacmi gerçekte 2,9 mr ₺ (13. sıra), veride 0,28 mr ₺ (61. sıra); DUNYH gerçekte 180. sırada, veride hacmi yok (model evreninin dışında). `market_refresh.py` `volume_try = volume × close` hesaplıyor; onarım için kaynak hazır (`akd.db` günlük toplamı; 22 Kas 2025 – 27 Ağu 2026 arası için aylık toplamlar bozuk hisse-ayları gösteriyor), yapılmadı.

**Testler:** `test_akd.py` 9 test (aylık çekim ve sürücüsü, ölçüler; hepsi sahte akışla). Python 128, JS 53, PHP 16.

**Yapılmayanlar:** hacim onarımı (yukarıda); Kasım 2026'nın eklenmesi ve çalışmanın aylık yenilenmesi (elle); günlük sinyaller için 1–2 yıllık günlük geçmiş (yılda ~15.000 istek) ve kilitleri işleyen benzetimle sınama; kodu değişen dört hissenin eşlenmesi (kaynakta geçmiş de TRALT / TRMET / TRENJ, fiyat verisinde Kasım 2025'e kadar KOZAL / KOZAA / IPEKE; kaynakta Temmuz 2025'e kadar PEHOL, fiyat verisinde hep TEHOL; evrenin %1,1'i); 2021 öncesi (kaynağın ne kadar geriye gittiği denenmedi).

## 28. Kripto ve ABD borsası, piyasa seçimi, üç piyasada tarama (2026-11-30, kullanıcı isteği)

İstek: "coin ve abd borsası için de aynı verileri ekleyebilir miyiz… ilk başta seçim olur bist100 crypto ve abd borsası diye… belki diğerlerinde yakalarız bir örüntü… sanal parayla ilk başta". Ayrıntı ve bütün tablolar: [docs/piyasalar.md](docs/piyasalar.md); bütün kaynaklar: [docs/veri_kaynaklari.md](docs/veri_kaynaklari.md).

**Önce AKD'nin açık kalanları (§27) kapatıldı:**
- **Bir ay, seanslarından kendiliğinden yazılır** (`akd.month_from_sessions`, `complete_months`; günlük görev `akd.run` çağırır): ayın her hafta içi günü saklı ve dengeli (ya da tatil olarak kayıtlı) ise aylık tablolar günlük tablodan toplanır, **kaynağa istek gitmez**. Kasım 2026 böyle eklendi (71 ay).
- **Kodu değişen dört hisse eşlendi** (`akd.PRICE_RENAMES`, `SOURCE_RENAMES`, `rename_prices`; `month_flows` / `day_flows` bugünkü kodu verir). TRALT / TRMET / TRENJ için 2021–2025 ay sonu takas kayıtları alındı (177 istek). Evren kapsaması %98,9 → %100.
- **Çalışma yeniden koşuldu** (71 ay, 20.570 hisse-ay): ilişki 0,093 → 0,088 (t 5,9), kontrollü t 3,7; %2 altı bant −%1,8 (t −3,1). Yorum aynı. `docs/akd_sinyalleri.md` başındaki güncelleme notu; tablolar 70 aylık ilk koşunun.
- **DAG:** `akd_study` görevi, depoda kayıtlı çalışmanın görmediği bir ay olunca iki betiği `--save` ile koşturur (`./scripts` konteynere bağlandı).
- **Tahmin görevi 30 Kasım'da hata verdi** (`Can't get attribute 'CalibratedModel' on <module '__main__'>`): model dosyası `python -m finsent.forecast` ile yazılmıştı. Sınıf artık her zaman `finsent.forecast` adını verir, eski dosya da okunur (`forecast._load_models`).

**Veri (`pipeline/finsent/world.py`, depo `data/market/world.db`, 434 MB):**
- **Kripto:** Binance'in herkese açık piyasa verisi API'si (anahtarsız): `exchangeInfo` + günlük `klines`, bütün USDT çiftleri, **listeden çıkanlar dahil**, 2017'den beri. 709 çift, 819.586 gün; ilk indirme ~4,5 dakika. Mumda işlem tutarı, işlem sayısı ve alıcının fiyatı kabul ettiği tutar da var.
- **ABD:** Wikipedia'daki S&P 500 üye listesi + Yahoo grafik ucu (dürüst UA, doğrudan; `yfinance` değil), 2000'den beri. 504 sembol, 2.973.039 gün; ~3,5 dakika. Bölünme görülürse hissenin geçmişi baştan alınır. **Yalnızca bugünkü üyeler: hayatta kalma yanlılığı.**
- **Kurallar:** aralıklı istek (Binance yayımlanan sınırın altıda biri; Yahoo 0,35 sn), 418 / 429 yanıtı çalışmayı durdurur, yeniden denenmez.
- **Veriden bulunan iki tür** (`classify_crypto`): 1 dolara çakılı çift (10 günün 9'unda ±%3) → `pegged`; Haziran 2026'dan sonra listelenen ve adı "B" ile biten çift → `stock` (hisse / fon tokenı, 118 tane; **sezgisel kural**). İlk tarama koşusunda RLUSD ve "U" evrene sızmıştı; düzeltme sonuçları az oynattı.
- **Getiri** (`world.returns`): ABD'de temettü dahil; fiyatla dağıtımı tutmayan spin-off günleri sıfır. Kriptoda **işlem arasından sonraki ilk mumun hareketi getiri sayılmaz** (verideki on token değişiminin onu da aradan sonra geliyor; LUNA'nın çöküşü her gün işlem görerek oldu).

**Uygulama:**
- İki piyasa **aynı fiyat tablosunda** (`market_daily`, `source` = `crypto` / `us`; fiyat ve `volume_try` sütunu **dolar**). Fiyat sütunları `DECIMAL(28,12)` (bir coin doların milyonda biri olabilir; `world.ensure_serving_schema` var olan tabloyu bir kez genişletir). Kripto: en çok işlem gören 150 çift; ABD: bütün üyeler, 2015'ten beri (1,45 mn satır); `SPX` endeksi `instrument` olarak.
- **Tablo 2,4 → 4,0 milyon satıra çıkınca BIST piyasa özeti 18 saniyeye çıkmıştı** (endeks sorgusu bütün tabloyu tarıyordu). Düzeltme: `(source, trade_date)` dizini (`idx_market_source_date`; `world.ensure_serving_schema` var olan tabloya ekler), `Markets::lastDay()` (bir piyasanın en yeni günü, kaynak kaynak tek dizin bakışı) ve `Markets::bistIndex()` (BIST 100 serisi `XU100` satırlarından; hisse satırlarındaki endeks sütunuyla 274 günün hepsinde 0,04 puan içinde aynı). Özet 0,02 sn, kripto / ABD sayfaları 0,05–0,09 sn.
- `FinSent\Markets`: piyasa tanımları ve `BIST_ROWS` süzgeci. **Piyasa geneli bütün BIST sorguları bunu kullanır** (genişlik, tarayıcılar, model, asistan); yeni bir BIST sorgusu yazan da kullanmalı, yoksa kripto ve ABD satırları karışır.
- Uçlar: `/api/markets`, `/api/world/{market}`, `/api/world-scan`, `/api/symbols?market=`, `/api/strategy/universe?market=`, `/api/strategy/data?currency=NATIVE`.
- Grafik ve anlık fiyat sembolün piyasasına göre: kriptoda Binance (`ticker/24hr`, `klines`), ABD'de Yahoo (sınıf harfli kodlar: `BRKB` → `BRK-B`).
- **Sanal portföy bir piyasaya aittir** (`paper_accounts.market`): `bist` (TL, BIST 100), `crypto` (dolar, Bitcoin, kesirli adet), `us` (dolar, S&P 500). Başka piyasanın sembolü reddedilir. Strateji motoru kesirli lot destekler (`lotSize` < 1).
- Arayüz: kenar çubuğunda piyasa seçimi (`localStorage finsent.market`), `world.js` (piyasa sayfası, varlık kartı, Tarama), strateji laboratuvarında piyasa başına taslak.
- **Hiçbir gerçek emir iletilmiyor.** Otomatik işlem için yapılacaklar `docs/piyasalar.md` §5'te.

**Tarama (`scripts/world_scan.py`; tasarım koşudan önce commit edildi, `37ec881`):** 14 ölçü + kriptoya özgü 3 + ABD'ye özgü 1; sonraki 5 ve 20 gün (işaret gününden sonraki kapanıştan); maliyet sonrası yalnız-alım sepetleri; her piyasada kendi geçmişiyle eğitilen sıralama modeli; kıyas varlığında trend filtresi.
- **BIST ve kripto aynı örüntü, kriptoda iki katı:** oynaklık −0,076 (t −7,3; 15/15) / −0,155 (t −6,7; 8/8); zirveye yakınlık +0,077 (t 5,8) / +0,098 (t 4,3). ABD'de yok.
- **Model:** BIST ilişki 0,098 (t 7,2; 10/10), kripto 0,162 (t 7,1; 6/6), ABD 0,018 (t 1,4). İki piyasada da bilinen kaybeden: en kötü beşte bir −%1,4 / −%2,9 (20 gün).
- **Sepet:** kripto evrene göre +%37,4 (t 3,3), ama sepetin kendisi yılda +%10,7, düşüş −%86; Bitcoin'i tutmak +%13,1. Sepet Bitcoin'i açık farkla yalnızca 2021'de geçti.
- **Eşiği geçen sepetlerin hepsi kaybettiren sepetler:** "son 5 günün kaybedenleri" BIST −%12,6 (0/15 yıl), kripto −%25,1 (1/8).
- **Ek sınama (sonradan eklendi, `53efadf`, öyle işaretli):** sepet + trend filtresi kriptoda +%43,3 / −%66; **2021 çıkarılınca beş yılın toplamı +%4, Bitcoin +%30.** Bulgu sayılmaz. BIST'te filtre düşüşü −%61'den −%26'ya indiriyor (nakit faizsiz sayılarak).
- **ABD'de geçen iki ölçü ("küçük olan iyi") hayatta kalma yanlılığının ürünü.**
- `research_results['world_scan']`; sayfa `#/tarama`. İlk koşunun çıktısı `data/research/world/world_scan_first_run.json` (yerel).

**DAG:** `world_markets` (model sepetinden sonra; ağır okuyucular sırayla), ardından `paper_follow_world` (kripto / ABD portföylerine bağlı stratejiler yeni mumlarla), en sonda `akd_study`. Herkese açık veri paketi kripto ve ABD satırlarını içermez (`snapshot.export`).

**Testler:** Python 144 (`test_world.py` 12, `test_akd.py` 11), JS 55, PHP 19. Hiçbir test kaynağa gitmez.

**Bulunan ve düzeltilmeyen:** BIST fiyat güncellemesi `yfinance` 1.8.0 ile yapılıyor ve bu sürüm Yahoo'ya Chrome gibi görünerek gidiyor (`impersonate="chrome"`): projenin "dürüst User-Agent" kuralına aykırı. Yeni kod doğrudan ve kendi adıyla gidiyor; `market_refresh.py`, `instruments.py`, `gold_forecast.py`, `intraday.py` aynı yola çekilmeli.

**Yapılmayanlar:** kripto model sepetinin üretime alınması ve sanal portföyle ileriye doğru izlenmesi (BIST'teki `alpha.run` + `basket_follow` hattının uyarlanması); vadeli işlem verisi (fonlama, açık pozisyon); ABD için geçmiş endeks üyeleri; hisse tokenlarını ayıran kuralın borsanın kendi sınıflandırmasıyla değiştirilmesi; Yahoo hacim onarımı (§27); adı bilinmeyen 20 üye kodu.

---

## 29. Davetlilerle paylaşım (2026-12-01, kullanıcı isteği)

Kullanıcı: "sadece ben yakın arkadaşlarıma paylaşacağım bu uygulamayı, herkese açmayacağım lisanstan dolayı … onlara erişim verdiğimde ben yine geliştirmeye devam edebilmeliyim, onlara anlık bu güncellemeler gidebilmeli … feedback alarak geliştireceğim". Kullanıcı kılavuzu: `docs/paylasim.md` (kurulum adımları Cloudflare'in Aralık 2026 belgelerinden doğrulandı).

**Mimari.** Uygulama kullanıcının bilgisayarında kalır. İkinci bir web kabı, **`web-public`** (compose profili `share`), `.release` klasöründeki kodu sunar: deponun yayınlanmış commit'inde duran bir git worktree'si (git-ignore'da). Dışarıya **Cloudflare Tunnel** (`tunnel` kabı, belirteç `.env`'den `TUNNEL_TOKEN` olarak) ile açılır; kimin gireceğine **Cloudflare Access** karar verir (tek kullanımlık e-posta kodu, e-posta listeli Allow politikası). İki web kabı aynı MySQL'i kullanır. Ev kopyası (`web`, 8080) değişmedi: giriş yok, ziyaretçi sahiptir.

**Kimlik (`backend/src/Auth.php`, `AccessToken.php`, `AccessDenied.php`).**
- `Auth::boot()` `index.php`'de her istekte çalışır (sayfa kabuğu dahil; `/app.html` de `.htaccess` ile `index.php`'ye gider). `FINSENT_REQUIRE_LOGIN=1` ise `Cf-Access-Jwt-Assertion` başlığındaki belirteç doğrulanır: yalnız RS256, `kid` ile ekibin `public_certs` sertifikası, `iss` = `https://<ekip>.cloudflareaccess.com`, `aud` içinde `FINSENT_ACCESS_AUD`, `exp` / `nbf` / `iat` (60 sn pay), geçerli bir `email`. Eksikse 401; ayar eksikse 503. **Hiçbir uç bundan muaf değil** (`/api/health` dahil); statik dosyalar (yalnızca kod) Apache'den doğrudan çıkar.
- Sertifikalar `sys_get_temp_dir()` altında bir saat saklanır; bilinmeyen `kid` dakikada en çok bir yeniden indirme tetikler; Cloudflare'e ulaşılamazsa eldeki kullanılır. Ekip adı yalnızca `*.cloudflareaccess.com` olabilir.
- `Auth::owner()` kişisel satırların `owner` değeridir: sahip için `''`, davetli için küçük harfli e-posta. `FINSENT_OWNER_EMAILS`'teki adresler paylaşılan kopyada da sahiptir. `Auth::canAccess($rowOwner)`: kendi satırı ya da sahip. `Auth::requireOwner()`: yalnız sahip.
- `Auth::checkOrigin()`: GET dışındaki her istek uygulamanın kendi sayfasından gelmeli (`Origin` = `Host` ya da `FINSENT_PUBLIC_URL`; `Sec-Fetch-Site` cross-site / same-site ise ret). `Origin` yoksa (hat, betik) geçer. **Ev kopyasında da geçerli.**
- `FINSENT_ACT_AS=biri@ornek.com`: ev kopyasını o davetlinin gözüyle gösterir (yalnız giriş istemeyen kopyada okunur; yetki azaltır, artırmaz).

**Kişisel veri.** `paper_accounts`, `strategies`, `alerts`, `drawings` (anahtar `(owner, symbol)` oldu), `feedback` tablolarında `owner` (`utf8mb4_bin`). Eski veritabanlarına sütun ilk kullanımda eklenir (`Auth::ownerColumn`, `DrawingController::ensureTable`); eski satırlar sahibindir. Listeler `owner` ile süzülür. Sahip her portföye ve stratejiye id ile erişir, `GET /api/paper?all=1` herkesinkini verir: `paper_follow` ve `basket_follow` bunu çağırır (hat `FINSENT_WEB_URL=http://web`'e, yani ev kopyasına sahip olarak gider). Bir portföy yalnız aynı kişinin stratejisini izler. Model sayfasındaki "izleyen portföyler" kişinin kendisininkilerdir.

**Maliyet (`backend/src/Usage.php`).** `llm_usage (owner, day, kind, calls)`; gün İstanbul takvimiyle. `Usage::charge('tür')` (dolunca 429) ve `Usage::allow('tür')` (ücretsiz yedeği olan yerde `false`). Sayılan yerler: asistan mesajı, strateji üret / düzelt / değerlendir, metin analizi, hisse yorumu, canlı X araması. Davetli X aramasını zorlayamaz (`force`, `web`, `days` yok sayılır). Sınırlar `FINSENT_GUEST_LLM_PER_DAY` (30), `FINSENT_GUEST_LLM_TOTAL_PER_DAY` (200). Sahip de sayılır, sınırsız. Çağrı başarısız olsa da sayılır (maliyet yönünde güvenli taraf).

**Geri bildirim ve sahip görünümü.** `FeedbackController` (`feedback` tablosu; tür hata / oneri / soru, durum yeni / okundu / tamam, `reply`, `reply_seen`), `AccountController` (`/api/me`, `/api/users`; `app_users` yalnız paylaşılan kopyada dolar). Sürüm = `public/` ve `src/` altındaki en yeni dosya zamanı; sayfa üç dakikada bir `/api/me` sorar, sürüm değiştiyse "yeni sürüm" çubuğunu gösterir.

**Arayüz (`assets/share.js`).** `window.initShare()` `app.js` açılışında çağrılır; `window.finsentMe()`, `window.openFeedback()`, `window.renderSharing(host)` (Sistem sayfası, yalnız sahip). Davetliye ilk girişte karşılama notu (`localStorage finsent.welcome.1.<e-posta>`). `api()` 401'de `finsent:signedout`, ağ hatasında `finsent:unreachable`, ücretli bir çağrıdan sonra `finsent:llm` olayı yayar. Sayfa kabuğundaki betik ve stil adresleri `?v=<dosya zamanı>` ile damgalanır; statik dosyalar `Cache-Control: no-cache` ile gider (Cloudflare'in kenar önbelleği yoksa eski dosyayı saatlerce tutar). Telefonda menü alttaki kaydırılan tek satırdır.

**Betikler.** `paylasim.bat` (çift tıkta menü) / `paylasim.sh`: `baslat`, `yayinla [ref]`, `durdur`, `durum`. Başlatma: `.env`'deki üç ayarı yazdırmadan denetler → `finsent.bat sessiz` → `.release` yoksa `origin/main`'de oluşturur → `web-public` → **girişsiz istek 401 mi** → `tunnel`. Yanıt 401 değilse iki kap durdurulur (200: eski kod; 503: ayar). `yayinla` giriş katmanı olmayan bir commit'i worktree'ye dokunmadan reddeder (`git cat-file -e <ref>:backend/src/Auth.php`).

**Denendi (2026-12-01).** `backend/tests/e2e/share_selftest.py`: 76 / 76. PHP 24, Python 144, JS 55. Betiklerin ret yolları: eksik ayar, giriş katmanı olmayan sürüm, yanlış ayar (503 → durdurdu), eski kod (200 → uyarıp durdurdu). Tarayıcıda davetli görünümü (karşılama, geri bildirim, portföy, telefon düzeni) ve sahip görünümü (gelen kutusu, Paylaşım kartı).

**Denenmedi.** Gerçek Cloudflare tüneli ve Access girişi: hesap, alan adı ve belirteç kullanıcıda; `tunnel` kabı bu makinede hiç çalıştırılmadı (`cloudflare/cloudflared` imajı indirilmedi). `TUNNEL_TOKEN` ortam değişkeni ve Docker komutu Cloudflare belgesinden alındı. İlk gerçek kurulumda `paylasim.bat durum` ile "Registered tunnel connection" satırı ve gizli pencereden giriş denenmeli.

**Bilinen sınırlar.** (1) Bilgisayar kapalı ya da uykudayken site açılmaz. (2) Ev kopyası giriş istemez ve Docker 8080'i yerel ağa açabilir. (3) Veri lisansı: giriş denetimi yeniden dağıtım hakkı vermez; kullanıcıya söylendi, karar onun. (4) İki kopya tek veritabanını paylaşır: sütun silen bir değişiklik önce yayınlanmalı. (5) Kotalar çağrı sayısıdır, para değil. (6) Davetlinin kaydettiği strateji bir portföye bağlanırsa `strategy-runner` kabında, her iş için yeni bir `vm` bağlamında çalışır. Node `vm`'i güvenlik sınırı saymaz; bağlamdan çıkmayı başaran bir kod ağsız ve sırsız kapta kalır, ama ortak iş klasörüne yazabilir: en kötü durumda başka bir sanal portföyün o günkü emirlerini etkiler (yalnız sanal para). (7) Bir davetlinin verisini silen bir araç yok.

**Sonraki adımlar (yapılmadı).** Hep açık bir sunucu; davetlinin verisini silme / dışa aktarma; kotayı para cinsinden tutma (`cost_usd` yalnız X aramasında var); sayfa bazında kullanım sayımı; ev kopyasının portlarını `127.0.0.1`'e bağlama (kullanıcıya sorulacak: telefondan yerel ağla kullanıyor olabilir).

### 29b. Onaylı giriş, alan adsız paylaşım, barındırma seçenekleri (2026-12-01, aynı gün, kullanıcı isteği)

Kullanıcı ilk kurulumu görünce: "alan adına ücret ödemek istemiyorum … sürekli de açık kalsın istiyorum, Hugging Face'in sağladığı Space gibi bir şey … Cloudflare'e sürekli girip mailleri ekleyemem; linkini veririm, giriş yapmaya çalışan kişinin maili bana gelir, ben onay verebilirim mailden".

**Giriş artık varsayılan olarak sahibin onayıyla** (`FINSENT_SIGNIN=approval`; Cloudflare Access `FINSENT_SIGNIN=access` olarak duruyor). `backend/src/SignIn.php`, `Mailer.php`, `Settings.php`, `Controllers/AccessController.php`, `public/giris.html`, `src/cli.php`.
- Akış: davet kodlu bağlantı → ad + e-posta → `POST /api/giris/iste` → tarayıcıya cihaz belirteci (`fs_device` çerezi) ve 6 haneli kod → sahibe e-posta + uygulamada istek → onay → bekleyen tarayıcının `GET /api/giris/durum` sorgusu oturum çerezini (`fs_session`, 60 gün, kullanıldıkça yenilenir) alır.
- **Yazılan adres kanıt değildir** (yalnız sahibe e-posta gidiyor): onaylanan şey cihazdır, kod bunun içindir. Zaten içeride olan bir adres adına gelen istek e-postada ve arayüzde işaretlenir. Daha güçlüsü (yapılmadı): içerideki kişinin yeni cihazını kendi açık oturumundan onaylaması.
- **Sahip onayla girilmez:** sahip adresi yazılırsa `kind = 'owner'` istek oluşur, e-postaya `/gir/{id}.{belirteç}` bağlantısı gider (30 dk, tek kullanım), oturum bağlantıyı açan tarayıcıda açılır. Evdeki kopyadan `POST /api/access/owner-link` ile de üretilir.
- E-postadaki `/onay/{id}.{belirteç}` sayfası GET ile hiçbir şey değiştirmez; karar POST düğmesiyle. Bağlantılar tek kullanımlık; taban adres `FINSENT_PUBLIC_URL` → `app_settings.public_url` (betik yazar) → en son istek Host'u. Sayfalar `Referrer-Policy: no-referrer`.
- Sınırlar: hatalı davet kodu adres başına 10/saat, toplam 300/saat (kod ~50 bit); geçerli istek 20/saat; e-posta 40/gün, kişi başına 10 dakikada bir; kişi başına en çok 3 bekleyen istek. Engelli adres normal yanıt alır, sessizce bekler (`status = 'ignored'`).
- Tablolar: `access_people`, `access_requests`, `access_sessions`, `app_settings`. Belirteçlerin yalnızca SHA-256 özeti saklanır. Hepsi `snapshot.PERSONAL` içinde.
- Giriş yapmadan erişilen uçlar yalnızca `index.php` başındaki blok: `/api/giris/iste`, `/api/giris/durum`, `/onay/…`, `/gir/…` ve (401'de) giriş sayfası. Oraya ekleme yapmak güvenlik kararıdır.
- **E-posta Resend HTTPS API'si ile** (`RESEND_API_KEY`): ücretsiz barındırıcılar SMTP kapılarını kapatıyor; alan adsız Resend yalnızca hesabın kendi adresine gönderir (403 `validation_error` aksi halde), bu uygulamanın tek alıcısı o. Resend `User-Agent` başlığı ister. Anahtar yoksa istekler yalnızca uygulamada görünür.
- **PHP uyarıları artık yanıta yazılmıyor** (`display_errors=0`, `index.php` başı): bir uyarı başlıkları (çerez, JSON) bozuyor ve dosya yolu gösteriyordu.

**Tünel.** `CLOUDFLARE_TUNNEL_TOKEN` yoksa `paylasim baslat` bir **Quick Tunnel** açar (`tunnel-quick` servisi, profil `share-quick`): hesap ve alan adı yok, adres `*.trycloudflare.com`, **her başlatmada değişir**, Cloudflare "test ve geliştirme için" diyor (200 eşzamanlı istek, SSE yok, süre garantisi yok). Betik adresi günlükten okur (`cli.php tunnel-url`), `app_settings.public_url`'e yazar, davet bağlantısını basar. Adres değişince çerezler de boşa düşer: herkes yeniden onay ister. **Gerçek bir Quick Tunnel bu makinede açılmadı** (kullanıcıdan izin beklendi); adres okuma günlük benzetimiyle sınandı.

**Barındırma araştırması (servislerin kendi sayfalarından, 2026-12-01).**
- Hugging Face: "Static Spaces are free for everyone. Gradio and Docker Spaces run on compute and require a paid plan to create: PRO" (9 $/ay). Ayrıca disk kalıcı değil, dışarıya yalnızca 80/443/8080.
- Render ücretsiz web servisi: 512 MB / 0,1 CPU, 15 dk boşta uyur (~1 dk açılış), ayda 750 saat, kalıcı disk yok, SMTP kapalı. Aiven'da ücretsiz MySQL kalmadı. Koyeb'de ücretsiz web katmanı yok. TiDB Cloud Starter: 5 GiB + ayda 50 M RU ücretsiz, MySQL uyumlu.
- Oracle Always Free: 2 AMD mikro + Arm (2 OCPU / 12 GB eşdeğeri) + 200 GB; kayıtta kart doğrulaması (ön ödemeli / sanal kart kabul etmiyor); 7 gün boşta kalan ücretsiz sunucuyu geri alabiliyor (CPU, ağ ve bellek %20 altı).
- Tailscale Funnel: bütün planlarda, kalıcı `*.ts.net` adresi (bilgisayardan kalıcı ücretsiz adres için; yazılmadı).
- Serving veritabanı ~1,45 GB (`market_daily` 937 MB).
- **Karar kullanıcıda, soruldu:** Oracle (kart gerekir; compose değişmeden, veri hattı dahil) ya da Render + TiDB (kartsız; TiDB uyarlaması ve bilgisayardan veri gönderimi yazılmalı).

**Denendi.** Öz-test 142 / 142 (onaylı giriş 66 + Access 76), PHP 27, Python 145, JS 55. Tarayıcıda: giriş sayfası → istek → evdeki Sistem sayfasında kodla görünme → Onayla → bekleyen sekmenin kendiliğinden açılması. Betikler (bat ve sh): yayın, durum, adres kaydı (benzetim), durdur.

### 29c. Hep açık kopya (Render + TiDB), eski veri, asistanın bağlamı (2026-12-01 akşamı, kullanıcı isteği)

Kullanıcı: "render tidb yapalım. ABD borsası için de daha geçmişe yönelik veri varsa çek, coin için de çek" ve "Grok'u beslediğimiz veri bağlam ne tam olarak, güzel bir bağlam verelim, her sorduğum soruyu cevaplayabilsin". Ayrıca: Fable kotası biterse Opus'a (en yüksek çaba) geçip devam edilecek; oturum kendi modelini değiştiremiyor, kullanıcı model menüsünden seçer.

**Hep açık kopya.**
- `deploy/render/` (Dockerfile, `start.sh` = Render'ın `PORT`'unu dinle, `php.ini` = opcache + İstanbul saati, `apache.conf` = 8 süreç) ve kökte `render.yaml` (ücretsiz web servisi, Frankfurt, `main`'e her itişte yeniden kurulur; sırlar panelde sorulur).
- `backend/src/Db.php`: `MYSQL_SSL_CA` varsa TLS (sunucu sertifikası doğrulanır), `MYSQL_TIME_ZONE` varsa oturum saat dilimi. `FINSENT_TRUST_PROXY=1`: ziyaretçi adresi `X-Forwarded-For`'un ilk girdisinden.
- `pipeline/finsent/cloud.py`: `cloud-init` (schema.sql'i uygular; `AUTO_INCREMENT`'li tablolara `AUTO_ID_CACHE 1`), `cloud-push [--since YYYY-MM] [--tables] [--dry-run]`, `cloud-status`. Tablolar parçalara bölünür (`PARTS`: ay / değer / anahtarın ilk N karakteri; gerisi tek parça); parmak izi kaynakta hesaplanır (`BIT_XOR(CRC32(...))`), gönderilenlerin izleri hedefteki `cloud_sync` tablosunda durur; değişen parça tek işlemde silinip yeniden yazılır. `snapshot.PERSONAL` asla okunmaz. **Bir parça, iki tarafta da indeksli bir aralıkla bulunabilmelidir** (ilk denemede ifadeyle bölünen tablo binlerce parça ve parça başına tam tablo okuması üretti).
- DAG: en sonda `cloud_push` (ayar yoksa atlar). compose: `FINSENT_CLOUD_DB_*` airflow'a geçer.
- **Yerelde denendi** (`pingcap/tidb` v7.5.1, `finsent-tidb-test` kabı, compose ağında, port 4000): şema değişmeden uygulandı (40 tablo); Eylül 2026'dan beri olan aylar 224 parça / 877.473 satır / 2 dakikada gitti; uçtan uca öz-test Render imajı + TiDB ile 141 / 141 (`SELFTEST_IMAGE=finsent-render-test SELFTEST_DB_HOST=finsent-tidb-test SELFTEST_DB_PORT=4000`); 44 veri ucu MySQL ile aynı durumu döndü (çift sayfası hariç: deneme veritabanında yeterli gün yok).
- **Denenmedi:** TiDB Cloud'un kendisi ve Render (hesap yok). TiDB Cloud'da TLS zorunlu, kullanıcı adı önekli, harmanlama `utf8mb4_general_ci` (Türkçe harmanlama yok: büyük/küçük harf duyarsız aramalarda `ı/İ` davranışı farklı olabilir), ücretsiz planda sorgu başına bellek 256 MiB, bağlantılar 30 dakikada kesilebilir.
- **Kullanıcıdan beklenen:** TiDB Cloud ve Render hesapları, `.env`'ye üç `FINSENT_CLOUD_DB_*` değeri, Render panelinde sırlar; `main`'e birleştirme onayı (Render `main`'i kurar). Adımlar `docs/paylasim.md` "Hep açık kopya" bölümünde.
- Bilinen eksikler: bulut kopyasında stratejiye bağlı portföyler izlenmiyor; iki kopyanın kişisel verisi ayrı; `social_sentiment` / `llm_insights` bulutta yazılırsa sonraki gönderimde kaynaktakiyle değişir.

**Eski veri (`world.py`).** `US_FROM` 2000 → 1927-12-01: depo 2.973.039 → 4.427.473 günlük çubuk; S&P 500 endeksi 1927-12-30'dan (24.846 seans), 27 üye 1970 öncesinden, 344 üye 2000 öncesinden. Sunum tablosu hâlâ 2015'ten (`SERVING_US_FROM`). 1970 öncesi zaman damgaları Windows'ta `datetime.fromtimestamp`'i bozuyordu → `utc_day()`. Kripto zaten her paritenin Binance'teki ilk gününden tamdı; yalnız Bitcoin için 2011-08-18 → 2017-08-16 arası (2.191 gün) Bitstamp'ten eklendi (`update_prehistory`, `trades IS NULL` ile ayırt edilir). "Yavaşla" yanıtı artık kuyruktaki istekleri de anında durduruyor (titrek test düzeldi). **Tarama uzun geçmişle yeniden koşulmadı**; ABD örneği bugünkü üyeler olduğundan geriye gittikçe hayatta kalma yanlılığı büyür.

**Asistanın bağlamı (`AgentTools.php`, `AgentController.php`).** Üç yeni araç: `data_catalog` (üç piyasa, her veri kümesinin satır sayısı ve aralığı, kayıtlı çalışmalar, veride OLMAYANLAR, hangi soru hangi araç; bir saat önbellek), `get_study(key, path?)` (çalışmanın ana hatları, istenirse bir dalı; taramanın ana hatlarında her ölçünün IC ve t değeri), `get_world_market(market, symbols?)`. Fiyat araçları kripto paritesi ve ABD koduyla da çalışır (sembol 12 karaktere kadar). Sistem talimatı üç piyasayı ve "emin değilsen önce kataloğu oku, veride yoksa söyle" kuralını içerir; sayfa seçili piyasayı gönderir. Canlı tek soruyla denendi: katalog → taramanın üç dalı → doğru rakamlar ve ABD için hayatta kalma notu.

**Nerede kaldı / sıradaki işler.**
1. airflow imajı yeni `world.py` ve `cloud.py` ile yeniden kurulmalı (`docker compose build airflow && docker compose up -d airflow`), günlük akış çalışmıyorken. Eski imajda bir ABD hissesinde bölünme olursa o hissenin 2000 öncesi çubukları silinir.
2. Kullanıcı hesapları açıp değerleri girdiğinde: `cloud-init`, `cloud-push --since 2025-01`, `cloud-push`; Render'da Blueprint; adresi `FINSENT_PUBLIC_URL`'ye yazmak; kendi girişini denemek.
3. PR #6 ve #7 `main`'e birleşmeli (kullanıcının onayı gerekir); Render `main`'i kurar. (Oldu: bkz. §29d.)
4. İsteğe bağlı: taramayı uzun ABD geçmişiyle ayrı bir koşu olarak tekrarlamak; bulut kopyasında strateji izleme; `pingcap/tidb` deneme kabını (`finsent-tidb-test`) ve `finsent-render-test` imajını silmek.

### 29d. Hep açık kopya kuruldu; hız: sorgular, saklanan cevaplar, ısıtma (2026-12-03)

**Durum.** Kullanıcı TiDB Cloud'u (Starter, Frankfurt / eu-central-1, `8.0.11-TiDB-v8.5.3-serverless`) ve Render'ı açtı. `cloud-init` ve tam gönderim yapıldı (1.044 MB; `market_daily` 4.031.933, `disclosures` 257.327, `disclosure_sentiment` 504.782 satır). Render Blueprint uygulandı ve `main`'i kuruyor; adresini kullanıcı henüz yazmadı. PR #8 `main`'de; bu bölümdeki her şey PR #9'da (`claude/cloud-init-path`) ve `main`'e birleşene kadar Render'da yok.

**Ölçüm (eski kod; Render imajı bilgisayarda, veritabanı TiDB Cloud; ilk / ikinci istek, saniye).** `/api/overview` 18,6 / 3,8 · `/api/symbols?market=bist` 5,4 / 12,7 · `/api/news-impact` 17,9 / 12,9 · `/api/event-study` 5,1 / 9,5 · `/api/strategy/universe` 7,7 / 1,0 · `/api/markets` 5,3 / 1,4 · `/api/market/THYAO` 3,6 / 3,2 · `/api/disclosures?symbol=THYAO` 3,9 · `/api/sentiment/THYAO/daily` 2,2. Bilgisayardan her istekte bağlantı ≈0,34 sn, sorgu başına ≈0,1 sn yol payı var; Render veritabanıyla aynı şehirde.

**Neden yavaştı.** TiDB Serverless tam taramada saniyede ≈1 milyon satır okuyor: `SELECT DISTINCT source FROM market_daily` 5 sn / 4.853 RU (`Markets::lastDay('bist')` içinde, birçok uçta), `COUNT(*) FROM market_daily` 13,7 sn, sembol başına son çubuk 5,7 sn. `v_sentiment` görünümü (OR'lu anti-join) her sembol sorgusunda bütünüyle kuruluyor: 504.782 satır, 2,2 sn, ≈2.200 RU. Görünümü üç başka biçimde yazmak yardım etmedi; TiDB türetilmiş tabloya indeksle birleşemiyor.

**Yapılanlar.**
- `FinSent\Sentiment::join($of, $required)`: tek sembole bakan sorgular görünüm yerine tabloya iki kez birleşir (`sx` = sözlük dışı okuma, `s` = `COALESCE(sx.provider, 'lexicon')`). Görünümle aynı satırlar (iki motorda, 7 sembol × 4 sorgu ve 8 toplam sorgusuyla karşılaştırıldı); THYAO olayları bulutta 2,18 → 0,10 sn, evde 0,45 → 0,017 sn. Bütün tabloyu toplayan sorgular görünümde kaldı (kazanç yok). Bu birleştirmeden sonra gelenler `ON e.disclosure_id = d.disclosure_id` yazılır (`USING` belirsiz kalır).
- `Markets::sources()`: kaynak adları `idx_market_source_date` üzerinde atlayarak okunur (`ORDER BY source LIMIT 1`, sonra `source > ?`).
- `FinSent\Cache` (yalnızca `FINSENT_CACHE=1`: Render imajında açık): `Router::shared()` ile kaydedilen GET cevapları gzip'li olarak `api_cache` tablosunda, adres + sıralı parametreler adıyla tutulur; `damga = data_version|kod` aynı kaldıkça verilir. `data_version` `app_settings`'te durur ve onu `cloud-push` yazar; kod damgası Render'da `RENDER_GIT_COMMIT`. İsabet tek sorgudur; başlık `X-FinSent-Cache: hit|miss|off`. `data_version` yoksa hiçbir şey saklanmaz (evdeki veritabanı, tünel kopyası: veri her an değişebilir).
- `Auth::sealed()`: paylaşılan her cevap, önbellek kapalıyken de, ziyaretçinin kimliği erişilmez halde hesaplanır; soran işleyici `LogicException` ile düşer (500). Bir kişiye özel cevap böylece herkese saklanamaz.
- Rotalar `backend/src/Routes.php`'ye taşındı (80 rota, 34'ü paylaşılan; `index.php` yalnızca kapılar ve asistan akışı).
- `cloud.py`: değişiklik yapan gönderim sonunda yeni `data_version` ve boşaltılmış `api_cache` (`mark_changed`); gönderim sürerken `push_open` işareti (yarıda kalırsa sonraki gönderim, gönderecek bir şeyi olmasa da, yeniden duyurur); `ensure_schema` (schema.sql değiştiyse `cloud-init`'in yaptığını gönderimin başında yapar); `warm()` / `finsent cloud-warm`: `cloud.WARM`'daki 25 adresi kopyaya hesaplatır. `cloud.run()` = gönder, sonra ısıt; ısıtmanın başarısızlığı akışı düşürmez.
- Isıtma kapısı `POST /api/warm` (başlık `X-FinSent-Warm`, gövde `{"path": …}`): veri hattı anahtarın SHA-256'sını ve bitiş zamanını `app_settings.warm_key`'e yazar (30 dakika, veritabanının saatiyle), iş bitince siler. Kapı yalnızca paylaşılan bir adresi, kimse giriş yapmamışken ve mühür altında hesaplar.
- Kopya adresini kendisi bildirir: Render'ın verdiği `RENDER_EXTERNAL_URL`, `SignIn::baseUrl()`'de `FINSENT_PUBLIC_URL`'den sonra gelir (Render'da `FINSENT_PUBLIC_URL` boş kalır) ve `app_settings.copy_url`'ye yazılır; `cloud-warm` ve `cloud-owner-link` adresi oradan okur (`FINSENT_CLOUD_URL` ya da `--url` ile başka adres verilebilir).

**Sonraki ajan için kurallar.**
- Bir rota `shared()` ile kaydedilecekse cevabı: herkese aynı olmalı; `Auth` / `Usage`'a bakmamalı; o anda dış servise gitmemeli (canlı fiyat, gün içi mum); bugünün tarihine göre değişmemeli (`model-score` bu yüzden paylaşılmıyor: `CURDATE` penceresi); kopyanın kendi yazdığı tablolardan okumamalı (sosyal nabız, günün özeti). Serbest metin araması `$when` ile dışarıda tutulur. Emin değilsen `get()` kullan: yanlış `shared()` bir kişinin cevabını herkese verir.
- Yeni ağır bir sayfa eklenince adresi, sayfanın istediği biçimde, `cloud.WARM`'a eklenir (`test_every_warmed_address_is_one_the_app_keeps`).
- `main`'e birleştirme kod damgasını değiştirir: saklananlar yeniden hesaplanır. Dağıtımdan sonra `docker compose exec airflow finsent cloud-warm` çalıştırılırsa ilk ziyaretçi beklemez; yoksa akşamki gönderim yapar.
- `api_cache` ve `app_settings` hiçbir yere gönderilmez (`cloud.SKIP`); uçtan uca test kendi yazdıklarını `selftest-` önekiyle işaretler ve siler, gerçek bir `data_version`'ın üstüne yazmaz.

**Ölçüm (yeni kod; aynı düzen; saniye).** Saklanmadan: `/api/market/THYAO` 1,7 · `/api/disclosures?symbol=THYAO` 0,74 · `/api/sentiment/THYAO/daily` 0,59 · `/api/strategy/universe` 1,25 · `/api/markets` 1,86; bütün tabloyu tarayanlar değişmedi (`/api/overview` 18, `/api/news-impact` 13, `/api/symbols?market=bist` 5 ila 8, `/api/event-study` 5, `/api/funds` 4,4). Gerçek komutlarla: `cloud-push` sürümü yazdı, `cloud-warm` 25 adresi 83 saniyede hazırladı; sonra 54 adresin 54'ü saklanandan geldi, her biri 0,41 ila 0,58 sn (bilgisayardan Frankfurt'a yol payı ≈0,45 sn).

**Doğrulanmadı / bilinenler.**
- Render'ın kendisinde hiçbir şey ölçülmedi (adres bekleniyor, kod `main`'de değil). Render'ın istek zaman aşımı belgelerinde yazmıyor; en uzun ısıtma isteği 18 sn.
- `/api/funds/stock/{symbol}` saklanmadan 3,9 sn (ilişkili alt sorgular): hisse sayfasındaki fon kartı ilk açılışta bekler.
- TiDB'de aynı cevap iki hesaplamada bayt bayt aynı çıkmayabiliyor: ondalıkların son haneleri (paralel toplama) ve `ORDER BY`'sız `GROUP BY` satırlarının sırası. Sayfa bu satırları ada göre eşliyor; saklanan cevap iki gönderim arasında sabit.
- `/api/disclosures` yalnızca `published_at`'e göre sıralıyor; aynı andaki bildirimler sayfa sınırında yer değiştirebilir. Eşitlik bozucu (`, d.disclosure_id DESC`) bulutta genel listeyi 0,10 → 1,0 sn yaptığı için eklenmedi.
- Testler: Python 162, PHP 34, JS 49 + 6, uçtan uca 168 (evde) ve 167 (Render imajı + yerel TiDB; fark, sahibin portföyü olmadığında atlanan eski bir kontrol).
