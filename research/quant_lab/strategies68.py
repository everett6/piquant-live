"""PREREG68 band width and hold helpers. Causal: row t uses rows <= t only."""

import numpy as np
import pandas as pd


def band_width(target: pd.Series, close: pd.Series, eps: float) -> pd.Series:
    eta2 = (target.diff() ** 2).rolling(365, min_periods=90).mean()
    sig2 = (np.log(close).diff() ** 2).ewm(halflife=30, adjust=False).mean()
    ok = eta2.notna() & sig2.notna() & (sig2 != 0)
    raw = (1.5 * eps * eta2 / (2 * sig2.where(ok))) ** (1 / 3)
    return raw.clip(upper=0.50).where(ok, 0.0)


def hold(target: pd.Series, b: pd.Series) -> pd.Series:
    t = target.to_numpy(dtype=float)
    w = b.to_numpy(dtype=float)
    out = np.zeros(len(t))
    h = 0.0
    for i in range(len(t)):
        if t[i] == 0:
            h = 0.0
        elif h < t[i] - w[i]:
            h = t[i] - w[i]
        elif h > t[i] + w[i]:
            h = t[i] + w[i]
        h = min(max(h, 0.0), 1.0)
        out[i] = h
    return pd.Series(out, index=target.index)
