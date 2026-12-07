import numpy as np
import pandas as pd

import score_prereg83 as S


def test_pool_keeps_window_sources_and_drops_known_ids():
    ts = pd.to_datetime(["2024-06-30 23:59", "2024-07-01 00:00", "2024-08-01 00:00", "2024-08-01 00:00", "2025-06-30 23:59",
                         "2025-07-01 00:00", "2024-09-01 00:00", "2024-09-02 00:00"], utc=True)
    lab = pd.DataFrame({"ts": ts, "title": list("abcdefgh"), "title_key": ["k0", "k1", "k2", "k2", "k4", "k5", "k6", "k7"],
                        "source": ["coindesk"] * 6 + ["katelabs", "coindesk"], "split": ["val"] * 8})
    p = S.pool(lab, teacher_ids={S.headline_id("k4")}, l1_ids={S.headline_id("k7")})
    assert p["title_key"].tolist() == ["k1", "k2"]


def test_num_rejects_non_numbers_and_clips():
    assert S.num({"direction": -3}, "direction", -1, 1) == -1
    assert np.isnan(S.num({"direction": "down"}, "direction", -1, 1))
    assert np.isnan(S.num({"direction": True}, "direction", -1, 1))
    assert np.isnan(S.num(None, "direction", -1, 1))
