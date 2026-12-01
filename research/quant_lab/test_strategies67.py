import numpy as np
import pandas as pd

import strategies67 as S
from test_strategies66 import bars


def fund(idx, seed=5):
    t = pd.date_range(idx[0], idx[-1], freq="8h")
    return pd.Series(1e-4 * np.random.default_rng(seed).standard_normal(len(t)), index=t)


def two(n=4000):
    b = {"BTC": bars(n, 1), "ETH": bars(n, 2)}
    return {c: b[c]["c"] for c in b}, {c: fund(b[c].index, i) for i, c in enumerate(b)}


def test_signals_causal_complete_and_bounded():
    close, f = two()
    z = S.signals(close, f)
    assert list(z["BTC"].columns) == [f"s{i}" for i in range(1, 13)]
    cut = 3000
    t = close["BTC"].index[cut]
    close2 = {c: s.where(s.index < t, s * 3) for c, s in close.items()}
    f2 = {c: s.where(s.index < t, s + 1) for c, s in f.items()}
    z2 = S.signals(close2, f2)
    for c in z:
        pd.testing.assert_frame_equal(z[c].iloc[:cut], z2[c].iloc[:cut])
        assert z[c].abs().max().max() <= 3 and z[c].notna().all().all()
        assert (z[c].iloc[:S.ZMIN] == 0).all().all() and (z[c].iloc[2500:].std() > 0).all()


def test_funding_at_the_close_is_not_used():
    idx = pd.date_range("2020-01-01", periods=200, freq="6h", tz="UTC")
    f = fund(idx)
    w, d = S.funding_means(f, idx)
    i = list(idx).index(pd.Timestamp("2020-01-20 18:00", tz="UTC"))  # closes 2020-01-21 00:00, a settlement time
    assert np.isclose(d.iloc[i], f[f.index < pd.Timestamp("2020-01-21", tz="UTC")].iloc[-3:].mean())
    assert np.isnan(w.iloc[0])


def test_forecast_never_sees_an_unfinished_label():
    close, f = two()
    z = S.signals(close, f)["BTC"]
    y = S.label(close["BTC"])
    cut = 3000
    c2 = close["BTC"].copy()
    c2.iloc[cut + 1:] *= 3
    assert np.array_equal(S.online_ridge(z, y)[0][:cut + 1], S.online_ridge(z, S.label(c2))[0][:cut + 1])
    assert y.iloc[-S.H:].isna().all()


def test_ridge_matches_direct_solution():
    rng = np.random.default_rng(0)
    idx = pd.date_range("2018-01-01", periods=300, freq="6h", tz="UTC")
    z, y = pd.DataFrame(rng.standard_normal((300, 3)), index=idx), pd.Series(rng.standard_normal(300), index=idx)
    f, w = S.online_ridge(z, y)
    t = 250
    use = np.arange(0, t - 4)
    g = S.LAM ** (use[-1] - use)
    A = (z.to_numpy()[use] * g[:, None]).T @ z.to_numpy()[use] + 700 * np.eye(3)
    want = np.linalg.solve(A, (z.to_numpy()[use] * g[:, None]).T @ y.to_numpy()[use])
    assert np.allclose(w[t], want) and np.isclose(f[t], want @ z.to_numpy()[t])


def test_learns_a_planted_signal_and_updates_start_2017():
    rng = np.random.default_rng(3)
    idx = pd.date_range("2016-01-01", periods=4000, freq="6h", tz="UTC")
    z = pd.DataFrame(rng.standard_normal((4000, 12)), index=idx)
    y = pd.Series(0.8 * z[0] + rng.standard_normal(4000), index=idx)
    f, w = S.online_ridge(z, y)
    assert (w[idx < S.FIRST_UPDATE] == 0).all()
    assert 0.08 < w[-1, 0] < 0.3 and np.corrcoef(f[2500:], y[2500:])[0, 1] > 0.4  # shrunk by about 80%


def test_no_evidence_is_the_base_book_and_m_only_shrinks():
    b = bars()
    base, same = S.books(b, pd.Series(1.0, index=b.index))
    pd.testing.assert_series_equal(base.iloc[8:], same.iloc[8:], check_names=False)
    m = S.multiplier(np.array([0.0, 1.0, -0.05, -9.0]), pd.RangeIndex(4))
    assert np.allclose(m, [1.0, 1.0, 0.8, 0.4])


def test_shuffle_stays_within_year():
    close, f = two()
    z = S.signals(close, f)["BTC"]
    s = S.shuffled_within_year(z, np.random.default_rng(0))
    for y in (2018, 2019, 2020):
        a, b = z[z.index.year == y].to_numpy(), s[s.index.year == y].to_numpy()
        assert np.allclose(np.sort(a[:, 0]), np.sort(b[:, 0])) and not np.allclose(a, b)
