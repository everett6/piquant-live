"""Daily signed semivariance, RSJ signal, and held position."""
import numpy as np
import pandas as pd

WIN = 365
MIN_OBS = 180


def daily_semivar(m1: pd.DataFrame) -> pd.DataFrame:
    """Daily sums of squared positive (P) and negative (N) 5-minute log returns, UTC days."""
    c = m1["c"].resample("5min").last().dropna()
    r = np.log(c).diff().dropna()
    rr = r.to_numpy()
    out = pd.DataFrame(
        {"P": np.where(rr > 0, rr ** 2, 0.0), "N": np.where(rr < 0, rr ** 2, 0.0)},
        index=r.index.normalize(),
    ).groupby(level=0).sum()
    full = pd.date_range(m1.index.min().normalize(), m1.index.max().normalize(), freq="D")
    return out.reindex(full)


def ols_z(rsj, x) -> float:
    """z of the last point against an OLS fit of rsj on x over the 365 points before it."""
    rsj = np.asarray(rsj, dtype=float)
    x = np.asarray(x, dtype=float)
    y0, x0 = rsj[-1], x[-1]
    yw, xw = rsj[-WIN - 1:-1], x[-WIN - 1:-1]
    ok = np.isfinite(yw) & np.isfinite(xw)
    if not (np.isfinite(y0) and np.isfinite(x0)) or ok.sum() < MIN_OBS:
        return 0.0
    yw, xw = yw[ok], xw[ok]
    design = np.column_stack([np.ones_like(xw), xw])
    beta = np.linalg.lstsq(design, yw, rcond=None)[0]
    s = (yw - design @ beta).std()
    if s < 1e-9:
        return 0.0
    return float((y0 - beta[0] - beta[1] * x0) / s)


def rsj_signal(close: pd.Series, semi: pd.DataFrame) -> pd.DataFrame:
    """Daily RSJ, its 7-day momentum-style x, and the rolling-fit z score."""
    s = semi.reindex(close.index)
    p7 = s["P"].rolling(7, min_periods=7).sum()
    n7 = s["N"].rolling(7, min_periods=7).sum()
    tot = p7 + n7
    rsj = ((p7 - n7) / tot).replace([np.inf, -np.inf], np.nan)
    x = (np.log(close / close.shift(7)) / np.sqrt(tot)).replace([np.inf, -np.inf], np.nan)
    R, X = rsj.to_numpy(), x.to_numpy()
    z = np.array([ols_z(R[max(0, t - WIN):t + 1], X[max(0, t - WIN):t + 1]) for t in range(len(R))])
    return pd.DataFrame({"RSJ": R, "x": X, "z": z}, index=close.index)


def held(z: pd.Series, band: float = 0.25) -> pd.Series:
    """Position follows -clip(z, -2, 2)/2 and moves only when it is off by more than band."""
    target = -np.clip(z.to_numpy(dtype=float), -2, 2) / 2
    out = np.zeros(len(target))
    cur = 0.0
    for i, tg in enumerate(target):
        if abs(cur - tg) > band:
            cur = tg
        out[i] = cur
    return pd.Series(out, index=z.index)
