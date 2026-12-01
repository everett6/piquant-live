"""Run PREREG68 once: cost-derived no-trade band on Q42's positions vs a constant-size book. Writes results/round68.json."""
from __future__ import annotations

import json
import os

import numpy as np

import auto_discover as AD
import feature_store as FS
import lab
import strategies64 as S64
import strategies68 as S
from run_round66 import COINS, KEYS, integrity, q42_daily

HERE = os.path.dirname(os.path.abspath(__file__))
N_DSR = 1006
REAL = {str(b): lab.Costs(f"spot-{b}", taker_bps=b - 1.0, slip_bps=1.0, funding_bps_h=0.0, can_short=False) for b in (50, 90)}
LEVELS = {"3": lab.US_SPOT, **REAL, "futures": lab.US_FUTURES, "stress": lab.US_FUTURES_STRESS}


def evaluate(data: dict) -> dict:
    ctx = data["ctx"]
    days, n = ctx["btc"].index, len(ctx["btc"])
    assert days[-1] < lab.DISCOVERY_END
    t = {c: ctx["dual_1x"][c].reindex(days) for c in COINS}
    assert not any(x.isna().any() for x in t.values())
    close = {"BTC": ctx["btc"]["c"], "ETH": ctx["eth"]["c"].reindex(days)}

    def met(r):
        m = ctx["extended_metrics"](r, ctx["reg"])
        return {k: float(m[k]) for k in KEYS} | {"dsr": float(lab.deflated_sharpe(r, N_DSR)), "by_year_pct": {
            str(y): float(((1 + g).prod() - 1) * 100) for y, g in r.groupby(r.index.year)}}

    ret, res, coins = {}, {}, {}
    for lvl, cost in LEVELS.items():
        cx = {**ctx, "c1_base": ctx["c1_stress"]} if lvl == "stress" else ctx
        b = {c: S.band_width(t[c], close[c], (cost.taker_bps + cost.slip_bps) * 1e-4) for c in COINS}
        h = {c: S.hold(t[c], b[c]) for c in COINS}
        pos = {"Q42": t, "CAND": h, "LINE": {c: t[c] * float(h[c].mean() / t[c].mean()) for c in COINS},
               "DELAY": {c: h[c].shift(1).fillna(0.0) for c in COINS}}
        ret[lvl] = {k: q42_daily(cx, cost, p) for k, p in pos.items()}
        turn = {k: float(sum(p[c].diff().abs().sum() for c in COINS) / (n / 365.25)) for k, p in pos.items()}
        res[lvl] = {k: met(r) | {"turnover_per_year": turn[k]} for k, r in ret[lvl].items()}
        coins[lvl] = {c: {"mean_b": float(b[c].mean()), "max_b": float(b[c].max()),
                          "share_days_off_target": float(((h[c] - t[c]).abs() > 1e-12).mean()),
                          "line_const": float(h[c].mean() / t[c].mean())} for c in COINS}

    def sharpe(r):
        return float(r.mean() / r.std() * np.sqrt(365))
    r90 = ret["90"]
    blocks = [sharpe(r90["CAND"].iloc[te[10:]]) - sharpe(r90["LINE"].iloc[te[10:]])
              for _, te in FS.purged_embargoed_splits(n, 5, purge_bars=10, embargo_bars=10)]
    boot = {k: S64.bootstrap_share(r90["CAND"], r90[k], seed=68) for k in ("Q42", "LINE")}
    real = [res[x] for x in ("50", "90")]
    checks = {
        "1_sharpe": all(x["CAND"]["sharpe"] >= x[k]["sharpe"] + 0.05 for x in real for k in ("Q42", "LINE")),
        "2_geo": all(x["CAND"]["geo_monthly_pct"] >= x["Q42"]["geo_monthly_pct"] for x in real),
        "3_dd": all(x["CAND"]["max_dd_pct"] >= x["Q42"]["max_dd_pct"] for x in real),
        "4_stress": res["stress"]["CAND"]["geo_monthly_pct"] >= res["stress"]["Q42"]["geo_monthly_pct"],
        "5_cheap": res["3"]["CAND"]["sharpe"] >= res["3"]["Q42"]["sharpe"] - 0.02,
        "6_blocks_4of5": sum(x > 0 for x in blocks) >= 4,
        "7_bootstrap_98.3": all(x >= 0.983 for x in boot.values()),
        "8_turnover": res["90"]["CAND"]["turnover_per_year"] <= 0.80 * res["90"]["LINE"]["turnover_per_year"],
        "9_delay": res["90"]["DELAY"]["sharpe"] >= res["90"]["CAND"]["sharpe"] - 0.15}
    checks = {k: bool(v) for k, v in checks.items()}
    checks["PASS"] = all(checks.values())
    return {"prereg": "PREREG68", "n_trials": 851, "n_dsr": N_DSR, "window": [str(days[0].date()), str(days[-1].date())],
            "checks": checks, "results": res, "block_sharpe_diff_90": blocks, "bootstrap_share_90": boot, "coins": coins}


def load() -> dict:
    return {"ctx": AD._load_real_market_context()}


def main() -> None:
    path = os.path.join(HERE, "results", "round68.json")
    if os.path.exists(path):
        raise SystemExit("round68.json exists: PREREG68 runs once")
    data = load()
    integrity(data["ctx"])
    out = evaluate(data)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
