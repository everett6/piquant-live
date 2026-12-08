"""Run PREREG84 once: big traders against the crowd on Binance perpetual positioning. Writes results/round84.json.

`--fetch` only downloads the archive files (up to 2025-06-30); it reads nothing and charges no trial.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

import auto_discover as AD
import lab
import run_round69 as R69
import strategies84 as S
from run_round66 import COINS, integrity, lock
from strategies80 import zscore

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.expanduser("~/piquant-data/positioning")
SYMS = {"BTC": "BTCUSDT", "ETH": "ETHUSDT"}
FIRST = {"BTC": "2020-09-01", "ETH": "2021-12-01"}
LAST = pd.Timestamp("2025-06-30", tz="UTC")
URL = "https://data.binance.vision/data/futures/um/daily/metrics/{s}/{name}"
N_DSR = 1106  # PREREG82's 1104, plus PREREG83 and this trial
MAX_MISSING = 20


def fetch() -> None:
    jobs = []
    for c, s in SYMS.items():
        os.makedirs(os.path.join(DATA, s), exist_ok=True)
        for d in pd.date_range(FIRST[c], LAST.tz_localize(None), freq="D"):
            name = f"{s}-metrics-{d.date()}.zip"
            path = os.path.join(DATA, s, name)
            if not os.path.exists(path):
                jobs.append((URL.format(s=s, name=name), path))

    def get(job: tuple[str, str]) -> None:
        url, path = job
        urllib.request.urlretrieve(url, path + ".part")
        os.replace(path + ".part", path)

    with ThreadPoolExecutor(8) as ex:
        list(ex.map(get, jobs))
    print(f"fetched {len(jobs)} files")


def evaluate(data: dict) -> dict:
    ctx, days = data["ctx"], data["ctx"]["btc"].index
    lg = {}
    for c in COINS:
        legs, missing = S.legs(data["rows"][c], days[-1])
        assert legs.index.max() < lab.DISCOVERY_END
        lg[c] = (legs, missing)
    start = S.first_scored_day(lg["BTC"][0]["top"] - lg["BTC"][0]["crowd"])
    scored = days >= start
    w, coins = {}, {}
    for c in COINS:
        legs, missing = lg[c]
        n_miss = int(missing[missing.index >= start].sum())
        if n_miss > MAX_MISSING:
            raise SystemExit(f"{c}: {n_miss} missing days in the scored window")
        d = legs["top"] - legs["crowd"]
        w[c] = S.weight(d, days)
        close = (ctx["btc"] if c == "BTC" else ctx["eth"])["c"].reindex(days).ffill()[scored]
        z = {k: zscore(S.smooth(x)).reindex(days)[scored] for k, x in
             (("signal", d), ("top_leg", legs["top"]), ("crowd_leg", legs["crowd"]))}
        lc = np.log(close)
        h = w[c][scored] / 0.5
        coins[c] = {"missing_days": n_miss, "first_signal_day": str(z["signal"].ne(0).idxmax().date()),
                    "rank_corr_next": {k: R69.rank_corr(x, close) for k, x in z.items()},
                    "corr_z_past7": float(z["signal"].corr(lc - lc.shift(7))),
                    "corr_z_trend": float(z["signal"].corr(ctx["dual_1x"][c].reindex(days)[scored])),
                    "share_long": float((h > 0).mean()), "share_short": float((h < 0).mean()),
                    "share_flat": float((h == 0).mean())}
    return {"prereg": "PREREG84", "n_trials": 952, "scored_from": str(start.date()),
            **R69.judge_sleeve(ctx, w, 84, share_min=0.95, n_dsr=N_DSR, start=start), "coins": coins}


def load() -> dict:
    rows = {c: lock(S.load_metrics(os.path.join(DATA, s))) for c, s in SYMS.items()}
    return {"ctx": AD._load_real_market_context(), "rows": rows}


def main() -> None:
    if "--fetch" in sys.argv:
        fetch()
        return
    path = os.path.join(HERE, "results", "round84.json")
    if os.path.exists(path):
        raise SystemExit("round84.json exists: PREREG84 runs once")
    data = load()
    integrity(data["ctx"])
    out = evaluate(data)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
