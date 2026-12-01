"""BTC/ETH cross-exchange gap spread: z-score signal, banded hold, sleeve return."""
import numpy as np
import pandas as pd


def gap(coinbase: pd.Series, binance: pd.Series) -> pd.Series:
    """Log Coinbase/Binance gap on Coinbase's index; a missing Binance day carries the last gap."""
    return np.log(coinbase / binance.reindex(coinbase.index)).ffill()


def signal(gap_btc: pd.Series, gap_eth: pd.Series) -> pd.DataFrame:
    """Relative gap (BTC minus ETH), its 5-span EWM, and z-score vs the previous 180 rows."""
    rel = gap_btc - gap_eth
    a = rel.ewm(span=5, adjust=False).mean()
    past = a.shift(1)
    mu = past.rolling(180, min_periods=90).mean()
    sd = past.rolling(180, min_periods=90).std(ddof=0).where(lambda s: s > 0)
    raw = (a - mu) / sd
    z = pd.Series(np.where(np.isfinite(raw), raw, 0.0), index=a.index)
    return pd.DataFrame({"rel": rel, "a": a, "z": z})


def held(z: pd.Series, band: float = 0.25) -> pd.Series:
    """Position in [-1, 1] that jumps to clip(z, -2, 2) / 2 only when it drifts past the band."""
    target = (z.clip(-2, 2) / 2).to_numpy(dtype=float)
    out = np.zeros(len(target))
    h = 0.0
    for i, tg in enumerate(target):
        if abs(h - tg) > band:
            h = tg
        out[i] = h
    return pd.Series(out, index=z.index)


def weights(h: pd.Series) -> dict:
    """Dollar-neutral split: BTC gets +h/2, ETH gets -h/2."""
    return {"BTC": h / 2, "ETH": -h / 2}


def sleeve(close: dict, w: dict, turn_bps: float, funding_bps_h: float) -> pd.Series:
    """Daily excess return; weight decided at close t is held from day t+1."""
    out = pd.Series(0.0, index=close["BTC"].index)
    for c in w:
        r = close[c].pct_change()
        r.iloc[0] = 0.0
        p = w[c].shift(1).fillna(0.0)
        prev = p.shift(1).fillna(0.0)
        cost = (p - prev).abs() * turn_bps * 1e-4
        funding = p.abs() * 24 * funding_bps_h * 1e-4
        out = out + p * r - cost - funding
    return out
