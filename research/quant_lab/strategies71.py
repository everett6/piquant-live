"""PREREG71: passive limit-order fills for daily trades, simulated on 1-minute bars."""
import numpy as np
import pandas as pd

COLS = ["trade", "side", "P0", "filled", "minutes", "gross_bps", "taker_gross_bps"]


def fills(m1: pd.DataFrame, trade: pd.Series, through_bps: float = 1.0,
          start_min: int = 0, live_min: int = 60) -> pd.DataFrame:
    """Limit 1 bp better than the arrival close; fills only if a live bar trades through it."""
    idx = m1.index
    lo, hi_, cl = m1["l"].to_numpy(float), m1["h"].to_numpy(float), m1["c"].to_numpy(float)
    one_min = pd.Timedelta(minutes=1)
    rows = {}
    for t, x in trade.items():
        if not abs(x) > 1e-12:
            continue
        side = 1 if x > 0 else -1
        t = pd.Timestamp(t)
        if idx.tz is not None and t.tzinfo is None:
            t = t.tz_localize(idx.tz)
        i = idx.searchsorted(t + pd.Timedelta(days=1, minutes=start_min), side="left")
        if i >= len(idx):
            continue
        s = idx[i]
        p0 = cl[i]
        lim = p0 * (1 - side * 1e-4)
        j = idx.searchsorted(s + pd.Timedelta(minutes=live_min), side="right")  # live = i+1..j-1
        if side > 0:
            hit = lo[i + 1:j] <= lim * (1 - through_bps * 1e-4)
        else:
            hit = hi_[i + 1:j] >= lim * (1 + through_bps * 1e-4)
        if hit.any():
            k = i + 1 + int(np.argmax(hit))
            price, mins = lim, (idx[k] - s) / one_min
        else:
            last = cl[j - 1] if j > i + 1 else p0
            price, mins = last * (1 + side * 1e-4), np.nan
        rows[t] = (x, side, p0, bool(hit.any()), mins, side * (price / p0 - 1) * 1e4, 1.0)
    out = pd.DataFrame.from_dict(rows, orient="index", columns=COLS)
    out["filled"] = out["filled"].astype(bool)
    return out
