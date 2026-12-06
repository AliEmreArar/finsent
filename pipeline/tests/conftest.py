import ipaddress
import os
import socket
from datetime import date

import numpy as np
import pandas as pd
import pytest

# The tests run the same in any shell. One that sourced a host's environment (scripts/server/env.sh,
# the repository's .env, the compose stack) names real things: KAP in live mode, model keys, the
# serving database, the cloud database, a lake folder. None of it reaches a test: every variable
# the pipeline reads is dropped before the first Settings() is made, and the few the tests need
# are set here. (With FINSENT_KAP_MODE=live from such a shell, test_jobs_s3 once listed two months
# of real KAP disclosures.)
ENV_PREFIXES = ("FINSENT_", "MYSQL_", "XAI_", "ANTHROPIC_", "JARVIS_", "MLFLOW_")
ENV_KEPT = ("FINSENT_KAP_SAMPLE",)              # where the sample disclosures are, when the checkout is laid out differently (a container)
for _name in [n for n in os.environ if (n.startswith(ENV_PREFIXES) or n == "AWS_ENDPOINT_URL") and n not in ENV_KEPT]:
    del os.environ[_name]
os.environ.setdefault("AWS_ACCESS_KEY_ID", "test")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test")
os.environ.setdefault("AWS_DEFAULT_REGION", "eu-central-1")
os.environ["FINSENT_LLM_PROVIDER"] = "lexicon"  # no model is asked
os.environ["FINSENT_KAP_MODE"] = "sample"       # the sample file, never kap.org.tr
# FINSENT_LAKE_DIR stays unset: the tests' lake is the in-memory object store, never a host's real folder


def local_address(address) -> bool:
    """Whether a socket address is this machine: a Unix socket path, or a loopback host."""
    if not isinstance(address, tuple):
        return True
    host = str(address[0]).strip("[]")
    if host in ("localhost", ""):
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


@pytest.fixture(autouse=True, scope="session")
def no_outside_connections():
    """No test opens a connection to anything but this machine: a source, a model or a database
    that a test forgot to replace fails at once and says so, instead of being asked for real."""
    connect, connect_ex = socket.socket.connect, socket.socket.connect_ex

    def refuse(address):
        raise AssertionError(f"a test tried to open a connection to {address!r}: replace the source, the model or the database in the test")

    def guarded(self, address, *args):
        return connect(self, address, *args) if local_address(address) else refuse(address)

    def guarded_ex(self, address, *args):
        return connect_ex(self, address, *args) if local_address(address) else refuse(address)

    socket.socket.connect, socket.socket.connect_ex = guarded, guarded_ex
    try:
        yield
    finally:
        socket.socket.connect, socket.socket.connect_ex = connect, connect_ex


def make_market(symbols=("AAA", "BBB"), start="2025-01-02", days=80, seed=0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range(start, periods=days).date
    idx = 10000 * np.cumprod(1 + rng.normal(0, 0.01, days))
    rows = []
    for s in symbols:
        close = 100 * np.cumprod(1 + rng.normal(0, 0.02, days))
        for i, d in enumerate(dates):
            hi = close[i] * (1 + abs(rng.normal(0, 0.01)))
            lo = close[i] * (1 - abs(rng.normal(0, 0.01)))
            rows.append({"symbol": s, "trade_date": d, "high": hi, "low": lo, "close": close[i],
                         "volume_try": float(rng.integers(1e6, 5e6)), "market_cap_try": 1e9,
                         "bist100": idx[i], "usd_try": 35.0})
    df = pd.DataFrame(rows)
    from finsent.market import compute_indicators
    df = compute_indicators(df)
    df = df.sort_values(["symbol", "trade_date"])
    df["open"] = df.groupby("symbol")["close"].shift(1)
    df["open_is_estimated"] = True
    df["source"] = "test"
    return df.reset_index(drop=True)


@pytest.fixture
def market_df():
    return make_market()


@pytest.fixture
def window():
    return date(2025, 1, 2), date(2025, 4, 23)
