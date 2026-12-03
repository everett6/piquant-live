"""Synthetic checks for run_round76 (PREREG76); no market data is read."""
import numpy as np
import pandas as pd
import pytest

import lab
import run_round76 as R


def _row(name, lev, cagr, dd):
    return {"name": name, "lev": lev, "base": {"cagr_pct": cagr, "max_dd_pct": dd, "calmar": cagr / abs(dd)}}


def test_winner_is_top_calmar_among_eligible():
    rows = [_row("lev2", 2.0, 90, -20), _row("deep", 1.0, 80, -30), _row("a", 1.0, 20, -10), _row("b", 0.2, 30, -20)]
    assert R.select_winner(rows)["name"] == "a"  # Calmar 2.0 beats 1.5; 2x and -30% are not eligible
    assert R.select_winner([_row("deep", 1.0, 80, -30)]) is None


def test_plan_tops_up_only_after_a_calm_quarter():
    q = [0, 90, 180, 270, 360]
    flat = R.plan_year(np.zeros(360), q, fee=0.01)
    assert flat["deposited"] == 1000 and flat["end_value"] == pytest.approx(990.0)
    r = np.zeros(360)
    r[10] = -0.2  # Q1 falls 20%: no top-up after Q1; Q2 and Q3 calm: $500 after Q2, $1,000 after Q3
    crash = R.plan_year(r, q, fee=0.0)
    assert crash["deposited"] == 1000 and crash["end_value"] == pytest.approx(80 + 400 + 500)
    r[100] = -0.2  # Q2 also falls: $500 only after Q3
    assert R.plan_year(r, q, fee=0.0)["deposited"] == 500


def test_hold_pays_entry_and_rebalance_costs():
    idx = pd.date_range("2022-03-30", periods=4, freq="D", tz="UTC")  # 03-30, 03-31, 04-01 (new quarter), 04-02
    closes = pd.DataFrame({"A": [1.0, 1.0, 2.0, 2.0], "B": [1.0, 1.0, 1.0, 1.0]}, index=idx)
    r, trades = R.hold_returns(closes, "Q", 0.01)
    assert r.iloc[0] == pytest.approx(-0.01) and r.iloc[1] == 0.0
    gross = 0.99 * 1.5  # A doubles on the quarter's first day
    turn = abs(0.5 - 2 / 3) * 2
    assert r.iloc[2] == pytest.approx(gross * (1 - 0.01 * turn) / 0.99 - 1)
    assert len(trades) == 4 and r.iloc[3] == 0.0


def test_cut_drops_the_holdout():
    idx = pd.date_range("2025-06-29", periods=4, freq="D", tz="UTC")
    out = R.cut(pd.DataFrame({"c": range(4)}, index=idx))
    assert out.index.max() < lab.DISCOVERY_END and len(out) == 2


def test_feature_rules_and_plan_summary_run():
    x = pd.Series(np.arange(400.0), index=pd.date_range("2020-01-01", periods=400, freq="D", tz="UTC"))
    up, down = R.feature_positions(x, True), R.feature_positions(x, False)
    assert up[:179].sum() == 0 and up[179:].all() and not down.any()
    rng = np.random.default_rng(0)
    d = pd.Series(rng.normal(0.001, 0.02, 900), index=pd.date_range("2021-01-01", periods=900, freq="D", tz="UTC"))
    s = R.plan_summary(d, d, n_boot=50)
    assert s["rolling"]["years"] >= 5 and s["bootstrap"]["years"] == 50 and s["start_2022"] is not None
