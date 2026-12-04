import json
import math

import numpy as np
import pandas as pd
import pytest

from strategies80 import attention, load_views, weight, zscore

D0 = pd.Timestamp("2020-01-01", tz="UTC")


def views(n, seed=0):
    rng = np.random.default_rng(seed)
    return pd.Series(1000 * np.exp(rng.normal(0, 0.3, n)), index=pd.date_range(D0, periods=n, freq="D"))


def test_load_views_reads_wikimedia_json(tmp_path):
    p = tmp_path / "Bitcoin.json"
    p.write_text(json.dumps({"items": [{"timestamp": "2020010200", "views": 5},
                                       {"timestamp": "2020010100", "views": 3}]}))
    v = load_views(str(p))
    assert list(v.index) == [D0, D0 + pd.Timedelta(days=1)] and list(v) == [3.0, 5.0]


def test_attention_uses_days_before_t_only():
    v = pd.Series(100.0, index=pd.date_range(D0, periods=60, freq="D"))
    t = D0 + pd.Timedelta(days=40)
    v[t] = 800.0
    a = attention(v)
    assert a[t] == pytest.approx(0.0)  # day t itself is not used
    assert a[t + pd.Timedelta(days=1)] == pytest.approx(math.log((6 * 100 + 800) / 7 / 100))
    # it leaves the week after 7 days and enters the 28-day base the next day
    assert a[t + pd.Timedelta(days=8)] == pytest.approx(-math.log((27 * 100 + 800) / 28 / 100))


def test_missing_day_uses_days_present():
    v = pd.Series(100.0, index=pd.date_range(D0, periods=60, freq="D"))
    v[D0 + pd.Timedelta(days=50)] = 300.0
    gap = v.drop(D0 + pd.Timedelta(days=49))
    assert attention(gap)[D0 + pd.Timedelta(days=52)] == pytest.approx(math.log(800 / 6 / 100))  # days 45-48 and 51 at 100, day 50 at 300


def test_zscore_waits_for_180_values_and_handles_flat_input():
    z = zscore(attention(views(400)))
    assert (z.iloc[:180 + 8] == 0).all() and (z.iloc[260:] != 0).any()  # A starts on day 9
    flat = pd.Series(100.0, index=pd.date_range(D0, periods=400, freq="D"))
    assert (zscore(attention(flat)) == 0).all()


def test_future_views_do_not_change_past_weights():
    v = views(700, 1)
    days = v.index
    cut = days[500]
    alt = v.copy()
    alt[alt.index >= cut] *= 50
    assert weight(v, days)[days < cut].equals(weight(alt, days)[days < cut])


def test_attention_spike_goes_long_and_weights_stay_in_range():
    v = views(600, 2)
    v.iloc[-10:] *= 20
    w = weight(v, v.index)
    assert w.iloc[-1] > 0 and w.abs().max() <= 0.5
