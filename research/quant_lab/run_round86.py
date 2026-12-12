"""Run PREREG86 once: OpenEvolve's rewrite of Q42's trend rule, judged on 2023-01..2025-06 and two untraded pairs.
Writes results/round86.json.

`--cache` builds oe_engine/cache.pkl for the OpenEvolve evaluator: rows up to 2022-12-31 only, and the seed's checks.
It scores nothing on returns. `--pi-state <file>` (the Pi's auto_discover_state.json) gives the discovery trials for N.
"""
from __future__ import annotations

import json
import os
import pickle
import sys

import numpy as np
import pandas as pd

import auto_discover as AD
import feature_store as FS
import lab
import run_round66 as R66
import strategies36 as S36
import strategies64 as S64

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.join(HERE, "oe_engine")
sys.path.insert(0, ENGINE)
import sandbox as SB  # noqa: E402

COINS = ("BTC", "ETH")
PX_START = pd.Timestamp("2019-01-01", tz="UTC")
E_END = pd.Timestamp("2022-12-31", tz="UTC")
T_START = pd.Timestamp("2023-01-01", tz="UTC")
SEED, CUTS, BASE_TRIALS, N_DSR_BASE = 86, 20, 953, 1107
SEED_PROGRAM = os.path.join(ENGINE, "initial_program.py")
CACHE, LOG = os.path.join(ENGINE, "cache.pkl"), os.path.join(ENGINE, "scored.jsonl")


def px_rows(until: pd.Timestamp | None = E_END, coins=COINS, csv_dir: str | None = None) -> dict:
    """Daily rows from 2019-01-01, the pair's first coin in the BTC slot and its second in the ETH slot."""
    out = {}
    for slot, c in zip(COINS, coins):
        df = AD._load_daily_candles(f"{c}-USD", lab, daily_csv_dir=csv_dir)  # cut before the holdout inside
        out[slot] = df[(df.index >= PX_START) & (df.index <= (until or df.index[-1]))]
    return out


def book(d: dict, pos: dict, cost=lab.US_SPOT) -> pd.Series:
    """Q42's daily net returns on d's days with `pos` (one value per row of d["px"]) as the trend positions."""
    dual = {c: pd.Series(p, index=d["px"][c].index) for c, p in pos.items()}
    return R66.q42_daily({**d, "S36": S36}, cost, dual=dual)


def trend_book(px: dict, pos: dict, days: pd.DatetimeIndex, rate: pd.Series, cost=lab.US_SPOT) -> pd.Series:
    """Trend legs only (no carry, no taper): rule 10 on the untraded pairs."""
    a, b = (px[c].reindex(days).ffill() for c in COINS)
    pa, pb = (pd.Series(pos[c], index=px[c].index) for c in COINS)
    r, _, _ = S36.simulate_qd_carry_portfolio(a, b, pa, pb, pd.Series(0.0, index=days), rate, trend_share=1.0,
                                              carry_share=0.0, taker_bps=cost.taker_bps, slip_bps=cost.slip_bps,
                                              funding_bps_h=cost.funding_bps_h, use_taper=False)
    return r


def sharpe(r: pd.Series) -> float:
    s = float(r.std())
    return float(r.mean() / s * np.sqrt(365)) if s > 0 else 0.0


def fold_gains(a: pd.Series, b: pd.Series) -> list[float]:
    """Sharpe of a minus Sharpe of b on five purged test blocks, the first 40 bars of each dropped (house judge)."""
    return [sharpe(a.iloc[te[40]:te[-1] + 1]) - sharpe(b.iloc[te[40]:te[-1] + 1])
            for _, te in FS.purged_embargoed_splits(len(a), 5, purge_bars=40, embargo_bars=40)]


def on_days(pos: dict, px: dict, days: pd.DatetimeIndex) -> dict:
    return {c: pd.Series(p, index=px[c].index).reindex(days).fillna(0.0) for c, p in pos.items()}


def turnover(pos: dict, px: dict, days: pd.DatetimeIndex) -> float:
    return float(sum(s.diff().abs().sum() for s in on_days(pos, px, days).values()) / (len(days) / 365.25))


def causality_error(run: SB.Runner, px: dict, full: dict, cuts, f: pd.DataFrame | None = None) -> str | None:
    """Check 3: positions up to each cut must not change when later rows are added (f, if given, is cut too)."""
    for cut in cuts:
        part = {c: df[df.index <= cut] for c, df in px.items()}
        got = run.run(part, *(() if f is None else (f[f.index <= cut],)))
        for c in px:
            if not np.allclose(got[c], full[c][:len(part[c])], rtol=0.0, atol=1e-9):
                return f"check 3: {c} positions up to {cut.date()} change when later rows are added"
    return None


def checked_positions(path: str, px: dict, cuts=(), f: pd.DataFrame | None = None) -> dict:
    """Checks 1-4; raises SB.CheckError on the first failure. PREREG87 passes features f to positions()."""
    if err := SB.code_error(open(path, encoding="utf-8").read()):
        raise SB.CheckError(err)
    with SB.Runner(path) as run:
        pos = run.run(px, *(() if f is None else (f,)))
        if err := causality_error(run, px, pos, cuts, f):
            raise SB.CheckError(err)
    return pos


def fitness(path: str, e: dict) -> dict:
    """PREREG86 fitness on E: median fold Sharpe gain of the program's Q42 book over the seed's; 0 if a check fails.
    Only the number goes back to the generator."""
    try:
        pos = checked_positions(path, e["px"], e["cuts"])
    except SB.CheckError as exc:
        return {"combined_score": 0.0, "error": str(exc)}
    days = e["btc"].index
    if turnover(pos, e["px"], days) > 2 * turnover(e["q42_pos"], e["px"], days):
        return {"combined_score": 0.0, "error": "turnover above twice the seed's"}
    return {"combined_score": round(float(np.median(fold_gains(book(e, pos), e["q42_ret"]))), 6)}


def build_cache() -> None:
    ctx = AD._load_real_market_context()
    e = {k: ctx[k][ctx[k].index <= E_END] for k in ("btc", "eth", "c1_base", "rate")}
    e["px"] = px_rows(E_END)
    days = e["btc"].index
    e["cuts"] = list(days[np.sort(np.random.default_rng(SEED).choice(len(days) - 1, CUTS, replace=False))])
    assert max(x.index.max() for x in (*e["px"].values(), *(e[k] for k in ("btc", "eth", "c1_base", "rate")))) <= E_END
    e["q42_pos"] = checked_positions(SEED_PROGRAM, e["px"], e["cuts"])  # the seed must pass every check
    e["q42_ret"] = book(e, e["q42_pos"])
    with open(CACHE, "wb") as fh:
        pickle.dump(e, fh)
    print(f"cache: E book days {days[0].date()}..{days[-1].date()} ({len(days)}), px from "
          f"{e['px']['BTC'].index[0].date()}, {CUTS} cuts; seed passed checks 1-4")


def met(d: dict, r: pd.Series) -> dict:
    m = d["extended_metrics"](r, d["reg"])
    return {k: float(m[k]) for k in R66.KEYS}


def test(src: str, n_dsr: int) -> dict:
    """The ten pass rules on T, once."""
    path = os.path.join(ENGINE, "best_program.py")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(src)
    ctx = AD._load_real_market_context()
    R66.integrity(ctx)
    px = px_rows(None)
    assert ctx["btc"].index[-1] < lab.DISCOVERY_END and all(df.index[-1] < lab.DISCOVERY_END for df in px.values())
    d = {**{k: ctx[k] for k in ("btc", "eth", "c1_base", "rate", "extended_metrics", "reg")}, "px": px}
    days = ctx["btc"].index
    t = days >= T_START
    pos, q_pos = checked_positions(path, px), checked_positions(SEED_PROGRAM, px)
    v, q = book(d, pos), book(d, q_pos)
    vt, qt = v[t], q[t]
    mv, mq = met(d, vt), met(d, qt)
    blocks = fold_gains(vt, qt)
    share = S64.bootstrap_share(vt, qt, seed=SEED)
    dsr = float(lab.deflated_sharpe(vt, n_dsr))

    rows_t = px["BTC"].index >= T_START
    real, fake = sharpe(vt) - sharpe(qt), []
    for i in range(1, 40):
        k, sh = round(i * rows_t.sum() / 40), {}
        for c, p in pos.items():
            sh[c] = p.copy()
            sh[c][px[c].index >= T_START] = np.roll(p[px[c].index >= T_START], k)
        fake.append(sharpe(book(d, sh)[t]) - sharpe(qt))
    beaten = int(sum(real > f for f in fake))

    costs = {}
    for rt in (50, 90):  # bps a round trip: half on each side
        c = lab.Costs(f"rt{rt}", taker_bps=rt / 2 - 1.0, slip_bps=1.0, funding_bps_h=0.0, can_short=False)
        costs[rt] = {"variant": sharpe(book(d, pos, c)[t]), "q42": sharpe(book(d, q_pos, c)[t])}
    late = sharpe(book(d, {c: np.concatenate([[0.0], p[:-1]]) for c, p in pos.items()})[t])

    untraded = {}
    for pair in AD.UNTRADED:
        pu = px_rows(None, pair, AD.UNTRADED_DIR)
        try:
            ev = checked_positions(path, pu)
        except SB.CheckError as exc:
            untraded["/".join(pair)] = {"passed": False, "error": str(exc)}
            continue
        g = fold_gains(trend_book(pu, ev, days, ctx["rate"]),
                       trend_book(pu, checked_positions(SEED_PROGRAM, pu), days, ctx["rate"]))
        untraded["/".join(pair)] = {"fold_gains": g, "median": float(np.median(g)), "positive": sum(x > 0 for x in g),
                                    "passed": bool(np.median(g) > 0 and sum(x > 0 for x in g) >= 3)}

    checks = {"1_sharpe": mv["sharpe"] >= mq["sharpe"] + 0.10, "2_geo": mv["geo_monthly_pct"] >= mq["geo_monthly_pct"],
              "3_dd": mv["max_dd_pct"] >= mq["max_dd_pct"], "4_blocks_4of5": sum(x > 0 for x in blocks) >= 4,
              "5_bootstrap_95": share >= 0.95, "6_dsr_0.80": dsr >= 0.80, "7_shifts_38of39": beaten >= 38,
              "8_costs": all(x["variant"] >= x["q42"] for x in costs.values()), "9_delay": late >= sharpe(vt) - 0.15,
              "10_untraded": all(u["passed"] for u in untraded.values())}
    checks = {k: bool(x) for k, x in checks.items()}
    checks["PASS"] = all(checks.values())

    e = ~t
    vp, qp = on_days(pos, px, days), on_days(q_pos, px, days)
    return {"n_dsr": n_dsr, "test_window": [str(days[t][0].date()), str(days[t][-1].date())], "checks": checks,
            "T": {"variant": mv, "q42": mq}, "E": {"variant": met(d, v[e]), "q42": met(d, q[e])},
            "blocks_sharpe_gain": blocks, "bootstrap_share": share, "dsr": dsr,
            "shifts": {"real_gain": real, "beaten_of_39": beaten, "max": max(fake), "mean": float(np.mean(fake))},
            "costs_sharpe": costs, "delay_sharpe": late, "untraded": untraded,
            "corr_with_seed": {w: float(np.mean([vp[c][m].corr(qp[c][m]) for c in COINS])) for w, m in (("E", e), ("T", t))},
            "turnover_per_year": {w: {"variant": turnover(pos, px, days[m]), "q42": turnover(q_pos, px, days[m])}
                                  for w, m in (("E", e), ("T", t))},
            "share_invested_T": {"variant": float(np.mean([(vp[c][t] > 0).mean() for c in COINS])),
                                 "q42": float(np.mean([(qp[c][t] > 0).mean() for c in COINS]))}}


def main() -> None:
    if "--cache" in sys.argv:
        build_cache()
        return
    path = os.path.join(HERE, "results", "round86.json")
    if os.path.exists(path):
        raise SystemExit("round86.json exists: PREREG86 runs once")
    rows = [json.loads(x) for x in open(LOG, encoding="utf-8")]
    k = len(rows)
    best = max(rows, key=lambda r: r["combined_score"])  # the first of equal scores
    stops = {}
    for r in rows:
        if "error" in r:
            key = r["error"].split(":")[0]
            stops[key] = stops.get(key, 0) + 1
    out = {"prereg": "PREREG86", "k_scored": k, "n_trials": BASE_TRIALS + k,
           "scores": [round(r["combined_score"], 4) for r in rows], "check_stops": stops,
           "best": {"n": rows.index(best), "e_score": best["combined_score"], "block": SB.block(best["src"])}}
    if best["combined_score"] <= 0:
        out |= {"checks": {"PASS": False}, "note": "no program beat the seed on E: the test was not run"}
    else:
        st = json.load(open(sys.argv[sys.argv.index("--pi-state") + 1], encoding="utf-8"))
        pi = int(st["n_trials"] - st["registered_trials"])
        out |= {"pi_discovery_trials": pi, **test(best["src"], N_DSR_BASE + k + pi)}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps({x: out[x] for x in ("k_scored", "n_trials", "checks")}, indent=1))


if __name__ == "__main__":
    main()
