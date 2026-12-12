"""OpenEvolve target for PREREG86: the trend rule of the main book (Q42). Only the EVOLVE-BLOCK may change.

positions(px) gets daily candles for "BTC" and "ETH" (columns o, h, l, c, v; oldest row first) and returns, per coin,
one position per row in [0, 1]: the share of that coin's trend slot held over the next day, decided at the row's close.
"""
import numpy as np
import pandas as pd  # noqa: F401 - the rule may use it

from strategies35 import coherence_positions
from strategies40 import r3_fastexit_qd_positions


# EVOLVE-BLOCK-START
def positions(px):
    """Drawdown gate + cross-coin confirmation: cut as combined DD grows 6%->20%.
    Softly reduce a coin's slot when the other coin trends against it."""
    cb = px["BTC"]["c"].to_numpy()
    ce = px["ETH"]["c"].to_numpy()
    rb = np.zeros_like(cb); rb[1:] = cb[1:]/cb[:-1]-1
    re = np.zeros_like(ce); re[1:] = ce[1:]/ce[:-1]-1
    r = 0.5*(rb+re)
    cum = np.cumprod(1.0+r)
    dd = (cum - np.maximum.accumulate(cum)) / np.maximum.accumulate(cum)
    ds = np.clip((dd+0.20)/0.14, 0.0, 1.0)
    sm = np.empty(len(ds)); sm[0] = ds[0]; sm[1:] = (ds[1:]+ds[:-1])/2
    k3 = np.ones(3)/3
    rb3 = np.zeros_like(rb); rb3[2:] = np.convolve(rb, k3, "valid")
    re3 = np.zeros_like(re); re3[2:] = np.convolve(re, k3, "valid")
    cf_btc = 0.5 + 0.5*np.sign(re3)
    cf_eth = 0.5 + 0.5*np.sign(rb3)
    co_btc = np.asarray(coherence_positions(px["BTC"],1.0),float)
    fe_btc = np.asarray(r3_fastexit_qd_positions(px["BTC"],1.0),float)
    co_eth = np.asarray(coherence_positions(px["ETH"],1.0),float)
    fe_eth = np.asarray(r3_fastexit_qd_positions(px["ETH"],1.0),float)
    return {"BTC": np.clip(0.5*(co_btc+fe_btc)*sm*cf_btc, 0.0, 1.0),
            "ETH": np.clip(0.5*(co_eth+fe_eth)*sm*cf_eth, 0.0, 1.0)}
# EVOLVE-BLOCK-END
