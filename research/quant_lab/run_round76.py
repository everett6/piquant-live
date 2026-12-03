"""Run PREREG76 once: all 87 strategies and feature rules at a $100-$1,000 account's real fees.

G1 (live trend ledgers) runs through the live Go code (trendreplay); G2 (holds) and G3 (feature rules) run here. Every
input is cut before lab.DISCOVERY_END on load and asserted. Writes results/round76.json.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile

import numpy as np
import pandas as pd

import lab

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
DAILY = os.path.expanduser("~/piquant-collect/daily_csv")
COSTS = {"BASE": (80.0, 5.0), "MAKER": (40.0, 0.0), "HIGH": (90.0, 10.0)}  # (fee, slip) bps one way
SEL = ("2021-09-01", "2025-06-30")
EARLY = ("2018-01-01", "2021-08-31")
BLOCKS = [("2021-09-01", "2022-08-31"), ("2022-09-01", "2023-08-31"), ("2023-09-01", "2024-08-31"),
          ("2024-09-01", "2025-06-30")]
N_TRIALS = 1095
MAX_DD = -25.0
# Earlier intraday results: (test, what, net bps per trade, round-trip cost then in bps).
INTRADAY = [
    ("PREREG8", "M1 k=4, H=30 (pooled holdouts)", -13.8, 14.0),
    ("PREREG8", "M2 q=1, H=720 (pooled holdouts)", -10.4, 14.0),
    ("PREREG9", "bear cascade shorts, maker entry (pooled)", -11.5, 9.0),
    ("PREREG9", "bear cascade shorts, taker entry (pooled)", -11.1, 14.0),
    ("PREREG9", "bear rally fade (pooled)", -10.6, 14.0),
]


def cut(df: pd.DataFrame) -> pd.DataFrame:
    out = df[df.index < lab.DISCOVERY_END]
    assert out.index.max() < lab.DISCOVERY_END
    return out


def costs(level: str) -> lab.Costs:
    fee, slip = COSTS[level]
    return lab.Costs(level, taker_bps=fee, slip_bps=slip, funding_bps_h=0.0, can_short=False)


def window(s: pd.Series, a: str, b: str) -> pd.Series:
    return s[(s.index >= pd.Timestamp(a, tz="UTC")) & (s.index <= pd.Timestamp(b, tz="UTC"))]


def max_dd(r: pd.Series) -> float:
    eq = (1 + r.fillna(0)).cumprod()
    return float(((eq / eq.cummax()) - 1).min() * 100) if len(eq) else 0.0


def total(r: pd.Series) -> float:
    return float(((1 + r.fillna(0)).prod() - 1) * 100)


def metrics(r: pd.Series) -> dict:
    m = lab.summarize(r)
    m["calmar"] = m["cagr_pct"] / abs(m["max_dd_pct"]) if m["max_dd_pct"] < 0 else 0.0
    return m


def select_winner(rows: list[dict]) -> dict | None:
    """Eligible: leverage at most 1x and drawdown no deeper than -25% at BASE. Winner: top Calmar, then CAGR."""
    ok = [r for r in rows if r["lev"] <= 1.0 and r["base"]["max_dd_pct"] >= MAX_DD]
    return max(ok, key=lambda r: (r["base"]["calmar"], r["base"]["cagr_pct"])) if ok else None


def hold_returns(closes: pd.DataFrame, freq: str, c: float) -> tuple[pd.Series, list]:
    """Equal weights bought at the first day's close, rebalanced at the close of each later period's first day."""
    w0 = np.full(closes.shape[1], 1.0 / closes.shape[1])
    px = closes.to_numpy(dtype=float)
    hold = w0 * (1 - c)  # value per coin after the first buy (equity 1 before it)
    trades = [(w, 1.0) for w in w0]
    rets, prev_v = [], 1.0
    period = closes.index.tz_localize(None).to_period(freq)
    for i in range(len(px)):
        if i > 0:
            hold = hold * px[i] / px[i - 1]
        v = hold.sum()
        if i > 0 and period[i] != period[i - 1]:
            turn = np.abs(w0 - hold / v)
            trades += [(t, v) for t in turn if t > 1e-12]
            v *= 1 - c * turn.sum()
            hold = w0 * v
        rets.append(v / prev_v - 1)
        prev_v = v
    return pd.Series(rets, index=closes.index), trades


def feature_positions(x: pd.Series, up: bool) -> np.ndarray:
    med = x.rolling(365, min_periods=180).median()
    return (x > med if up else x < med).to_numpy(dtype=float)


def trades_from_exposure(expo: pd.DataFrame, equity: pd.Series) -> list:
    if expo.empty:
        return []
    d = expo.diff()
    d.iloc[0] = expo.iloc[0]
    eq_before = equity.shift(1).fillna(1.0)
    return [(abs(v), eq_before.iloc[i]) for i, row in enumerate(d.to_numpy()) for v in row if abs(v) > 1e-9]


def plan_year(r: np.ndarray, qbounds: list[int], fee: float = 0.0085, need_profit: bool = False) -> dict:
    """The owner's plan on one year of daily returns: $100, then top up to $500 and $1,000 after a quarter that never fell
    more than 10% below its start value (need_profit, PREREG78: after a quarter that ends above all money put in);
    each deposit pays the fee on the whole deposit."""
    levels, lvl = [100.0, 500.0, 1000.0], 0
    v, dep = 100.0 * (1 - fee), 100.0
    for q in range(4):
        vq, low = v, v
        for x in r[qbounds[q]:qbounds[q + 1]]:
            v *= 1 + x
            low = min(low, v)
        if q < 3 and lvl < 2 and (v > dep if need_profit else low >= 0.9 * vq):
            lvl += 1
            add = levels[lvl] - dep
            v += add * (1 - fee)
            dep = levels[lvl]
    return {"deposited": dep, "end_value": v, "gain": v - dep}


def plan_summary(daily: pd.Series, sel_daily: pd.Series, n_boot: int = 2000, seed: int = 76,
                 fee: float = 0.0085, need_profit: bool = False) -> dict:
    res, years = {}, []
    d = daily.fillna(0)
    q = pd.date_range(d.index.min(), d.index.max(), freq="QS")
    for s in q:
        bounds = [s + pd.DateOffset(months=3 * k) for k in range(5)]
        if bounds[4] - pd.Timedelta(days=1) > d.index.max():
            break
        seg = d[(d.index >= bounds[0]) & (d.index < bounds[4])]
        qb = [int((seg.index < b).sum()) for b in bounds]
        out = plan_year(seg.to_numpy(), qb, fee, need_profit)
        out["start"] = str(s.date())
        years.append(out)
    rng = np.random.default_rng(seed)
    x = sel_daily.fillna(0).to_numpy()
    boot = []
    for _ in range(n_boot):
        idx = np.concatenate([np.arange(st, st + 20) for st in rng.integers(0, len(x) - 20, 19)])[:365]
        boot.append(plan_year(x[idx], [0, 91, 182, 273, 365], fee, need_profit))
    for name, paths in (("rolling", years), ("bootstrap", boot)):
        if not paths:
            res[name] = None
            continue
        dep = np.array([p["deposited"] for p in paths])
        end = np.array([p["end_value"] for p in paths])
        gain = end - dep
        res[name] = {
            "years": len(paths), "share_reach_1000": float((dep == 1000).mean()),
            "deposited_median": float(np.median(dep)), "end_value_median": float(np.median(end)),
            "end_value_p5": float(np.percentile(end, 5)), "gain_median": float(np.median(gain)),
            "gain_p5": float(np.percentile(gain, 5)), "worst_gain": float(gain.min()),
            "share_losing": float((gain < 0).mean()),
        }
    res["start_2018"] = next((p for p in years if p["start"] == "2018-01-01"), None)
    res["start_2022"] = next((p for p in years if p["start"] == "2022-01-01"), None)
    res["worst_rolling_year"] = min(years, key=lambda p: p["gain"]) if years else None
    return res


def go_replay(binary: str, start: str, end: str, level: str, tmp: str) -> dict:
    fee, slip = COSTS[level]
    out = os.path.join(tmp, f"{start}_{level}.json")
    subprocess.run([binary, "-dir", DAILY, "-start", start, "-end", end, "-fee", str(fee), "-slip", str(slip),
                    "-funding", "0", "-out", out], check=True)
    with open(out) as f:
        return json.load(f)


def go_series(led: dict) -> tuple[pd.Series, pd.DataFrame, pd.Series]:
    days = led["days"]
    idx = pd.DatetimeIndex([pd.Timestamp(d["date"], tz="UTC") for d in days])
    ret = pd.Series([d["ret"] for d in days], index=idx)
    v = led["variant"]
    w = 0.5 if v.get("pair") else 1.0
    expo = pd.DataFrame({k: [w * d.get(k, 0.0) for d in days] for k in ("pos_b", "pos_e", "pos_s")}, index=idx)
    return ret, expo, pd.Series([d["equity"] for d in days], index=idx)


def main() -> None:
    import auto_discover as AD
    import feature_store as FS
    import multimodal_features as MF

    px = {c: cut(AD._load_daily_candles(f"{c}-USD", lab, DAILY)) for c in ("BTC", "ETH", "SOL")}
    mm = MF.load_multimodal_csv(os.path.join(DAILY, "multimodal_1D.csv"))
    mm = cut(mm.tz_localize("UTC") if mm.index.tz is None else mm)
    btc, eth = px["BTC"], px["ETH"].reindex(px["BTC"].index).ffill()
    feats = FS.build_unified_features(btc, eth, multimodal=mm).select_dtypes("number")
    assert feats.index.max() < lab.DISCOVERY_END and feats.shape[1] == 32, feats.shape

    def cal(a: str, b: str) -> pd.DatetimeIndex:
        return pd.date_range(a, b, freq="D", tz="UTC")

    cands: dict[str, dict] = {}

    def add(name, group, lev, sol, rets, expo=None, equity=None, trades=None):
        c = cands.setdefault(name, {"name": name, "group": group, "lev": lev, "sol": sol, "ret": {}, "early": None})
        c["ret"].update(rets)
        if trades is not None:
            c["trades"] = trades
        elif expo is not None:
            c["trades"] = trades_from_exposure(expo, equity)

    # G1: live trend ledgers through the Go code.
    with tempfile.TemporaryDirectory() as tmp:
        binary = os.path.join(tmp, "trendreplay")
        subprocess.run(["go", "build", "-o", binary, "./research/quant_lab/trendreplay"], cwd=ROOT, check=True)
        for level in COSTS:
            for name, led in go_replay(binary, SEL[0], SEL[1], level, tmp).items():
                ret, expo, eq = go_series(led)
                v = led["variant"]
                add(name, "G1", v["lev"], bool(v.get("tri_asset")), {level: ret.reindex(cal(*SEL)).fillna(0)},
                    expo if level == "BASE" else None, eq)
        for name, led in go_replay(binary, EARLY[0], EARLY[1], "BASE", tmp).items():
            if not led["variant"].get("tri_asset"):
                cands[name]["early"] = go_series(led)[0].reindex(cal(*EARLY)).fillna(0)

    # G2: holds of a quarter or a year.
    for name, coins, freq in (("H2_btc_eth_quarterly", ("BTC", "ETH"), "Q"), ("H3_btc_eth_yearly", ("BTC", "ETH"), "Y"),
                              ("H4_btc_eth_sol_quarterly", ("BTC", "ETH", "SOL"), "Q")):
        closes = pd.DataFrame({c: px[c]["c"] for c in coins}).ffill()
        for level in COSTS:
            fee, slip = COSTS[level]
            sel = closes[(closes.index >= SEL[0]) & (closes.index <= SEL[1])]
            r, tr = hold_returns(sel, freq, (fee + slip) * 1e-4)
            add(name, "G2", 1.0, "SOL" in coins, {level: r}, trades=tr if level == "BASE" else None)
        if "SOL" not in coins:
            early = closes[(closes.index >= EARLY[0]) & (closes.index <= EARLY[1])]
            cands[name]["early"] = hold_returns(early, freq, sum(COSTS["BASE"]) * 1e-4)[0]

    # G3: every feature, two median rules each.
    for col in feats.columns:
        for up in (True, False):
            name = f"F_{col}_{'up' if up else 'down'}"
            pos = pd.Series(feature_positions(feats[col], up), index=feats.index)
            for level in ("BASE", "MAKER", "HIGH", "EARLY"):
                a, b = EARLY if level == "EARLY" else SEL
                k = costs("BASE" if level == "EARLY" else level)
                p = pos[(pos.index >= a) & (pos.index <= b)]
                legs = [lab.position_returns(df.loc[p.index], p.to_numpy(), k) for df in (btc, eth)]
                r = 0.5 * legs[0] + 0.5 * legs[1]
                if level == "EARLY":
                    cands[name]["early"] = r
                    continue
                expo = pd.DataFrame({"b": 0.5 * p, "e": 0.5 * p}) if level == "BASE" else None
                add(name, "G3", 1.0, False, {level: r}, expo, (1 + r).cumprod())
    assert len(cands) == 87, len(cands)
    for c in cands.values():
        for s in list(c["ret"].values()) + ([c["early"]] if c["early"] is not None else []):
            assert s.index.max() < lab.DISCOVERY_END

    rows = []
    for c in cands.values():
        row = {"name": c["name"], "group": c["group"], "lev": c["lev"], "sol": c["sol"]}
        for level in COSTS:
            row[level.lower()] = metrics(c["ret"][level])
        b = c["ret"]["BASE"]
        y22 = window(b, "2022-01-01", "2022-12-31")
        row["y2022_pct"], row["dd_2022_pct"] = total(y22), max_dd(y22)
        row["blocks_pct"] = [total(window(b, x, y)) for x, y in BLOCKS]
        row["turnover_per_year"] = float(sum(t for t, _ in c["trades"]) / (len(b) / 365))
        if c["early"] is not None:
            e = c["early"]
            row["early"] = {"max_dd_pct": max_dd(e), "y2018_pct": total(window(e, "2018-01-01", "2018-12-31")),
                            "cagr_pct": lab.summarize(e)["cagr_pct"]}
        rows.append(row)

    win = select_winner(rows)
    eligible = [r["name"] for r in rows if r["lev"] <= 1.0 and r["base"]["max_dd_pct"] >= MAX_DD]
    perf = pd.DataFrame({n: cands[n]["ret"]["BASE"] for n in eligible})
    pbo = float(lab.pbo_cscv(perf, 10)) if len(eligible) >= 2 else float("nan")
    result: dict = {"n_candidates": len(rows), "n_trials": N_TRIALS, "eligible": eligible, "pbo": pbo,
                    "candidates": sorted(rows, key=lambda r: -r["base"]["calmar"])}
    if win is None:
        result.update(verdict="FAIL", reason="no eligible candidate (leverage <= 1x and drawdown >= -25% at BASE)")
    else:
        b = cands[win["name"]]["ret"]["BASE"]
        dsr = float(lab.deflated_sharpe(b, N_TRIALS))
        e = win.get("early")
        rules = {
            "1_dsr_ge_0.80": dsr >= 0.80,
            "2_cagr_base_ge_10_high_ge_5": win["base"]["cagr_pct"] >= 10 and win["high"]["cagr_pct"] >= 5,
            "3_2022_ret_ge_-10_dd_ge_-15": win["y2022_pct"] >= -10 and win["dd_2022_pct"] >= -15,
            "4_early_dd_ge_-30_2018_ge_-15":
                (e["max_dd_pct"] >= -30 and e["y2018_pct"] >= -15) if e else "not testable",
            "5_pbo_le_0.30": bool(pbo <= 0.30),
            "6_blocks_positive_ge_3": sum(x > 0 for x in win["blocks_pct"]) >= 3,
        }
        failed = [k for k, v in rules.items() if v is False]
        all_true = all(v is True for v in rules.values())
        verdict = "FAIL" if failed else ("PASS" if all_true else "PASS_EXCEPT_RULE4_NOT_TESTABLE")
        trades = cands[win["name"]]["trades"]
        small = [t * eq * 100 < 5 for t, eq in trades]
        plans = {}
        for n in dict.fromkeys([win["name"], "BH", "H2_btc_eth_quarterly"]):
            c = cands[n]
            full = pd.concat([c["early"], c["ret"]["BASE"]]) if c["early"] is not None else c["ret"]["BASE"]
            plans[n] = plan_summary(full, c["ret"]["BASE"])
        result.update(verdict=verdict, winner=win["name"], dsr=dsr, rules=rules, failed=failed,
                      winner_trades=len(trades), winner_share_trades_under_5usd_at_100=float(np.mean(small)),
                      plan=plans)
    result["intraday"] = [
        {"test": t, "what": w, "net_bps_then": n, "round_trip_then": rt,
         "net_bps_at_base": n + rt - 2 * sum(COSTS["BASE"]), "net_bps_at_maker": n + rt - 2 * sum(COSTS["MAKER"])}
        for t, w, n, rt in INTRADAY]
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    with open(os.path.join(HERE, "results", "round76.json"), "w") as f:
        json.dump(result, f, indent=1, default=float)
    top = result["candidates"][:8]
    print("verdict:", result["verdict"], "| winner:", result.get("winner"), "| eligible:", len(eligible), "| PBO:", pbo)
    for r in top:
        print(f"  {r['name']:<34} lev {r['lev']:<4} CAGR {r['base']['cagr_pct']:7.2f}% DD {r['base']['max_dd_pct']:7.2f}%"
              f" Calmar {r['base']['calmar']:6.2f} 2022 {r['y2022_pct']:7.2f}%")
    if win is not None:
        print("rules:", result["rules"], "DSR", round(result["dsr"], 4))


if __name__ == "__main__":
    main()
