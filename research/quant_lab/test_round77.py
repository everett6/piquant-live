"""Synthetic checks for run_round77 (PREREG77); no market data is read."""
import numpy as np
import pandas as pd
import pytest

import run_round76 as R76
import run_round77 as R


def test_plan_charges_the_given_deposit_fee():
    flat = pd.Series(0.0, index=pd.date_range("2022-01-01", periods=800, freq="D", tz="UTC"))
    s = R76.plan_summary(flat, flat, n_boot=5, fee=0.0004)
    assert s["rolling"]["end_value_median"] == pytest.approx(1000 * (1 - 0.0004))
    assert R76.plan_summary(flat, flat, n_boot=5)["rolling"]["end_value_median"] == pytest.approx(1000 * (1 - 0.0085))


def test_report_refuses_the_holdout_and_runs():
    rng = np.random.default_rng(1)
    idx = pd.date_range("2021-09-01", "2025-06-30", freq="D", tz="UTC")
    m = R.report(pd.Series(rng.normal(0.0005, 0.02, len(idx)), index=idx), 0.0004)
    assert len(m["blocks_pct"]) == 4 and m["plan"]["bootstrap"]["years"] == 2000 and m["plan"]["start_2022"]
    with pytest.raises(AssertionError):
        R.report(pd.Series(0.0, index=pd.date_range("2025-06-30", periods=3, freq="D", tz="UTC")), 0.0004)


def test_need_profit_tops_up_only_when_up():
    q = [0, 90, 180, 270, 360]
    r = np.zeros(360)
    r[10] = 0.01  # Q1 ends up 1%: both rules top up to $500
    r[100] = -0.05  # Q2 ends down 5%: the old rule (no 10% dip) still tops up, the new one does not until it is up again
    assert R76.plan_year(r, q, fee=0.0)["deposited"] == 1000
    assert R76.plan_year(r, q, fee=0.0, need_profit=True)["deposited"] == 500
    r[200] = 0.10  # Q3 recovers above the $500 put in: the new rule adds the last $500 after Q3
    assert R76.plan_year(r, q, fee=0.0, need_profit=True)["deposited"] == 1000
    assert R76.plan_year(np.zeros(360), q, fee=0.001, need_profit=True)["deposited"] == 100  # flat minus fee is not up
