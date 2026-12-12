"""Run PREREG87's evolution side once. `--cache` builds oe_engine87/cache.pkl for the evaluator (pre-holdout rows only,
the seed's checks; nothing scored). No flag: after OpenEvolve, picks the best program, writes
oe_engine87/best_program.py (when its fitness > 0) and results/round87.json. The verdict comes from paper87.py."""
from __future__ import annotations

import json
import os
import pickle
import sys

import numpy as np

import feature_store as FS
import lab
import paper87 as P
import run_round86 as R86
from run_round86 import SB

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE, LOG = (os.path.join(P.ENGINE, f) for f in ("cache.pkl", "scored.jsonl"))
SEED, CUTS, BASE_TRIALS = 87, 20, 991


def diff_folds(a, b) -> list[float]:
    """Annualised Sharpe of the daily difference a - b on five purged test blocks (first 40 bars dropped)."""
    d = a - b
    return [R86.sharpe(d.iloc[te[40]:te[-1] + 1])
            for _, te in FS.purged_embargoed_splits(len(d), 5, purge_bars=40, embargo_bars=40)]


def fitness(path: str, e: dict) -> dict:
    """PREREG87 fitness: median fold Sharpe of (candidate sleeve - seed sleeve); 0 if a check fails."""
    try:
        pos = R86.checked_positions(path, e["px"], e["cuts"], e["f"])
    except SB.CheckError as exc:
        return {"combined_score": 0.0, "error": str(exc)}
    days = e["seed_ret"].index
    if R86.turnover(pos, e["px"], days) > 2 * R86.turnover(e["seed_pos"], e["px"], days):
        return {"combined_score": 0.0, "error": "turnover above twice the seed's"}
    return {"combined_score": round(float(np.median(diff_folds(P.sleeve(e["px"], pos, e["rate"]), e["seed_ret"]))), 6)}


def build_cache() -> None:
    px, f = P.inputs(lab.DISCOVERY_END)
    cash = P.rate()
    cash = cash[cash.index < lab.DISCOVERY_END]
    days = px["BTC"].index[px["BTC"].index >= P.BOOK_START]
    cuts = list(days[np.sort(np.random.default_rng(SEED).choice(len(days) - 1, CUTS, replace=False))])
    assert max(x.index.max() for x in (*px.values(), f, cash)) < lab.DISCOVERY_END
    assert all(len(x) == len(f) for x in px.values())
    pos = R86.checked_positions(P.SEED_PROGRAM, px, cuts, f)  # the seed must pass every check
    e = {"px": px, "f": f, "rate": cash, "cuts": cuts, "seed_pos": pos, "seed_ret": P.sleeve(px, pos, cash)}
    with open(CACHE, "wb") as fh:
        pickle.dump(e, fh)
    print(f"cache: book days {days[0].date()}..{days[-1].date()} ({len(days)}), {f.shape[1]} features, "
          f"{int(f.notna().all(axis=1).sum())} rows with all features; seed passed checks 1-4")


def main() -> None:
    if "--cache" in sys.argv:
        build_cache()
        return
    path = os.path.join(HERE, "results", "round87.json")
    if os.path.exists(path):
        raise SystemExit("round87.json exists: PREREG87's evolution runs once")
    rows = [json.loads(x) for x in open(LOG, encoding="utf-8")]
    best = max(rows, key=lambda r: r["combined_score"])  # the first of equal scores
    stops: dict[str, int] = {}
    for r in rows:
        if "error" in r:
            stops[r["error"].split(":")[0]] = stops.get(r["error"].split(":")[0], 0) + 1
    out = {"prereg": "PREREG87", "k_scored": len(rows), "n_trials": BASE_TRIALS + len(rows),
           "scores": [round(r["combined_score"], 4) for r in rows], "check_stops": stops,
           "best": {"n": rows.index(best), "fitness": best["combined_score"], "block": SB.block(best["src"])}}
    if best["combined_score"] > 0:
        with open(P.BEST_PROGRAM, "w", encoding="utf-8") as fh:
            fh.write(best["src"])
        out["status"] = "to forward paper (paper87.py); verdict at 90 active days"
    else:
        out["status"] = "FAIL: no program beat the seed; nothing goes to paper"
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps({k: out[k] for k in ("k_scored", "n_trials", "status")}, indent=1), out["best"]["fitness"])


if __name__ == "__main__":
    main()
