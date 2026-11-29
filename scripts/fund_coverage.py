"""Numbers for the fund notes (docs/fonlar.md): coverage by month, layouts, how each file was read, what stays unread.

    python scripts/fund_coverage.py
"""
import collections
import re
import zlib

import pandas as pd

from finsent import fund_reports as fr
from finsent import funds
from finsent.config import get_settings

s = get_settings()
c = funds.connect(s, readonly=True)
tick, isins = funds.known_tickers(s), funds.known_isins(c)
raw = {r[0] for r in c.execute("SELECT idx FROM raw")}
failed = dict(c.execute("SELECT idx, reason FROM failed"))
rep = pd.read_sql_query("SELECT * FROM report", c)
held = funds.only_shares(pd.read_sql_query("SELECT code, period, kind, symbol, isin, value FROM holding", c))
print("store:", funds.status(s))
print()
for period in sorted(set(rep["period"])):
    listed = funds.period_disclosures(c, period)
    codes = {code for _, code, _ in listed}
    equity = {code for _, code, title in listed if funds.is_equity_fund(title or "")}
    fetched = {code for idx, code, _ in listed if idx in raw or idx in failed}
    with_file = {code for idx, code, _ in listed if idx in raw}
    read = set(rep.loc[rep["period"] == period, "code"])
    st = funds.report_status(c, period) or {}
    cnt = collections.Counter(st.values())
    r = rep[rep["period"] == period]
    hold = held[held["period"] == period]
    tr = hold[hold["kind"] == "tr"]
    print(f"{period}: listed funds {len(codes)} (equity-relevant {len(equity)}), fetched {len(fetched)}, with a file {len(with_file)}, read {len(read)} "
          f"(month {int((r['period_kind'] == 'month').sum())}, week {int((r['period_kind'] == 'week').sum())}); status of the others: {dict(cnt)}")
    print(f"   size of the read funds {r['nav'].sum() / 1e9:,.1f} bn TL; BIST shares {tr['value'].sum() / 1e9:,.1f} bn TL in {tr['code'].nunique()} funds, {tr['symbol'].nunique()} symbols, {len(tr)} lines; "
          f"foreign shares in {hold[hold['kind'] == 'foreign']['code'].nunique()} funds")
print()
# how each stored report was read, and its layout
how = collections.Counter()
for idx, code in c.execute("SELECT r.idx, d.code FROM report r LEFT JOIN disclosure d ON d.idx = r.idx"):
    body = c.execute("SELECT body FROM extracted WHERE idx = ?", (idx,)).fetchone()
    text = zlib.decompress(body[0]).decode("utf-8") if body else ""
    pub = c.execute("SELECT published_at FROM disclosure WHERE idx = ?", (idx,)).fetchone()
    kw = dict(code=code, period=funds.listed_period(c, idx), week_end=funds.listed_week_end(c, idx), tickers=tick, isins=isins,
              published=pub[0][:10] if pub and pub[0] else None)
    via = "plain"
    try:
        p = fr.parse_report(text, **kw)
    except Exception:  # noqa: BLE001
        fine = c.execute("SELECT body FROM extracted_fine WHERE idx = ?", (idx,)).fetchone()
        via = "ocr" if len(text.strip()) < funds.SCAN_CHARS else "fine"
        try:
            p = fr.parse_report(zlib.decompress(fine[0]).decode("utf-8"), **kw) if fine else None
        except Exception:  # noqa: BLE001
            p = None
    how[(via, p["layout"] if p else "?")] += 1
print("stored reports by reading and layout:", dict(sorted(how.items())))
lay = collections.Counter()
for (via, layout), n in how.items():
    lay[layout] += n
print("by layout:", dict(lay), "| by reading:", dict(collections.Counter({v: sum(n for (a, _), n in how.items() if a == v) for v in ("plain", "fine", "ocr")})))
print()
# what stays unread, among the files
why = collections.Counter()
by_company = collections.Counter()
for idx, reason in failed.items():
    if idx not in raw:
        continue
    r = reason.split(": ", 1)[1] if ": " in reason else reason
    body = c.execute("SELECT body FROM extracted WHERE idx = ?", (idx,)).fetchone()
    scan = body is not None and len(zlib.decompress(body[0]).decode("utf-8").strip()) < funds.SCAN_CHARS
    key = ("picture file: " if scan else "text file: ") + re.sub(r"[\d,.]+", "#", r)[:60]
    why[key] += 1
    title = (c.execute("SELECT title FROM disclosure WHERE idx = ?", (idx,)).fetchone() or [""])[0] or ""
    by_company[("picture " if scan else "text ") + " ".join(title.split()[:2])] += 1
print("unread files:", sum(why.values()))
for k, v in why.most_common(30):
    print(f"   {v:3d}  {k}")
print("unread by company:", dict(by_company.most_common(30)))
nofile = [r for i, r in failed.items() if i not in raw]
print("disclosures without a file:", len(nofile), "| with an exemption note:", sum("MUAF" in fr.fold(r) for r in nofile), "| asked again:", sum(funds.RECHECKED in r for r in nofile))
