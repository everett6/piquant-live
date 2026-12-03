import inspect
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import run_round69 as R69
from strategies69 import sleeve
from strategies79 import in_out, tom_weights, window_day

DAYS = pd.date_range("2024-01-28", "2024-03-05", freq="D", tz="UTC")


def on(*dates):
    return set(pd.to_datetime(list(dates), utc=True))


def test_window_days_hand_checked_with_leap_day_and_new_year():
    got = set(DAYS[window_day(DAYS)])
    assert got == on("2024-01-31", "2024-02-01", "2024-02-02", "2024-02-03", "2024-02-29",
                     "2024-03-01", "2024-03-02", "2024-03-03")
    ny = pd.date_range("2023-12-29", "2024-01-05", freq="D", tz="UTC")
    assert set(ny[window_day(ny)]) == on("2023-12-31", "2024-01-01", "2024-01-02", "2024-01-03")


def test_weight_is_set_the_day_before_each_window_day():
    w = tom_weights(DAYS)
    assert set(w.index[w == 0.5]) == on("2024-01-30", "2024-01-31", "2024-02-01", "2024-02-02", "2024-02-28",
                                        "2024-02-29", "2024-03-01", "2024-03-02")
    assert set(w.unique()) == {0.0, 0.5}


def test_sleeve_earns_exactly_the_window_moves():
    up = np.where(window_day(DAYS), 0.01, 0.0)
    up[0] = 0.0
    px = pd.Series(100 * np.cumprod(1 + up), index=DAYS)
    close = {"BTC": px, "ETH": px * 20}
    w = {c: tom_weights(DAYS) for c in close}
    r = sleeve(close, w, 0.0, 0.0)
    assert np.allclose(r.to_numpy(), np.where(window_day(DAYS), 0.01, 0.0))
    # 7 bps per unit of turnover: 0.5 in and 0.5 out per coin and window, both coins
    cost = (r - sleeve(close, w, 7.0, 0.0)).sum()
    assert cost == pytest.approx(2 * 2 * 2 * 0.5 * 7e-4)


def test_in_out_description_skips_gaps():
    rng = np.random.default_rng(3)
    days = pd.date_range("2019-01-01", "2023-12-31", freq="D", tz="UTC")
    r = np.where(window_day(days), 0.01, 0.0) + rng.normal(0, 0.001, len(days))
    px = pd.Series(100 * np.cumprod(1 + r), index=days)
    d = in_out(px)
    assert d["window_bps"] == pytest.approx(100, abs=3) and abs(d["other_bps"]) < 3 and d["welch_t"] > 20
    assert d["n_window"] + d["n_other"] == len(days) - 1
    gap = in_out(px.drop(pd.Timestamp("2020-06-10", tz="UTC")))
    assert gap["n_window"] + gap["n_other"] == len(days) - 3  # the missing day and the move across it


def test_judge_runs_with_prereg79_settings_and_keeps_old_defaults():
    sig = inspect.signature(R69.judge_sleeve).parameters
    assert sig["share_min"].default == 0.983 and sig["n_dsr"].default == R69.N_DSR == 1006
    days = pd.date_range("2020-01-01", periods=700, freq="D", tz="UTC")
    rng = np.random.default_rng(0)

    def px():
        return pd.DataFrame({"c": 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.03, len(days))))}, index=days)

    q = pd.Series(rng.normal(0.001, 0.02, len(days)), index=days)
    ctx = {"btc": px(), "eth": px(), "rate": pd.Series(4.0, index=days), "dual_1x": {"BTC": None, "ETH": None},
           "c1_base": None, "reg": None, "S36": SimpleNamespace(simulate_qd_carry_portfolio=lambda *a, **k: (q, 0, 0)),
           "extended_metrics": lambda r, reg: {"geo_monthly_pct": 0.0, "max_dd_pct": -10.0, "worst_month_pct": -5.0,
                                               "sharpe": float(r.mean() / r.std() * np.sqrt(365))}}
    out = R69.judge_sleeve(ctx, {c: tom_weights(days) for c in ("BTC", "ETH")}, 79, share_min=0.95, n_dsr=1101)
    assert out["n_dsr"] == 1101
    assert {"7_bootstrap_95", "10_placebo_95", "PASS"} <= set(out["checks"])
    assert out["turnover_per_year"] == pytest.approx(2 * 12, rel=0.1)
