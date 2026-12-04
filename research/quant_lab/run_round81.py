"""Run PREREG81 once: Bitcoin intraday momentum, first to last UTC half-hour. Writes results/round81.json."""
from __future__ import annotations

import json
import math
import os

import numpy as np
import pandas as pd

import lab
import strategies81 as S
from run_round66 import lock

HERE = os.path.dirname(os.path.abspath(__file__))
PERIODS = {"D": ("2016-01-01", "2017-12-31"), "C": ("2018-01-01", "2020-12-31"),
           "B": ("2021-01-01", "2022-12-16"), "E": ("2022-12-17", "2025-06-30")}


def tstat(x: np.ndarray) -> float:
    return float(x.mean() / (x.std(ddof=1) / math.sqrt(len(x)))) if len(x) > 1 and x.std() > 0 else 0.0


def summary(t: pd.DataFrame) -> dict:
    n = t["net"].to_numpy()
    return {"trades": int(len(t)), "net_bps": float(n.mean() * 1e4) if len(t) else float("nan"),
            "gross_bps": float(t["gross"].mean() * 1e4) if len(t) else float("nan"),
            "win_rate": float((n > 0).mean()) if len(t) else float("nan"), "t_net": tstat(n)}


def judge(tr: pd.DataFrame) -> dict:
    """PREREG81 pass rules; trades are placed in a period by their UTC day (the index)."""
    day = tr.index.tz_localize(None) if tr.index.tz is not None else tr.index
    per = {k: tr[(day >= a) & (day <= b)] for k, (a, b) in PERIODS.items()}
    pooled = pd.concat(per.values())
    months = pd.period_range(PERIODS["D"][0], PERIODS["E"][1], freq="M")
    mret = (1 + pooled["net"]).groupby(pooled.index.tz_localize(None).to_period("M")).prod().reindex(months, fill_value=1.0) - 1
    geo = float((np.prod(1 + mret) ** (1 / len(mret)) - 1) * 100)
    ps = {k: summary(v) for k, v in per.items()}
    checks = {"1_each_period_positive": all(s["trades"] >= 100 and s["net_bps"] > 0 for s in ps.values()),
              "2_pooled_t_gt_2": tstat(pooled["net"].to_numpy()) > 2, "3_pooled_geo_positive": geo > 0}
    checks["PASS"] = all(checks.values())
    return {"periods": ps, "pooled": summary(pooled) | {"geo_monthly_pct_1x": geo}, "checks": checks}


def describe(tr: pd.DataFrame, daily_close: pd.Series) -> dict:
    """Reported only: OLS of the last-window return on r1, regime split, share long."""
    x, y = tr["r1"].to_numpy(), tr["r_last"].to_numpy()
    b, a = np.polyfit(x, y, 1)
    e = y - a - b * x
    se = math.sqrt(e.var(ddof=2) / ((x - x.mean()) ** 2).sum())
    prev = daily_close.shift(1)
    up = (prev > prev.rolling(50).mean()).reindex(tr.index.floor("D"))
    return {"slope": float(b), "slope_t": float(b / se), "share_long": float((tr["side"] > 0).mean()),
            "up_regime": summary(tr[up.to_numpy() == True]),  # noqa: E712 (NaN is neither)
            "down_regime": summary(tr[up.to_numpy() == False])}  # noqa: E712


def main() -> None:
    path = os.path.join(HERE, "results", "round81.json")
    if os.path.exists(path):
        raise SystemExit("round81.json exists: PREREG81 runs once")
    df = lock(lab.load_candles(since=None))
    tr = S.trades(df[df.index >= pd.Timestamp(PERIODS["D"][0], tz="UTC")])
    out = {"prereg": "PREREG81", "n_trials": 949, **judge(tr), "reported": describe(tr, lab.resample(df, "1D")["c"])}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
