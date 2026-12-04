"""PREREG81: Bitcoin intraday momentum. The first UTC half-hour's sign sets the trade in the last half-hour."""
from __future__ import annotations

import numpy as np
import pandas as pd

from strategies10 import COLS, _cost

MIN_BARS = 24


def _window(df: pd.DataFrame, mask: np.ndarray) -> pd.DataFrame:
    w = df[mask]
    ts = pd.Series(w.index.as_unit("ns").asi8, index=w.index)  # exit adds 60 s in ns
    g = w.assign(ts=ts).groupby(w.index.floor("D"))
    return g.agg(o=("o", "first"), c=("c", "last"), n=("c", "size"), t0=("ts", "first"), t1=("ts", "last"))


def trades(df: pd.DataFrame) -> pd.DataFrame:
    """One row per traded day: PREREG10 trade columns plus day, r1 (signal) and r_last (raw last-window return)."""
    mod = np.asarray(df.index.hour * 60 + df.index.minute)
    first, last = _window(df, mod < 30), _window(df, mod >= 1410)
    d = first.join(last, how="inner", lsuffix="1", rsuffix="2")
    d = d[(d["n1"] >= MIN_BARS) & (d["n2"] >= MIN_BARS)]
    r1 = d["c1"] / d["o1"] - 1
    d = d[r1 != 0]
    r1 = r1[d.index]
    rows = [_cost(1 if r > 0 else -1, o, c, t0, t1 + 60_000_000_000)
            for r, o, c, t0, t1 in zip(r1, d["o2"], d["c2"], d["t02"], d["t12"])]
    out = pd.DataFrame(rows, columns=COLS, index=d.index)
    out["r1"], out["r_last"] = r1, d["c2"] / d["o2"] - 1
    return out
