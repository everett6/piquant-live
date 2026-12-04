"""Run PREREG80 once: investor attention from Wikipedia page views, BTC and ETH. Writes results/round80.json."""
from __future__ import annotations

import json
import os

import numpy as np

import auto_discover as AD
import lab
import run_round69 as R69
import strategies80 as S
from run_round66 import COINS, integrity, lock

HERE = os.path.dirname(os.path.abspath(__file__))
VIEWS = os.path.expanduser("~/piquant-data/attention")
ARTICLE = {"BTC": "Bitcoin", "ETH": "Ethereum"}
N_DSR = 1102  # PREREG79's 1101 plus this trial


def evaluate(data: dict) -> dict:
    ctx, days = data["ctx"], data["ctx"]["btc"].index
    w, coins = {}, {}
    for c in COINS:
        v = data["views"][c]
        assert v.index.max() < lab.DISCOVERY_END
        missing = int((~days.isin(v.index)).sum())
        if missing > 5:
            raise SystemExit(f"{c}: {missing} missing days of views")
        w[c] = S.weight(v, days)
        z = S.zscore(S.attention(v)).reindex(days)
        close = (ctx["btc"] if c == "BTC" else ctx["eth"])["c"].reindex(days).ffill()
        lc = np.log(close)
        h = w[c] / 0.5
        coins[c] = {"missing_days": missing, "rank_corr_next": R69.rank_corr(z, close),
                    "corr_z_past7": float(z.corr(lc - lc.shift(7))), "corr_z_trend": float(z.corr(ctx["dual_1x"][c])),
                    "share_long": float((h > 0).mean()), "share_short": float((h < 0).mean()),
                    "share_flat": float((h == 0).mean())}
    return {"prereg": "PREREG80", "n_trials": 948, **R69.judge_sleeve(ctx, w, 80, share_min=0.95, n_dsr=N_DSR),
            "coins": coins}


def load() -> dict:
    views = {c: S.load_views(os.path.join(VIEWS, f"{a}.json")) for c, a in ARTICLE.items()}
    return {"ctx": AD._load_real_market_context(), "views": {c: lock(v) for c, v in views.items()}}


def main() -> None:
    path = os.path.join(HERE, "results", "round80.json")
    if os.path.exists(path):
        raise SystemExit("round80.json exists: PREREG80 runs once")
    data = load()
    integrity(data["ctx"])
    out = evaluate(data)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
