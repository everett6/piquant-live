"""PREREG80: investor attention from Wikipedia page views. Load views, attention A, z-score, sleeve weights."""
import json

import numpy as np
import pandas as pd

from strategies69 import held


def load_views(path: str) -> pd.Series:
    """Daily user page views from a Wikimedia per-article JSON file, on a UTC day index."""
    items = json.load(open(path, encoding="utf-8"))["items"]
    idx = pd.to_datetime([it["timestamp"][:8] for it in items], format="%Y%m%d", utc=True)
    return pd.Series([float(it["views"]) for it in items], index=idx).sort_index()


def attention(views: pd.Series) -> pd.Series:
    """A(t) = log mean views of days t-7..t-1 minus log mean views of days t-35..t-8 (days present only)."""
    v = views.reindex(pd.date_range(views.index[0], views.index[-1], freq="D"))
    week = v.shift(1).rolling(7, min_periods=1).mean()
    base = v.shift(8).rolling(28, min_periods=1).mean()
    return np.log(week) - np.log(base)


def zscore(a: pd.Series) -> pd.Series:
    """z vs the previous 365 values (t not included), at least 180; 0 before that or when the std is 0."""
    past = a.shift(1)
    mu = past.rolling(365, min_periods=180).mean()
    sd = past.rolling(365, min_periods=180).std(ddof=0).where(lambda s: s > 0)
    raw = (a - mu) / sd
    return pd.Series(np.where(np.isfinite(raw), raw, 0.0), index=a.index)


def weight(views: pd.Series, days: pd.DatetimeIndex) -> pd.Series:
    """Sleeve weight per coin: 0.5 times the banded hold of z, on the judge's days (0 where there is no signal)."""
    return (0.5 * held(zscore(attention(views)))).reindex(days).fillna(0.0)
