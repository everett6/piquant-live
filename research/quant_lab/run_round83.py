"""Run PREREG83 once: daily LFM3 news risk gate on BH BTC and Q42. Writes results/round83.json."""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

import auto_discover as AD
import lab
import strategies83 as S
from run_round66 import integrity, q42_daily
from run_round68 import LEVELS

HERE = os.path.dirname(os.path.abspath(__file__))
SCORES = os.path.expanduser("~/piquant-collect/train/prereg83_scores.parquet")
START, END = pd.Timestamp("2024-07-01", tz="UTC"), lab.DISCOVERY_END
PLACEBOS, SHUFFLES, SEED, EVENT_Q = 200, 1000, 83, 0.05


def evaluate(data: dict, placebos: int = PLACEBOS, shuffles: int = SHUFFLES) -> dict:
    scores, btc, ctx = data["scores"], data["btc"], data["ctx"]
    assert pd.to_datetime(scores["ts"], utc=True).max() < END and btc.index.max() < END
    assert ctx["btc"].index.max() < END
    days = btc.index[(btc.index >= START) & (btc.index < END)]
    ds = S.day_scores(scores)
    b = ds["B"].reindex(days)
    g = S.gate(b)
    close, r = btc["c"], btc["c"].pct_change()

    # Rule 1: does B_t flag the worst 5% of next days better than |r_t| and 20-day volatility?
    q = pd.DataFrame({"B": b, "absr": r.abs().reindex(days), "vol20": r.rolling(20).std().reindex(days),
                      "next": r.shift(-1).reindex(days)}).dropna()
    event = q["next"] <= q["next"].quantile(EVENT_Q)
    aucs = {k: S.auc(q[k], event) for k in ("B", "absr", "vol20")}
    rng = np.random.default_rng(SEED)
    shuf = np.array([S.auc(rng.permutation(q["B"].to_numpy()), event) for _ in range(shuffles)])
    shuf_share = float((shuf < aucs["B"]).mean())

    def q42_gated(gs: pd.Series, cost) -> pd.Series:
        dual = {c: p * (1 - gs.reindex(p.index).fillna(0.0)) for c, p in ctx["dual_1x"].items()}
        return q42_daily(ctx, cost, dual)

    def books(gs: pd.Series, cost) -> dict:
        bps = cost.taker_bps + cost.slip_bps
        one = pd.Series(1.0, index=close.index)
        out = {"BH": S.book_returns(close, one, bps), "BH_G": S.book_returns(close, one - gs.reindex(close.index)
                                                                            .fillna(0.0), bps),
               "Q42": q42_daily(ctx, cost), "Q42_G": q42_gated(gs, cost)}
        return {k: v.reindex(days).fillna(0.0) for k, v in out.items()}

    def met(x: pd.Series) -> dict:
        return {"sharpe": S.sharpe(x), "max_dd_pct": S.max_dd_pct(x), "total_pct": float(((1 + x).prod() - 1) * 100)}

    rets, res = {}, {}
    for lvl in ("50", "90"):
        rets[lvl] = books(g, LEVELS[lvl])
        res[lvl] = {k: met(x) for k, x in rets[lvl].items()}
    delay = {k: met(x) for k, x in books(g.shift(1).fillna(0.0), LEVELS["90"]).items() if k.endswith("_G")}

    n = len(days)
    lags = np.linspace(20, n - 20, placebos).round().astype(int)
    gw = g.to_numpy()
    plac = {"BH_G": [], "Q42_G": []}
    for lag in lags:
        bk = books(pd.Series(np.roll(gw, lag), index=days), LEVELS["90"])
        for k in plac:
            plac[k].append(S.sharpe(bk[k]))
    plac_share = {k: float((np.array(v) < res["90"][k]["sharpe"]).mean()) for k, v in plac.items()}

    checks = {
        "1_warning": aucs["B"] >= max(aucs["absr"], aucs["vol20"]) + 0.05 and shuf_share >= 0.95,
        "2_bh": all(res[lv]["BH_G"]["sharpe"] >= res[lv]["BH"]["sharpe"]
                    and res[lv]["BH_G"]["max_dd_pct"] >= res[lv]["BH"]["max_dd_pct"] + 3 for lv in res),
        "3_q42": all(res[lv]["Q42_G"]["sharpe"] >= res[lv]["Q42"]["sharpe"]
                     and res[lv]["Q42_G"]["max_dd_pct"] >= res[lv]["Q42"]["max_dd_pct"] for lv in res),
        "4_placebo_95": all(v >= 0.95 for v in plac_share.values())}
    checks = {k: bool(v) for k, v in checks.items()}
    checks["PASS"] = all(checks.values())

    yrs = len(days) / 365.25
    ung = 1 - g

    def turn(p: dict) -> float:
        return float(sum(x.reindex(days).fillna(0.0).diff().abs().sum() for x in p.values()) / yrs)

    turnover = {"BH": 0.0, "BH_G": turn({"BTC": ung}), "Q42": turn(ctx["dual_1x"]),
                "Q42_G": turn({c: p.reindex(days) * ung for c, p in ctx["dual_1x"].items()})}
    nxt = r.shift(-1)
    gated = [{"day": str(d.date()), "B": float(b[d]), "next_btc_pct": None if np.isnan(nxt[d]) else float(nxt[d] * 100)}
             for d in days[g.to_numpy() == 1]]
    qs = (0.05, 0.25, 0.5, 0.75, 0.95)
    valid = scores["direction"].notna() & scores["magnitude"].notna()
    return {
        "prereg": "PREREG83", "n_trials": 951, "window": [str(days[0].date()), str(days[-1].date())],
        "checks": checks, "results": res, "gate_one_day_later_90": delay,
        "auc": aucs, "auc_shuffled_q": {str(x): float(np.quantile(shuf, x)) for x in qs},
        "auc_shuffled_share_below": shuf_share, "n_warning_days": int(len(q)), "n_events": int(event.sum()),
        "placebo_share_90": plac_share,
        "placebo_sharpe_q_90": {k: {str(x): float(np.quantile(v, x)) for x in qs} for k, v in plac.items()},
        "headlines": int(len(scores)), "valid_share": float(valid.mean()),
        "headlines_per_day_q": {str(x): float(ds["n"].reindex(days).fillna(0).quantile(x)) for x in qs},
        "valid_per_day_q": {str(x): float(ds["n_valid"].reindex(days).fillna(0).quantile(x)) for x in qs},
        "days_b_defined": int(b.notna().sum()), "gated_share": float(g.mean()),
        "b_q": {str(x): float(b.quantile(x)) for x in qs}, "gated_days": gated,
        "by_month_pct_90": {k: {m: float(((1 + x).prod() - 1) * 100) for m, x in v.groupby(v.index.strftime("%Y-%m"))}
                            for k, v in rets["90"].items()},
        "turnover_per_year": turnover,
    }


def load() -> dict:
    return {"scores": pd.read_parquet(SCORES), "btc": AD._load_daily_candles("BTC-USD", lab),
            "ctx": AD._load_real_market_context()}


def main() -> None:
    path = os.path.join(HERE, "results", "round83.json")
    if os.path.exists(path):
        raise SystemExit("round83.json exists: PREREG83 runs once")
    data = load()
    integrity(data["ctx"])
    out = evaluate(data)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
