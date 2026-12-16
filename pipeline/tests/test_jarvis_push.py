"""The Jarvis snapshot's forecast parts: v3 rows (relative ranking) and older v2 rows both read, by days, never by index."""
from finsent.jarvis_push import _compact_forecast, forecast_ranking


def v3(rank5, rank20, show5=True, show20=True):
    def hz(days, rank, show):
        return {"days": days, "rank_pct": rank, "n_ranked": 600, "decile": max(1, min(10, int(rank * 10 + 0.9999))),
                "p_beat": 0.4 + rank * 0.2, "bucket": {"beat": 0.55, "excess": 0.0123}, "base_beat": 0.47,
                "ic": 0.08, "ic_t": 3.2, "ic_years": 2024, "reliability": "güçlü" if show else "zayıf", "show": show,
                "top_decile_beat": 0.6, "bottom_decile_beat": 0.38}
    return {"version": "v3", "as_of": "2026-12-15", "horizons": [hz(5, rank5, show5), hz(20, rank20, show20)],
            "drivers": {"up": [{"key": "ret_20", "label": "son 1 ayın getirisi", "pct": 0.9}],
                        "down": [{"key": "vol_20", "label": "1 aylık oynaklık", "pct": 0.8}]},
            "explanation": "Model bugün hisseyi ...", "model": {"name": "v3"}, "disclaimer": "x"}


def v2(p_beat5):
    return {"version": "v2", "as_of": "2026-12-10", "explanation": "e",
            "horizons": [{"days": d, "p_up": 0.41, "p_beat": p_beat5 if d == 5 else 0.5, "rank_pct": p_beat5 if d == 5 else 0.5,
                          "model_auc": 0.53} for d in (1, 5, 20)]}


def test_compact_v3_reads_ranks_and_hides_numbers_without_a_signal():
    c = _compact_forecast(v3(0.93, 0.2, show20=False))
    assert c["version"] == "v3" and c["drivers"] == {"up": ["son 1 ayın getirisi"], "down": ["1 aylık oynaklık"]}
    h5, h20 = c["horizons"]
    assert (h5["days"], h5["rank_pct"], h5["decile"], h5["show"], h5["decile_beat_rate"], h5["base_beat_rate"]) == (5, 0.93, 10, True, 0.55, 0.47)
    assert h5["p_beat_bist100"] == round(0.4 + 0.93 * 0.2, 3)
    assert h20 == {"days": 20, "show": False, "reliability": "zayıf", "rank_ic": 0.08}
    assert "p_up" not in str(c) and "Yön tahmini değil" in c["note"]


def test_compact_v2_unchanged():
    c = _compact_forecast(v2(0.6))
    assert [h["days"] for h in c["horizons"]] == [1, 5, 20]
    assert c["horizons"][1] == {"days": 5, "p_up": 0.41, "p_beat_bist100": 0.6, "rank_pct": 0.6, "model_auc": 0.53}


def stock(fc, vol=50):
    return {"volume_mn_try": vol, "forecast": _compact_forecast(fc)}


def test_ranking_picks_the_5_day_horizon_by_days_in_v3():
    stocks = {"A": stock(v3(0.2, 0.99)), "B": stock(v3(0.9, 0.1)), "C": stock(v3(0.5, 0.5)), "D": stock(v3(0.95, 0.5), vol=5),
              "E": stock(v3(0.99, 0.5, show5=False))}
    r = forecast_ranking(stocks, 5, top=2, bottom=1)
    assert [x["symbol"] for x in r["top"]] == ["B", "C"]          # D is illiquid, E has no reliable 5-day signal
    assert r["bottom"] == [{"symbol": "A", "rank_pct_5d": 0.2, "p_beat_bist100_5d": round(0.4 + 0.2 * 0.2, 3)}]
    assert [x["symbol"] for x in forecast_ranking(stocks, 20, top=1)["top"]] == ["A"]


def test_ranking_reads_v2_and_leaves_it_out_once_v3_is_there():
    old = {"A": stock(v2(0.7)), "B": stock(v2(0.4))}
    assert [x["symbol"] for x in forecast_ranking(old, 5)["top"]] == ["A", "B"]
    mixed = old | {"C": stock(v3(0.1, 0.1))}
    assert [x["symbol"] for x in forecast_ranking(mixed, 5)["top"]] == ["C"]
    assert forecast_ranking({}, 5) == {"top": [], "bottom": [], "note": forecast_ranking({}, 5)["note"]}
