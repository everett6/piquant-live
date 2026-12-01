import numpy as np
import pandas as pd
import pytest

from strategies71 import fills

T = pd.Timestamp("2024-01-01")
A = pd.Timestamp("2024-01-02")  # arrival midnight for trade on T
BUY_L = 100 * (1 - 1e-4)  # 99.99
SELL_L = 100 * (1 + 1e-4)  # 100.01


def bars(start_min=0, n=130, unit="ns", drop=(), base=100.0, **edits):
    """Flat 100 bars each minute from A+start_min; edits[minute]=(h, l, c) override."""
    mins = [m for m in range(start_min, start_min + n) if m not in drop]
    d = pd.DataFrame({k: base for k in "ohlc"}, index=A + pd.to_timedelta(mins, unit="min"))
    for m, (h, l, c) in edits.items():
        d.loc[A + pd.Timedelta(minutes=int(m[1:])), ["h", "l", "c"]] = [h, l, c]
    d.index = d.index.as_unit(unit)
    return d


def run(m1, x=1.0, **kw):
    return fills(m1, pd.Series([x], index=[T]), **kw)


def test_buy_filled():
    r = run(bars(m5=(100, 99.97, 100))).iloc[0]
    assert r.filled and r.minutes == 5 and r.side == 1 and r.P0 == 100
    assert r.gross_bps == pytest.approx(-1) and r.taker_gross_bps == 1.0


def test_sell_filled():
    r = run(bars(m7=(100.03, 100, 100)), x=-2.5).iloc[0]
    assert r.filled and r.minutes == 7 and r.side == -1 and r.trade == -2.5
    assert r.gross_bps == pytest.approx(-1)


def test_touch_not_through():
    # low exactly at L (and 1bp-through threshold is 99.980001): no fill
    r = run(bars(m3=(100, BUY_L, 100))).iloc[0]
    assert not r.filled and np.isnan(r.minutes)
    r = run(bars(m3=(SELL_L, 100, 100)), x=-1).iloc[0]
    assert not r.filled


def test_unfilled_pays_last_close_plus_1bp():
    m = bars(m60=(101, 100, 101), m61=(100, 50, 100))
    r = run(m).iloc[0]
    assert not r.filled
    assert r.gross_bps == pytest.approx((101 * 1.0001 / 100 - 1) * 1e4)
    m = bars(m60=(100, 99, 99))
    r = run(m, x=-1).iloc[0]
    assert r.gross_bps == pytest.approx(-(99 * 0.9999 / 100 - 1) * 1e4)
    assert run(bars()).iloc[0].gross_bps == pytest.approx(1)


def test_arrival_bar_dip_does_not_fill():
    r = run(bars(m0=(100, 90, 100))).iloc[0]
    assert not r.filled and r.P0 == 100


def test_minute_60_fills_61_does_not():
    assert run(bars(m60=(100, 99, 100))).iloc[0].minutes == 60
    assert not run(bars(m61=(100, 99, 100))).iloc[0].filled


def test_missing_midnight_uses_next_bar():
    r = run(bars(drop=(0, 1), base=102.0)).iloc[0]
    assert r.P0 == 102
    # window is relative to the bar actually used (minute 2), so minute 62 is live
    m = bars(drop=(0, 1), base=102.0, m62=(102, 90, 102))
    r = run(m).iloc[0]
    assert r.filled and r.minutes == 60


def test_no_live_bars():
    m = bars(n=1)
    r = run(m).iloc[0]
    assert not r.filled and np.isnan(r.minutes) and r.gross_bps == pytest.approx(1)
    m = bars(n=1, m0=(100, 100, 100))
    assert run(m, x=-1).iloc[0].gross_bps == pytest.approx(1)


def test_no_bars_after_arrival_drops():
    m = bars(n=5)
    m.index = m.index - pd.Timedelta(days=1, hours=1)
    assert run(m).empty


def test_zero_trade_dropped():
    out = fills(bars(), pd.Series([0.0, 1e-13, 1.0], index=[T - pd.Timedelta(days=2),
                                                           T - pd.Timedelta(days=1), T]))
    assert list(out.index) == [T]


def test_start_min_10():
    m = bars(base=104.0, m5=(104, 90, 104), m15=(104, 103.9, 104))
    r = run(m, start_min=10).iloc[0]
    assert r.P0 == 104 and r.filled and r.minutes == 5  # minute-5 dip is before arrival


def test_through_bps_stricter():
    m = bars(m4=(100, 99.97, 100))  # 3bp below P0: through L by 2bp
    assert run(m, through_bps=1).iloc[0].filled
    assert not run(m, through_bps=5).iloc[0].filled
    assert run(bars(m4=(100, 99.93, 100)), through_bps=5).iloc[0].filled


def test_no_lookahead_after_live_window():
    base = run(bars()).iloc[0]
    crazy = run(bars(m61=(500, 1, 3), m100=(900, 0.1, 7))).iloc[0]
    assert base.equals(crazy)


def test_us_resolution_same():
    a = run(bars(m9=(100, 99.9, 100))).iloc[0]
    b = run(bars(unit="us", m9=(100, 99.9, 100))).iloc[0]
    c = run(bars(unit="ms", m9=(100, 99.9, 100))).iloc[0]
    assert a.equals(b) and a.equals(c) and a.minutes == 9


def test_random_walk_cost_near_zero():
    rng = np.random.default_rng(7)
    n = 400
    days = pd.date_range("2024-01-01", periods=n, freq="D")
    idx = pd.date_range(days[1], periods=(n + 1) * 1440 - 1440, freq="min")
    c = 100 * np.exp(np.cumsum(rng.normal(0, 1e-4, len(idx))))  # ~1bp/minute, no drift
    o = np.r_[c[0], c[:-1]]
    wick = np.abs(rng.normal(0, 0.5e-4, (2, len(idx)))) * c
    m1 = pd.DataFrame({"o": o, "h": np.maximum(o, c) + wick[0],
                       "l": np.minimum(o, c) - wick[1], "c": c}, index=idx)
    tr = pd.Series(rng.choice([-1.0, 1.0], n - 1), index=days[:-1])
    g = fills(m1, tr)["gross_bps"]
    assert len(g) == n - 1
    se = g.std(ddof=1) / np.sqrt(len(g))
    # allowance 0.5bp: the limit is a deliberate 1bp price improvement on fills
    assert abs(g.mean()) < 3 * se + 0.5
