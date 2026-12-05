"""PREREG82: QD on a volatility clock. Each day adds s_t = sigma_t / (mean sigma of the previous 365 days) clock units;
the SMA covers the last 50 units and the trend age counts units. Pure functions; nothing reads data from disk."""
from __future__ import annotations

import numpy as np
import pandas as pd

SMA_UNITS, TAU, REF, REF_MIN = 50.0, 5.0, 365, 180


def speed(daily: pd.DataFrame, ref: int = REF, ref_min: int = REF_MIN) -> np.ndarray:
    """Day speed: Parkinson sigma of day t over the mean of the previous `ref` days; 1 before `ref_min` of them."""
    sig = np.abs(np.log(daily["h"] / daily["l"])) / np.sqrt(4 * np.log(2))
    base = sig.shift(1).rolling(ref, min_periods=ref_min).mean()
    return (sig / base).where(base > 0).fillna(1.0).to_numpy(dtype=float)


def qd_clock(close: np.ndarray, s: np.ndarray, lev: float = 1.0, units: float = SMA_UNITS, tau: float = TAU) -> np.ndarray:
    """QD with the SMA over the last `units` clock units and the age in clock units. s = 1 gives calendar QD."""
    t_clock = np.cumsum(s)
    first = np.searchsorted(t_clock, t_clock - units, side="right")  # first day u with T_t - T_u < units
    pre = np.r_[0.0, np.cumsum(close)]
    i = np.arange(len(close))
    sma = (pre[i + 1] - pre[first]) / (i + 1 - first)
    on = (close > sma) & (t_clock >= units)
    last_off = pd.Series(np.where(on, np.nan, t_clock)).ffill().fillna(0.0).to_numpy()
    age = np.where(on, t_clock - last_off, 0.0)
    return lev * (1.0 - np.exp(-age / tau))
