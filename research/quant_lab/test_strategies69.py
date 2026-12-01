import numpy as np
import pandas as pd
import pytest

from strategies69 import gap, held, signal, sleeve, weights

IDX = pd.date_range("2026-01-01", periods=400, freq="D", tz="UTC")


def _prices(seed, n=400):
    rng = np.random.default_rng(seed)
    cb = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.02, n))), index=IDX[:n])
    bn = cb * np.exp(rng.normal(0, 0.002, n))
    return cb, bn


def _signal(seed, n=400):
    btc_cb, btc_bn = _prices(seed, n)
    eth_cb, eth_bn = _prices(seed + 100, n)
    return signal(gap(btc_cb, btc_bn), gap(eth_cb, eth_bn))


def test_future_prices_leave_past_unchanged():
    btc_cb, btc_bn = _prices(1)
    eth_cb, eth_bn = _prices(101)
    base = signal(gap(btc_cb, btc_bn), gap(eth_cb, eth_bn))
    btc_cb2 = btc_cb.copy()
    btc_cb2.iloc[300:] *= 1.5
    eth_bn2 = eth_bn.copy()
    eth_bn2.iloc[300:] *= 0.7
    alt = signal(gap(btc_cb2, btc_bn), gap(eth_cb, eth_bn2))
    np.testing.assert_array_equal(alt["z"].to_numpy()[:300], base["z"].to_numpy()[:300])
    np.testing.assert_array_equal(
        held(alt["z"]).to_numpy()[:300], held(base["z"]).to_numpy()[:300]
    )


def test_common_gap_shock_leaves_rel_unchanged():
    shock = np.random.default_rng(2).normal(0, 0.05, 400)
    btc_cb, btc_bn = _prices(2)
    eth_cb, eth_bn = _prices(102)
    base = signal(gap(btc_cb, btc_bn), gap(eth_cb, eth_bn))
    shocked = signal(
        gap(btc_cb * np.exp(shock), btc_bn), gap(eth_cb * np.exp(shock), eth_bn)
    )
    np.testing.assert_allclose(shocked["rel"].to_numpy(), base["rel"].to_numpy(), atol=1e-12)


def test_missing_binance_day_carries_last_gap():
    cb = pd.Series([100.0, 110.0, 121.0, 130.0], index=IDX[:4])
    bn = pd.Series([100.0, 105.0, 99.0, 104.0], index=IDX[:4]).drop(IDX[2])
    g = gap(cb, bn)
    assert g.iloc[2] == pytest.approx(np.log(110 / 105))
    assert g.iloc[3] == pytest.approx(np.log(130 / 104))


def test_fewer_than_90_earlier_values_gives_zero_z():
    s = _signal(4, n=80)
    assert (s["z"] == 0).all()
    assert (_signal(5)["z"].iloc[:90] == 0).all()


def test_z_matches_direct_numpy_over_previous_180_rows():
    btc_cb, btc_bn = _prices(3)
    eth_cb, eth_bn = _prices(103)
    s = signal(gap(btc_cb, btc_bn), gap(eth_cb, eth_bn))
    rel = (gap(btc_cb, btc_bn) - gap(eth_cb, eth_bn)).to_numpy()
    a = np.empty_like(rel)
    a[0] = rel[0]
    for i in range(1, len(rel)):
        a[i] = rel[i] / 3 + a[i - 1] * 2 / 3
    np.testing.assert_allclose(s["a"].to_numpy(), a, rtol=1e-12)
    t = 300
    prev = a[t - 180:t]
    expected = (a[t] - prev.mean()) / prev.std()
    assert s["z"].iloc[t] == pytest.approx(expected, rel=1e-9)


def test_held_band_and_target():
    z = pd.Series([0.0, 0.5, 1.0, 1.2, 1.4, -0.5, -2.0, -3.0, 0.2], index=IDX[:9])
    h = held(z, band=0.25).to_numpy()
    np.testing.assert_array_equal(h, [0, 0, 0.5, 0.5, 0.5, -0.25, -1.0, -1.0, 0.1])

    zr = pd.Series(np.random.default_rng(6).normal(0, 1.5, 300))
    hr = held(zr, band=0.25).to_numpy()
    tg = (zr.clip(-2, 2) / 2).to_numpy()
    prev = 0.0
    for i in range(300):
        if abs(prev - tg[i]) > 0.25:
            assert hr[i] == tg[i]
        else:
            assert hr[i] == prev
            assert abs(hr[i] - tg[i]) <= 0.25
        prev = hr[i]


def test_weights_sum_to_zero():
    h = pd.Series([0.5, -1.0, 0.0, 1.0], index=IDX[:4])
    w = weights(h)
    np.testing.assert_allclose((w["BTC"] + w["ETH"]).to_numpy(), 0.0, atol=1e-15)
    np.testing.assert_allclose(w["BTC"].to_numpy(), h.to_numpy() / 2)


def test_sleeve_hand_worked():
    btc = pd.Series([100.0, 110.0, 99.0, 99.0], index=IDX[:4])
    eth = pd.Series([50.0, 45.0, 50.0, 40.0], index=IDX[:4])
    w = {
        "BTC": pd.Series([0.2, 0.2, -0.1, -0.1], index=IDX[:4]),
        "ETH": pd.Series([-0.2, -0.2, 0.1, 0.1], index=IDX[:4]),
    }
    got = sleeve({"BTC": btc, "ETH": eth}, w, turn_bps=10, funding_bps_h=1)
    want = [
        0.0,
        0.04 - 0.0004 - 0.00096,
        -0.02 - 0.2 / 9 - 0.00096,
        -0.02 - 0.0006 - 0.00048,
    ]
    np.testing.assert_allclose(got.to_numpy(), want, rtol=0, atol=1e-12)


def test_weight_decided_at_close_earns_nothing_same_day():
    btc = pd.Series([100.0, 110.0, 121.0, 121.0], index=IDX[:4])
    eth = pd.Series([50.0, 50.0, 50.0, 50.0], index=IDX[:4])
    w = {
        "BTC": pd.Series([0.0, 1.0, 0.0, 0.0], index=IDX[:4]),
        "ETH": pd.Series([0.0, 0.0, 0.0, 0.0], index=IDX[:4]),
    }
    got = sleeve({"BTC": btc, "ETH": eth}, w, turn_bps=0.0, funding_bps_h=0.0)
    assert got.iloc[1] == 0.0
    assert got.iloc[2] == pytest.approx(0.1)
