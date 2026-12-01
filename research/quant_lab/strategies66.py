"""Round-66 (PREREG66): soft trend probability from Kalman velocity, efficiency ratio and variance ratio on 6-hour
closes, and the per-clock size multiplier it sets. Pure functions; reads nothing from disk."""
from __future__ import annotations

import numpy as np
import pandas as pd

import strategies30 as S30
import strategies40 as S40

HL, ER_N, ER_REF, VR_N, VR_K = 60, 40, 1460, 120, 4
STAY, GAIN, WEIGHT, CLIP = 0.975, 0.25, 0.5, 3.0
BAND = 0.10


def kalman_z(x: np.ndarray, s2: np.ndarray) -> np.ndarray:
    """Velocity over its standard error after the update at t. 0 until s2 exists."""
    F = np.array([[1.0, 1.0], [0.0, 1.0]])
    out, st, P = np.zeros(len(x)), None, None
    for t in range(len(x)):
        v = s2[t]
        if not (np.isfinite(v) and v > 0):
            continue
        if st is None:
            st, P = np.array([x[t], 0.0]), v * np.eye(2)
            continue
        st, P = F @ st, F @ P @ F.T + v * np.diag([0.1, 0.001])
        K = P[:, 0] / (P[0, 0] + 0.5 * v)
        st, P = st + K * (x[t] - st[0]), P - np.outer(K, P[0])
        out[t] = st[1] / np.sqrt(P[1, 1])
    return np.clip(out, -CLIP, CLIP)


def trend_prob(close: pd.Series, use: tuple[str, ...] = ("k", "e", "u")) -> pd.DataFrame:
    """Evidence k, e, u and probability p known at each bar's close. Evidence is 0 until its window is full."""
    x = np.log(close)
    d = x.diff()
    s2 = (d ** 2).ewm(halflife=HL, adjust=False).mean().shift(1)
    k = pd.Series(kalman_z(x.to_numpy(), s2.to_numpy()), index=x.index)
    move = x - x.shift(ER_N)
    er = move.abs() / d.abs().rolling(ER_N).sum().replace(0.0, np.nan)
    ref = er.shift(1).rolling(ER_REF)
    iqr = (ref.quantile(0.75) - ref.quantile(0.25)).replace(0.0, np.nan)
    e = ((er - ref.median()) / iqr).clip(-CLIP, CLIP) * np.sign(move)
    vr = x.diff(VR_K).rolling(VR_N).var() / (VR_K * d.rolling(VR_N).var()).replace(0.0, np.nan)
    u = (2.0 * np.log(vr.where(vr > 0))).clip(-CLIP, CLIP) * np.sign(move)
    z = pd.DataFrame({"k": k, "e": e, "u": u}).fillna(0.0)
    step = np.exp(GAIN * WEIGHT * z[list(use)].sum(axis=1).to_numpy())
    p, out = 0.5, np.empty(len(x))
    for t in range(len(x)):
        q = STAY * p + (1 - STAY) * (1 - p)
        odds = q / (1 - q) * step[t]
        p = min(max(odds / (1 + odds), 0.01), 0.99)
        out[t] = p
    return z.assign(p=out)


def tranche_mult(p: pd.Series, hour: int, band: float = BAND) -> pd.Series:
    """Multiplier held OVER each 6-hour bar by clock `hour`. Bars are labelled by their start, so the bar that starts
    at the clock's close uses p of the bar before it. Changes only when m moved by more than `band`."""
    m = (0.40 + 0.60 * p.shift(1).fillna(0.5))
    cur, out = 0.70, np.empty(len(m))
    for i, (t, v) in enumerate(m.items()):
        if t.hour == hour and abs(v - cur) > band:
            cur = v
        out[i] = cur
    return pd.Series(out, index=m.index)


def dual_clock_held(b6: pd.DataFrame, hour: int) -> pd.Series:
    """Q42's dual-speed target (half QD, half R3, 1x) decided at this clock's close and held for 24 hours."""
    d = S30.clock_daily(b6, hour)
    r3 = pd.Series(S40.r3_fastexit_qd_positions(d, lev=1.0), index=d.index + pd.Timedelta(days=1))
    return 0.5 * (S40.clock_qd_held(b6, hour) + r3.reindex(b6.index).ffill(limit=3).fillna(0.0))


def books(b6: pd.DataFrame, p: pd.Series) -> tuple[pd.Series, pd.Series]:
    """(BASE4, candidate) positions held over each 6-hour bar."""
    held = {h: dual_clock_held(b6, h) for h in S30.CLOCKS}
    n = len(S30.CLOCKS)
    return sum(held.values()) / n, sum(held[h] * tranche_mult(p, h) for h in held) / n
