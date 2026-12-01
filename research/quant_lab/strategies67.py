"""Round-67 (PREREG67): online ridge on 12 weak signals per coin, shrunk to Q42. Every value at bar t uses closes up
to t and labels finished by t. Pure functions; reads nothing from disk."""
from __future__ import annotations

import numpy as np
import pandas as pd

import strategies66 as S66

HL, ZN, ZMIN, CLIP, H = 60, 1460, 365, 3.0, 4
LAM, RIDGE, GAIN, EMBARGO = 0.5 ** (1 / 120), 700.0, 4.0, 5
FIRST_UPDATE = pd.Timestamp("2017-01-01", tz="UTC")
BAR = pd.Timedelta(hours=6)


def bar_sd(x: pd.Series) -> pd.Series:
    """Zero-mean EWMA standard deviation of 6-hour log returns, this bar's return included (it is known at the close)."""
    return np.sqrt((x.diff() ** 2).ewm(halflife=HL, adjust=False).mean()).replace(0.0, np.nan)


def signed_er(x: pd.Series, n: int) -> pd.Series:
    return (x - x.shift(n)) / x.diff().abs().rolling(n).sum().replace(0.0, np.nan)


def funding_means(f: pd.Series, index: pd.DatetimeIndex) -> tuple[pd.Series, pd.Series]:
    """7-day and 1-day mean of funding settled strictly before each bar's close."""
    ev = pd.DataFrame({"t": f.index.as_unit("ns"), "w": f.rolling(21).mean().to_numpy(), "d": f.rolling(3).mean().to_numpy()})
    q = pd.DataFrame({"t": (index + BAR).as_unit("ns")})
    m = pd.merge_asof(q, ev, on="t", allow_exact_matches=False)
    m.index = index
    return m["w"], m["d"]


def raw_signals(close: pd.Series, funding: pd.Series) -> pd.DataFrame:
    """Signals 1 to 11. Signal 12 is the other coin's signal 1 (see `signals`)."""
    x = np.log(close)
    sd, d = bar_sd(x), x.diff()
    tp = S66.trend_prob(close)
    week, day = funding_means(funding, close.index)
    rv = lambda n: np.sqrt((d ** 2).rolling(n).mean()).replace(0.0, np.nan)
    out = {f"s{i}": (x - x.shift(n)) / (sd * np.sqrt(n)) for i, n in ((1, 4), (2, 12), (3, 80))}
    out |= {"s4": signed_er(x, 40), "s5": signed_er(x, 160), "s6": tp["u"], "s7": tp["k"],
            "s8": np.log(close / close.rolling(200).mean()) / (sd * np.sqrt(200)), "s9": np.log(rv(20) / rv(120)),
            "s10": week, "s11": day - week}
    return pd.DataFrame(out)


def signals(close: dict, funding: dict) -> dict:
    """Per coin the 12 signals, z-scored on the previous 1460 bars, clipped, missing = 0."""
    raw = {c: raw_signals(close[c], funding[c]) for c in close}
    out = {}
    for c in close:
        (o,) = [k for k in close if k != c]
        s = raw[c].assign(s12=raw[o]["s1"].reindex(raw[c].index))
        r = s.shift(1).rolling(ZN, min_periods=ZMIN)
        out[c] = ((s - r.mean()) / r.std().replace(0.0, np.nan)).clip(-CLIP, CLIP).fillna(0.0)
    return out


def label(close: pd.Series) -> pd.Series:
    x = np.log(close)
    return ((x.shift(-H) - x) / (bar_sd(x) * np.sqrt(H))).clip(-CLIP, CLIP)


def online_ridge(z: pd.DataFrame, y: pd.Series) -> tuple[np.ndarray, np.ndarray]:
    """(forecast w'z, weights) at each bar. The update at t uses row t-5, whose label ended at t-1."""
    zz, yy, on = z.to_numpy(), y.to_numpy(), z.index >= FIRST_UPDATE
    n, p = zz.shape
    S, c, eye = np.zeros((p, p)), np.zeros(p), RIDGE * np.eye(p)
    f, w = np.zeros(n), np.zeros((n, p))
    for t in range(n):
        j = t - EMBARGO
        if on[t] and j >= 0 and np.isfinite(yy[j]):
            S, c = LAM * S + np.outer(zz[j], zz[j]), LAM * c + zz[j] * yy[j]
            w[t] = np.linalg.solve(S + eye, c)
        elif t:
            w[t] = w[t - 1]
        f[t] = w[t] @ zz[t]
    return f, w


def multiplier(f: np.ndarray, index: pd.Index) -> pd.Series:
    return pd.Series(np.clip(1.0 + GAIN * f, 0.40, 1.00), index=index)


def books(b6: pd.DataFrame, m: pd.Series) -> tuple[pd.Series, pd.Series]:
    """PREREG66's books: its multiplier is 0.40 + 0.60 p, so p = (m - 0.40) / 0.60."""
    return S66.books(b6, (m - 0.40) / 0.60)


def shuffled_within_year(z: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    v = z.to_numpy().copy()
    for y in np.unique(z.index.year):
        i = np.flatnonzero(z.index.year == y)
        v[i] = v[rng.permutation(i)]
    return pd.DataFrame(v, index=z.index, columns=z.columns)
