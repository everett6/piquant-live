import numpy as np
import pandas as pd
import pytest

import run_round81 as R
from strategies81 import trades


def day_bars(day, first_move, last_move, drop_first=0):
    """1-minute bars for one UTC day, flat at 100 except a move inside each half-hour window."""
    idx = pd.date_range(f"{day} 00:00", periods=1440, freq="min", tz="UTC")
    c = np.full(1440, 100.0)
    c[15:30] = 100 * (1 + first_move)
    c[30:1410] = 100 * (1 + first_move)
    c[1425:] = c[1409] * (1 + last_move)
    o = np.r_[100.0, c[:-1]]
    df = pd.DataFrame({"o": o, "h": np.maximum(o, c), "l": np.minimum(o, c), "c": c, "v": 1.0}, index=idx)
    return df.drop(idx[:drop_first]) if drop_first else df


def test_sign_of_first_half_hour_sets_side_and_costs_match_prereg10():
    df = pd.concat([day_bars("2020-01-01", 0.01, 0.002), day_bars("2020-01-02", -0.01, 0.002),
                    day_bars("2020-01-03", 0.0, 0.002)])
    t = trades(df)
    assert list(t.index.strftime("%Y-%m-%d")) == ["2020-01-01", "2020-01-02"]  # r1 = 0 -> no trade
    assert list(t["side"]) == [1, -1]
    e, x = 101 * 1.0001, 101 * 1.002 * 0.9999
    assert t["gross"].iloc[0] == pytest.approx((x - e) / e)
    assert t["net"].iloc[0] == pytest.approx(t["gross"].iloc[0] - (12 + 0.1 * 0.5) * 1e-4)
    assert t["r_last"].iloc[0] == pytest.approx(0.002)
    assert (t["exit_ns"] - t["entry_ns"]).iloc[0] == 30 * 60 * 10**9


def test_thin_first_window_is_skipped():
    t = trades(day_bars("2020-01-01", 0.01, 0.002, drop_first=7))  # 23 bars left in 00:00-00:29
    assert t.empty


def test_last_window_does_not_change_the_side():
    a = trades(day_bars("2020-01-01", 0.01, 0.05))
    b = trades(day_bars("2020-01-01", 0.01, -0.05))
    assert a["side"].iloc[0] == b["side"].iloc[0] == 1


def test_judge_periods_and_rules():
    days = pd.date_range("2016-01-01", "2025-06-30", freq="D", tz="UTC")
    tr = pd.DataFrame({"net": 0.001, "gross": 0.0024, "side": 1}, index=days)
    out = R.judge(tr)
    assert {k: v["trades"] for k, v in out["periods"].items()} == {"D": 731, "C": 1096, "B": 715, "E": 927}
    assert out["checks"]["PASS"]
    assert out["pooled"]["geo_monthly_pct_1x"] == pytest.approx(((1.001 ** 3469) ** (1 / 114) - 1) * 100)
    tr.loc["2019-03-01":"2019-03-31", "net"] = -0.5
    assert not R.judge(tr)["checks"]["1_each_period_positive"]
