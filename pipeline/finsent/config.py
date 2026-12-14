"""Runtime configuration, read from environment variables (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


# Lexicon + labelled evaluation set ship inside the package (also mounted into the PHP app).
RESOURCES = Path(__file__).resolve().parent / "resources"


def _repo_root() -> Path:
    # pipeline/finsent/config.py -> repo root is two parents up from the package dir
    return Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    # --- storage -----------------------------------------------------------
    s3_bucket: str = field(default_factory=lambda: _env("FINSENT_S3_BUCKET", "finsent-lake"))
    s3_endpoint_url: str | None = field(default_factory=lambda: _env("AWS_ENDPOINT_URL"))
    aws_region: str = field(default_factory=lambda: _env("AWS_DEFAULT_REGION", "eu-central-1"))
    # a folder instead of an object store (a host without S3): when set, the lake is this folder (storage.py)
    lake_dir: str | None = field(default_factory=lambda: _env("FINSENT_LAKE_DIR"))

    # --- sources -----------------------------------------------------------
    market_source: str = field(default_factory=lambda: _env("FINSENT_MARKET_SOURCE", "auto"))
    market_sqlite_path: str = field(
        default_factory=lambda: _env(
            "FINSENT_MARKET_SQLITE", str(_repo_root() / "data" / "market" / "bist_model_ready.db")
        )
    )
    # Yahoo bars after the end of the original history (written by market_refresh)
    market_updates_path: str = field(
        default_factory=lambda: _env(
            "FINSENT_MARKET_UPDATES", str(_repo_root() / "data" / "market" / "bist_updates.db")
        )
    )
    kap_mode: str = field(default_factory=lambda: _env("FINSENT_KAP_MODE", "sample"))
    kap_sample_path: str = field(
        default_factory=lambda: _env(
            "FINSENT_KAP_SAMPLE", str(_repo_root() / "data" / "samples" / "kap_disclosures_sample.jsonl")
        )
    )
    kap_user_agent: str = field(
        default_factory=lambda: _env("FINSENT_KAP_USER_AGENT", "finsent/1.0 (research project)")
    )
    kap_request_interval_s: float = field(
        default_factory=lambda: float(_env("FINSENT_KAP_INTERVAL_S", "3.0"))
    )

    # --- takas (custody holdings per broker; public myfinans feed, see takas.py) -----------
    takas_ws_url: str = field(default_factory=lambda: _env("FINSENT_TAKAS_WS", "wss://myapi.agency:443"))
    takas_user_agent: str = field(
        default_factory=lambda: _env("FINSENT_TAKAS_USER_AGENT", "finsent/1.0 (personal research project)")
    )
    takas_db_path: str = field(
        default_factory=lambda: _env("FINSENT_TAKAS_DB", str(_repo_root() / "data" / "market" / "takas.db"))
    )
    # seconds between request starts (shared by all workers) and number of parallel connections
    takas_interval_s: float = field(default_factory=lambda: float(_env("FINSENT_TAKAS_INTERVAL_S", "0.5")))
    takas_workers: int = field(default_factory=lambda: int(_env("FINSENT_TAKAS_WORKERS", "2")))
    # --- broker distribution (who bought and sold; the same feed and the same spacing, see akd.py) ---
    akd_db_path: str = field(
        default_factory=lambda: _env("FINSENT_AKD_DB", str(_repo_root() / "data" / "market" / "akd.db"))
    )
    # --- markets beyond Borsa İstanbul: crypto (Binance spot) and US stocks (S&P 500), see world.py ---
    world_db_path: str = field(
        default_factory=lambda: _env("FINSENT_WORLD_DB", str(_repo_root() / "data" / "market" / "world.db"))
    )
    world_user_agent: str = field(
        default_factory=lambda: _env("FINSENT_WORLD_USER_AGENT", "finsent/1.0 (personal research project)")
    )

    # --- funds (KAP monthly portfolio reports + the public TEFAS returns page, see funds.py) ---
    funds_db_path: str = field(
        default_factory=lambda: _env("FINSENT_FUNDS_DB", str(_repo_root() / "data" / "market" / "funds.db"))
    )
    tefas_returns_url: str = field(
        default_factory=lambda: _env("FINSENT_TEFAS_RETURNS_URL", "https://www.tefas.gov.tr/tr/fon-getirileri")
    )

    # --- company financial statements (see financials.py): İş Yatırım's MaliTablo for Borsa
    # İstanbul, SEC EDGAR's XBRL company facts for US stocks. Both asked with an honest, generic
    # User-Agent; SEC's fair-access policy asks for a contact, which the owner may add here
    # (FINSENT_SEC_USER_AGENT) if SEC ever refuses the generic one. Nothing personal is sent by default.
    financials_db_path: str = field(
        default_factory=lambda: _env("FINSENT_FINANCIALS_DB", str(_repo_root() / "data" / "market" / "financials.db"))
    )
    financials_user_agent: str = field(
        default_factory=lambda: _env("FINSENT_FINANCIALS_USER_AGENT", "finsent/1.0 (personal research project)")
    )
    # seconds between two requests to İş Yatırım (its robots.txt does not invite robots to this path: stay slow)
    financials_interval_s: float = field(default_factory=lambda: float(_env("FINSENT_FINANCIALS_INTERVAL_S", "3.0")))
    sec_user_agent: str = field(
        default_factory=lambda: _env("FINSENT_SEC_USER_AGENT", "finsent/1.0 (personal research project)")
    )
    # SEC allows ten requests a second; one a second is far below that
    sec_interval_s: float = field(default_factory=lambda: float(_env("FINSENT_SEC_INTERVAL_S", "1.0")))

    # --- VİOP (Borsa İstanbul futures and options, end of day; see viop.py): the exchange's public
    # daily bulletin, one file per session, asked with an honest, generic User-Agent and kept in a
    # local store. FINSENT_VIOP_HISTORY_DAYS older sessions are asked per evening run until the
    # history is whole; FINSENT_VIOP_SINCE moves the first session (default: two years back);
    # FINSENT_VIOP_ANNOUNCE=0 leaves a new session's data version to the next job that leaves one.
    viop_db_path: str = field(default_factory=lambda: _env("FINSENT_VIOP_DB", str(_repo_root() / "data" / "market" / "viop.db")))
    viop_user_agent: str = field(default_factory=lambda: _env("FINSENT_VIOP_USER_AGENT", "finsent/1.0 (personal research project)"))
    # seconds between two requests to the exchange's site (never under two: viop.Http)
    viop_interval_s: float = field(default_factory=lambda: float(_env("FINSENT_VIOP_INTERVAL_S", "3.0")))
    viop_history_days: int = field(default_factory=lambda: int(_env("FINSENT_VIOP_HISTORY_DAYS", "20")))
    viop_since: str = field(default_factory=lambda: _env("FINSENT_VIOP_SINCE", ""))
    viop_announce: bool = field(default_factory=lambda: _env("FINSENT_VIOP_ANNOUNCE", "1") != "0")

    # --- LLM -----------------------------------------------------------------
    llm_provider: str = field(default_factory=lambda: _env("FINSENT_LLM_PROVIDER", "auto"))
    llm_model: str = field(default_factory=lambda: _env("FINSENT_LLM_MODEL", "claude-opus-5"))
    llm_effort: str = field(default_factory=lambda: _env("FINSENT_LLM_EFFORT", "low"))
    llm_max_workers: int = field(default_factory=lambda: int(_env("FINSENT_LLM_WORKERS", "4")))
    # xAI Grok: XAI_MODEL for search/insights, XAI_FAST_MODEL for bulk disclosure scoring
    xai_model: str = field(default_factory=lambda: _env("XAI_MODEL", "grok-4.7"))
    xai_fast_model: str = field(
        default_factory=lambda: _env("XAI_FAST_MODEL", "grok-4.20-0309-non-reasoning"))

    # --- social sentiment (Grok X search) ------------------------------------------
    # host_social: one discovery call ranks what X talks about most (FINSENT_SOCIAL_LIST_N stocks at
    # most; FINSENT_SOCIAL_DISCOVER=0 leaves the list to our own data), then a detailed read for the
    # first FINSENT_SOCIAL_TOP_N. FINSENT_SOCIAL_SYMBOLS names the stocks to read instead.
    # FINSENT_SOCIAL_DAILY_USD is what all X searches of a day may cost together, the page's
    # "Şimdi ara" included (the figure the API reports).
    social_symbols: str = field(default_factory=lambda: _env("FINSENT_SOCIAL_SYMBOLS", ""))
    social_top_n: int = field(default_factory=lambda: int(_env("FINSENT_SOCIAL_TOP_N", "5")))
    social_list_n: int = field(default_factory=lambda: int(_env("FINSENT_SOCIAL_LIST_N", "12")))
    social_discover: bool = field(default_factory=lambda: (_env("FINSENT_SOCIAL_DISCOVER", "1") or "1").strip().lower() not in ("0", "false", "no", "off"))
    social_daily_usd: float = field(default_factory=lambda: float(_env("FINSENT_SOCIAL_DAILY_USD", "3") or 3))
    social_lookback_days: int = field(default_factory=lambda: int(_env("FINSENT_SOCIAL_LOOKBACK_DAYS", "3")))

    # --- KAP live ---------------------------------------------------------------------
    kap_fetch_body: str = field(default_factory=lambda: _env("FINSENT_KAP_FETCH_BODY", "relevant"))
    kap_max_bodies: int = field(default_factory=lambda: int(_env("FINSENT_KAP_MAX_BODIES", "150")))

    # --- serving DB (MySQL used by the PHP app) ------------------------------
    mysql_host: str = field(default_factory=lambda: _env("MYSQL_HOST", "localhost"))
    mysql_port: int = field(default_factory=lambda: int(_env("MYSQL_PORT", "3306")))
    mysql_user: str = field(default_factory=lambda: _env("MYSQL_USER", "finsent"))
    mysql_password: str = field(default_factory=lambda: _env("MYSQL_PASSWORD", "finsent"))
    mysql_database: str = field(default_factory=lambda: _env("MYSQL_DATABASE", "finsent"))
    # A serving database reached over the internet (the always-on copy's, TiDB Cloud): TLS with the
    # certificate and the host name checked. On when MYSQL_TLS=1 or a CA file is named; the CA file
    # defaults to certifi's bundle. The session then keeps the app's clock (Istanbul) whatever the
    # server's own is; MYSQL_TIME_ZONE names another offset, or sets one without TLS.
    mysql_tls: bool = field(default_factory=lambda: (_env("MYSQL_TLS", "0") or "0").strip().lower() in ("1", "true", "yes", "on"))
    mysql_ssl_ca: str | None = field(default_factory=lambda: _env("MYSQL_SSL_CA"))
    mysql_time_zone: str | None = field(default_factory=lambda: _env("MYSQL_TIME_ZONE"))

    # --- data quality ----------------------------------------------------------
    dq_max_missing_ratio: float = field(
        default_factory=lambda: float(_env("FINSENT_DQ_MAX_MISSING_RATIO", "0.05"))
    )
    dq_min_symbols_per_day: int = field(
        default_factory=lambda: int(_env("FINSENT_DQ_MIN_SYMBOLS", "50"))
    )

    @property
    def lexicon_path(self) -> Path:
        return Path(_env("FINSENT_LEXICON", str(RESOURCES / "lexicon_tr.json")))

    @property
    def labeled_eval_path(self) -> Path:
        return Path(
            _env("FINSENT_LABELED_EVAL", str(RESOURCES / "labeled_headlines_tr.jsonl"))
        )


def get_settings() -> Settings:
    return Settings()
