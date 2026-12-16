"""Point-in-time rules of the ownership / KAP block: the 18:00 cut-off, the next-morning custody
file, the staleness limit, and windows that only look back."""
from datetime import date

import numpy as np
import pandas as pd

from finsent.factors import ownership as ow

# weekdays from Mon 2024-01-01 (weekends are not sessions; holidays do not matter here)
SESSIONS = pd.bdate_range("2024-01-01", periods=400)
SYMS = pd.Index(["AAA", "BBB"])


def _kap(rows):
    df = pd.DataFrame(rows, columns=["symbol", "published_at", "subject", "text", "llm_score"])
    df["published_at"] = pd.to_datetime(df["published_at"])
    return df


def _row(day):
    return SESSIONS.get_loc(pd.Timestamp(day))


def test_eighteen_hundred_rule():
    pub = pd.Series(pd.to_datetime([
        "2024-03-05 17:59:59",     # before the cut-off on a session day: that day
        "2024-03-05 18:00:00",     # at the cut-off: next session
        "2024-03-05 23:10:00",     # evening: next session
        "2024-03-08 19:00:00",     # Friday evening: Monday
        "2024-03-09 11:00:00",     # Saturday morning: Monday
        "2024-03-03 09:00:00",     # Sunday: Monday
    ]))
    got = SESSIONS[ow.kap_sessions(pub, SESSIONS)]
    want = pd.to_datetime(["2024-03-05", "2024-03-06", "2024-03-06", "2024-03-11", "2024-03-11", "2024-03-04"])
    assert list(got) == list(want)


def test_custody_file_counts_from_the_next_session_and_goes_stale():
    rows = pd.DataFrame({"symbol": ["AAA", "AAA"], "trade_date": [date(2024, 3, 8), date(2024, 3, 29)],
                         "fund_pct": [10.0, 12.0], "foreign_pct": [5.0, 6.0], "top5_pct": [60.0, 61.0],
                         "hhi": [0.1, 0.2], "foreign_q3": [1.0, np.nan]})
    f = ow.custody_frames(rows, SESSIONS, SYMS, max_age=45)
    fund = f["fund_pct"]["AAA"]
    assert np.isnan(fund.loc["2024-03-08"])                  # the Friday file is not known at Friday's close
    assert fund.loc["2024-03-11"] == 10.0                    # Monday: known
    assert fund.loc["2024-03-29"] == 10.0                    # the newer file is still not public that day
    assert fund.loc["2024-04-01"] == 12.0
    assert fund.loc["2024-05-13"] == 12.0                    # 45 days after 03-29
    assert np.isnan(fund.loc["2024-05-14"])                  # 46 days: stale
    # a blank change in the newer file blanks it, it does not show the older file's value
    assert f["foreign_chg_3m"]["AAA"].loc["2024-03-28"] == 1.0
    assert np.isnan(f["foreign_chg_3m"]["AAA"].loc["2024-04-01"])
    assert f["fund_pct"]["BBB"].isna().all()
    assert (f["hhi"].dtypes == np.float32).all()


def test_counts_look_backward_only_and_follow_the_cutoff():
    kap = _kap([
        ("AAA", "2024-04-10 10:00", "Yeni İş İlişkisi", "", -0.5),       # counts on 04-10
        ("AAA", "2024-04-10 18:30", "Özel Durum Açıklaması (Genel)", "Rekabet Kurumu soruşturması", 0.2),  # on 04-11
        ("BBB", "2024-04-10 12:00", "Sermaye Artırımı - Azaltımı İşlemlerine İlişkin Bildirim",
         "BEDELSİZ sermaye artırımı SPK başvurusu", np.nan),
        ("ZZZ", "2024-04-10 12:00", "Yeni İş İlişkisi", "", np.nan),     # not in the frame: ignored
    ])
    f = ow.kap_frames(kap, SESSIONS, SYMS, start=date(2024, 1, 1))
    t = _row("2024-04-10")
    a = {k: f[k]["AAA"].to_numpy() for k in f}
    # nothing before the event leaks back
    assert a["n_disclosures_20"][t - 1] == 0 and a["contract_20"][t - 1] == 0 and a["neg_news_llm_20"][t - 1] == 0
    assert a["n_disclosures_20"][t] == 1 and a["contract_20"][t] == 1 and a["neg_news_llm_20"][t] == 1
    assert a["lawsuit_60"][t] == 0 and a["lawsuit_60"][t + 1] == 1 and a["oda_20"][t + 1] == 1
    assert a["n_disclosures_20"][t + 1] == 2
    # the 20-session window drops the first notice exactly 20 sessions later
    assert a["contract_20"][t + 19] == 1 and a["contract_20"][t + 20] == 0
    assert a["lawsuit_60"][t + 60] == 1 and a["lawsuit_60"][t + 61] == 0
    b = {k: f[k]["BBB"].to_numpy() for k in f}
    assert b["bonus_announced_60"][t - 1] == 0 and b["bonus_announced_60"][t] == 1 and b["rights_60"][t] == 0
    assert b["days_since_bonus"][t] == 0 and b["days_since_bonus"][t + 7] == 7


def test_before_the_store_begins_is_unknown_not_zero():
    kap = _kap([("AAA", "2024-04-10 10:00", "Kar Payı Dağıtım İşlemlerine İlişkin Bildirim", "", np.nan)])
    start = date(2024, 3, 18)
    f = ow.kap_frames(kap, SESSIONS, SYMS, start=start)
    s0 = _row("2024-03-18") + 1        # the store's first day itself is incomplete (its weekend intake is missing)
    n20 = f["n_disclosures_20"]["AAA"].to_numpy()
    assert np.isnan(n20[:s0 + 19]).all() and n20[s0 + 19] == 1          # window fully inside the store (event on row 27)
    d60 = f["dividend_60"]["AAA"].to_numpy()
    assert np.isnan(d60[s0 + 58]) and d60[s0 + 59] == 1
    since = f["days_since_bonus"]["BBB"].to_numpy()                     # no bonus issue ever
    assert np.isnan(since[s0 + ow.BONUS_CAP - 1]) and since[s0 + ow.BONUS_CAP] == ow.BONUS_CAP
    assert np.isnan(f["days_since_bonus"]["AAA"].to_numpy()[:s0]).all()


def test_store_first_day_is_unknown_because_its_intake_began_before_the_store():
    """Regression: the store starts on a Monday morning, so Friday-evening and weekend notices that
    belong to Monday's close are not in it. Monday's count must be NaN, not a short count."""
    kap = _kap([("AAA", "2024-03-18 10:00", "Yeni İş İlişkisi", "", np.nan)])
    f = ow.kap_frames(kap, SESSIONS, SYMS, start=date(2024, 3, 18))
    n20 = f["n_disclosures_20"]["AAA"]
    assert n20.loc[:"2024-04-12"].isna().all()                         # windows touching 03-18 are unknown
    assert n20.loc["2024-04-15"] == 0                                   # 20 sessions 03-19 .. 04-15, all inside the store
    assert np.isnan(f["days_since_bonus"]["AAA"].loc["2024-03-18"])


def test_tags_from_subject_and_words():
    subj = pd.Series(["Özel Durum Açıklaması (Genel)", "Özel Durum Açıklaması (Genel)", "Payların Geri Alınmasına İlişkin Bildirim",
                      "Sermaye Artırımı - Azaltımı İşlemlerine İlişkin Bildirim", "Esas Sözleşme Tadili",
                      "Özel Durum Açıklaması (Genel)"])
    text = pd.Series(["Kâr payı dağıtım önerisi", "XYZ A.Ş. paylarının satın alınması", "", "Tahsisli sermaye artırımı",
                      "sözleşme imza dava", "İç kaynaklardan sermaye artırımı"])
    t = ow.kap_tags(subj, text)
    assert t["dividend"].tolist() == [True, False, False, False, False, False]
    assert t["merger"].tolist() == [False, True, False, False, False, False]
    assert t["buyback"].tolist() == [False, False, True, False, False, False]
    assert t["rights"].tolist() == [False, False, False, True, False, False]
    assert t["bonus"].tolist() == [False, False, False, False, False, True]
    assert not t.loc[4, ["contract", "lawsuit"]].any()                  # words count only in special-situation notices


def test_use_of_proceeds_report_is_not_a_rights_issue():
    """Regression: the periodic "Sermaye Artırımından Elde Edilecek - Edilen Fonun Kullanımına İlişkin
    Rapor" repeats "bedelli" long after the issue; it must not raise the rights or bonus flags,
    while both capital-increase subjects still do."""
    subj = pd.Series(["Sermaye Artırımından Elde Edilecek - Edilen Fonun Kullanımına İlişkin Rapor",
                      "Sermaye Artırımı veya Azaltımı Bildirimi",
                      "Sermaye Artırımı - Azaltımı İşlemlerine İlişkin Bildirim"])
    text = pd.Series(["Bedelli sermaye artırımından elde edilen fonun kullanımı", "Bedelli sermaye artırımı",
                      "Bedelsiz sermaye artırımı"])
    t = ow.kap_tags(subj, text)
    assert t["rights"].tolist() == [False, True, False]
    assert t["bonus"].tolist() == [False, False, True]


def test_names_match_outputs():
    kap = _kap([("AAA", "2024-04-10 10:00", "Yeni İş İlişkisi", "", np.nan)])
    f = ow.kap_frames(kap, SESSIONS, SYMS, start=date(2024, 3, 4))
    c = ow.custody_frames(pd.DataFrame(columns=["symbol", "trade_date", "fund_pct", "foreign_pct", "top5_pct", "hhi",
                                                "foreign_q3"]), SESSIONS, SYMS)
    assert set(f) | set(c) == set(ow.NAMES)
    for v in {**f, **c}.values():
        assert v.index.equals(SESSIONS) and v.columns.equals(SYMS)
