"""Run PREREG77 once: Q51 and BTC buy-and-hold at Binance.US fees through the owner's $100 -> $500 -> $1,000 plan.

Reported only (0 trials). Reuses run_round76: the live Go trend code via trendreplay (which refuses data from
lab.DISCOVERY_END on), its metrics and its plan rule. Writes results/round77.json.
"""
import json
import os
import subprocess
import tempfile

import pandas as pd

import lab
import run_round76 as R76

COSTS = {"BNUS": (2.0, 2.0), "BNUS_STRESS": (2.0, 8.0)}  # (fee, slip) bps one way
NAMES = ("Q51_btc_eth_sol_volparity_spot", "BH")


def report(ret: pd.Series, fee: float, need_profit: bool = False) -> dict:
    assert ret.index.max() < lab.DISCOVERY_END
    m = R76.metrics(ret)
    m["y2022_pct"] = R76.total(R76.window(ret, "2022-01-01", "2022-12-31"))
    m["blocks_pct"] = [R76.total(R76.window(ret, a, b)) for a, b in R76.BLOCKS]
    m["plan"] = R76.plan_summary(ret, ret, seed=77, fee=fee, need_profit=need_profit)
    return m


def main(prereg: str = "PREREG77", need_profit: bool = False) -> None:
    R76.COSTS.update(COSTS)
    cal = pd.date_range(*R76.SEL, freq="D", tz="UTC")
    out: dict = {"prereg": prereg, "trials_charged": 0, "window": R76.SEL, "costs_bps": COSTS, "need_profit": need_profit}
    with tempfile.TemporaryDirectory() as tmp:
        binary = os.path.join(tmp, "trendreplay")
        subprocess.run(["go", "build", "-o", binary, "./research/quant_lab/trendreplay"], cwd=R76.ROOT, check=True)
        for level, (fee, slip) in COSTS.items():
            leds = R76.go_replay(binary, *R76.SEL, level, tmp)
            out[level] = {n: report(R76.go_series(leds[n])[0].reindex(cal).fillna(0), (fee + slip) * 1e-4, need_profit)
                          for n in NAMES}
    with open(os.path.join(R76.HERE, "results", f"round{prereg[6:]}.json"), "w") as f:
        json.dump(out, f, indent=1, default=float)
    for level in COSTS:
        for n in NAMES:
            m, p = out[level][n], out[level][n]["plan"]
            print(f"{level:12s} {n[:3]} growth {m['cagr_pct']:+.1f}%/yr dd {m['max_dd_pct']:.1f}% sharpe {m['sharpe']:.2f} "
                  f"2022 {m['y2022_pct']:+.1f}% | plan rolling {p['rolling']} | boot {p['bootstrap']}")


if __name__ == "__main__":
    main()
