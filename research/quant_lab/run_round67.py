"""Run PREREG67 once: online ridge on 12 weak signals, shrunk to Q42's four clocks. Writes results/round67.json."""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

import feature_store as FS
import lab
import run_round66 as R66
import strategies67 as S
from run_round19 import load_funding
from run_round66 import COINS

HERE = os.path.dirname(os.path.abspath(__file__))
SHUFFLES = 50


def load() -> dict:
    return R66.load() | {"funding": {c: R66.lock(load_funding(f"{c}USDT")) for c in COINS}}


def run_model(data: dict, z: dict, y: dict) -> tuple[dict, dict, dict]:
    f, w, bk = {}, {}, {}
    for c in COINS:
        f[c], w[c] = S.online_ridge(z[c], y[c])
        bk[c] = S.books(data["b6"][c], S.multiplier(f[c], z[c].index))
    return f, w, bk


def sharpe(r: pd.Series) -> float:
    return float(r.mean() / r.std() * np.sqrt(365))


def gain(data: dict, bk: dict) -> float:
    """Spot Sharpe of the candidate minus its own constant-size LINE."""
    b6, sp = R66.scored(data), lab.US_SPOT
    cand = {c: bk[c][1].reindex(b6[c].index) for c in COINS}
    base = {c: bk[c][0].reindex(b6[c].index) for c in COINS}
    line = {c: base[c] * float(cand[c].mean() / base[c].mean()) for c in COINS}
    r = [sharpe(R66.sim(data, h, sp.taker_bps, sp.slip_bps, sp.funding_bps_h)) for h in (cand, line)]
    return r[0] - r[1]


def evaluate(data: dict) -> dict:
    b6 = R66.scored(data)
    assert all(b.index[-1] < lab.DISCOVERY_END for b in data["b6"].values())
    close = {c: data["b6"][c]["c"] for c in COINS}
    z, y = S.signals(close, data["funding"]), {c: S.label(close[c]) for c in COINS}
    f, w, bk = run_model(data, z, y)
    out = R66.judge(data, bk, 67)

    idx = b6["BTC"].index
    fs = {c: pd.Series(f[c], index=z[c].index).reindex(b6[c].index) for c in COINS}
    ys = {c: y[c].reindex(b6[c].index) for c in COINS}
    prod = pd.concat([fs[c] * ys[c] for c in COINS]).dropna()
    block_fy = []
    for _, te in FS.purged_embargoed_splits(len(idx), 5, purge_bars=40, embargo_bars=40):
        block_fy.append(float(prod[(prod.index >= idx[te[40]]) & (prod.index <= idx[te[-1]])].mean()))

    real, fake = gain(data, bk), []
    for seed in range(SHUFFLES):
        rng = np.random.default_rng(seed)
        fake.append(gain(data, run_model(data, {c: S.shuffled_within_year(z[c], rng) for c in COINS}, y)[2]))
    beaten = sum(g < real for g in fake)
    checks = out["checks"]
    checks.pop("PASS")
    checks["10_wzy_4of5"] = sum(x > 0 for x in block_fy) >= 4
    checks["11_shuffle_48of50"] = beaten >= 48
    checks["PASS"] = all(checks.values())

    coins = {}
    for c in COINS:
        ws = pd.DataFrame(w[c], index=z[c].index, columns=z[c].columns).reindex(b6[c].index)
        zs = z[c].reindex(b6[c].index)
        coins[c] = {"mean_abs_f": float(fs[c].abs().mean()), "std_f": float(fs[c].std()),
                    "share_m_below_1": float((fs[c] < 0).mean()), "rank_corr_f_y": float(fs[c].corr(ys[c], method="spearman")),
                    "share_m_below_0.9": float((S.multiplier(fs[c].to_numpy(), fs[c].index) < 0.9).mean()),
                    "weights_by_year": {str(k): v.round(4).to_dict() for k, v in ws.groupby(ws.index.year).mean().iterrows()},
                    "mean_z_y": {k: float((zs[k] * ys[c]).mean()) for k in zs}}
    return {"prereg": "PREREG67", "n_trials": 850, **out, "checks": checks, "mean_wzy_by_block": block_fy,
            "shuffle": {"real_gain": real, "beaten": beaten, "mean": float(np.mean(fake)), "max": float(np.max(fake))},
            "coins": coins}


def main() -> None:
    path = os.path.join(HERE, "results", "round67.json")
    if os.path.exists(path):
        raise SystemExit("round67.json exists: PREREG67 runs once")
    data = load()
    R66.integrity(data["ctx"])
    out = evaluate(data)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
