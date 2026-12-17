"""The ``watch`` job: is everything the app shows current, and did every job do its work?

Once an hour this host looks at what it knows already and asks nobody outside:

  * the status file each job leaves when it ends (``scripts/server/finsent-job.sh``): last start,
    result, seconds, and the job's one-line summary;
  * the serving database, by a handful of index lookups (``host.target_state`` and a few more of
    the same kind): the newest day or time of each kind of data. Never a count or a scan of a
    market table.

For every data set a rule says which day it should hold by now, and the set is in one of three
states: ``ok`` (it holds that day), ``waiting`` (the day's job is due or running: a new day is
expected within its usual hours) or ``late`` (the hours have passed and the day is not there).
The rules count in sessions, not in calendar days: a weekend or a holiday is never "late".
Whether a day was a session is asked of the data first (``host.stored_sessions``, the delayed
quotes), the holiday list only where the data cannot say yet.

The result is ONE compact JSON object in ``app_settings.host_status``, which the app's system
page shows as "Veri tazeliği" (backend/src/Controllers/HostController.php) and the terminal table
prints (``host.status_text``). No data version is left: nothing a kept answer shows has changed.
The writer's heartbeat and new tables are the host's own upkeep (``host.housekeeping``), done by
``host.run_job`` just before this module is called.

``state`` values and job results are codes; names, notes and "when" are Turkish, as the page and
the owner's terminal show them.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import cloud, host, mysql_sink, world
from .config import Settings

log = logging.getLogger(__name__)

STATUS_KEY = "host_status"         # backend/src/Controllers/HostController.php reads it
OK, WAITING, LATE = "ok", "waiting", "late"
LABELS = {OK: "güncel", WAITING: "bekleniyor", LATE: "gecikmiş"}
CALENDAR_DAYS = 16                 # how far back the day lists reach: a long holiday and the days after it
MON_FRI = frozenset(range(0, 5))
TUE_SAT = frozenset(range(1, 6))
EVERY_DAY = frozenset(range(0, 7))
ISTANBUL = ZoneInfo("Europe/Istanbul")      # the host's clock, and the app's


# --------------------------------------------------------------------------- the rules (pure, tested)
@dataclass(frozen=True)
class Daily:
    """A data set that gains one day at a time. ``days``: which days have data (session = Borsa
    İstanbul sessions, nyse = New York's, weekday, every). The job that brings day d runs on the first of ``runs``
    (weekdays, Monday 0) that is ``lag`` days after d or later, at ``start``; by ``late`` the same
    day it should be done, second try included. ``slack``: days that may be missing before the set
    is called late (a holiday at a source whose calendar this host does not know)."""
    days: str
    start: time
    late: time
    lag: int = 0
    runs: frozenset = EVERY_DAY
    slack: int = 0


def due_at(day: date, rule: Daily) -> datetime:
    """When the job that brings ``day``'s data starts."""
    run = day + timedelta(days=rule.lag)
    while run.weekday() not in rule.runs:
        run += timedelta(days=1)
    return datetime.combine(run, rule.start)


def daily_state(newest: date | None, now: datetime, days: list[date], rule: Daily) -> tuple[str, date | None]:
    """(state, the newest day the set should hold by now). ``days``: the data days up to today, ascending.

    ok       the set holds the newest day that is due;
    waiting  the newest due day is missing and its job's hours are not over, or no more days are
             missing than the rule's slack allows;
    late     more is missing than that, or the set holds nothing at all."""
    due = [d for d in days if due_at(d, rule) <= now]
    expected = due[-1] if due else None
    if newest is None:
        return LATE, expected
    if expected is None or newest >= expected:
        return OK, expected
    missing = sum(1 for d in due if d > newest)
    in_hours = now < datetime.combine(due_at(expected, rule).date(), rule.late)
    return (WAITING if missing <= rule.slack + (1 if in_hours else 0) else LATE), expected


def since_state(last: datetime | None, floor: datetime | None) -> str:
    """A set that is refreshed many times a day: ok when its last refresh is not older than
    ``floor`` (the time of the last refresh its schedule asks for, with room for one missed run);
    no floor = nothing is asked of it at this hour."""
    if floor is None:
        return OK
    return OK if last is not None and last >= floor else LATE


def quotes_floor(market: str, now: datetime, sessions: list[date]) -> datetime | None:
    """The oldest "last fetched" that still counts as current for a market's delayed quotes.
    The jobs run every 15 minutes while the market trades; 45 minutes allow one missed run."""
    recent = now - timedelta(minutes=45)
    if market == "crypto":
        return recent
    if market == "instrument":                 # every 15 minutes on weekdays, hourly at the weekend
        return recent if now.weekday() < 5 and now.time() >= time(0, 45) else now - timedelta(minutes=100)
    if market == "us":                         # only while New York trades (the job leaves at once otherwise)
        aware = now.replace(tzinfo=ISTANBUL)
        return recent if host.us_open(aware) and host.us_open(aware - timedelta(minutes=45)) else None
    # Borsa İstanbul: 10:00-18:45 on session days; afterwards the closing price must have been taken
    today = now.date()
    if today in sessions and time(10, 45) <= now.time() <= time(19, 0):
        return recent
    done = [d for d in sessions if d < today or now.time() > time(19, 0)]
    return datetime.combine(done[-1], time(18, 20)) if done else None


def kap_floor(now: datetime) -> datetime:
    """KAP is looked at every 15 minutes from 07:00 to 23:45 and hourly in the night."""
    return now - timedelta(minutes=45 if now.time() >= time(7, 45) else 100)


def month_state(newest: str | None, today: date) -> tuple[str, str]:
    """Fund reports are monthly: those of a month are filed in the first days of the next one.
    (state, the month the set should hold): the month before this one once its first reports had
    five days to arrive; until then the month before that is enough, and the new one is awaited."""
    first = today.replace(day=1)
    prev = (first - timedelta(days=1)).replace(day=1)
    before = (prev - timedelta(days=1)).replace(day=1)
    want, earlier = f"{prev:%Y-%m}", f"{before:%Y-%m}"
    if newest and newest >= want:
        return OK, want
    if today.day <= 5 and newest and newest >= earlier:
        return WAITING, want
    return LATE, want


def age_state(last: datetime | None, now: datetime, every: timedelta, room: timedelta) -> str:
    """A set that is rebuilt every ``every`` (a weekly study): ok within that, waiting for ``room`` more, then late."""
    if last is None:
        return LATE
    age = now - last
    return OK if age <= every else WAITING if age <= every + room else LATE


def follow_state(basket: dict | None, followed: dict | None, now: datetime) -> tuple[str, str | None]:
    """Portfolios that follow the model basket: (state, the signal day they are at).
    ``basket``: ``host_follow.signal_of``; ``followed``: what the follow job last settled
    (``app_settings.basket_follow``). A basket is traded from the session after its signal day,
    by the 20:15 run of that evening."""
    at = str((followed or {}).get("signal") or "") or None
    if basket is None:
        return LATE, at
    if not basket["tradable"] or (at or "") >= basket["date"]:
        return OK, at
    return (WAITING if now.time() < time(21, 0) else LATE), at


def worst(states) -> str:
    states = list(states)
    return LATE if LATE in states else WAITING if WAITING in states else OK


# --------------------------------------------------------------------------- the data sets
# key -> (group, name, feeding job, when a new day is expected, the rule)
EVENING = Daily("session", time(19, 10), time(23, 0), runs=MON_FRI)
SETS: tuple[tuple[str, str, str, str, str, Daily | None], ...] = (
    ("bist", "Fiyatlar", "BIST günlük fiyatlar", "daily-bist", "iş günleri 18:50'den sonra", Daily("session", time(18, 50), time(21, 30), runs=MON_FRI)),
    ("live_bist", "Fiyatlar", "BIST anlık fiyat (15 dk gecikmeli)", "live-bist", "seans boyunca 15 dakikada bir", None),
    ("us", "Fiyatlar", "ABD günlük fiyatlar", "daily-world", "her gün 03:20'de, önceki günün verisi", Daily("nyse", time(3, 20), time(6, 0), lag=1)),
    ("live_us", "Fiyatlar", "ABD anlık fiyat", "live-us", "New York seansı boyunca 15 dakikada bir", None),
    ("crypto", "Fiyatlar", "Kripto günlük fiyatlar", "daily-world", "her gün 03:20'de, önceki günün verisi", Daily("every", time(3, 20), time(6, 0), lag=1)),
    ("live_crypto", "Fiyatlar", "Kripto anlık fiyat", "live-crypto", "15 dakikada bir", None),
    ("metals", "Fiyatlar", "Altın, gümüş ve döviz günlük", "daily-instrument", "salı-cumartesi 08:35'te, önceki günün verisi",
     Daily("weekday", time(8, 35), time(10, 30), lag=1, runs=TUE_SAT, slack=1)),
    ("live_instrument", "Fiyatlar", "Altın ve döviz anlık fiyat", "live-instrument", "hafta içi 15 dakikada bir, hafta sonu saatte bir", None),
    ("viop", "Fiyatlar", "VİOP vadeli ve opsiyon (gün sonu)", "viop", "iş günleri 20:25'ten sonra", Daily("session", time(20, 25), time(23, 0), runs=MON_FRI)),
    ("kap", "Haberler", "KAP bildirimleri ve Grok yorumu", "kap-now", "07:00-23:45 arası 15 dakikada bir, gece saatte bir", None),
    ("trending", "Haberler", "X'te en çok konuşulanlar", "evening", "iş günleri 12:45'te ve 19:10'dan sonra", EVENING),
    ("social", "Haberler", "X yorumları (ayrıntılı okuma)", "evening", "iş günleri 19:10'dan sonra", EVENING),
    ("brief", "Haberler", "Günün özeti", "evening", "iş günleri 19:10'dan sonra", EVENING),
    ("patterns", "Haberler", "Formasyonlar", "evening", "iş günleri 19:10'dan sonra", EVENING),
    ("takas", "Sahiplik", "Takas (saklama) verisi", "morning", "salı-cumartesi 08:45'te, önceki seansın verisi",
     Daily("session", time(8, 45), time(12, 0), lag=1, runs=TUE_SAT)),
    ("akd", "Sahiplik", "Aracı kurum dağılımı", "evening", "iş günleri 19:10'dan sonra", EVENING),
    ("forecasts", "Modeller", "Yön tahmini ve fiyat aralıkları", "research", "iş günleri 19:00'dan sonra", Daily("session", time(18, 58), time(21, 45), runs=MON_FRI)),
    ("basket", "Modeller", "Model sepeti ve sıralama", "research", "iş günleri 19:00'dan sonra", Daily("session", time(18, 58), time(21, 45), runs=MON_FRI)),
    ("gold", "Modeller", "Altın ve gümüş tahmini", "gold", "salı-cumartesi 08:40'ta, önceki günün verisi",
     Daily("weekday", time(8, 40), time(10, 30), lag=1, runs=TUE_SAT, slack=1)),
    ("follow", "Modeller", "Model sepetini izleyen portföyler", "follow", "sepet yenilenince, ilk seansın akşamı 20:15'te", None),
    ("weekly", "Modeller", "Haftalık yeniden eğitim ve çalışmalar", "research-weekly", "cumartesi 04:30'da", None),
    ("fund_returns", "Fonlar", "Fon getirileri (TEFAS)", "funds-returns", "iş günleri 11:20 ve 19:40'ta", Daily("weekday", time(11, 20), time(20, 30), runs=MON_FRI)),
    ("fund_reports", "Fonlar", "Fon portföy raporları (KAP)", "funds-reports", "her ayın ilk günlerinde, önceki ayın raporları", None),
    ("financials", "Şirketler", "Mali tablolar (bilanço)", "financials", "her akşam 22:20'de, yeni rapor açıklayanlar", None),
)


def _day(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _when(value) -> datetime | None:
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value)[:19])
    except ValueError:
        return None


def _text(value) -> str | None:
    """A day as YYYY-MM-DD, a time to the minute, a month as it is; None for nothing."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return f"{value:%Y-%m-%d %H:%M}"
    return str(value)[:16]


def data_sets(facts: dict, jobs: dict[str, dict], calendars: dict[str, list[date]], now: datetime, target: str) -> list[dict]:
    """Every data set with its state. Pure: ``facts`` is what ``read_facts`` found (key -> newest
    day or time, None where the table is empty or missing), ``jobs`` the status files by job,
    ``calendars`` the day lists by kind (session, weekday, every)."""
    out = []
    for key, group, name, job, when, rule in SETS:
        newest = facts.get(key)
        note = None
        if rule is not None:
            state, expected = daily_state(_day(newest), now, calendars[rule.days], rule)
            if state != OK and expected is not None:
                note = f"beklenen gün: {expected:%d.%m.%Y}"
        elif key.startswith("live_"):
            state = since_state(_when(newest), quotes_floor(key.removeprefix("live_"), now, calendars["session"]))
        elif key == "kap":
            # the newest disclosure is KAP's own timing; what must be regular is this host's look at the list
            run = jobs.get("kap-now") or {}
            looked = _when(run.get("start")) if run.get("result") == "ok" else None
            state = since_state(looked, kap_floor(now))
            note = f"son bakış: {looked:%H:%M}" if looked else "KAP listesine son bakış başarısız ya da hiç yapılmadı"
        elif key == "follow":
            if target != "cloud" and not facts.get("followed"):
                continue                       # at home the copy is not driven by this host
            state, newest = follow_state(facts.get("basket_signal"), facts.get("followed"), now)
        elif key == "weekly":
            # the study's own date, or the weekly job's last good run if that is newer: a run that
            # rightly skipped a study made by hand a few days before has done the week's work
            run = jobs.get("research-weekly") or {}
            looked = _when(run.get("start")) if run.get("result") == "ok" else None
            made = _when(newest)
            state = age_state(max((t for t in (made, looked) if t is not None), default=None), now, timedelta(days=7, hours=12), timedelta(days=1))
        elif key == "financials":
            # reports come in filing windows, so the newest period says little about this host: what must be
            # regular is the evening look (a run that asked nothing is a good run)
            run = jobs.get("financials") or {}
            looked = _when(run.get("start")) if run.get("result") == "ok" else None
            state = age_state(looked, now, timedelta(hours=26), timedelta(hours=24))
            note = f"son bakış: {looked:%d.%m %H:%M}" if looked else "son akşam bakışı başarısız ya da hiç yapılmadı"
        else:                                  # fund_reports
            state, want = month_state(str(newest)[:7] if newest else None, now.date())
            if state != OK:
                note = f"beklenen ay: {want}"
        row = {"key": key, "group": group, "name": name, "newest": _text(newest), "state": state, "when": when, "job": job}
        if newest is None and key != "follow":
            row["note"] = "veri yok"
        elif note:
            row["note"] = note
        out.append(row)
    return out


def job_rows(runs: list[dict]) -> list[dict]:
    """The status files as the page shows them: last start, result, seconds and a short Turkish note."""
    out = []
    for r in runs:
        row = {"job": str(r.get("job"))}
        if "start" in r:
            row |= {"start": str(r["start"])[:16], "result": str(r.get("result") or ""), "seconds": int(r.get("seconds") or 0)}
            note = host._note(r.get("summary"))
            if note:
                row["note"] = note[:120]
        out.append(row)
    return out


# --------------------------------------------------------------------------- reading
def calendars(settings: Settings, now: datetime, conn=None, back: int = CALENDAR_DAYS) -> dict[str, list[date]]:
    """The day lists the rules count in, each ascending and ending today at the latest."""
    today = now.date()
    every = [today - timedelta(days=n) for n in range(back, -1, -1)]
    weekdays = [d for d in every if d.weekday() < 5]
    stored = host.stored_sessions(settings, every[0])
    live = host.live_state(conn) if conn is not None else (None, None)
    sessions = []
    for d in weekdays:
        known = host.session_past(d, stored)
        if known is None and d == today:
            known = host.session_today(*live, now)
        if known is None:
            known = host.calendar_day(d)
        if known:
            sessions.append(d)
    # New York's sessions by the exchange's calendar: with them a missed US day is late the next
    # morning (the weekday list needed a day of slack for New York's holidays, and so hid one)
    return {"every": every, "weekday": weekdays, "session": sessions, "nyse": [d for d in weekdays if world.us_session(d)]}


def read_facts(conn) -> dict:
    """The newest day or time of every data set: ``host.target_state`` and a few more lookups of
    the same kind (a primary-key range, a small table, one row of app_settings)."""
    from . import host_follow, live

    def one(sql: str, args: tuple = ()):
        try:
            with conn.cursor() as cur:
                cur.execute(sql, args)
                row = cur.fetchone()
            conn.commit()
            return row[0] if row else None
        except Exception as exc:  # noqa: BLE001 - a table that is not there yet
            mysql_sink.quiet_rollback(conn)
            log.info("watch: %s: %s", sql[:60], str(exc)[:100])
            return None

    state = host.target_state(conn)
    facts = {k: state.get(k) for k in ("bist", "us", "crypto", "patterns", "takas", "akd", "social", "brief")}
    facts["kap"] = state.get("disclosures")
    facts["data_version"] = state.get("data_version")
    # one symbol stands for its kind: the tables are keyed (symbol, day), so this is a short range read
    facts["metals"] = one("SELECT MAX(trade_date) FROM market_daily WHERE symbol = %s", ("XAUUSD",))
    facts["forecasts"] = one("SELECT MAX(as_of) FROM forecasts WHERE symbol = %s", ("THYAO",))
    facts["gold"] = one("SELECT MAX(as_of) FROM forecasts WHERE symbol = %s", ("XAUUSD",))
    facts["trending"] = one("SELECT MAX(as_of) FROM social_trending")
    for market in live.MARKETS:
        facts[f"live_{market}"] = one(f"SELECT MAX(fetched_at) FROM `{live.TABLE}` WHERE market = %s", (market,))
    facts["fund_returns"] = one("SELECT MAX(returns_as_of) FROM funds")          # a table of a few thousand funds
    facts["fund_reports"] = one("SELECT MAX(period) FROM funds")
    facts["financials"] = one("SELECT MAX(period) FROM financial_summary")      # one row per company
    facts["viop"] = one("SELECT MAX(trade_date) FROM viop_assets")               # the date index
    facts["weekly"] = one("SELECT updated_at FROM research_results WHERE rkey = %s", ("kap_topics",))
    payload = None
    try:
        payload = json.loads(one("SELECT payload FROM research_results WHERE rkey = %s", ("model_basket",)) or "null")
    except ValueError:
        pass
    facts["basket"] = (payload or {}).get("as_of") if isinstance(payload, dict) else None
    facts["basket_signal"] = host_follow.signal_of(payload)
    try:
        followed = json.loads(cloud.setting(conn, host_follow.STATE_KEY) or "null")
    except ValueError:
        followed = None
    facts["followed"] = followed if isinstance(followed, dict) else None
    facts["writer"] = cloud.read_writer(cloud.setting(conn, cloud.WRITER_KEY))
    return facts


def read_jobs(status_dir: Path) -> list[dict]:
    """The status file of every job, in the order of ``host.JOBS``; a job that never ran is its name alone."""
    runs = []
    for job in host.JOBS:
        try:
            run = json.loads((status_dir / f"{job}.json").read_text(encoding="utf-8"))
            runs.append(run if isinstance(run, dict) and run.get("job") == job else {"job": job})
        except (OSError, ValueError):
            runs.append({"job": job})
    return runs


def look(settings: Settings, now: datetime, conn, status_dir: Path | None = None) -> dict:
    """The whole picture as one object (what ``app_settings.host_status`` holds)."""
    status_dir = status_dir or Path(os.environ.get("FINSENT_STATUS_DIR") or Path.home() / "finsent-data" / "status")
    target = os.environ.get("FINSENT_TARGET") or ("cloud" if settings.mysql_tls else "local")
    runs = read_jobs(status_dir)
    facts = read_facts(conn)
    sets = data_sets(facts, {r["job"]: r for r in runs}, calendars(settings, now, conn), now, target)
    writer = facts.get("writer") or {}

    def local(stamp) -> str | None:            # the writer mark is kept in UTC; the page shows the app's clock
        at = _when(stamp)
        return f"{at.replace(tzinfo=timezone.utc).astimezone(ISTANBUL):%Y-%m-%d %H:%M}" if at else None

    return {"at": f"{now:%Y-%m-%d %H:%M:%S}", "target": target, "host": writer.get("host") or cloud.machine_name(),
            "writer": {"host": writer.get("host"), "since": local(writer.get("since")), "seen": local(writer.get("seen"))} if writer else None,
            "state": worst(s["state"] for s in sets), "data_version": facts.get("data_version"),
            "sets": sets, "jobs": job_rows(runs)}


def run(settings: Settings, now: datetime) -> dict:
    with mysql_sink.connect(settings) as conn:
        status = look(settings, now, conn)
        cloud.set_setting(conn, STATUS_KEY, json.dumps(status, ensure_ascii=False, separators=(",", ":"), default=str))
    late = [s["key"] for s in status["sets"] if s["state"] == LATE]
    out = {"ok": True, "sets": len(status["sets"]), "current": sum(s["state"] == OK for s in status["sets"]),
           "waiting": sum(s["state"] == WAITING for s in status["sets"]), "late": len(late)}
    if late:
        out["late_sets"] = ", ".join(late)[:160]
    return out
