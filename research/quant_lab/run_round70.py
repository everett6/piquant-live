"""Run PREREG70 once: jump asymmetry that the price move does not explain. Writes results/round70.json."""
from __future__ import annotations

import json
import os

import auto_discover as AD
import lab
import run_round69 as R69
import strategies70 as S
from run_round66 import COINS, integrity, lock

HERE = os.path.dirname(os.path.abspath(__file__))


def evaluate(data: dict) -> dict:
    ctx, days = data["ctx"], data["ctx"]["btc"].index
    assert all(m.index.max() < lab.DISCOVERY_END for m in data["m1"].values())
    w, coins = {}, {}
    for c in COINS:
        close = lab.resample(data["m1"][c], "1D")["c"]
        sig = S.rsj_signal(close, S.daily_semivar(data["m1"][c]))
        w[c] = (0.5 * S.held(sig["z"])).reindex(days).ffill().fillna(0.0)
        s = sig.reindex(days)
        coins[c] = {"rank_corr_next": R69.rank_corr(s["z"], close.reindex(days)), "corr_z_x": float(s["z"].corr(s["x"])),
                    "corr_z_rsj": float(s["z"].corr(s["RSJ"])), "corr_z_trend": float(s["z"].corr(ctx["dual_1x"][c]))}
    return {"prereg": "PREREG70", "n_trials": 853, **R69.judge_sleeve(ctx, w, 70), "coins": coins}


def load() -> dict:
    return {"ctx": AD._load_real_market_context(),
            "m1": {c: lock(lab.load_candles(product=f"{c}-USD", since=None)) for c in COINS}}


def main() -> None:
    path = os.path.join(HERE, "results", "round70.json")
    if os.path.exists(path):
        raise SystemExit("round70.json exists: PREREG70 runs once")
    data = load()
    integrity(data["ctx"])
    out = evaluate(data)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
