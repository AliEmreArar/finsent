"""Reading a fund's portfolio report ("Portföy Dağılım Raporu") from the text of its PDF.

Every fund reports the same things, but not in the same layout. A report is recognised by how its
first block ("... FONU TANITICI BİLGİLER") labels the fund's name, not by its title line: the titles
vary from company to company, the labels come with the software that prints the report.

  custodian  labels "A-)". The custodian's own system: most funds. Title "TST-FUND NAME", then the
             period ("Ekim-2026", "Ekim 2026", or a date range for weekly reports). Turkish or
             English number format by company.
  second     labels "A." under "1- FONU TANITICI BİLGİLER". Title "TST FON EKİM 2026 [AYLIK]
             PORTFÖY DAĞILIM RAPORU", "EKİM 2026", "OCTOBER 2026", "43. HAFTA", or a date range.
             Rows: "TRY <issuer> [0] <TICKER> ... nominal price date ... value g% p% t". Either format.
  third      "YATIRIM FONLARI PORTFÖY DAĞILIM RAPORU" then "Rapor Dönemi 26/10/2026-30/10/2026".
             Rows: "<TICKER>.E <issuer> <ISIN> ... nominal price date ... value g% t%". No fund code.
  fourth     company, fund name, "26.10.2026 - 30.10.2026PORTFÖY DAĞILIM RAPORUDUR.".
             Rows: "<TICKER> <ISIN> <issuer> nominal value pct". No fund code.
  fifth      labels "A - ". Monthly reports draw a ruled table whose cells wrap (read from the fine
             text, see ``pdf_text``); weekly ones list "1 AKBNK.E <issuer> nominal value pct price".
  picture    labels "A-" without a colon; the title carries the code in brackets, "( TST )". This
             print reaches KAP as pictures of pages and is read by OCR (``fund_ocr``), so its text
             has lost spaces and Turkish letters. Rows: "<TICKER> <issuer> <ISIN> ... nominal ...
             value g% t%". Accepted only when the values and the nominals both add up to the
             group's totals and every ticker is a known one.

What a file does not say is taken from KAP's listing: the fund code (``code``) for the layouts that
print none, the month (``period``) where it is garbled in print, and the week (``week_end``) for the
weekly reports titled only "43. hafta". A weekly file that prints no dates comes back with the days
its prices may be of (``candidates``, and the ``window`` up to the day it was filed, ``published``):
which one it is can only be told from the prices, against the market's closes (``funds.settle_day``).

Where a layout prints the total of its share group, the share lines read must add up to it: a row
lost to garbled print would otherwise go unnoticed. Anything that fails raises ValueError and the
caller records the report as unread. Scanned reports (no text in the PDF) are among those.
"""
from __future__ import annotations

import io
import re
import unicodedata
from datetime import date, timedelta

MONTHS_TR = {"OCAK": 1, "SUBAT": 2, "MART": 3, "NISAN": 4, "MAYIS": 5, "HAZIRAN": 6, "TEMMUZ": 7,
             "AGUSTOS": 8, "EYLUL": 9, "EKIM": 10, "KASIM": 11, "ARALIK": 12}
MONTHS_EN = {"JANUARY": 1, "FEBRUARY": 2, "MARCH": 3, "APRIL": 4, "MAY": 5, "JUNE": 6, "JULY": 7,
             "AUGUST": 8, "SEPTEMBER": 9, "OCTOBER": 10, "NOVEMBER": 11, "DECEMBER": 12}
_MONTH = {**MONTHS_TR, **MONTHS_EN}
_MONTH_RE = "|".join(sorted(_MONTH, key=len, reverse=True))
_FOLD = str.maketrans("İIıŞşĞğÜüÖöÇçâîû", "IIISSGGUUOOCCAIU")
# Some files carry a font map that prints İ, Ş and ş as letters Turkish does not have ("YÖNETĠMĠ A.ġ.").
_GLYPHS = str.maketrans("ĠġĢ", "İŞş")
_ISIN = re.compile(r"\b[A-Z]{2}[A-Z0-9]{9}\d\b")
_TICKER = re.compile(r"[A-Z][A-Z0-9]{2,5}")
_CURRENCY = ("TL", "TRY", "USD", "EUR", "GBP", "CHF", "JPY", "CAD", "AUD", "SEK", "NOK", "DKK", "HKD", "CNY", "CNH", "PLN", "SGD",
             "NZD", "ZAR", "MXN", "BRL", "INR", "KRW", "TWD", "ILS", "CZK", "HUF", "AED", "SAR", "QAR", "THB", "IDR", "MYR", "GBX")
_RANGE = re.compile(r"(\d{2})[./](\d{2})[./](\d{4})\s*(?:-|VE)\s*(\d{2})[./](\d{2})[./](\d{4})")
_DAY_MONTH_RANGE = re.compile(rf"\b(\d{{1,2}}) ({_MONTH_RE}) ?- ?(\d{{1,2}}) ({_MONTH_RE}) (20\d{{2}})\b")      # "26 EKIM - 01 KASIM 2026"
_DATE = re.compile(r"\d{1,2}[./]\d{1,2}[./]\d{2,4}")
_TR_NUM = re.compile(r"^-?\d{1,3}(?:\.\d{3})*,\d+$|^-?\d+,\d+$|^-?\d+(?:\.\d+)?$")
_EN_NUM = re.compile(r"^-?\d{1,3}(?:,\d{3})*(?:\.\d+)?$|^-?\d+(?:\.\d+)?$")
_TR_TOKEN = re.compile(r"^(-?%?-?)(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d+))?(%?)$")
TABLE_MARK = "¦"                 # opens a line of the fine reading that holds one row of a ruled table


def fold(text: str) -> str:
    """Upper-case ASCII form of Turkish text for matching labels whatever their casing. One character
    out per character in, so a position found in the folded text is the same position in the original."""
    return "".join((c.upper()[:1] or c) for c in (text or "").translate(_FOLD))


def number(token: str | None) -> float | None:
    """'1.234.567,89' -> 1234567.89: the Turkish format of the custodian layout, with its odd '0.00'."""
    t = (token or "").strip()
    if not t or not _TR_NUM.match(t):
        return None
    return float(t.replace(".", "").replace(",", ".")) if "," in t else float(t)


def en_number(token: str | None) -> float | None:
    """'1,543,000.00', '-8.61%', '-%10.02' -> float: the English format the other layouts print."""
    t = (token or "").strip().replace("%", "")
    if not t or not _EN_NUM.match(t):
        return None
    return float(t.replace(",", ""))


def tr_number(token: str | None) -> float | None:
    """'1.543.000,00', '5.232.518.030', '-8,61%' -> float: plain Turkish format, a dot always groups thousands."""
    m = _TR_TOKEN.match((token or "").strip())
    if not m:
        return None
    value = float(m.group(2).replace(".", "") + "." + (m.group(3) or "0"))
    return -value if "-" in m.group(1) else value


def _to_english(tokens: list[str]) -> list[str]:
    """The number tokens of a Turkish-format line rewritten in the English format, so that one row
    reader serves both. A price run into the date after it ("105,2312.08.2026") is cut on the way."""
    out: list[str] = []
    for t in tokens:
        glued = re.match(r"^(-?[\d.]*\d,\d{2})(\d{1,2}[./]\d{2}[./]\d{4})$", t)
        for piece in (glued.groups() if glued else (t,)):
            m = _TR_TOKEN.match(piece)
            out.append(f"{m.group(1)}{m.group(2).replace('.', ',')}{'.' + m.group(3) if m.group(3) else ''}{m.group(4)}" if m else piece)
    return out


def unwrap_pdf(raw: bytes) -> bytes:
    """KAP serves attachments as a serialized Java byte array; the PDF starts at its '%PDF' marker."""
    k = raw.find(b"%PDF")
    if k < 0:
        raise ValueError("no PDF marker in the attachment")
    return raw[k:]


def pdf_text(pdf: bytes, fine: bool = False) -> str:
    """The text of a PDF, page after page.

    ``fine`` is the second reading, for the files the plain one garbles:

    * Reports printed in a very small type (two to five points) have their rows closer together
      than the default line tolerance, and neighbouring rows come out interleaved letter by letter.
      The tolerance is set from the type size of each page instead.
    * One layout draws its tables with ruling lines and wraps every cell inside a narrow column, so
      a number is cut in two ("12.180.0" / "00,00"). Its tables are read cell by cell from the
      rulings and each row is added as one line: "¦ cell | cell | ... ¦".
    """
    import pdfplumber

    with pdfplumber.open(io.BytesIO(pdf)) as doc:
        if not fine:
            return "\n".join((page.extract_text() or "") for page in doc.pages)
        pages: list[str] = []
        ruled = None
        for page in doc.pages:
            sizes = sorted(c["size"] for c in page.chars)
            tolerance = min(3.0, max(0.5, 0.4 * sizes[len(sizes) // 2])) if sizes else 3.0
            text = page.extract_text(y_tolerance=tolerance) or ""
            if ruled is None:
                ruled = bool(re.search(r"^A - FONUN ADI", fold(text), flags=re.M))
            if ruled:
                text = "\n".join([text, *_table_lines(page)])
                if re.search(r"^4 - TOPLAM DEGERI TABLOSU", fold(text), flags=re.M):
                    ruled = False                       # the portfolio table ends here; the pages of transactions after it are not read cell by cell
            pages.append(text)
        return "\n".join(pages)


def _table_lines(page) -> list[str]:
    """The rows of a page's ruled tables. A wrapped cell is put back together: words of a name with
    spaces between them, the pieces of a number, date or code without."""
    out: list[str] = []
    for table in page.extract_tables():
        words = {0}                                     # columns that hold text: the row label, and the issuer once the header names it
        for row in table:
            cells = [c or "" for c in row]
            header = any(fold(c) == "ISIN KODU" for c in cells)
            if header:
                words = {0} | {i for i, c in enumerate(cells) if fold(c).startswith("IHRAC")}
            joined = [re.sub(r"\s+", " ", c.replace("\n", " " if header or i in words else "")).strip() for i, c in enumerate(cells)]
            if any(joined):
                out.append(f"{TABLE_MARK} " + " | ".join(joined) + f" {TABLE_MARK}")
    return out


def _cells(line: str) -> list[str]:
    """The cells of a table line written by ``_table_lines`` (empty ones included)."""
    return [c.strip() for c in line[len(TABLE_MARK) + 1:-len(TABLE_MARK) - 1].split(" | ")]


def looks_like_report(pdf: bytes) -> bool:
    """Whether a PDF opens with a fund's report: every layout starts with the block that introduces
    the fund. A disclosure's other file (the lists of the period's purchases and sales) does not."""
    import pdfplumber

    try:
        with pdfplumber.open(io.BytesIO(pdf)) as doc:
            head = fold(doc.pages[0].extract_text() or "") if doc.pages else ""
    except Exception:  # noqa: BLE001 - a file that cannot be opened is not a report that can be read
        return False
    return "FONU TANITICI" in head or "FONUN ADI" in head


# --------------------------------------------------------------------------- shared pieces
def _between(raw: str, folded: str, start: str, stop: str, limit: int = 200) -> str:
    """The text after a label of the header block, on its line or wrapped onto the next ones.
    The labels are matched in the folded text, the value is taken from the original. A capture
    longer than ``limit`` ran past its label into the rest of the page and is not a value."""
    m = re.search(start + r"\s*:\s*(.*?)\s*(?=" + stop + r")", folded, flags=re.S)
    value = re.sub(r"\s+", " ", raw[m.start(1):m.end(1)]).strip() if m else ""
    return value if len(value) <= limit else ""


def _label(text: str) -> str:
    """A label as a pattern that does not mind how its words are spaced in print ("PayFiyatı(TL)")."""
    return r"\s*".join(re.escape(w) for w in text.split())


def _month_end(year: int, month: int) -> date:
    return date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)


def _month_period(year: int, month: int) -> dict:
    return {"period": f"{year}-{month:02d}", "period_end": _month_end(year, month).isoformat(), "period_kind": "month"}


def _week_period(end: date) -> dict:
    if end.weekday() > 4:                               # a week printed through its weekend closes on the Friday
        end -= timedelta(days=end.weekday() - 4)
    return {"period": f"{end.year}-{end.month:02d}", "period_end": end.isoformat(), "period_kind": "week"}


def _range_period(start: date, end: date) -> dict:
    """A reporting period given as two dates: a week for hedge funds, a whole month for the others."""
    if (end - start).days < 20:
        return _week_period(end)
    return {"period": f"{end.year}-{end.month:02d}", "period_end": end.isoformat(), "period_kind": "month"}


def _dates(m: re.Match) -> tuple[date, date]:
    return date(int(m.group(3)), int(m.group(2)), int(m.group(1))), date(int(m.group(6)), int(m.group(5)), int(m.group(4)))


def _hint_period(period: str | None, why: str) -> dict:
    if not period or not re.fullmatch(r"\d{4}-\d{2}", period):
        raise ValueError(why)
    y, m = (int(x) for x in period.split("-"))
    return _month_period(y, m)


def _title_period(title: str, hints: dict, why: str) -> dict:
    """The reporting period from a report's (folded) title: its two dates when it prints them, else
    its month and year, else the listing's month. A month that had not ended by the day the report
    was filed is a misprint ("KASIM-2027" on a November 2026 report filed in December 2026) and
    counts as no month.

    A report KAP lists as a weekly one may print no dates: a month only ("Ağustos-2026"), a month
    the print has garbled ("A-2026"), or a week number. Its prices then are those of the listed
    week's Friday or of a month's end: funds that report weekly file their month-end figures under
    the week's number too. Neither the title nor the listing says which (of the week-34 reports of
    2026 titled "Ağustos", some carry the closes of 31 August and some those of Friday the 28th,
    whichever day they were filed). The likely days are returned as ``candidates``, with the
    ``window`` of days the prices can be of at all (from the listed week's Monday to the day
    before the filing: one week-34 report, titled "Eylül", carries the closes of Wednesday
    2 September), and the caller settles it from the report's own prices (``funds.settle_day``).
    The day given here is the titled month's end when that came after the Friday and before the
    filing, else the Friday."""
    m = _RANGE.search(title)
    if m:
        return _range_period(*_dates(m))
    m = _DAY_MONTH_RANGE.search(title)
    if m:
        year, first, last = int(m.group(5)), _MONTH[m.group(2)], _MONTH[m.group(4)]
        return _range_period(date(year - (first > last), first, int(m.group(1))), date(year, last, int(m.group(3))))
    weekly = "HAFTA" in title
    friday = date.fromisoformat(hints["week_end"]) if hints.get("week_end") else None
    filed = date.fromisoformat(hints["published"][:10]) if hints.get("published") else None
    m = re.search(rf"\b({_MONTH_RE})\b[ .-]*(20\d{{2}})\b", title)
    month = _month_period(int(m.group(2)), _MONTH[m.group(1)]) if m else None
    if month and filed and date.fromisoformat(month["period_end"]) > filed:
        month = None                                    # a month still to come when the file was filed: its year (or month) is a misprint
    if friday is None:
        if month:                                       # "... EKİM 2026 HAFTALIK ...": a weekly report the listing has no week for
            return {**month, **({"period_kind": "week"} if weekly else {})}
        return _hint_period(None if weekly else hints.get("period"), why)
    month_end = date.fromisoformat(month["period_end"]) if month else None
    titled = month_end is not None and (filed is None or month_end < filed)
    days = [friday] + ([month_end] if titled else [])
    if filed:
        before = filed.replace(day=1) - timedelta(days=1)           # the last month end before the filing ...
        if before > friday - timedelta(days=7):                     # ... when it is this report's week or the days after it
            days.append(before)
    # a month that ends on the weekend after the Friday has the Friday's closes: nothing to tell apart
    days = [d for d in dict.fromkeys(days) if d == friday or not 0 <= (d - friday).days <= 2]
    choice = month if titled and month_end > friday else _week_period(friday)
    window = {"window": [(friday - timedelta(days=4)).isoformat(), (filed - timedelta(days=1)).isoformat()]} if filed else {}
    return {**choice, "candidates": [d.isoformat() for d in days], **window}


def _finish(held: dict[tuple[str, str], dict]) -> list[dict]:
    for h in held.values():
        for k in ("nominal", "value", "pct_portfolio", "pct_total"):
            h[k] = round(h[k], 4)
    return sorted((h for h in held.values() if abs(h["value"]) > 0), key=lambda h: -h["value"])


def _add(held: dict, kind: str, symbol: str, name: str, isin: str, nominal, value, pct_portfolio, pct_total) -> dict:
    """Lines of the same share (separate lots; sales awaiting settlement as negative lines) are summed."""
    item = held.setdefault((kind, symbol), {"kind": kind, "symbol": symbol, "name": name, "isin": isin, "nominal": 0.0, "value": 0.0,
                                            "pct_portfolio": 0.0, "pct_total": 0.0})
    item["nominal"] += nominal or 0.0
    item["value"] += value or 0.0
    item["pct_portfolio"] += pct_portfolio or 0.0
    item["pct_total"] += pct_total or 0.0
    if isin and not item["isin"]:
        item["isin"] = isin
    if name and not item["name"]:
        item["name"] = name
    return item


def _strip_code(name: str, code: str) -> str:
    """'RCV-AZİMUT ...', 'BHI BV PORTFÖY ...' and '(YAK) YAPI KREDİ ...' all lose the leading fund code."""
    return re.sub(rf"^\(?{re.escape(code)}\)?\s*[- ]\s*", "", name, flags=re.I).strip()


def _issuer(tokens: list[str]) -> str:
    """An issuer's name from its tokens. Overlapping print turns some names into single letters
    ("YA A T T IR A I M G A"): such a name says nothing and is dropped."""
    tokens = [t for t in tokens if t != "%"]           # a percent sign is a column's, never part of a name
    short = sum(1 for t in tokens if len(t.strip(".")) <= 2)
    return "" if len(tokens) >= 4 and short > 0.6 * len(tokens) else " ".join(tokens)


def _foreign_symbol(text: str) -> str:
    """'MSFT US EQUITY' -> 'MSFT'. A share listed elsewhere keeps its exchange ('TKMS GY')."""
    s = re.sub(r"\s+", " ", re.sub(r"\bEQUITY\b", " ", text.upper())).strip()
    return s[:-3] if s.endswith(" US") else s


def _stock(symbol: str) -> str | None:
    """A BIST ticker from the symbol a report prints ('AKBNK', 'AKBNK.E'); None for anything that
    is not a share (fund units 'ZPLIB.F', a gold certificate 'ALTIN.S1', rights, warrants)."""
    s = re.sub(r"\.E$", "", symbol.upper())
    return s if _TICKER.fullmatch(s) else None


def _lots_agree(nominal: float | None, unit: float | None, value: float | None) -> bool:
    """Whether a share line agrees with itself: lots times the day's unit value is its total value
    (to half a percent: prints round the unit value). A line that does not was read wrong; its
    value may still add up with the others, so the group total would not catch it."""
    if not nominal or not unit or value is None:
        return True
    # lots are printed to two decimals: a fraction of a lot left from a bonus issue is off by up to half a hundredth of the unit value
    return abs(nominal * unit - value) <= max(1.0, 0.005 * abs(value), 0.006 * abs(unit))


def _lost_digits(implied: float, printed: float) -> bool:
    """Whether ``printed`` is ``implied`` without its leading digit(s): "4 17,750000" for 417,75,
    a unit value cut by a gap in print. The difference is then a round number above the printed one."""
    gap = implied - printed
    if printed <= 0 or gap <= 0:
        return False
    step = 10.0 ** len(str(int(printed)))               # the place of the first digit that went missing
    lead = gap / step
    return round(lead) >= 1 and abs(lead - round(lead)) * step <= max(0.01, 0.005 * implied)


def _value_agrees(nav: float | None, units: float | None, price: float | None) -> bool:
    """A fund's total value is its units times its unit price, to the rounding of the print (the
    price to six decimals, the units to a whole one). Asked of the reports read from pictures:
    three figures that agree like this were all read right."""
    return bool(nav and units and price) and abs(nav - units * price) <= 1e-6 * units + price + 1.0


def _add_up(read: float, stated: float | None, what: str, slack: float | None = None) -> None:
    """The share lines of a group against the group's own total in the report. ``slack`` is how far
    apart the two may be: half a percent by default (rounding, a line the print cut), next to
    nothing for figures read from a picture, where one misread digit must not pass."""
    if stated is not None and abs(read - stated) > (max(1.0, 0.005 * abs(stated)) if slack is None else slack):
        raise ValueError(f"the {what} lines read add up to {read:,.2f}, the report's total for them is {stated:,.2f}")


# --------------------------------------------------------------------------- entry point
def parse_report(text: str, code: str | None = None, period: str | None = None, week_end: str | None = None,
                 tickers: set[str] | None = None, isins: dict[str, str] | None = None, published: str | None = None) -> dict:
    """Read one portfolio report: the fund's own figures and its share holdings.

    Returns ``{"code", "name", "founder", "manager", "period", "period_end", "period_kind", "nav",
    "units", "price", "prev_price", "r_period", "r_ytd", "r_1y", "inflow", "outflow",
    "portfolio_value", "inception", "assets": {class: pct}, "holdings": [...], "layout",
    "share_rows"}`` (``share_rows``: the lines of the share groups that were read, kept or not).

    ``code``, ``period`` ("YYYY-MM"), ``week_end`` (the Friday of a weekly report's week) and
    ``published`` (the day it was filed) are what KAP's listing says about the report; they are
    used only where the file itself does not say (see the module docstring). ``tickers`` are the BIST symbols the caller knows and ``isins``
    the ticker of each ISIN it has seen in other reports: a report read from pictures is held to
    the first and helped by the second where a ticker did not come out of the picture."""
    lines = [_percent_signs(ln.strip()) for ln in unicodedata.normalize("NFC", text).translate(_GLYPHS).splitlines() if ln.strip()]
    if len(lines) < 10:
        raise ValueError("empty report")
    folded = [fold(ln) for ln in lines]
    hints = {"code": code, "period": period, "week_end": week_end, "tickers": tickers, "isins": isins, "published": published}
    top = folded[:4]
    done = lambda out: _checked(_dated(out, hints))  # noqa: E731
    if "YATIRIM FONLARI PORTFOY DAGILIM RAPORU" in top:
        return done(_third_layout(code, lines, folded))
    if any(_FOURTH_TITLE.search(ln) for ln in folded[:6]):                 # after a company line and a fund name that may wrap
        return done(_fourth_layout(hints, lines, folded))
    # The report starts with the block that introduces the fund. A few files open with another
    # page (transaction lists), so the block is looked for instead of assumed.
    for k, ln in enumerate(folded[:-1]):
        # one company stamps its pages "Kurum İçi Sınırsız Kullanım / Kişisel Veri Değil" at the height of
        # this heading, and the two come out letter by letter ("I-FONU TANITKICurI uBmİL İGçi ..."): the label after it tells the layout
        if not re.match(r"^(?:I|1)\s*-\s*FONU\s?TANIT", ln):
            continue
        label = folded[k + 1]
        if re.match(r"^A-\)\s*FONUN ADI", label) and k >= 2:
            if not any(":" in ln for ln in lines[k:k + 9]):     # not one colon after the labels: the page was read from a picture
                return done(_custodian_picture(hints, lines[k - 2:]))
            return done(_custodian_layout(hints, lines[k - 2:], folded[k - 2:], folded[k - 3] if k >= 3 else ""))
        if re.match(r"^A\.\s*FONUN ADI", label):
            if any("YATIRIM FONLARI PORTFOY DAGILIM RAPORU" in t for t in folded[max(0, k - 3):k]):
                return done(_third_layout(code, lines[max(0, k - 2):], folded[max(0, k - 2):]))
            return done(_second_layout(hints, folded[k - 1] if k else "", lines[k:], folded[k:]))
        if re.match(r"^A - FONUN ADI", label):
            return done(_fifth_layout(hints, " ".join(folded[max(0, k - 2):k]), lines[k:], folded[k:]))
        if re.match(r"^A-\s?FONUN\s?ADI", label):
            return done(_picture_layout(hints, lines[max(0, k - 4):k], lines[k:]))
        break
    raise ValueError(f"not a known report layout; first line: {lines[0][:40]!r}")


_LOOSE_PERCENT = re.compile(r"(?<=\d)\s+%(?=\s|$)")


def _percent_signs(line: str) -> str:
    """"0,29 % 0,27 %" -> "0,29% 0,27%". One company's software began in November 2026 to print a
    blank before every percent sign; every row reader takes a percentage to be one token with its
    sign, so the stray "%" shifted the columns: a fund's last percentage was read as the value of
    its holding (a few liras for millions) and the leading "0,00 %" ran into the issuer's name.
    Only a sign standing alone after a number is joined to it: "-%10.02" and "%1.31" are left be."""
    return _LOOSE_PERCENT.sub("%", line)


def _dated(out: dict, hints: dict) -> dict:
    """A report KAP lists as a month's report should be of that month; the print and the listing
    can disagree. A printed day after the filing cannot be right (a year one off: "KASIM-2027" on a
    November 2026 report filed in December 2026), and the listing's month is taken. A printed day
    that had passed when the file was filed may be right: filers do list a report under another
    month (one fund filed the same November report under no month, then November, then October).
    The print then stands, with the listing's month a ``candidate`` beside it for the report's own
    prices to settle (``funds.settle_day``); unless they pick the listing's month, the file is
    another month's report or a filing under the wrong month, nothing says which, and
    ``funds.read_stored`` leaves it unread."""
    listed = hints.get("period")
    if not listed or hints.get("week_end") or out.get("period") == listed:
        return out
    month = _hint_period(listed, f"the listing's month is no month: {listed!r}")
    printed, filed = out.get("period_end"), (hints.get("published") or "")[:10]
    if printed and (not filed or printed <= filed):
        return {**out, "candidates": [printed, month["period_end"]]}
    return {**out, **month}


def _checked(out: dict) -> dict:
    """A report that parsed without what it must contain is unread, not an empty fund: a variant of
    a layout can pass the label test and still print its rows another way."""
    if out.get("nav") is None:
        raise ValueError("no net asset value could be read")
    # the asset shares are averages over the period: a fund that sold its shares before the period end
    # prints an empty share table (or none), and that is not a table that could not be read
    equity = sum(v for k, v in out["assets"].items() if "HISSE" in fold(k) or fold(k) == "PAY")
    if equity > 5 and not out["holdings"] and not out.get("share_rows") and out.get("share_table", True):
        raise ValueError("the report says it holds shares but no share line could be read")
    return out


# --------------------------------------------------------------------------- 1. the custodian's layout
_HEADER_LINES = ("VADEYE ", "DOVIZ IHRACCI", "MENKUL KIYMET", "CINSI KURUM", "GUN ORANI")
_FIRST_BLOCK = ("A-)Fonun Adı", "B-)Kurucunun Ünvanı", "C-)Yöneticinin Ünvanı", "D-)Toplam Değer/Net Varlık Değeri",
                "E-) Katılma Payı Sayısı", "F-)Fonun Kuruluş Tarihi", "G-)Fonun Süresi")


def _unshift(lines: list[str], folded_lines: list[str]) -> tuple[list[str], list[str]]:
    """One print of this layout sets the labels of the first block on lines of their own and each
    value after the *next* label ("E-) Katılma Payı Sayısı 161.831.656,66" carries the fund's total
    value, the answer to D). Such a block is put back as "label : value" lines."""
    end = next((i for i, ln in enumerate(folded_lines[:40]) if re.match(r"^II\s*-\s*FONUN PERFORMANSINA", ln)), None)
    if end is None or ":" not in folded_lines[:end]:
        return lines, folded_lines
    found: list[tuple[int, int, str]] = []              # label number, line, what follows the label on its line
    for pos in range(end):
        for n, label in enumerate(_FIRST_BLOCK):
            m = re.match(_label(fold(label)), folded_lines[pos])
            if m:
                found.append((n, pos, lines[pos][m.end():].strip(" :")))
                break
    if not found:
        return lines, folded_lines
    rebuilt = []
    for j, (n, pos, _) in enumerate(found):
        nxt_pos, nxt_extra = (found[j + 1][1], found[j + 1][2]) if j + 1 < len(found) else (end, "")
        free = [ln.lstrip(": ").strip() for ln in lines[pos + 1:nxt_pos] if ln.strip() != ":"]
        rebuilt.append(f"{_FIRST_BLOCK[n]} : " + " ".join(x for x in [*free, nxt_extra] if x))
    lines = lines[:found[0][1]] + rebuilt + lines[end:]
    return lines, [fold(ln) for ln in lines]


def _custodian_row(tokens: list[str], num, dec: str) -> dict | None:
    """A portfolio line ends with: unit value (6 decimals), total value, and three percentages (of
    the group, of the portfolio, of the fund's total value; a line that ran out of room prints two
    and ``pct_total`` is None). The nominal is the first amount that is followed by the 6-decimal
    purchase price: after the name, or opening the line when the name was printed above it."""
    six = re.compile(re.escape(dec) + r"\d{6}$")
    for width in (5, 4):
        if len(tokens) < width + 2:
            return None
        tail = [num(x) for x in tokens[-width:]]
        if all(v is not None for v in tail) and six.search(tokens[-width]) and not six.search(tokens[-width + 1]):
            break
    else:
        return None
    for i in range(0, len(tokens) - width):
        if re.search(re.escape(dec) + r"\d{2,3}$", tokens[i]) and num(tokens[i]) is not None and six.search(tokens[i + 1]):
            return {"nominal": num(tokens[i]), "unit": tail[0], "value": tail[1], "pct_portfolio": tail[3],
                    "pct_total": tail[4] if width == 5 else None, "name_end": i}
    return None


def _unglue(token: str, dec: str) -> tuple[str, ...]:
    """Columns printed without a gap between them: the purchase price and its date
    ("368,09210528/09/26"), the nominal and the price ("1.055,00107,238218"), the unit value and
    the total ("60,900000145.855,50"), the total and the percentages after it ("289.232.210,37100,00",
    "273.980.794,38100,0086,57": a percentage has two decimals, so each one is cut off in turn)."""
    d, n = re.escape(dec), r"-?\d[\d.,]*"
    for pattern in (rf"^({n}{d}\d{{6}})(\d{{2}}/\d{{2}}/\d{{2,4}})$", rf"^({n}{d}\d{{2}})(\d[\d.,]*{d}\d{{6}})$", rf"^({n}{d}\d{{6}})({n}{d}\d{{2}})$"):
        m = re.match(pattern, token)
        if m:
            return m.groups()
    m = re.match(rf"^({n}{d}\d{{2}})(\d{{1,3}}{d}\d{{2}})$", token)
    return (*_unglue(m.group(1), dec), m.group(2)) if m else (token,)


def _custodian_layout(hints: dict, lines: list[str], folded_lines: list[str], above: str = "") -> dict:
    """``lines`` start at the title line; the period line and the first block follow. ``above`` is
    the line before the title: the start of a title that wraps onto two lines."""
    lines, folded_lines = _unshift(lines, folded_lines)
    raw, folded = "\n".join(lines), "\n".join(folded_lines)
    head, second = lines[0], folded_lines[1]
    nav_label = _label("D-)TOPLAM DEGER/NET VARLIK DEGERI")
    # a few companies run the same system with English number formatting
    english = bool(re.search(nav_label + r"\s*:\s*-?\d{1,3}(?:,\d{3})+\.\d", folded))
    num, dec = (en_number, ".") if english else (number, ",")

    name = _between(raw, folded, r"A-\)\s*FONUN ADI", r"\n\s*B-\)")
    in_print = [m.group(1) for t in (folded_lines[0], above, fold(name)) if (m := re.match(r"^([A-Z0-9]{3})(?:\s*-|\s)", t))]
    code = hints.get("code") if hints.get("code") in in_print or not in_print else in_print[0]
    if not code:
        raise ValueError("no fund code in the title and the listing gave none")
    out: dict = {"code": code, "layout": "custodian"}
    out["name"] = _strip_code(name or head, code)
    out["founder"] = _between(raw, folded, r"B-\)\s*KURUCUNUN UNVANI", r"\n\s*C-\)")
    out["manager"] = _between(raw, folded, r"C-\)\s*YONETICININ UNVANI", r"\n\s*D-\)")
    if not re.fullmatch(r"[\w .,&'()/-]{4,}", out["founder"]) or re.search(r"(?:\b\w\b ){5}", out["founder"]):
        out["founder"] = out["manager"]                 # overlapping print garbles this line in some files
    out["inception"] = _between(raw, folded, r"F-\)\s*FONUN KURULUS TARIHI", r"\n\s*G-\)")

    def amount(pattern: str) -> float | None:
        m = re.search(pattern + r"\s*:\s*(-?[\d.,]+)", folded)
        return num(m.group(1)) if m else None

    lab = _label
    out["nav"] = amount(nav_label)
    out["units"] = amount(lab("E-)") + r"\s*" + lab("KATILMA PAYI SAYISI"))
    out["price"] = amount(lab("A-)") + r"\s*(?:AY\s*SONU|HAFTALIK)\s*" + lab("PAY FIYATI (TL)"))
    out["prev_price"] = amount(lab("B-)ONCEKI") + r"\s*(?:AY|HAFTA)\s*" + lab("PAY FIYATI (TL)"))
    out["r_period"] = amount(lab("C-)") + r"\s*(?:AYLIK|HAFTALIK)\s*" + lab("PAY FIYATI ARTIS ORANI (TL)"))
    out["r_ytd"] = amount(lab("D-)YILBASINA GORE FIYAT ARTIS ORANI"))
    out["r_1y"] = amount(lab("E-)YILLIK PAY FIYATI ARTIS ORANI"))
    out["inflow"] = amount(lab("I-)KATILMA PAYI IHRACLARINDAN KAYNAKLANAN NAKIT GIRISLERI (TL)"))
    out["outflow"] = amount(lab("I-)KATILMA PAYI IADELERINDEN KAYNAKLANAN NAKIT CIKISLARI (TL)"))
    if out["outflow"] is None:      # some files lose that label in extraction and keep only ": value" on the next line
        m = re.search(r"NAKIT GIRISLERI \(TL\)\s*:\s*-?[\d.,]+\n:\s*(-?[\d.,]+)\n", folded)
        out["outflow"] = num(m.group(1)) if m else None
    m = re.search(r"FON PORTFOY DEGERI\s+(-?[\d.,]+)", folded)
    out["portfolio_value"] = num(m.group(1)) if m else None

    # period: "Ekim-2026" for monthly reports, a date range for the weekly ones of hedge funds; a
    # month name that lost its letters in print ("E-2026") is taken from the listing
    out.update(_title_period(second, hints, f"no period in the second line: {lines[1][:40]!r}"))

    # average share of each asset class over the period (section II-F; section I has an "F-)" of its
    # own, and the list's items "a-) ... t-)" include a "g-)": the bounds are looked up case-sensitively)
    assets: dict[str, float] = {}
    two = folded.find("II-FONUN PERFORMANSINA")
    a = raw.find("\nF-)", two) if two >= 0 else -1
    b = raw.find("\nG-)", a + 1) if a >= 0 else -1
    if 0 <= a < b:
        for ln_f, ln in zip(folded[a:b].splitlines()[2:], raw[a:b].splitlines()[2:]):
            mm = re.match(r"^[A-Z0-9]{1,2}-\)\s*(.+?)\s*:\s*(-?[\d.,]+)$", ln_f)
            if mm and (v := num(mm.group(2))) is not None and v != 0:
                assets[re.sub(r"^[^)]*\)\s*", "", ln).rsplit(":", 1)[0].strip()] = v
    out["assets"] = assets

    # share lines: between "Hisse Türk" / "Hisse Yabancı" and the group's total
    held: dict[tuple[str, str], dict] = {}
    group, last, rows, subtotal, lots, orphans = None, None, 0, 0.0, 0.0, 0
    picture = bool(hints.get("picture"))

    def symbol_like(text: str) -> bool:
        return bool(_stock(text)) if group == "tr" else re.fullmatch(r"[A-Z0-9][A-Z0-9./ -]{0,13}", text) is not None

    def leading_symbol(text: str) -> str | None:
        """The symbol a line opens with: a ticker, for a foreign share with its two-letter exchange ("ASMDEE SS ASMODEE GROUP AB-")."""
        m = re.match(r"^([A-Z][A-Z0-9]{2,5})" if group == "tr" else r"^([A-Z0-9][A-Z0-9/.]{0,8}(?: [A-Z]{2})?)(?: |$)", text)
        return m.group(1) if m else None

    def fund_code(text: str) -> str | None:
        """The code a foreign fund's cell opens with, before its name: "VGK - VANGUARD FTSE EUROPE ETF"."""
        m = re.match(r"^([A-Z][A-Z0-9]{1,5}) - \S", text) if group == "foreign" else None
        return m.group(1) if m else None

    short = False                                       # inside a section of short sales or borrowed shares
    waiting, above = None, ""                           # a symbol printed with its currency above its numbers; the line before this one
    alone = None                                        # "" after a line that opens with a row's currency, then the ticker if one follows on a line of its own
    shares = (0.0, 0.0, True, 0)                        # a picture's group: its lines' shares of the portfolio and of the fund's value (all printed?), its lines
    out["share_table"] = False
    below = None                                        # the line a row above took its symbol from
    for k, (ln, ln_f) in enumerate(zip(lines, folded_lines)):
        if ln_f in ("HISSE TURK", "HISSE YABANCI"):
            out["share_table"] = out["share_table"] or not short
            # shares sold short and shares borrowed for it are listed in sections of their own: not holdings, left out
            group, last, subtotal, lots, waiting, above = (None if short else "tr" if ln_f.endswith("TURK") else "foreign"), None, 0.0, 0.0, None, ""
            alone, shares = None, (0.0, 0.0, True, 0)   # the lines' shares of the portfolio and of the fund's value, whether each printed the latter, how many
            continue
        if group is None:
            if re.match(r"^(?:FON PORTFOY DEGERI\s+-?[\d.,]+|IV\s*-\s*FON TOPLAM DEGERI)", ln_f):
                break                                   # the portfolio table ends here; the lists of the period's trades below reuse its group names
            if ln == ln.upper() and re.fullmatch(r"[A-Z ]{5,40}", ln_f):      # a section title: "HİSSE SENETLERİ", "AÇIĞA SATIŞ", "ÖDÜNÇ ALMA"
                short = ln_f.startswith(("ACIGA SATIS", "ODUNC"))
            continue
        if ln_f.startswith("GRUP TOPLAMI"):
            stated = [v for v in (num(piece) for t in ln.split()[2:] for piece in _unglue(t, dec)) if v is not None]
            if picture:                                 # a digit read from a picture may be wrong: both columns must add up, to the kuruş
                for what, read in (("share (nominal)", lots), ("share", subtotal)):
                    if not any(abs(read - v) <= 0.01 * rows + 0.01 for v in stated):
                        raise ValueError(f"the {what} lines read add up to {read:,.2f}, the report's total line gives {', '.join(f'{v:,.2f}' for v in stated[:2])}")
                # and so must the shares of the portfolio and of the fund's value ("<lots> <value> 100,00 <FPD %> <FTD %>"), each line's to its rounding
                if len(stated) == 5:
                    for what, read, printed in (("portfolio", shares[0], stated[3]), ("fund's value", shares[1] if shares[2] else None, stated[4])):
                        if read is not None and abs(read - printed) > 0.005 * shares[3] + 0.01:
                            raise ValueError(f"the share lines' shares of the {what} add up to {read:.2f}%, the report's total line gives {printed:.2f}%")
            elif not any(abs(subtotal - v) <= max(1.0, 0.005 * abs(v)) for v in stated):     # a gap can cut the nominal before it in two
                _add_up(subtotal, stated[1] if len(stated) >= 2 else None, "share")
            group, last = None, None
            continue
        if ln_f.startswith(_HEADER_LINES) or ln == head or ln_f == second or (picture and ln_f == folded_lines[0]):
            continue
        tokens = [piece for t in re.sub(r"(?<![\d.,])(-?\d{1,3}) (?=[.,]\d{3}[.,\d]*\d(?: |$))", r"\1", ln).split()     # "1 .950.000,00": a gap inside an amount
                  for piece in _unglue(t, dec)]
        if tokens and fold(tokens[0]).startswith("TEM.VER"):                  # "Tem.Ver.": the lot is pledged as collateral
            tokens = tokens[1:]
        row = _custodian_row(tokens, num, dec)
        if row is None:                               # a wrapped piece of the issuer's name, its ISIN, or a symbol whose numbers follow below
            if last is not None and not last["isin"] and (mi := _ISIN.search(ln)):
                last["isin"] = mi.group(0)
            at = next((i for i, t in enumerate(tokens[:4]) if t in _CURRENCY), None)
            if at and symbol_like(" ".join(tokens[:at])):
                waiting = " ".join(tokens[:at])
            if at == 0:
                alone = ""
            elif alone is not None and group == "tr" and len(tokens) == 1 and tokens[0] in (hints.get("tickers") or ()):
                alone = None if alone else tokens[0]    # a known ticker only (a wrapped name may leave "GYO" alone); a second one: not clear which
            above = ln if k != below else ""
            continue
        if picture and row["value"] < 0 < row["nominal"] and _lots_agree(-row["nominal"], row["unit"], row["value"]):
            row["nominal"] = -row["nominal"]            # the minus of a lot being sold, lost in the reading: the line's own value has it
        if picture:                                     # a share of the portfolio or of the fund's value has its line's sign (both wholes are positive): a lost minus too
            for key in ("pct_portfolio", "pct_total"):
                if row[key] is not None and row[key] * row["value"] < 0:
                    row[key] = -row[key]
        rows, subtotal, lots, last = rows + 1, subtotal + row["value"], lots + row["nominal"], None
        shares = (shares[0] + (row["pct_portfolio"] or 0.0), shares[1] + (row["pct_total"] or 0.0), shares[2] and row["pct_total"] is not None, shares[3] + 1)
        if group == "tr" and not _lots_agree(row["nominal"], row["unit"], row["value"]) and not _lost_digits(row["value"] / row["nominal"], row["unit"]):
            raise ValueError(f"a share line does not agree with itself: {ln[:60]!r}")
        # the currency follows the symbol; the last one counts ("NOK US USD NOKIA OYJ": the first is a ticker)
        cur = next((i for i in range(min(5, row["name_end"]) - 1, -1, -1) if tokens[i] in _CURRENCY), None)
        named = fund_code(ln) if cur is None else None  # "VGK - VANGUARD FTSE EUROPE ETF USD VANGUARD GROUP ...": the name runs past the first words
        if named:
            cur = next((i for i in range(row["name_end"]) if tokens[i] in _CURRENCY), None)
        if cur:
            printed, label = named or " ".join(tokens[:cur]), tokens[cur + 1:row["name_end"]]
        elif cur == 0 and not _ISIN.search(above) and (up := leading_symbol(above)):   # "FORTUM FH" / "EUR FORTUM OYJ ... 18,286.00 ...": the symbol slipped a line up
            printed, label = up, tokens[1:row["name_end"]]                          # (a line with an ISIN is the issuer of the row above)
        elif cur == 0 and k + 1 < len(lines) and (code := fund_code(lines[k + 1])) and _custodian_row(lines[k + 1].split(), num, dec) is None:
            printed, label, below = code, tokens[1:row["name_end"]], k + 1          # "USD iShares 102,00 ..." / "IGV - İSHARES EXPANDED TECH-": the fund's cell below its numbers
        elif waiting:                                   # "OYLUM TL O" ... "1.500.000,00 ...": symbol and currency a few lines up
            printed, label = waiting, tokens[:row["name_end"]]
        elif cur is None and row["name_end"] >= 1 and above.split()[:1] and above.split()[0] in _CURRENCY and symbol_like(tokens[0]):
            printed, label = tokens[0], tokens[1:row["name_end"]]             # "TL PETKİM" / "PETKM PETROKİM 12.415,00 ...": only the currency did
        elif row["name_end"] == 0 and alone:           # "TL HEKTAŞ" / "HEKTS" / "TİCARET TRAHEKTS91E4" / "1,93 3,388515 ...": the ticker came out on a line of its own
            printed, label = alone, []
        else:
            orphans += bool(row["value"])               # a line worth nothing (a lapsed right) is no loss
            continue
        waiting, above, alone = None, "", None
        symbol = _stock(printed) if group == "tr" else _foreign_symbol(printed)
        if not symbol:
            # a text print lists fund units ("ZPLIB.F") and certificates ("ALTIN.S1") here: counted in the group's total, no
            # holding. Read from a picture, every line must be a share with a ticker: a misread one ("AL TIN") is no proof
            if picture:
                raise ValueError(f"a share line opens with {printed[:16]!r}: no ticker in it")
            continue
        isin = next((t for t in label if _ISIN.fullmatch(t)), "")
        total = row["pct_total"] if row["pct_total"] is not None else (row["value"] / out["nav"] * 100.0 if out["nav"] else row["pct_portfolio"])
        last = _add(held, group, symbol, _issuer([t for t in label if t != isin]), isin,
                    row["nominal"], row["value"], row["pct_portfolio"], total)
    if orphans:
        raise ValueError(f"{orphans} share lines could not be matched to their symbol")
    out["holdings"], out["share_rows"] = _finish(held), rows
    return out


# The labels of the custodian layout's first two blocks and the asset classes of its template, as
# it prints them: a reading from pictures is put back into these spellings.
_PRINTED_LABELS = (
    "A-)Fonun Adı", "B-)Kurucunun Ünvanı", "C-)Yöneticinin Ünvanı", "D-)Toplam Değer/Net Varlık Değeri", "E-) Katılma Payı Sayısı",
    "F-)Fonun Kuruluş Tarihi", "G-)Fonun Süresi", "A-)Ay Sonu Pay Fiyatı (TL)", "A-)Haftalık Pay Fiyatı (TL)", "B-)Önceki Ay Pay Fiyatı (TL)",
    "B-)Önceki Hafta Pay Fiyatı (TL)", "C-)Aylık Pay Fiyatı Artış Oranı (TL)", "C-)Haftalık Pay Fiyatı Artış Oranı (TL)",
    "D-)Yılbaşına Göre Fiyat Artış Oranı", "E-)Yıllık Pay Fiyatı Artış Oranı",
    "I-)Katılma Payı İhraçlarından Kaynaklanan Nakit Girişleri (TL)", "İ-)Katılma Payı İadelerinden Kaynaklanan Nakit Çıkışları (TL)")
_PRINTED_ASSETS = (
    "Hisse Senedi", "Hazine Bonosu", "Devlet Tahvili", "Özel Sektör Tahvili", "Kira Sertifikaları", "Finansman Bonusu", "TPP-TPP Borçlanma",
    "BPP-BPP Borçlanma", "Opsiyon", "Varant", "Değerli Maden", "Mevduat", "Katilim Hesabı", "Diğer", "Teminat", "Yatırım Fonu",
    "Borsa Yatırım Fonu", "Repo-Trepo", "Taahhütlü Alış-Satış İşlemleri", "Vaad Sözleşmesi İşlemleri")


def _seen(text: str) -> str:
    """A text as a picture reading may give it: no spaces, and the letters it mixes up made one (ı and l, o and 0, ş and $)."""
    return re.sub(r"\s+", "", fold(text)).replace("L", "I").replace("0", "O").replace("$", "S")


def _picture_number(token: str) -> str:
    """A Turkish-format amount whose separators a picture reading mixed up ("35.000.00",
    "2.949.804.30", "269.000000"), put right: this layout prints two decimals (amounts, shares),
    three (units) or six (prices), so the last separator is the decimal one."""
    m = re.fullmatch(r"(-?)(\d[\d.,]*)[.,](\d{2}|\d{6})(\d{2}/\d{2}/\d{2,4})?", token)      # a price may run into its date
    if not m or (m.group(4) and len(m.group(3)) != 6):
        return token
    whole = m.group(2)
    if not re.fullmatch(r"\d{1,3}(?:[.,]\d{3})*|\d+", whole):        # not groups of three: not an amount of this layout
        return token
    return f"{m.group(1)}{re.sub(r'[.,]', '', whole)},{m.group(3)}{m.group(4) or ''}"


_FIRST_LABELS = "".join(_seen(lab) for lab in _PRINTED_LABELS[:7])      # "A-)Fonun Adı" to "G-)Fonun Süresi" as a picture reading gives them


def _first_block_apart(lines: list[str]) -> list[str]:
    """The first block of the layout read from a picture where it came out as one line. Some
    prints draw no rulings between its lines, so the block is one row of the page's table and the
    reading gives its labels first, A-) to G-), then their values in the same order: "A-)Fonun Adı
    B-)Kurucunun Ünvanı ... G-)Fonun Süresi TST ÖRNEK FONU ÖRNEK PORTFÖY YÖNETİMİ A.Ş. ÖRNEK
    PORTFÖY YÖNETİMİ A.Ş. 10.000.000,00 4.000.000,000 08 Nisan 2025 Süresizdir.". The fund's total
    value and its units are the amount and the three-decimal count that follow each other there;
    they are put back on lines of their own. Where the name ends and the company begins the line
    does not say: the name is then the title's (the layout prints the two alike), and the company
    is not taken from a picture anyway."""
    for i, ln in enumerate(lines):
        if not _seen(ln).startswith(_FIRST_LABELS):
            continue
        taken, pos = len(_FIRST_LABELS), 0
        while taken and pos < len(ln):
            taken -= not ln[pos].isspace()
            pos += 1
        values = ln[pos:].split()
        at = next((j for j in range(len(values) - 1)
                   if re.fullmatch(r"-?\d[\d.,]*[.,]\d{2}", values[j]) and re.fullmatch(r"\d[\d.,]*[.,]\d{3}", values[j + 1])), None)
        if at is None:
            return lines
        return [*lines[:i], f"{_PRINTED_LABELS[3]} {values[at]}", f"{_PRINTED_LABELS[4]} {values[at + 1]}", *lines[i + 1:]]
    return lines


def _custodian_picture(hints: dict, lines: list[str]) -> dict:
    """The custodian's layout read from pictures of its pages. The reading drops the colon after
    every label, misreads a letter here and there ("Sayısl", "0-)Yatırım Fonu") and may give a
    decimal comma as a point. The lines are put back into the print the layout's reader knows.

    What it then reads is held to more than a text file is, since a digit read from a picture can
    be wrong: the fund's value must be its units times its unit price, the share lines must add up
    to the group's total in value and in lots to the kuruş (the reader does this for ``picture``),
    and every BIST share must be a ticker the caller knows. The period's return is kept only when
    the two unit prices give it."""
    lines = _first_block_apart(lines)
    table = next((i for i, ln in enumerate(lines) if re.match(r"^I{2,3}-FONPORTFOYDEGERITABIOSU", _seen(ln))), len(lines))
    labels = [(_seen(lab), lab) for lab in _PRINTED_LABELS]
    assets = {_seen(a): a for a in _PRINTED_ASSETS}
    fixed: list[str] = []
    for i, ln in enumerate(lines):
        ln = ln.replace("\uff1a", ":")
        if i >= table:
            if i == table:
                ln = "III-FON PORTFÖY DEĞERİ TABLOSU"
            fixed.append(" ".join(_picture_number(t) for t in ln.split()))
            continue
        seen = _seen(ln)
        hit = next((lab for key, lab in labels if seen.startswith(key)), None)
        if hit:                                             # the label as printed, then what followed it on the line
            taken, pos = len(_seen(hit)), 0
            while taken and pos < len(ln):
                taken -= not ln[pos].isspace()
                pos += 1
            fixed.append(f"{hit} : " + " ".join(_picture_number(t) for t in ln[pos:].strip(" :").split()))
            continue
        m = re.match(r"^(\S{1,2}-\))\s*(.+?)\s*:?\s*(-?[\d.,]+)$", ln)
        if m and _seen(m.group(2)) in assets:                # a line of the asset list: "0-)Yatirim Fonu 10.38"
            fixed.append(f"{m.group(1)}{assets[_seen(m.group(2))]} : {_picture_number(m.group(3))}")
            continue
        if re.fullmatch(r"-?[\d.,]+", ln.strip()) and fixed and fixed[-1].startswith(_PRINTED_LABELS[-2]):
            ln = f"{_PRINTED_LABELS[-1]} : {_picture_number(ln.strip())}"       # the outflow, printed without its label under the inflow
        fixed.append(ln)
    out = _custodian_layout({**hints, "picture": True}, fixed, [fold(ln) for ln in fixed])
    price = out.get("price")
    if not _value_agrees(out.get("nav"), out.get("units"), price):
        raise ValueError("the fund's value, units and unit price read from the picture do not agree")
    known = hints.get("tickers")
    strangers = [h["symbol"] for h in out["holdings"] if h["kind"] == "tr" and known is not None and h["symbol"] not in known]
    if strangers:
        raise ValueError(f"a share line opens with {strangers[0]!r}: no ticker in it")
    out["founder"] = out["manager"] = out["inception"] = ""     # a misread letter would become the company's spelling; the fund's name decides the company
    for h in out["holdings"]:
        h["name"], h["isin"] = "", ""
    prev, change = out.get("prev_price"), out.get("r_period")
    if not prev or change is None or abs((price / prev - 1.0) * 100.0 - change) > 0.02:
        out["prev_price"] = out["r_period"] = None          # one of the three was misread, and nothing says which
    return out


# --------------------------------------------------------------------------- rows of the English-format layouts
def _english_row(tokens: list[str], bare: bool = False) -> dict | None:
    """A share line of the second and third layouts.

    Whatever stands before it, the line carries "nominal, purchase price, purchase date" in a row,
    and ends with the total value followed by percentages: three of them (group, portfolio, total;
    the last one printed without its sign) or two (group, total). A percentage that rounds to
    0.00 is left blank by some prints: a small lot then ends with one percentage, or (``bare``:
    accepted only where the caller knows it is inside a share group) with the value alone. A
    percentage that is not printed is returned as None.

    A nominal run into the purchase price before the date is cut on the way ("64.001,436.00
    12.02.2026": the nominal has two decimals, a price does not open with a 0). An amount whose
    first digits the print set apart is ``_unspaced``'s to put back, before this."""
    glued = re.compile(r"^(-?[\d,]*\.?\d+)(\d{2}[./]\d{2}[./]\d{4})$")       # "11.1830/10/2026": the price ran into the date
    nominal_price = re.compile(r"^(-?\d{1,3}(?:,\d{3})*\.\d{2})([1-9]\d{0,2}(?:,\d{3})*\.\d+)$")
    split: list[str] = []
    for k, t in enumerate(tokens):
        m = glued.match(t) or (nominal_price.match(t) if k + 1 < len(tokens) and _DATE.fullmatch(tokens[k + 1]) else None)
        split.extend(m.groups() if m else (t,))
    tokens = split
    n = len(tokens)
    plain = lambda t: "%" not in t and en_number(t) is not None  # noqa: E731
    # the nominal is printed with two decimals; one print drops them on small lots ("104 46.98 05.08.2026")
    start = next((i for i in range(1, n - 4) if re.fullmatch(r"-?[\d,]+\.\d{2}", tokens[i]) and plain(tokens[i + 1]) and _DATE.fullmatch(tokens[i + 2])), None)
    if start is None:
        start = next((i for i in range(1, n - 4) if plain(tokens[i]) and plain(tokens[i + 1]) and _DATE.fullmatch(tokens[i + 2])), None)
    if start is None:
        return None
    pcts = lambda *ix: all(tokens[j].count("%") == 1 for j in ix)  # noqa: E731
    money = lambda j: re.fullmatch(r"-?[\d,]+\.\d{2}", tokens[j]) is not None  # noqa: E731
    if n - start >= 7 and pcts(-3, -2) and money(-4) and en_number(tokens[-1]) is not None:
        value, portfolio, total = en_number(tokens[-4]), en_number(tokens[-2]), en_number(tokens[-1])
    elif n - start >= 6 and pcts(-2, -1) and money(-3):
        value, total = en_number(tokens[-3]), en_number(tokens[-1])
        portfolio = total
    elif n - start >= 5 and pcts(-1) and money(-2) and "%" not in tokens[-2]:
        value, portfolio, total = en_number(tokens[-2]), None, None
    elif bare and n - start >= 5 and money(-1) and not any("%" in t for t in tokens[-2:]):
        value, portfolio, total = en_number(tokens[-1]), None, None
    else:
        return None
    return {"start": start, "nominal": en_number(tokens[start]), "value": value, "pct_portfolio": portfolio, "pct_total": total}


def _unspaced(tokens: list[str]) -> list[str]:
    """One print of the second layout (English number format) lays a run of blanks over its unit value
    column and the head of the total value after it, so both come out a character at a time:
    "5 9 . 4 5 1 ,783,500.00" is 59.45 and 1,783,500.00, "# # # # # # # 1 1 ,737,192.98" a unit
    value too wide for its column and 11,737,192.98. The unit value has two decimals: the digits
    after them open the total."""
    out: list[str] = []
    i = 0
    while i < len(tokens):
        j = i
        while j < len(tokens) and re.fullmatch(r"[\d.,#-]", tokens[j]):
            j += 1
        m = re.fullmatch(r"(-?\d[\d,]*\.\d{2}|#+)(-?\d{1,3})", "".join(tokens[i:j])) if j - i >= 2 and j < len(tokens) else None
        if m and re.fullmatch(r"-?\d{1,3}(?:,\d{3})*\.\d{2}", m.group(2) + tokens[j]):
            out += [m.group(1), m.group(2) + tokens[j]]
            i = j + 1
        else:
            out += tokens[i:max(j, i + 1)]
            i = max(j, i + 1)
    return out


def _compact_row(tokens: list[str]) -> dict | None:
    """A share line of the short table one print of the second layout uses: ticker, issuer, nominal,
    value, share of the fund ("AEFES ANADOLU EFES 130,000.00 2,298,400.00 1.33%"); for a foreign
    share its ISIN and its ticker with the exchange ("US0079031078 AMD US EQUITY 707.00 20,877,421.99 3.08%")."""
    money = re.compile(r"-?[\d,]+\.\d{2}")
    if len(tokens) < 4 or tokens[-1].count("%") != 1 or not (money.fullmatch(tokens[-2]) and money.fullmatch(tokens[-3])):
        return None
    foreign = _ISIN.fullmatch(tokens[0]) is not None
    pct = en_number(tokens[-1])
    if pct is None or not (foreign or _TICKER.fullmatch(tokens[0])):
        return None
    return {"start": len(tokens) - 3, "nominal": en_number(tokens[-3]), "value": en_number(tokens[-2]), "pct_portfolio": pct, "pct_total": pct,
            "isin": tokens[0] if foreign else "", "symbol": _foreign_symbol(" ".join(tokens[1:-3])) if foreign else tokens[0]}


def _is_turkish(amount: str | None) -> bool:
    """Which way a file writes its numbers, from one of its large amounts: '91.549.025,44' and
    '5.232.518.030' are Turkish, '67,075,257.36' and '96,743,011' English. The last separator is
    the decimal one; a lone separator before exactly three digits groups thousands."""
    a = (amount or "").lstrip("-")
    dot, comma = a.rfind("."), a.rfind(",")
    if dot >= 0 and comma >= 0:
        return comma > dot
    if comma >= 0:
        return a.count(",") == 1 and len(a) - comma - 1 != 3
    return a.count(".") > 1


# --------------------------------------------------------------------------- 2. the second layout
def _two_strips(lines: list[str], folded_lines: list[str], num) -> tuple[list[str], list[str]]:
    """One print of this layout is wider than its pages: the portfolio table's lines stop after the
    repo columns ("... 19.11.2026 0.00 0.00") and its last columns (unit value, total value, the
    percentages) follow at the end of the file under "GÜNLÜK BR DEĞER ...", as lines of figures
    alone: one for each line of the table and for each group total, in the same order. Such a table
    is put back together line by line. It is left as it is unless the two halves pair up exactly;
    a share line in lira must then agree with itself (its lots times its unit value is its value)."""
    first = next((i for i, ln in enumerate(folded_lines) if re.match(r"^3\s*-\s*FON PORTFOY DEGERI TABLOSU", ln)), None)
    last = next((i for i, ln in enumerate(folded_lines) if re.match(r"^4\s*-\s*FON TOPLAM DEGERI TABLOSU", ln)), None)
    head = next((i for i, ln in enumerate(folded_lines) if ln.startswith("GUNLUK BR")), None)
    if first is None or last is None or head is None or not first < last < head:
        return lines, folded_lines
    figures = [j for j in range(head + 1, len(lines)) if all(re.fullmatch(r"-?[\d.,]*\d%?", t) for t in lines[j].split())]
    left: list[tuple[int, str | None]] = []             # a line of the table and its section; a group total has none
    section = ""
    for i in range(first + 1, last):
        sec = re.match(r"^[A-Z]\)\s*(.+)$", folded_lines[i])
        if sec:
            section = sec.group(1)
        elif re.match(r"^(?:GRUP )?TOPLAM[I:]?(?: |$)", folded_lines[i]):
            left.append((i, None))
        elif lines[i].startswith(_CURRENCY) and _DATE.search(lines[i]):
            left.append((i, section))
    if not left or len(left) != len(figures) or any("%" in lines[i] for i, _ in left):
        return lines, folded_lines
    joined = list(lines)
    for (i, section), j in zip(left, figures):
        right = lines[j].split()
        if (section is None) != (len(right) == 3):      # a total: its value and two percentages; a line: its unit value first
            return lines, folded_lines
        if section and "HISSE" in section and "YABANCI" not in section and lines[i].startswith(("TL", "TRY")):
            tokens = lines[i].split()
            d = next((k for k, t in enumerate(tokens) if _DATE.fullmatch(t)), 0)
            nominal, unit, value = (num(tokens[d - 2]) if d >= 2 else None), num(right[0]), num(right[1])
            if nominal is None or unit is None or value is None:
                return lines, folded_lines
            if not _lots_agree(nominal, unit, value):
                raise ValueError(f"a share line does not agree with itself: {lines[i][:40]!r} and {lines[j]!r}")
        joined[i] = f"{lines[i]} {lines[j]}"
    drop = set(figures)
    joined = [ln for k, ln in enumerate(joined) if k not in drop]
    return joined, [fold(ln) for ln in joined]


def _second_layout(hints: dict, title: str, lines: list[str], folded_lines: list[str]) -> dict:
    """``lines`` start at "1- FONU TANITICI BİLGİLER"; ``title`` is the (folded) line before it."""
    raw, folded = "\n".join(lines), "\n".join(folded_lines)
    name = _between(raw, folded, r"A\.\s*FONUN ADI", r"\n\s*B\. ")
    m = re.match(r"^([A-Z0-9]{3}) FON\b", title)        # "TST FON EKİM 2026 ...": the title opens with the code
    code = m.group(1) if m else None
    if code is None:                                    # ... or it opens the fund's name
        m, hint = re.match(r"^([A-Z0-9]{3})[\s-]", fold(name)), hints.get("code")
        code = m.group(1) if m and (hint is None or m.group(1) == hint) else hint
        if not code:
            raise ValueError("this layout carries no fund code and the listing gave none")
    out: dict = {"code": code, "layout": "second", **_title_period(title, hints, f"no period in the title: {title[:50]!r}")}
    m = re.search(r"E\. TOPLAM DEGER/NET[^:\n]*:\s*(-?[\d.,]+)", folded)
    turkish = _is_turkish(m.group(1) if m else None)
    num = tr_number if turkish else en_number

    def value(pattern: str) -> float | None:           # "-8.61%", "-%10.02" and "%1.31" are all in use
        mm = re.search(pattern + r"[^:\n]*:\s*(-?)\s*%?\s*(-?[\d.,]+)%?", folded)
        v = num(mm.group(2).lstrip("-")) if mm else None
        return None if v is None else -v if "-" in mm.group(1) + mm.group(2) else v

    out["name"] = _strip_code(name or lines[0], code)
    out["manager"] = _between(raw, folded, r"C\. YONETICI[^:\n]*", r"\n\s*D\. ")
    founder = _between(raw, folded, r"B\. KURUCUNUN[^:\n]*", r"\n\s*C\. ")
    # overlapping print sometimes garbles this one line; a founder that is not plain text gives way to the manager
    out["founder"] = founder if re.fullmatch(r"[\w .,&'-]{6,}", founder) and "PORTF" in fold(founder) else out["manager"]
    out["inception"] = _between(raw, folded, r"G\. FONUN KURULUS[^:\n]*", r"\n\s*H\. ")
    out["nav"] = value(r"E\. TOPLAM DEGER/NET")
    out["units"] = value(r"F\. KATILMA PAYI")
    out["price"] = value(r"A\. (?:AY SONU|HAFTA SONU|HAFTALIK) KATILMA PAYI FIYATI")
    out["prev_price"] = value(r"B\. ONCEKI (?:AY|HAFTA) KATILMA PAYI FIYATI")
    out["r_period"] = value(r"C\. (?:AYLIK|HAFTALIK) KATILMA PAYI FIYATI ARTIS")
    out["r_ytd"] = value(r"D\. YILBASINA GORE FIYAT ARTIS")
    out["r_1y"] = value(r"E\. YILLIK KATILMA PAYI FIYATI ARTIS")
    out["inflow"] = value(r"KATILMA PAYI IHRACLARINDAN KAYNAKLANAN NAKIT GIRISLERI")
    out["outflow"] = value(r"KATILMA PAYI IADELERINDEN KAYNAKLANAN NAKIT CIKISLARI")
    mm = re.search(r"FON PORTFOY DEGERI\s*:?\s*(-?[\d.,]+[.,]\d{2})\b", folded)
    out["portfolio_value"] = num(mm.group(1)) if mm else None

    assets: dict[str, float] = {}
    a, b = re.search(r"\nF\. (?:AYLIK|HAFTALIK) ORTALAMA PORTFOYDEKI", folded), re.search(r"\nG\. (?:AYLIK|HAFTALIK) ORTALAMA", folded)
    if a and b and a.start() < b.start():
        for ln in raw[a.start():b.start()].splitlines()[2:]:
            mm = re.match(r"^([^:]{3,60}?)\s*:\s*%?(-?[\d.,]+)%?$", ln)
            if mm and (v := num(mm.group(2))):
                assets[mm.group(1).strip()] = v
    out["assets"] = assets

    lines, folded_lines = _two_strips(lines, folded_lines, num)
    held: dict[tuple[str, str], dict] = {}
    group, rows, subtotal = None, 0, 0.0
    out["share_table"] = False                          # a share section with a total line: one that holds something
    for ln, ln_f in zip(lines, folded_lines):
        sec = re.match(r"^[A-Z]\)\s*(.+)$", ln_f)
        if sec:                                         # "A) HİSSE SENETLERİ", "B) ...": only share sections are read
            label = sec.group(1)
            group, subtotal = (("foreign" if "YABANCI" in label else "tr") if "HISSE" in label else None), 0.0
            continue
        if group is None:
            continue
        if re.match(r"^(?:GRUP )?TOPLAM[I:]?(?: |$)", ln_f):          # "GRUP TOPLAMI <nominal> <value> ...", "TOPLAM: <nominal> <value>"
            out["share_table"] = True
            stated = [num(t) for t in ln.split()[2 if ln_f.startswith("GRUP") else 1:]]
            _add_up(subtotal, stated[1] if len(stated) >= 2 else None, "share")
            group = None
            continue
        tokens = _to_english(ln.split()) if turkish else _unspaced(ln.split())
        cur = next((c for c in _CURRENCY if tokens and tokens[0].startswith(c)), None)       # "TRY AKBANK" and "TRYAKBANK"
        row = _english_row(tokens) if cur else None
        if row is None:
            row = _compact_row(tokens)                  # the short table: no currency, the ticker opens the line
            if row is None:
                continue
            rows, subtotal = rows + 1, subtotal + row["value"]
            if row["symbol"]:
                _add(held, "foreign" if row["isin"] else group, row["symbol"], _issuer(tokens[1:row["start"]]), row["isin"],
                     row["nominal"], row["value"], row["pct_portfolio"], row["pct_total"])
            continue
        rows, subtotal = rows + 1, subtotal + row["value"]
        for key in ("pct_portfolio", "pct_total"):      # a percentage the print left blank
            if row[key] is None:
                row[key] = row["value"] / out["nav"] * 100.0 if out["nav"] else 0.0
        at = row["start"] - 1                           # the symbol stands before the nominal, past the "0.00 0" of the coupon columns
        while at > 0 and en_number(tokens[at]) is not None:
            at -= 1
        if at <= 0:
            continue
        first = tokens[0][len(cur):]
        label = ([first] if first else []) + [t for t in tokens[1:at] if en_number(t) is None]
        kind, symbol, isin = (group if cur in ("TL", "TRY") else "foreign"), tokens[at], ""
        if _ISIN.fullmatch(symbol) or kind == "foreign":
            # a foreign share: the code column holds its ISIN (or its ticker), the issuer column "GOOGL US EQUITY"
            isin, kind = (symbol if _ISIN.fullmatch(symbol) else ""), "foreign"
            symbol = _foreign_symbol(" ".join(label)) if isin and label else symbol
        else:
            symbol = _stock(symbol)
        if not symbol:
            continue
        _add(held, kind, symbol, _issuer(label), isin, row["nominal"], row["value"], row["pct_portfolio"], row["pct_total"])
    out["holdings"], out["share_rows"] = _finish(held), rows
    return out


# --------------------------------------------------------------------------- 3. the third layout
def _third_layout(code: str | None, lines: list[str], folded_lines: list[str]) -> dict:
    if not code:
        raise ValueError("this layout carries no fund code and the listing gave none")
    raw, folded = "\n".join(lines), "\n".join(folded_lines)
    rng = next((m for ln in folded_lines[:4] if (m := _RANGE.search(ln))), None)
    if rng is None:
        raise ValueError("no reporting period in the first lines")
    out: dict = {"code": code, "layout": "third", **_range_period(*_dates(rng))}
    m = re.search(r"D\. TOPLAM DEGER[^:\n]*:\s*(?:\(TL\)\s*)?(-?[\d.,]+)", folded)
    turkish = _is_turkish(m.group(1) if m else None)
    num = tr_number if turkish else en_number

    def value(pattern: str) -> float | None:
        mm = re.search(pattern + r"[^:\n]*:\s*(?:\(TL\)\s*)?(-?[\d.,]+)%?", folded)
        return num(mm.group(1)) if mm else None

    out["name"] = _between(raw, folded, r"A\. FONUN ADI", r"\n\s*B\. ")
    out["founder"] = _between(raw, folded, r"B\. KURUCUNUN UNVANI", r"\n\s*C\. ")
    out["manager"] = _between(raw, folded, r"C\. YONETICININ UNVANI", r"\n")
    out["inception"] = _between(raw, folded, r"F\. FONUN KURULUS TARIHI", r"\n")
    out["nav"] = value(r"D\. TOPLAM DEGER")
    out["units"] = value(r"E\. KATILMA PAYI SAYISI")
    out["price"] = value(r"A\. (?:HAFTA|AY) SONU KATILMA PAYI FIYATI")
    out["prev_price"] = value(r"B\. ONCEKI (?:HAFTA|AY) KATILMA PAYI FIYATI")
    out["r_period"] = value(r"C\.\s*(?:HAFTALIK|AYLIK) KATILMA PAYI FIYATI ARTIS ORANI")
    out["r_ytd"] = value(r"YILBASINA GORE FIYAT ARTIS ORANI")
    out["r_1y"] = value(r"YILLIK KATILMA PAYI FIYAT ARTIS ORANI")
    out["inflow"] = value(r"KATILMA PAYI IHRC\. NAKIT GIRISLERI")
    out["outflow"] = value(r"KATILMA PAYI IADE\. NAKIT CIKISLARI")
    out["portfolio_value"] = None

    assets: dict[str, float] = {}
    a = folded.find("MENKUL KIYMETLER YUZDESI")
    b = folded.find("ORTALAMA TEDAVUL ORANI", a) if a >= 0 else -1
    if 0 <= a < b:
        for ln in raw[a:b].splitlines()[1:-1]:
            mm = re.match(r"^(.{2,60}?)\s+(-?[\d.,]+)%$", ln)
            if mm and (v := num(mm.group(2))):
                assets[mm.group(1).strip()] = v
    out["assets"] = assets

    held: dict[tuple[str, str], dict] = {}
    rows, subtotal, in_shares = 0, 0.0, False
    for ln, ln_f in zip(lines, folded_lines):           # "AKBNK.E AKBANK T.A.Ş TRAAKBNK91N6 0.00% 0 100,000.00 67.70 01.10.2026 ..."
        if re.fullmatch(r"[A-Z]\.\s?[A-Z][A-Z .,/()-]*", ln_f):                 # a section title: "A.PAY", "B.BORÇLANMA ARAÇLARI"
            in_shares, subtotal = re.fullmatch(r"A\.\s*PAY", ln_f) is not None, 0.0
            continue
        total = re.match(r"^ANA GRUP TOPLAM\S*\s+-?[\d.,]+\s+(-?[\d.,]+[.,]\d{2})\s*-?\d{1,3}[.,]\d{1,2}%", ln_f) if in_shares else None
        if total:                                       # "Ana Grup Toplamı 174.235.003,00 3.099.114.936,75100,00% 97,29%"
            _add_up(subtotal, num(total.group(1)), "share")
            in_shares = False
            continue
        tokens = ln.split()
        if len(tokens) < 8:
            continue
        if turkish:
            tokens = _to_english(tokens)
        row = _english_row(tokens, bare=in_shares)
        if row is None:
            continue
        subtotal += row["value"] if in_shares else 0.0
        if not re.fullmatch(r"[A-Z][A-Z0-9]{2,5}\.E", tokens[0]):
            rows += in_shares
            continue
        rows += 1
        for key in ("pct_portfolio", "pct_total"):      # a percentage the print left blank
            if row[key] is None:
                row[key] = row["value"] / out["nav"] * 100.0 if out["nav"] else 0.0
        isin = next((t for t in tokens[1:row["start"]] if _ISIN.fullmatch(t)), "")
        label = [t for t in tokens[1:row["start"]] if t != isin and en_number(t) is None]
        _add(held, "tr", tokens[0][:-2], _issuer(label), isin, row["nominal"], row["value"], row["pct_portfolio"], row["pct_total"])
    out["holdings"], out["share_rows"] = _finish(held), rows
    return out


# --------------------------------------------------------------------------- 4. the fourth layout
# "26.10.2026 - 30.10.2026PORTFÖY DAĞILIM RAPORUDUR." for a week or a month, "AĞUSTOS 2026 AYLIK RAPORUDUR." for a month
_FOURTH_TITLE = re.compile(rf"^(?:\d{{2}}[./]\d{{2}}[./]\d{{4}}\s*-\s*\d{{2}}[./]\d{{2}}[./]\d{{4}}\s*PORTFOY DAGILIM|(?:{_MONTH_RE}) 20\d{{2}} AYLIK) RAPORUDUR")
_ROW_4_TAIL = r"\s+(?P<isin>[A-Z]{2}[A-Z0-9]{9}\d)\s+(?P<name>.+?)\s+(?P<nom>-?[\d,]+\.\d{2})\s+(?P<val>-?[\d,]+\.\d{2})\s+(?P<pct>-?\d+\.\d+)$"
_ROW_4 = re.compile(r"^(?P<sym>[A-Z][A-Z0-9]{2,5})" + _ROW_4_TAIL)
# a foreign share is listed by its own market's symbol: "MU", "V US", "AAPL.O", "LITE.OQ", "IFXGN.DE", "MOGa.N"
_ROW_4_FOREIGN = re.compile(r"^(?P<sym>[A-Z0-9][A-Za-z0-9]{0,5}(?:\.[A-Z]{1,3}| [A-Z]{2})?)" + _ROW_4_TAIL)


def _fourth_layout(hints: dict, lines: list[str], folded_lines: list[str]) -> dict:
    code = hints.get("code")
    if not code:
        raise ValueError("this layout carries no fund code and the listing gave none")
    raw, folded = "\n".join(lines), "\n".join(folded_lines)
    at = next(i for i, ln in enumerate(folded_lines[:6]) if _FOURTH_TITLE.search(ln))
    out: dict = {"code": code, "layout": "fourth", **_title_period(folded_lines[at], hints, f"no period in the title: {lines[at][:50]!r}")}

    def value(pattern: str) -> float | None:           # labels wrap onto the following lines; the value stays on the first
        mm = re.search(pattern + r"\s*:\s*(-?[\d,]+(?:\.\d+)?)%?", folded)
        return en_number(mm.group(1)) if mm else None

    out["name"] = _between(raw, folded, r"A\. FONUN ADI", r"\n\s*B\. ") or (lines[at - 1] if at else "")
    out["founder"] = _between(raw, folded, r"B\. KURUCUNUN UNVANI", r"\n\s*C\. ")
    out["manager"] = _between(raw, folded, r"C\. YONETICININ UNVANI", r"\n")
    out["inception"] = _between(raw, folded, r"E\. FONUN KURULUS TARIHI", r"\n")
    out["nav"] = value(r"TOPLAM DEGER/NET")
    out["units"] = value(r"KATILMA PAYI SAYISI")
    out["price"] = value(r"A\. DONEM SONU KATILMA")
    out["prev_price"] = value(r"B\. ONCEKI DONEM")
    out["r_period"] = value(r"C\. DONEMSEL KATILMA")
    out["r_ytd"] = value(r"YILBASINA GORE FIYAT")
    out["r_1y"] = value(r"D\. YILLIK KATILMA PAYI")
    flows = re.findall(r"KATILMA PAYI\s*:\s*(-?[\d,]+(?:\.\d+)?)\s*\n\s*(IHRACLARINDAN|IADELERINDEN)", folded)
    out["inflow"] = next((en_number(v) for v, k in flows if k == "IHRACLARINDAN"), None)
    out["outflow"] = next((en_number(v) for v, k in flows if k == "IADELERINDEN"), None)
    out["portfolio_value"] = None

    assets: dict[str, float] = {}
    a = folded.find("MENKUL KIYMETLER")
    b = folded.find("PORTFOY DEVIR HIZI", a) if a >= 0 else -1
    if 0 <= a < b:
        for ln in raw[a:b].splitlines()[1:]:
            mm = re.match(r"^([^:%]{3,60}?)\s+(-?[\d.]+)%$", ln)
            if mm and (v := en_number(mm.group(2))):
                assets[mm.group(1).strip()] = v
    out["assets"] = assets

    held: dict[tuple[str, str], dict] = {}
    group, rows, subtotal = None, 0, 0.0
    for ln, ln_f in zip(lines, folded_lines):
        sec = re.match(r"^[A-Z]\)\s*(.+)$", ln_f)
        if sec:
            group, subtotal = (("foreign" if "YABANCI" in sec.group(1) else "tr") if "HISSE" in sec.group(1) else None), 0.0
            continue
        total = re.match(r"^TOPLAM\s+-?[\d,]+\.\d{2}\s+(-?[\d,]+\.\d{2})\s+-?\d+\.\d+$", ln) if group else None
        if total:                                       # "TOPLAM <nominal> <value> <pct>": the share lines read must add up to it
            _add_up(subtotal, en_number(total.group(1)), "share")
            group = None
            continue
        row = (_ROW_4_FOREIGN if group == "foreign" else _ROW_4).match(ln) if group else None
        if row:
            pct = en_number(row["pct"])
            rows, subtotal = rows + 1, subtotal + en_number(row["val"])
            symbol = _foreign_symbol(row["sym"]) if group == "foreign" else row["sym"]
            _add(held, group, symbol, row["name"].strip(), row["isin"], en_number(row["nom"]), en_number(row["val"]), pct, pct)
    out["holdings"], out["share_rows"] = _finish(held), rows
    return out


# --------------------------------------------------------------------------- 5. the fifth layout
_ROW_5 = re.compile(r"^(?P<n>\d+) (?P<sym>[A-Z0-9]+\.[A-Z0-9]+) (?P<name>.*?) ?(?P<nom>-?[\d.]+,\d{3}) (?P<val>-?[\d.]+,\d{2}) (?P<pct>-?[\d.]+,\d{4,6}) -?[\d.]+,\d+$")


def _fifth_layout(hints: dict, title: str, lines: list[str], folded_lines: list[str]) -> dict:
    """``lines`` start at "1 - FONU TANITICI BİLGİLER"; ``title`` is the two (folded) lines before
    it: the fund's short name, then "Ekim-2026 AYLIK RAPORU" or "26 Ekim - 01 Kasım 2026 HAFTALIK
    RAPORU". Numbers are in the Turkish format."""
    raw, folded = "\n".join(lines), "\n".join(folded_lines)
    name = _between(raw, folded, r"A - FONUN ADI", r"\n\s*B - ")
    m, hint = re.match(r"^([A-Z0-9]{3})\s*-", fold(name)) or re.match(r"^([A-Z0-9]{3})\s*-", title), hints.get("code")
    code = m.group(1) if m and (hint is None or m.group(1) == hint) else hint
    if not code:
        raise ValueError("no fund code in the report and the listing gave none")
    out: dict = {"code": code, "layout": "fifth", **_title_period(title, hints, f"no period in the title: {title[:60]!r}")}

    def value(pattern: str) -> float | None:
        mm = re.search(pattern + r"\s*:\s*(-?[\d.,]+)", folded)
        return tr_number(mm.group(1)) if mm else None

    # one company prints this layout with the first block's labels of the custodian's template ("D - TOPLAM DEĞER/NET
    # VARLIK DEĞERİ", "E - KATILMA PAYI SAYISI", "F - FONUN KURULUŞ TARİHİ") and "KATILMA PAYI" in the prices' labels
    out["name"] = _strip_code(name, code)
    out["founder"] = _between(raw, folded, r"B - KURUCUNUN UNVANI", r"\n\s*C - ")
    out["manager"] = _between(raw, folded, r"C - YONETICININ UNVANI", r"\n\s*D - ")
    out["inception"] = _between(raw, folded, r"[GF] - FONUN KURULUS TARIHI", r"\n\s*[HG] - ")
    out["nav"] = value(r"(?:E - FON TOPLAM DEGERI|D - TOPLAM DEGER/NET VARLIK DEGERI)")
    out["units"] = value(r"(?:F - TEDAVULDEKI PAY SAYISI|E - KATILMA PAYI SAYISI)")
    out["price"] = value(r"A - (?:AY|HAFTANIN) SONU (?:PAY|KATILMA PAYI) FIYATI")
    out["prev_price"] = value(r"B - ONCEKI (?:AY|HAFTANIN) (?:PAY|KATILMA PAYI) FIYATI")
    out["r_period"] = value(r"C - (?:AYLIK|HAFTALIK) (?:PAY|KATILMA PAYI) FIYATI ARTIS ORANI")
    out["r_ytd"] = value(r"D - YIL BASINA GORE FIYAT ARTIS ORANI")
    out["r_1y"] = value(r"E - YILLIK (?:PAY|KATILMA PAYI) FIYATI ARTIS ORANI")
    out["inflow"] = value(r"J - KATILMA PAYI IHRACLARINDAN KAYNAKLANAN NAKIT GIRISLERI")
    out["outflow"] = value(r"K - KATILMA PAYI IADELERINDEN KAYNAKLANAN NAKIT CIKISLARI")
    mm = re.search(r"\nA\. FON PORTFOY DEGERI\s+(-?[\d.]+,\d{2})\b", folded)
    out["portfolio_value"] = tr_number(mm.group(1)) if mm else None

    assets: dict[str, float] = {}
    a, b = re.search(r"\nF - (?:AYLIK|HAFTALIK) ORTALAMA PORTFOYDEKI", folded), re.search(r"\nG - (?:AYLIK|HAFTALIK) ORTALAMA", folded)
    if a and b and a.start() < b.start():
        for ln in raw[a.start():b.start()].splitlines()[2:]:
            mm = re.match(r"^([^:]{3,60}?)\s*:\s*(-?[\d.,]+)$", ln)
            if mm and (v := tr_number(mm.group(2))):
                assets[mm.group(1).strip()] = v
    out["assets"] = assets
    nav = out["nav"] or 0.0

    held: dict[tuple[str, str], dict] = {}
    rows = 0
    if any(ln.startswith(TABLE_MARK) for ln in lines):
        # monthly: the ruled table, one line per row with its cells (see ``pdf_text``)
        cols: dict[str, int] = {}
        section, kind, subtotal = "", "tr", 0.0
        for ln in lines:
            if not ln.startswith(TABLE_MARK):
                continue
            cells = _cells(ln)
            cells_f = [fold(c) for c in cells]
            if "ISIN KODU" in cells_f:                  # a header row opens a section and names its columns
                section, kind, subtotal = cells_f[0], "tr", 0.0
                cols = {"code": cells_f.index("ISIN KODU")}
                for key, start in (("name", "IHRAC"), ("nominal", "NOMINAL DEGER"), ("unit", "GUNLUK BIRIM DEGER"), ("value", "TOPLAM DEGER"),
                                   ("pct", "TOPLAM (%)")):
                    cols[key] = next((i for i, c in enumerate(cells_f) if c.startswith(start)), -1)
                continue
            if not cols or min(cols.values()) < 0 or len(cells) <= max(cols.values()):
                continue
            shares = bool(re.match(r"^A\.\s*(?:PAY|HISSE)", section))
            if cells_f[0].startswith("FON/ORTAKLIK PORTFOY DEGERI"):
                out["portfolio_value"] = tr_number(cells[cols["value"]])
            if not shares:
                continue
            if cells_f[0].startswith("GRUP TOPLAMI"):
                _add_up(subtotal, tr_number(cells[cols["value"]]), "share")
                continue
            if cells[0] and not cells[cols["code"]]:    # "ARA GRUP TOPLAMI", or the label of a sub-group
                kind = "foreign" if "YABANCI" in cells_f[0] else kind if "TOPLAM" in cells_f[0] else "tr"
                continue
            value_, nominal, unit = tr_number(cells[cols["value"]]), tr_number(cells[cols["nominal"]]), tr_number(cells[cols["unit"]])
            if value_ is None or not cells[cols["code"]]:
                continue
            rows, subtotal = rows + 1, subtotal + value_
            if cells[cols["code"]].upper().endswith(".E") and not _lots_agree(nominal, unit, value_):
                # an amount too wide for its column: its first digits are printed in the cell to the left
                wider = tr_number(cells[cols["nominal"] - 1] + cells[cols["nominal"]]) if cols["nominal"] > 0 else None
                if not _lots_agree(wider, unit, value_):
                    raise ValueError(f"a share line does not agree with itself: {cells[cols['code']]} {cells[cols['nominal']]} x {cells[cols['unit']]} is not {cells[cols['value']]}")
                nominal = wider
            symbol = _stock(cells[cols["code"]]) if kind == "tr" and cells[cols["code"]].upper().endswith(".E") else None
            if kind == "foreign":
                symbol = _foreign_symbol(cells[cols["code"]])
            if not symbol:
                continue
            pct = tr_number(cells[cols["pct"]])
            _add(held, kind, symbol, cells[cols["name"]], "", nominal, value_, pct, pct)
        if not cols:
            raise ValueError("the tables of this layout could not be read from their rulings")
        if out["portfolio_value"]:
            for h in held.values():
                h["pct_portfolio"] = h["value"] / out["portfolio_value"] * 100.0
    elif any("ISIN KODU IHRACCI" in ln for ln in folded_lines):
        # the monthly print read without its rulings: every cell cut in two, nothing to rely on
        raise ValueError("the tables of this layout need the fine reading of the file")
    else:
        # weekly: "A - HİSSE SENETLERİ ..." then numbered lines "1 AKBNK.E AKBANK TAS 60.000,000 3.654.000,00 4,248976 73,450"
        group, kind, expect = False, "tr", 1
        for ln, ln_f in zip(lines, folded_lines):
            sec = re.match(r"^([A-Z]) - (.+)$", ln_f)
            if sec and " IHRACCI " in ln_f:
                if group and not sec.group(2).startswith("HISSE"):
                    break
                group = sec.group(2).startswith("HISSE")
                continue
            if not group:
                continue
            if re.match(r"^\d+\. ", ln_f):              # "1. Banka İştirak ve Hissedarları", "3. Yabancı Hisse Senetleri"
                kind = "foreign" if "YABANCI" in ln_f else "tr"
                continue
            row = _ROW_5.match(ln)
            if row is None:
                if ln_f.startswith("4 - TOPLAM DEGERI"):
                    break
                continue
            if int(row["n"]) not in (expect, 1):        # the lines are numbered (from 1 in each group): a gap is a line that was not read
                raise ValueError(f"share line {expect} of this layout is missing or could not be read")
            rows, expect = rows + 1, int(row["n"]) + 1
            symbol = (_stock(row["sym"]) if row["sym"].endswith(".E") else None) if kind == "tr" else _foreign_symbol(row["sym"])
            if not symbol:
                continue
            value_ = tr_number(row["val"])
            _add(held, kind, symbol, row["name"].strip(), "", tr_number(row["nom"]), value_, tr_number(row["pct"]),
                 value_ / nav * 100.0 if nav else tr_number(row["pct"]))
    out["holdings"], out["share_rows"] = _finish(held), rows
    return out


# --------------------------------------------------------------------------- 6. the print that arrives as pictures
def _picture_layout(hints: dict, title: list[str], lines: list[str]) -> dict:
    """``lines`` start at "I-FONU TANITICI BILGILER"; ``title`` is what stands above it: the fund's
    name, its code in brackets, "01/10/2026 - 31/10/2026 TARİHLERİ ARASI FON RAPORU".

    The text comes from OCR: words run together ("D-TOPLAMDEGER 594,227,613.97"), so labels are
    matched without their spaces and a value is the last thing on its line. The numbers are in the
    English or the Turkish format, by company and month; the fund's total value tells which."""
    squeezed = [re.sub(r"\s+", "", fold(ln)) for ln in lines]
    head = " ".join(title)
    m = re.search(r"\(\s*([A-Z0-9]{3})\s*\)", fold(head))
    code = hints.get("code") or (m.group(1) if m else None)        # the listing knows the fund; a code read from a picture may be misread
    if not code:
        raise ValueError("no fund code in the title and the listing gave none")
    rng = _RANGE.search(fold(head))
    if rng is None:
        raise ValueError(f"no period in the title: {head[:60]!r}")
    out: dict = {"code": code, "layout": "picture", **_range_period(*_dates(rng))}

    def last(*needles: str, without: str = "") -> str | None:
        """The last token of the first line whose squeezed label holds every needle."""
        for ln, sq in zip(lines, squeezed):
            if all(n in sq for n in needles) and not (without and without in sq):
                return ln.split()[-1] if ln.split() else None
        return None

    turkish = _is_turkish((last("D-TOPLAMDEGER") or "").rstrip("%"))
    num = tr_number if turkish else en_number

    def figure(*needles: str, without: str = "") -> float | None:
        return num(last(*needles, without=without))

    def numbers(line: str) -> list[str]:
        """A line's tokens with their numbers in the English format, cut pieces mended."""
        tokens = line.split()
        return _mend(_to_english(tokens)) if turkish else [_picture_english(t) for t in _mend(tokens)]

    name = next((ln for ln in title if not re.search(r"^\(.*\)$|\d{2}/\d{2}/\d{4}", ln.strip())), "")
    out["name"] = name.strip()
    company = re.match(r"^(.+?)PORTFOYYONETIMI", next((sq for sq in squeezed if sq.startswith("B-KURUCUNUN")), "")[len("B-KURUCUNUNUNVANI"):])
    out["founder"] = out["manager"] = f"{company.group(1)} PORTFÖY YÖNETİMİ A.Ş." if company else ""
    out["inception"] = last("FONUNKURULUS") or ""
    out["nav"] = figure("D-TOPLAMDEGER")
    out["units"] = figure("KATILMAPAYISAYISI")
    out["price"] = figure("SONUKATILMAPAYFIYATI")
    out["prev_price"] = figure("ONCEKI", "KATILMAPAYFIYATI")
    out["r_period"] = figure("KATILMAPAYIFIYATIARTISORANI", without="YILLIK")
    out["r_ytd"] = figure("YILBASINAGOREFIYATARTISORANI")
    out["r_1y"] = figure("YILLIKKATILMAPAYIFIYATIARTISORANI")
    out["inflow"] = figure("IHRACLARINDANKAYNAKLANAN")
    out["outflow"] = figure("IADELERINDENKAYNAKLANAN")
    out["portfolio_value"] = None
    if not _value_agrees(out["nav"], out["units"], out["price"]):       # a first block the reading ran into one line gives the same figure for both
        raise ValueError("the fund's value, units and unit price read from the picture do not agree")

    assets: dict[str, float] = {}
    a = next((i for i, sq in enumerate(squeezed) if "PORTFOYDEKIMENK" in sq), None)
    b = next((i for i, sq in enumerate(squeezed) if "ORTALAMATEDAVULORANI" in sq), None)
    if a is not None and b is not None:
        for ln in lines[a + 1:b]:
            mm = re.match(r"^-{1,3}\s*(.+?)\s+(-?[\d.,]+)%$", ln)
            if mm and (v := num(mm.group(2))):
                assets[mm.group(1).strip()] = v
    out["assets"] = assets

    # the share table: from "A.Pay" to "A.Grup Toplam <nominal> ... <value> g% t%"
    start = next((i for i, sq in enumerate(squeezed) if sq.startswith("A.PAY")), None)
    end = next((i for i, sq in enumerate(squeezed) if sq.startswith("A.GRUPTOPLAM")), None)
    held: dict[tuple[str, str], dict] = {}
    rows = 0
    if start is not None and end is not None and start < end:
        money, share = re.compile(r"-?[\d,]+\.\d{2}"), re.compile(r"-?\d{1,3}\.\d{2}")
        table = [numbers(re.sub(r"^A\.\s?PAY\s*", "", ln, flags=re.I)) for ln in lines[start:end]]
        table = [t for t in table if len(t) >= 4 and money.fullmatch(t[-1])]

        def shares_after_big(tokens: list[str]) -> int:
            """How many percentages close the line, counted on a line whose value is unmistakable (it has a thousands comma)."""
            n = 0
            while n < 3 and n < len(tokens) - 1 and share.fullmatch(tokens[-1 - n]):
                n += 1
            return n if "," in tokens[-1 - n] and money.fullmatch(tokens[-1 - n]) else -1

        counts = [n for n in map(shares_after_big, table) if n >= 0]
        closing = max(set(counts), key=counts.count) if counts else 2
        total = numbers(lines[end])
        stated_value = en_number(total[-1 - closing]) if len(total) > closing and money.fullmatch(total[-1 - closing]) else None
        stated_nominal = next((en_number(t) for t in total if re.fullmatch(r"-?[\d,]*\d\.\d{3}", t)), None)
        sum_value = sum_nominal = 0.0
        known, by_isin = hints.get("tickers"), hints.get("isins") or {}
        for tokens in table:
            if len(tokens) < closing + 3 or not money.fullmatch(tokens[-1 - closing]):
                continue
            value = en_number(tokens[-1 - closing])
            body = tokens[:-1 - closing]
            at = next((i for i, t in enumerate(body) if _ISIN.fullmatch(t)), None)
            isin = body[at] if at is not None else ""
            figures = body[at + 1:] if at is not None else body[1:]
            nominal = next((en_number(t) for t in figures if re.fullmatch(r"-?[\d,]*\d\.\d{3}", t)), None)
            if value is None or nominal is None:
                continue
            rows, sum_value, sum_nominal = rows + 1, sum_value + value, sum_nominal + nominal
            unit = en_number(figures[-1]) if re.fullmatch(r"\d[\d,]*\.\d{6}", figures[-1]) else None
            if unit is not None and abs(nominal * unit - value) > max(0.02, 1e-6 * abs(value)):
                raise ValueError(f"a share line does not agree with itself: {nominal:,.3f} x {unit} is not {value:,.2f}")
            words = [t.upper() for t in (body[:at] if at is not None else body[:1])]
            symbol = _picture_ticker(words, isin, known, by_isin)
            if not symbol:
                raise ValueError(f"a share line opens with {' '.join(words)[:16]!r}: no ticker in it")
            pcts = [en_number(t) for t in tokens[len(tokens) - closing:]] if closing else []
            pct = pcts[-1] if pcts and pcts[-1] is not None else (value / out["nav"] * 100.0 if out["nav"] else 0.0)
            _add(held, "tr", symbol, _issuer([w for w in (body[:at] if at is not None else []) if w.upper() != symbol]), isin, nominal, value,
                 pcts[-2] if len(pcts) >= 3 and pcts[-2] is not None else pct, pct)
        if stated_value is None or stated_nominal is None:
            raise ValueError("the total of the share table could not be read")
        _add_up(sum_nominal, stated_nominal, "share (nominal)", slack=0.001 * rows + 0.001)       # a rounding step a line, no more
        _add_up(sum_value, stated_value, "share", slack=0.01 * rows + 0.01)
    elif start is None and end is None and _whole_table(lines, squeezed, numbers, without="AD"):
        out["share_table"] = False
    # Foreign shares are listed in group D ("D.Yab.Ser.Piy.Araçları"), beside foreign bonds and funds and under no total of
    # their own, and this reading takes only group A apart. A report whose asset classes show foreign shares over the
    # period is read only where its table shows it has no group D at the period's end; else its foreign shares would be
    # silently left out (the reading of the pages stops after the first group's total, so most never show group D at all).
    foreign = [k for k, v in assets.items() if v and re.sub(r"[.]", "", _seen(k)).replace("1", "I") == "HISSESENEDIYABANCI"]      # "HisseSenedi.YABANCl"
    if foreign and not _whole_table(lines, squeezed, numbers, without="D"):
        raise ValueError(f"the report holds foreign shares ({foreign[0]} {assets[foreign[0]]}%), listed in its group D, which a reading from pictures does not take apart")
    out["holdings"], out["share_rows"] = _finish(held), rows
    return out


def _whole_table(lines: list[str], squeezed: list[str], numbers, without: str) -> bool:
    """Whether a table read from pictures shows all of itself and none of the groups named by their
    letters in ``without``: the totals of the groups it prints ("G.Grup Toplam <nominal> <repo>
    <value> g% p% t%") make up the portfolio's value ("Fon Portfoy Degeri <repo> <value>") to the
    kuruş, and none of them is one of those. A group whose heading or total the reading lost, or a
    reading that stopped before the end of the table, fails it.

    With ``without="AD"``: the table prints no share group, no "A.Pay" (the asset classes may still
    name "Hisse Senedi": exchange-traded fund units and certificates are counted there) and no group
    D, which holds the foreign instruments, foreign shares among them. With ``without="D"``: no
    foreign shares are left out of a reading that takes group A apart only."""
    money, share = re.compile(r"-?[\d,]+\.\d{2}"), re.compile(r"-?\d{1,3}\.\d{2}")
    groups = [(sq[0], numbers(ln)) for ln, sq in zip(lines, squeezed) if re.match(r"^[A-Z]\.GRUPTOPLAM", sq)]
    whole = next((numbers(ln) for ln, sq in zip(lines, squeezed) if re.match(r"^FONPORTFOYDEGERI-?\d", sq)), [])
    if not groups or not whole or not money.fullmatch(whole[-1]) or any(letter in without for letter, _ in groups):
        return False
    if not all(len(t) >= 6 and money.fullmatch(t[-4]) and all(share.fullmatch(x) for x in t[-3:]) for _, t in groups):
        return False
    return abs(sum(en_number(t[-4]) for _, t in groups) - en_number(whole[-1])) <= 0.01 * len(groups) + 0.01


def _mend(tokens: list[str]) -> list[str]:
    """A number the reading cut in two at its separator ("17,000. 000", "3,655 ,000.00") put back
    together. Only where the two pieces make a number: anything else is left for the sums to catch."""
    out: list[str] = []
    whole = re.compile(r"-?\d{1,3}(?:,\d{3})*\.\d{2,7}")
    for t in tokens:
        if out and (out[-1][-1:] in ".," or t[:1] in ".,") and re.fullmatch(r"[\d.,-]+", out[-1]) and re.fullmatch(r"[\d.,]+", t) and whole.fullmatch(out[-1] + t):
            out[-1] += t
        else:
            out.append(t)
    return out


def _picture_english(token: str) -> str:
    """An English-format amount whose separators the reading mixed up ("2.203,300.00", "324.000.000"),
    put right: this layout prints amounts with two decimals and lots with three, so the last separator
    is the decimal one and the ones before it group thousands. A token that already is a number is left."""
    m = None if _EN_NUM.match(token) else re.fullmatch(r"(-?)(\d{1,3}(?:[.,]\d{3})+)[.,](\d{2,3})", token)
    return f"{m.group(1)}{m.group(2).replace('.', ',')}.{m.group(3)}" if m else token


def _picture_ticker(words: list[str], isin: str, known: set[str] | None, by_isin: dict[str, str]) -> str | None:
    """The ticker of a share line read from a picture. The line should open with it, but the
    reading may run it into the issuer's name ("ENJSAENERJISA"), put a piece of the name before it,
    or miss it. Without a list of known tickers only a clean first word will do; with one, a known
    ticker among the words, then one a word opens with, then the ticker other reports show for the
    line's ISIN."""
    if known is None:
        return _stock(words[0]) if words else None
    listed = by_isin.get(isin) if by_isin.get(isin) in known else None
    exact = next((w for w in words if w in known), None)
    if exact and listed and exact != listed:            # a ticker misread into another one: the ISIN says otherwise
        return None
    if exact or listed:
        return exact or listed
    for w in words[:1]:
        for n in (6, 5, 4, 3):
            if len(w) > n and w[:n] in known:
                return w[:n]
    return None
