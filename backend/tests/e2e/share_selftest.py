"""End-to-end self-test of the shared copy: python backend/tests/e2e/share_selftest.py

Starts a throwaway copy of the web app in "shared" mode next to the running stack (the stack must
be up: docker compose up -d), once for each way of signing in, and checks the promises sharing
rests on. With Cloudflare Access (three made-up visitors, tokens signed by a key made for the run):

  * without a valid sign-in token nothing answers: no page, no data;
  * a token that is expired, made for another application or team, signed by another key,
    unsigned, or altered after signing is refused;
  * a guest sees and changes only their own portfolios, strategies, alarms and drawings, and
    nothing of the owner's;
  * the owner sees who came by and what they wrote, a guest does not;
  * a write coming from another site is refused;
  * a guest's daily allowance of paid model calls holds.

With the owner's approval and passwords (the default; visitors are browsers with a cookie jar and
an address of their own, the owner's mail is written to a folder in the container and read from
there; auth.php ages sessions and failures and plants the old path's rows in the copy's database):

  * a stranger gets the sign-in page (with its script policy) and nothing else; without the invite
    code nobody can even ask, and nobody signs up without a password that will do;
  * signing up lets nobody in: the request waits until the owner answers it, and an address that is
    in already gets exactly the same answer (the e-mail-only way in of commit 88d4a3a is gone);
  * the link in the owner's mail points at the published address whatever Host the request named,
    opening it decides nothing, pressing the button does, and it works once;
  * approval lets in the one browser that asked; from then on the password works from anywhere, and
    the owner is mailed once for each browser never used for that address;
  * every failed sign-in gets the same answer; the limits per address and for everyone hold, a
    friend's own browser is not locked out by a stranger, and the owner hears of a flood once;
  * a new password asked for with the invite code ends every session once the owner approves it;
  * sessions end when they should (12 hours / 2 hours idle, 30 days / 14 days idle remembered,
    45 days for those made before passwords), and a session in use never gets a later end;
  * the profile: name, password (a wrong current one is 400, not 401), one's own sessions;
  * sessions the old path opened without approval cannot set a first password until the owner
    vouches for them; the owner clears passwords and ends sessions;
  * the owner's own address is never approved into: it gets a sign-in link (asked for with the
    invite code), and the session opens in the browser that opens the link;
  * a refusal is said, a blocked address waits in silence and its sessions end at once;
  * no answer ever carries a password hash; a guest cannot connect a live Binance key; a quote
    whose source is down answers the last price known;
  * guessing passwords and the invite code is cut short.

On a copy that keeps answers between two pushes of data (the always-on copy; FINSENT_CACHE=1):

  * a database nobody pushes to keeps nothing: its data may change at any moment;
  * after a push the first visitor's answer is computed and kept, and every visitor after that gets
    the same bytes, compressed as they are kept, until the next push;
  * nothing personal is ever kept, a search is not, a failed answer is not, and nobody without a
    sign-in gets a kept answer;
  * the warm-up door computes an answer for nobody in particular, and only for whoever holds the
    key the owner's machine left in the database a moment before;
  * the copy leaves its own address there for that machine.

The always-on host's job door (POST /api/jobs/basket-follow) is opened by a one-time token whose
hash is in the database, and by nothing else: not by a session, not by a token that is over, made
for something else or sent from another site's page; refused requests are counted and cut short.
The test never opens it for real (the copy would trade this database's portfolios). What the host
reports about the data's freshness (/api/host-status) is refused without a sign-in, and a guest
gets the data sets of it only.

It reaches no outside service: the copy gets no real API key and a model address nobody listens
on, quotes are asked from the database only, and Cloudflare is never contacted (the certificate is
planted, see mint.php). Rows it writes belong to …@selftest.example and are deleted at the end.
"""
from __future__ import annotations

import gzip
import http.cookiejar
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
NAME = "finsent-share-selftest"
PORT = int(os.environ.get("SELFTEST_PORT", "8099"))
BASE = f"http://127.0.0.1:{PORT}"
AUD = "5e1f7e57" * 8
# To run the same checks on the always-on copy's image and on another database (docs/paylasim.md):
#   SELFTEST_IMAGE=finsent-render-test SELFTEST_DB_HOST=finsent-tidb-test SELFTEST_DB_PORT=4000 python share_selftest.py
IMAGE = os.environ.get("SELFTEST_IMAGE", "")
DATABASE: dict[str, str] = {}
if os.environ.get("SELFTEST_DB_HOST"):      # a test database on the stack's network: no TLS there
    DATABASE = {"MYSQL_HOST": os.environ["SELFTEST_DB_HOST"], "MYSQL_PORT": os.environ.get("SELFTEST_DB_PORT", "3306"), "MYSQL_SSL_CA": ""}
PUBLISHED = "https://finsent.selftest.example"
INVITE = "SELFTEST23"
COMMON = {
    "FINSENT_SELFTEST": "1",
    "FINSENT_REQUIRE_LOGIN": "1",
    "FINSENT_OWNER_EMAILS": "owner@selftest.example",
    # no real key and an address nobody listens on: a "paid call" here fails at once and costs nothing
    "XAI_API_KEY": "selftest",
    "XAI_BASE_URL": "http://127.0.0.1:9/v1",
    "ANTHROPIC_API_KEY": "",
    "FINSENT_LLM_PROVIDER": "xai",
}
APPROVAL = COMMON | {
    "FINSENT_SIGNIN": "approval",
    "FINSENT_TRUST_PROXY": "1",                     # each Browser sends its own X-Forwarded-For: one check's per-IP limits do not spill into another
    "FINSENT_INVITE_CODE": INVITE,
    "FINSENT_PUBLIC_URL": PUBLISHED,
    "FINSENT_MAIL_SINK": "/tmp/finsent-mail",       # the owner's mail lands here instead of being sent
}
ENV = COMMON | {
    "FINSENT_SIGNIN": "access",
    "FINSENT_ACCESS_TEAM": "finsent-selftest",
    "FINSENT_ACCESS_AUD": AUD,
    "FINSENT_GUEST_LLM_PER_DAY": "2",
    "FINSENT_GUEST_LLM_TOTAL_PER_DAY": "50",
}

HOSTED = "https://finsent-selftest.onrender.com"        # what a host like Render tells the service its address is
CACHED = ENV | {"FINSENT_CACHE": "1", "RENDER_EXTERNAL_URL": HOSTED}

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


def fetch(path: str, token: str | None = None, headers: dict | None = None):
    """A GET with its answer as it came: status, headers, bytes."""
    req = urllib.request.Request(BASE + path, method="GET")
    if token:
        req.add_header("Cf-Access-Jwt-Assertion", token)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=120) as res:
            return res.status, res.headers, res.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def check(name: str, ok: bool, detail: object = "") -> None:
    global passed
    if ok:
        passed += 1
        print(f"ok   {name}")
    else:
        failed.append(name)
        print(f"FAIL {name}  {str(detail)[:300]}")


def run_copy(title: str, env: dict[str, str], checks) -> None:
    """One throwaway shared copy: start it, run the checks against it, remove what they wrote."""
    print(f"\n== {title}")
    docker("rm", "-f", NAME, check=False, quiet=True)
    env = env | DATABASE
    args = [x for k, v in env.items() for x in ("-e", f"{k}={v}")]
    if IMAGE:       # another image of the app (the always-on copy's), on the stack's network, listening on its own port
        docker("run", "-d", "--name", NAME, "--network", "finsent_default", "-p", f"127.0.0.1:{PORT}:10000", *args, IMAGE, quiet=True)
    else:
        docker("compose", "run", "-d", "--no-deps", "--name", NAME, "-p", f"127.0.0.1:{PORT}:80", *args, "web", quiet=True)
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
        docker("cp", str(HERE / "cache.php"), f"{NAME}:/tmp/cache.php", quiet=True)
        docker("cp", str(HERE / "auth.php"), f"{NAME}:/tmp/auth.php", quiet=True)
        docker("exec", NAME, "php", "/tmp/cleanup.php", quiet=True)          # leftovers of a run that was interrupted
        checks()
    finally:
        try:
            left = docker("exec", NAME, "php", "/tmp/cleanup.php")
            again = docker("exec", NAME, "php", "/tmp/cleanup.php")
            check(f"the test's rows are removed ({left} rows, then {again})", again == "0")
        except Exception as e:  # noqa: BLE001 - report, then still remove the container
            check("the test's rows are removed", False, e)
        docker("rm", "-f", NAME, check=False, quiet=True)


def access_checks() -> None:
    tokens = json.loads(docker("exec", NAME, "php", "/tmp/mint.php"))
    run_checks(tokens["ayse"], tokens["mehmet"], tokens["owner"], tokens["bad"])
    host_checks(tokens["ayse"], tokens["owner"])


def host_checks(ayse: str, owner: str) -> None:
    """The always-on host's two addresses: its job door and its report on the data's freshness."""
    def machine(*args: str) -> str:             # what the host does in the copy's database (cache.php)
        return docker("exec", NAME, "php", "/tmp/cache.php", *args)

    def door(key: str | None = None, token: str | None = None, headers: dict | None = None) -> tuple[int, object]:
        return call("POST", "/api/jobs/basket-follow", token, {}, ({"X-FinSent-Job": key} if key else {}) | (headers or {}))

    machine("nojob")
    s, r = door()
    check("job door: refused without a token, and without a word of why", s == 403 and r == {"error": "forbidden"}, (s, r))
    s, r = door("ab" * 32)
    check("job door: refused when the database holds no token", s == 403 and r == {"error": "forbidden"}, (s, r))
    s, r = door(token=owner)
    check("job door: a signed-in owner does not open it either", s == 403, (s, r))
    late = machine("job", "basket-follow", "-60")
    s, r = door(late)
    check("job door: a token whose time has passed is refused", s == 403 and r == {"error": "forbidden"}, (s, r))
    other = machine("job", "selftest", "300")
    s, r = door(other)
    check("job door: a token made for something else is refused, and is not used up by the try",
          s == 403 and json.loads(machine("get", "job_token")) is not None, (s, r))
    s, r = door(other, headers={"Origin": "https://evil.example"})
    check("job door: refused from another site's page", s == 403 and r != {"error": "forbidden"}, (s, r))
    s, _ = call("GET", "/api/jobs/basket-follow")
    s2, _ = call("GET", "/api/jobs/basket-follow", ayse)
    check("job door: it answers nothing else", (s, s2) == (401, 404), (s, s2))
    codes = [door("cd" * 32)[0] for _ in range(6)]                      # five refusals so far from this address; the tenth is the last one looked at
    check("job door: refused requests are counted, then the address is made to wait", codes == [403] * 5 + [429], codes)
    machine("nojob")

    s, _ = call("GET", "/api/host-status")
    s2, guest = call("GET", "/api/host-status", ayse)
    s3, boss = call("GET", "/api/host-status", owner)
    check("data freshness: refused without a sign-in; a guest gets the data sets only, the owner the jobs and the machine too",
          (s, s2, s3) == (401, 200, 200) and isinstance(guest, dict) and isinstance(boss, dict)
          and not ({"jobs", "host", "writer", "target"} & set(guest)) and "sets" in guest and "stale" in guest
          and (not boss.get("available") or {"jobs", "host"} <= set(boss)), (s, s2, s3, list(guest) if isinstance(guest, dict) else guest))


def cache_checks() -> None:
    tokens = json.loads(docker("exec", NAME, "php", "/tmp/mint.php"))
    ayse, mehmet, owner = tokens["ayse"], tokens["mehmet"], tokens["owner"]

    def machine(*args: str) -> str:             # what the owner's machine does in the copy's database (cache.php)
        return docker("exec", NAME, "php", "/tmp/cache.php", *args)

    def kept() -> list[str]:
        return json.loads(machine("rows"))

    def said(headers) -> str | None:
        return headers.get("X-FinSent-Cache")

    def warm(path: str, key: str | None, headers: dict | None = None) -> tuple[int, object]:
        return call("POST", "/api/warm", body={"path": path}, headers=({"X-FinSent-Warm": key} if key else {}) | (headers or {}))

    # --- a database nobody pushes to
    s, h, _ = fetch("/api/takas-study", ayse)
    s2, h2, _ = fetch("/api/takas-study", ayse)
    check("without a data version nothing is kept", (s, s2) == (200, 200) and said(h) == said(h2) == "off" and kept() == [], (s, said(h), kept()))

    # --- after a push
    machine("version", "a")
    s, h, body = fetch("/api/takas-study", ayse)
    check("after a push the first visitor's answer is computed", s == 200 and said(h) == "miss" and len(body) > 100, (s, said(h)))
    s, h, again = fetch("/api/takas-study", ayse)
    check("... and kept: asked again, it is the same bytes", s == 200 and said(h) == "hit" and again == body, (s, said(h)))
    s, h, other = fetch("/api/takas-study", owner)
    check("every visitor gets that answer", s == 200 and said(h) == "hit" and other == body, (s, said(h)))
    s, h, packed = fetch("/api/takas-study", mehmet, headers={"Accept-Encoding": "gzip"})
    check("a browser gets it compressed, as it is kept",
          s == 200 and said(h) == "hit" and h.get("Content-Encoding") == "gzip" and "Accept-Encoding" in (h.get("Vary") or "")
          and gzip.decompress(packed) == body, (s, h.get("Content-Encoding"), h.get("Vary")))
    s, _, _ = fetch("/api/takas-study")
    check("nobody without a sign-in gets a kept answer", s == 401, s)
    s, h, a = fetch("/api/disclosures?limit=5&offset=0", ayse)
    s2, h2, b = fetch("/api/disclosures?offset=0&limit=5", owner)
    check("one question is one answer, whatever the order of its parameters", (said(h), said(h2)) == ("miss", "hit") and a == b, (said(h), said(h2)))

    # --- what is never kept
    s, h, me_a = fetch("/api/me", ayse)
    s2, h2, me_o = fetch("/api/me", owner)
    check("who I am is asked every time", s == s2 == 200 and said(h) is None and said(h2) is None
          and json.loads(me_a)["email"] == "ayse@selftest.example" and json.loads(me_o)["owner"] is True, (said(h), me_a[:80]))
    s, r = call("POST", "/api/paper", ayse, {"name": "Saklanmaz", "market": "bist"})
    for path in ("/api/paper", "/api/strategies", "/api/alerts", "/api/feedback", "/api/model-basket", "/api/strategy/status"):
        fetch(path, ayse)
    s, h, mine = fetch("/api/paper", ayse)
    s2, h2, his = fetch("/api/paper", mehmet)
    check("portfolios, strategies, alarms, messages: each visitor's own, none of them kept",
          said(h) is None and len(json.loads(mine)["accounts"]) == 1 and json.loads(his)["accounts"] == []
          and kept() == ["/api/disclosures?limit=5&offset=0", "/api/takas-study"], (kept(), mine[:80], his[:80]))
    s, h, _ = fetch("/api/symbols?market=bist&q=THY", ayse)
    check("a search is answered, not kept", s == 200 and said(h) is None and not [k for k in kept() if "symbols" in k], (s, said(h), kept()))
    s, h, _ = fetch("/api/market/NOPE1", ayse)
    s2, h2, _ = fetch("/api/market/NOPE1", ayse)
    check("an answer that failed is not kept", (s, s2) == (404, 404) and not [k for k in kept() if "NOPE1" in k], (s, s2, kept()))

    # --- the next push
    machine("version", "b")
    s, h, new = fetch("/api/takas-study", owner)
    s2, h2, _ = fetch("/api/takas-study", ayse)
    check("new data: the answer is computed again, then kept again", (said(h), said(h2)) == ("miss", "hit") and len(new) > 100, (said(h), said(h2)))

    # --- the owner's machine prepares the heavy answers after a push
    s, r = warm("/api/akd-study", None)
    check("warm-up: refused without a key", s == 403, (s, r))
    s, r = warm("/api/akd-study", "ab" * 32)
    check("warm-up: refused when no warm-up is on", s == 403, (s, r))
    key = machine("key", "5")
    s, r = warm("/api/akd-study", "cd" * 32)
    check("warm-up: refused with a key that is not the one in the database", s == 403, (s, r))
    s, r = warm("/api/akd-study", key, {"Origin": "https://evil.example"})
    check("warm-up: refused from another site's page", s == 403, (s, r))
    before = kept()
    refused = {p: warm(p, key)[0] for p in ("/api/me", "/api/paper", "/api/strategies", "/api/symbols?q=THY", "/api/quote/THYAO", "/api/model-basket",
                                             "/api/alerts/seen", "/api/nope", "/app.html", "https://evil.example/api/overview", "/api/../app.html")}
    check("warm-up: only answers that are kept; nothing personal, live, searched or outside the app",
          all(code in (400, 404, 405) for code in refused.values()) and kept() == before, (refused, kept()))
    s, r = warm("/api/akd-study", key)
    check("warm-up: with the key the answer is computed and kept, with nobody signed in",
          s == 200 and isinstance(r, dict) and r.get("kept") == "stored" and r.get("bytes", 0) > 100, (s, r))
    s, h, _ = fetch("/api/akd-study", ayse)
    check("... so the first visitor finds it ready", s == 200 and said(h) == "hit", (s, said(h)))
    s, r = warm("/api/akd-study", key)
    check("warm-up: what is kept already is not computed again", s == 200 and r.get("kept") == "already", (s, r))
    s, r = warm("/api/akd?w=5", key)
    s2, h, _ = fetch("/api/akd?w=5", mehmet)
    check("warm-up: an address with parameters is kept under the name a page asks for", s == 200 and r.get("kept") == "stored" and said(h) == "hit", (s, r, said(h)))
    machine("nokey")
    s, r = warm("/api/takas", key)
    check("warm-up: over when the machine removes its key", s == 403, (s, r))
    late = machine("key", "-1")
    s, r = warm("/api/takas", late)
    check("warm-up: a key whose time has passed is refused", s == 403 and not [k for k in kept() if k == "/api/takas"], (s, r))
    s, _ = call("GET", "/api/warm")
    s2, _ = call("GET", "/api/warm", ayse)
    check("the warm-up door answers nothing else", (s, s2) == (401, 404), (s, s2))

    docker("exec", NAME, "sh", "-c", "rm -f /tmp/finsent_url_*", quiet=True)       # as when the host starts the service
    fetch("/api/health", ayse)
    check("the copy leaves its address for the owner's machine", json.loads(machine("get", "copy_url")) == HOSTED, machine("get", "copy_url"))


def main() -> int:
    run_copy("sign-in by the owner's approval", APPROVAL, approval_checks)
    run_copy("sign-in through Cloudflare Access", ENV, access_checks)
    run_copy("answers kept between two pushes of data", CACHED, cache_checks)
    print(f"\n{passed} passed, {len(failed)} failed")
    return 1 if failed else 0


class Browser:
    """A visitor's browser: keeps its cookies, follows redirects, speaks JSON or posts a form. Each one comes from an
    address of its own (X-Forwarded-For, which the copy reads with FINSENT_TRUST_PROXY=1), so that the per-IP limits
    of one check do not spill into another."""

    bodies: list[str] = []          # every answer any browser got, for the check that no password hash ever goes out
    _count = 0

    def __init__(self) -> None:
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        Browser._count += 1
        self.ip = f"198.51.100.{Browser._count % 250 + 1}"

    def call(self, method: str, path: str, body: dict | None = None, form: dict | None = None, headers: dict | None = None) -> tuple[int, object]:
        if form is not None:
            data, kind = urllib.parse.urlencode(form).encode(), "application/x-www-form-urlencoded"
        else:
            data, kind = (json.dumps(body).encode() if body is not None else (b"{}" if method == "POST" else None)), "application/json"
        req = urllib.request.Request(BASE + path, data=data, method=method)
        req.add_header("Content-Type", kind)
        req.add_header("X-Forwarded-For", self.ip)
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with self.opener.open(req, timeout=60) as res:
                raw, status = res.read(), res.status
        except urllib.error.HTTPError as e:
            raw, status = e.read(), e.code
        text = raw.decode("utf-8", "replace")
        Browser.bodies.append(text)
        try:
            return status, json.loads(text)
        except ValueError:
            return status, text

    def cookie(self, name: str):
        return next((c for c in self.jar if c.name == name), None)

    def session_id(self) -> int:
        s, me = self.call("GET", "/api/me")
        return int(me["session"]["id"]) if s == 200 and isinstance(me, dict) and me.get("session") else 0


def mails() -> list[dict]:
    """What the copy "sent" so far, oldest first."""
    out = docker("exec", NAME, "sh", "-c", "for f in /tmp/finsent-mail/*.json; do [ -f \"$f\" ] && cat \"$f\" && echo; done; true")
    return [json.loads(line) for line in out.splitlines() if line.strip()]


def link_in(mail: dict, kind: str) -> str:
    """The path of the owner's link in a mail (after checking it points at the published address)."""
    m = re.search(re.escape(PUBLISHED) + r"(/" + kind + r"/\d+\.[a-f0-9]{64})", mail["text"])
    return m.group(1) if m else ""


def fixture(*args: str):
    """The sign-in fixture (auth.php) in the copy's database: ages sessions and failures, plants the old path's rows."""
    return json.loads(docker("exec", NAME, "php", "/tmp/auth.php", *args))


def days_ahead(cookie) -> float | None:
    """How many days a cookie lasts; None for one that ends when the browser closes."""
    return None if cookie is None or cookie.expires is None else (cookie.expires - time.time()) / 86400


def waiting(boss: Browser, email: str) -> dict:
    """The newest request of this address in the owner's list ({} when none waits)."""
    s, acc = boss.call("GET", "/api/access")
    mine = [x for x in acc.get("pending", []) if x["email"] == email] if s == 200 and isinstance(acc, dict) else []
    return max(mine, key=lambda x: x["id"]) if mine else {}


def approval_checks() -> None:
    stranger, ayse, mehmet, boss, thief, laptop = Browser(), Browser(), Browser(), Browser(), Browser(), Browser()
    pw = "mavi kedi bahçede"
    wrong_once: list[str] = []                  # the bodies of failed sign-ins, which must be one and the same, byte for byte

    # --- a stranger gets the door and nothing else
    for path in ("/api/health", "/api/me", "/api/overview", "/api/paper", "/api/access", "/api/users", "/api/live", "/api/metals", "/api/host-status", "/api/viop"):
        s, _ = stranger.call("GET", path)
        check(f"stranger: GET {path} is refused", s == 401, s)
    s, _ = stranger.call("POST", "/api/agent/plan", {"tool": "propose_alerts", "args": {"alerts": [{"symbol": "THYAO", "kind": "rsi_above", "value": 70}]}})
    check("stranger: the assistant prices no plan for them", s == 401, s)
    for path in ("/", "/app.html", "/herhangi/bir/yol"):
        s, page = stranger.call("GET", path)
        check(f"stranger: {path} is the sign-in page, not the app",
              s == 200 and "Giriş yap" in str(page) and "Davetle kayıt ol" in str(page) and "/assets/app.js" not in str(page), s)
    s, h, _ = fetch("/herhangi/bir/yol")
    csp = h.get("Content-Security-Policy") or ""
    check("the sign-in page runs no script but its own files (CSP from index.php)", "script-src 'self'" in csp and "frame-ancestors 'none'" in csp, csp)
    s, r = stranger.call("GET", "/api/giris/durum")
    check("stranger: nothing is waiting for them", s == 200 and r == {"status": "none"}, r)
    form = {"email": "x@selftest.example", "name": "X", "password": pw, "invite": INVITE}
    s, r = stranger.call("POST", "/api/giris/iste", form | {"invite": ""})
    check("no invite code: cannot even ask", s == 403, (s, r))
    s, r = stranger.call("POST", "/api/giris/iste", form | {"invite": "YANLISKOD1"})
    check("a wrong invite code: cannot ask", s == 403, (s, r))
    s, r = stranger.call("POST", "/api/giris/iste", form | {"email": "adres degil"})
    check("not an e-mail address: refused", s == 400, (s, r))
    s, r = stranger.call("POST", "/api/giris/iste", form | {"name": "  "})
    check("no name: refused", s == 400, (s, r))
    s, r = stranger.call("POST", "/api/giris/iste", {k: v for k, v in form.items() if k != "password"})
    check("sign-up needs a password: none, refused", s == 400, (s, r))
    s, r = stranger.call("POST", "/api/giris/iste", form | {"password": "12345678"})
    check("sign-up needs a password: a common one is refused, and said so", s == 400 and "yaygın" in str(r), (s, r))
    s, r = stranger.call("POST", "/api/giris/iste", form | {"password": "x@selftest.example"})
    check("sign-up needs a password: the address itself is refused", s == 400, (s, r))
    s, r = stranger.call("POST", "/api/giris/iste", form, headers={"Origin": "https://evil.example"})
    check("asking from another site's page: refused", s == 403, (s, r))
    check("none of this reached the owner's inbox", mails() == [], mails())

    # --- a friend signs up; signing up lets nobody in
    s, r = ayse.call("POST", "/api/giris/iste", {"email": "Ayse@SelfTest.example", "name": "Ayşe Yılmaz", "password": pw, "invite": " selftest-23 ", "remember": True},
                     headers={"Host": "evil.example", "User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36"})
    code = r.get("code", "") if isinstance(r, dict) else ""
    check("a friend signs up: the request waits, the screen shows a code, the answer says nothing more",
          s == 200 and r == {"status": "pending", "code": code} and re.fullmatch(r"\d{3} \d{3}", code) is not None, (s, r))
    dev = ayse.cookie("fs_device")
    check("the waiting browser holds a token no script can read", dev is not None and dev.has_nonstandard_attr("HttpOnly"), dev)
    s, r = ayse.call("GET", "/api/giris/durum")
    check("waiting: still pending, same code, no kind", s == 200 and r == {"status": "pending", "code": code}, r)
    s, _ = ayse.call("GET", "/api/me")
    check("waiting is not being in", s == 401 and ayse.cookie("fs_session") is None, s)
    box = mails()
    check("the owner gets one mail: kayıt olmak istiyor, the device, the code",
          len(box) == 1 and box[0]["to"] == "owner@selftest.example" and "Ayşe Yılmaz kayıt olmak istiyor" in box[0]["subject"] and code in box[0]["subject"]
          and "ayse@selftest.example" in box[0]["text"] and "Chrome · Android" in box[0]["text"], box)
    onay = link_in(box[0], "onay") if box else ""
    check("the link in the mail points at the published address, not at the Host the request named", bool(onay) and "evil.example" not in json.dumps(box[0]), box[0]["text"][-200:])

    # --- the owner's page: looking decides nothing, the button does, once
    s, page = stranger.call("GET", onay[:-1] + ("0" if onay[-1] != "0" else "1"))
    check("an altered link opens nothing", s == 404, s)
    s, page = stranger.call("GET", onay)
    check("opening the link shows the request: a new person, three buttons", s == 200 and "ayse@selftest.example" in str(page) and code in str(page)
          and "kayıt olmak istiyor" in str(page) and "Reddet ve bu adresi engelle" in str(page), s)
    s, r = ayse.call("GET", "/api/giris/durum")
    check("opening the link decided nothing (mail programs open links by themselves)", r.get("status") == "pending", r)
    s, page = stranger.call("POST", onay, form={"action": "approve"}, headers={"Origin": "https://evil.example"})
    check("the button pressed from another site's page: refused", s == 403, s)
    s, page = stranger.call("POST", onay, form={"action": "approve"})
    check("the owner approves", s == 200 and "içeri alındı" in str(page), (s, str(page)[-300:]))
    s, page = stranger.call("POST", onay, form={"action": "approve"})
    check("the link works once", s == 404, s)

    # --- approval lets in the browser that asked, and only that one
    s, r = thief.call("GET", "/api/giris/durum")
    check("another browser gains nothing from the approval", r == {"status": "none"} and thief.cookie("fs_session") is None, r)
    s, r = ayse.call("GET", "/api/giris/durum")
    ses, known = ayse.cookie("fs_session"), ayse.cookie("fs_known")
    check("the waiting browser is let in: a session remembered for 30 days, and the known-browser cookie, both HttpOnly",
          s == 200 and r == {"status": "approved", "name": "Ayşe Yılmaz"} and ses is not None and ses.has_nonstandard_attr("HttpOnly")
          and abs((days_ahead(ses) or 0) - 30) < 0.1 and known is not None and known.has_nonstandard_attr("HttpOnly") and ayse.cookie("fs_device") is None, (r, ses, known))
    s, r = ayse.call("GET", "/api/giris/durum")
    check("the device token is spent", r == {"status": "none"}, r)
    s, me = ayse.call("GET", "/api/me")
    check("she is in, as a guest, with her name and her password", s == 200 and me["email"] == "ayse@selftest.example" and me["owner"] is False
          and me["signin"] == "approval" and me["access"] is None and me["name"] == "Ayşe Yılmaz" and me["password"] is True
          and me["session"]["via"] == "onay" and me["session"]["remember"] is True, me)
    s, page = ayse.call("GET", "/")
    check("she gets the app", s == 200 and "/assets/app.js?v=" in str(page), s)
    s, r = ayse.call("POST", "/api/paper", {"name": "Ayşe", "market": "bist"})
    a1 = r.get("id") if isinstance(r, dict) else None
    check("she opens a portfolio of her own", s == 200 and a1, r)
    s, r = ayse.call("GET", "/api/access")
    check("a guest does not see who waits and who is in", s == 403, (s, r))
    s, r = ayse.call("POST", "/api/access/owner-link")
    check("a guest cannot make an owner's sign-in link", s == 403, (s, r))

    # --- the password works after approval, from any browser; a new browser is reported to the owner once
    s, r = laptop.call("POST", "/api/giris/gir", {"email": "AYSE@selftest.example", "password": pw})
    ses, known = laptop.cookie("fs_session"), laptop.cookie("fs_known")
    check("a fresh browser signs in with the password: a session (until the browser closes) and the known-browser cookie, both HttpOnly",
          s == 200 and r == {"status": "ok", "name": "Ayşe Yılmaz"} and ses is not None and ses.has_nonstandard_attr("HttpOnly") and days_ahead(ses) is None
          and known is not None and known.has_nonstandard_attr("HttpOnly"), (s, r))
    s, me = laptop.call("GET", "/api/me")
    check("... /api/me: her name, a password, signed in by password", s == 200 and me["name"] == "Ayşe Yılmaz" and me["password"] is True
          and me["session"]["via"] == "sifre" and me["session"]["remember"] is False, me)
    box = mails()
    check("the owner gets one mail: yeni bir cihazdan girdi", len(box) == 2 and "yeni bir cihazdan girdi" in box[-1]["subject"], [m["subject"] for m in box])
    s, _ = laptop.call("POST", "/api/giris/cik")
    s2, _ = laptop.call("GET", "/api/me")
    check("signing out ends the session; the known-browser cookie stays", s == 200 and s2 == 401 and laptop.cookie("fs_known") is not None, (s, s2))
    s, _ = laptop.call("POST", "/api/giris/gir", {"email": "ayse@selftest.example", "password": pw})
    check("signing in again from the same browser: no mail", s == 200 and len(mails()) == 2, len(mails()))
    s, r = stranger.call("POST", "/api/giris/gir", {"email": "ayse@selftest.example", "password": pw}, headers={"Origin": "https://evil.example"})
    check("signing in from another site's page: refused", s == 403, (s, r))

    # --- the owner signs in: a link by mail, with the invite code; the session opens where the link is opened
    s, r = boss.call("POST", "/api/giris/sahip", {"email": "owner@selftest.example", "invite": INVITE})
    box = mails()
    gir = link_in(box[-1], "gir") if len(box) == 3 else ""
    check("the owner asks for a link: {status: sent}, and a mail with /gir/", s == 200 and r == {"status": "sent"} and bool(gir) and box[-1]["to"] == "owner@selftest.example", (r, box[-1:]))
    s, r = thief.call("POST", "/api/giris/sahip", {"email": "ayse@selftest.example", "invite": INVITE})
    check("... for a guest's address: the same answer, no mail", s == 200 and r == {"status": "sent"} and len(mails()) == 3, (r, len(mails())))
    s, r = thief.call("POST", "/api/giris/sahip", {"email": "owner@selftest.example", "invite": "YANLISKOD2"})
    check("... with a wrong invite code: 403", s == 403, (s, r))
    s, r = thief.call("POST", "/api/giris/iste", {"email": "owner@selftest.example", "name": "Ben", "password": "hirsiz olmak kolay", "invite": INVITE})
    pend = waiting(boss, "owner@selftest.example") if boss.cookie("fs_session") else {}
    check("the owner's address in the sign-up form: a code like anyone, no mail", s == 200 and set(r) == {"status", "code"} and len(mails()) == 3, (s, r))
    s, page = boss.call("GET", gir)
    check("opening the sign-in link signs nobody in yet; it offers 'beni hatırla', unticked",
          s == 200 and "Bu cihazda beni hatırla (30 gün)" in str(page) and "checked" not in str(page) and boss.cookie("fs_session") is None, s)
    s, page = boss.call("POST", gir, form={"remember": "1"})
    s2, me = boss.call("GET", "/api/me")
    check("pressing the button signs in the browser that opened the link, as the owner, remembered for 30 days",
          s == 200 and s2 == 200 and me["owner"] is True and me["email"] == "owner@selftest.example" and me["password"] is None
          and me["session"]["via"] == "baglanti" and abs((days_ahead(boss.cookie("fs_session")) or 0) - 30) < 0.1, (s, me))
    check("... and nothing waits for the owner from the sign-up form", not waiting(boss, "owner@selftest.example") and not pend, pend)
    s, r = thief.call("GET", "/api/giris/durum")
    check("the browser that typed the owner's address is still outside", r.get("status") in ("pending", "none") and thief.cookie("fs_session") is None, r)
    s, _ = thief.call("GET", "/api/me")
    check("... and stays outside", s == 401, s)
    s, page = thief.call("POST", gir, form={})
    check("the sign-in link works once", s == 404, s)
    fixture("age-mails", "owner@selftest.example", "2")              # past the minute between two links of the owner
    s, r = boss.call("POST", "/api/access/owner-link")
    box = mails()
    path = link_in(box[-1], "gir") if len(box) == 4 else ""
    check("owner: a link asked for in the app on the shared copy goes to the owner's mailbox, never into the answer",
          s == 200 and r == {"mailed": True, "minutes": 30} and bool(path) and box[-1]["to"] == "owner@selftest.example", (s, r, len(box)))
    phone = Browser()
    s, page = phone.call("POST", path, form={}) if path else (0, "")
    check("owner: a one-time link from the app, without 'beni hatırla': a session until the browser closes",
          bool(path) and s == 200 and phone.call("GET", "/api/me")[1].get("owner") is True and days_ahead(phone.cookie("fs_session")) is None, (r, s))

    # --- the owner's list; a second friend is refused, then let in
    s, r = mehmet.call("POST", "/api/giris/iste", {"email": "mehmet@selftest.example", "name": "Mehmet", "password": "sari limon agaci", "invite": INVITE})
    mcode = r.get("code", "")
    s, r = mehmet.call("POST", "/api/giris/iste", {"email": "mehmet@selftest.example", "name": "Mehmet", "password": "sari limon agaci", "invite": INVITE})
    check("asking twice in a row sends the owner one mail, not two", len(mails()) == 5, len(mails()))
    mcode2 = r.get("code", "")
    s, acc = boss.call("GET", "/api/access")
    waits = [x for x in acc["pending"] if x["email"] == "mehmet@selftest.example"] if s == 200 else []
    check("owner: sees who waits, with the codes on their screens, marked new", s == 200 and {x["code"] for x in waits} == {mcode, mcode2}
          and {x["note"] for x in waits} == {"new"}, acc.get("pending") if s == 200 else acc)
    people = {x["email"]: x for x in acc["people"]} if s == 200 else {}
    check("owner: sees who is in, with a password, and her live devices", people.get("ayse@selftest.example", {}).get("status") == "approved"
          and people["ayse@selftest.example"]["devices"] == 2 and people["ayse@selftest.example"]["has_password"] is True, people)
    check("owner: the invite link is ready to hand out", acc.get("invite", {}).get("link") == f"{PUBLISHED}/?davet={INVITE}" and acc["signin"] == "approval", acc.get("invite"))
    check("owner: the last sign-ins", any(x["result"] == "ok" and x["email"] == "ayse@selftest.example" for x in acc.get("logins", [])), acc.get("logins"))
    newest = max(waits, key=lambda x: x["id"]) if waits else {"id": 0}
    s, r = boss.call("POST", f"/api/access/requests/{newest['id']}", {"action": "deny"})
    check("owner: refuses a request from the app", s == 200 and r.get("status") == "denied", (s, r))
    s, r = mehmet.call("GET", "/api/giris/durum")
    check("the refused browser is told so", r == {"status": "denied"}, r)
    s, r = boss.call("POST", f"/api/access/requests/{newest['id']}", {"action": "approve"})
    check("an answered request cannot be answered again", s == 409, (s, r))
    mehmet.call("POST", "/api/giris/iste", {"email": "mehmet@selftest.example", "name": "Mehmet", "password": "sari limon agaci", "invite": INVITE})
    again = waiting(boss, "mehmet@selftest.example")
    boss.call("POST", f"/api/access/requests/{again.get('id', 0)}", {"action": "approve"})
    s, r = mehmet.call("GET", "/api/giris/durum")
    check("he asks again, the owner approves from the app, he is in", r == {"status": "approved", "name": "Mehmet"}, r)
    s, r = mehmet.call("GET", "/api/paper")
    check("each guest has their own things", s == 200 and r["accounts"] == [], r)
    s, r = mehmet.call("GET", f"/api/paper/{a1}")
    check("... and not each other's", s == 404, (s, r))

    # --- the trusted path is gone: an address that is in gets in from a new device only with its password
    other = Browser()
    s, r = other.call("POST", "/api/giris/iste", {"email": "Mehmet@SelfTest.example", "name": "", "invite": ""})
    check("an address that is in, typed alone: no way in (the old e-mail-only path)", s in (400, 403) and other.cookie("fs_session") is None, (s, r))
    s, r = other.call("POST", "/api/giris/iste", {"email": "mehmet@selftest.example", "name": "Mehmet", "password": "yepyeni bir sifre"})
    check("... a password without the invite code: 403", s == 403, (s, r))
    s, _ = other.call("GET", "/api/me")
    check("... and no session came of it", s == 401 and other.cookie("fs_session") is None, s)

    # --- a forgotten password: a new one with the invite code, the owner's approval, every session ends
    fixture("age-mails", "ayse@selftest.example", "11")              # the 10-minute gap between two mails about her
    reset, newpw = Browser(), "turuncu bulut gecesi"
    s, r = reset.call("POST", "/api/giris/iste", {"email": "ayse@selftest.example", "name": "Ayşe Y.", "password": newpw, "invite": INVITE})
    check("an address that is in asks again: exactly the shape of a new address's answer, and no session",
          s == 200 and isinstance(r, dict) and set(r) == {"status", "code"} and r["status"] == "pending" and reset.cookie("fs_session") is None
          and reset.call("GET", "/api/me")[0] == 401, (s, r))
    box = mails()
    check("the owner's mail: şifresini yenilemek istiyor, with the stored and the typed name", "Ayşe Yılmaz şifresini yenilemek istiyor" in box[-1]["subject"]
          and "Kayıtlı ad: Ayşe Yılmaz" in box[-1]["text"] and "Yazılan ad: Ayşe Y." in box[-1]["text"], box[-1]["subject"])
    req = waiting(boss, "ayse@selftest.example")
    check("owner: the request is a reset, with the stored name", req.get("note") == "reset" and req.get("stored_name") == "Ayşe Yılmaz", req)
    s, page = stranger.call("GET", link_in(box[-1], "onay"))
    check("the owner's page for it: both names, no block button", s == 200 and "Kayıtlı ad" in str(page) and "Yazılan ad" in str(page)
          and "Reddet ve bu adresi engelle" not in str(page), s)
    s, r = boss.call("POST", f"/api/access/requests/{req.get('id', 0)}", {"action": "block"})
    check("owner: blocking from a reset request is refused (409)", s == 409, (s, r))
    s, r = boss.call("POST", f"/api/access/requests/{req.get('id', 0)}", {"action": "approve"})
    s2, _ = ayse.call("GET", "/api/me")
    s3, _ = laptop.call("GET", "/api/me")
    check("approving it ends every other session of hers at once", s == 200 and (s2, s3) == (401, 401), (s, s2, s3))
    s, r = reset.call("GET", "/api/giris/durum")
    check("the browser that asked is let in", r == {"status": "approved", "name": "Ayşe Yılmaz"}, r)
    fresh = Browser()
    s, r = fresh.call("POST", "/api/giris/gir", {"email": "ayse@selftest.example", "password": pw})
    wrong_once.append(Browser.bodies[-1])
    s2, _ = fresh.call("POST", "/api/giris/gir", {"email": "ayse@selftest.example", "password": newpw})
    check("the old password → 401, the new one → 200", (s, s2) == (401, 200), (s, s2))

    # --- the owner's tools: clear a password (with or without the sessions), a new device of an address without one
    mehmet2 = Browser()
    mehmet2.call("POST", "/api/giris/gir", {"email": "mehmet@selftest.example", "password": "sari limon agaci"})
    s, r = boss.call("POST", "/api/access/people", {"email": "mehmet@selftest.example", "action": "clear-password"})
    s2, me = mehmet.call("GET", "/api/me")
    s3, r3 = Browser().call("POST", "/api/giris/gir", {"email": "mehmet@selftest.example", "password": "sari limon agaci"})
    wrong_once.append(Browser.bodies[-1])
    check("owner clears a password: the session goes on, asking for one; the old password → 401",
          s == 200 and s2 == 200 and me["password"] is False and s3 == 401, (s, s2, me.get("password") if isinstance(me, dict) else me, s3))
    s, r = boss.call("GET", "/api/access/sessions?email=mehmet@selftest.example")
    vias = {x["via"] for x in r.get("sessions", [])} if isinstance(r, dict) else set()
    check("owner: a person's sessions, with how each was opened", s == 200 and {"onay", "sifre"} <= vias, r)
    m2 = mehmet2.session_id()
    s, r = boss.call("POST", f"/api/access/sessions/{m2}/end")
    s2, _ = mehmet2.call("GET", "/api/me")
    check("owner ends one session: that browser is out", s == 200 and s2 == 401, (s, r, s2))
    fixture("age-mails", "mehmet@selftest.example", "11")           # the 10-minute gap between two mails about him
    newdev = Browser()
    s, r = newdev.call("POST", "/api/giris/iste", {"email": "mehmet@selftest.example", "name": "Memo", "password": "kirmizi kayik gezisi", "invite": INVITE})
    box = mails()
    req = waiting(boss, "mehmet@selftest.example")
    check("an address that is in without a password asks: yeni bir cihazdan girmek istiyor", s == 200 and "yeni bir cihazdan girmek istiyor" in box[-1]["subject"]
          and req.get("note") == "device", (box[-1]["subject"], req))
    s, r = boss.call("POST", f"/api/access/requests/{req.get('id', 0)}", {"action": "block"})
    check("owner: blocking from it is refused (409)", s == 409, (s, r))
    s, r = boss.call("POST", f"/api/access/requests/{req.get('id', 0)}", {"action": "approve"})
    s2, me = mehmet.call("GET", "/api/me")
    check("approving it sets the password and keeps his other sessions", s == 200 and s2 == 200 and me["password"] is True, (s, s2))
    s, r = newdev.call("GET", "/api/giris/durum")
    s2, _ = Browser().call("POST", "/api/giris/gir", {"email": "mehmet@selftest.example", "password": "kirmizi kayik gezisi"})
    check("... and the new password works from anywhere", r.get("status") == "approved" and s2 == 200, (r, s2))
    s, r = boss.call("POST", "/api/access/people", {"email": "mehmet@selftest.example", "action": "clear-password", "end_sessions": True})
    s2, _ = mehmet.call("GET", "/api/me")
    check("owner clears a password and ends the sessions", s == 200 and s2 == 401, (s, s2))

    # --- one answer for every failure
    yusuf, kemal = Browser(), Browser()
    yusuf.call("POST", "/api/giris/iste", {"email": "yusuf@selftest.example", "name": "Yusuf", "password": "mor dag yolu uzun", "invite": INVITE})
    kemal.call("POST", "/api/giris/iste", {"email": "kemal@selftest.example", "name": "Kemal", "password": "beyaz kum tepesi", "invite": INVITE})
    boss.call("POST", f"/api/access/requests/{waiting(boss, 'kemal@selftest.example').get('id', 0)}", {"action": "approve"})
    s, r = boss.call("POST", "/api/access/people", {"email": "kemal@selftest.example", "action": "block"})
    check("owner: takes a person's access back", s == 200, (s, r))
    s, r = kemal.call("GET", "/api/giris/durum")
    check("the blocked person's waiting browser gets nothing", r.get("status") != "approved" and kemal.cookie("fs_session") is None, r)
    guess = Browser()
    for email, password in (("nobody@selftest.example", pw), ("owner@selftest.example", pw), ("ayse@selftest.example", "yanlis sifre burada"),
                            ("yusuf@selftest.example", "mor dag yolu uzun"), ("kemal@selftest.example", "beyaz kum tepesi"),
                            ("mehmet@selftest.example", "kirmizi kayik gezisi")):
        s, r = guess.call("POST", "/api/giris/gir", {"email": email, "password": password})
        wrong_once.append(Browser.bodies[-1] if s == 401 else f"{s} {r}")
    check("one answer for every failure: unknown, the owner, a wrong password, waiting, blocked, no password (anymore)",
          len(set(wrong_once)) == 1 and wrong_once[0] == '{"error":"E-posta ya da şifre hatalı."}' and guess.cookie("fs_session") is None, wrong_once)
    before = len(mails())
    s, r = kemal.call("POST", "/api/giris/iste", {"email": "kemal@selftest.example", "name": "Kemal", "password": "beyaz kum tepesi", "invite": INVITE})
    s2, st = kemal.call("GET", "/api/giris/durum")
    check("a blocked address is answered like anyone else, and waits in silence",
          s == 200 and st.get("status") == "pending" and len(mails()) == before and not waiting(boss, "kemal@selftest.example"), (r, st))
    boss.call("POST", "/api/access/people", {"email": "kemal@selftest.example", "action": "unblock"})
    kemal.call("POST", "/api/giris/iste", {"email": "kemal@selftest.example", "name": "Kemal", "password": "beyaz kum tepesi", "invite": INVITE})
    check("unblocked: he may ask again, and waits for approval like the first time",
          bool(waiting(boss, "kemal@selftest.example")) and kemal.call("GET", "/api/me")[0] == 401, waiting(boss, "kemal@selftest.example"))

    # --- lifetimes (the fixture ages every session of the address that is not revoked)
    zeynep, zr = Browser(), Browser()
    zeynep.call("POST", "/api/giris/iste", {"email": "zeynep@selftest.example", "name": "Zeynep", "password": "pembe deniz feneri", "invite": INVITE})
    boss.call("POST", f"/api/access/requests/{waiting(boss, 'zeynep@selftest.example').get('id', 0)}", {"action": "approve"})
    zeynep.call("GET", "/api/giris/durum")
    fixture("age", "zeynep@selftest.example", "10800", "10800")
    s, _ = zeynep.call("GET", "/api/me")
    check("not remembered, unused for 3 hours: out", s == 401, s)
    zr.call("POST", "/api/giris/gir", {"email": "zeynep@selftest.example", "password": "pembe deniz feneri", "remember": True})
    fixture("age", "zeynep@selftest.example", str(3 * 86400), "60")
    s, _ = zr.call("GET", "/api/me")
    check("remembered, 3 days old: in", s == 200, s)
    fixture("age", "zeynep@selftest.example", str(3 * 86400), str(15 * 86400))
    s, _ = zr.call("GET", "/api/me")
    check("remembered, unused for 15 days: out", s == 401, s)
    old = Browser()
    planted = fixture("plant-unapproved", "zeynep@selftest.example")     # remember NULL: a session made before v2
    old.jar.set_cookie(http.cookiejar.Cookie(0, "fs_session", planted["token"], None, False, "127.0.0.1", False, False, "/", True, False, None, False, None, None, {}))
    fixture("age", "zeynep@selftest.example", str(10 * 86400), "0")
    s, _ = old.call("GET", "/api/me")
    fixture("age", "zeynep@selftest.example", str(46 * 86400), "0")
    s2, _ = old.call("GET", "/api/me")
    check("a session made before v2: 10 days old in, 46 days old out", (s, s2) == (200, 401), (s, s2))

    # --- the profile
    s, p = reset.call("GET", "/api/me/profile")
    check("profile: a guest's, with the invite code and this session first", s == 200 and p["kind"] == "guest" and p["invite"] == INVITE
          and p["sessions"][0]["current"] is True and p["password"]["set"] is True and p["password"]["can_set"] is True, p)
    s, r = reset.call("POST", "/api/me/name", {"name": "<b>Ayşe</b>"})
    s2, me = reset.call("GET", "/api/me")
    check("profile: a name is stored as text, never markup", s == 200 and "<b>" not in r["name"] and me["name"] == r["name"], (r, me.get("name")))
    s, r = reset.call("POST", "/api/me/password", {"current": "yanlis sifre bu", "password": "lacivert gece mavisi", "end_others": True})
    s2, _ = reset.call("GET", "/api/me")
    check("profile: a wrong current password is 400 (not 401), and she stays in", s == 400 and s2 == 200, (s, r, s2))
    s, r = reset.call("POST", "/api/me/password", {"current": newpw, "password": "12345678"})
    check("profile: a weak password is refused", s == 400, (s, r))
    s, r = reset.call("POST", "/api/me/password", {"current": newpw, "password": "lacivert gece mavisi", "end_others": True})
    s2, _ = fresh.call("GET", "/api/me")
    s3, _ = reset.call("GET", "/api/me")
    check("profile: a new password with 'end the others': the other browser is out, this one in", s == 200 and r.get("ended", 0) >= 1 and (s2, s3) == (401, 200), (r, s2, s3))
    s, r = boss.call("POST", "/api/me/password", {"password": "sahip sifresi olmaz"})
    check("profile: the owner has no password (403)", s == 403, (s, r))
    s, r = reset.call("POST", f"/api/me/sessions/{phone.session_id()}/end")
    check("profile: ending another person's session is 404", s == 404, (s, r))
    s, r = reset.call("POST", "/api/me/sessions/end-others")
    check("profile: ending the other sessions", s == 200 and "ended" in r, (s, r))

    # --- a session the old e-mail-only path opened
    can = Browser()
    can.call("POST", "/api/giris/iste", {"email": "can@selftest.example", "name": "Can", "password": "gri bulut yagmuru", "invite": INVITE})
    boss.call("POST", f"/api/access/requests/{waiting(boss, 'can@selftest.example').get('id', 0)}", {"action": "approve"})
    boss.call("POST", "/api/access/people", {"email": "can@selftest.example", "action": "clear-password", "end_sessions": True})
    planted = fixture("plant-unapproved", "can@selftest.example")
    fixture("mark")
    old = Browser()
    old.jar.set_cookie(http.cookiejar.Cookie(0, "fs_session", planted["token"], None, False, "127.0.0.1", False, False, "/", True, False, None, False, None, None, {}))
    s, me = old.call("GET", "/api/me")
    check("old path: the session works, marked onaysiz", s == 200 and me["session"]["via"] == "onaysiz" and me["password"] is False, me)
    s, r = old.call("POST", "/api/me/password", {"password": "kirmizi elma bahcesi"})
    s2, r2 = old.call("POST", "/api/me/sessions/end-others")
    check("old path: no first password and no ending other sessions until the owner vouches (403)", (s, s2) == (403, 403), (s, r, s2, r2))
    s, acc = boss.call("GET", "/api/access")
    check("owner: the session is listed as opened without approval", any(x["session_id"] == planted["session"] for x in acc.get("legacy", [])), acc.get("legacy"))
    s, r = boss.call("POST", f"/api/access/sessions/{planted['session']}/vouch")
    s2, r2 = old.call("POST", "/api/me/password", {"password": "kirmizi elma bahcesi"})
    check("owner vouches ('Tanıdık'): now the password can be set", s == 200 and s2 == 200, (s, r, s2, r2))
    # fail closed: a session the old copy opens during the deploy (after this copy's schema mark), and one that came
    # 100 s after its request (the old code mailed the owner first)
    planted = fixture("plant-unapproved", "can@selftest.example", "0", "0")
    over = Browser()
    over.jar.set_cookie(http.cookiejar.Cookie(0, "fs_session", planted["token"], None, False, "127.0.0.1", False, False, "/", True, False, None, False, None, None, {}))
    s, r = over.call("POST", "/api/me/sessions/end-others")
    s2, _ = old.call("GET", "/api/me")
    check("deploy overlap: an unmarked session of the old path ends no other session (403)", s == 403 and s2 == 200, (s, r, s2))
    planted = fixture("plant-unapproved", "can@selftest.example", "2", "100")
    fixture("mark")
    slow = Browser()
    slow.jar.set_cookie(http.cookiejar.Cookie(0, "fs_session", planted["token"], None, False, "127.0.0.1", False, False, "/", True, False, None, False, None, None, {}))
    s, me = slow.call("GET", "/api/me")
    check("old path, slow mail: a session 100 s after its request is marked onaysiz", s == 200 and me["session"]["via"] == "onaysiz", me)

    # --- the real Binance network is the owner's (PR2)
    s, r = reset.call("POST", "/api/exchange/keys", {"network": "live", "api_key": "a" * 64, "api_secret": "b" * 64, "ack": "canli-v1"})
    check("binance: a guest cannot connect a live key (403)", s == 403, (s, r))
    s, r = reset.call("POST", "/api/exchange/order", {"network": "live", "symbol": "BTCUSDT", "side": "buy", "quote_usdt": 10})
    check("binance: a guest's live buy: 403 or 404 (no key)", s in (403, 404), (s, r))
    s, r = reset.call("POST", "/api/exchange/bots", {"network": "live", "mode": "daily", "strategy_id": 1, "budget_usdt": 50})
    check("binance: a guest's live bot: 403 or 404 (no key)", s in (403, 404), (s, r))
    s, r = boss.call("POST", "/api/exchange/keys", {"network": "live", "api_key": "a" * 64, "api_secret": "b" * 64})
    check("binance: the owner without the acknowledgement: 400", s == 400, (s, r))

    # --- the quote: the last price known when Yahoo fails (PR3)
    docker("exec", NAME, "sh", "-c", "rm -f /tmp/finsent_quote_THYAO.json /tmp/finsent_bars_THYAO_IS_*; : > /tmp/finsent_down_yahoo; chmod 666 /tmp/finsent_down_yahoo", quiet=True)
    s, r = reset.call("GET", "/api/quote/THYAO")
    check("quote: Yahoo down, /api/quote/THYAO answers 200 with the last price known", s == 200 and isinstance(r, dict) and r.get("stale") is True
          and r.get("stale_from") in ("live", "cache", "close"), (s, r if not isinstance(r, dict) else {k: r.get(k) for k in ("stale", "stale_from", "as_of")}))
    docker("exec", NAME, "rm", "-f", "/tmp/finsent_down_yahoo", quiet=True)

    # --- nothing of a hash ever goes out; writes come from the app's own pages
    check("no answer carries a password hash", not any("$2y$" in b or "$argon2" in b for b in Browser.bodies), "")
    s, r = Browser().call("POST", "/api/giris/gir", {"email": "ayse@selftest.example", "password": "x"}, headers={"Origin": "https://evil.example"})
    check("signing in from another site's page: 403", s == 403, (s, r))

    # --- the owner's own link from the app on another device, signing out
    s, r = boss.call("POST", "/api/access/invite")
    check("an invite code fixed in the settings is not changed from the app", s == 400, (s, r))
    s, r = boss.call("POST", "/api/giris/cik")
    check("signing out ends the session", s == 200 and boss.call("GET", "/api/me")[0] == 401, (s, r))
    s, r = phone.call("GET", "/api/me")
    check("... of that browser only", s == 200, s)

    # --- limits, last: failed sign-ins, then guessing the invite code
    g = Browser()
    codes = [g.call("POST", "/api/giris/gir", {"email": "zeynep@selftest.example", "password": f"yanlis sifre {i}"})[0] for i in range(6)]
    s, r = g.call("POST", "/api/giris/gir", {"email": "zeynep@selftest.example", "password": "pembe deniz feneri"})
    check("5 wrong passwords: 401 five times, then 429; the right one waits too", codes == [401] * 5 + [429] and s == 429, (codes, s))
    codes = [g.call("POST", "/api/giris/gir", {"email": "ghost@selftest.example", "password": f"tahmin {i} olsun"})[0] for i in range(6)]
    check("an unknown address gets the same sequence", codes == [401] * 5 + [429], codes)
    fixture("age-fails", "zeynep@selftest.example", "20")
    fixture("plant-fails", "zeynep@selftest.example", "14")         # 19 failures today, none in the last 15 minutes
    before = len(mails())
    s, _ = zr.call("POST", "/api/giris/gir", {"email": "zeynep@selftest.example", "password": "yanlis bir daha"})   # a browser she used before
    s2, _ = zr.call("POST", "/api/giris/gir", {"email": "zeynep@selftest.example", "password": "yanlis bir daha 2"})
    flood = [m for m in mails()[before:] if "çok sayıda hatalı şifre denemesi" in m["subject"]]
    check("the 20th failure of the day mails the owner, once", (s, s2) == (401, 401) and len(flood) == 1, (s, s2, len(flood)))
    s, r = Browser().call("POST", "/api/giris/gir", {"email": "zeynep@selftest.example", "password": "pembe deniz feneri"})
    check("a fresh browser is refused for the rest of the day", s == 429, (s, r))
    s, _ = zr.call("POST", "/api/giris/gir", {"email": "zeynep@selftest.example", "password": "pembe deniz feneri"})
    check("a browser she used before still gets in", s == 200, s)
    codes = [stranger.call("POST", "/api/giris/iste", {"email": "x@selftest.example", "name": "X", "password": pw, "invite": f"TAHMIN{i:04d}"})[0] for i in range(9)]
    check("wrong codes are refused one by one, then the address is made to wait", codes[:8] == [403] * 8 and codes[8] == 429, codes)
    s, r = stranger.call("POST", "/api/giris/iste", {"email": "x@selftest.example", "name": "X", "password": pw, "invite": INVITE})
    check("... and while it waits even the right code is not looked at", s == 429, (s, r))


def run_checks(ayse: str, mehmet: str, owner: str, bad: dict[str, str]) -> None:
    # --- nothing without a valid token
    for path in ("/api/health", "/api/me", "/api/overview", "/api/paper", "/api/takas", "/api/strategies", "/api/live", "/api/metals", "/api/host-status", "/api/viop"):
        s, _ = call("GET", path)
        check(f"no token: GET {path} is refused", s == 401, s)
    s, _ = call("POST", "/api/agent", body={"message": "merhaba"})
    check("no token: the assistant is refused", s == 401, s)
    s, _ = call("POST", "/api/agent/plan", body={"tool": "propose_paper_change", "args": {"account_id": 1, "action": "delete"}})
    check("no token: the assistant prices no plan", s == 401, s)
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
    check("guest: an alarm level no RSI can reach is refused", s == 400, (s, r))
    s, r = call("POST", "/api/alerts", ayse, {"symbol": "THYAO", "kind": "rsi_above", "value": 100, "note": "<b>not</b>"})      # RSI never passes 100: it cannot fire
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
    # the assistant's plans (POST /api/agent/plan prices one with no model call): the same wall, and the same answer
    # for "not yours" as for "no such portfolio"
    for tool, args in (("propose_paper_orders", {"account_id": a1, "equalize": True}), ("propose_paper_change", {"account_id": a1, "action": "delete"}),
                       ("propose_paper_change", {"account_id": 999999, "action": "delete"})):
        s, r = call("POST", "/api/agent/plan", mehmet, {"tool": tool, "args": args})
        check(f"other guest: no {tool} plan for portfolio {args['account_id']}", s == 409 and "portföy yok" in str(r), (s, r))
    s, r = call("POST", "/api/agent/plan", ayse, {"tool": "propose_paper_change", "args": {"account_id": a1, "action": "reset"}})
    plan = r.get("plan", {}) if isinstance(r, dict) else {}
    check("guest: a plan for their own portfolio is priced (and writes nothing: see 'untouched' below)",
          s == 200 and plan.get("kind") == "paper_manage" and plan.get("account", {}).get("id") == a1 and plan["account"].get("trade_count") == 1, (s, r))
    s, r = call("POST", "/api/agent/plan", ayse, {"tool": "get_paper_account", "args": {"account_id": a1}})
    check("the plan address prices plans only, it is not a door to the assistant's other tools", s == 400, (s, r))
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
