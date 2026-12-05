import numpy as np
import pandas as pd
import pytest

import strategies35 as S35
import strategies82 as S


def daily(n=600, seed=0):
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.normal(0.001, 0.03, n)))
    rng_hl = np.abs(rng.normal(0, 0.02, n)) + 0.001
    idx = pd.date_range("2018-01-01", periods=n, freq="D", tz="UTC")
    return pd.DataFrame({"o": c, "h": c * (1 + rng_hl), "l": c * (1 - rng_hl), "c": c, "v": 1.0}, index=idx)


def test_unit_speed_is_calendar_qd_exactly():
    d = daily()
    got = S.qd_clock(d["c"].to_numpy(), np.ones(len(d)))
    assert np.allclose(got, S35.coherence_positions(d, lev=1.0), atol=1e-12, rtol=0)


def test_speed_is_one_before_history_and_causal():
    d = daily()
    s = S.speed(d)
    assert (s[:180] == 1.0).all() and (s[180:] != 1.0).all()
    d2 = d.copy()
    d2.iloc[400:, d2.columns.get_loc("h")] *= 1.5  # change the future only
    assert np.array_equal(S.speed(d2)[:400], s[:400])


def test_double_speed_ages_twice_as_fast_and_halves_the_window():
    n = 200
    close = np.r_[np.full(100, 100.0), 100 + np.arange(1, n - 99)]  # flat, then rising every day
    one, two = S.qd_clock(close, np.ones(n)), S.qd_clock(close, np.full(n, 2.0))
    assert one[100] == pytest.approx(1 - np.exp(-1 / 5)) and two[100] == pytest.approx(1 - np.exp(-2 / 5))
    assert (two[:24] == 0).all() and S.qd_clock(np.r_[close[:25], 99.0], np.full(26, 2.0))[25] == 0


def test_volatile_day_shortens_the_sma():
    close = np.r_[np.full(60, 100.0), np.full(10, 50.0), np.full(5, 60.0)]
    s = np.ones(75)
    calm = S.qd_clock(close, s)[-1]
    s[60:70] = 5.0  # the crash days count 50 units, so the SMA forgets the 100s
    assert calm == 0 and S.qd_clock(close, s)[-1] > 0


def test_judge_runs_end_to_end_on_fake_context():
    import run_round82 as R
    import strategies36 as S36
    import strategies40 as S40
    import strategies5 as S5
    from run_round36 import extended_metrics

    full = {"BTC": daily(2200, 1), "ETH": daily(2200, 2)}
    full = {k: v[v.index < pd.Timestamp("2025-07-01", tz="UTC")] for k, v in full.items()}
    days = full["BTC"].index[800:]
    dual = {c: pd.Series(0.5 * (S35.coherence_positions(f, lev=1.0) + S40.r3_fastexit_qd_positions(f, lev=1.0)),
                         index=f.index).reindex(days) for c, f in full.items()}
    btc = full["BTC"].reindex(days)
    reg = S5.regime_months(S5.complete_months(btc["c"].pct_change().fillna(0)))
    c1 = pd.Series(1e-4, index=days)
    ctx = {"btc": btc, "eth": full["ETH"].reindex(days), "dual_1x": dual, "c1_base": c1, "c1_stress": c1 * 0.5,
           "rate": pd.Series(4.0, index=days), "reg": reg, "extended_metrics": extended_metrics, "S36": S36}
    out = R.evaluate({"ctx": ctx, "full": full}, placebos=3)
    assert set(out["checks"]) == {"1_sharpe", "2_geo", "3_dd", "4_stress", "5_cheap", "6_blocks_4of5",
                                  "7_bootstrap_95", "8_placebo_95", "9_delay", "PASS"}
    assert out["results"]["90"]["Q42"]["sharpe"] != out["results"]["90"]["CAND"]["sharpe"]
    assert len(out["block_sharpe_diff_90"]) == 5 and 0 <= out["placebo_share_90"] <= 1
    assert abs(out["coins"]["BTC"]["line_const"] - 1) < 0.5
