-- FinSent serving schema (MySQL 8). Loaded automatically by the mysql container on first start.
SET NAMES utf8mb4;

CREATE DATABASE IF NOT EXISTS finsent CHARACTER SET utf8mb4 COLLATE utf8mb4_turkish_ci;
CREATE DATABASE IF NOT EXISTS airflow CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
GRANT ALL PRIVILEGES ON finsent.* TO 'finsent'@'%';
GRANT ALL PRIVILEGES ON airflow.* TO 'finsent'@'%';
FLUSH PRIVILEGES;

USE finsent;

CREATE TABLE IF NOT EXISTS companies (
    symbol        VARCHAR(12)  NOT NULL PRIMARY KEY,
    title         VARCHAR(255) NULL,
    updated_at    TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS market_daily (
    symbol            VARCHAR(12) NOT NULL,
    trade_date        DATE        NOT NULL,
    open              DECIMAL(28,12) NULL,      -- twelve decimals: a coin can cost a millionth of a dollar
    high              DECIMAL(28,12) NULL,
    low               DECIMAL(28,12) NULL,
    close             DECIMAL(28,12) NOT NULL,
    volume_try        DOUBLE NULL,              -- traded value; in USD for source = 'crypto' / 'us'
    market_cap_try    DOUBLE NULL,
    bist100           DECIMAL(18,4) NULL,
    usd_try           DECIMAL(12,4) NULL,
    pct_change        DOUBLE NULL,
    rsi_14            DOUBLE NULL,
    macd              DOUBLE NULL,
    macd_signal       DOUBLE NULL,
    macd_hist         DOUBLE NULL,
    sma_50            DOUBLE NULL,
    sma_200           DOUBLE NULL,
    bb_lower          DOUBLE NULL,
    bb_mid            DOUBLE NULL,
    bb_upper          DOUBLE NULL,
    open_is_estimated TINYINT(1) NOT NULL DEFAULT 0,
    source            VARCHAR(16) NOT NULL,
    PRIMARY KEY (symbol, trade_date),
    KEY idx_market_date (trade_date),
    KEY idx_market_source_date (source, trade_date)     -- a market's newest day and its rows of a day, without reading the others
) ENGINE=InnoDB;

-- The latest known price of every symbol, between two daily closes: one row a symbol, written over
-- every few minutes by `finsent live-prices` on the always-on host (pipeline/finsent/live.py) and
-- read by GET /api/live. Delayed quotes, never a finished bar: market_daily stays finished days only.
-- A database's own: never sent by cloud-push (cloud.SKIP) and not in a data snapshot.
CREATE TABLE IF NOT EXISTS market_live (
    symbol     VARCHAR(12)    NOT NULL PRIMARY KEY,
    market     VARCHAR(16)    NOT NULL,         -- bist | us | crypto | instrument
    price      DECIMAL(28,12) NOT NULL,
    prev_close DECIMAL(28,12) NULL,             -- the previous session's close; crypto: the price 24 hours before
    change_pct DOUBLE         NULL,             -- in percent against prev_close (1.25 = +1.25 %)
    day_high   DECIMAL(28,12) NULL,             -- stocks, instruments: of the day's 5-minute closes; crypto: of the last 24 hours
    day_low    DECIMAL(28,12) NULL,
    volume     DOUBLE         NULL,             -- crypto: traded value of the last 24 hours in USDT; NULL where the source gives none
    bar_time   DATETIME       NOT NULL,         -- when the price is from, Istanbul time
    fetched_at DATETIME       NOT NULL,         -- when it was fetched, Istanbul time
    KEY idx_live_market (market)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS disclosures (
    disclosure_id     VARCHAR(40)  NOT NULL PRIMARY KEY,
    disclosure_index  BIGINT       NOT NULL,
    symbol            VARCHAR(12)  NOT NULL,
    company_title     VARCHAR(255) NULL,
    published_at      DATETIME     NOT NULL,
    disclosure_class  VARCHAR(16)  NULL,
    subject           VARCHAR(255) NOT NULL,
    summary           TEXT         NULL,
    body              MEDIUMTEXT   NULL,
    url               VARCHAR(255) NULL,
    source            VARCHAR(16)  NOT NULL,
    content_hash      CHAR(64)     NOT NULL,
    UNIQUE KEY uq_content_hash (content_hash),
    KEY idx_disc_symbol_time (symbol, published_at),
    KEY idx_disc_time (published_at)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS disclosure_sentiment (
    disclosure_id  VARCHAR(40)  NOT NULL,
    provider       VARCHAR(16)  NOT NULL,
    model          VARCHAR(64)  NOT NULL,
    label          ENUM('positive','negative','neutral') NOT NULL,
    score          DOUBLE       NOT NULL,
    confidence     DOUBLE       NOT NULL,
    event_type     VARCHAR(32)  NOT NULL,
    key_points     JSON         NULL,
    rationale      TEXT         NULL,
    scored_at      TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (disclosure_id, provider),
    KEY idx_sent_label (label),
    CONSTRAINT fk_sent_disc FOREIGN KEY (disclosure_id) REFERENCES disclosures (disclosure_id)
        ON DELETE CASCADE
) ENGINE=InnoDB;

-- One score per disclosure: an LLM score (anthropic / xai) when present, otherwise the lexicon baseline.
CREATE OR REPLACE VIEW v_sentiment AS
SELECT s.* FROM disclosure_sentiment s
WHERE s.provider <> 'lexicon'
   OR NOT EXISTS (SELECT 1 FROM disclosure_sentiment a
                  WHERE a.disclosure_id = s.disclosure_id AND a.provider <> 'lexicon');

CREATE TABLE IF NOT EXISTS event_returns (
    disclosure_id  VARCHAR(40) NOT NULL PRIMARY KEY,
    symbol         VARCHAR(12) NOT NULL,
    event_date     DATE        NULL,
    ret_1d DOUBLE NULL, ret_3d DOUBLE NULL, ret_5d DOUBLE NULL,
    car_1d DOUBLE NULL, car_3d DOUBLE NULL, car_5d DOUBLE NULL,
    pre_car_5d DOUBLE NULL,
    CONSTRAINT fk_evt_disc FOREIGN KEY (disclosure_id) REFERENCES disclosures (disclosure_id)
        ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS patterns (
    symbol      VARCHAR(12) NOT NULL,
    trade_date  DATE        NOT NULL,
    pattern     VARCHAR(40) NOT NULL,
    category    VARCHAR(16) NOT NULL,
    direction   ENUM('bullish','bearish','neutral') NOT NULL,
    strength    DOUBLE      NOT NULL,
    detail      JSON        NULL,
    PRIMARY KEY (symbol, trade_date, pattern, direction),
    KEY idx_pat_date (trade_date)
) ENGINE=InnoDB;

-- LLM interpretations requested from the UI are cached here (keyed by symbol + day + inputs hash).
CREATE TABLE IF NOT EXISTS llm_insights (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    symbol       VARCHAR(12) NOT NULL,
    as_of        DATE        NOT NULL,
    input_hash   CHAR(64)    NOT NULL,
    provider     VARCHAR(16) NOT NULL,
    model        VARCHAR(64) NOT NULL,
    payload      JSON        NOT NULL,
    created_at   TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_insight (symbol, as_of, input_hash)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id       VARCHAR(80) NOT NULL,
    task         VARCHAR(64) NOT NULL,
    window_start DATE        NOT NULL,
    window_end   DATE        NOT NULL,
    status       VARCHAR(16) NOT NULL,
    stats        JSON        NULL,
    finished_at  TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (run_id, task)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS dq_reports (
    run_id       VARCHAR(80) NOT NULL,
    dataset      VARCHAR(16) NOT NULL,
    window_start DATE        NOT NULL,
    window_end   DATE        NOT NULL,
    status       ENUM('pass','warn','fail') NOT NULL,
    rows_checked INT         NOT NULL,
    report       JSON        NOT NULL,
    created_at   TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (run_id, dataset)
) ENGINE=InnoDB;

-- Model evaluation summaries exported from the Databricks/MLflow workflow.
CREATE TABLE IF NOT EXISTS model_evaluations (
    run_id       VARCHAR(64) NOT NULL PRIMARY KEY,
    experiment   VARCHAR(128) NOT NULL,
    provider     VARCHAR(16) NOT NULL,
    metrics      JSON        NOT NULL,
    created_at   TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- Social (X / web) sentiment per symbol from Grok's search tools.
CREATE TABLE IF NOT EXISTS social_sentiment (
    symbol         VARCHAR(12) NOT NULL,
    as_of          DATE        NOT NULL,
    window_start   DATE        NOT NULL,
    window_end     DATE        NOT NULL,
    label          VARCHAR(10) NOT NULL,
    score          DOUBLE      NOT NULL,
    bullish_share  DOUBLE      NULL,
    bearish_share  DOUBLE      NULL,
    post_volume    VARCHAR(8)  NULL,
    summary        TEXT        NULL,
    themes         JSON        NULL,
    notable_posts  JSON        NULL,
    citations      JSON        NULL,
    provider       VARCHAR(16) NOT NULL,
    model          VARCHAR(64) NOT NULL,
    posts_fetched  INT         NULL,
    cost_usd       DOUBLE      NULL,
    created_at     TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (symbol, as_of),
    KEY idx_social_date (as_of)
) ENGINE=InnoDB;

-- Which Borsa İstanbul stocks X talks about most (pipeline/finsent/host_social.py): one ranked list a
-- look, keyed by the day and the slot of the look (noon | evening), so a rerun replaces its own rows.
-- source: x = Grok's ranking from one seeded X search; pool = our own order (turnover, moves, scored
-- KAP news) when X was not asked or the call failed. posts and volume are Grok's impression from
-- samples of a few dozen posts, not counts. cost_usd is the whole call's, on rank 1 only. Written
-- straight into each database by the host, never pushed (cloud.SKIP).
CREATE TABLE IF NOT EXISTS social_trending (
    as_of         DATE         NOT NULL,
    slot          VARCHAR(8)   NOT NULL,
    rank_no       TINYINT      NOT NULL,
    symbol        VARCHAR(12)  NOT NULL,
    posts         INT          NULL,
    volume        VARCHAR(8)   NULL,           -- low | medium | high
    mood          VARCHAR(8)   NULL,           -- bullish | bearish | mixed | neutral
    reason        TEXT         NULL,           -- one Turkish sentence
    links         JSON         NULL,           -- one or two X status links
    source        VARCHAR(8)   NOT NULL,       -- x | pool
    window_start  DATE         NOT NULL,
    window_end    DATE         NOT NULL,
    model         VARCHAR(64)  NULL,
    posts_fetched INT          NULL,
    cost_usd      DOUBLE       NULL,
    note          VARCHAR(500) NULL,
    fetched_at    DATETIME     NOT NULL,
    PRIMARY KEY (as_of, slot, rank_no),
    KEY idx_trending_symbol (symbol, as_of)
) ENGINE=InnoDB;

-- What a day's X searches cost, as the API reported it, by writer (host = the scheduled runs,
-- web = the page's "Şimdi ara") and kind (discover | read). FINSENT_SOCIAL_DAILY_USD is checked
-- against the day's sum before every paid search (host_social.py, backend/src/SocialBudget.php).
-- Each database keeps its own; never pushed (cloud.SKIP).
CREATE TABLE IF NOT EXISTS social_spend (
    day    DATE        NOT NULL,
    who    VARCHAR(8)  NOT NULL,
    kind   VARCHAR(16) NOT NULL,
    calls  INT         NOT NULL DEFAULT 0,
    usd    DOUBLE      NOT NULL DEFAULT 0,
    PRIMARY KEY (day, who, kind)
) ENGINE=InnoDB;

-- Daily market brief (Grok web + X search).
CREATE TABLE IF NOT EXISTS market_briefs (
    as_of       DATE        NOT NULL PRIMARY KEY,
    mood        VARCHAR(10) NOT NULL,
    summary     TEXT        NOT NULL,
    payload     JSON        NOT NULL,
    model       VARCHAR(64) NOT NULL,
    cost_usd    DOUBLE      NULL,
    created_at  TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- Direction forecasts per symbol (analogs + gradient-boosted model), written by finsent.forecast.
CREATE TABLE IF NOT EXISTS forecasts (
    symbol      VARCHAR(12) NOT NULL,
    as_of       DATE        NOT NULL,
    payload     JSON        NOT NULL,
    created_at  TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (symbol, as_of)
) ENGINE=InnoDB;

-- Research outputs shown in the dashboard (e.g. pairs:PGSUS:THYAO from scripts/pairs_backtest.py).
CREATE TABLE IF NOT EXISTS research_results (
    rkey        VARCHAR(64) NOT NULL PRIMARY KEY,
    payload     JSON        NOT NULL,
    updated_at  TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- Custody ("takas"): who holds each stock. Written by finsent.takas from its local store
-- (data/market/takas.db), which also creates these tables on databases older than this file.
CREATE TABLE IF NOT EXISTS brokers (
    code  VARCHAR(8)  NOT NULL PRIMARY KEY,
    name  VARCHAR(80) NOT NULL,
    kind  VARCHAR(12) NOT NULL          -- foreign | fund | bank | broker | other
) ENGINE=InnoDB;

-- One row per stock and fetched session: shares of the lots in custody, in percent.
CREATE TABLE IF NOT EXISTS takas_daily (
    symbol      VARCHAR(12) NOT NULL,
    trade_date  DATE        NOT NULL,
    price       DOUBLE NULL,
    total_lots  DOUBLE NULL,
    holders     INT    NULL,
    foreign_pct DOUBLE NULL, fund_pct DOUBLE NULL, top1_pct DOUBLE NULL, top5_pct DOUBLE NULL, hhi DOUBLE NULL,
    foreign_d1  DOUBLE NULL, foreign_w1 DOUBLE NULL, foreign_m1 DOUBLE NULL, foreign_q3 DOUBLE NULL,
    fund_m1     DOUBLE NULL, top5_m1 DOUBLE NULL, buyers_m1 INT NULL, sellers_m1 INT NULL,
    PRIMARY KEY (symbol, trade_date),
    KEY idx_takas_date (trade_date)
) ENGINE=InnoDB;

-- Each stock's newest snapshot, one row per holder (replaced on every load).
CREATE TABLE IF NOT EXISTS takas_holdings (
    symbol     VARCHAR(12) NOT NULL,
    trade_date DATE        NOT NULL,
    broker     VARCHAR(8)  NOT NULL,
    lots       DOUBLE      NOT NULL,
    share_pct  DOUBLE NULL,
    d1 DOUBLE NULL, w1 DOUBLE NULL, m1 DOUBLE NULL, q3 DOUBLE NULL,
    PRIMARY KEY (symbol, broker),
    KEY idx_takas_broker (broker)
) ENGINE=InnoDB;

-- Broker distribution ("aracı kurum dağılımı"): who bought and sold (pipeline/finsent/akd.py).
-- The three tables are rebuilt on every load as a copy of what the local store gives.
-- Windows are the last 1, 5, 21 and 63 sessions; "sessions" is how many of them the store has.
CREATE TABLE IF NOT EXISTS akd_windows (
    window_days INT  NOT NULL PRIMARY KEY,
    sessions    INT  NOT NULL,
    first_date  DATE NOT NULL,
    last_date   DATE NOT NULL
) ENGINE=InnoDB;

-- One row per stock, window and exchange member: lots and value bought and sold over the window.
CREATE TABLE IF NOT EXISTS akd_flows (
    symbol      VARCHAR(12) NOT NULL,
    window_days INT         NOT NULL,
    broker      VARCHAR(8)  NOT NULL,
    buy_lots    DOUBLE NOT NULL,
    sell_lots   DOUBLE NOT NULL,
    buy_value   DOUBLE NOT NULL,
    sell_value  DOUBLE NOT NULL,
    net_lots    DOUBLE NOT NULL,
    net_value   DOUBLE NOT NULL,
    PRIMARY KEY (symbol, window_days, broker),
    KEY idx_akd_broker (broker, window_days),
    KEY idx_akd_net (window_days, net_value)
) ENGINE=InnoDB;

-- One row per stock and session: what traded, how much of it changed hands between members
-- (net_lots: the sum of the net buyers' purchases) and who led each side.
CREATE TABLE IF NOT EXISTS akd_daily (
    symbol           VARCHAR(12) NOT NULL,
    trade_date       DATE        NOT NULL,
    lots             DOUBLE NOT NULL,
    value            DOUBLE NOT NULL,
    members          INT    NOT NULL,
    net_lots         DOUBLE NOT NULL,
    top5_buy_value   DOUBLE NOT NULL,
    top5_sell_value  DOUBLE NOT NULL,
    top_buyer        VARCHAR(8) NULL,
    top_buyer_value  DOUBLE NULL,
    top_seller       VARCHAR(8) NULL,
    top_seller_value DOUBLE NULL,
    PRIMARY KEY (symbol, trade_date),
    KEY idx_akd_date (trade_date)
) ENGINE=InnoDB;

-- Per stock, the day-by-day net lots of the members that bought most and sold most over the
-- widest window, as one JSON document: {"dates": [...], "members": [{"broker": "YKR", "net": [...]}, ...]}.
CREATE TABLE IF NOT EXISTS akd_leaders (
    symbol  VARCHAR(12) NOT NULL PRIMARY KEY,
    payload MEDIUMTEXT  NOT NULL
) ENGINE=InnoDB;

-- Price / indicator alerts created from the stock page or by the agent; checked while the app is open, and by the
-- always-on host after each live-price run when FINSENT_HOST_ALERTS=1 (alert_events below).
CREATE TABLE IF NOT EXISTS alerts (
    id              BIGINT AUTO_INCREMENT PRIMARY KEY,
    owner           VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL DEFAULT '',   -- '' = the app's owner, else the guest's e-mail
    symbol          VARCHAR(12) NOT NULL,
    kind            ENUM('price_above','price_below','rsi_above','rsi_below','change_above','change_below') NOT NULL,
    value           DOUBLE      NOT NULL,
    note            VARCHAR(255) NULL,
    active          TINYINT(1)  NOT NULL DEFAULT 1,
    created_at      TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    triggered_at    TIMESTAMP   NULL,
    triggered_value DOUBLE      NULL,
    seen            TINYINT(1)  NOT NULL DEFAULT 0,
    KEY idx_alert_active (active),
    KEY idx_alerts_owner (owner)
) ENGINE=InnoDB;

-- Alerts the always-on host found fired while no page of their owner was open (`finsent alerts-check`, pipeline/finsent/
-- alerts.py). The host only adds rows here, one per alert at most; the app settles them into `alerts` (active = 0,
-- triggered_at) the next time its owner's page checks, and tells them then.
CREATE TABLE IF NOT EXISTS alert_events (
    alert_id    BIGINT      NOT NULL PRIMARY KEY,
    owner       VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL DEFAULT '',
    value       DOUBLE      NOT NULL,              -- the price, the day's change in percent or the RSI that crossed the level
    fired_at    TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_alert_events_owner (owner)
) ENGINE=InnoDB;

-- The symbols each person follows ("Takip listem": the star on the stock page). `market` is the live market the
-- symbol's prices come from (bist | crypto | us | instrument), read from market_daily when the symbol is added.
CREATE TABLE IF NOT EXISTS watchlist (
    owner       VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL DEFAULT '',   -- '' = the app's owner, else the guest's e-mail
    symbol      VARCHAR(12)  NOT NULL,
    market      VARCHAR(12)  NOT NULL DEFAULT 'bist',
    sort        INT          NOT NULL DEFAULT 0,
    created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (owner, symbol)
) ENGINE=InnoDB;

-- Chart drawings per symbol (user and agent): trend lines, channels, Fibonacci, rectangles.
CREATE TABLE IF NOT EXISTS drawings (
    owner       VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL DEFAULT '',
    symbol      VARCHAR(12) NOT NULL,
    payload     JSON        NOT NULL,
    updated_at  TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (owner, symbol)
) ENGINE=InnoDB;

-- Strategy lab: user / Grok-written strategies (JavaScript run in the browser) with their settings
-- and the summary of the last backtest.
CREATE TABLE IF NOT EXISTS strategies (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    owner       VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL DEFAULT '',
    name        VARCHAR(120) NOT NULL,
    description TEXT         NULL,
    prompt      TEXT         NULL,
    code        MEDIUMTEXT   NOT NULL,
    config      JSON         NOT NULL,
    last_result JSON         NULL,
    created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    KEY idx_strategies_owner (owner)
) ENGINE=InnoDB;

-- Virtual (paper) portfolios: virtual cash, trades at the latest price; positions are replayed from trades.
CREATE TABLE IF NOT EXISTS paper_accounts (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    owner        VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL DEFAULT '',
    name         VARCHAR(120) NOT NULL,
    initial_cash DOUBLE       NOT NULL,
    fee_bps      DOUBLE       NOT NULL DEFAULT 10,
    strategy_id  BIGINT       NULL,
    model_basket TINYINT(1)   NOT NULL DEFAULT 0,   -- follows the model basket (finsent.basket_follow at home, Services\BasketFollow on the always-on copy)
    basket_signal DATE        NULL,                 -- the signal day of the basket it was last brought to (written with the trades; the app adds the column where it is missing)
    market       VARCHAR(8)   NOT NULL DEFAULT 'bist',   -- bist (virtual TL) | crypto | us (virtual USD)
    created_at   TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_paper_accounts_owner (owner)
) ENGINE=InnoDB;

-- Out-of-sample scores of the walk-forward ranking model (finsent.alpha), one row per stock and
-- session since the first test year. rank_pct: 1 = best in the liquid universe that day.
CREATE TABLE IF NOT EXISTS model_scores (
    symbol      VARCHAR(12) NOT NULL,
    trade_date  DATE        NOT NULL,
    score       DOUBLE      NOT NULL,
    rank_pct    DOUBLE      NOT NULL,
    liq_rank    INT         NULL,
    PRIMARY KEY (symbol, trade_date),
    KEY idx_model_scores_date (trade_date)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS paper_trades (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    account_id   BIGINT       NOT NULL,
    symbol       VARCHAR(12)  NOT NULL,
    side         ENUM('buy','sell') NOT NULL,
    shares       DOUBLE       NOT NULL,
    price        DOUBLE       NOT NULL,
    fee          DOUBLE       NOT NULL,
    price_source VARCHAR(16)  NOT NULL,
    note         VARCHAR(255) NULL,
    traded_at    TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_paper_acc (account_id, traded_at),
    CONSTRAINT fk_paper_acc FOREIGN KEY (account_id) REFERENCES paper_accounts (id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- Investment funds (filled by pipeline/finsent/funds.py; mirrored in its SERVING_DDL).
-- Holdings come from KAP's monthly portfolio reports, returns from the public TEFAS table.
-- Shares, weights and returns are percent.
CREATE TABLE IF NOT EXISTS funds (
    code        VARCHAR(4)   NOT NULL PRIMARY KEY,
    name        VARCHAR(255) NOT NULL,
    umbrella    VARCHAR(80)  NULL,
    risk        TINYINT      NULL,              -- TEFAS risk value, 1 (low) to 7
    on_tefas    TINYINT(1)   NOT NULL DEFAULT 0,
    founder     VARCHAR(160) NULL,
    founder_key VARCHAR(80)  NULL,              -- one key per management company
    manager     VARCHAR(160) NULL,
    inception   VARCHAR(40)  NULL,
    r1m DOUBLE NULL, r3m DOUBLE NULL, r6m DOUBLE NULL, rytd DOUBLE NULL, r1y DOUBLE NULL, r3y DOUBLE NULL, r5y DOUBLE NULL,
    returns_as_of DATE NULL,
    period      CHAR(7)      NULL,              -- the fund's newest report, YYYY-MM (NULL: no report could be read)
    period_end  DATE         NULL,
    period_kind VARCHAR(8)   NULL,              -- month | week (hedge funds report weekly)
    report_status VARCHAR(12) NULL,             -- the newest month's report: read | unread | exempt | no_file | pending | skipped | not_filed
    nav DOUBLE NULL, price DOUBLE NULL, r_period DOUBLE NULL, inflow DOUBLE NULL, outflow DOUBLE NULL,
    equity_pct DOUBLE NULL, foreign_pct DOUBLE NULL, n_stocks INT NULL, top1_pct DOUBLE NULL, top5_pct DOUBLE NULL, hhi DOUBLE NULL,
    liq_days DOUBLE NULL,                       -- positions in days of the stocks' typical traded value, weighted
    illiquid_pct DOUBLE NULL,                   -- share of the fund in positions above one such day
    dense_pct DOUBLE NULL,                      -- share of the fund in stocks whose custody is crowded with investment funds
    max_custody_pct DOUBLE NULL,                -- its largest share of one stock's lots in custody
    KEY idx_funds_founder (founder_key),
    KEY idx_funds_umbrella (umbrella)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS fund_monthly (
    code VARCHAR(4) NOT NULL, period CHAR(7) NOT NULL, period_end DATE NULL, period_kind VARCHAR(8) NULL,
    nav DOUBLE NULL, units DOUBLE NULL, price DOUBLE NULL, prev_price DOUBLE NULL,
    r_period DOUBLE NULL, r_ytd DOUBLE NULL, r_1y DOUBLE NULL, inflow DOUBLE NULL, outflow DOUBLE NULL,
    equity_pct DOUBLE NULL, n_stocks INT NULL,
    PRIMARY KEY (code, period)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS fund_holdings (
    code VARCHAR(4) NOT NULL, period CHAR(7) NOT NULL,
    kind VARCHAR(8) NOT NULL,                   -- tr | foreign
    symbol VARCHAR(24) NOT NULL, name VARCHAR(120) NULL,
    nominal DOUBLE NULL, value DOUBLE NULL, pct_total DOUBLE NULL,
    adv DOUBLE NULL,                            -- the stock's typical daily traded value (TL)
    days_adv DOUBLE NULL,                       -- value / adv
    custody_pct DOUBLE NULL,                    -- nominal / the stock's lots in custody
    funds_line_pct DOUBLE NULL,                 -- share of the stock's custody held by all investment funds
    adj DOUBLE NULL,                            -- restates nominal in today's shares: 1 unless the stock had a bonus issue or split since
    PRIMARY KEY (code, period, kind, symbol),
    KEY idx_fund_holdings_symbol (symbol, period)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS fund_assets (
    code VARCHAR(4) NOT NULL, period CHAR(7) NOT NULL, class VARCHAR(60) NOT NULL, pct DOUBLE NULL,
    PRIMARY KEY (code, period, class)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS fund_peers (
    umbrella VARCHAR(80) NOT NULL PRIMARY KEY, n INT NOT NULL,
    r1m DOUBLE NULL, r3m DOUBLE NULL, r6m DOUBLE NULL, rytd DOUBLE NULL, r1y DOUBLE NULL, r3y DOUBLE NULL, r5y DOUBLE NULL
) ENGINE=InnoDB;

-- Company financial statements (written by pipeline/finsent/financials.py from its local store,
-- by the host's financials job; mirrored in its SERVING_DDL). Borsa İstanbul from İş Yatırım's
-- tables of the reports filed with KAP, US stocks from SEC EDGAR's XBRL company facts. One
-- document per company and period: income-statement and cash-flow lines are cumulative from the
-- start of the fiscal year (`months`), balance-sheet lines the position at the period end. Amounts
-- in `currency` (TL for Borsa İstanbul, dollars for US stocks). Kept out of the public snapshot.
CREATE TABLE IF NOT EXISTS financial_periods (
    symbol       VARCHAR(12)  NOT NULL,
    period       CHAR(7)      NOT NULL,     -- YYYY-MM: the month the period ends in
    market       VARCHAR(8)   NOT NULL,     -- bist / us
    fin_group    VARCHAR(8)   NOT NULL,     -- the layout: XI_29 companies, UFRS_K banks, UFRS insurers, US_GAAP
    months       TINYINT      NOT NULL,     -- the flows cover this many months of the fiscal year: 3, 6, 9 or 12
    fiscal_year  SMALLINT     NOT NULL,     -- named after the calendar year it ends in
    period_end   DATE         NOT NULL,
    currency     CHAR(3)      NOT NULL,
    items        JSON         NOT NULL,     -- {line code: amount}, lines without a figure or at zero left out
    digest       CHAR(16)     NOT NULL,     -- hash of the document: what the writer compares instead of reading it back
    source       VARCHAR(16)  NOT NULL,     -- isyatirim / sec
    fetched_at   DATETIME     NOT NULL,
    PRIMARY KEY (symbol, period)
) ENGINE=InnoDB;

-- The lines of each layout in order, with their Turkish names.
CREATE TABLE IF NOT EXISTS financial_lines (
    fin_group  VARCHAR(8)   NOT NULL,
    code       VARCHAR(40)  NOT NULL,
    position   SMALLINT     NOT NULL,
    statement  CHAR(2)      NOT NULL,       -- bs balance sheet, is income statement, cf cash flow, ex notes
    depth      TINYINT      NOT NULL,       -- indentation under its total
    label_tr   VARCHAR(160) NOT NULL,
    label_en   VARCHAR(160) NULL,
    PRIMARY KEY (fin_group, code)
) ENGINE=InnoDB;

-- One row per company: the newest period's balance sheet and the trailing twelve months of the
-- flows (ttm). Margins and ROE are fractions (0.25 = 25 %). Ratios that need a price (P/E, P/B) are
-- computed by the backend from the newest close and `shares` (Borsa İstanbul: paid-in capital,
-- one lira nominal a share).
CREATE TABLE IF NOT EXISTS financial_summary (
    symbol                VARCHAR(12) NOT NULL PRIMARY KEY,
    market                VARCHAR(8)  NOT NULL,
    fin_group             VARCHAR(8)  NOT NULL,
    period                CHAR(7)     NOT NULL,
    currency              CHAR(3)     NOT NULL,
    revenue_ttm           DOUBLE      NULL,
    gross_profit_ttm      DOUBLE      NULL,
    operating_profit_ttm  DOUBLE      NULL,
    net_profit_ttm        DOUBLE      NULL,     -- the parent's share (insurers: the total, minorities included)
    ebitda_ttm            DOUBLE      NULL,     -- operating profit + depreciation and amortization
    total_assets          DOUBLE      NULL,
    equity                DOUBLE      NULL,     -- the parent's share (banks and insurers: the total, minorities included)
    net_debt              DOUBLE      NULL,     -- financial debt - cash - short-term financial investments (not for banks and insurers)
    cash                  DOUBLE      NULL,
    financial_debt        DOUBLE      NULL,
    paid_capital          DOUBLE      NULL,
    shares                DOUBLE      NULL,
    gross_margin          DOUBLE      NULL,
    net_margin            DOUBLE      NULL,
    roe                   DOUBLE      NULL,
    updated_at            DATETIME    NOT NULL,
    KEY idx_financial_summary_period (period)
) ENGINE=InnoDB;

-- VİOP: Borsa İstanbul's futures and options market, end of day, from the exchange's public daily
-- bulletin (www.borsaistanbul.com/data/vadeli/viop_YYYYMMDD.csv, about 20:00 Istanbul). Written by
-- pipeline/finsent/viop.py (host job viop, weekdays 20:25 and 21:55) from its local store of the raw
-- files; the writer runs these CREATE statements from this file itself (viop.serving_ddl). Upserts
-- only, except option rows older than the two newest sessions, which the loader deletes. Ratios are
-- fractions (0.0171 = 1.71 %). Kept out of the public snapshot, never sent by cloud-push (cloud.SKIP).
-- One row per futures series per session, every series of the bulletin.
CREATE TABLE IF NOT EXISTS viop_futures (
    asset          VARCHAR(12) NOT NULL,     -- underlying key, as viop_assets.asset: THYAO, XU030, USDTRY, XAUTRY, USDTRYP
    trade_date     DATE        NOT NULL,
    code           VARCHAR(40) NOT NULL,     -- INSTRUMENT SERIES as published: F_XU0301226, TM_F_USDTRY111226, F_BIMAS0625N1
    contract_month CHAR(7)     NULL,         -- YYYY-MM from the code; NULL for flexible series and electricity quarters and years
    expiry         DATE        NOT NULL,     -- EXPIRATION DATE as published, never computed
    days           SMALLINT    NOT NULL,     -- calendar days from trade_date to expiry
    tenor          TINYINT     NULL,         -- 1 nearest standard expiry of the asset that day, 2 the next; NULL for flexible series
    flex           TINYINT     NOT NULL,     -- 1 = flexible series (TM_)
    adj            TINYINT     NOT NULL,     -- n of a trailing Nn (series adjusted after a corporate action), else 0
    settle         DOUBLE      NOT NULL,     -- daily settlement price, in viop_assets.quote units
    prev_settle    DOUBLE      NULL,         -- NULL on the listing day
    chg            DOUBLE      NULL,         -- settle / prev_settle - 1
    low            DOUBLE      NULL,         -- order-book low and high; NULL without an order-book trade
    high           DOUBLE      NULL,
    volume         INT         NOT NULL,     -- contracts
    trades         INT         NOT NULL,
    value_tl       DOUBLE      NOT NULL,     -- TRADED VALUE, TL
    oi             INT         NOT NULL,     -- open interest, contracts
    oi_change      INT         NOT NULL,
    basis          DOUBLE      NULL,         -- settle / spot - 1 (traded, adj 0, the asset's spot accepted)
    carry          DOUBLE      NULL,         -- basis * 365 / days when days >= 10
    cal_carry      DOUBLE      NULL,         -- (settle / tenor-1 settle - 1) * 365 / days between the expiries (tenor >= 2)
    PRIMARY KEY (asset, trade_date, code),
    KEY idx_viop_futures_date (trade_date)
) ENGINE=InnoDB;

-- VİOP option series with open interest or volume, the two newest sessions only (same source and
-- writer as viop_futures). USD/TRY strikes and premiums are per dollar (the bulletin's figure / 1000).
CREATE TABLE IF NOT EXISTS viop_options (
    asset          VARCHAR(12) NOT NULL,
    trade_date     DATE        NOT NULL,
    code           VARCHAR(40) NOT NULL,     -- O_THYAOE1226C330.00, TM_O_USDTRYKE311226C53000
    expiry         DATE        NOT NULL,
    days           SMALLINT    NOT NULL,
    cp             CHAR(1)     NOT NULL,     -- C call (alım) | P put (satım)
    strike         DOUBLE      NOT NULL,     -- per unit of the underlying
    flex           TINYINT     NOT NULL,
    adj            TINYINT     NOT NULL,
    settle         DOUBLE      NOT NULL,     -- premium per unit; a theoretical price when the series did not trade
    prev_settle    DOUBLE      NULL,
    volume         INT         NOT NULL,
    premium_tl     DOUBLE      NOT NULL,     -- PREMIUM VALUE: TL paid that day
    oi             INT         NOT NULL,
    oi_change      INT         NOT NULL,
    PRIMARY KEY (asset, trade_date, code),
    KEY idx_viop_options_date (trade_date)
) ENGINE=InnoDB;

-- One row per underlying per session: nearest and next standard futures, the spot behind the basis,
-- totals over all futures and all options of the underlying (same source and writer as viop_futures).
CREATE TABLE IF NOT EXISTS viop_assets (
    asset           VARCHAR(12) NOT NULL,
    trade_date      DATE        NOT NULL,
    grp             VARCHAR(8)  NOT NULL,     -- endeks | pay | doviz | maden | diger
    name            VARCHAR(40) NOT NULL,     -- Turkish display name: BIST 30, Dolar/TL, Gram altın; a stock's code
    quote           VARCHAR(4)  NOT NULL,     -- puan | TL | USD | oran: the unit of settle and strike
    size            DOUBLE      NULL,         -- units per nearest contract (index: TL per point); NULL when not known
    near_code       VARCHAR(40) NULL,         -- tenor 1
    near_month      CHAR(7)     NULL,
    near_expiry     DATE        NULL,
    near_days       SMALLINT    NULL,
    near_settle     DOUBLE      NULL,
    near_chg        DOUBLE      NULL,
    near_volume     INT         NULL,
    near_value_tl   DOUBLE      NULL,
    near_oi         INT         NULL,
    near_oi_change  INT         NULL,
    notional_tl     DOUBLE      NULL,         -- near_settle * size when quoted in TL or points
    next_code       VARCHAR(40) NULL,         -- tenor 2
    next_month      CHAR(7)     NULL,
    next_expiry     DATE        NULL,
    next_settle     DOUBLE      NULL,
    spot            DOUBLE      NULL,         -- the underlying's price that day, when known and in line with near_settle
    spot_src        VARCHAR(8)  NULL,         -- close | yahoo | usd_try
    basis           DOUBLE      NULL,         -- the nearest contract's basis
    carry           DOUBLE      NULL,
    cal_carry       DOUBLE      NULL,         -- tenor 2's cal_carry
    fut_series      SMALLINT    NOT NULL,     -- futures series listed, flexible included
    fut_traded      SMALLINT    NOT NULL,
    fut_volume      INT         NOT NULL,     -- sums over every futures series of the asset
    fut_value_tl    DOUBLE      NOT NULL,
    fut_oi          INT         NOT NULL,
    fut_oi_change   INT         NOT NULL,
    opt_series      SMALLINT    NOT NULL,     -- option series listed, flexible included; 0 = no options
    opt_traded      SMALLINT    NOT NULL,
    opt_with_oi     SMALLINT    NOT NULL,
    call_volume     INT         NOT NULL,
    put_volume      INT         NOT NULL,
    call_oi         INT         NOT NULL,
    put_oi          INT         NOT NULL,
    opt_premium_tl  DOUBLE      NOT NULL,
    pc_oi           DOUBLE      NULL,         -- put_oi / call_oi when both >= 100 and together >= 1000
    pc_volume       DOUBLE      NULL,         -- put_volume / call_volume when both > 0 and together >= 500
    opt_expiry      DATE        NULL,         -- nearest standard option expiry
    call_top_strike DOUBLE      NULL,         -- strike with the most call open interest in opt_expiry; NULL under 100 contracts
    put_top_strike  DOUBLE      NULL,
    digest          CHAR(16)    NOT NULL,     -- of this row and its futures rows: the loader rewrites only what changed
    updated_at      DATETIME    NOT NULL,     -- when the row was written, Istanbul time
    PRIMARY KEY (asset, trade_date),
    KEY idx_viop_assets_date (trade_date)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------------------------------
-- Sharing the app with invited people (docs/paylasim.md). Personal rows above carry an `owner`:
-- '' for the app's owner, the signed-in e-mail for a guest.

-- paid model calls per person and day: a guest has a daily allowance (FinSent\Usage)
CREATE TABLE IF NOT EXISTS llm_usage (
    owner VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    day   DATE        NOT NULL,
    kind  VARCHAR(24) NOT NULL,          -- asistan | strateji | analiz | sosyal
    calls INT         NOT NULL DEFAULT 0,
    PRIMARY KEY (owner, day, kind)
) ENGINE=InnoDB;

-- everyone who signed in to the shared copy
CREATE TABLE IF NOT EXISTS app_users (
    email      VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL PRIMARY KEY,
    first_seen TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- what they say about the app, and the owner's answer
CREATE TABLE IF NOT EXISTS feedback (
    id         BIGINT AUTO_INCREMENT PRIMARY KEY,
    owner      VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL DEFAULT '',
    kind       VARCHAR(12)  NOT NULL DEFAULT 'oneri',     -- hata | oneri | soru
    page       VARCHAR(200) NULL,
    message    TEXT         NOT NULL,
    meta       JSON         NULL,
    status     VARCHAR(12)  NOT NULL DEFAULT 'yeni',      -- yeni | okundu | tamam
    reply      TEXT         NULL,
    replied_at TIMESTAMP    NULL,
    reply_seen TINYINT(1)   NOT NULL DEFAULT 0,
    created_at TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_feedback_owner (owner, created_at),
    KEY idx_feedback_status (status, created_at)
) ENGINE=InnoDB;

-- Sign-in with an e-mail address and a password, behind the owner's approval (FinSent\SignIn): who
-- was let in, the devices that wait, the sign-in attempts, the sessions of the ones that are in.
-- Tokens are stored as SHA-256 hashes only, passwords as password_hash() only.
CREATE TABLE IF NOT EXISTS access_people (
    email       VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL PRIMARY KEY,
    name        VARCHAR(80)  NULL,
    status      VARCHAR(10)  NOT NULL DEFAULT 'pending',    -- pending | approved | blocked
    created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    decided_at  TIMESTAMP    NULL,
    pass_hash   VARCHAR(255) NULL,                          -- password_hash(); NULL = no password yet
    pass_set_at TIMESTAMP    NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS access_requests (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    email       VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    name        VARCHAR(80)  NULL,
    kind        VARCHAR(8)   NOT NULL DEFAULT 'guest',     -- guest: sign-up or new password, the owner lets this device in | owner: a sign-in link for the owner | login: a sign-in attempt
    status      VARCHAR(10)  NOT NULL DEFAULT 'pending',   -- pending | approved | used | denied | expired | ignored (blocked or owner address) | refused (wrong invite code)
                                                           -- login rows: failed | ok | flood (the owner was mailed) | cleared (a failure before the owner's approval)
    code        CHAR(6)      NOT NULL,                     -- shown on the waiting screen and to the owner
    device_hash CHAR(64)     NULL,                         -- the waiting browser's token
    link_hash   CHAR(64)     NULL,                         -- the link in the owner's mail; cleared once used
    device      VARCHAR(120) NULL,
    ip          VARCHAR(45)  NULL,
    mailed_at   TIMESTAMP    NULL,
    created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    decided_at  TIMESTAMP    NULL,
    expires_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    pass_hash   VARCHAR(255) NULL,                         -- the password typed with the request, hashed; moved to access_people on approval, then NULL
    remember    TINYINT(1)   NOT NULL DEFAULT 0,           -- "Beni hatırla" when asking
    UNIQUE KEY uq_access_device (device_hash),
    KEY idx_access_req_status (status, created_at),
    KEY idx_access_req_email (email, created_at)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS access_sessions (
    id         BIGINT AUTO_INCREMENT PRIMARY KEY,
    token_hash CHAR(64)     NOT NULL,
    email      VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    device     VARCHAR(120) NULL,
    created_at TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,   -- absolute end, set once, never extended
    revoked_at TIMESTAMP    NULL,
    remember   TINYINT(1)   NULL,                          -- 1 remembered (30 days), 0 not (12 hours), NULL made before v2 (45 days)
    via        VARCHAR(10)  NULL,                          -- sifre | onay | baglanti | onaysiz (old e-mail-only path, not vouched for) | NULL (before v2)
    known_hash CHAR(64)     NULL,                          -- sha256 of the browser's fs_known cookie: no mail to the owner for a browser used before
    ip         VARCHAR(45)  NULL,                          -- where the session was opened from
    UNIQUE KEY uq_access_session (token_hash),
    KEY idx_access_session_email (email)
) ENGINE=InnoDB;

-- a few values the app keeps for itself: the invite code, the address it is published at
CREATE TABLE IF NOT EXISTS app_settings (
    k          VARCHAR(64) NOT NULL PRIMARY KEY,
    v          TEXT        NOT NULL,
    updated_at TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- answers the always-on copy keeps between two pushes of data (backend/src/Cache.php): a copy's own,
-- never sent to another database; the copy at home keeps nothing here
CREATE TABLE IF NOT EXISTS api_cache (
    k          VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL PRIMARY KEY,   -- the address that was asked
    stamp      VARCHAR(96)  NOT NULL,          -- the data version and the code the answer was made from
    body       MEDIUMBLOB   NOT NULL,          -- the answer: JSON, gzip-compressed
    created_at TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_cache_created (created_at)
) ENGINE=InnoDB;

-- what the assistant keeps of each person (MemoryController): its conversation, on every device, and the short facts
-- the person asked it to remember. Personal rows: never exported, never pushed.
CREATE TABLE IF NOT EXISTS user_memory (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    owner       VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL DEFAULT '',
    text        VARCHAR(400) NOT NULL,
    source      VARCHAR(8)   NOT NULL DEFAULT 'user',
    created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_user_memory_owner (owner, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS agent_history (
    owner       VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    payload     MEDIUMTEXT   NOT NULL,
    updated_at  TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (owner)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- a person's own Binance account (ExchangeController, TradeBots): the API key and secret encrypted with the copy's
-- FINSENT_VAULT_KEY (never in this database), the strategies that trade it (bots), what each bot holds, the weights of
-- each day (one row per bot and day: a day is traded once), and every order. Personal rows: never exported, never pushed.
CREATE TABLE IF NOT EXISTS exchange_keys (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    owner       VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    exchange    VARCHAR(16)  NOT NULL DEFAULT 'binance',
    network     VARCHAR(8)   NOT NULL,
    key_enc     TEXT         NOT NULL,
    secret_enc  TEXT         NOT NULL,
    key_hint    VARCHAR(16)  NOT NULL,
    permissions JSON         NULL,
    created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    checked_at  TIMESTAMP    NULL,
    UNIQUE KEY uq_exchange_keys (owner, exchange, network)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS trade_bots (
    id             BIGINT AUTO_INCREMENT PRIMARY KEY,
    owner          VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    key_id         BIGINT       NOT NULL,
    strategy_id    BIGINT       NOT NULL,
    name           VARCHAR(120) NOT NULL,
    symbols        VARCHAR(400) NOT NULL,
    budget_usdt    DOUBLE       NOT NULL,
    cash_usdt      DOUBLE       NOT NULL,
    max_order_usdt DOUBLE       NOT NULL,
    status         VARCHAR(10)  NOT NULL DEFAULT 'active',
    last_as_of     DATE         NULL,
    last_status    VARCHAR(400) NULL,
    last_run_at    TIMESTAMP    NULL,
    created_at     TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- live and AI bots (TradeBots::BOT_COLUMNS adds these to a table made before them); strategy_id is 0 for an AI bot
    `mode`         VARCHAR(8)   NOT NULL DEFAULT 'daily',
    bar_interval   VARCHAR(4)   NULL,
    prompt         TEXT         NULL,
    news           TINYINT      NOT NULL DEFAULT 0,
    stop_loss_pct  DOUBLE       NULL,
    max_trades_day INT          NOT NULL DEFAULT 100,
    last_bar_at    DATETIME(3)  NULL,
    last_targets   JSON         NULL,
    last_trade_at  TIMESTAMP(3) NULL,
    last_reason    VARCHAR(600) NULL,
    -- the budget the bot was started with (its gain is measured from it; budget_usdt is the stop-loss's base, moved to
    -- the cash left by a resume after a stop-loss), and when that last happened
    initial_budget_usdt DOUBLE  NULL,
    rebased_at     TIMESTAMP    NULL,
    KEY idx_trade_bots_owner (owner),
    KEY idx_trade_bots_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS bot_positions (
    bot_id      BIGINT       NOT NULL,
    symbol      VARCHAR(20)  NOT NULL,
    qty         DOUBLE       NOT NULL,
    cost_usdt   DOUBLE       NOT NULL DEFAULT 0,
    PRIMARY KEY (bot_id, symbol)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS bot_signals (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    bot_id      BIGINT       NOT NULL,
    as_of       DATE         NOT NULL,
    targets     JSON         NOT NULL,
    status      VARCHAR(10)  NOT NULL DEFAULT 'running',
    result      JSON         NULL,
    created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_bot_signals (bot_id, as_of)
) ENGINE=InnoDB;

-- a live or AI bot's weights per closed candle (one row per bot and candle, written before anything is traded: a
-- repeated request from the host finds it and does nothing)
CREATE TABLE IF NOT EXISTS bot_ticks (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    bot_id      BIGINT       NOT NULL,
    bar_at      DATETIME(3)  NOT NULL,
    targets     JSON         NOT NULL,
    status      VARCHAR(10)  NOT NULL DEFAULT 'running',
    reason      VARCHAR(600) NULL,
    result      JSON         NULL,
    created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_bot_ticks (bot_id, bar_at),
    KEY idx_bot_ticks_bot (bot_id, id)
) ENGINE=InnoDB;

-- written by the always-on host (host_live.py): a live or Grok bot's value every quarter hour (kind 'mark') and each
-- decision of a Grok bot, holds included (kind 'ai'); read for the bot's gain, its chart and its decisions
CREATE TABLE IF NOT EXISTS bot_marks (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    bot_id      BIGINT       NOT NULL,
    at          DATETIME(3)  NOT NULL,
    kind        VARCHAR(8)   NOT NULL,
    value_usdt  DOUBLE       NULL,
    cash_usdt   DOUBLE       NULL,
    prices      JSON         NULL,
    targets     JSON         NULL,
    reason      VARCHAR(600) NULL,
    confidence  DOUBLE       NULL,
    created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_bot_marks (bot_id, at, kind),
    KEY idx_bot_marks_bot (bot_id, id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS exchange_orders (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    owner       VARCHAR(190) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    key_id      BIGINT       NOT NULL,
    network     VARCHAR(8)   NOT NULL,
    bot_id      BIGINT       NULL,
    symbol      VARCHAR(20)  NOT NULL,
    side        VARCHAR(4)   NOT NULL,
    qty         DOUBLE       NULL,
    quote_usdt  DOUBLE       NULL,
    price       DOUBLE       NULL,
    status      VARCHAR(16)  NOT NULL,
    order_id    VARCHAR(32)  NULL,
    note        VARCHAR(255) NULL,
    created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_exchange_orders_owner (owner, id),
    KEY idx_exchange_orders_bot (bot_id, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
