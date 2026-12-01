import math

import numpy as np
import pandas as pd
import pytest

from strategies70 import daily_semivar, held, ols_z, rsj_signal


def make_m1(days, seed):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2026-01-01", periods=days * 1440, freq="min", tz="UTC")
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.001, len(idx))))
    return pd.DataFrame({"c": c}, index=idx)


def pipeline(m1):
    close = m1["c"].resample("1D").last().dropna()
    return rsj_signal(close, daily_semivar(m1))


def test_semivar_hand_computed_with_empty_bin_and_midnight():
    ts = pd.to_datetime(
        ["2026-01-01 23:53", "2026-01-01 23:59", "2026-01-02 00:07", "2026-01-02 00:12"], utc=True
    )
    m1 = pd.DataFrame({"c": [100.0, 110.0, 99.0, 105.0]}, index=ts)
    out = daily_semivar(m1)
    assert list(out.index.strftime("%Y-%m-%d")) == ["2026-01-01", "2026-01-02"]
    # 23:55 bin: +ln(1.1). 00:05 bin (00:00 bin empty): ln(99/110)=ln(0.9) on Jan 2. 00:10 bin: ln(105/99).
    assert out.P.iloc[0] == pytest.approx(math.log(1.1) ** 2)
    assert out.N.iloc[0] == 0.0
    assert out.P.iloc[1] == pytest.approx(math.log(105 / 99) ** 2)
    assert out.N.iloc[1] == pytest.approx(math.log(0.9) ** 2)


def test_future_minutes_do_not_change_past():
    m1 = make_m1(420, 1)
    cut = pd.Timestamp("2026-01-01", tz="UTC") + pd.Timedelta(days=380)
    alt = m1.copy()
    fut = alt.index >= cut
    alt.loc[fut, "c"] = alt.loc[fut, "c"] * np.linspace(0.5, 2.0, int(fut.sum()))
    base, other = pipeline(m1), pipeline(alt)
    past = base.index < cut
    assert past.sum() > 0
    np.testing.assert_allclose(base.z[past], other.z[past], rtol=1e-12, atol=0)
    np.testing.assert_allclose(held(base.z)[past], held(other.z)[past], rtol=1e-12, atol=0)
    assert not np.allclose(base.z[~past], other.z[~past])


def test_z_matches_polyfit_on_365_row_window():
    sig = pipeline(make_m1(420, 2))
    t = 400
    w = sig.iloc[t - 365:t]
    ok = w[["RSJ", "x"]].notna().all(axis=1)
    assert ok.sum() >= 180
    b, a = np.polyfit(w.x[ok], w.RSJ[ok], 1)
    resid = w.RSJ[ok] - (a + b * w.x[ok])
    expect = (sig.RSJ.iloc[t] - (a + b * sig.x.iloc[t])) / resid.std(ddof=0)
    assert expect != 0
    assert sig.z.iloc[t] == pytest.approx(expect, rel=1e-9)


def test_high_rsj_gives_positive_z_and_short_position():
    rng = np.random.default_rng(4)
    x = rng.normal(size=366)
    rsj = 0.3 + 0.5 * x + rng.normal(0, 0.1, 366)
    rsj[-1] += 1.0
    z = ols_z(rsj, x)
    assert z > 0
    h = held(pd.Series([z]))
    assert h.iloc[0] < 0


def test_exact_linear_relation_gives_zero_finite_z():
    rng = np.random.default_rng(5)
    x = rng.normal(size=366)
    rsj = 0.2 + 0.7 * x
    z = ols_z(rsj, x)
    assert z == 0.0
    assert np.isfinite(z)


def test_fewer_than_180_valid_rows_gives_zero():
    rng = np.random.default_rng(6)
    x = rng.normal(size=366)
    rsj = 0.2 + 0.7 * x + rng.normal(0, 0.1, 366)
    rsj[-1] += 1.0
    x_few = x.copy()
    x_few[:186] = np.nan  # 179 valid window rows
    assert ols_z(rsj, x_few) == 0.0
    x_ok = x.copy()
    x_ok[:185] = np.nan  # 180 valid window rows
    assert ols_z(rsj, x_ok) > 0


def test_held_stays_in_band_and_moves_exactly_outside_it():
    z = pd.Series([0.2, -1.0, -0.8, 0.0, 2.0, 1.5])
    h = held(z)
    # targets: -0.1, 0.5, 0.4, 0.0, -1.0, -0.75; the last step is exactly on the band edge
    np.testing.assert_allclose(h.to_numpy(), [0.0, 0.5, 0.5, 0.0, -1.0, -1.0])
