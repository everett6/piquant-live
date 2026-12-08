import math
import zipfile
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import run_round69 as R69
from strategies84 import CROWD, TOP, first_scored_day, legs, load_metrics, smooth, weight

D0 = pd.Timestamp("2021-01-01", tz="UTC")


def rows(n_days, top=1.5, crowd=2.0, per_day=288):
    t = pd.date_range(D0, periods=n_days * per_day, freq=f"{1440 // per_day}min")
    return pd.DataFrame({TOP: top, CROWD: crowd}, index=t)


def test_load_metrics_reads_the_archive_zip(tmp_path):
    csv = ("create_time,symbol,sum_open_interest,sum_toptrader_long_short_ratio,count_long_short_ratio\n"
           "2021-01-01 00:05:00,BTCUSDT,1,1.5,2.0\n2021-01-01 00:00:00,BTCUSDT,1,1.4,\n")
    with zipfile.ZipFile(tmp_path / "BTCUSDT-metrics-2021-01-01.zip", "w") as z:
        z.writestr("BTCUSDT-metrics-2021-01-01.csv", csv)
    df = load_metrics(str(tmp_path))
    assert list(df.columns) == [TOP, CROWD] and df.index[0] == D0
    assert df[TOP].tolist() == [1.4, 1.5] and math.isnan(df[CROWD].iloc[0])


def test_day_value_is_mean_log_of_valid_rows_and_thin_days_carry_the_last_value():
    r = rows(4)
    r.iloc[:10, 0] = -1.0  # bad rows on day 0 are dropped, day 0 keeps 278 rows
    day2 = (r.index >= D0 + pd.Timedelta(days=2)) & (r.index < D0 + pd.Timedelta(days=3))
    r.loc[day2, TOP] = 3.0
    r.loc[day2 & (np.arange(len(r)) % 2 == 0), CROWD] = np.nan  # 144 valid rows: still a day
    day3 = np.flatnonzero(r.index >= D0 + pd.Timedelta(days=3))
    r.iloc[day3[:145], 1] = 0.0  # day 3: 143 valid rows -> missing
    lg, missing = legs(r, D0 + pd.Timedelta(days=5))
    assert lg["top"].iloc[0] == pytest.approx(math.log(1.5)) and lg["crowd"].iloc[0] == pytest.approx(math.log(2.0))
    assert lg["top"].iloc[2] == pytest.approx(math.log(3.0)) and not missing.iloc[2]
    assert missing.tolist() == [False, False, False, True, True, True]  # days 4-5 have no rows
    assert lg["top"].iloc[3:].tolist() == pytest.approx([math.log(3.0)] * 3)


def test_smooth_uses_days_before_t_only():
    x = pd.Series(0.0, index=pd.date_range(D0, periods=30, freq="D"))
    t = x.index[20]
    x[t] = 7.0
    a = smooth(x)
    assert a[t] == 0.0 and a[x.index[21]] == pytest.approx(1.0) and a[x.index[27]] == pytest.approx(1.0)
    assert a[x.index[28]] == 0.0 and a.iloc[:7].isna().all()


def test_first_scored_day_waits_for_180_values():
    x = pd.Series(np.random.default_rng(0).normal(size=400), index=pd.date_range(D0, periods=400, freq="D"))
    assert first_scored_day(x) == x.index[7 + 180]  # a starts on day 7
    w = weight(x, x.index)
    assert (w.iloc[:7 + 180] == 0).all() and (w.iloc[7 + 180:] != 0).any()


def test_big_traders_leaning_long_goes_long_and_future_rows_do_not_move_past_weights():
    rng = np.random.default_rng(1)
    idx = pd.date_range(D0, periods=700, freq="D")
    d = pd.Series(rng.normal(0, 0.05, 700), index=idx)
    d.iloc[600:] += 1.0  # top traders far more long than the crowd
    w = weight(d, idx)
    assert w.iloc[610] == 0.5 and w.abs().max() <= 0.5
    alt = d.copy()
    alt.iloc[500:] *= -50
    assert weight(alt, idx).iloc[:500].equals(w.iloc[:500])


def test_judge_start_scores_the_same_as_a_cut_context():
    rng = np.random.default_rng(2)
    days = pd.date_range("2020-01-01", periods=900, freq="D", tz="UTC")
    px = lambda s: pd.DataFrame({"c": 100 * np.exp(np.cumsum(rng.normal(0, 0.03, 900)))}, index=days)
    q = pd.Series(rng.normal(0.001, 0.02, 900), index=days)
    met = lambda r, reg: {"geo_monthly_pct": 0.0, "max_dd_pct": float(((1 + r).cumprod().pipe(lambda e: e / e.cummax()) - 1).min()),
                          "sharpe": float(r.mean() / r.std()), "worst_month_pct": 0.0}
    sim = SimpleNamespace(simulate_qd_carry_portfolio=lambda btc, *a, **k: (q.reindex(btc.index), None, None))
    ctx = {"btc": px(0), "eth": px(1), "rate": pd.Series(0.0, index=days), "dual_1x": {"BTC": q, "ETH": q},
           "c1_base": q, "S36": sim, "extended_metrics": met, "reg": pd.Series("flat", index=days)}
    w = {c: pd.Series(rng.choice([-0.5, 0.0, 0.5], 900), index=days) for c in ("BTC", "ETH")}
    t = days[300]  # rate 0: a cut context loses the day-before T-bill rate on its first day, start keeps it
    got = R69.judge_sleeve(ctx, w, 84, share_min=0.95, n_dsr=1106, start=t)
    cut = {**ctx, "btc": ctx["btc"][days >= t], "eth": ctx["eth"][days >= t]}
    want = R69.judge_sleeve(cut, {c: x[days >= t] for c, x in w.items()}, 84, share_min=0.95, n_dsr=1106)
    assert got["window"][0] == str(t.date()) and got["sleeve_excess"] == want["sleeve_excess"]
    assert got["books"] == want["books"] and got["placebo"] == want["placebo"] and got["checks"] == want["checks"]

