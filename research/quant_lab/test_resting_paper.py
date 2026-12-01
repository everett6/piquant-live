import json

import numpy as np
import pandas as pd
import pytest

import resting_paper as R


def daily(end, seed):
    idx = pd.date_range("2024-01-01", end, freq="D", tz="UTC")
    c = 100 * np.exp(np.cumsum(0.002 + 0.03 * np.random.default_rng(seed).standard_normal(len(idx))))
    return pd.DataFrame({"o": c, "h": c, "l": c, "c": c, "v": 1.0}, index=idx)


def book(end="2026-12-12"):
    return {"BTC": daily(end, 1), "ETH": daily(end, 2)}


def flat_hour(coin, day, n=63, wick=True):
    idx = pd.date_range(day, periods=n, freq="min", tz="UTC")
    x = pd.DataFrame({"l": 100.0, "h": 100.0, "o": 100.0, "c": 100.0, "v": 1.0}, index=idx)
    if wick:
        x.iloc[5, x.columns.get_loc("l")] = 99.0
        x.iloc[5, x.columns.get_loc("h")] = 101.0
    return x


NOW = pd.Timestamp("2026-12-12 00:40", tz="UTC")


def test_every_trade_from_start_is_logged_once_and_matches_target_changes():
    d = book()
    rows = R.new_rows(d, set(), NOW, fetch=flat_hour)
    t = R.targets(d)
    diff = t.diff()
    want = {(str(day.date()), c) for day in pd.date_range(R.START, pd.Timestamp("2026-12-10", tz="UTC")) for c in R.COINS
            if abs(diff.at[day, c]) > 1e-12}
    assert {(r["day"], r["coin"]) for r in rows} == want and len(rows) == len(want) > 0
    assert all(r["filled"] and r["gross_bps"] == pytest.approx(-1.0) for r in rows)
    assert R.new_rows(d, want, NOW, fetch=flat_hour) == []


def test_future_daily_bars_do_not_change_past_rows():
    a = R.new_rows(book(), set(), NOW, fetch=flat_hour)
    d = {c: pd.concat([x[x.index <= "2026-12-11"], x[x.index > "2026-12-11"] * 3]) for c, x in book("2026-12-20").items()}
    assert R.new_rows(d, set(), NOW, fetch=flat_hour) == a


def test_hour_not_over_is_not_logged():
    asked = []  # decided on 12-10 rests 12-11 00:01-01:01, so 12-11 00:40 is too early for that hour
    R.new_rows(book(), set(), pd.Timestamp("2026-12-11 00:40", tz="UTC"), fetch=lambda c, d: asked.append(d) or flat_hour(c, d))
    assert asked and max(asked) == pd.Timestamp("2026-12-10", tz="UTC")


def test_thin_hour_is_retried_later_not_logged():
    thin = lambda c, day: flat_hour(c, day, n=10)
    assert R.new_rows(book(), set(), NOW, fetch=thin) == []


@pytest.mark.parametrize("coin", R.COINS)
def test_missing_daily_bar_stops_the_run(coin):
    d = book()
    d[coin] = d[coin].drop(pd.Timestamp("2026-12-05", tz="UTC"))
    with pytest.raises(SystemExit):
        R.new_rows(d, set(), NOW, fetch=flat_hour)


def test_kind():
    assert (R.kind(0.0, 0.2), R.kind(0.5, 0.0), R.kind(0.5, 0.6)) == ("entry", "exit", "resize")


def test_summary_weights_by_size_and_charges_the_right_fee():
    rows = [{"trade": 1.0, "filled": True, "gross_bps": -1.0}, {"trade": -3.0, "filled": False, "gross_bps": 11.0}]
    s = R.summary(rows)
    assert s["filled_share"] == pytest.approx(0.25) and s["gross_cost_bps"] == pytest.approx(8.0)
    assert s["saving_bps A 40/80"] == pytest.approx((1.0 * (81 + 1 - 40) + 3.0 * (81 - 11 - 80)) / 4)
    assert R.summary([]) == {"trades": 0}


def test_ledger_roundtrip_and_damaged_file_stops(tmp_path):
    p = str(tmp_path / "x" / "l.jsonl")
    R.save_rows(p, [{"day": "2026-12-01", "coin": "BTC"}])
    assert R.load_rows(p) == [{"day": "2026-12-01", "coin": "BTC"}]
    with open(p, "a") as fh:
        fh.write('{"day": ')
    with pytest.raises(json.JSONDecodeError):
        R.load_rows(p)


def test_nothing_before_start_is_ever_logged():
    assert all(r["day"] >= str(R.START.date()) for r in R.new_rows(book(), set(), NOW, fetch=flat_hour))
