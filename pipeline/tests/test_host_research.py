"""The model jobs of the always-on host (host_research) and what they stand on: model files
written whole or not at all, models that are never replaced by worse ones, score days sent only
when they differ, gold's series without yfinance, BIST-only prices for the KAP topic study."""
import inspect
import json
import runpy
from contextlib import contextmanager
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest

from finsent import alpha, forecast, forecast3, gold_forecast as gf, host, host_research as hr, kap_topics as kt, model_files, mysql_sink, pattern_track as ptk
from finsent.config import get_settings

DAY = date(2026, 12, 4)                    # a Friday
NOW = datetime(2026, 12, 4, 18, 58)


# --------------------------------------------------------------------------- model files
def test_a_save_that_fails_leaves_the_file_of_the_run_before(tmp_path, monkeypatch):
    import joblib

    path = tmp_path / "m.joblib"
    model_files.dump({"v": 1}, path)
    assert model_files.load(path) == {"v": 1}

    def cut_short(obj, target):
        open(target, "wb").write(b"\x80\x04")           # what a dump that raised halfway left behind before
        raise RuntimeError("cannot pickle")

    monkeypatch.setattr(joblib, "dump", cut_short)
    with pytest.raises(RuntimeError):
        model_files.dump({"v": 2}, path)
    monkeypatch.undo()
    assert model_files.load(path) == {"v": 1} and list(tmp_path.iterdir()) == [path]      # the old file whole, no part file left


def test_a_file_cut_short_counts_as_missing(tmp_path):
    path = tmp_path / "forecast_v2.joblib"
    assert model_files.load(path) is None
    path.write_bytes(b"\x80\x04")
    assert model_files.load(path) is None and forecast.load_models(path) is None
    model_files.write_json(tmp_path / "s.json", {"1": {"coverage_90": 0.9}}, indent=1)
    assert model_files.read_json(tmp_path / "s.json") == {"1": {"coverage_90": 0.9}}
    (tmp_path / "s.json").write_text("{")
    assert model_files.read_json(tmp_path / "s.json") is None


# --------------------------------------------------------------------------- the direction models
def _models(as_of="2026-11-27", auc=0.54, n=150_000):
    metric = {"auc": auc, "n_test": n}
    return {"as_of": as_of, "models": {t: {h: object() for h in forecast.HORIZONS} for t in forecast.TARGETS},
            "metrics": {t: {h: dict(metric) for h in forecast.HORIZONS} for t in forecast.TARGETS}}


def test_saved_models_are_never_replaced_by_worse_or_empty_ones(tmp_path, monkeypatch):
    saved = []
    monkeypatch.setattr(model_files, "dump", lambda obj, path: saved.append(obj["as_of"]))
    old = _models()
    assert forecast.worse(_models("2026-12-04"), old) is None
    assert forecast.worse(_models("2026-12-04"), None) is None                          # a first model has nothing to be compared with
    assert "not complete" in forecast.worse({"as_of": "2026-12-04", "models": {}, "metrics": {}}, old)
    assert "not complete" in forecast.worse({}, None)
    assert "trained on 2026-11-20" in forecast.worse(_models("2026-11-20"), old)
    assert "cut short" in forecast.worse(_models("2026-12-04", n=60_000), old)
    assert "AUC" in forecast.worse(_models("2026-12-04", auc=0.50), old)
    assert forecast.worse(_models("2026-12-04", auc=0.525), old) is None               # a week's ordinary movement
    path = tmp_path / "forecast_v2.joblib"
    assert forecast.save_models(_models("2026-12-04", auc=0.50), path, old) and saved == []
    assert forecast.save_models(_models("2026-12-04", auc=0.50), path, old, force=True) is None and saved == ["2026-12-04"]
    assert forecast.save_models({}, path, old, force=True) and saved == ["2026-12-04"]  # force never writes an empty set
    assert forecast.save_models(_models("2026-12-11"), path, old) is None and saved[-1] == "2026-12-11"


def test_the_models_age_is_counted_from_the_day_they_were_trained_on():
    assert forecast.model_age_days(_models("2026-11-06"), date(2026, 12, 4)) == 28      # whatever the file's own date says
    assert forecast.model_age_days(_models("2026-12-04"), date(2026, 12, 4)) == 0


def test_run_as_a_module_the_work_is_done_by_the_packages_copy(monkeypatch):
    called = []
    monkeypatch.setattr(forecast, "_main", lambda: called.append(forecast.CalibratedModel))
    runpy.run_module("finsent.forecast", run_name="__main__")
    assert called == [forecast.CalibratedModel]         # the class a model is pickled with is the package's, so saving works


def test_old_forecasts_are_removed_by_key_in_small_pieces(monkeypatch):
    seen = []

    class Cur:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, sql, args):
            seen.append((sql, args))
            return 500 if len(seen) == 1 else 3             # the first piece was full: asked again

    class Conn:
        commits = 0
        def cursor(self): return Cur()
        def commit(self): Conn.commits += 1

    @contextmanager
    def connect(settings):
        yield Conn()

    monkeypatch.setattr(mysql_sink, "connect", connect)
    symbols = [f"S{i:03d}" for i in range(150)]
    assert forecast.prune(None, symbols, date(2026, 11, 4)) == 500 + 3 + 3
    assert len(seen) == 3 and all("WHERE symbol IN (" in sql and "AND as_of < %s LIMIT 500" in sql for sql, _ in seen)
    assert seen[0][1] == (*symbols[:100], date(2026, 11, 4)) and seen[2][1] == (*symbols[100:], date(2026, 11, 4))
    assert Conn.commits >= 3
    assert forecast.prune(None, [], date(2026, 11, 4)) == 506 - 506          # no symbol, no statement


# --------------------------------------------------------------------------- the model basket's scores
def test_only_the_score_days_that_differ_are_sent():
    d1, d2, d3 = date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)
    mine = alpha.day_sums([(d1, 200, 1.5, 100.5, 20100.0), (d2, 200, 1.25, 100.5, 20100.0), (d3, 200, 0.75, 100.5, 20100.0)])
    theirs = alpha.day_sums([(d1, 200, 1.5 + 1e-9, 100.5, 20100), (d2, 200, 1.26, 100.5, 20100)])
    assert alpha.days_to_send(mine, theirs) == [d2, d3]                      # a changed day and the new day; the equal one stays
    assert alpha.days_to_send(mine, {}) == [d1, d2, d3]
    assert alpha.days_to_send(mine, alpha.day_sums([(d1, 199, 1.5, 100.5, 20100), (d2, 200, 1.25, 100.5, None), (d3, 200, 0.75, 100.5, 20100)])) == [d1, d2]


def test_the_daily_run_never_counts_the_score_table():
    src = inspect.getsource(alpha.run)
    assert "COUNT(*) FROM model_scores\"" not in src and "SELECT 1 FROM model_scores LIMIT 1" in src
    assert "WHERE trade_date >= %s GROUP BY trade_date" in src              # the comparison is a range of the day index


# --------------------------------------------------------------------------- gold
class _Http:
    def __init__(self):
        self.asked = []


def _series(n=5000, end="2026-12-04", level=100.0):
    idx = pd.bdate_range(end=end, periods=n)
    return pd.Series(level + np.arange(n) * 0.01, index=idx)


def test_gold_reads_what_is_stored_and_asks_only_for_the_rest(monkeypatch):
    asked = []
    monkeypatch.setattr(gf, "_stored", lambda conn: {"GOLD": _series(), "SILVER": _series(level=20), "USDTRY": _series(level=30)})
    monkeypatch.setattr(gf, "_local", lambda settings: {"SPX": _series(level=5000)})
    monkeypatch.setattr(gf, "_ask", lambda http, ticker, now: asked.append(ticker) or _series(level=50))
    raw = gf.download(get_settings(), conn=object(), http=_Http(), now=datetime(2026, 12, 5, 6, 0, tzinfo=timezone.utc))
    assert asked == ["DX-Y.NYB", "^TNX", "^VIX", "CL=F", "HG=F"] and raw.attrs["asked"] == ["DXY", "US10Y", "VIX", "OIL", "COPPER"]
    assert list(raw.columns) == list(gf.TICKERS) and raw.index[-1] == pd.Timestamp("2026-12-04")
    # without the serving database, or with a local store that stopped being kept up, the source is asked instead
    asked.clear()
    monkeypatch.setattr(gf, "_local", lambda settings: {"SPX": _series(end="2026-11-02", level=5000)})
    raw = gf.download(get_settings(), conn=None, http=_Http(), now=datetime(2026, 12, 5, 6, 0, tzinfo=timezone.utc))
    assert len(asked) == 9 and raw.attrs["asked"] == list(gf.TICKERS)


def test_gold_bars_are_asked_through_the_projects_own_client():
    src = inspect.getsource(gf)
    assert "import yfinance" not in src and "yf." not in src
    closes = gf._closes([("2026-12-04", 3783.3), ("2026-12-05", 3790.0), ("2026-12-07", None), (date(2026, 12, 3), 3770.5)])
    assert list(closes.index.strftime("%Y-%m-%d")) == ["2026-12-03", "2026-12-04"]       # a Saturday-dated bar and an empty one are left out


def test_the_gold_study_is_redone_when_it_is_missing_incomplete_or_a_week_behind():
    whole = {t: {} for t in gf.TARGETS}
    assert gf.study_stale({}, DAY) and gf.study_stale(None, DAY)
    assert "target" in gf.study_stale({"XAUUSD": {}, "ALTIN": {}, "as_of": "2026-12-03"}, DAY)       # the release's file: two of four
    assert "which day" in gf.study_stale(whole, DAY)
    assert gf.study_stale(whole | {"as_of": "2026-11-27"}, DAY) == "the study reaches 2026-11-27"
    assert gf.study_stale(whole | {"as_of": "2026-11-30"}, DAY) is None


# --------------------------------------------------------------------------- the KAP topic study
def test_topic_prices_are_borsa_istanbuls_only(monkeypatch):
    from finsent import market, world

    local = pd.DataFrame({"symbol": ["THYAO"], "trade_date": [DAY], "close": [317.25], "bist100": [10000.0], "volume_try": [1.0]})
    monkeypatch.setattr(market, "extract_market", lambda s, a, b, symbols=None: local)
    m = kt.bist_prices(None, conn=None, since=date(2020, 11, 5))             # the local stores: the serving table is not asked at all
    assert list(m.columns) == ["symbol", "trade_date", "close", "bist100"] and list(m["symbol"]) == ["THYAO"]

    # a machine without the price files: the serving table, one read per BIST source, never "every row that is not an instrument"
    def no_files(s, a, b, symbols=None):
        raise FileNotFoundError("bist_model_ready.db")

    asked = []
    monkeypatch.setattr(market, "extract_market", no_files)
    monkeypatch.setattr(world, "bist_sources", lambda conn: ["sqlite", "yahoo"])
    monkeypatch.setattr(pd, "read_sql_query", lambda sql, conn, params=None: asked.append((sql, params)) or local[["symbol", "trade_date", "close", "bist100"]])
    m = kt.bist_prices(None, conn=object(), since=date(2020, 11, 5))
    assert [p[0] for _, p in asked] == ["sqlite", "yahoo"] and all("source = %s" in sql and "<>" not in sql for sql, _ in asked) and len(m) == 2
    assert "source <> 'instrument'" not in inspect.getsource(kt.load_mysql)


def test_a_thin_topic_study_does_not_replace_the_stored_one(monkeypatch):
    written = []

    class Cur:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, sql, args=()): written.append(sql)

    class Conn:
        def cursor(self): return Cur()

    @contextmanager
    def connect(settings):
        yield Conn()

    monkeypatch.setattr(mysql_sink, "connect", connect)
    monkeypatch.setattr(kt, "load_mysql", lambda s: ())
    monkeypatch.setattr(kt, "stored", lambda conn: {"n_events": 85_041, "prices": "bist", "age_hours": 200})
    monkeypatch.setattr(kt, "study", lambda *a: {"n_events": 40_000, "rows": [], "period": None})
    with pytest.raises(RuntimeError, match="not written"):
        kt.run(None)
    assert written == []
    monkeypatch.setattr(kt, "study", lambda *a: {"n_events": 85_300, "rows": [], "period": None})
    assert kt.run(None)["events"] == 85_300 and len(written) == 1 and "REPLACE INTO research_results" in written[0]
    assert '"prices": "bist"' in json.dumps({"prices": kt.PRICES})


# --------------------------------------------------------------------------- the jobs
@pytest.fixture
def night(monkeypatch):
    """The research job with its pieces replaced: what ran, in order."""
    ran: list = []
    state = {"forecasts": False, "basket": False, "sessions": {DAY}, "session_today": True}
    monkeypatch.setattr(host, "stored_sessions", lambda s, since: {d for d in state["sessions"] if d >= since})
    monkeypatch.setattr(hr, "forecasts_there", lambda s, day: state["forecasts"])
    monkeypatch.setattr(hr, "basket_there", lambda s, day: state["basket"])
    monkeypatch.setattr(forecast3, "run", lambda s, as_of, refresh_evidence=False: ran.append(("forecast", str(as_of), refresh_evidence)) or
                        {"as_of": str(as_of), "symbols": 628, "ranges": 628, "new_models": False, "evidence_as_of": "2026-11-27",
                         "ic": {"20": {"recent": 0.1}}, "rows": [], "written": ["THYAO", "GARAN"]})
    monkeypatch.setattr(alpha, "run", lambda s, as_of: ran.append(("basket", str(as_of))) or
                        {"as_of": str(as_of), "scores_written": 200, "signal": {"date": "2026-11-26", "next_date": "2026-12-24"}, "basket": ["A"] * 20, "excess_t": 3.79})
    monkeypatch.setattr(forecast, "prune", lambda s, symbols, before: ran.append(("prune", tuple(symbols), str(before))) or 2)
    monkeypatch.setattr(host, "mark_pending", lambda where, reason: ran.append(("pending", reason)) or "state/pending/x.json")
    monkeypatch.setattr(host, "is_session", lambda s, day, now, conn=None: (state["session_today"], "the delayed quotes"))

    @contextmanager
    def connect(settings):
        yield object()

    monkeypatch.setattr(mysql_sink, "connect", connect)
    return ran, state


def test_the_night_writes_the_forecast_then_the_basket_owes_a_version_and_prunes(night):
    ran, state = night
    out = hr.nightly(None, NOW)
    assert [r[0] for r in ran] == ["forecast", "basket", "pending", "prune"]
    assert ran[0] == ("forecast", "2026-12-04", False)                       # the kept evidence: nothing recomputed on an ordinary night
    assert ran[2] == ("pending", "research") and ran[3] == ("prune", ("THYAO", "GARAN"), "2026-11-04")
    assert out["ok"] and out["day"] == "2026-12-04" and out["wrote"] == ["forecasts", "model basket"]
    assert out["forecast"]["symbols"] == 628 and "rows" not in out["forecast"] and "_written" not in out["forecast"]
    assert out["forecast"]["ic_20d"] == {"recent": 0.1} and out["forecast"]["trained"] is False
    assert out["basket"]["signal"] == "2026-11-26" and out["basket"]["stocks"] == 20 and out["prune"]["removed"] == 2
    json.dumps(out)                                                           # one small object: a log line, a status file


def test_a_day_that_has_everything_is_a_run_that_writes_nothing(night):
    ran, state = night
    state.update(forecasts=True, basket=True)
    out = hr.nightly(None, NOW)
    assert ran == [] and out["ok"] and out["wrote"] == []
    assert out["forecast"]["skipped"] == "2026-12-04 has its forecasts already" and "already" in out["basket"]["skipped"]
    assert "pending" not in out and "prune" not in out


def test_a_part_that_fails_does_not_stop_the_night(night, monkeypatch):
    ran, state = night

    def broken(s, as_of, refresh_evidence=False):
        raise RuntimeError("no price file")

    monkeypatch.setattr(forecast3, "run", broken)
    out = hr.nightly(None, NOW)
    assert [r[0] for r in ran] == ["basket", "pending"]                      # the basket is still made and announced; nothing to prune
    assert out["ok"] is False and "no price file" in out["forecast"]["error"] and out["wrote"] == ["model basket"]
    assert host.finished_today({"start": "2026-12-04 18:58:00", "result": "failed", "exit": 2, "summary": out}, DAY) is False     # the second crontab line tries again


def test_a_session_whose_bars_have_not_arrived_is_owed_a_second_try(night):
    ran, state = night
    state.update(sessions={date(2026, 12, 3)}, forecasts=True, basket=True)
    out = hr.nightly(None, NOW)                                               # Friday evening, the stores end on Thursday
    assert out["day"] == "2026-12-03" and out["ok"] is False and "not in the local price stores yet" in out["owed"]
    assert host.finished_today({"start": "2026-12-04 18:58:00", "result": "failed", "exit": 2, "summary": out}, DAY) is False
    # a holiday, a weekend, or a run before the close: nothing is owed
    state["session_today"] = False
    assert hr.nightly(None, NOW)["ok"] is True
    state["session_today"] = True
    assert hr.nightly(None, datetime(2026, 12, 5, 12, 0))["ok"] is True and hr.nightly(None, datetime(2026, 12, 4, 11, 0))["ok"] is True
    state["sessions"] = set()
    assert "no whole session" in hr.nightly(None, NOW)["error"]


def test_a_retrain_night_recomputes_the_evidence(night):
    ran, state = night
    out = hr.forecast_step(None, DAY, retrain=True)
    assert ran == [("forecast", "2026-12-04", True)] and out["wrote"]


def test_gold_asks_nobody_when_the_day_has_its_forecasts(monkeypatch):
    monkeypatch.setattr(hr, "_gold_days", lambda s: (DAY, {t: DAY for t in gf.TARGETS}))
    monkeypatch.setattr(hr, "_gold_series", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no request for a day that is done")))
    assert hr.gold(None, NOW) == {"ok": True, "day": "2026-12-04", "skipped": "2026-12-04 has its forecasts already"}
    monkeypatch.setattr(hr, "_gold_days", lambda s: (None, {}))
    assert "daily-instrument first" in hr.gold(None, NOW)["error"]


def test_gold_writes_the_day_with_the_study_it_has_when_the_new_one_fails(monkeypatch):
    ran = []
    raw = pd.DataFrame({"GOLD": [1.0, 2.0]}, index=pd.to_datetime(["2026-12-03", "2026-12-04"]))
    monkeypatch.setattr(hr, "_gold_days", lambda s: (DAY, {t: date(2026, 12, 3) for t in gf.TARGETS}))
    monkeypatch.setattr(hr, "_gold_series", lambda s, now, day=None: (raw, ["DXY", "US10Y", "VIX", "OIL", "COPPER"]))
    monkeypatch.setattr(gf, "load_study", lambda: {"XAUUSD": {"old": 1}})
    monkeypatch.setattr(gf, "research", lambda raw: (_ for _ in ()).throw(RuntimeError("study failed")))
    monkeypatch.setattr(gf, "run", lambda study, raw, settings: ran.append(("run", study)) or {"written": list(gf.TARGETS), "as_of": "2026-12-04"})
    monkeypatch.setattr(host, "mark_pending", lambda where, reason: ran.append(("pending", reason)) or "k")
    monkeypatch.setattr(forecast, "prune", lambda s, symbols, before: ran.append(("prune", tuple(symbols), str(before))) or 4)
    out = hr.gold(None, NOW)
    assert out["ok"] is False and "study failed" in out["study"]["error"]
    assert ran == [("run", {"XAUUSD": {"old": 1}}), ("pending", "gold"), ("prune", tuple(gf.TARGETS), "2026-11-04")]
    assert out["forecast"]["written"] == list(gf.TARGETS) and out["asked"] == ["DXY", "US10Y", "VIX", "OIL", "COPPER"]


def test_the_weekly_parts_are_independent_and_skip_what_is_done(monkeypatch, tmp_path):
    ran = []
    monkeypatch.setattr(host, "stored_sessions", lambda s, since: {DAY})
    monkeypatch.setattr(forecast, "model_path", lambda s: tmp_path / "forecast_v2.joblib")
    model_files.write_json(tmp_path / "forecast_v3.json", {"evidence_as_of": "2026-11-27"})

    def train(s, as_of, write=True, refresh_evidence=False):
        raise MemoryError("3 GB were not there")

    monkeypatch.setattr(forecast3, "run", train)
    monkeypatch.setattr(forecast, "range_study", lambda s, day: ran.append("ranges") or {"as_of": str(day), "coverage_90": {"1": 0.89}})
    monkeypatch.setattr(hr, "_weekly_gold", lambda s, now, force=False: {"skipped": "the gold job keeps it (reaches 2026-12-04)"})
    monkeypatch.setattr(kt, "stored", lambda conn: {"n_events": 85_041, "prices": None, "age_hours": 5})      # young, but made from every market's rows
    monkeypatch.setattr(kt, "run", lambda s: ran.append("topics") or {"rows": 87, "events": 85_041, "period": ["2021-01-04", "2026-12-04"]})
    monkeypatch.setattr(ptk, "stored", lambda conn: None)                                                  # never computed
    monkeypatch.setattr(ptk, "run", lambda s, force=False: ran.append("track") or {"signals": 68_795, "patterns": 15})
    monkeypatch.setattr(host, "mark_pending", lambda where, reason: ran.append(("pending", reason)) or "k")

    @contextmanager
    def connect(settings):
        yield object()

    monkeypatch.setattr(mysql_sink, "connect", connect)
    out = hr.weekly(None, datetime(2026, 12, 5, 4, 30))
    assert out["ok"] is False and "MemoryError" in out["models"]["error"]                # the training failed ...
    assert ran == ["ranges", "topics", "track", ("pending", "research-weekly")]          # ... and the rest was done
    assert out["kap_topics"]["rows"] == 87 and out["gold_study"]["skipped"]
    # a second run the same week: nothing left to do
    ran.clear()
    model_files.write_json(tmp_path / "forecast_v3.json", {"evidence_as_of": "2026-12-04"})
    model_files.write_json(forecast.range_study_path(None), {"as_of": "2026-12-04", "1": {"coverage_90": 0.89}})
    monkeypatch.setattr(kt, "stored", lambda conn: {"n_events": 85_041, "prices": "bist", "age_hours": 5})
    monkeypatch.setattr(ptk, "stored", lambda conn: {"n_signals": 68_795, "age_hours": 5})
    out = hr.weekly(None, datetime(2026, 12, 5, 4, 30))
    assert out["ok"] and ran == [] and all("skipped" in out[k] for k in ("models", "ranges", "gold_study", "kap_topics", "pattern_track")) and "pending" not in out


def test_the_dispatcher_knows_the_three_jobs():
    assert host.MODULE_JOBS["research"] == ("host_research", "nightly")
    assert host.MODULE_JOBS["research-weekly"] == ("host_research", "weekly")
    assert host.MODULE_JOBS["gold"] == ("host_research", "gold")
    for name in ("nightly", "weekly", "gold"):
        assert list(inspect.signature(getattr(hr, name)).parameters)[:2] == ["settings", "now"]


def test_a_study_made_by_hand_days_before_the_weekly_run_is_redone(monkeypatch):
    """Made on Saturday 6 Dec at 14:44, it was 134 hours old at the next Saturday's 04:30 run and
    skipped (the rule was six days): two weeks old by the run after."""
    monkeypatch.setattr(kt, "stored", lambda conn: {"n_events": 85_041, "prices": kt.PRICES, "age_hours": 134})
    monkeypatch.setattr(kt, "run", lambda s: {"rows": 87})

    @contextmanager
    def connect(settings):
        yield object()

    monkeypatch.setattr(mysql_sink, "connect", connect)
    assert hr._topics(None) == {"wrote": True, "rows": 87}
    monkeypatch.setattr(kt, "stored", lambda conn: {"n_events": 85_041, "prices": kt.PRICES, "age_hours": 5})
    assert "skipped" in hr._topics(None)                                                  # a second run the same day still skips it
