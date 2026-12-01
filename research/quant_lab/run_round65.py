"""Run PREREG65 once: BTC/ETH split inside C1 vs equal halves, spot-perp basis counted. Writes results/round65.json."""
from __future__ import annotations

import glob
import json
import os
import zipfile

import numpy as np
import pandas as pd

import auto_discover as AD
import feature_store as FS
import lab
import strategies19 as S19
import strategies65 as S
from run_round19 import START, load_funding

HERE = os.path.dirname(os.path.abspath(__file__))
KLINES = os.path.expanduser("~/piquant-collect/klines_binance")
DISCOVERY_STATE_TRIALS = 987  # nightly state on the Pi: 950 stored + 37 migrated at its next save (read 2026-11-30)
N_DSR = max(1000, DISCOVERY_STATE_TRIALS) + 3
ARMS = ("REF", "TILT")


def lock(x):
    x = x[(x.index >= START) & (x.index < lab.DISCOVERY_END)]
    assert x.index.max() < lab.DISCOVERY_END
    return x


def load_klines(market: str, coin: str) -> pd.Series:
    """Daily closes from Binance's monthly zips (header row or not, milliseconds or microseconds)."""
    out = {}
    for path in sorted(glob.glob(os.path.join(KLINES, f"{market}-{coin}USDT-1d-*.zip"))):
        with zipfile.ZipFile(path) as z, z.open(z.namelist()[0]) as fh:
            for line in fh.read().decode().splitlines():
                p = line.split(",")
                if p[0].isdigit():
                    t = int(p[0])
                    out[pd.Timestamp(t, unit="us" if t > 10**14 else "ms", tz="UTC")] = float(p[4])
    return lock(pd.Series(out).sort_index())


def load() -> dict:
    d = {c: lock(lab.resample(lab.load_candles(product=f"{c}-USD", since=None), "1D")) for c in ("BTC", "ETH")}
    f = {c: lock(load_funding(f"{c}USDT")) for c in ("BTC", "ETH")}
    px = {(m, c): load_klines(m, c) for m in ("spot", "futures") for c in ("BTC", "ETH")}
    return {"d": d, "f": f, "px": px, "ctx": AD._load_real_market_context()}


def mean_share(diff: pd.Series, block: int = 20, draws: int = 4000, seed: int = 65) -> float:
    x, n = diff.to_numpy(float), len(diff)
    g, k = np.random.default_rng(seed), int(np.ceil(n / block))
    return float(np.mean([x[((g.integers(0, n, k)[:, None] + np.arange(block)) % n).ravel()[:n]].mean() > 0
                          for _ in range(draws)]))


def short(r: pd.Series) -> dict:
    s = S19.stats(r)
    return {"ann_pct": s["ann"] * 100, "max_dd_pct": s["max_dd"] * 100,
            "sharpe": float(r.mean() / r.std() * np.sqrt(365)), "worst_day_pct": float(r.min() * 100),
            "worst_day": str(r.idxmin().date()), "years_pct": {
                str(y): float(((1 + g).prod() - 1) * 100) for y, g in r.groupby(r.index.year)}}


def evaluate(data: dict) -> dict:
    d, f, px, ctx = data["d"], data["f"], data["px"], data["ctx"]
    idx = d["BTC"].index
    assert idx.equals(d["ETH"].index) and idx[-1] < lab.DISCOVERY_END
    basis, missing = {}, {}
    for c in ("BTC", "ETH"):
        b = (px["futures", c] / px["spot", c] - 1).reindex(idx)
        missing[c] = int(b.isna().sum())
        assert missing[c] <= 5, missing
        basis[c] = b
    fd = {c: f[c].groupby(f[c].index.floor("D")).sum().reindex(idx, fill_value=0.0) for c in ("BTC", "ETH")}
    target = S.target_weight(fd["BTC"], fd["ETH"])
    w = {"REF": pd.Series(0.5, index=idx), "TILT": S.banded(target)}
    br = {c: S.basis_return(basis[c]) for c in ("BTC", "ETH")}

    out, rets = {}, {}
    for cn, cost in (("base", S19.BASE), ("stress", S19.STRESS)):
        books = {c: S19.coin_returns(d[c], f[c], "C1", cost) for c in ("BTC", "ETH")}
        plain = S19.portfolio([books["BTC"], books["ETH"]])
        assert np.allclose(S.carry_book(books["BTC"]["r"], books["ETH"]["r"], w["REF"], cost), plain, rtol=0, atol=1e-12)
        rets[cn, "NOBASIS"] = plain
        rb = {c: books[c]["r"] + br[c] for c in ("BTC", "ETH")}
        for a in ARMS:
            rets[cn, a] = S.carry_book(rb["BTC"], rb["ETH"], w[a], cost)
        rets[cn, "TILT_5x"] = S.carry_book(rb["BTC"], rb["ETH"], w["TILT"], cost, 5.0)
        out[cn] = {a: short(rets[cn, a]) for a in ("NOBASIS", "REF", "TILT", "TILT_5x")}

    diff = rets["base", "TILT"] - rets["base", "REF"]
    blocks = [float(diff.iloc[te[10:]].sum() * 100) for _, te in
              FS.purged_embargoed_splits(len(idx), 5, purge_bars=10, embargo_bars=10)]
    share, dsr = mean_share(diff), lab.deflated_sharpe(diff, N_DSR)
    b, s = out["base"], out["stress"]
    checks = {
        "1_base_0.50": b["TILT"]["ann_pct"] >= b["REF"]["ann_pct"] + 0.50,
        "2_stress_0.30": s["TILT"]["ann_pct"] >= s["REF"]["ann_pct"] + 0.30,
        "3_dd_0.2": all(x["TILT"]["max_dd_pct"] >= x["REF"]["max_dd_pct"] - 0.2 for x in (b, s)),
        "4_moves_5x": b["TILT_5x"]["ann_pct"] >= b["REF"]["ann_pct"],
        "5_blocks_4of5": sum(x > 0 for x in blocks) >= 4,
        "6_bootstrap_95": share >= 0.95, "7_dsr_0.80": dsr >= 0.80}
    checks = {k: bool(v) for k, v in checks.items()}
    checks["PASS"] = all(checks.values())

    q42 = {}
    for cost, vn in ((lab.US_SPOT, "spot"), (lab.US_FUTURES, "futures")):
        for a in ("NOBASIS", "REF", "TILT"):
            r, _, _ = ctx["S36"].simulate_qd_carry_portfolio(
                ctx["btc"], ctx["eth"], ctx["dual_1x"]["BTC"], ctx["dual_1x"]["ETH"],
                rets["base", a].reindex(ctx["btc"].index).fillna(0.0), ctx["rate"], trend_share=0.60, carry_share=0.40,
                taker_bps=cost.taker_bps, slip_bps=cost.slip_bps, funding_bps_h=cost.funding_bps_h,
                use_taper=True, dd_start=0.06, dd_full=0.20, dd_floor=0.40)
            m = ctx["extended_metrics"](r, ctx["reg"])
            q42[f"{vn}_{a}"] = {k: float(m[k]) for k in ("geo_monthly_pct", "max_dd_pct", "sharpe", "calmar")}

    days = {f"{c}_below_{t}pct": int((basis[c] * 100 < -t).sum()) for c in ("BTC", "ETH") for t in (0.25, 0.75)}
    term = 0.5 * (br["BTC"] + br["ETH"])
    yrs = len(idx) / 365.25
    return {"prereg": "PREREG65", "n_trials": 848, "n_dsr": N_DSR, "window": [str(idx[0].date()), str(idx[-1].date())],
            "checks": checks, "results": out, "diff_sharpe": float(diff.mean() / diff.std() * np.sqrt(365)),
            "dsr_diff": dsr, "bootstrap_share": share, "block_diff_pct": blocks, "missing_kline_days": missing,
            "basis_term": {"worst_day_pct": float(term.min() * 100), "worst_day": str(term.idxmin().date()),
                           "total_pct": float(term.sum() * 100), "std_daily_pct": float(term.std() * 100),
                           "basis_min_pct": {c: float(basis[c].min() * 100) for c in basis},
                           "basis_max_pct": {c: float(basis[c].max() * 100) for c in basis}, **days},
            "moves_per_year": float((w["TILT"].diff().abs() > 0).sum() / yrs), "mean_w_btc": float(w["TILT"].mean()),
            "funding_spread_corr": float(fd["BTC"].corr(fd["ETH"])), "q42": q42}


def main() -> None:
    path = os.path.join(HERE, "results", "round65.json")
    if os.path.exists(path):
        raise SystemExit("round65.json exists: PREREG65 runs once")
    out = evaluate(load())
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
