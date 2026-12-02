"""Run PREREG74 once: what followed the 20% rule (PREREG73 D2) saying BULL or BEAR, at 1/7/30/90 days.

Discovery data only (run_round73.load cuts at lab.DISCOVERY_END). Writes results/round74.json and the same record to
internal/trend/regime_record.json, which the Go display embeds.
"""
from __future__ import annotations

import json
import os

import numpy as np

import run_round73 as r73

HERE = os.path.dirname(os.path.abspath(__file__))
HORIZONS = (1, 7, 30, 90)
GO_RECORD = os.path.join(HERE, "..", "..", "internal", "trend", "regime_record.json")


def record(sym: str, r73_res: dict) -> dict:
    c = r73.load(sym)
    _, d2, conf = r73.twenty_pct(c)
    first = conf[0]
    after = {}
    for name, v in (("BULL", r73.BULL), ("BEAR", r73.BEAR)):
        after[name] = []
        for h in HORIZONS:
            idx = np.arange(first, len(c) - h)
            idx = idx[d2[idx] == v]
            after[name].append({"h": h, "up": round(float((c[idx + h] > c[idx]).mean()), 3),
                                "same": round(float((d2[idx + h] == v).mean()), 3), "days": int(len(idx))})
    warm = [r73.twenty_pct(c[t - 299:t + 1])[1][-1] == d2[t] for t in range(max(first, 299), len(c))]
    m = r73_res[sym]["D2_online_20pct"]
    return {"agreement": m["agreement"], "lag_median_days": m["lag_median"], "false_flips_30d": m["false_flips_30d"],
            "flips": m["flips"], "warmup_300_match": round(float(np.mean(warm)), 4), "after": after}


def main() -> None:
    with open(os.path.join(HERE, "results", "round73.json")) as fh:
        r73_res = json.load(fh)
    res = {"prereg": "PREREG74", "source": "daily closes to 2025-06-30 (PREREG73/74)",
           "coins": {s: record(s, r73_res) for s in ("BTC", "ETH")}}
    for path in (os.path.join(HERE, "results", "round74.json"), GO_RECORD):
        with open(path, "w") as fh:
            json.dump(res, fh, indent=2)
            fh.write("\n")
    for s, r in res["coins"].items():
        print(s, "warm-up 300 match", r["warmup_300_match"])
        for st, rows in r["after"].items():
            print(f"  after {st}: " + " | ".join(f"{x['h']}d up {x['up']:.0%} same {x['same']:.0%} n {x['days']}"
                                                  for x in rows))


if __name__ == "__main__":
    main()
