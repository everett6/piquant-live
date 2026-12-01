import numpy as np
import pandas as pd

import strategies36 as S36
import strategies40 as S40
import strategies66 as S


def bars(n=4000, seed=1, drift=0.0, vol=0.01):
    idx = pd.date_range("2018-01-01", periods=n, freq="6h", tz="UTC")
    c = 100 * np.exp(np.cumsum(drift + vol * np.random.default_rng(seed).standard_normal(n)))
    return pd.DataFrame({"o": c, "h": c, "l": c, "c": c, "v": 1.0}, index=idx)


def test_causal_bounded_and_neutral_start():
    b = bars()
    z = S.trend_prob(b["c"])
    assert z["p"].between(0.01, 0.99).all() and z.notna().all().all()
    assert (z[["k", "e", "u"]].abs() <= 3).all().all()
    assert z["p"].iloc[0] == 0.5
    assert (z["e"].iloc[:S.ER_REF] == 0).all() and (z["e"].iloc[S.ER_REF + 60:] != 0).any()
    cut = 3000
    c2 = b["c"].copy()
    c2.iloc[cut:] *= 3
    pd.testing.assert_frame_equal(z.iloc[:cut], S.trend_prob(c2).iloc[:cut])
    base, cand = S.books(b, z["p"])
    b2 = b.copy()
    b2.iloc[cut:, :4] *= 3
    base2, cand2 = S.books(b2, S.trend_prob(b2["c"])["p"])
    # bar `cut` is held from its start, so even it may not see its own close
    pd.testing.assert_series_equal(cand.iloc[:cut + 1], cand2.iloc[:cut + 1])
    assert (cand <= base + 1e-12).all() and (cand >= 0.40 * base - 1e-12).all()


def test_trend_direction():
    up, dn = bars(drift=0.004), bars(drift=-0.004)
    assert S.trend_prob(up["c"])["p"].iloc[2000:].mean() > 0.8
    assert S.trend_prob(dn["c"])["p"].iloc[2000:].mean() < 0.2


def test_kalman_matches_a_fixed_known_step():
    # start at t=0 with (0, 0), P = I; one update by hand
    x, s2 = np.array([0.0, 1.0]), np.ones(2)
    P = np.array([[2.1, 1.0], [1.0, 1.001]])
    K = P[:, 0] / 2.6
    want = K[1] / np.sqrt(P[1, 1] - K[1] * P[0, 1])
    assert np.isclose(S.kalman_z(x, s2)[1], want)


def test_mult_uses_previous_bar_holds_24h_and_bands():
    idx = pd.date_range("2020-01-01", periods=40, freq="6h", tz="UTC")
    p = pd.Series(0.5, index=idx)
    p.iloc[15] = 0.9  # bar 15 starts at 18:00 and closes at 00:00, the 00 clock's decision
    p.iloc[19] = 0.9
    p.iloc[23] = 0.8   # moves m by 0.06 only
    p.iloc[24:] = 0.5
    m = S.tranche_mult(p, 0)
    assert (m.iloc[:16] == 0.70).all()
    assert np.allclose(m.iloc[16:28], 0.94)
    assert np.allclose(m.iloc[28:], 0.70)
    assert (S.tranche_mult(p, 12) == 0.70).all()


def test_constant_p_is_a_scaled_base_and_gaps_are_safe():
    b = bars().drop(bars().index[[700, 701, 1500]])
    base, cand = S.books(b, pd.Series(0.5, index=b.index))
    assert np.allclose(cand, 0.70 * base) and base.max() > 0.5
    z = S.trend_prob(b["c"])
    assert z.notna().all().all()
    flat = b.assign(c=100.0)
    assert (S.trend_prob(flat["c"])["p"] == 0.5).all()


def test_taper_args_default_unchanged():
    b = bars(1200, vol=0.02)
    h = pd.Series(1.0, index=b.index)
    days = b.index.normalize().unique()
    kw = dict(trend_share=0.6, carry_share=0.4, taker_bps=2, slip_bps=1, funding_bps_h=0)
    run = lambda **k: S40.simulate_6h_qd_carry(b, b, h, h, pd.Series(0.0, index=days), pd.Series(3.0, index=days), **kw, **k)
    pd.testing.assert_series_equal(run(), run(dd_start=S36.DD_START, dd_full=S36.DD_FULL, dd_floor=S36.DD_FLOOR))
    assert not run().equals(run(dd_start=0.06, dd_full=0.20, dd_floor=0.40))
