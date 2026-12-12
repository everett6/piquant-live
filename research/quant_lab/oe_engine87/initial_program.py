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
    """Today's rule (ignores f): half the coherence book plus half the fast-exit book, per coin, at most 1x."""
    return {c: 0.5 * (np.asarray(coherence_positions(df, lev=1.0), dtype=float)
                      + np.asarray(r3_fastexit_qd_positions(df, lev=1.0), dtype=float))
            for c, df in px.items()}
# EVOLVE-BLOCK-END
