"""Run PREREG73 once: causal bull/bear detectors (SMA50/200 cross, online 20% rule) vs hindsight 20% periods.

Data is cut at lab.DISCOVERY_END on load. Writes results/round73.json.
"""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

import lab
from run_round51 import _load_daily_csv

HERE = os.path.dirname(os.path.abspath(__file__))
N_TRIALS = 857
BULL, BEAR, NONE = 1, -1, 0


def load(sym: str) -> np.ndarray:
    df = _load_daily_csv(f"~/piquant-collect/daily_csv/{sym}-USD_1D.csv")
    df = df[df.index < lab.DISCOVERY_END]
    assert df.index.max() < lab.DISCOVERY_END
    full = pd.date_range(df.index[0], df.index[-1], freq="D")
    assert len(full) - len(df) <= 3, f"{sym}: {len(full) - len(df)} missing days"  # ETH lacks 2 days in May 2016
    return df["c"].reindex(full).ffill().to_numpy(float)


def twenty_pct(c: np.ndarray):
    """The +/-20% rule. Returns (turns as (extremum index, new phase), online state per day, confirmation days)."""
    turns, state, conf = [], np.zeros(len(c), int), []
    phase, hi, lo = NONE, 0, 0
    for t in range(len(c)):
        if phase != BEAR and c[t] > c[hi]:
            hi = t
        if phase != BULL and c[t] < c[lo]:
            lo = t
        if phase != BEAR and c[t] <= 0.8 * c[hi]:
            turns.append((hi, BEAR))
            conf.append(t)
            phase, lo = BEAR, hi + int(np.argmin(c[hi:t + 1]))
        elif phase != BULL and c[t] >= 1.2 * c[lo]:
            turns.append((lo, BULL))
            conf.append(t)
            phase, hi = BULL, lo + int(np.argmax(c[lo:t + 1]))
        state[t] = phase
    return turns, state, conf


def sma_cross(c: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    s = pd.Series(c)
    s50, s200 = s.rolling(50).mean().to_numpy(), s.rolling(200).mean().to_numpy()
    two = np.where(np.isnan(s200), NONE, np.where(s50 > s200, BULL, BEAR))
    three = np.where((two == BULL) & (c > s50), BULL, np.where((two == BEAR) & (c < s50), BEAR, NONE))
    three[np.isnan(s200)] = NONE
    return two, three


def labels(turns, n: int) -> np.ndarray:
    lab_ = np.zeros(n, int)
    for (e, ph), (e2, _) in zip(turns, turns[1:]):
        lab_[e + 1:e2 + 1] = ph
    return lab_


def measure(c: np.ndarray, det: np.ndarray, lab_: np.ndarray, turns, start: int, end: int) -> dict:
    sc = np.arange(start, end + 1)
    agree = float((det[sc] == lab_[sc]).mean())
    lags, missed = [], 0
    for (e, ph), (e2, _) in zip(turns, turns[1:]):
        if e < start:
            continue
        hit = np.nonzero(det[e:e2 + 1] == ph)[0]
        if len(hit):
            lags.append(int(hit[0]))
        else:
            lags.append(e2 - e)
            missed += 1
    flips = [t for t in range(start + 1, end + 1) if det[t] != det[t - 1]]
    false = sum(1 for t in flips if (det[t:t + 31] == det[t - 1]).any())
    fwd = {}
    for name, v in (("BULL", BULL), ("BEAR", BEAR)):
        idx = sc[(det[sc] == v) & (sc + 20 < len(c))]
        r = c[idx + 20] / c[idx] - 1
        fwd[name] = {"days": int(len(idx)), "mean_pct": round(float(r.mean() * 100), 2) if len(r) else None,
                     "median_pct": round(float(np.median(r) * 100), 2) if len(r) else None,
                     "share_up": round(float((r > 0).mean()), 3) if len(r) else None}
    return {
        "agreement": round(agree, 4),
        "agreement_in_bull": round(float((det[sc][lab_[sc] == BULL] == BULL).mean()), 4),
        "agreement_in_bear": round(float((det[sc][lab_[sc] == BEAR] == BEAR).mean()), 4),
        "turns": len(lags), "missed": missed,
        "lag_median": float(np.median(lags)), "lag_mean": round(float(np.mean(lags)), 1), "lag_max": int(max(lags)),
        "lags": lags, "flips": len(flips), "false_flips_30d": false, "fwd20": fwd,
    }


def run(sym: str) -> dict:
    c = load(sym)
    turns, d2, conf = twenty_pct(c)
    d1, d1_3 = sma_cross(c)
    lab_ = labels(turns, len(c))
    start = max(turns[0][0] + 1, 199, conf[0])
    end = turns[-1][0]
    out = {"days": len(c), "scored": [start, end, end - start + 1], "label_turns": len(turns),
           "D1_sma_cross": measure(c, d1, lab_, turns, start, end),
           "D2_online_20pct": measure(c, d2, lab_, turns, start, end)}
    cov = d1_3[start:end + 1] != NONE
    out["D1_3state"] = {"coverage": round(float(cov.mean()), 4),
                        "agreement_when_labelled": round(float((d1_3[start:end + 1][cov] == lab_[start:end + 1][cov]).mean()), 4)}
    same = [twenty_pct(c[t - 399:t + 1])[1][-1] == d2[t] for t in range(max(start, 399), end + 1)]
    out["D2_400_start_match"] = round(float(np.mean(same)), 4)
    return out


def main() -> None:
    res = {"prereg": "PREREG73", "n_trials": N_TRIALS, "BTC": run("BTC"), "ETH": run("ETH")}
    b = res["BTC"]
    checks = {}
    for k in ("D1_sma_cross", "D2_online_20pct"):
        checks[k] = {"1_agreement_ge_0p85": b[k]["agreement"] >= 0.85, "2_median_lag_le_30": b[k]["lag_median"] <= 30}
    passed = [k for k in checks if all(checks[k].values())]
    if "D2_online_20pct" in passed and b["D2_400_start_match"] < 0.99:
        passed.remove("D2_online_20pct")
    res["checks"], res["passed_for_display"] = checks, passed
    res["display"] = max(passed, key=lambda k: b[k]["agreement"]) if passed else "facts only"
    with open(os.path.join(HERE, "results", "round73.json"), "w") as fh:
        json.dump(res, fh, indent=2)
    for sym in ("BTC", "ETH"):
        r = res[sym]
        print(sym, "scored", r["scored"], "turns", r["label_turns"], "D2 400-start match", r["D2_400_start_match"],
              "D1 3-state", r["D1_3state"])
        for k in ("D1_sma_cross", "D2_online_20pct"):
            m = r[k]
            print(f"  {k}: agree {m['agreement']} (bull {m['agreement_in_bull']}, bear {m['agreement_in_bear']}) "
                  f"lag median {m['lag_median']} mean {m['lag_mean']} max {m['lag_max']} missed {m['missed']}/{m['turns']} "
                  f"false flips {m['false_flips_30d']}/{m['flips']} fwd20 {m['fwd20']}")
    print("checks", checks, "display:", res["display"])


if __name__ == "__main__":
    main()
