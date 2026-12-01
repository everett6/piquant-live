"""Run PREREG71 once: resting orders for Q42's daily trades, against taker orders. Writes results/round71.json."""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

import auto_discover as AD
import feature_store as FS
import lab
import strategies71 as S
from run_round65 import mean_share
from run_round66 import COINS, SHARES, integrity, lock

HERE = os.path.dirname(os.path.abspath(__file__))
FEES = {"A": (40.0, 80.0), "B": (40.0, 60.0)}  # maker, taker


def taker_book(ctx: dict, taker: float) -> tuple[pd.Series, dict]:
    """Q42 at the taker fee plus 1 bp, and the act positions it traded."""
    d = ctx["dual_1x"]
    r, mult, _ = ctx["S36"].simulate_qd_carry_portfolio(
        ctx["btc"], ctx["eth"], d["BTC"], d["ETH"], ctx["c1_base"], ctx["rate"], taker_bps=taker, slip_bps=1.0,
        funding_bps_h=0.0, **SHARES)
    return r, {c: d[c].reindex(r.index).fillna(0.0) * mult for c in COINS}


def trades(act: pd.Series) -> pd.Series:
    """Signed changes; the last day's would trade after the window and is never charged by the simulator either."""
    return act.diff().fillna(act.iloc[0]).iloc[:-1]


def table(m1: dict, act: dict, maker: float, taker: float, **kw) -> pd.DataFrame:
    out = []
    for c in COINS:
        f = S.fills(m1[c], trades(act[c]), **kw)
        prev = act[c].shift(1).fillna(0.0).reindex(f.index)
        now = act[c].reindex(f.index)
        kind = np.where(now == 0, "exit", np.where(prev == 0, "entry", "resize"))
        cost = f["gross_bps"] + np.where(f["filled"], maker, taker)
        out.append(f.assign(coin=c, kind=kind, w=f["trade"].abs(), gross_saving=f["taker_gross_bps"] - f["gross_bps"],
                            saving=f["taker_gross_bps"] + taker - cost))
    return pd.concat(out)


def wmean(t: pd.DataFrame, col: str) -> float:
    return float(np.average(t[col], weights=t["w"])) if len(t) else float("nan")


def summary(t: pd.DataFrame) -> dict:
    return {"n": len(t), "weight_per_year": float(t["w"].sum() / 5.5), "filled_share": wmean(t, "filled"),
            "gross_cost_bps": wmean(t, "gross_bps"), "gross_saving_bps": wmean(t, "gross_saving"), "saving_bps": wmean(t, "saving")}


def evaluate(data: dict) -> dict:
    ctx, m1 = data["ctx"], data["m1"]
    days, n = ctx["btc"].index, len(ctx["btc"])
    assert days[-1] < lab.DISCOVERY_END and all(m.index.max() < lab.DISCOVERY_END for m in m1.values())
    folds = [days[te[10:]] for _, te in FS.purged_embargoed_splits(n, 5, purge_bars=10, embargo_bars=10)]

    def met(r):
        m = ctx["extended_metrics"](r, ctx["reg"])
        return {k: float(m[k]) for k in ("geo_monthly_pct", "max_dd_pct", "sharpe", "worst_month_pct")}

    levels, ok = {}, {}
    for lvl, (maker, taker) in FEES.items():
        r, act = taker_book(ctx, taker)
        t = table(m1, act, maker, taker)
        expected = sum(int((trades(act[c]).abs() > 1e-12).sum()) for c in COINS)
        gain = 0.3 * (t["w"] * t["saving"] * 1e-4).groupby(level=0).sum().reindex(days).fillna(0.0).shift(1).fillna(0.0)
        bk = {"TAKER": met(r), "PASSIVE": met(r + gain)}
        ex, miss = t[t["kind"] == "exit"], t[~t["filled"]]
        blocks = [wmean(t[t.index.isin(f)], "saving") for f in folds]
        share = mean_share(gain, seed=71)
        sm = summary(t)
        alt = {"strict_5bps": summary(table(m1, act, maker, taker, through_bps=5.0)),
               "late_10min": summary(table(m1, act, maker, taker, start_min=10))}
        ok[lvl] = {"1_half_gap": sm["saving_bps"] >= (taker - maker) / 2, "2_filled_80": sm["filled_share"] >= 0.80,
                   "3_blocks_5of5": all(b > 0 for b in blocks), "4_bootstrap_97.5": share >= 0.975,
                   "5_exits": wmean(ex, "saving") > 0, "6_worst_day": float(gain.min()) >= -0.005,
                   "7_book": bk["PASSIVE"]["sharpe"] >= bk["TAKER"]["sharpe"] + (0.06 if lvl == "A" else 0.03)
                   and bk["PASSIVE"]["max_dd_pct"] >= bk["TAKER"]["max_dd_pct"] - 0.5}
        if lvl == "B":
            ok[lvl] |= {"8_strict": alt["strict_5bps"]["saving_bps"] > 0, "9_late": alt["late_10min"]["saving_bps"] > 0}
        groups = {"side": t["side"].map({1.0: "buy", -1.0: "sell"}), "kind": t["kind"], "coin": t["coin"],
                  "year": t.index.year.astype(str)}
        levels[lvl] = {
            "all": sm, "trades_expected": expected, **alt, "block_saving_bps": blocks, "bootstrap_share": share, "books": bk,
            "gain_pct_per_year": float(gain.mean() * 36500), "worst_day_pct": float(gain.min() * 100), "worst_day": str(gain.idxmin().date()),
            "extra_cost_p99_bps": float((-t["saving"]).quantile(0.99)), "median_minutes": float(t["minutes"].median()),
            "unfilled_mean_gross_bps": wmean(miss, "gross_bps"),
            "worst_20_unfilled_bps": [round(float(x), 1) for x in miss["gross_bps"].nlargest(20)],
            **{f"by_{k}": {str(g): summary(x) for g, x in t.groupby(np.asarray(v))} for k, v in groups.items()}}
    checks = {f"{lvl}_{k}": bool(v) for lvl, d in ok.items() for k, v in d.items()}
    checks["PASS"] = all(checks.values())
    return {"prereg": "PREREG71", "n_trials": 854, "window": [str(days[0].date()), str(days[-1].date())], "checks": checks, "levels": levels}


def load() -> dict:
    return {"ctx": AD._load_real_market_context(),
            "m1": {c: lock(lab.load_candles(product=f"{c}-USD", since=None)) for c in COINS}}


def main() -> None:
    path = os.path.join(HERE, "results", "round71.json")
    if os.path.exists(path):
        raise SystemExit("round71.json exists: PREREG71 runs once")
    data = load()
    integrity(data["ctx"])
    out = evaluate(data)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
