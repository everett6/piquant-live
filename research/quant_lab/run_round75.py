"""Run PREREG75 once: D3, the halfway rule, vs D2 on BTC, ETH, SOL and 500 simulated Bitcoin price paths.

Real data is cut at lab.DISCOVERY_END on load (run_round73.load). Writes results/round75.json and, only on PASS, D3's
record to internal/trend/regime_record.json.
"""
from __future__ import annotations

import json
import os

import numpy as np

import run_round73 as r73
from run_round74 import GO_RECORD, HORIZONS

HERE = os.path.dirname(os.path.abspath(__file__))
N_TRIALS = 858
N_PATHS, MEAN_BLOCK, SEED = 500, 20, 75
DOWN, UP = np.sqrt(0.8), np.sqrt(1.2)  # halfway, in log price, to the 20% rule's next confirmation


def halfway(c: np.ndarray):
    """D3: D2's phase, flipped on days the close is past halfway from the phase's high (low) to its next turn."""
    turns, d2, conf = r73.twenty_pct(c)
    d3 = d2.copy()
    for (e, ph), a, b in zip(turns, conf, conf[1:] + [len(c)]):
        if ph == r73.BULL:
            ext = np.maximum.accumulate(c[e:b])[a - e:]
            d3[a:b][c[a:b] < ext * DOWN] = r73.BEAR
        else:
            ext = np.minimum.accumulate(c[e:b])[a - e:]
            d3[a:b][c[a:b] > ext * UP] = r73.BULL
    return turns, d2, d3, conf


def window(turns, conf) -> tuple[int, int]:
    return max(turns[0][0] + 1, 199, conf[0]), turns[-1][0]


def bootstrap_index(n_ret: int, n_days: int, rng: np.random.Generator) -> np.ndarray:
    """Stationary block bootstrap (Politis-Romano, circular): row k is the return index for each day of path k."""
    jump = rng.random((N_PATHS, n_days)) < 1 / MEAN_BLOCK
    jump[:, 0] = True
    t = np.arange(n_days)
    last = np.maximum.accumulate(np.where(jump, t, 0), axis=1)
    pos = rng.integers(n_ret, size=(N_PATHS, n_days))
    return (np.take_along_axis(pos, last, axis=1) + t - last) % n_ret


def agree_pair(c: np.ndarray) -> tuple[float, float]:
    turns, d2, d3, conf = halfway(c)
    lab_ = r73.labels(turns, len(c))
    s, e = window(turns, conf)
    sc = slice(s, e + 1)
    return float((d2[sc] == lab_[sc]).mean()), float((d3[sc] == lab_[sc]).mean())


def simulate(r: np.ndarray, idx: np.ndarray) -> dict:
    a = np.array([agree_pair(np.exp(np.concatenate([[0.0], np.cumsum(r[row])]))) for row in idx])
    q = lambda x: [round(float(v), 4) for v in np.percentile(x, [5, 50, 95])]  # noqa: E731
    gain = a[:, 1] - a[:, 0]
    return {"D2_p5_p50_p95": q(a[:, 0]), "D3_p5_p50_p95": q(a[:, 1]), "gain_p5_p50_p95": q(gain),
            "share_D3_above_D2": round(float((gain > 0).mean()), 4), "gains": gain}


def after(c: np.ndarray, det: np.ndarray, first: int) -> dict:
    out = {}
    for name, v in (("BULL", r73.BULL), ("BEAR", r73.BEAR)):
        out[name] = []
        for h in HORIZONS:
            idx = np.arange(first, len(c) - h)
            idx = idx[det[idx] == v]
            out[name].append({"h": h, "up": round(float((c[idx + h] > c[idx]).mean()), 3),
                              "same": round(float((det[idx + h] == v).mean()), 3), "days": int(len(idx))})
    return out


def run(sym: str) -> dict:
    c = r73.load(sym)
    turns, d2, d3, conf = halfway(c)
    lab_ = r73.labels(turns, len(c))
    s, e = window(turns, conf)
    out = {"days": len(c), "scored": [s, e, e - s + 1], "label_turns": len(turns),
           "D2_online_20pct": r73.measure(c, d2, lab_, turns, s, e), "D3_halfway": r73.measure(c, d3, lab_, turns, s, e)}
    for n in (400, 300):
        same = [halfway(c[t - n + 1:t + 1])[2][-1] == d3[t] for t in range(max(s, n - 1), e + 1)]
        out[f"D3_{n}_start_match"] = round(float(np.mean(same)), 4)
    out["D3_after"] = after(c, d3, conf[0])
    return out


def main() -> None:
    res = {"prereg": "PREREG75", "n_trials": N_TRIALS, **{s: run(s) for s in ("BTC", "ETH", "SOL")}}
    c = r73.load("BTC")
    r = np.diff(np.log(c))
    idx = bootstrap_index(len(r), len(r), np.random.default_rng(SEED))
    sim, sim0 = simulate(r, idx), simulate(r - r.mean(), idx)
    real_gain = res["BTC"]["D3_halfway"]["agreement"] - res["BTC"]["D2_online_20pct"]["agreement"]
    sim["real_BTC_gain_percentile"] = round(float((sim["gains"] <= real_gain).mean()), 4)
    del sim["gains"], sim0["gains"]
    res["sim_with_drift"], res["sim_no_drift"] = sim, sim0
    checks = {"1_BTC_ge_0p80": res["BTC"]["D3_halfway"]["agreement"] >= 0.80,
              "2_SOL_ge_0p80": res["SOL"]["D3_halfway"]["agreement"] >= 0.80,
              "3_sim_median_ge_0p80": sim["D3_p5_p50_p95"][1] >= 0.80,
              "3_sim_D3_above_D2_ge_0p95": sim["share_D3_above_D2"] >= 0.95}
    passed = all(checks.values())
    res["checks"], res["pass"] = checks, passed
    res["display"] = "D3" if passed and res["BTC"]["D3_400_start_match"] >= 0.99 else "D2 (unchanged)"
    with open(os.path.join(HERE, "results", "round75.json"), "w") as fh:
        json.dump(res, fh, indent=2)
    if res["display"] == "D3":
        coins = {}
        for sym in ("BTC", "ETH"):
            m = res[sym]["D3_halfway"]
            coins[sym] = {"agreement": m["agreement"], "lag_median_days": m["lag_median"],
                          "false_flips_30d": m["false_flips_30d"], "flips": m["flips"],
                          "warmup_300_match": res[sym]["D3_300_start_match"], "after": res[sym]["D3_after"]}
        with open(GO_RECORD, "w") as fh:
            json.dump({"source": "research/quant_lab/run_round75.py (PREREG75)", "coins": coins}, fh, indent=2)
            fh.write("\n")
    for sym in ("BTC", "ETH", "SOL"):
        x = res[sym]
        print(sym, "scored", x["scored"], "turns", x["label_turns"], "D3 400/300 start match",
              x["D3_400_start_match"], x["D3_300_start_match"])
        for k in ("D2_online_20pct", "D3_halfway"):
            m = x[k]
            print(f"  {k}: agree {m['agreement']} (bull {m['agreement_in_bull']}, bear {m['agreement_in_bear']}) "
                  f"lag median {m['lag_median']} max {m['lag_max']} missed {m['missed']}/{m['turns']} "
                  f"false flips {m['false_flips_30d']}/{m['flips']}")
    print("sim with drift", sim)
    print("sim no drift", sim0)
    print("checks", checks, "PASS" if passed else "FAIL", "display:", res["display"])


if __name__ == "__main__":
    main()
