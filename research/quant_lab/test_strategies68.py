import numpy as np
import pandas as pd

from strategies68 import band_width, hold


def _data(seed: int, n: int = 300):
    rng = np.random.default_rng(seed)
    target = pd.Series(rng.uniform(0.05, 0.95, n))
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, n))))
    return target, close


def test_future_changes_leave_past_unchanged():
    target, close = _data(1)
    b1 = band_width(target, close, 1e-3)
    h1 = hold(target, b1)
    t2, c2 = target.copy(), close.copy()
    t2.iloc[200:] = 0.3
    c2.iloc[200:] = 50.0
    b2 = band_width(t2, c2, 1e-3)
    h2 = hold(t2, b2)
    np.testing.assert_array_equal(b1.iloc[:200].to_numpy(), b2.iloc[:200].to_numpy())
    np.testing.assert_array_equal(h1.iloc[:200].to_numpy(), h2.iloc[:200].to_numpy())


def test_zero_target_gives_zero_same_row():
    h = hold(pd.Series([0.5, 0.0, 0.3]), pd.Series([0.1, 0.9, 0.9])).to_numpy()
    assert h[0] == 0.4 or abs(h[0] - 0.4) < 1e-12
    assert h[1] == 0.0


def test_trades_go_to_band_edge():
    h = hold(pd.Series([0.5, 0.5, 0.8, 0.8, 0.2]), pd.Series([0.1] * 5)).to_numpy()
    np.testing.assert_allclose(h, [0.4, 0.4, 0.7, 0.7, 0.3])


def test_no_move_inside_band():
    h = hold(pd.Series([0.5, 0.45, 0.4, 0.35]), pd.Series([0.2] * 4)).to_numpy()
    np.testing.assert_allclose(h, [0.3, 0.3, 0.3, 0.3])


def test_zero_band_follows_target():
    target = pd.Series([0.2, 0.7, 0.4, 0.9, 0.0, 0.6])
    h = hold(target, pd.Series([0.0] * 6)).to_numpy()
    np.testing.assert_allclose(h, target.to_numpy())


def test_wider_eps_wider_band_and_capped():
    target, close = _data(3, 400)
    small = band_width(target, close, 1e-4).to_numpy()
    big_b = band_width(target, close, 1e-2)
    assert (big_b.to_numpy() >= small - 1e-12).all()
    assert big_b.max() <= 0.5 and small.max() <= 0.5
    huge = band_width(target, close, 10.0)
    assert huge.iloc[90:].eq(0.5).all()


def test_band_zero_until_90_changes():
    target, close = _data(4, 200)
    b = band_width(target, close, 1e-3)
    assert (b.iloc[:90] == 0).all()
    assert (b.iloc[90:] > 0).all()


def test_band_matches_hand_formula():
    n = 120
    rng = np.random.default_rng(8)
    target = pd.Series([0.2 if i % 2 == 0 else 0.4 for i in range(n)])
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, n))))
    eps = 1e-4
    b = band_width(target, close, eps)
    r2 = np.diff(np.log(close.to_numpy())) ** 2
    alpha = 1 - 0.5 ** (1 / 30)
    s = r2[0]
    for x in r2[1:]:
        s = alpha * x + (1 - alpha) * s
    expected = min(0.5, (1.5 * eps * 0.04 / (2 * s)) ** (1 / 3))
    assert abs(b.iloc[-1] - expected) < 1e-9
