"""The ``follow`` job: the always-on copy trades the paper portfolios that follow the model basket.

Those portfolios are personal rows (``paper_accounts``, ``paper_trades``) that only the app
writes: its paper engine sizes an order, charges the fee and keeps the trade log. The desktop's
follower (``basket_follow.py``) drove its own home copy through the page's API as the owner. This
host cannot sign in to the always-on copy and holds no secret of it. What it can do is write to
the database, which only the owner's machines can. So:

  1. it reads the basket in force (``research_results['model_basket']``) and counts the portfolios
     that follow it and are not at this signal yet (``paper_accounts.basket_signal``, written by
     the copy in the same transaction as the trades);
  2. when one is behind, it writes ``app_settings.job_token`` = the SHA-256 of a random token,
     what the token is for and when it ends (five minutes, by the database's clock) and asks the
     copy once: ``POST /api/jobs/basket-follow`` with the token in a header;
  3. the copy checks hash, purpose and time, removes the row (the token works once) and brings
     every portfolio that is behind to the basket through its own engine, one transaction each
     (``backend/src/JobToken.php``, ``backend/src/Services/BasketFollow.php``);
  4. the answer is counts only; this host keeps them with the signal day in
     ``app_settings.basket_follow`` (the freshness view reads it) and removes what is left of the token.

Nothing is asked of the copy on the signal day itself (the basket is traded from the next session
on, the rule its evidence was measured under), when no portfolio follows the basket, or when every
one of them is at the signal already. A portfolio that starts following later, or is reset, is
behind again and is brought to the basket by the next evening's run.

Only for the cloud target with the copy's address known (``FINSENT_CLOUD_URL``, or what the copy
recorded about itself). On the local development database the job answers "skipped" unless
``FINSENT_CLOUD_URL`` names a copy on this machine (http://localhost:8080: a test).

Strategy followers (``paper_follow.py``) are not moved: they need the strategy runner.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import time
from datetime import datetime

import pymysql

from . import cloud, mysql_sink
from .config import Settings

log = logging.getLogger(__name__)

TOKEN_KEY = "job_token"            # backend/src/JobToken.php reads it
STATE_KEY = "basket_follow"        # the last answer of the copy: {"signal", "at", "status", counts}
PURPOSE = "basket-follow"
PATH = "/api/jobs/basket-follow"
TOKEN_SECONDS = 300                # the copy refuses a token that ends more than ten minutes ahead
USER_AGENT = "finsent/1.0 (personal research project)"
WAKE_TRIES = 6                     # a sleeping free host needs about a minute: asked again while the token lives
WAKE_WAIT = 30.0
LOCAL_COPY = re.compile(r"http://(127\.0\.0\.1|localhost)(:\d+)?")


# --------------------------------------------------------------------------- pure pieces (tested)
def signal_of(payload: dict | None) -> dict | None:
    """The basket's signal as this job needs it, or None when there is no basket to follow:
    ``{"date", "tradable": whether a session after the signal day has closed}``."""
    sig = (payload or {}).get("signal") if isinstance(payload, dict) else None
    if not isinstance(sig, dict) or not re.fullmatch(r"\d{4}-\d\d-\d\d", str(sig.get("date") or "")) or not (payload or {}).get("basket"):
        return None
    return {"date": str(sig["date"]), "tradable": bool(sig.get("tradable_from")) and not sig.get("pending")}


def due(signal: dict | None, following: int | None, behind: int | None, state: dict | None) -> tuple[bool, str, str | None]:
    """(ask the copy now, why or why not, what is settled without asking). ``following``:
    portfolios that follow the basket; ``behind``: those of them that are not at this signal. Both
    None when the database could not say (the column is added by the copy the first time it
    follows): then the signal day decides, against the last one this host had followed
    (``state``). The third value is the status to keep for this signal when nothing has to be
    asked because nothing is owed: "nobody" (no portfolio follows) or "unchanged" (all are at it)."""
    if signal is None:
        return False, "no model basket yet", None
    if not signal["tradable"]:
        return False, f"traded from the next session on: the basket of {signal['date']}", None
    if following == 0:
        return False, "no portfolio follows the model basket", "nobody"
    if behind is None:
        followed = str((state or {}).get("signal") or "")
        if followed >= signal["date"]:
            return False, f"followed already: the basket of {signal['date']}", None
        return True, f"the basket of {signal['date']} is newer than the last one followed ({followed or 'none'})", None
    if behind == 0:
        return False, f"every following portfolio is at the basket of {signal['date']}", "unchanged"
    return True, f"{behind} of {following} following portfolios are not at the basket of {signal['date']}", None


def token_row(token: str, until: int, purpose: str = PURPOSE) -> str:
    """What app_settings.job_token holds for ``token``: its hash, never the token."""
    return json.dumps({"hash": hashlib.sha256(token.encode()).hexdigest(), "purpose": purpose, "until": int(until)}, separators=(",", ":"))


def copy_address(target: str, named: str | None, recorded: str | None) -> tuple[str | None, str | None]:
    """(the copy's address, or None and why not). The cloud target: the address named in
    FINSENT_CLOUD_URL, else the one the copy recorded in its database. Any other target: only a
    copy on this machine that FINSENT_CLOUD_URL names (a test); the always-on copy reads another
    database and would refuse a token written here."""
    named = cloud.clean_url(named) if (named or "").strip() else None
    if target == "cloud":
        url = named or cloud.clean_url(recorded)
        return (url, None) if url else (None, "the copy's address is not known: name it in FINSENT_CLOUD_URL, or open the copy once")
    if named and LOCAL_COPY.fullmatch(named):
        return named, None
    return None, "the target is not the cloud database"


def counts(answer: dict) -> dict:
    """The copy's answer as this job keeps it: its status and its counts, nothing else."""
    out = {"status": str(answer.get("status") or "")[:16], "signal": str(answer.get("signal") or "")[:10] or None}
    for key in ("following", "applied", "already", "failed", "orders", "left_out", "locked"):
        value = answer.get(key)
        out[key] = int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0
    return out


def ask(url: str, token: str, post=cloud._post, wait=time.sleep, tries: int = WAKE_TRIES) -> tuple[int, dict | None]:
    """One request to the copy, asked again only while nobody but the host's front door has
    answered (asleep, waking, deploying): the token is still unused then. Any answer of the copy
    itself ends the asking, since the token is spent with it."""
    headers = {"X-FinSent-Job": token, "User-Agent": USER_AGENT, "Accept": "application/json"}
    status, body = 0, None
    for attempt in range(1, tries + 1):
        status, body = post(f"{url}{PATH}", headers, {})
        asleep = status in (0, 502, 503, 504) or (status == 200 and body is None)      # a waking host answers with a page of its own
        if not asleep:
            break
        if attempt < tries:
            log.info("follow: the copy did not answer (HTTP %s), try %d of %d", status, attempt, tries)
            wait(WAKE_WAIT)
    return status, body


# --------------------------------------------------------------------------- the database's side
def _read(conn) -> tuple[dict | None, int | None, int | None, dict, str | None]:
    """(basket payload, following, behind, this job's last state, the copy's recorded address)."""
    payload = None
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT payload FROM research_results WHERE rkey = %s", ("model_basket",))
            row = cur.fetchone()
        payload = json.loads(row[0]) if row else None
    except (pymysql.err.ProgrammingError, ValueError) as exc:
        mysql_sink.quiet_rollback(conn)
        log.info("follow: the model basket was not read: %s", str(exc)[:120])
    signal = signal_of(payload)
    following = behind = None
    if signal:
        try:                                   # a few rows: a portfolio table, not a market table
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*), COALESCE(SUM(basket_signal IS NULL OR basket_signal <> %s), 0) FROM paper_accounts "
                            "WHERE model_basket = 1 AND market = 'bist'", (signal["date"],))
                following, behind = (int(v) for v in cur.fetchone())
        except (pymysql.err.ProgrammingError, pymysql.err.OperationalError) as exc:
            # no basket_signal column (the copy adds it the first time it follows) or no portfolio table yet
            mysql_sink.quiet_rollback(conn)
            log.info("follow: the following portfolios were not counted: %s", str(exc)[:120])
    try:
        state = json.loads(cloud.setting(conn, STATE_KEY) or "{}")
    except ValueError:
        state = {}
    return payload, following, behind, state if isinstance(state, dict) else {}, cloud.setting(conn, cloud.URL_KEY)


def _mint(conn) -> tuple[str, str]:
    """A new token and the row that stands for it, written and committed. The end is stamped by the database's clock."""
    token = secrets.token_hex(32)
    with conn.cursor() as cur:
        cur.execute("SELECT UNIX_TIMESTAMP()")
        until = int(cur.fetchone()[0]) + TOKEN_SECONDS
    row = token_row(token, until)
    cloud.set_setting(conn, TOKEN_KEY, row)
    return token, row


def _burn(settings: Settings, row: str) -> None:
    """Removes this run's token row when the copy did not (it never got the request, or refused it)."""
    try:
        with mysql_sink.connect(settings) as conn, conn.cursor() as cur:
            cur.execute(f"DELETE FROM `{cloud.SETTINGS}` WHERE k = %s AND v = %s", (TOKEN_KEY, row))
    except pymysql.err.MySQLError as exc:      # it ends by itself in a few minutes
        log.warning("follow: the token's row was not removed (it ends in %d s): %s", TOKEN_SECONDS, str(exc)[:120])


def run(settings: Settings, now: datetime, post=cloud._post, wait=time.sleep) -> dict:
    target = os.environ.get("FINSENT_TARGET") or ("cloud" if settings.mysql_tls else "local")
    started = time.monotonic()
    with mysql_sink.connect(settings) as conn:
        payload, following, behind, state, recorded = _read(conn)
        url, why = copy_address(target, os.environ.get("FINSENT_CLOUD_URL"), recorded)
        if url is None:
            return {"ok": True, "skipped": why}
        signal = signal_of(payload)
        go, reason, settled = due(signal, following, behind, state)
        if not go:
            out = {"ok": True, "skipped": reason}
            if signal:
                out["signal"] = signal["date"]
            # nothing is owed for this signal: kept once, so the freshness view knows the basket is followed
            if settled and state.get("signal") != signal["date"]:
                kept = {"status": settled, "signal": signal["date"], "following": following or 0, "at": f"{now:%Y-%m-%d %H:%M:%S}"}
                cloud.set_setting(conn, STATE_KEY, json.dumps(kept, separators=(",", ":")))
            return out
        token, row = _mint(conn)
    # no connection is held while the copy works: waking it can take a minute, and the cloud database drops an idle one
    try:
        status, body = ask(url, token, post, wait)
    finally:
        _burn(settings, row)
    out: dict = {"ok": False, "signal": signal["date"], "why": reason}
    if status == 200 and body is not None and body.get("status"):
        res = counts(body)
        # "pending": the copy's database does not hold the closes of the first tradable day yet; asked again tomorrow
        out |= res | {"ok": res["status"] in ("applied", "unchanged", "pending") and not res["failed"]}
        with mysql_sink.connect(settings) as conn:
            cloud.set_setting(conn, STATE_KEY, json.dumps(res | {"at": f"{now:%Y-%m-%d %H:%M:%S}"}, separators=(",", ":")))
    elif status in (401, 403):
        out["error"] = ("the copy refused the token: it must read the same database this host writes to, "
                        "and run the code that knows /api/jobs/basket-follow")
    elif status in (404, 405):
        out["error"] = "the copy does not know /api/jobs/basket-follow: it runs code from before the follower. Deploy the new code."
    elif status == 429:
        out["stopped"] = "the copy's job door is closed for the hour (too many refused requests): tried again at the next run"
    elif status in (0, 502, 503, 504) or body is None:
        out["error"] = f"the copy did not answer (asleep, deploying or down): asked {WAKE_TRIES} times"
    else:
        out["error"] = f"the copy answered HTTP {status}: {str((body or {}).get('error') or '')[:120]}"
    out["seconds"] = round(time.monotonic() - started, 1)
    log.info("follow: %s", {k: v for k, v in out.items() if k != "why"})
    return out
