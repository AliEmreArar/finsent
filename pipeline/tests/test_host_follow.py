"""The follow job (finsent.host_follow): when the copy is asked to trade the portfolios that follow
the model basket, the one-time token it is asked with, and what is kept of its answer. The copy is
a recorder and the database a stand-in (no network)."""
import hashlib
import json
from datetime import datetime

from finsent import host_follow as hf
from finsent import mysql_sink
from finsent.config import Settings

from .serving import Serving

DDL = """
CREATE TABLE app_settings (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE research_results (rkey TEXT PRIMARY KEY, payload TEXT);
CREATE TABLE paper_accounts (id INTEGER PRIMARY KEY, owner TEXT, model_basket INT, market TEXT, basket_signal TEXT);
"""
NOW = datetime(2026, 12, 7, 20, 15)
BASKET = {"signal": {"date": "2026-11-26", "tradable_from": "2026-11-27", "pending": False}, "basket": [{"symbol": "ASTOR"}]}
SIGNAL = {"date": "2026-11-26", "tradable": True}


def test_which_basket_can_be_followed():
    assert hf.signal_of(BASKET) == SIGNAL
    assert hf.signal_of({"signal": {"date": "2026-12-24", "tradable_from": None, "pending": True}, "basket": [{"symbol": "A"}]}) == {"date": "2026-12-24", "tradable": False}
    for nothing in (None, {}, {"signal": {"date": "soon"}, "basket": [1]}, {"signal": {"date": "2026-11-26"}, "basket": []}, []):
        assert hf.signal_of(nothing) is None


def test_the_copy_is_asked_only_when_a_portfolio_is_behind():
    assert hf.due(None, 3, 3, {})[:1] == (False,)
    assert hf.due({"date": "2026-12-24", "tradable": False}, 3, 3, {})[0] is False            # the signal day itself
    assert hf.due(SIGNAL, 0, 0, {}) == (False, "no portfolio follows the model basket", "nobody")
    go, why, settled = hf.due(SIGNAL, 3, 0, {})
    assert (go, settled) == (False, "unchanged") and why.startswith("every following portfolio is at the basket")
    go, why, settled = hf.due(SIGNAL, 3, 2, {"signal": "2026-11-26"})                          # one began to follow since, or was reset
    assert go is True and why.startswith("2 of 3") and settled is None
    # the database could not count (no basket_signal column yet): the signal day decides
    assert hf.due(SIGNAL, None, None, {})[0] is True
    assert hf.due(SIGNAL, None, None, {"signal": "2026-10-28"})[0] is True
    assert hf.due(SIGNAL, None, None, {"signal": "2026-11-26"})[:2] == (False, "followed already: the basket of 2026-11-26")


def test_the_token_row_holds_a_hash_and_an_end_never_the_token():
    row = json.loads(hf.token_row("ab" * 32, 1796550000))
    assert row == {"hash": hashlib.sha256(("ab" * 32).encode()).hexdigest(), "purpose": "basket-follow", "until": 1796550000}
    assert "ab" * 32 not in hf.token_row("ab" * 32, 1)
    assert hf.TOKEN_SECONDS <= 600                                                            # the copy refuses an end further ahead


def test_where_the_copy_is():
    cloud_copy = "https://finsent-abcd.onrender.com"
    assert hf.copy_address("cloud", None, cloud_copy) == (cloud_copy, None)
    assert hf.copy_address("cloud", cloud_copy + "/", "https://other.example") == (cloud_copy, None)
    assert hf.copy_address("cloud", None, None)[0] is None
    # at home: never the always-on copy (it reads another database), only a copy on this machine that is named
    assert hf.copy_address("local", cloud_copy, cloud_copy) == (None, "the target is not the cloud database")
    assert hf.copy_address("local", None, "http://localhost:8080")[0] is None
    assert hf.copy_address("local", "http://localhost:8080", None) == ("http://localhost:8080", None)


def test_a_sleeping_copy_is_asked_again_and_an_answer_ends_the_asking():
    answers = [(503, None), (200, None), (200, {"status": "applied"}), (200, {"status": "x"})]
    calls, waits = [], []

    def post(url, headers, payload):
        calls.append((url, headers["X-FinSent-Job"], headers["User-Agent"]))
        return answers[len(calls) - 1]

    assert hf.ask("https://c.example", "t" * 64, post, waits.append) == (200, {"status": "applied"})
    assert len(calls) == 3 and waits == [hf.WAKE_WAIT] * 2
    assert calls[0] == ("https://c.example/api/jobs/basket-follow", "t" * 64, "finsent/1.0 (personal research project)")
    calls.clear()
    assert hf.ask("https://c.example", "t" * 64, lambda *a: (calls.append(a), (403, {"error": "forbidden"}))[1], waits.append) == (403, {"error": "forbidden"})
    assert len(calls) == 1                                                                    # the copy itself answered: the token is spent
    calls.clear()
    assert hf.ask("https://c.example", "t" * 64, lambda *a: (calls.append(a), (0, None))[1], lambda s: None, tries=3) == (0, None)
    assert len(calls) == 3


def test_only_status_and_counts_are_kept_of_the_answer():
    kept = hf.counts({"status": "applied", "signal": "2026-11-26", "following": 3, "applied": 2, "already": 1, "failed": 0, "orders": 40,
                      "left_out": "7", "locked": True, "names": ["x"], "error": "y"})
    assert kept == {"status": "applied", "signal": "2026-11-26", "following": 3, "applied": 2, "already": 1, "failed": 0, "orders": 40,
                    "left_out": 0, "locked": 0}


class Copy:
    """The always-on copy as the job sees it: it checks the token against the row in the database, removes the row, answers."""

    def __init__(self, db: Serving, answer: tuple[int, dict | None]):
        self.db, self.answer, self.seen = db, answer, []

    def __call__(self, url, headers, payload):
        row = self.db.db.execute("SELECT v FROM app_settings WHERE k = 'job_token'").fetchone()
        self.seen.append({"url": url, "row": json.loads(row[0]) if row else None, "token": headers["X-FinSent-Job"]})
        if self.answer[0] == 200:
            self.db.db.execute("DELETE FROM app_settings WHERE k = 'job_token'")
        return self.answer


def serving(monkeypatch, accounts=(), basket=BASKET) -> Serving:
    db = Serving(DDL)
    db.db.create_function("UNIX_TIMESTAMP", 0, lambda: 1796550000)
    if basket is not None:
        db.db.execute("INSERT INTO research_results VALUES ('model_basket', ?)", (json.dumps(basket),))
    for i, signal in enumerate(accounts, 1):
        db.db.execute("INSERT INTO paper_accounts VALUES (?, '', 1, 'bist', ?)", (i, signal))
    db.db.execute("INSERT INTO paper_accounts VALUES (90, '', 0, 'bist', NULL), (91, '', 1, 'crypto', NULL)")       # not followers of the basket
    db.db.commit()
    monkeypatch.setattr(mysql_sink, "connect", db.connect)
    monkeypatch.setenv("FINSENT_TARGET", "cloud")
    monkeypatch.setenv("FINSENT_CLOUD_URL", "https://finsent-abcd.onrender.com")
    return db


def setting(db: Serving, key: str):
    row = db.db.execute("SELECT v FROM app_settings WHERE k = ?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def test_a_run_mints_a_token_asks_once_and_keeps_the_counts(monkeypatch):
    db = serving(monkeypatch, accounts=(None, "2026-10-28", "2026-11-26"))
    copy = Copy(db, (200, {"status": "applied", "signal": "2026-11-26", "following": 3, "applied": 2, "already": 1, "failed": 0, "orders": 31,
                           "left_out": 1, "locked": 0}))
    out = hf.run(Settings(), NOW, post=copy, wait=lambda s: None)
    assert out["ok"] is True and (out["status"], out["applied"], out["orders"], out["signal"]) == ("applied", 2, 31, "2026-11-26")
    assert out["why"].startswith("2 of 3 following portfolios")
    [seen] = copy.seen
    assert seen["url"] == "https://finsent-abcd.onrender.com/api/jobs/basket-follow"
    assert seen["row"] == {"hash": hashlib.sha256(seen["token"].encode()).hexdigest(), "purpose": "basket-follow", "until": 1796550000 + hf.TOKEN_SECONDS}
    assert len(seen["token"]) == 64 and setting(db, "job_token") is None
    assert setting(db, "basket_follow") == {"status": "applied", "signal": "2026-11-26", "following": 3, "applied": 2, "already": 1, "failed": 0,
                                            "orders": 31, "left_out": 1, "locked": 0, "at": "2026-12-07 20:15:00"}
    assert seen["token"] not in json.dumps(out)


def test_nothing_is_asked_when_nothing_is_owed(monkeypatch):
    never = Copy(None, (500, None))
    # every follower is at the signal: settled without a request, and kept once for the freshness view
    db = serving(monkeypatch, accounts=("2026-11-26", "2026-11-26"))
    out = hf.run(Settings(), NOW, post=never)
    assert out == {"ok": True, "skipped": "every following portfolio is at the basket of 2026-11-26", "signal": "2026-11-26"}
    assert setting(db, "basket_follow") == {"status": "unchanged", "signal": "2026-11-26", "following": 2, "at": "2026-12-07 20:15:00"}
    assert setting(db, "job_token") is None
    # nobody follows
    db = serving(monkeypatch)
    assert hf.run(Settings(), NOW, post=never)["skipped"] == "no portfolio follows the model basket"
    assert setting(db, "basket_follow")["status"] == "nobody"
    # the signal day itself
    db = serving(monkeypatch, accounts=(None,), basket={"signal": {"date": "2026-12-07", "tradable_from": None, "pending": True}, "basket": [{"symbol": "A"}]})
    assert hf.run(Settings(), NOW, post=never)["skipped"].startswith("traded from the next session on")
    assert setting(db, "basket_follow") is None
    # no basket; and a target that is not the cloud database
    serving(monkeypatch, accounts=(None,), basket=None)
    assert hf.run(Settings(), NOW, post=never) == {"ok": True, "skipped": "no model basket yet"}
    serving(monkeypatch, accounts=(None,))
    monkeypatch.setenv("FINSENT_TARGET", "local")
    assert hf.run(Settings(), NOW, post=never) == {"ok": True, "skipped": "the target is not the cloud database"}
    assert never.seen == []


def test_a_refusal_or_silence_is_an_error_and_the_token_row_is_removed(monkeypatch):
    for answer, key, words in (((403, {"error": "forbidden"}), "error", "refused the token"), ((404, {"error": "not found"}), "error", "does not know"),
                               ((429, {"error": "x"}), "stopped", "closed for the hour"), ((503, None), "error", "did not answer"),
                               ((200, {"status": "partial", "signal": "2026-11-26", "following": 1, "failed": 1}), "status", "partial")):
        db = serving(monkeypatch, accounts=(None,))
        copy = Copy(db, answer)
        out = hf.run(Settings(), NOW, post=copy, wait=lambda s: None)
        assert out["ok"] is False and words in out[key], (answer, out)
        assert setting(db, "job_token") is None, answer                      # what the copy did not remove, the job removes
        assert (setting(db, "basket_follow") is None) == (answer[0] != 200)
