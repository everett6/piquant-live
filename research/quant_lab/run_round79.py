"""Run PREREG79 once: turn-of-the-month long sleeve, BTC and ETH. Writes results/round79.json."""
from __future__ import annotations

import json
import os

import auto_discover as AD
import lab
import run_round69 as R69
import strategies79 as S
from run_round66 import COINS, integrity, lock

HERE = os.path.dirname(os.path.abspath(__file__))
N_DSR = 1101  # Pi discovery count 1008 on 2026-12-03 (854 registered trials in it) + 93 registered since (947 - 854)


def evaluate(data: dict) -> dict:
    ctx, close = data["ctx"], data["close"]
    days = ctx["btc"].index
    assert all(s.index.max() < lab.DISCOVERY_END for s in close.values())
    w = {c: S.tom_weights(days) for c in COINS}
    desc = {c: {"scored": S.in_out(close[c][close[c].index >= days[0]]), "all": S.in_out(close[c])} for c in COINS}
    return {"prereg": "PREREG79", "n_trials": 947, **R69.judge_sleeve(ctx, w, 79, share_min=0.95, n_dsr=N_DSR),
            "in_out": desc}


def load() -> dict:
    close = {c: lock(lab.resample(lock(lab.load_candles(product=f"{c}-USD", since=None)), "1D"))["c"] for c in COINS}
    return {"ctx": AD._load_real_market_context(), "close": close}


def main() -> None:
    path = os.path.join(HERE, "results", "round79.json")
    if os.path.exists(path):
        raise SystemExit("round79.json exists: PREREG79 runs once")
    data = load()
    integrity(data["ctx"])
    out = evaluate(data)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
