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
