"""End-to-end self-test of the shared copy: python backend/tests/e2e/share_selftest.py

Starts a throwaway copy of the web app in "shared" mode next to the running stack (the stack must
be up: docker compose up -d), signs in as three made-up visitors with tokens signed by a key made
for this run, and checks the promises sharing rests on:

  * without a valid sign-in token nothing answers: no page, no data;
  * a token that is expired, made for another application or team, signed by another key,
    unsigned, or altered after signing is refused;
  * a guest sees and changes only their own portfolios, strategies, alarms and drawings, and
    nothing of the owner's;
  * the owner sees who came by and what they wrote, a guest does not;
  * a write coming from another site is refused;
  * a guest's daily allowance of paid model calls holds.

It reaches no outside service: the copy gets no real API key and a model address nobody listens
on, quotes are asked from the database only, and Cloudflare is never contacted (the certificate is
planted, see mint.php). Rows it writes belong to …@selftest.example and are deleted at the end.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
NAME = "finsent-share-selftest"
PORT = int(os.environ.get("SELFTEST_PORT", "8099"))
BASE = f"http://127.0.0.1:{PORT}"
AUD = "5e1f7e57" * 8
ENV = {
    "FINSENT_SELFTEST": "1",
    "FINSENT_REQUIRE_LOGIN": "1",
    "FINSENT_ACCESS_TEAM": "finsent-selftest",
    "FINSENT_ACCESS_AUD": AUD,
    "FINSENT_OWNER_EMAILS": "owner@selftest.example",
    "FINSENT_GUEST_LLM_PER_DAY": "2",
    "FINSENT_GUEST_LLM_TOTAL_PER_DAY": "50",
    # no real key and an address nobody listens on: a "paid call" here fails at once and costs nothing
    "XAI_API_KEY": "selftest",
    "XAI_BASE_URL": "http://127.0.0.1:9/v1",
    "ANTHROPIC_API_KEY": "",
    "FINSENT_LLM_PROVIDER": "xai",
}

passed = 0
failed: list[str] = []


def docker(*args: str, check: bool = True, quiet: bool = False) -> str:
    r = subprocess.run(["docker", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise RuntimeError(f"docker {' '.join(args[:3])}… failed: {r.stderr.strip()[-400:]}")
    return "" if quiet else r.stdout.strip()


def call(method: str, path: str, token: str | None = None, body: dict | None = None, headers: dict | None = None) -> tuple[int, object]:
    data = json.dumps(body).encode() if body is not None else (b"{}" if method == "POST" else None)
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Cf-Access-Jwt-Assertion", token)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=60) as res:
            raw, status = res.read(), res.status
    except urllib.error.HTTPError as e:
        raw, status = e.read(), e.code
    try:
        return status, json.loads(raw.decode("utf-8"))
    except ValueError:
        return status, raw.decode("utf-8", "replace")


def check(name: str, ok: bool, detail: object = "") -> None:
    global passed
    if ok:
        passed += 1
        print(f"ok   {name}")
    else:
        failed.append(name)
        print(f"FAIL {name}  {str(detail)[:300]}")


def main() -> int:
    docker("rm", "-f", NAME, check=False, quiet=True)
    env = [x for k, v in ENV.items() for x in ("-e", f"{k}={v}")]
    docker("compose", "run", "-d", "--no-deps", "--name", NAME, "-p", f"127.0.0.1:{PORT}:80", *env, "web", quiet=True)
    try:
        for _ in range(60):
            try:
                call("GET", "/api/health")
                break
            except OSError:
                time.sleep(0.5)
        else:
            raise RuntimeError("the self-test copy did not start")
        docker("cp", str(HERE / "mint.php"), f"{NAME}:/tmp/mint.php", quiet=True)
        docker("cp", str(HERE / "cleanup.php"), f"{NAME}:/tmp/cleanup.php", quiet=True)
        docker("exec", NAME, "php", "/tmp/cleanup.php", quiet=True)          # leftovers of a run that was interrupted
        tokens = json.loads(docker("exec", NAME, "php", "/tmp/mint.php"))
        ayse, mehmet, owner = tokens["ayse"], tokens["mehmet"], tokens["owner"]
        run_checks(ayse, mehmet, owner, tokens["bad"])
    finally:
        try:
            left = docker("exec", NAME, "php", "/tmp/cleanup.php")
            again = docker("exec", NAME, "php", "/tmp/cleanup.php")
            check(f"the test's rows are removed ({left} rows, then {again})", again == "0")
        except Exception as e:  # noqa: BLE001 - report, then still remove the container
            check("the test's rows are removed", False, e)
        docker("rm", "-f", NAME, check=False, quiet=True)
    print(f"\n{passed} passed, {len(failed)} failed")
    return 1 if failed else 0


def run_checks(ayse: str, mehmet: str, owner: str, bad: dict[str, str]) -> None:
    # --- nothing without a valid token
    for path in ("/api/health", "/api/me", "/api/overview", "/api/paper", "/api/takas", "/api/strategies"):
        s, _ = call("GET", path)
        check(f"no token: GET {path} is refused", s == 401, s)
    s, _ = call("POST", "/api/agent", body={"message": "merhaba"})
    check("no token: the assistant is refused", s == 401, s)
    for path in ("/", "/app.html"):
        s, page = call("GET", path)
        check(f"no token: the page itself ({path}) is refused", s == 401 and "davet" in str(page), s)
    for why, token in bad.items():
        s, r = call("GET", "/api/me", token)
        check(f"refused token: {why}", s == 401, (s, r))

    # --- who am I
    s, me = call("GET", "/api/me", ayse)
    check("guest: signed in, not the owner", s == 200 and me["email"] == "ayse@selftest.example" and me["owner"] is False and me["shared"] is True, me)
    check("guest: the daily allowance is shown", s == 200 and me["llm"] == {"used": 0, "limit": 2}, me)
    s, me = call("GET", "/api/me", mehmet)
    check("an address is compared without regard to case", s == 200 and me["email"] == "mehmet@selftest.example", me)
    s, me = call("GET", "/api/me", owner)
    check("owner: recognised by address", s == 200 and me["owner"] is True and me["llm"]["limit"] is None, me)
    s, _ = call("GET", "/api/health", ayse)
    check("guest: the app answers", s == 200, s)
    s, page = call("GET", "/app.html", ayse)
    check("guest: the page arrives, its scripts stamped with their version", s == 200 and "/assets/app.js?v=" in str(page) and "/assets/share.js?v=" in str(page), s)

    # --- a guest's own things
    s, r = call("POST", "/api/paper", ayse, {"name": "Ayşe'nin portföyü", "market": "bist"})
    check("guest: opens a paper portfolio", s == 200 and r.get("id"), r)
    a1 = r.get("id")
    s, r = call("POST", "/api/strategies", ayse, {"name": "Ayşe'nin stratejisi", "code": "function init() {}", "config": {"symbols": ["THYAO"]}})
    check("guest: saves a strategy", s == 200 and r.get("id"), r)
    s1 = r.get("id")
    s, r = call("POST", "/api/alerts", ayse, {"symbol": "THYAO", "kind": "rsi_above", "value": 1000, "note": "<b>not</b>"})
    check("guest: sets an alarm", s == 200 and r.get("id"), r)
    al = r.get("id")
    s, r = call("POST", "/api/drawings/THYAO", ayse, {"drawings": [{"type": "hline", "pts": [{"t": 1700000000000, "p": 300}]}]})
    check("guest: saves a drawing", s == 200 and r.get("saved") == 1, r)
    s, r = call("POST", f"/api/paper/{a1}/order?live=0", ayse, {"symbol": "THYAO", "side": "buy", "amount": 20000})
    check("guest: places a paper order in their own portfolio", s == 200 and r.get("shares", 0) > 0, r)
    s, r = call("POST", f"/api/paper/{a1}/link", ayse, {"strategy_id": s1})
    check("guest: their portfolio follows their own strategy", s == 200 and r.get("strategy_id") == s1, r)
    s, r = call("POST", "/api/alerts/check", ayse)
    check("guest: alarms are checked (none fires)", s == 200 and r.get("checked") == 1 and r.get("fired") == [], r)

    # --- another guest sees none of it and cannot touch it
    s, r = call("GET", "/api/paper", mehmet)
    check("other guest: no portfolios of anyone else", s == 200 and r["accounts"] == [], r)
    s, r = call("GET", "/api/paper?all=1", mehmet)
    check("other guest: ?all=1 is the owner's only", s == 200 and r["accounts"] == [], r)
    for method, path, body in (("GET", f"/api/paper/{a1}", None), ("POST", f"/api/paper/{a1}/order?live=0", {"symbol": "THYAO", "side": "buy", "amount": 1000}),
                               ("POST", f"/api/paper/{a1}/reset", None), ("POST", f"/api/paper/{a1}/link", {"strategy_id": None}),
                               ("GET", f"/api/strategies/{s1}", None), ("POST", "/api/strategies", {"id": s1, "name": "ele geçirildi", "code": "x"})):
        s, r = call(method, path, mehmet, body)
        check(f"other guest: {method} {path.split('?')[0]} is not found", s == 404, (s, r))
    s, r = call("POST", f"/api/paper/{a1}/delete", mehmet)
    check("other guest: cannot delete the portfolio", s == 200 and r.get("deleted") is False, r)
    s, r = call("POST", f"/api/strategies/{s1}/delete", mehmet)
    check("other guest: cannot delete the strategy", s == 200 and r.get("deleted") is False, r)
    call("POST", f"/api/alerts/{al}/delete", mehmet)
    s, r = call("GET", "/api/alerts", ayse)
    check("other guest: cannot delete the alarm", s == 200 and [x["id"] for x in r["alerts"]] == [al], r)
    s, r = call("GET", "/api/alerts", mehmet)
    check("other guest: sees no alarms", s == 200 and r["alerts"] == [], r)
    s, r = call("GET", "/api/strategies", mehmet)
    check("other guest: sees no strategies", s == 200 and r["strategies"] == [], r)
    s, r = call("GET", "/api/drawings/THYAO", mehmet)
    check("other guest: sees no drawings", s == 200 and r["drawings"] == [], r)
    s, r = call("POST", "/api/paper", mehmet, {"name": "Mehmet", "market": "crypto"})
    m1 = r.get("id")
    s, r = call("POST", f"/api/paper/{m1}/link", mehmet, {"strategy_id": s1})
    check("other guest: cannot follow someone else's strategy", s == 404, (s, r))
    s, r = call("POST", "/api/paper", mehmet, {"name": "Mehmet 2", "market": "bist", "strategy_id": s1})
    check("other guest: cannot open a portfolio on someone else's strategy", s == 404, (s, r))
    s, r = call("GET", f"/api/paper/{a1}", ayse)
    check("the first guest's portfolio is untouched", s == 200 and r.get("trade_count") == 1 and r.get("strategy_id") == s1, r)
    s, r = call("GET", f"/api/strategies/{s1}", ayse)
    check("the first guest's strategy is untouched", s == 200 and r.get("name") == "Ayşe'nin stratejisi" and "owner" not in r, r)

    # --- the owner's data is not a guest's, the guests' data is within the owner's reach
    s, r = call("GET", "/api/paper?all=1", owner)
    ids = [a["id"] for a in r["accounts"]] if s == 200 else []
    check("owner: ?all=1 lists everyone's portfolios", a1 in ids and m1 in ids, ids)
    s, mine = call("GET", "/api/paper", owner)
    own_ids = [a["id"] for a in mine["accounts"]] if s == 200 else []
    check("owner: the plain list is the owner's own", a1 not in own_ids and m1 not in own_ids, own_ids)
    if own_ids:
        s, r = call("GET", f"/api/paper/{own_ids[0]}", ayse)
        check("guest: the owner's portfolio is not found", s == 404, (s, r))
    s, r = call("GET", f"/api/paper/{a1}", owner)
    check("owner: reaches a guest's portfolio by id (the daily pipeline does)", s == 200 and r.get("id") == a1, r)
    s, r = call("GET", f"/api/strategies/{s1}", owner)
    check("owner: reads a guest's strategy by id (the daily pipeline does)", s == 200 and r.get("id") == s1, r)
    s, r = call("GET", "/api/model-basket", ayse)
    check("guest: the model page lists no followers of anyone else", s == 200 and r.get("followers") == [], r.get("followers") if isinstance(r, dict) else r)

    # --- who came by: the owner's business
    s, r = call("GET", "/api/users", owner)
    mails = [u["email"] for u in r["users"]] if s == 200 else []
    check("owner: sees who signed in", {"ayse@selftest.example", "mehmet@selftest.example"} <= set(mails), mails)
    s, r = call("GET", "/api/users", ayse)
    check("guest: the list of people is refused", s == 403, (s, r))

    # --- feedback
    s, r = call("POST", "/api/feedback", ayse, {"kind": "hata", "message": "Grafik <script>alert(1)</script> açılmıyor", "page": "#/hisse/THYAO",
                                                  "meta": {"market": "bist", "viewport": "390x844", "evil": "x"}})
    check("guest: writes feedback", s == 200 and r.get("id"), r)
    fid = r.get("id")
    s, r = call("POST", "/api/feedback", ayse, {"message": "x"})
    check("guest: an empty message is refused", s == 400, (s, r))
    s, r = call("GET", "/api/feedback", mehmet)
    check("other guest: sees no feedback of anyone else", s == 200 and r["items"] == [], r)
    s, r = call("POST", f"/api/feedback/{fid}", ayse, {"status": "tamam"})
    check("guest: cannot mark feedback", s == 403, (s, r))
    s, r = call("GET", "/api/feedback", owner)
    item = next((x for x in r["items"] if x["id"] == fid), None) if s == 200 else None
    check("owner: reads it, with who wrote it and from where",
          bool(item) and item["from"] == "ayse@selftest.example" and item["page"] == "#/hisse/THYAO" and "evil" not in (item["meta"] or {}), item)
    s, r = call("POST", f"/api/feedback/{fid}", owner, {"reply": "Düzelttim, teşekkürler."})
    check("owner: answers it", s == 200, (s, r))
    s, me = call("GET", "/api/me", ayse)
    check("guest: is told there is an answer", s == 200 and me["feedback"]["answers"] == 1, me)
    s, r = call("GET", "/api/feedback", ayse)
    check("guest: reads the answer", s == 200 and r["items"][0]["reply"] == "Düzelttim, teşekkürler." and r["items"][0]["status"] == "okundu", r)
    call("POST", "/api/feedback/seen", ayse)
    s, me = call("GET", "/api/me", ayse)
    check("guest: the answer is marked as read", s == 200 and me["feedback"]["answers"] == 0, me)

    # --- a write from another site
    s, r = call("POST", "/api/alerts/seen", ayse, headers={"Origin": "https://evil.example"})
    check("a write from another site is refused", s == 403, (s, r))
    s, r = call("POST", "/api/alerts/seen", ayse, headers={"Sec-Fetch-Site": "cross-site"})
    check("a write the browser marks as cross-site is refused", s == 403, (s, r))
    s, r = call("POST", "/api/alerts/seen", ayse, headers={"Origin": BASE, "Sec-Fetch-Site": "same-origin"})
    check("a write from the app's own page goes through", s == 200, (s, r))

    # --- the daily allowance (2 in this run); the model address is dead, so every call falls back
    gen = {"prompt": "RSI 30 altında al", "symbols": ["THYAO"]}
    s, r1 = call("POST", "/api/strategy/generate", ayse, gen)
    s, r2 = call("POST", "/api/strategy/generate", ayse, gen)
    check("allowance: two calls are counted", r1.get("fallback") is True and "ulaşılamadı" in r1.get("reason", "") and "ulaşılamadı" in r2.get("reason", ""), (r1, r2))
    s, r3 = call("POST", "/api/strategy/generate", ayse, gen)
    check("allowance: the third falls back with the reason", s == 200 and r3.get("fallback") is True and "2/2" in r3.get("reason", ""), r3)
    s, r = call("POST", "/api/agent", ayse, {"message": "merhaba"})
    check("allowance: the assistant refuses with the reason", s == 429 and "2/2" in r.get("error", ""), (s, r))
    s, r = call("POST", "/api/strategy/fix", ayse, {"code": "x", "error": "y"})
    check("allowance: the code fixer refuses", s == 429, (s, r))
    s, me = call("GET", "/api/me", ayse)
    check("allowance: the count shows", s == 200 and me["llm"] == {"used": 2, "limit": 2}, me)
    s, me = call("GET", "/api/me", mehmet)
    check("allowance: another guest's count is their own", s == 200 and me["llm"]["used"] == 0, me)


if __name__ == "__main__":
    sys.exit(main())
