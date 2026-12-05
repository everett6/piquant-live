"""Run PREREG82 once: QD on a volatility clock inside Q42, vs Q42, LINE and DELAY. Writes results/round82.json."""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

import auto_discover as AD
import feature_store as FS
import lab
import strategies35 as S35
import strategies40 as S40
import strategies64 as S64
import strategies82 as S
from run_round66 import COINS, KEYS, integrity, q42_daily
from run_round68 import LEVELS

HERE = os.path.dirname(os.path.abspath(__file__))
N_DSR, PLACEBOS, SEED = 1104, 200, 82


def evaluate(data: dict, placebos: int = PLACEBOS) -> dict:
    ctx, full = data["ctx"], data["full"]
    days, n = ctx["btc"].index, len(ctx["btc"])
    assert days[-1] < lab.DISCOVERY_END and all(f.index[-1] < lab.DISCOVERY_END for f in full.values())
    close = {c: full[c]["c"].to_numpy(dtype=float) for c in COINS}
    r3 = {c: S40.r3_fastexit_qd_positions(full[c], lev=1.0) for c in COINS}
    t = {c: ctx["dual_1x"][c].reindex(days) for c in COINS}
    for c in COINS:  # the frames are Q42's own, and speed 1 is calendar QD
        qd = S35.coherence_positions(full[c], lev=1.0)
        assert np.allclose(S.qd_clock(close[c], np.ones(len(qd))), qd, atol=1e-12, rtol=0)
        mine = pd.Series(0.5 * (qd + r3[c]), index=full[c].index).reindex(days).fillna(0.0)
        assert np.allclose(mine, t[c], atol=1e-12, rtol=0), c
    speed = {c: S.speed(full[c]) for c in COINS}

    def cand(sp: dict) -> dict:
        return {c: pd.Series(0.5 * (S.qd_clock(close[c], sp[c]) + r3[c]), index=full[c].index).reindex(days).fillna(0.0)
                for c in COINS}

    def sharpe(r: pd.Series) -> float:
        return float(r.mean() / r.std() * np.sqrt(365))

    def met(r: pd.Series) -> dict:
        m = ctx["extended_metrics"](r, ctx["reg"])
        return {k: float(m[k]) for k in KEYS} | {"dsr": float(lab.deflated_sharpe(r, N_DSR)), "by_year_pct": {
            str(y): float(((1 + g).prod() - 1) * 100) for y, g in r.groupby(r.index.year)}}

    h = cand(speed)
    pos = {"Q42": t, "CAND": h, "LINE": {c: t[c] * float(h[c].mean() / t[c].mean()) for c in COINS},
           "DELAY": {c: h[c].shift(1).fillna(0.0) for c in COINS}}
    ret, res = {}, {}
    for lvl, cost in LEVELS.items():
        cx = {**ctx, "c1_base": ctx["c1_stress"]} if lvl == "stress" else ctx
        ret[lvl] = {k: q42_daily(cx, cost, p) for k, p in pos.items()}
        turn = {k: float(sum(p[c].diff().abs().sum() for c in COINS) / (n / 365.25)) for k, p in pos.items()}
        res[lvl] = {k: met(r) | {"turnover_per_year": turn[k]} for k, r in ret[lvl].items()}

    r90 = ret["90"]
    blocks = [sharpe(r90["CAND"].iloc[te[10:]]) - sharpe(r90["LINE"].iloc[te[10:]])
              for _, te in FS.purged_embargoed_splits(n, 5, purge_bars=10, embargo_bars=10)]
    boot = {k: S64.bootstrap_share(r90["CAND"], r90[k], seed=SEED) for k in ("Q42", "LINE")}
    lags = {c: np.linspace(60, len(close[c]) - 60, placebos).round().astype(int) for c in COINS}
    plac = np.array([sharpe(q42_daily(ctx, LEVELS["90"], cand({c: np.roll(speed[c], lags[c][i]) for c in COINS})))
                     for i in range(placebos)])
    plac_share = float((plac < sharpe(r90["CAND"])).mean())

    real = [res["50"], res["90"]]
    checks = {
        "1_sharpe": all(x["CAND"]["sharpe"] >= x[k]["sharpe"] + 0.05 for x in real for k in ("Q42", "LINE")),
        "2_geo": all(x["CAND"]["geo_monthly_pct"] >= x["Q42"]["geo_monthly_pct"] for x in real),
        "3_dd": all(x["CAND"]["max_dd_pct"] >= x["Q42"]["max_dd_pct"] for x in real),
        "4_stress": res["stress"]["CAND"]["geo_monthly_pct"] >= res["stress"]["Q42"]["geo_monthly_pct"],
        "5_cheap": res["3"]["CAND"]["sharpe"] >= res["3"]["Q42"]["sharpe"],
        "6_blocks_4of5": sum(x > 0 for x in blocks) >= 4,
        "7_bootstrap_95": all(x >= 0.95 for x in boot.values()),
        "8_placebo_95": plac_share >= 0.95,
        "9_delay": res["90"]["DELAY"]["sharpe"] >= res["90"]["CAND"]["sharpe"] - 0.15}
    checks = {k: bool(v) for k, v in checks.items()}
    checks["PASS"] = all(checks.values())

    coins = {}
    for c in COINS:
        tc = np.cumsum(speed[c])
        win = np.arange(len(tc)) + 1 - np.searchsorted(tc, tc - S.SMA_UNITS, side="right")
        in_win = full[c].index >= days[0]
        q = (0.05, 0.25, 0.5, 0.75, 0.95)
        coins[c] = {"speed_q": {str(x): float(np.quantile(speed[c][in_win], x)) for x in q},
                    "sma_window_days_q": {str(x): float(np.quantile(win[in_win], x)) for x in q},
                    "share_days_differ": float(((h[c] - t[c]).abs() > 1e-12).mean()),
                    "line_const": float(h[c].mean() / t[c].mean())}
    return {"prereg": "PREREG82", "n_trials": 950, "n_dsr": N_DSR, "window": [str(days[0].date()), str(days[-1].date())],
            "checks": checks, "results": res, "block_sharpe_diff_90": blocks, "bootstrap_share_90": boot,
            "placebo_share_90": plac_share, "cand_sharpe_90": sharpe(r90["CAND"]),
            "placebo_sharpe_q": {str(x): float(np.quantile(plac, x)) for x in (0.05, 0.5, 0.95)}, "coins": coins}


def load() -> dict:
    full = {c: AD._load_daily_candles(f"{c}-USD", lab) for c in COINS}
    return {"ctx": AD._load_real_market_context(), "full": {c: f[f.index < lab.DISCOVERY_END] for c, f in full.items()}}


def main() -> None:
    path = os.path.join(HERE, "results", "round82.json")
    if os.path.exists(path):
        raise SystemExit("round82.json exists: PREREG82 runs once")
    data = load()
    integrity(data["ctx"])
    out = evaluate(data)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
