"""OpenEvolve target for PREREG87: the trend rule, now with features. Only the EVOLVE-BLOCK may change.

positions(px, f) gets daily candles for "BTC" and "ETH" (columns o, h, l, c, v; oldest row first; ETH on BTC's rows)
and f, the 29 daily discovery features on the same rows. It returns, per coin, one position per row in [0, 1]: the
share of that coin's trend slot held over the next day, decided at the row's close.
"""
import numpy as np
import pandas as pd  # noqa: F401 - the rule may use it

from strategies35 import coherence_positions
from strategies40 import r3_fastexit_qd_positions


# EVOLVE-BLOCK-START
def positions(px, f):
    """Base book: de-risk in downtrends/high vol, add slight tilt in uptrends/low vol."""
    out = {}
    for c, df in px.items():
        p = "btc" if c == "BTC" else "eth"
        b = 0.5*(np.asarray(coherence_positions(df,lev=1.0),dtype=float)+np.asarray(r3_fastexit_qd_positions(df,lev=1.0),dtype=float))
        r = np.nan_to_num(f[p+"_ret21"].to_numpy(dtype=float),nan=0)
        v = np.nan_to_num(f[p+"_vol20_ann"].to_numpy(dtype=float),nan=0)
        cut = 0.1*np.clip(-r,0,1)*np.clip(v-0.7,0,1)
        add = 0.02*np.clip(r,0,1)*np.clip(1-v,0,1)
        out[c] = np.clip(b-cut+add,0,1)
    return out
# EVOLVE-BLOCK-END
