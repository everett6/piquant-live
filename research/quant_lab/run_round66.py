"""Run PREREG66 once: soft trend probability on four 6-hour clocks vs a constant-size book. Writes results/round66.json."""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

import auto_discover as AD
import feature_store as FS
import lab
import strategies30 as S30
import strategies35 as S35
import strategies40 as S40
import strategies64 as S64
import strategies66 as S
from run_round19 import START
from run_round65 import N_DSR

HERE = os.path.dirname(os.path.abspath(__file__))
COINS = ("BTC", "ETH")
SHARES = dict(trend_share=0.60, carry_share=0.40, use_taper=True, dd_start=0.06, dd_full=0.20, dd_floor=0.40)
KEYS = ("geo_monthly_pct", "max_dd_pct", "sharpe", "calmar", "worst_month_pct")
KNOWN = {"spot": (2.74, -19.4, 1.615), "futures": (2.51, -19.8, 1.502)}


def lock(df):
    df = df[df.index < lab.DISCOVERY_END]
    assert df.index.max() < lab.DISCOVERY_END
    return df


def load() -> dict:
    m1 = {c: lock(lab.load_candles(product=f"{c}-USD", since=None)) for c in COINS}
    day = {c: lab.resample(m1[c], "1D") for c in COINS}
    ctx = AD._load_real_market_context()
    qd = {c: pd.Series(S35.coherence_positions(day[c], lev=1.0), index=day[c].index).reindex(ctx["btc"].index).fillna(0.0)
          for c in COINS}
    return {"b6": {c: lock(S30.bars_6h(m1[c])) for c in COINS}, "qd": qd, "ctx": ctx}


def q42_daily(ctx: dict, cost, dual=None, **kw) -> pd.Series:
    dual = dual or ctx["dual_1x"]
    r, _, _ = ctx["S36"].simulate_qd_carry_portfolio(
        ctx["btc"], ctx["eth"], dual["BTC"], dual["ETH"], ctx["c1_base"], ctx["rate"], taker_bps=cost.taker_bps,
        slip_bps=cost.slip_bps, funding_bps_h=cost.funding_bps_h, **{**SHARES, **kw})
    return r


def integrity(ctx: dict) -> None:
    for name, cost in (("spot", lab.US_SPOT), ("futures", lab.US_FUTURES)):
        m = ctx["extended_metrics"](q42_daily(ctx, cost), ctx["reg"])
        got = (round(m["geo_monthly_pct"], 2), round(m["max_dd_pct"], 1), round(m["sharpe"], 3))
        assert got == KNOWN[name], (name, got)


def scored(data: dict) -> dict:
    return {c: b[b.index >= START] for c, b in data["b6"].items()}


def sim(data: dict, h: dict, taker, slip, funding, carry="c1_base") -> pd.Series:
    b6, ctx = scored(data), data["ctx"]
    return S40.simulate_6h_qd_carry(b6["BTC"], b6["ETH"], h["BTC"], h["ETH"], ctx[carry], ctx["rate"], taker_bps=taker,
                                    slip_bps=slip, funding_bps_h=funding, **SHARES).reindex(ctx["btc"].index).fillna(0.0)


def judge(data: dict, books: dict, seed: int, extra: dict | None = None) -> dict:
    """PREREG66's nine rules. `books` is {coin: (BASE4, candidate)} on the full grid; `extra` adds reported-only books."""
    ctx, b6 = data["ctx"], scored(data)
    days, idx = ctx["btc"].index, b6["BTC"].index
    assert all(b.index[-1] < lab.DISCOVERY_END for b in b6.values()) and days[-1] < lab.DISCOVERY_END
    held = {"BASE4": {}, "CAND": {}, "DELAY": {}, "LINE": {}}
    const = {}
    for c, (base, cand) in books.items():
        for k, h in (("BASE4", base), ("CAND", cand), ("DELAY", cand.shift(1).fillna(0.0))):
            held[k][c] = h.reindex(b6[c].index)
        const[c] = float(held["CAND"][c].mean() / held["BASE4"][c].mean())
        held["LINE"][c] = held["BASE4"][c] * const[c]
    held |= extra or {}

    def met(r):
        m = ctx["extended_metrics"](r, ctx["reg"])
        return {k: float(m[k]) for k in KEYS} | {
            "worst_day_pct": float(r.min() * 100), "worst_day": str(r.idxmin().date()),
            "y2022_pct": float(((1 + r[r.index.year == 2022]).prod() - 1) * 100),
            "max_underwater_days": int(ctx["S42"].drawdown_diagnostics(r)["max_underwater_days"])}

    sp, fs, fu = lab.US_SPOT, lab.US_FUTURES_STRESS, lab.US_FUTURES
    spot = {k: sim(data, h, sp.taker_bps, sp.slip_bps, sp.funding_bps_h) for k, h in held.items()}
    spot["Q42"] = q42_daily(ctx, sp)
    spot["S36"] = q42_daily(ctx, sp, data["qd"], trend_share=0.70, carry_share=0.30,
                            dd_start=ctx["S36"].DD_START, dd_full=ctx["S36"].DD_FULL, dd_floor=ctx["S36"].DD_FLOOR)
    spot["CAND_minus_3_best_days"] = spot["CAND"].drop(spot["CAND"].nlargest(3).index).reindex(days).fillna(0.0)
    res = {"spot": {k: met(r) for k, r in spot.items()}}
    three = ("BASE4", "CAND", "LINE")
    res["stress"] = {k: met(sim(data, held[k], fs.taker_bps, fs.slip_bps, fs.funding_bps_h, "c1_stress")) for k in three}
    res["futures"] = {k: met(sim(data, held[k], fu.taker_bps, fu.slip_bps, fu.funding_bps_h)) for k in three}
    for bps in (50, 90):
        res[f"spot_{bps}bps"] = {k: met(sim(data, held[k], bps - 1.0, 1.0, 0.0)) for k in three}

    sharpe = lambda r: float(r.mean() / r.std())
    blocks = []
    for _, te in FS.purged_embargoed_splits(len(idx), 5, purge_bars=40, embargo_bars=40):
        m = (days >= idx[te[40]].ceil("D")) & (days <= idx[te[-1]].normalize())
        blocks.append((sharpe(spot["CAND"][m]) - sharpe(spot["LINE"][m])) * float(np.sqrt(365)))
    share = S64.bootstrap_share(spot["CAND"], spot["LINE"], seed=seed)
    dsr = lab.deflated_sharpe(spot["CAND"], N_DSR)
    c, ln, q = res["spot"]["CAND"], res["spot"]["LINE"], res["spot"]["Q42"]
    st = res["stress"]
    checks = {
        "1_sharpe": c["sharpe"] >= ln["sharpe"] + 0.10 and c["sharpe"] >= q["sharpe"] + 0.05,
        "2_geo": c["geo_monthly_pct"] >= ln["geo_monthly_pct"] and c["geo_monthly_pct"] >= q["geo_monthly_pct"] - 0.15,
        "3_dd": c["max_dd_pct"] >= ln["max_dd_pct"] + 1.0 and c["max_dd_pct"] >= q["max_dd_pct"],
        "4_stress": st["CAND"]["geo_monthly_pct"] >= st["LINE"]["geo_monthly_pct"] and st["CAND"]["geo_monthly_pct"] > 0,
        "5_costs": all(res[f"spot_{b}bps"]["CAND"]["sharpe"] >= res[f"spot_{b}bps"]["LINE"]["sharpe"] for b in (50, 90)),
        "6_blocks_4of5": sum(x > 0 for x in blocks) >= 4, "7_bootstrap_95": share >= 0.95, "8_dsr_0.80": dsr >= 0.80,
        "9_delay": res["spot"]["DELAY"]["sharpe"] >= c["sharpe"] - 0.15}
    checks = {k: bool(v) for k, v in checks.items()}
    checks["PASS"] = all(checks.values())

    turn = {k: {c: float(held[k][c].diff().abs().sum() / (len(days) / 365.25)) for c in books} for k in three}
    return {"n_dsr": N_DSR, "window": [str(days[0].date()), str(days[-1].date())], "n_bars": len(idx), "checks": checks,
            "results": res, "block_sharpe_diff": blocks, "bootstrap_share": share, "dsr": dsr, "line_const": const,
            "turnover_per_year": turn}


def evaluate(data: dict) -> dict:
    full, b6 = data["b6"], scored(data)
    sig = {c: S.trend_prob(full[c]["c"]) for c in COINS}
    extra = {}
    for drop in ("k", "e", "u"):
        use = tuple(x for x in ("k", "e", "u") if x != drop)
        extra[f"no_{drop}"] = {c: S.books(full[c], S.trend_prob(full[c]["c"], use)["p"])[1].reindex(b6[c].index)
                               for c in COINS}
    out = judge(data, {c: S.books(full[c], sig[c]["p"]) for c in COINS}, 66, extra)
    coins = {}
    for coin in COINS:
        p = sig[coin]["p"].reindex(b6[coin].index)
        coins[coin] = {"p_quantiles": {str(x): float(p.quantile(x)) for x in (0.05, 0.25, 0.5, 0.75, 0.95)},
                       "share_m_below_0.6": float((0.4 + 0.6 * p < 0.6).mean()), "line_const": out["line_const"][coin],
                       "turnover_per_year": {k: v[coin] for k, v in out["turnover_per_year"].items()}}
    return {"prereg": "PREREG66", "n_trials": 849, **out, "coins": coins}


def main() -> None:
    path = os.path.join(HERE, "results", "round66.json")
    if os.path.exists(path):
        raise SystemExit("round66.json exists: PREREG66 runs once")
    data = load()
    integrity(data["ctx"])
    out = evaluate(data)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
