import os

import pytest

# Tests that replay the real daily candles only run where the recorder's archive exists (not on CI runners).
needs_daily_csv = pytest.mark.skipif(
    not os.path.exists(os.path.expanduser("~/piquant-collect/daily_csv/BTC-USD_1D.csv")),
    reason="needs ~/piquant-collect/daily_csv (real candles, not in the repo)",
)
