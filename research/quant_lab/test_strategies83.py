import numpy as np
import pandas as pd
import pytest

import strategies83 as S


def heads(day_rows):
    rows = []
    for day, items in day_rows.items():
        for k, (d, m) in enumerate(items):
            rows.append({"ts": pd.Timestamp(day, tz="UTC") + pd.Timedelta(minutes=k), "direction": d, "magnitude": m})
    return pd.DataFrame(rows)


def test_day_score_needs_five_valid_and_only_counts_bearish_weight():
    s = S.day_scores(heads({"2024-07-01": [(-1.0, 1.0), (0.8, 1.0), (-0.5, 0.4), (np.nan, 0.5), (0.0, 1.0), (-2.0, 1.0)],
                            "2024-07-02": [(-1.0, 1.0)] * 4 + [(np.nan, 1.0)]}))
    assert s.loc["2024-07-01", "n"] == 6 and s.loc["2024-07-01", "n_valid"] == 5
    assert s.loc["2024-07-01", "B"] == pytest.approx((1.0 + 0 + 0.2 + 0 + 1.0) / 5)
    assert np.isnan(s.loc["2024-07-02", "B"])


def test_gate_needs_history_is_strict_and_causal():
    idx = pd.date_range("2024-07-01", periods=100, freq="D", tz="UTC")
    b = pd.Series(np.r_[np.full(30, 0.1), [0.5], np.full(69, 0.1)], index=idx)
    b.iloc[10] = np.nan
    g = S.gate(b)
    assert g.iloc[30] == 0  # only 29 defined days before it
    b2 = b.copy()
    b2.iloc[40] = 0.5
    g2 = S.gate(b2)
    assert g2.iloc[40] == 1 and g2.iloc[:40].sum() == 0 and g2.iloc[41:].sum() == 0
    assert S.gate(pd.Series(0.1, index=idx)).sum() == 0  # equal to the quantile is not above it
    b3 = b2.copy()
    b3.iloc[90] = 9.0  # the future does not move earlier gates
    assert S.gate(b3).iloc[:90].equals(g2.iloc[:90])


def test_auc_perfect_reversed_and_ties():
    assert S.auc([1, 2, 3, 4], [0, 0, 1, 1]) == 1.0
    assert S.auc([4, 3, 2, 1], [0, 0, 1, 1]) == 0.0
    assert S.auc([1, 1, 1, 1], [0, 1, 0, 1]) == 0.5


def test_book_returns_lag_position_and_charge_changes():
    idx = pd.date_range("2024-07-01", periods=4, freq="D", tz="UTC")
    close = pd.Series([100.0, 110.0, 99.0, 99.0], index=idx)
    r = S.book_returns(close, pd.Series([1.0, 0.0, 1.0, 1.0], index=idx), 50)
    assert r.iloc[1] == pytest.approx(0.10)  # held from close 0
    assert r.iloc[2] == pytest.approx(-0.005)  # flat on day 2, paid the exit at close 1
    assert r.iloc[3] == pytest.approx(-0.005)  # re-entered at close 2
    assert S.max_dd_pct(pd.Series([-0.1, 0.0])) == pytest.approx(-10.0)


def test_judge_runs_end_to_end_on_fake_context():
    import run_round83 as R
    import strategies35 as S35
    import strategies36 as S36
    import strategies40 as S40
    import strategies5 as S5
    from run_round36 import extended_metrics
    from test_strategies82 import daily

    full = {"BTC": daily(2800, 1), "ETH": daily(2800, 2)}
    full = {k: v[v.index < pd.Timestamp("2025-07-01", tz="UTC")] for k, v in full.items()}
    days = full["BTC"].index[800:]
    dual = {c: pd.Series(0.5 * (S35.coherence_positions(f, lev=1.0) + S40.r3_fastexit_qd_positions(f, lev=1.0)),
                         index=f.index).reindex(days) for c, f in full.items()}
    btc = full["BTC"].reindex(days)
    reg = S5.regime_months(S5.complete_months(btc["c"].pct_change().fillna(0)))
    c1 = pd.Series(1e-4, index=days)
    ctx = {"btc": btc, "eth": full["ETH"].reindex(days), "dual_1x": dual, "c1_base": c1, "c1_stress": c1 * 0.5,
           "rate": pd.Series(4.0, index=days), "reg": reg, "extended_metrics": extended_metrics, "S36": S36}
    rng = np.random.default_rng(0)
    ts = pd.Timestamp("2024-07-01", tz="UTC") + pd.to_timedelta(rng.uniform(0, 364, 6000), unit="D")
    scores = pd.DataFrame({"ts": ts, "direction": rng.uniform(-1, 1, 6000), "magnitude": rng.uniform(0, 1, 6000)})
    out = R.evaluate({"scores": scores, "btc": full["BTC"], "ctx": ctx}, placebos=5, shuffles=20)
    assert set(out["checks"]) == {"1_warning", "2_bh", "3_q42", "4_placebo_95", "PASS"}
    assert 0 < out["gated_share"] < 0.3 and out["n_events"] >= 5
    assert out["results"]["90"]["BH"]["sharpe"] != out["results"]["90"]["BH_G"]["sharpe"]
    assert out["window"] == ["2024-07-01", "2025-06-30"]
