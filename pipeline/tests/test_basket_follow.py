from datetime import date

from finsent import basket_follow as bf
from finsent import jobs


def account(value=100_000.0, positions=(), trades=()):
    return {"value": value, "positions": [dict(p) for p in positions], "trades": [dict(t) for t in trades]}


def pos(symbol, shares, price):
    return {"symbol": symbol, "shares": shares, "price": price, "value": shares * price}


BASKET = ["AAA", "BBB", "CCC", "DDD"]
PRICES = {"AAA": 10.0, "BBB": 20.0, "CCC": 50.0, "DDD": 100.0}


def test_an_empty_account_buys_equal_weights_and_keeps_a_cash_buffer():
    o = bf.plan_orders(account(), BASKET, PRICES)
    assert not o["sells"] and [b["symbol"] for b in o["buys"]] == BASKET
    assert all(abs(b["amount"] - 100_000 * (1 - bf.CASH_BUFFER) / 4) < 0.01 for b in o["buys"])


def test_rebalance_sells_what_left_and_trims_what_grew():
    held = [pos("AAA", 6000, 10.0), pos("ZZZ", 100, 100.0), pos("BBB", 1200, 20.0)]      # 60k + 10k + 24k, 6k cash
    o = bf.plan_orders(account(100_000.0, held), BASKET, PRICES)
    sells = {s["symbol"]: s for s in o["sells"]}
    assert sells["ZZZ"]["shares"] == 100 and sells["ZZZ"]["reason"] == "sepetten çıktı"
    assert sells["AAA"]["shares"] == int((60_000 - 24_875) // 10)                       # down to the equal weight
    assert "BBB" not in sells and all(b["symbol"] in ("CCC", "DDD") for b in o["buys"])   # 24.0k vs 24.9k: within tolerance


def test_price_limit_locks_are_respected():
    held = [pos("ZZZ", 100, 100.0)]
    o = bf.plan_orders(account(100_000.0, held), BASKET, PRICES, {"up": ["AAA"], "down": ["ZZZ"]})
    assert not o["sells"]                                                    # locked limit-down: cannot be sold
    assert "AAA" not in [b["symbol"] for b in o["buys"]]                     # locked limit-up: cannot be bought
    assert {s["symbol"] for s in o["skipped"]} == {"AAA", "ZZZ"}


class Http:
    def __init__(self, acc):
        self.acc, self.posted = acc, []

    def get(self, url, timeout=0):
        acc = self.acc

        class R:
            status_code = 200

            def json(self):
                return acc
        return R()

    def post(self, url, json=None, timeout=0):
        self.posted.append(json)

        class R:
            ok = True
        return R()


def plan(pending=False):
    return {"signal": {"date": "2026-11-26", "pending": pending, "tradable_from": None if pending else "2026-11-27"},
            "basket": [{"symbol": s, "close": PRICES[s]} for s in BASKET], "locks": {"up": [], "down": []}}


def test_no_orders_on_the_signal_day_itself():
    http = Http(account())
    assert bf.follow_account(http, "http://x", 1, plan(pending=True))["status"] == "pending"
    assert not http.posted


def test_a_signal_is_applied_once_and_orders_carry_its_tag():
    http = Http(account())
    out = bf.follow_account(http, "http://x", 1, plan())
    assert out["status"] == "applied" and out["placed"] == 4
    assert all("[sinyal 2026-11-26]" in o["note"] and o["note"].startswith("Model sepeti:") for o in http.posted)
    done = Http(account(trades=[{"note": http.posted[0]["note"]}]))
    assert bf.follow_account(done, "http://x", 1, plan())["status"] == "already_applied"
    assert not done.posted


def test_catch_up_windows_are_contiguous_and_never_span_a_day_without_data():
    days = [date(2026, 11, d) for d in (10, 11, 12, 13, 16, 17, 18, 19, 20, 23, 24, 25, 26, 27)]
    assert jobs.catch_up_windows(days, set(), max_len=14) == [(date(2026, 11, 10), date(2026, 11, 23)),
                                                              (date(2026, 11, 24), date(2026, 11, 27))]
    assert jobs.catch_up_windows(days, set(), max_len=30) == [(date(2026, 11, 10), date(2026, 11, 27))]
    hole = {date(2026, 11, 18)}                                               # e.g. a holiday missing from the calendar
    w = jobs.catch_up_windows([d for d in days if d not in hole], hole, max_len=30)
    assert w == [(date(2026, 11, 10), date(2026, 11, 17)), (date(2026, 11, 19), date(2026, 11, 27))]
    assert jobs.catch_up_windows([], set()) == []
