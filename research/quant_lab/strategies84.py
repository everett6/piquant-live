"""PREREG84: big traders against the crowd on Binance perpetual positioning. Load metrics, daily legs, a, z, weights."""
import glob
import os
import zipfile

import numpy as np
import pandas as pd

from strategies69 import held
from strategies80 import zscore

TOP, CROWD = "sum_toptrader_long_short_ratio", "count_long_short_ratio"
MIN_ROWS = 144  # half of a day's 288 five-minute rows


def load_metrics(folder: str) -> pd.DataFrame:
    """All rows of the daily metrics zips in folder: the two ratios on a UTC create_time index."""
    frames = []
    for p in sorted(glob.glob(os.path.join(folder, "*.zip"))):
        with zipfile.ZipFile(p) as z, z.open(z.namelist()[0]) as fh:
            frames.append(pd.read_csv(fh, usecols=["create_time", TOP, CROWD]))
    df = pd.concat(frames, ignore_index=True)
    df.index = pd.to_datetime(df.pop("create_time"), utc=True)
    return df.apply(pd.to_numeric, errors="coerce").sort_index()


def legs(rows: pd.DataFrame, end: pd.Timestamp) -> tuple[pd.DataFrame, pd.Series]:
    """Per UTC day up to end: mean ln of each ratio over rows where both are finite and > 0.

    A day with fewer than MIN_ROWS such rows is missing and carries the last value. Returns (legs, missing).
    """
    ok = np.isfinite(rows[TOP]) & np.isfinite(rows[CROWD]) & (rows[TOP] > 0) & (rows[CROWD] > 0)
    r = rows[ok]
    g = pd.DataFrame({"top": np.log(r[TOP]), "crowd": np.log(r[CROWD])}, index=r.index).groupby(r.index.floor("D"))
    d = g.mean().assign(n=g.size())
    d = d.reindex(pd.date_range(d.index[0], end, freq="D"))
    missing = d["n"].fillna(0) < MIN_ROWS
    return d[["top", "crowd"]].where(~missing).ffill(), missing


def smooth(x: pd.Series) -> pd.Series:
    """a(t): mean of x over days t-7..t-1 (day t's file is not used at close t)."""
    return x.shift(1).rolling(7, min_periods=7).mean()


def first_scored_day(d: pd.Series) -> pd.Timestamp:
    """First day whose z can be non-zero: 180 values of a before it."""
    n_prev = smooth(d).shift(1).notna().cumsum()
    return n_prev[n_prev >= 180].index[0]


def weight(d: pd.Series, days: pd.DatetimeIndex) -> pd.Series:
    """Sleeve weight per coin: 0.5 times the banded hold of z(a), on the judge's days (0 where there is no signal)."""
    return (0.5 * held(zscore(smooth(d)))).reindex(days).fillna(0.0)
