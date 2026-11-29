"""Fetch fund portfolio report files from KAP in one queue (one client, the project's request interval).

Usage: python scripts/fund_backfill.py list:2026-08-29:2026-11-28 company:<key> 2026-09 2026-08 2026-10:all
  list:<from>:<to>   record KAP's listing for every day of the range not listed yet (no files)
  company:<KEY>      every listed report of one management company's funds
  <month>[:all]      the month's reports (":all" also the fund types that hold no shares)
Files are only stored (read=False); texts are extracted and parsed afterwards. When KAP keeps
refusing, the run waits and tries what is left again.
"""
import json
import logging
import sys
import time
from datetime import date

from finsent import funds
from finsent.config import get_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("fund_backfill")
settings = get_settings()


def month_tasks(period: str, everything: bool) -> list:
    conn = funds.connect(settings, readonly=True)
    try:
        return funds.plan(conn, period, everything=everything)
    finally:
        conn.close()


def company_tasks(key: str) -> list:
    conn = funds.connect(settings, readonly=True)
    try:
        as_of = conn.execute("SELECT MAX(as_of) FROM tefas").fetchone()[0]
        codes = [code for code, name in conn.execute("SELECT code, name FROM tefas WHERE as_of = ?", (as_of,))
                 if funds.founder_key(funds.company_from_name(name)) == key]
        marks = ",".join("?" * len(codes))
        rows = conn.execute(f"""SELECT idx, code FROM disclosure WHERE code IN ({marks})
                                   AND idx NOT IN (SELECT idx FROM raw) AND idx NOT IN (SELECT idx FROM failed) ORDER BY idx""", codes).fetchall()
        return [(int(i), c) for i, c in rows]
    finally:
        conn.close()


def fetch(label: str, tasks_of) -> dict:
    runs = []
    for attempt in range(1, 9):
        tasks = tasks_of()
        if not tasks:
            break
        log.info("%s: %d reports to fetch (attempt %d)", label, len(tasks), attempt)
        out = funds.fetch_reports(settings, tasks, read=False)
        runs.append(out)
        log.info("%s: %s", label, json.dumps(out, default=str))
        left = len(tasks_of())
        if not left:
            break
        wait = 900 if left < len(tasks) else 1800       # refused or failed on the way: give the source a rest
        log.warning("%s: %d reports still missing, waiting %d s", label, left, wait)
        time.sleep(wait)
    return {"runs": runs, "left": len(tasks_of())}


summary = {}
for arg in sys.argv[1:]:
    kind, _, rest = arg.partition(":")
    if kind == "list":
        start, end = (date.fromisoformat(x) for x in rest.split(":"))
        conn = funds.connect(settings)
        try:
            new = funds.list_days(conn, funds.KapFunds(settings), start, end)
        finally:
            conn.close()
        summary[arg] = {"newly_listed": new}
    elif kind == "company":
        summary[arg] = fetch(arg, lambda: company_tasks(rest))
    else:
        summary[arg] = fetch(arg, lambda: month_tasks(kind, rest == "all"))
    print(json.dumps({arg: summary[arg]}, indent=1, default=str), flush=True)
print("DONE", json.dumps({k: v.get("left", v.get("newly_listed")) for k, v in summary.items()}), flush=True)
