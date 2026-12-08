"""Run PREREG69 once: BTC/ETH spread from the relative Coinbase premium. Also holds the judge PREREG70 uses. Writes results/round69.json."""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

import auto_discover as AD
import feature_store as FS
import lab
import strategies64 as S64
import strategies69 as S
from run_round65 import load_klines
from run_round66 import COINS, integrity, lock, q42_daily

HERE = os.path.dirname(os.path.abspath(__file__))
N_DSR = 1006


def sharpe(r: pd.Series) -> float:
    return float(r.mean() / r.std() * np.sqrt(365))


def judge_sleeve(ctx: dict, w: dict, seed: int, share_min: float = 0.983, n_dsr: int = N_DSR,
                 start: pd.Timestamp | None = None) -> dict:
    """The sleeve, the book and the ten pass rules of PREREG69 (PREREG79 sets share_min and n_dsr, PREREG84 start)."""
    days = ctx["btc"].index
    assert days[-1] < lab.DISCOVERY_END and all(x.index.equals(days) and not x.isna().any() for x in w.values())
    close = {"BTC": ctx["btc"]["c"], "ETH": ctx["eth"]["c"].reindex(days).ffill()}
    rf = ctx["rate"].reindex(days, method="ffill").fillna(0.0).shift(1).fillna(0.0) / 100.0 / 365.0
    q = q42_daily(ctx, lab.US_SPOT)
    if start is not None:  # Q42 keeps its full warm-up; everything is scored from start
        keep = days >= start
        days, rf, q = days[keep], rf[keep], q[keep]
        close, w = {c: x[keep] for c, x in close.items()}, {c: x[keep] for c, x in w.items()}
    n = len(days)
    fu, fs = lab.US_FUTURES, lab.US_FUTURES_STRESS
    turn = fu.taker_bps + fu.slip_bps
    ex = {"base": S.sleeve(close, w, turn, fu.funding_bps_h), "cost_2x": S.sleeve(close, w, 2 * turn, fu.funding_bps_h),
          "stress": S.sleeve(close, w, fs.taker_bps + fs.slip_bps, fs.funding_bps_h),
          "gross": S.sleeve(close, w, 0.0, 0.0),
          "delay": S.sleeve(close, {c: x.shift(1).fillna(0.0) for c, x in w.items()}, turn, fu.funding_bps_h)}
    books = {"Q42": q, "LINE": 0.8 * q + 0.2 * rf, "BOOK": 0.8 * q + 0.2 * (ex["base"] + rf),
             "BOOK_stress": 0.8 * q + 0.2 * (ex["stress"] + rf)}
    keys = ("geo_monthly_pct", "max_dd_pct", "sharpe", "worst_month_pct")
    met = {}
    for k, r in books.items():
        m = ctx["extended_metrics"](r, ctx["reg"])
        met[k] = {x: float(m[x]) for x in keys} | {"worst_day_pct": float(r.min() * 100)} | {
            f"y{y}_pct": float(((1 + g).prod() - 1) * 100) for y, g in r.groupby(r.index.year)}

    blocks = [float(ex["base"].iloc[te[10:]].mean()) * 1e4
              for _, te in FS.purged_embargoed_splits(n, 5, purge_bars=10, embargo_bars=10)]
    share = S64.bootstrap_share(books["BOOK"], books["LINE"], seed=seed)
    dsr = float(lab.deflated_sharpe(books["BOOK"], n_dsr))
    rng, real = np.random.default_rng(seed), sharpe(ex["base"])
    fake = []
    for k in rng.integers(60, n - 60, 500, endpoint=True):
        shifted = {c: pd.Series(np.roll(x.to_numpy(), k), index=days) for c, x in w.items()}
        fake.append(sharpe(S.sleeve(close, shifted, turn, fu.funding_bps_h)))
    beaten = float(np.mean(np.array(fake) < real))
    b, ln, q_ = met["BOOK"], met["LINE"], met["Q42"]
    checks = {
        "1_sleeve_sharpe": real >= 0.50,
        "2_book_sharpe": b["sharpe"] >= ln["sharpe"] + 0.05 and b["sharpe"] >= q_["sharpe"] + 0.05,
        "3_dd": b["max_dd_pct"] >= ln["max_dd_pct"] - 0.5,
        "4_stress": float(ex["stress"].mean()) > 0 and met["BOOK_stress"]["sharpe"] >= ln["sharpe"],
        "5_cost_2x": float(ex["cost_2x"].mean()) > 0, "6_blocks_4of5": sum(x > 0 for x in blocks) >= 4,
        f"7_bootstrap_{share_min * 100:g}": share >= share_min, "8_dsr_0.80": dsr >= 0.80,
        "9_delay": float(ex["delay"].mean()) > 0, f"10_placebo_{share_min * 100:g}": beaten >= share_min}
    checks = {k: bool(v) for k, v in checks.items()}
    checks["PASS"] = all(checks.values())

    e, yrs = ex["base"], n / 365.25
    return {"n_dsr": n_dsr, "window": [str(days[0].date()), str(days[-1].date())], "checks": checks, "books": met,
            "sleeve_excess": {k: {"sharpe": sharpe(r), "mean_pct_year": float(r.mean() * 36500)} for k, r in ex.items()},
            "sleeve_by_year_pct": {str(y): float(((1 + g).prod() - 1) * 100) for y, g in e.groupby(e.index.year)},
            "sleeve_worst_day_pct": float(e.min() * 100), "block_mean_bps": blocks, "bootstrap_share": share, "dsr": dsr,
            "placebo": {"beaten": beaten, "mean": float(np.mean(fake)), "max": float(np.max(fake))},
            "corr_q42": float(e.corr(q)), "turnover_per_year": float(sum(x.diff().abs().sum() for x in w.values()) / yrs),
            "mean_gross": float(sum(x.abs().mean() for x in w.values()))}


def rank_corr(z: pd.Series, close: pd.Series) -> dict:
    """Description only: rank correlation of z with the next 1, 5 and 20-day log move."""
    lc = np.log(close)
    return {str(k): float(z.corr(lc.shift(-k) - lc, method="spearman")) for k in (1, 5, 20)}


def evaluate(data: dict) -> dict:
    ctx, close, binance = data["ctx"], data["close"], data["binance"]
    days = ctx["btc"].index
    assert all(s.index.max() < lab.DISCOVERY_END for d in (close, binance) for s in d.values())
    missing = {c: int((~days.isin(binance[c].index)).sum()) for c in COINS}
    if max(missing.values()) > 5:
        raise SystemExit(f"missing klines: {missing}")
    g = {c: S.gap(close[c], binance[c]) for c in COINS}
    idx = g["BTC"].index.intersection(g["ETH"].index)
    sig = S.signal(g["BTC"].reindex(idx), g["ETH"].reindex(idx))
    w = {c: x.reindex(days).ffill().fillna(0.0) for c, x in S.weights(S.held(sig["z"])).items()}
    s = sig.reindex(days)
    common = (g["BTC"] + g["ETH"]).reindex(days) / 2
    return {"prereg": "PREREG69", "n_trials": 852, **judge_sleeve(ctx, w, 69), "missing_klines": missing,
            "rel_std_bps": float(s["rel"].std() * 1e4), "common_gap_std_bps": float(common.std() * 1e4),
            "rank_corr_next": rank_corr(s["z"], ctx["btc"]["c"] / ctx["eth"]["c"].reindex(days))}


def load() -> dict:
    close = {c: lock(lab.resample(lock(lab.load_candles(product=f"{c}-USD", since=None)), "1D"))["c"] for c in COINS}
    return {"ctx": AD._load_real_market_context(), "close": close, "binance": {c: load_klines("spot", c) for c in COINS}}


def main() -> None:
    path = os.path.join(HERE, "results", "round69.json")
    if os.path.exists(path):
        raise SystemExit("round69.json exists: PREREG69 runs once")
    data = load()
    integrity(data["ctx"])
    out = evaluate(data)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
