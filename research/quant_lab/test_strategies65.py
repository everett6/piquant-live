import numpy as np
import pandas as pd

import strategies19 as S19
import strategies65 as S


def _f(n=600, seed=0):
    rng = np.random.default_rng(seed)
    return pd.Series(3e-4 + 2e-4 * rng.standard_normal(n), index=pd.date_range("2020-01-01", periods=n, tz="UTC"))


def test_equal_weight_is_the_published_portfolio():
    a, b = _f(seed=1), _f(seed=2)
    ref = S19.portfolio([pd.DataFrame({"r": a}), pd.DataFrame({"r": b})])
    got = S.carry_book(a, b, pd.Series(0.5, index=a.index), S19.BASE)
    assert np.allclose(got, ref, atol=1e-15)


def test_target_is_causal_bounded_and_neutral_in_warmup():
    a, b = _f(seed=3), _f(seed=4)
    t = S.target_weight(a, b)
    a2 = a.copy()
    a2.iloc[400:] *= 50
    assert np.array_equal(t.iloc[:400], S.target_weight(a2, b).iloc[:400])
    assert (t.iloc[:90] == 0.5).all() and t.iloc[95] != 0.5
    assert t.between(0.25, 0.75).all()


def test_sigma_leaves_out_today():
    a, b = _f(seed=5), _f(seed=6)
    b.iloc[:] = 0.0
    s = S.funding_score(a)
    assert np.isclose(S.target_weight(a, b).iloc[500], 0.5 + 0.25 * np.tanh(s.iloc[500] / s.iloc[135:500].std()))


def test_higher_btc_funding_gets_more_weight():
    a, b = _f(seed=7), _f(seed=8)
    a.iloc[300:] += 1e-3
    assert S.target_weight(a, b).iloc[301:310].mean() > 0.6


def test_flat_spread_stays_at_half():
    z = pd.Series(0.0, index=_f().index)
    assert (S.target_weight(z, z) == 0.5).all()


def test_band_and_move_cost():
    idx = pd.date_range("2020-01-01", periods=6, tz="UTC")
    w = S.banded(pd.Series([0.55, 0.61, 0.55, 0.70, 0.75, 0.40], index=idx))
    assert w.tolist() == [0.5, 0.61, 0.61, 0.61, 0.75, 0.40]
    zero = pd.Series(0.0, index=idx)
    r = S.carry_book(zero, zero, w, S19.BASE)
    per = 2 * S19.N_PER_E * 10e-4
    assert np.allclose(r, [0, 0, -0.11 * per, 0, 0, -0.14 * per])
    assert np.allclose(S.carry_book(zero, zero, w, S19.BASE, 5.0), 5 * r)


def test_weight_is_held_the_day_after():
    idx = pd.date_range("2020-01-01", periods=3, tz="UTC")
    one, zero = pd.Series(1.0, index=idx), pd.Series(0.0, index=idx)
    free = S19.Costs("free", 0.0, 0.0, 1.0)
    assert S.carry_book(one, zero, pd.Series([0.75, 0.25, 0.5], index=idx), free).tolist() == [0.5, 0.75, 0.25]


def test_basis_widening_loses_and_gaps_carry_forward():
    idx = pd.date_range("2020-01-01", periods=4, tz="UTC")
    got = S.basis_return(pd.Series([0.0, 0.003, np.nan, -0.003], index=idx))
    assert np.allclose(got, [0, -0.003 * S19.N_PER_E, 0, 0.006 * S19.N_PER_E])
