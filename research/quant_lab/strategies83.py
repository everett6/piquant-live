"""PREREG83: daily news risk gate from LFM3 headline scores. Pure functions; rules are fixed in PREREG83.md."""
from __future__ import annotations

import numpy as np
import pandas as pd

MIN_VALID, PCTL, LOOKBACK, MIN_HISTORY = 5, 0.90, 60, 30


def day_scores(scores: pd.DataFrame) -> pd.DataFrame:
    """One row per headline (ts UTC, direction, magnitude; NaN = invalid) -> per UTC day: n, n_valid and
    B = mean of max(0, -direction) * magnitude, NaN when fewer than MIN_VALID headlines are valid."""
    day = pd.to_datetime(scores["ts"], utc=True).dt.floor("D")
    w = np.maximum(0.0, -scores["direction"].clip(-1, 1)) * scores["magnitude"].clip(0, 1)  # NaN if either is
    g = w.groupby(day)
    out = pd.DataFrame({"n": g.size(), "n_valid": g.count(), "B": g.mean()})
    out.loc[out["n_valid"] < MIN_VALID, "B"] = np.nan
    return out


def gate(b: pd.Series) -> pd.Series:
    """1 when B_t is strictly above the PCTL quantile of the previous LOOKBACK defined B values (needs MIN_HISTORY)."""
    g, hist = np.zeros(len(b)), []
    for i, x in enumerate(b.to_numpy(dtype=float)):
        if np.isnan(x):
            continue
        if len(hist) >= MIN_HISTORY and x > np.quantile(hist[-LOOKBACK:], PCTL):
            g[i] = 1.0
        hist.append(x)
    return pd.Series(g, index=b.index)


def auc(score, event) -> float:
    """Probability a random event day scores above a random non-event day (ties count half)."""
    rank = pd.Series(np.asarray(score, dtype=float)).rank().to_numpy()
    e = np.asarray(event, dtype=bool)
    n1, n0 = int(e.sum()), int((~e).sum())
    return float((rank[e].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def book_returns(close: pd.Series, pos: pd.Series, cost_bps: float) -> pd.Series:
    """pos[t] is decided at close t and earns the next day's return; each change pays cost_bps one way."""
    held = pos.reindex(close.index).fillna(0.0).shift(1).bfill()  # first day: no entry cost
    return held * close.pct_change().fillna(0.0) - cost_bps / 1e4 * held.diff().abs().fillna(0.0)


def sharpe(r: pd.Series) -> float:
    return float(r.mean() / r.std() * np.sqrt(365))


def max_dd_pct(r: pd.Series) -> float:
    eq = (1 + r).cumprod()
    return float((eq / eq.cummax().clip(lower=1.0) - 1).min() * 100)
