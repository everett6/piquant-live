"""Round-65 (PREREG65): BTC/ETH split inside always-on C1 carry from funding level and velocity, basis counted."""
from __future__ import annotations

import numpy as np
import pandas as pd

import strategies19 as S19


def funding_score(f_day: pd.Series) -> pd.Series:
    def ew(span: int) -> pd.Series:
        return f_day.ewm(span=span, adjust=False).mean()

    return ew(7) + 0.5 * (ew(3) - ew(10))


def target_weight(f_btc: pd.Series, f_eth: pd.Series) -> pd.Series:
    """Target BTC weight at close t; 0.5 until 90 earlier values of the spread exist."""
    s = funding_score(f_btc) - funding_score(f_eth)
    sigma = s.rolling(365, min_periods=90).std().shift(1)
    return (0.5 + 0.25 * np.tanh(s / sigma.where(sigma > 0))).fillna(0.5)


def banded(target: pd.Series, band: float = 0.10) -> pd.Series:
    """Weight decided at close t: moves to the target only when it is more than `band` away. Starts at 0.5."""
    w, out = 0.5, np.empty(len(target))
    for i, x in enumerate(target.to_numpy(float)):
        if abs(x - w) > band:
            w = x
        out[i] = w
    return pd.Series(out, index=target.index)


def basis_return(basis: pd.Series) -> pd.Series:
    """Daily P&L of long spot / short perp from the change of the perp-spot gap, per unit of coin equity."""
    return -S19.N_PER_E * basis.ffill().diff().fillna(0.0)


def carry_book(r_btc: pd.Series, r_eth: pd.Series, w: pd.Series, costs: S19.Costs, move_mult: float = 1.0) -> pd.Series:
    """Daily carry return with the BTC weight w[t] decided at close t and held over t+1. A move is paid on the day
    the new weight starts."""
    held = w.shift(1).fillna(0.5)
    move = held.diff().abs().fillna(0.0)
    cost = 2.0 * move * S19.N_PER_E * (costs.spot + costs.perp) * move_mult
    return held * r_btc + (1.0 - held) * r_eth - cost
