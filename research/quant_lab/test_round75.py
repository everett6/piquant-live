import numpy as np

import run_round75 as r75


def test_halfway_flips_past_the_midpoint_only():
    # BULL from 100 (confirmed at 121), high 150: 135 is 10.0% down (stays BULL), 133 is 11.3% down (past sqrt(0.8)).
    # BEAR confirmed at 119 (20% below 150): 125 is 5% up, 131 is 10.1% up (past sqrt(1.2) = 9.5%).
    c = np.array([100, 110, 121, 150, 135, 133, 140, 119, 125, 131], float)
    _, d2, d3, _ = r75.halfway(c)
    assert d2.tolist() == [0, 0, 1, 1, 1, 1, 1, -1, -1, -1]
    assert d3.tolist() == [0, 0, 1, 1, 1, -1, 1, -1, -1, 1]


def test_bootstrap_keeps_blocks():
    idx = r75.bootstrap_index(1000, 2000, np.random.default_rng(1))
    assert idx.shape == (r75.N_PATHS, 2000) and idx.min() >= 0 and idx.max() < 1000
    cont = (np.diff(idx, axis=1) % 1000 == 1).mean()
    assert 0.93 < cont < 0.97  # a new block starts on about 1 day in MEAN_BLOCK
