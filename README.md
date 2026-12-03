# FinSent: Financial Sentiment & Pattern Analysis Tool

> 📘 **Türkçe eğitim rehberi:** [docs/EGITIM.md](docs/EGITIM.md) explains every technology in the project, what it is for and how it is used, with architecture diagrams.
> 🤝 **Agent handoff:** [AGENT_HANDOFF.md](AGENT_HANDOFF.md) gives the current state, decisions, findings and open tasks.
> ⚠️ Research and education project. Nothing here is investment advice.

FinSent brings Borsa Istanbul market data and KAP (Kamuyu Aydınlatma Platformu) company disclosures into one analysis application; crypto pairs and US stocks sit next to it with the pages that need prices only ([Crypto and US stocks](#crypto-and-us-stocks-finsentworld-market-selector-tarama)). It has four parts:

| Layer | What it does | Where |
|---|---|---|
| **PHP/MySQL backend** | REST API plus a dashboard over market data, disclosures, sentiment, chart patterns and event studies. It also does real-time LLM sentiment for any text and writes LLM interpretations of a symbol's signals. | `backend/` |
| **LLM sentiment & pattern recognition** | xAI Grok (or Claude) with structured outputs scores each KAP disclosure: label, score, confidence, event type and key points. Grok's X and web search tools add per-stock social sentiment and a daily market brief. An offline Turkish finance lexicon is the baseline and the fallback. Rule-based detectors find candlestick, trend, momentum, volatility and volume patterns. | `pipeline/finsent/sentiment`, `pipeline/finsent/patterns.py` |
| **Airflow pipeline → S3** | Loads market data and disclosures into the S3 raw zone. It deduplicates, retries with exponential backoff and runs data-quality gates (including checks for missing observations). It then scores sentiment, detects patterns and loads MySQL. | `airflow/dags`, `pipeline/finsent` |
| **Databricks / PySpark** | Builds Delta bronze → silver → gold tables and sentiment features, runs an event study and a reaction model, and tracks everything in MLflow. It ships as a Databricks Asset Bundle and also runs locally on Spark. | `databricks/` |

```
 Yahoo Finance ─► market_refresh ─► data/market/bist_updates.db ┐
 bist_model_ready.db (1996-2025, read-only) ────────────────────┴─► market.py (auto)
 KAP public API (list + notice text) ─► kap_live.py
                                    ┌──────────────────────── Airflow: finsent_ingest (weekdays 19:30) ──────────┐
                                    │ refresh_market ─► ingest_market ─ dedup ─ DQ gate ─► s3://…/raw/market/     │
                                    │ ingest_kap ── noise filter ─ dedup ─ DQ gate ─ notice text ─► raw/kap/      │
                                    │   score_sentiment (Grok fast model | Claude | lexicon) ─► curated/sentiment │
                                    │   detect_patterns ─► curated/patterns                                      │
                                    │   load_serving_db ─► MySQL ──► PHP API + dashboard (:8080)                 │
                                    │   paper_follow ─► strategy-runner (no network) ─► paper orders              │
                                    │   social_sentiment (Grok x_search) · market_brief (Grok web + X search)    │
                                    └───────────────┬────────────────────────────────────────────────────────────┘
                                                    ▼ trigger
                                    ┌──── Airflow: finsent_lakehouse (local Spark  |  Databricks job) ───────────┐
                                    │ bronze (Delta) ─► silver ─► gold_sentiment_features / gold_event_study     │
                                    │ evaluate ─► MLflow (:5000) + model_evaluations (MySQL)                     │
                                    └────────────────────────────────────────────────────────────────────────────┘
```

## Quick start

Requirements: Docker Desktop with about 6 GB of RAM and about 4 GB of free disk.

```bash
git clone https://github.com/AliEmreArar/finsent && cd finsent
cp .env.example .env                              # optional: XAI_API_KEY for Grok features
docker compose up -d --build
docker compose exec airflow finsent seed          # downloads the data snapshot (~730 MB), ~10 min
```

On a **Linux** host, Airflow must be able to write the bind-mounted `data/` folder. Before `up`, either run `echo "AIRFLOW_UID=$(id -u)" >> .env` or run `sudo chown -R 50000:0 data`. Without one of them, `finsent seed` fails with `PermissionError: /opt/finsent/data/...`. Docker Desktop on Windows and macOS does not need either.

**Opening it afterwards, in one step:** double-click `finsent.bat` on Windows, or run `./finsent.sh` in Git Bash, on macOS or on Linux. It starts Docker Desktop if it is not running, brings the services up, waits until the app answers and opens it in the browser (about half a minute when Docker has to start, a few seconds when everything is already up). On Windows it starts Docker Desktop through the desktop shell, the way a click on its icon does: started as a child of a tool that keeps its processes in a container of its own, Docker's backend cannot open the socket files of its last session and shows its error window instead of starting.

Open http://localhost:8080. Everything except the live LLM features works without an API key: the agent panel, rescoring, X search and the market brief need `XAI_API_KEY`.

**Sharing it with invited people:** `paylasim.bat` (or `./paylasim.sh`) opens the app to the people you choose and to nobody else, while you keep developing. See [Sharing with invited people](#sharing-with-invited-people-paylasimbat-finsentauth).

### Data snapshot

The data is published as versioned **GitHub Releases** tagged `data-YYYY-MM-DD`; the first one is [data-2026-11-08](https://github.com/AliEmreArar/finsent/releases/tag/data-2026-11-08). Each release has one zstd Parquet file per serving table, the gzipped SQLite price files, the trained models and a `manifest.json` with row counts and sha256 checksums.

`finsent seed` (in `pipeline/finsent/snapshot.py`) does the following:

1. Finds the newest `data-*` release. A specific one can be chosen with `--tag`.
2. Downloads the assets and verifies every checksum.
3. Truncates and loads the MySQL tables.
4. Unpacks the price files into `data/market/` and the models into `data/models/`.
5. Rebuilds the S3 lake. `--no-lake` skips this step.

Personal tables (chart drawings, alerts) are never exported.

| Content | Rows | Coverage |
|---|---|---|
| KAP disclosures | 254,119 | 2021-01-04 → 2026-11-06 |
| Sentiment scores (Grok + lexicon) | 501,574 | |
| Daily prices | 2,359,058 | 1996-12-27 → 2026-11-07 |
| Patterns, event returns, forecasts, research results | | |

After seeding, the daily DAG keeps the data current from Yahoo and KAP.

To publish a new snapshot (maintainer):

```bash
finsent export-snapshot --out data/snapshot_release
gh release create data-$(date +%F) data/snapshot_release/* --title "Data snapshot $(date +%F)"
```

**Sources and terms:**

- **Prices:** Yahoo Finance and the original BIST history. They may be subject to the provider's terms and are shared for research and education only.
- **Disclosures:** public regulatory filings from KAP (www.kap.org.tr). Cite the source.
- **Sentiment:** model-generated and may contain errors.

`forecast_v2.joblib` is a pickle. Only load snapshots from this repository.

| Service | URL |
|---|---|
| Dashboard / API | http://localhost:8080 (API under `/api/...`) |
| Airflow | http://localhost:8081 (`admin` / `admin`) |
| MLflow | http://localhost:5000 |
| MySQL | `localhost:3307`, `finsent` / `finsent` |
| S3 (SeaweedFS) | http://localhost:8333, bucket `finsent-lake`, keys `finsent` / `finsent-dev-secret`. Persistent S3-compatible store; `finsent rebuild-lake --start … --end …` rewrites the lake from MySQL if it is ever lost |

Run a backfill by triggering the ingestion DAG with a window. It triggers the lakehouse DAG when it finishes:

```bash
docker compose exec airflow airflow dags unpause finsent_ingest
docker compose exec airflow airflow dags unpause finsent_lakehouse
docker compose exec airflow airflow dags trigger finsent_ingest \
  --conf '{"start": "2026-11-02", "end": "2026-11-06"}'
```

The scheduled run (weekdays at 19:30 Istanbul time, after the close) processes the current day: it refreshes prices from Yahoo, pulls that day's KAP disclosures, scores them with Grok, runs the X search for the most active stocks and writes the market brief. Keep backfills to a week or two per run. Each run downloads at most `FINSENT_KAP_MAX_BODIES` notice texts (default 400), spaced `FINSENT_KAP_INTERVAL_S` apart (default 2 s). The Grok search tasks only run when the window ends within the last 3 days.

## Data sources

- **Market history (real, read-only):** the BIST daily history in `data/market/bist_model_ready.db`, delivered by `finsent seed` (1996 → 2025-11-21, 586 symbols, with indicators). FinSent opens it read-only. It has no opening price, so `open` is set to the previous close and flagged `open_is_estimated`. Candlestick detectors then use stricter thresholds and half strength.
- **Market updates (real, Yahoo Finance):** `python -m finsent.market_refresh` (or the DAG's `refresh_market` task) downloads every active symbol plus XU100 and USDTRY from Yahoo with `yfinance`. It starts at the day after the history ends and writes `data/market/bist_updates.db` with the same columns plus a real open. Indicators are computed on the Yahoo series with about 300 days of warm-up. In the default `FINSENT_MARKET_SOURCE=auto` mode, the pipeline serves the history up to 2025-11-21 and the updates after it; the seam is continuous. Market-cap columns are not available from Yahoo. Symbols that were delisted in the meantime are reported as missing (for example KOZAA and KOZAL).
- **Intraday quote:** `GET /api/quote/{symbol}` uses Yahoo's chart API (BIST data is about 15 minutes delayed, cached for 60 s). The symbol page shows it with an intraday chart.
- **KAP disclosures (real):** with `FINSENT_KAP_MODE=live`, `kap_live.py` calls the same public endpoints www.kap.org.tr's own UI uses. It makes one list request per weekday (`POST /tr/api/disclosure/members/byCriteria`, memberType `IGS`). Mechanical notices are dropped (circuit breakers, debt-instrument notices, company info forms, BISTECH announcements). A notice naming several stocks becomes one row per stock. For new, price-relevant notices (special situations, new business, M&A, buybacks, capital increases, dividends, ratings, lawsuits…), the full text is read from `/tr/Bildirim/{index}`. Requests are throttled, retried and sent with an honest User-Agent (`FINSENT_KAP_USER_AGENT`). Respect KAP's terms of use.
- **KAP history:** `python -m finsent.cli backfill-kap --start 2021-01-01 --end 2026-10-02 --scorer lexicon` pulls past disclosures newest-first, in two-week windows of list data only, with 4 s between requests. It scores them and loads them into MySQL. It is safe to stop and re-run: dedup skips what is already stored, and windows that hit KAP's rate limit are simply retried on the next run. Rescoring the history with Grok (`--scorer xai`) costs about $0.0005 per disclosure.
- **Sample mode (`FINSENT_KAP_MODE=sample`):** `scripts/generate_kap_sample.py` writes about 1,450 synthetic disclosures flagged `source="sample"`, for offline development. `python -m finsent.cli reset-disclosures --source sample --yes` removes them again.

## LLM integration

The provider is picked by `FINSENT_LLM_PROVIDER` (`auto` → Anthropic if `ANTHROPIC_API_KEY` is set, else xAI if `XAI_API_KEY` is set, else the lexicon).

**xAI Grok** (`pipeline/finsent/sentiment/grok.py`, `backend/src/Services/GrokClient.php`):

| Task | Model (env) | API |
|---|---|---|
| Bulk KAP disclosure scoring (pipeline) | `XAI_FAST_MODEL` = `grok-4.20-0309-non-reasoning` (~$0.0005/notice) | `/v1/chat/completions` + strict `json_schema` |
| Live analysis, symbol insight | `XAI_MODEL` = `grok-4.7` | `/v1/chat/completions` + strict `json_schema` |
| Social sentiment per stock (X posts) | `XAI_MODEL` | `/v1/responses` + `x_search` tool (date window) + `text.format` JSON schema; cited posts come back as `url_citation` annotations (~$0.10–0.15 per stock) |
| Daily market brief | `XAI_MODEL` | `/v1/responses` + `web_search` + `x_search` |

- The DAG runs social sentiment for `FINSENT_SOCIAL_SYMBOLS`, or for the `FINSENT_SOCIAL_TOP_N` (default 10) stocks with the most disclosures in the past week, topped up with the most traded names. The dashboard's **Grok ile X'te ara** button runs it on demand; results are cached for the day in `social_sentiment`.
- Symbol insights also see the latest X sentiment.

**Anthropic Claude** (`llm.py`, `ClaudeClient.php`): the official SDKs, structured outputs, `effort: low` and server-side refusal fallbacks. Used when `ANTHROPIC_API_KEY` is set.

**Fallbacks:** if there is no key, the API errors or the model refuses, every path falls back to the lexicon (`finsent/resources/lexicon_tr.json`). Python and PHP implement the same algorithm on the same file and agree on all 80 labelled examples. Insights fall back to a rule-based summary. The MLflow classifier benchmark compares the lexicon with every configured LLM model on the labelled set.

## Direction forecasts (v2)

`pipeline/finsent/forecast.py` (DAG task `direction_forecast`, or `python -m finsent.forecast [--predict-only]`) gives each stock three numbers for **1, 5 and 20 trading days**:

- **P(up):** probability of a positive absolute return.
- **P(beat BIST 100):** probability of beating the index.
- **Rank:** today's position among all stocks.

**How it works**

- **Model:** a gradient-boosted classifier per target and horizon, on about 40 features plus their daily cross-sectional percentiles. Features cover momentum and reversal at several lengths, volatility, liquidity, size, beta and residual momentum, distance to highs and averages, RSI/MACD/Bollinger, and the market regime including USD/TRY.
- **Calibration:** isotonic, fitted on the year before the model is used.
- **Training data:** all BIST stocks since 2008, roughly 1.5M stock-days.
- **Retraining:** weekly, in about 10 minutes. Models are saved to `data/models/forecast_v2.joblib`; other days reuse them.
- **Analogs:** nearest past days of the same stock are shown for context only. Their backtest showed no out-of-sample skill.

**How it was chosen**

16 variants were compared with walk-forward evaluation over 2022–2026. The study is in [`docs/forecast_research.md`](docs/forecast_research.md) and in MLflow under `finsent-forecast-research`. Each production run also logs a last-365-days holdout to MLflow (`finsent-forecast`).

Holdout on the last year (never trained on):

| | 1 day | 5 days | 20 days |
|---|---|---|---|
| Absolute AUC (v1 → v2) | 0.527 → 0.541 | 0.515 → 0.536 | 0.514 → 0.524 |
| Beat-index AUC | 0.548 | 0.543 | 0.551 |
| Daily rank IC | 0.10 | 0.09 | 0.10 |
| Top decile beat the index | 52 % | 47 % | 41 % |
| Bottom decile beat the index | 38 % | 35 % | 32 % |

**Reading the results:** ranking stocks against each other works consistently. Predicting the absolute direction of a single stock stays close to a coin flip, and the UI says so.

## Model basket (`#/model`, `finsent.alpha`)

The direction forecasts say which stocks rank well. `pipeline/finsent/alpha.py` asks whether that ranking could have been **traded**, and keeps the answer on screen with its evidence. Full write-up (in Turkish): [`docs/model_sepeti.md`](docs/model_sepeti.md).

**Rules of the test**

- A signal is known after the close of day t; the position is opened at the close of day **t+1**.
- Universe: the 200 most traded stocks as of each day (60-session median traded value).
- A one-day move beyond ±25 % is a corporate action (the history is unadjusted); its return is zeroed.
- A stock locked at its upper limit is not bought at that close, one locked at its lower limit is not sold.
- Walk-forward: each test year's model is fitted only on rows whose 20-session target was fully known before that year began. Then a long-only, equal-weight basket of the 20 best-scored stocks is rebuilt every 20 sessions with turnover costs, averaged over 20 start days.

**Result, 2017–2026** (cost per side 0.15 %; benchmark = the same 200 stocks in equal weights)

| | Basket | Universe | BIST 100 |
|---|---|---|---|
| Annual return (TRY) | 53.3 % | 36.2 % | 30.8 % |
| Annual return (USD) | 17.0 % | 3.9 % | −0.3 % |
| Worst drawdown | −51 % | −51 % | |

Excess over the universe: **+12.6 % a year** (t = 3.8, ahead in 10 of 10 years); +9.9 % with costs doubled.

**What tried to break it** (`scripts/edge_robust.py`): random baskets through the same simulator trail by 4.8 % a year (no upward bias); valuing the same trades with Yahoo's split- and dividend-adjusted prices changes nothing; basket sizes of 10–50 and rebalancing every 10–40 sessions all stay between +9 % and +14 %.

**Where it is weak:** among the 100 most traded stocks the excess is +3.5 % (t = 1.0, not distinguishable from luck); 2017–2019 is weak (+5.2 %, t = 1.0); the price history contains almost no delisted stocks; it is a stock portfolio and falls with the market. Most of the model's skill is in the *bottom* of the ranking: the lowest-scored fifth trailed the universe by 1.5 % per 20 sessions. A 5-day version of the same model does not survive costs.

**How much it depends on the model** (`scripts/edge_sensitivity.py`, nine variants written down before running): other seeds and a smaller model give +11.6 … +12.8 %; a much larger model +7.1 % (t = 1.8); percentiles only +9.1 %; a linear model +4.1 % (t = 1.1). So the size of the excess is somewhere between **+4 % and +13 %** depending on the model. What does not move is the bottom of the ranking: the lowest fifth trails by 1.2–1.7 % per 20 sessions in every variant, including the linear one.

**In production:** `finsent model-basket` (DAG task `model_basket`) scores the universe every evening, stores the rank history (`model_scores`) and the evidence (`research_results['model_basket']`). A paper portfolio can follow the basket (`finsent.basket_follow`): orders are placed at the close of the session after the signal day, never on the signal day itself. No real orders are sent anywhere.

**A finance foundation model on the same data** (`scripts/kronos_lab.py`): Kronos-small (24.7 M parameters, pre-trained on candlesticks, MIT) was run zero-shot under the same rules, 35,775 forecasts on 194 signal days from 2023. It cannot rank BIST stocks: the rank correlation with the next five sessions is −0.03 both after its weights were published (t −1.6, 61 days) and before (t −2.7), against +0.10 for the tree model on the same stock-days. Its forecasts lean against the last month's move (−0.35), and a basket of its 20 favourites lost 34 % a year to the same stocks held equally. The smallest model of the family, no fine-tuning; the production model was left as it is.

### Several one-parameter rules at once (`scripts/trend_ensemble_lab.py`)

The retail algo-trading recipe: a handful of one-parameter trend rules (price above EMA 20, n-day breakout, RSI above 50 …), each running an equal slice of the capital. Tested with the same timing and costs, and measured against *always holding the rule's own average exposure*, because a rule that sits in cash half of the time lowers the drawdown without any skill. Write-up (in Turkish): [`docs/kural_sepeti.md`](docs/kural_sepeti.md).

| 2011–2026, 0.15 % per side | Timing excess per year | Worst drawdown |
|---|---|---|
| BIST 100, four different rules | +0.7 % (t = 0.3) | −24 % (buy-and-hold −34 %, constant mix −20 %) |
| 100 most traded stocks, four different rules | +4.6 % (t = 2.2) | −19 % (buy-and-hold −59 %, constant mix −36 %) |
| Model basket with the BIST 100 rules as a market filter (2017–) | +5.9 % (t = 1.2) | −24 % (basket −51 %) |

- On the index there is no timing skill: 11 of 24 rule/parameter pairs beat their constant mix, median −0.5 %.
- On single stocks all 24 pairs do (median +3.9 %), but the edge is cost-sensitive (+1.8 %, t = 0.9, at 0.30 % per side) and much of the return comes from interest on idle cash.
- Combining rules adds no return; it removes the luck of picking a parameter.
- As a market filter on the model basket the rules halve the drawdown. That is risk reduction, not proven timing; the model page shows the filter's state as information and nothing applies it automatically.

## Custody data: who holds each stock (`#/takas`, `finsent.takas`)

*Takas* is the daily file of which broker or custodian holds how many lots of each stock. `pipeline/finsent/takas.py` reads it from the public WebSocket behind myfinans.net (no login), one command per connection:

```
takasanaliz,ASELS,20261127  ->  price, lots in custody and, per holder, lots and their 1-day / 1-week / 1-month / 3-month change
```

- **Polite by construction:** honest User-Agent, requests spaced out (`FINSENT_TAKAS_INTERVAL_S`, two connections at most), every reply stored in `data/market/takas.db` so nothing is requested twice, and a run stops after repeated failures.
- **History:** `finsent takas-backfill --start 2021-01-01 --end 2026-11-27 --freq M --top 300` fetches month-end snapshots of the 300 most traded stocks *as of each month* (newest first, resumable). The feed goes back to at least 2015.
- **Daily:** DAG task `takas` (`finsent takas-update`) fills the recent sessions that are missing. A session's file appears late in the evening; a day whose probe symbols come back empty is left for the next run.
- **Derived figures** (percent of the lots in custody): foreign-custody share, fund share, top-5 concentration, holders adding / cutting. When the lots in custody moved by more than 3 % (bonus or rights issue) the change-based figures are blanked, because everybody's lots rose at once.
- **UI:** the Takas page (largest changes in foreign share and concentration, net change per broker, one broker's positions) and a card on every stock page.

### Does custody data predict returns? (`scripts/takas_study.py`, `scripts/takas_overlay_lab.py`)

71 month-ends (2021-01 … 2026-11), the 300 most traded stocks as of each month, the return of the following 20 sessions measured from the close after the file is published. Twelve signals were fixed in advance; the full note is [docs/takas_sinyalleri.md](docs/takas_sinyalleri.md).

- **The signal everybody watches does nothing.** The monthly change in foreign-custody share has a rank correlation of 0.001 (t 0.1) with next month's return. No change-based signal reaches |t| 3.
- **Levels carry information.** The share held by funds (pension + investment funds) lines up with the next month's return in all six years (0.10, t 7.2) and survives controls for liquidity, volatility and momentum (t 3.0). The information is at the bottom: stocks that funds do not hold, or hold under 1 % of, lagged by 1.1–1.8 % a month.
- **It is not "buy what funds hold".** A basket of the 20 stocks with the highest fund share lost to the universe by 5.7 % a year and fell 82 %. Leaving the lowest fifth by fund share out of the model basket added 1.3 % a year (t 1.0): not significant, so the basket does not use it.
- **Two risk markers came out of it,** shown as information on the stock card and in the basket table. Stocks with over 30 % of their custody in investment funds had the best average return and the worst tail: a month ending more than 30 % down was about four times as frequent before the autumn 2026 sell-off (4.5 % against 1.2 %), and in the sell-off they trailed the average by 26 points. Stocks with over 5 % held by pension funds show the opposite (0.3 %, and 11 points ahead in the sell-off).
- **Limits:** fund share was singled out after seeing the twelve results on the same months and has not been confirmed on other data (the feed goes back to 2015; 2015–2020 would be the test). The sell-off is a single event.

Two cautions. The data reflects trades two days later (T+2) and includes transfers between accounts, so a change is not the same as buying. And these are licensed market figures republished by a third-party site: fine for personal research at this request rate, **not** something a product may redistribute without its own data licence. The takas store is therefore not part of the public data snapshot.

## Broker distribution: who bought and sold (`#/akd`, `finsent.akd`)

Custody shows where the shares sit two days later. The broker distribution ("aracı kurum dağılımı", AKD) is the trading itself: for every stock and session, how many lots each exchange member bought and sold, and for how much. `pipeline/finsent/akd.py` takes it from the feed the custody data comes from:

```
akdk,YKR,20261127/to/20261127    ->  one member's dealings that day, an item per instrument (lots and value bought and sold)
akdh,ASELS,20261127/to/20261127  ->  one stock's dealings that day, an item per member
```

- **A session is asked member by member**, about 90 spaced requests (55 to 60 once the members that never trade shares are known) instead of 630 per stock: the same table from a seventh of the connections. A range of days answers with its sum, so sessions are asked one at a time and the windows are added up locally.
- **The table checks itself.** Every lot bought was sold by someone, so in each stock the members' buy lots must equal their sell lots. For a stock that does not balance the stock's own distribution is asked: it names a member the list did not know, and where a member's reply miscounts a stock the stock's own table, which balances, replaces those rows. In the 65 sessions stored, the check found five members the list did not have and two stock-days that a member's reply had miscounted; every session balances, and one member's month asked as a single range matched the stored days in all 628 stocks.
- **Only finished sessions are asked.** For live data the source answers `needLicence`; that answer stops the run and nothing is asked another way. The other rules are the custody module's: honest User-Agent, spaced requests, two connections at most, nothing asked twice.
- **A month costs what a day costs.** Asked as a range, a member's reply is the range's sum, so `finsent akd-months` takes a finished calendar month as one sum per member (60 to 96 requests, under a minute) with the same check, into tables of its own. That is how the study below got 70 months of history without 15,000 requests a year. October 2026 taken this way equals the sum of its 21 stored sessions in all 31,215 rows.
- **It checks the price data, too.** The lots in the distribution are the exchange's volume, so they are an independent measure of the volume column that comes from Yahoo. Over 40,656 stock-days the two are equal to the lot on 99.15 %. On 130 stock-days the price data is wrong: the volume is zero (DUNYH on all 65 days, SASA on 25, USHOL on one) or short by exactly 2^30 lots (SASA on 27 days, six other stocks on one to four): 488 bn TL traded where the price data shows 56 bn. Not repaired yet; see the note.
- **What is shown:** for the last day, week, month and three months, per stock the largest net buyers and sellers (net lots and value, average buy or sell price, share of the lots that changed hands between members) and the leading buyer and seller of each session; market-wide the largest net buys and sells, the stocks whose buying or selling sat with one member, and each member's buys, sells and net; one page per member. Two assistant tools (`get_akd`, `get_broker_trades`).
- **What it does not say.** A member's trades are the sum of all its clients: they do not show who the buyer is or why. The return study below found that none of the usual "who is buying" readings predicts anything.
- **Coverage:** 65 sessions, 28 August to 27 November 2026: 628 stocks, 61 members and 1.54 million rows from 4,012 requests (about 40 minutes at the 0.5 s spacing). The daily DAG task `akd` (last in the chain, after `takas` and `funds`) adds each finished session.

```bash
finsent akd-update                                          # the recent finished sessions that are missing, then the serving tables
finsent akd-backfill --start 2026-08-28 --end 2026-11-26   # a range of sessions; resumable
finsent akd-months --start 2021-01 --end 2026-10            # each finished month as one sum per member (for the study); resumable
```

These are licensed market figures, as custody is: fine for personal research at this request rate, not something a product may redistribute without its own data licence, and not part of the public data snapshot. The full note is [docs/araci_kurum_dagilimi.md](docs/araci_kurum_dagilimi.md).

### Does the broker distribution predict returns? (`scripts/akd_study.py`, `scripts/akd_overlay_lab.py`)

70 months (2021-01 … 2026-10) of member-by-member dealings, the 300 most traded stocks as of each month end, the return of the following 20 sessions measured from the close after the month's last session. Twelve measures and the way to test them were committed before any result was seen, then a walk-forward test and a pilot on single sessions, also before they were run; the full note is [docs/akd_sinyalleri.md](docs/akd_sinyalleri.md).

- **"Who is buying" says nothing.** Buying concentrated in a few members, more net buyers than net sellers, the net of Bank of America, of the foreign-owned members or of the retail-app broker, the same members buying for a second month, large buyers having bought below the month's average: none reaches |t| 3 against the next 20 sessions, most are under 1.
- **What carries information is not who, but how the volume turned over.** The four measures of how much of the month's volume passed from one member to another (near-duplicates of each other; the buyers' side and the sellers' side give the same answer) line up with the next month's return in all six years (rank correlation 0.09, t 6.4), in both halves of the period and in each liquidity third.
- **The information is at the bottom.** Stocks with under 2 % of the month's volume changing members (11 % of the stock-months; they trade 2.2 times their custody lots a month and funds hold almost none of them) trailed the average by 1.9 % over the next 20 sessions (t −3.3). A basket of the 20 most churned stocks lost to the universe by 23 % a year, behind in all six years; the 20 least churned did not beat it (+3.8 %, t 0.6).
- **It cannot be called a new effect.** With liquidity, volatility and momentum held fixed the top-minus-bottom gap falls from 2.8 % to 1.8 % (t 2.4), with the fund share of the custody study added to 1.4 % (t 1.8): the two findings largely describe the same divide. Plain turnover says nothing (t −0.2). Leaving the lowest fifth out of the model basket changes it by +0.1 % a year (t 0.1), so the basket does not use it.
- **Following the members by their record** (walk-forward, 45 months): rank correlation 0.026, t 2.1, t 0.8 with controls. Not evidence.
- **Single sessions (65 of them): nothing.** As run, the pilot showed a strong opposite sign; that was the limit-down queues of the autumn 2026 sell-off (a locked stock's few trades are almost all between members, and the next day is down again). Without the stock-days that closed at a price limit, nothing is left.
- **In the app:** the table of the thirteen tests on the AKD page with the bands and the stocks that sit in the lowest band today, one sentence on a stock's card when the month window puts it there, and the same evidence in the assistant's `get_akd`. A warning mark, not a buy signal; picked after seeing the twelve results and not confirmed on other data.

## Crypto and US stocks (`finsent.world`, market selector, `#/tarama`)

The sidebar starts with a market: **BIST · Kripto · ABD**. Borsa İstanbul keeps every page. The other two get the pages that need prices only: a market page, the chart card, pairs, the strategy lab, paper portfolios and the scan. Full note with every table: [docs/piyasalar.md](docs/piyasalar.md); every source of the project: [docs/veri_kaynaklari.md](docs/veri_kaynaklari.md).

- **Data** (`pipeline/finsent/world.py`, local store `data/market/world.db`): crypto is every USDT pair of Binance spot from its public market-data API (no key), the delisted pairs included, since 2017; a bar carries the traded value, the number of trades and the value in which the buyer crossed the spread. US is the S&P 500's members from Wikipedia's list and their bars from Yahoo's chart endpoint since 2000 (split-adjusted prices, dividends, volume). An honest User-Agent, spaced requests, and a "slow down" answer stops the run.
- **What is left out of crypto:** stablecoins and fiat, pegged and leveraged tokens, and the tokens that track stocks and ETFs (118 since June 2026). A list of names goes stale, so the last two kinds are found from the data (`classify_crypto`).
- **Returns** (`world.returns`): US returns count the dividend; a spin-off whose price and distribution do not add up is left out. In crypto a bar after a break in trading starts a new series, which is how every token swap in the data shows (a real collapse trades every day).
- **In the app:** the same price table (`market_daily`, `source` = `crypto` / `us`, prices in USD); every market-wide BIST query sees BIST rows only (`FinSent\Markets`). Live price from Binance's public ticker (crypto) or Yahoo (US). A paper portfolio belongs to one market: virtual TL against BIST 100, virtual dollars against Bitcoin with fractions of a coin, or virtual dollars against the S&P 500. No order leaves the application.
- **Survivorship:** the US universe is today's members only, so US results are flattered; the pages say so.

### The same measures in three markets (`scripts/world_scan.py`)

Fourteen price-and-volume measures from the literature (plus three only crypto bars carry and one only the US data carries) against the return of the next 5 and 20 bars from the close *after* the signal day; long-only baskets after costs; the walk-forward ranking model behind the BIST model basket, fitted in each market on its own past; the four standard trend rules on each benchmark. Measures, expected signs, universes, costs and the threshold (|t| ≥ 3) were committed before the first run.

| | BIST (2012 – 2026) | US (2005 – 2026, today's members) | Crypto (Sep 2019 – 2026) |
|---|---|---|---|
| Volatility, rank correlation with the next 20 bars | −0.076 (t −7.3, 15/15 years) | +0.025 (t 1.9) | −0.155 (t −6.7, 8/8 years) |
| Nearness to the 252-bar high | +0.077 (t 5.8) | −0.023 (t −1.8) | +0.098 (t 4.3) |
| "Buy last week's losers" basket against the universe, a year | −12.6 % (t −6.5, ahead in 0/15 years) | +1.6 % (t 1.4) | −25.1 % (t −4.7, 1/8) |
| The model: rank correlation | +0.098 (t 7.2, 10/10 years) | +0.018 (t 1.4) | +0.162 (t 7.1, 6/6 years) |
| The model's worst fifth, per 20 bars against the mean | −1.4 % | −0.2 % | −2.9 % |
| The model's basket against the universe, a year | +8.2 % (t 2.1) | +7.1 % (t 2.4) | +37.4 % (t 3.3) |
| The basket itself, a year / worst fall | +47 % (TL) / −61 % | +26 % / −45 % | +11 % / −86 % |

- **Borsa İstanbul and crypto show the same pattern, crypto twice as strongly:** volatile, lottery-like assets far from their high fall behind. The model, fitted only on crypto's own past, ranks coins in the right direction every year. In both markets what it knows is the loser, not the winner.
- **It does not turn into "buy and win" in crypto.** The basket beats a universe that lost 19 % a year; it made 11 % a year itself and fell 86 % from its peak, while holding Bitcoin made 13 %. It beat Bitcoin clearly in one year (2021).
- **A follow-up added after the first results** (and marked so): the same basket behind the trend rules made 43 % a year in crypto, almost all of it in 2021; without that year the other five add up to +4 % against +30 % for holding Bitcoin. Not a finding.
- **Nothing in US large caps** that the data can support: the two measures that pass ("small did better") are what a universe of today's members produces.

```bash
finsent world-update                 # both markets: new bars, then the serving rows (the DAG's world_markets task)
finsent world-status
python scripts/world_scan.py --save  # rerun the scan and store it for the page
```

## Sharing with invited people (`paylasim.bat`, `FinSent\Auth`)

The app can be opened to a handful of chosen people without becoming a public site, without a domain and without a list kept at some provider. Full guide in Turkish: [docs/paylasim.md](docs/paylasim.md).

```
visitor ── the link (it carries the invite code) ──> sign-in page: name + e-mail ── "ask to be let in"
                                                        │  a six-digit code on their screen; they wait
owner ── mail: "Ayşe asks to be let in (code 040 760)" ── approve / refuse / block   (also in the app)
                                                        │
the waiting browser opens the app by itself; that device is in for two months
```

- **Sign-in by the owner's approval** (`FinSent\SignIn`, the default). The typed address is a name tag, not proof (only the owner is mailed), so what is approved is the waiting device, and the code on its screen is how the owner makes sure whose it is. The owner's own addresses are never approved into: they get a one-time sign-in link, and the session opens in the browser that opens it. Links in mails decide nothing when merely opened, work once, and point at the published address whatever Host a request named. Only hashes of tokens are stored. Mail goes through Resend's HTTPS API (free hosts close the SMTP ports; without a domain Resend still delivers to the account's own address, which is the only recipient). Without a key the requests wait in the app.
- **Or Cloudflare Access** (`FINSENT_SIGNIN=access`, with a domain of your own): the allow-list lives at Cloudflare, and the app verifies the token Access signs on every request (RS256 against the team's certificates, issuer, audience tag, expiry, an e-mail).
- **Two copies, one database.** `web` serves the working folder and is the owner's. `web-public` serves `.release`, a git worktree at the published commit, so work in progress never reaches the people the app is shared with. `paylasim yayinla` moves the worktree to the newest `main`; open pages offer a reload within minutes.
- **A stranger gets the sign-in page and nothing else**, page or data, and the start script tests that: before a tunnel starts and after every publish it asks the published copy for data without a sign-in and expects a refusal; any other answer stops sharing. A commit without the sign-in layer cannot be published. A request that changes something must come from the app's own pages.
- **Personal data.** Paper portfolios, strategies, alarms and chart drawings carry an `owner` ('' for the app's owner, the e-mail for a guest). Guests see only their own. The daily followers act on everyone's linked portfolios.
- **Cost.** Paid model calls are counted per person and day; a guest has an allowance (`FINSENT_GUEST_LLM_PER_DAY`, 30) under a ceiling for all guests (200).
- **Feedback.** A button on every page; the owner reads, marks and answers in the same place. The Sistem page shows who waits, who is in and on how many devices, and what they use.

| Command | What it does |
|---|---|
| `paylasim.bat baslat` | Starts the app if needed, prepares `.release`, starts the published copy, checks it is closed, opens a tunnel and prints the link to hand out |
| `paylasim.bat yayinla [ref]` | Publishes the newest `main` (or another commit) |
| `paylasim.bat durdur` | Stops sharing; the home copy keeps running |
| `paylasim.bat durum` | What runs, the link, who waits, the published version, unpublished commits on `main` |

Without `CLOUDFLARE_TUNNEL_TOKEN` the tunnel is a Cloudflare Quick Tunnel: no account, no domain, but a temporary address that changes on every start (Cloudflare offers it for trying things out). With the token it is a tunnel on your own domain.

**The always-on copy (Render + TiDB Cloud), chosen on 2026-12-01.** On this machine the site is unreachable while the machine is off or asleep, and Hugging Face no longer offers Docker Spaces on free accounts. So: `render.yaml` describes one free web service built from `deploy/render/Dockerfile` (code baked in, redeployed on every push to `main`); its data lives in TiDB Cloud's free tier, a MySQL-compatible database that takes `backend/sql/schema.sql` unchanged. The pipeline stays on this machine and `finsent cloud-push` sends what changed after each daily run: tables are cut into parts (a month of a date column, a value, the first characters of a key), a part whose fingerprint changed is replaced in one transaction, nothing personal is read or sent. `finsent cloud-init` creates the tables, `finsent cloud-status` says what would go. Limits: the free service sleeps after 15 minutes without visitors and has a tenth of a core; the two copies keep separate personal data; portfolios linked to a strategy are not followed there. Setup steps are in the guide.

Limits, stated plainly: access control keeps the site private; it does not license the data for redistribution (prices, custody and broker data come from licensed sources). The home copy asks for no sign-in and Docker may publish its port to the local network.

`python backend/tests/e2e/share_selftest.py` starts a throwaway shared copy next to the stack, once for each way of signing in, and checks 142 things end to end (a stranger gets the sign-in page and nothing else, asking lets nobody in, the mailed link, one browser per approval, the owner's link, refusal, blocking, guessing the code; bad tokens refused, guests apart from each other and from the owner, feedback, cross-site writes, the allowance). It reaches no outside service and removes its rows.

## Funds: what each fund holds (`#/fonlar`, `finsent.funds`)

The custody file shows "investment funds" as one line per stock. The Funds pages open that line up: which fund holds what, how big the position is against the stock's trading and custody, what funds bought and sold between two reports, and how the fund has done.

- **Holdings** come from the *Portföy Dağılım Raporu* every fund files on KAP in the first days of the month: a PDF whose layout depends on the company's accounting software. Six layouts are read (`pipeline/finsent/fund_reports.py`), told apart by the label style of the report's first block, not by its title. Each report gives the fund's net asset value, unit price, monthly / year-to-date / one-year change, cash in and out, and its share positions (BIST and foreign). The PDFs and their extracted text are kept in `data/market/funds.db`, so `finsent funds-reparse` re-reads them without downloading (it rewrites the store in one step: nothing an earlier parser took from a file the current one rejects is left behind).
- **Three readings of a file**, tried in order: its plain text; a finer reading where lines printed in 2–5 pt type run into each other or the table is ruled (cells are then read from the rulings); and OCR for the files that are pictures of pages (`pipeline/finsent/fund_ocr.py`, RapidOCR, optional: `pip install finsent[ocr]`, batch step `finsent funds-ocr`).
- **A report must agree with itself or it counts as unread.** The share lines must add up to the group total the report prints, every line's lots times its unit value must give its amount, and a report read from pictures must hold only known tickers and match its totals to the kuruş. These checks found silent errors in reports that had passed before (lost lines, a lot count ten times too small where a digit spilled into the next cell).
- **Which day a report is of.** Monthly reports are of the month's last day. Hedge funds file weekly; the week ending on the month's last Friday closes the month. A weekly file that prints no dates (a month name only, or a week number) can carry the closes of the week's Friday, of the month's end, or now and then of another day, and neither the title nor KAP's listing says which: the report's own unit prices decide, compared with the market's closes (`funds.settle_day`).
- **Bonus issues and splits.** A report prints the price of its day, the market data is adjusted for every capital action since. Where the two differ by a multiple, the lots of that report are restated before they are compared with a later one (`fund_holdings.adj`); otherwise every fund would seem to have bought the stock. Twelve stocks had one between the end of August and the end of November 2026 (KORDS 19 for 1, HRKET 14, MEGMT 9.6, AKFYE 6, ONRYT 4 …); the funds' own lots show the same multiples.
- **Management companies** are one key per company for all 2,139 funds (62 companies; 2,135 of them are in the returns table): the fund's name decides the company, the founder line of the reports gives its legal name in one spelling.
- **Returns** (1 month … 5 years), fund type and risk value come from the public TEFAS returns page, one request for all 2,135 funds. TEFAS closes its `/api/` to robots in `robots.txt`, so that path is not used and there is no daily price history: the price path is built from the reports.
- **Look-through figures** per position: the position as a multiple of the stock's typical daily traded value, and as a share of the stock's lots in custody. Per fund: concentration, how much of it sits in positions above one day's trade, and how much in stocks whose custody is crowded with investment funds (the band the custody study flags).
- **Pages:** the market-wide view (most-held stocks, what funds added and cut between their last two reports, the single positions largest against custody and against trading, money in and out, management companies), a searchable and sortable fund table, one page per fund (with its price path and report history) and per management company, a card on every stock page, and a **basket look-through**: pick funds, see the combined stock exposure, how much the funds overlap, liquidity and concentration.
- **Assistant:** on these pages the Grok panel knows the fund, company or basket on screen and has six fund tools (`get_fund`, `search_funds`, `get_fund_holders`, `get_fund_company`, `analyze_fund_basket`, `funds_overview`).
- **Coverage is partial and says so.** KAP lists the reports of 1,239 funds for August 2026, 1,076 for September and 1,144 for October. August and September were fetched for the fund types that can hold shares (609 and 547 files), October for every type (1,112 files, about 7 s each at KAP's pace); 587, 541 and 1,102 reports are read, 2,230 in all (2,095 from plain text, 48 from the finer reading, 87 by OCR). The October reports cover 5,434.8 bn TL of fund size, 152.8 bn TL of it in BIST shares held by 542 funds. 44 files stay unread, each with its reason in the store: pictures whose figures do not agree with each other, prints with a lost line, six files that are not portfolio reports. Every fund carries the reason when it has no portfolio (`funds.report_status`): the file could not be read, the fund filed a note instead of a report (funds sold only to qualified investors are exempt from publishing one, and say so in the disclosure), it filed without a file, or nothing was filed on KAP for the month (most hedge funds). They appear with returns only.
- **A fund that stops reporting does not pass for current.** Once a month's filing window is over, only funds with that month's report count in the market-wide views. An older last report stays on the fund's own page, dated and marked, on its company's page when the company has nothing newer, and on the stock pages under "funds that stopped reporting". Forty-nine funds of twelve companies are loaded this way; the largest group last reported at the end of August and on 4 September 2026 (603.8 bn TL of fund size then, 340.0 bn TL of it in BIST shares).
- **Money in and out is unknown, not zero, where a company never fills it in.** In October 2026, 17 of the 60 companies print 0,00 on both flow lines for every fund they run (443 of 1,102 reports, some of the largest equity funds among them); those are shown as "–".
- **Custody at the report date.** The custody store keeps month ends for the 300 most traded stocks only; `finsent funds-custody` fetches the snapshot of every other stock the funds hold at the report's day, so a fund's share of a small stock's custody is not blank where it matters most.
- **Daily:** DAG task `funds` (after `takas`) refreshes the returns table, fetches the reports filed since the last run (every fund type), reads the picture files, fetches the custody snapshots they need, and rebuilds the serving tables as an exact copy of the local store.

```bash
finsent funds-reports --period 2026-10 --all   # resumable, about 7 s a report at KAP's pace
finsent funds-ocr && finsent funds-reparse --unread   # the files that are pictures of pages
finsent funds-recheck                          # disclosures that gave no report: another attachment, the filer's note
finsent funds-custody                          # custody of the held stocks at the report date
finsent funds-tefas && finsent funds-load
```

The full note, including how the reading is checked, what each risk figure means and what is missing, is [docs/fonlar.md](docs/fonlar.md).

## Catching up after downtime

The schedule only runs while the stack is up. Days it missed used to stay missing. Now every scheduled run starts with `catch_up`: it compares the trading calendar with the stock bars in the serving DB and loads the whole gap as one window (two-week pieces for long gaps) the way the history itself was built: KAP list data only, one request per day, scored in bulk by the LLM. A three-week gap takes about ten minutes. By hand: `finsent catch-up [--end YYYY-MM-DD]`.

### Live KAP feed

`airflow/dags/finsent_live.py` runs every 15 minutes on weekdays from 09:00 to 18:45: one KAP list request for today, dedup, LLM sentiment for what is new, load into the serving DB (`jobs.live_kap`). News appears in the app during the session instead of after the close. The DAG is created **paused** because it calls the LLM during the day: switch it on in the Airflow UI (or `airflow dags unpause finsent_live`). Left off, nothing is lost: the evening DAG stays the complete daily run and picks up the same disclosures.

## Strategy lab (`#/strateji`)

Describe a trading idea in plain Turkish ("RSI 30'un altına inince al, 70 üstünde sat, %8 zarar kes"). Grok turns it into JavaScript for FinSent's strategy API, the code appears in an editor you can change, and the strategy is backtested on the historical daily data with virtual money.

- **Where it runs:** in the browser, inside a Web Worker without network access (`backend/public/assets/strategy/`). Strategy code never runs on the server.
- **Grok:** `POST /api/strategy/generate` writes or edits the code from the conversation (structured output, `XAI_STRATEGY_MODEL`, default `XAI_MODEL`), `/fix` repairs code that failed, `/review` comments on the results. Without `XAI_API_KEY`, a rule-based Turkish parser picks the closest of 9 built-in templates and fills in the numbers, and the review is rule-based.
- **Simulation:** signals at the close, fills at the next open, commission and slippage per side, whole lots, stop-loss / take-profit / trailing stops, long-only. Bonus issues and splits are back-adjusted: BIST's daily limit is ±10%, so a larger overnight gap is treated as a corporate action. KAP sentiment is available per bar without look-ahead.
- **Settings:** stocks (or "most liquid N as of the start date", which avoids survivorship bias), period, capital, costs, TL/USD, benchmark (BIST 100, gram gold, USD) and sliders built from the strategy's `params`.
- **Results:** CAGR, Sharpe, Sortino, max drawdown and its length, win rate, profit factor and exposure, each versus buy-and-hold and the benchmark. Also equity and drawdown curves, trades on the price chart, today's signals, the trade list with CSV export, a monthly heatmap, a parameter sweep heatmap with an overfitting check, an in-sample/out-of-sample test, and saved strategies (`strategies` table, `#/stratejiler`).
- **Virtual portfolio (`#/portfoy`):** trade with virtual TL at the latest price and track P&L against BIST 100. You can link a saved strategy to a portfolio. Its signals then appear on the page, and every evening the DAG task `paper_follow` applies them automatically.
- **Server-side runs:** the daily task never executes strategy code in Airflow. It writes a job file for the `strategy-runner` service, which runs the code in an empty `vm` context inside a container with no network, no secrets, no capabilities and a read-only filesystem. Run it by hand with `finsent paper-follow`.
- **Tests:** `node --test 'backend/tests/js/*.test.js'`, `php backend/tests/php/run.php` and `pytest pipeline/tests/test_paper_follow.py`.

## Grok agent (right-hand panel)

Click **Asistan** (or press Ctrl+K) to open a chat with a Grok agent. The agent knows what you are looking at: the page, stock, candle size and currency.

How it works:

- **Server-side loop:** `backend/src/Controllers/AgentController.php` runs the loop on the xAI Responses API, at most 8 steps.
- **Streaming:** `POST /api/agent` streams NDJSON, and the panel shows each tool call live.
- **Tool calls:** Grok can call several tools in parallel. It can also use its own `web_search` and `x_search`.

| Tool | What it does |
|---|---|
| `get_price_history` | OHLCV for any interval (15m … monthly) and TL/USD, with a summary |
| `get_technical_indicators` | RSI with its recent path, MACD, SMA 50/200, Bollinger bands, returns, 52-week range, volume vs. average |
| `find_support_resistance` | Swing-point levels clustered within 1.5 %, with touch counts |
| `get_patterns` / `get_kap_disclosures` / `get_social_sentiment` / `get_forecast` | Stored signals, KAP news with reactions, X sentiment, model forecast with its reliability |
| `news_impact_study` | Historical average reaction to KAP news, by sentiment and event type, optionally per stock |
| `compare_stocks` | Correlation, beta, relative performance and spread z-score |
| `screen_stocks` | Filters on RSI, the 200-day average, daily change, volume, a pattern or the forecast rank |
| `backtest_strategy` | SMA cross, RSI mean reversion or breakout on one stock vs. buy-and-hold, with costs |
| `market_overview` | Index, breadth, movers and the AI brief |
| `chart_actions` | Draws on your chart: support/resistance/target lines, date markers, interval/range/currency changes. Opens the stock first if needed. |
| `create_alert` / `list_alerts` / `delete_alert` | "THYAO 310'u geçerse haber ver" |

Extras:

- **Chart screenshot:** the 📷 button attaches a screenshot of the chart to your next message, and Grok reads it visually (vision input).
- **Alerts:** these are price, RSI or daily-change thresholds (table `alerts`). The bell in the top bar lists them. While the dashboard is open, it checks them every minute against Yahoo's delayed quote, then shows a toast and a browser notification when one fires.
- **Model:** set with `XAI_AGENT_MODEL` (default `XAI_MODEL`, `grok-4.7`). Typical answers take 10–20 s.

## Gold, FX and the index

`python -m finsent.instruments` (DAG task `refresh_instruments`) loads the full Yahoo daily history of these instruments into `market_daily` with `source = 'instrument'`:

| Symbol | Instrument |
|---|---|
| `XAUUSD` | Ounce gold (GC=F), from 2000 |
| `XAGUSD` | Ounce silver |
| `USDTRY`, `EURTRY` | FX rates |
| `XU100` | BIST 100 index |
| `ALTIN`, `GUMUS` | Gram gold / silver in TL, derived as ounce × USD/TRY ÷ 31.1035 |

How they behave in the app:

- **Charts:** every chart feature works on them. Gold trades round the clock, so its 4-hour candles are true 4-hour blocks.
- **Intraday:** gram gold's intraday price and quote are derived from the ounce and USD/TRY on matching timestamps.
- **Currency:** ounce prices default to USD.
- **Excluded from equity-only views:** screens, breadth and movers.
- **Gold analysis card:** on the gold pages (`/api/gold-analysis`). It shows returns over 1 month to 10 years for gram gold, ounce, USD, EUR, BIST 100, BIST in gold and BIST in USD. It also shows BIST 100 priced in grams of gold over time, the gold/silver ratio, and 1-year correlations and volatility.
- **Market tiles:** the market page shows tiles with 3-month sparklines.

### Gold forecast (`finsent.gold_forecast`)

A separate model for ounce gold (`XAUUSD`) and gram gold (`ALTIN`). It uses gold's own price action plus macro drivers from Yahoo: DXY, US 10-year yield, VIX, oil, S&P 500, copper, the gold/silver ratio and USD/TRY.

What the walk-forward study (each year 2012–2026 tested on a model trained only on earlier data) found:

| Question | Result |
|---|---|
| Can the *direction* be predicted (1/5/20 days)? | **No.** Logistic regression, gradient boosting and their average all score AUC 0.48–0.53, and accuracy is below "always up". |
| Does a timing rule beat buy-and-hold (P(up) > 0.5, price > 50/200-day average, 3/12-month momentum, DXY < 200-day average)? | **No.** Some cut drawdowns, but all lost more return than they saved. |
| Can the *range* be predicted? | **Yes.** The 90% bands covered 88–90% of outcomes and the 68% bands 65–70%. |

So production forecasts **price ranges**, not arrows:

- A log-volatility regression (5/20/60-day realised volatility + VIX) predicts the next month's volatility.
- Empirical quantiles of volatility-scaled returns from the last 10 years turn that into p05/p16/p50/p84/p95 prices for 1, 5 and 20 days. These quantiles carry gram gold's drift and its fat tails.

The `forecasts` row (payload `gold-v1`) also carries:

- the expected volatility and its 5-year percentile;
- a macro driver table;
- the trend-rule backtests;
- the direction study.

The gold page shows it as the "Sırada ne olabilir?" card. Its "1 aylık aralığı grafikte göster" button draws the bands on the chart. The agent's `get_forecast` tool returns the same data and is told not to make gold direction calls.

The DAG task `gold_forecast` runs after `refresh_instruments`: it refits daily and re-runs the walk-forward study weekly (results go to `data/models/gold_study.json` and the MLflow experiment `finsent-gold-forecast`). To run it by hand, use `python -m finsent.gold_forecast --research`; the research scratch script is `scripts/gold_lab.py`.

## Chart drawing tools

The toolbar above the price chart provides these tools:

- **Seç:** click a drawing, then press Delete to remove it.
- **Trend:** two clicks; the line is extended to the right.
- **Yatay çizgi:** one click.
- **Kanal:** two clicks for the base line, a third click for the parallel side. The channel is shaded and its midline is shown.
- **Fibonacci:** levels at 0 / 23.6 / 38.2 / 50 / 61.8 / 78.6 / 100 %.
- **Dikdörtgen**
- **Temizle**

Esc cancels a drawing, and holding Shift keeps the tool armed for several drawings.

How drawings are stored and shown:

- **Anchors:** each point is stored as a time and a price. Drawings therefore stay put when you zoom or switch between 15-minute and monthly candles.
- **Currency:** drawings are kept per currency.
- **Storage:** they are saved per symbol (`drawings` table, `GET/POST /api/drawings/{symbol}`).

**The agent sees them.** Every question carries a numeric summary of the visible drawings in its context:

- a trend line's value today, its slope, and the price's distance to it;
- a channel's upper and lower band today, its width, and where the price sits inside it;
- Fibonacci level prices;
- box bounds.

The agent can also fetch them with `get_user_drawings` and draw trend lines, channels and Fibonacci levels itself (`chart_actions`). The 📷 screenshot includes the drawings.

## Pair analysis (e.g. PGSUS vs THYAO)

The dashboard page **Çift** (`#/cift/PGSUS/THYAO`, API `GET /api/pair/{a}/{b}`) shows any two stocks with:

- rebased prices;
- rolling 60-day correlation;
- the z-score of the log-price spread.

For PGSUS/THYAO it also shows the stored study, produced by `scripts/pairs_analysis.py` and `scripts/pairs_backtest.py`:

- **Correlation:** 0.74 daily, 0.73 hourly, 0.72 at 15 minutes.
- **No lead-lag at daily or hourly bars.** Granger test p ≥ 0.18 at both.
- **No cointegration.** A daily market-neutral pairs trade made +2.4 %/yr out-of-sample. A long-only "switch to the cheaper one" strategy made less than simply holding THYAO.
- **5-minute "PGSUS catches up with THYAO":** a real but small gross edge, +0.17 % per trade versus +0.01 % for random entries, with 98 % of parameter sets positive out-of-sample. Break-even is about 8 bp per side, so it loses money at normal brokerage costs. Only 5 weeks of 5-minute history exist.

`finsent.intraday` (DAG task `collect_intraday`) now stores 1/5/15-minute bars every day in `data/market/intraday.db`. Re-run the backtest after a few months to get a meaningful sample.

## Data quality and dedup

`pipeline/finsent/quality.py` produces a report for every run. It is stored in S3 under `quality/` and in MySQL in `dq_reports`, and the dashboard shows it. `error` checks fail the Airflow task before anything is written to the raw zone:

- **Missing market days:** an expected BIST trading day (weekday, not in the holiday calendar) with fewer than `FINSENT_DQ_MIN_SYMBOLS` symbols.
- **Missing symbol observations:** for each symbol active in the window, trading days with no row. The task fails when the ratio exceeds `FINSENT_DQ_MAX_MISSING_RATIO` (5%).
- Null or non-positive closes and duplicate keys (errors). OHLC consistency and daily moves above 25% (warnings). On real data these warnings flag things like the −86% SILVR print on 2025-09-26.
- For disclosures: missing fields, records published outside the window, empty text and unknown symbols.

Dedup works at two levels:

- **Market rows:** keyed by (symbol, trade_date). Each day is a single overwritten S3 object, so reruns are idempotent.
- **Disclosures:** checked by `disclosure_id` and by a SHA-256 hash of the normalized content, which catches re-publications under a new index. The index of seen records persists in `state/kap_dedup_index.json`. MySQL enforces `UNIQUE(content_hash)`, and the Delta tables use MERGE.

Retries: every task gets 3 retries with exponential backoff (up to 30 minutes), the Anthropic SDK retries on its own, and the KAP client backs off on 429 and 5xx responses.

## Lakehouse (Databricks / PySpark)

| Table | Contents |
|---|---|
| `bronze_market`, `bronze_disclosures`, `bronze_sentiment` | Raw zone as Delta, plus `_ingested_at` and `_source_file` |
| `silver_market` | Returns, abnormal returns versus BIST100, event-window targets `event_car_{1,3,5}d`, `pre_car_5d` |
| `silver_disclosures` | Disclosure + preferred score (LLM over lexicon) + `event_date`, the first trading day the market could react; after 18:00 that is the next day |
| `gold_sentiment_features` | Per (symbol, day): counts, mean/min/max/confidence-weighted sentiment, trailing 30-day sentiment, event-type counts, technical context from the day before the event (avoids leaking into the target), targets |
| `gold_event_study` | One row per disclosure with sentiment and its CARs |

`evaluate.py` logs three nested MLflow runs:

1. `classifier_benchmark_*`: accuracy, macro-F1, per-class precision and recall, a confusion matrix and the misclassified rows. It scores the lexicon, and Claude when a key is set, on a hand-labelled set of 80 Turkish disclosure sentences (`resources/labeled_headlines_tr.jsonl`).
2. `event_study`: mean CAR for each label and horizon, positive-minus-negative spread, Welch t-statistic, sign hit rate and Spearman IC.
3. `reaction_model`: logistic regression predicting `event_car_3d > 0`, with a chronological 70/30 split. It logs AUC, accuracy, coefficients and the model.

On Databricks:

```bash
cd databricks
databricks bundle deploy -t dev --var instance_profile_arn=arn:aws:iam::...:instance-profile/finsent
databricks bundle run finsent_lakehouse -t dev
```

To have Airflow trigger it, set `FINSENT_SPARK_TARGET=databricks` and `FINSENT_DATABRICKS_JOB_ID`, and add a `databricks_default` connection.

## Using without Airflow

```bash
python -m venv .venv && .venv/Scripts/pip install -e "pipeline[test]"
.venv/Scripts/python -m pytest pipeline                       # unit + moto-S3 tests
.venv/Scripts/python -m finsent.cli analyze "Şirketimiz 50 milyon USD tutarında ihale kazanmıştır."
.venv/Scripts/python -m finsent.cli patterns --symbol ASELS --start 2025-09-01 --end 2025-11-21
```

## API

| Method & path | Description |
|---|---|
| `GET /api/health` | DB status and active LLM |
| `GET /api/me` | Who the page is talking to (a shared copy: the signed-in address), owner or guest, today's model calls and the allowance, the version being served |
| `GET /api/users` | Owner: everyone who signed in to the shared copy, first and last visit, what they use |
| `GET /api/feedback`, `POST /api/feedback`, `POST /api/feedback/{id}`, `POST /api/feedback/seen` | Feedback: write (anyone), read (the owner: all; a guest: their own), mark or answer (owner), mark answers as read |
| `POST /api/giris/iste`, `GET /api/giris/durum`, `POST /api/giris/cik` | Sign-in by approval: ask to be let in (needs the invite code), what a waiting browser polls, sign out |
| `GET /api/access`, `POST /api/access/requests/{id}`, `POST /api/access/people`, `POST /api/access/invite`, `POST /api/access/owner-link` | Owner: who waits and who is in, answer a request, take access back, a new invite code, a one-time sign-in link for the owner |
| `GET /api/overview` | KPIs, label distribution, recent directional disclosures |
| `GET /api/symbols?q=&market=bist\|crypto\|us` | Symbols of a market with last close (BIST: with disclosure sentiment) |
| `GET /api/markets` | The three markets: benchmark, currency, newest day, number of symbols |
| `GET /api/world/{market}` | A crypto / US market on its newest day: benchmark series, breadth, movers, a row per asset with its returns |
| `GET /api/world-scan` | The same measures in three markets (`scripts/world_scan.py --save`) |
| `GET /api/quote/{symbol}` | Delayed intraday quote from Yahoo Finance |
| `GET /api/forecast/{symbol}` | Direction forecast: probabilities, analog paths and model reliability |
| `GET /api/market-summary` | BIST 100 series, breadth and movers on the latest day |
| `GET /api/social` / `GET /api/social/{symbol}` | Latest X sentiment per stock / history for one stock |
| `POST /api/social/{symbol}?days=3&web=0&force=0` | Run a Grok X search now (cached per day) |
| `GET /api/brief` | Latest daily market brief |
| `GET /api/market/{symbol}?range=…&interval=15m\|1h\|4h\|1d\|1w\|1mo&currency=TRY\|USD` | Candles (daily history since 1996; intraday from Yahoo: ~3 years hourly, ~60 days 15-minute), KAP markers, headline stats |
| `GET /api/pair/{a}/{b}?range=1y\|3y\|5y\|all` | Two-stock comparison and stored pair research |
| `GET /api/disclosures?symbol&label&event_type&from&to&q&limit&offset` | Disclosures with sentiment and CARs |
| `GET /api/disclosures/{id}` | One disclosure with all provider scores |
| `GET /api/sentiment/{symbol}/daily` | Daily sentiment aggregate |
| `GET /api/patterns?symbol&date&from&to&direction&pattern&min_strength` | Detected patterns |
| `GET /api/event-study` | Mean CAR by label and by event type |
| `GET /api/pipeline` | Pipeline runs, DQ reports and the latest MLflow evaluation |
| `POST /api/analyze` `{text, symbol?}` | Real-time sentiment |
| `POST /api/insights/{symbol}` | LLM (or rule-based) interpretation of patterns and disclosures |
| `GET /api/strategy/data?symbols=A,B&from&to&currency&benchmark` | Columnar daily bars (+ warm-up), benchmark and daily KAP sentiment for the strategy lab |
| `GET /api/strategy/universe?n=20&as_of=YYYY-MM-DD` | Most liquid stocks as of a date |
| `POST /api/strategy/generate` / `fix` / `review` | Grok strategy coder, fixer and results review |
| `GET/POST /api/strategies`, `GET /api/strategies/{id}`, `POST /api/strategies/{id}/delete` | Saved strategies |
| `GET /api/model-basket` | Model basket: evidence, the basket in force, lowest-ranked stocks, paper portfolios following it |
| `GET /api/model-score/{symbol}` | A stock's rank in the model universe today and over the last year |
| `GET /api/takas` | Custody overview: largest changes in foreign share and concentration, net change per broker |
| `GET /api/takas/{symbol}` | Holders of one stock with their changes, foreign-share history, and where its fund share sits in the study (`fund_lines`) |
| `GET /api/takas/broker/{code}` | One broker's positions and what it added / cut over the month |
| `GET /api/takas-study` | Do custody changes predict returns? (`scripts/takas_study.py --save`), with the fund-share follow-up under `overlay` (`scripts/takas_overlay_lab.py --save`) |
| `GET /api/akd?w=5` | Broker distribution, market-wide, over the last 1 / 5 / 21 / 63 sessions: largest net buys and sells, stocks whose buying or selling sat with one member, each member's buys, sells and net |
| `GET /api/akd/{symbol}?w=` | One stock: what traded, how much of it changed members, net buyers and sellers, session by session; with the month window, its band in the study (`band`) |
| `GET /api/akd/broker/{code}?w=` | What one member bought and sold |
| `GET /api/akd-study` | Does the broker distribution predict returns? (`scripts/akd_study.py --save`), with the follow-up under `overlay` (`scripts/akd_overlay_lab.py --save`) and the stocks in its lowest band today (`lowest_band_now`) |
| `GET /api/funds` | Funds overview: most-held stocks, largest positions against custody and trading, flows, changes, companies |
| `GET /api/funds/list?q=&type=&held=1&sort=&dir=` | The fund table (search, filter, sort) |
| `GET /api/funds/{code}` | One fund: returns against its type, holdings with changes, risk figures, asset mix |
| `GET /api/funds/stock/{symbol}` | The funds that hold a stock |
| `GET /api/funds/founder/{key}` | A management company's funds and what they hold together |
| `POST /api/funds/basket` `{items: [{code, weight}]}` | Look through a basket of funds: exposure, overlap, concentration, liquidity |
| `POST /api/paper` `{name, initial_cash, market}` | A paper portfolio of one market: `bist` (virtual TL), `crypto` or `us` (virtual USD) |
| `POST /api/paper/{id}/link` `{strategy_id}` or `{model_basket: true}` | What a paper portfolio follows |

## Layout

```
finsent/
├── backend/            PHP 8.3 app (public/index.php, src/, sql/schema.sql, Dockerfile)
├── pipeline/           Python package `finsent` (+ tests/)
├── airflow/            Airflow image + DAGs (finsent_ingest, finsent_lakehouse)
├── databricks/         PySpark/Delta/MLflow jobs + Databricks Asset Bundle
├── scripts/            sample-data generator
├── data/samples/       generated sample disclosures
└── docker-compose.yml
```

Nothing in this project is investment advice.
