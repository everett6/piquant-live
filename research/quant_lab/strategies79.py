"""PREREG79: turn-of-the-month long sleeve. Window days, weights, and the in/out description."""
import numpy as np
import pandas as pd


def window_day(days: pd.DatetimeIndex) -> np.ndarray:
    """True on the last calendar day of a month and on days 1-3 (days are UTC day labels)."""
    return np.asarray(days.is_month_end | (days.day <= 3))


def tom_weights(days: pd.DatetimeIndex, size: float = 0.5) -> pd.Series:
    """Weight decided at close t: `size` when day t+1 is a window day, else 0 (held over t+1 by the sleeve)."""
    return pd.Series(np.where(window_day(days + pd.Timedelta(days=1)), size, 0.0), index=days)


def in_out(close: pd.Series) -> dict:
    """Description only: mean daily return (bps) on window days and other days, Welch t. Skips gaps in the days."""
    r = close.pct_change()
    r = r[close.index.to_series().diff() == pd.Timedelta(days=1)]
    on = window_day(r.index)
    a, b = r[on], r[~on]
    t = (a.mean() - b.mean()) / np.sqrt(a.var() / len(a) + b.var() / len(b))
    return {"window_bps": float(a.mean() * 1e4), "other_bps": float(b.mean() * 1e4), "welch_t": float(t),
            "n_window": int(len(a)), "n_other": int(len(b)), "first": str(r.index[0].date()), "last": str(r.index[-1].date())}
