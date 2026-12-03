"""Paper portfolios that follow the model basket (``paper_accounts.model_basket``).

The basket is chosen on a signal day (every 20th session, see ``alpha.signal_days``) from that
evening's model scores. It is traded at the close of a *later* session - never on the signal day
itself - which is the rule the evidence in ``alpha`` was measured under. So a run:

  * does nothing on the signal day (the basket is "pending");
  * on the first run after it, sells what left the basket and brings every member to an equal
    weight - except that a stock locked at its upper limit is not bought and one locked at its
    lower limit is not sold (they are picked up by the next rebalance);
  * never applies the same signal twice (order notes carry ``[sinyal YYYY-MM-DD]``).

Orders go through the PHP API, like ``paper_follow``: prices, whole-share sizing, fees and the
trade log are the application's own. This is a paper portfolio; nothing here places real orders.
"""
from __future__ import annotations

import logging
import os
from datetime import date

import requests

log = logging.getLogger(__name__)

NAME = "Model sepeti"
CASH_BUFFER = 0.005          # keep half a percent in cash so fees never block the last buys
MIN_TRADE_SHARE = 0.10       # leave a holding alone when it is within 10 % of its target weight


def web_url() -> str:
    return (os.environ.get("FINSENT_WEB_URL") or "http://web").rstrip("/")


def tag(signal_date: str) -> str:
    return f"[sinyal {signal_date}]"


def already_applied(account: dict, signal_date: str) -> bool:
    return any(tag(signal_date) in (t.get("note") or "") for t in account.get("trades") or [])


def plan_orders(account: dict, basket: list[str], prices: dict[str, float], locks: dict | None = None) -> dict:
    """Orders that take the account to an equal-weight basket. Pure function (tested).

    ``account``: ``value`` and ``positions`` ([{symbol, shares, price, value}]) as the API returns them.
    Returns ``{"sells": [...], "buys": [...], "skipped": [...]}``; sells are placed first."""
    locks = locks or {}
    up, down = set(locks.get("up") or []), set(locks.get("down") or [])
    held = {p["symbol"]: p for p in account.get("positions") or []}
    members = [s for s in basket if prices.get(s) or s in held]
    sells, buys, skipped = [], [], []
    for sym, p in held.items():
        if sym not in members:
            if sym in down:
                skipped.append({"symbol": sym, "why": "taban kilidi: satılamadı"})
            else:
                sells.append({"symbol": sym, "side": "sell", "shares": float(p["shares"]), "reason": "sepetten çıktı"})
    if not members:
        return {"sells": sells, "buys": buys, "skipped": skipped}
    target = float(account["value"]) * (1 - CASH_BUFFER) / len(members)
    for sym in members:
        price = float(prices.get(sym) or held[sym]["price"])
        have = float(held[sym]["value"]) if sym in held else 0.0
        diff = target - have
        if abs(diff) < max(price, MIN_TRADE_SHARE * target):
            continue
        if diff > 0:
            if sym in up and sym not in held:
                skipped.append({"symbol": sym, "why": "tavan kilidi: alınamadı"})
            else:
                buys.append({"symbol": sym, "side": "buy", "amount": round(diff, 2),
                             "reason": "sepete girdi" if sym not in held else "eşit ağırlığa tamamlama"})
        elif sym not in down:
            n = int(-diff // price)
            if n >= 1:
                sells.append({"symbol": sym, "side": "sell", "shares": float(n), "reason": "eşit ağırlığa indirme"})
    return {"sells": sells, "buys": buys, "skipped": skipped}


def follow_account(http: requests.Session, base: str, account_id: int, plan: dict) -> dict:
    sig = plan["signal"]
    if sig.get("pending") or not sig.get("tradable_from"):
        return {"account": account_id, "status": "pending", "signal": sig["date"]}
    account = http.get(f"{base}/api/paper/{account_id}", timeout=60).json()
    if already_applied(account, sig["date"]):
        return {"account": account_id, "status": "already_applied", "signal": sig["date"]}
    basket = [r["symbol"] for r in plan["basket"]]
    prices = {r["symbol"]: r.get("close") for r in plan["basket"]}
    orders = plan_orders(account, basket, prices, plan.get("locks"))
    placed, failed = [], []
    for o in orders["sells"] + orders["buys"]:          # sells first: they fund the buys
        body = {k: v for k, v in o.items() if k in ("symbol", "side", "shares", "amount")}
        body["note"] = f"{NAME}: {tag(sig['date'])} {o['reason']}"[:250]
        try:
            r = http.post(f"{base}/api/paper/{account_id}/order", json=body, timeout=60)
        except requests.RequestException as e:
            failed.append({**body, "error": str(e)[:200]})
            continue
        if r.ok:
            placed.append(body)
        else:
            try:
                err = r.json().get("error")
            except ValueError:
                err = f"HTTP {r.status_code}: {r.text[:200]}"
            failed.append({**body, "error": err})
    return {"account": account_id, "status": "applied", "signal": sig["date"], "placed": len(placed),
            "failed": failed, "skipped": orders["skipped"]}


def run(base: str | None = None, today: date | None = None) -> dict:
    base = base or web_url()
    http = requests.Session()
    resp = http.get(f"{base}/api/model-basket", timeout=120)
    if resp.status_code == 404:
        return {"skipped": "no model basket yet"}
    resp.raise_for_status()
    plan = resp.json()
    # everyone's portfolios, the guests' included (the caller is the owner on the home copy)
    accounts = [a for a in http.get(f"{base}/api/paper?all=1", timeout=60).json().get("accounts", []) if a.get("model_basket")]
    results = []
    for a in accounts:
        try:
            results.append(follow_account(http, base, int(a["id"]), plan))
        except Exception as e:  # noqa: BLE001 - one broken account must not stop the others
            log.exception("basket follow failed for account %s", a.get("id"))
            results.append({"account": a.get("id"), "status": "error", "error": str(e)[:300]})
    summary = {"following": len(accounts), "applied": sum(r["status"] == "applied" for r in results),
               "signal": plan["signal"]["date"], "results": results}
    log.info("basket follow: %s", {k: v for k, v in summary.items() if k != "results"})
    return summary
