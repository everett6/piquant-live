"""Run PREREG85 once: the Fed's expected path from the 2-year yield, BTC and ETH. Writes results/round85.json.

`--fetch` only downloads DGS2 and DFEDTARU up to 2025-06-30; it reads nothing and charges no trial.
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np
import pandas as pd

import auto_discover as AD
import fed_data as F
import lab
import run_round69 as R69
from run_round66 import COINS, integrity, lock
from strategies69 import held
from strategies80 import zscore

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.expanduser("~/piquant-data/macro")
BTC_DAILY = os.path.expanduser("~/piquant-collect/daily_csv/BTC-USD_1D.csv")
LAST = "2025-06-30"
EVENTS_FROM = pd.Timestamp("2016-01-01", tz="UTC")
N_DSR = 1330  # 1008 + 953 - 854, plus the engine's 223 trials on the same window
MAX_GAP_DAYS = 7


def fetch() -> None:
    for sid in F.SERIES:
        s = F.fetch_fred(sid, start="2015-01-01", end=LAST)
        s.to_csv(os.path.join(DATA, f"{sid}.csv"), index_label="date")
        print(sid, len(s), s.index[0].date(), s.index[-1].date())


def read(sid: str) -> pd.Series:
    s = pd.read_csv(os.path.join(DATA, f"{sid}.csv"), index_col=0).iloc[:, 0]
    s.index = pd.to_datetime(s.index, utc=True)
    return lock(s)


def weight(y2: pd.Series, upper: pd.Series, days: pd.DatetimeIndex) -> tuple[pd.Series, pd.Series]:
    """(0.5 * held(z), z) on `days`; a(t) = Y(t-22) - Y(t-1), built on calendar days from the first yield."""
    cal = pd.date_range(y2.index[0], days[-1], freq="D")
    z = zscore(-F.fed_features(y2, upper, cal)["ust2y_chg_21d"])
    return (0.5 * held(z)).reindex(days).fillna(0.0), z.reindex(days)


def events(upper: pd.Series, close: pd.Series) -> dict:
    """BTC around every Fed rate change since 2016, next to the same horizons over all days (description only)."""
    lc = np.log(close)
    hz = {"day0": lc - lc.shift(1), "d1_5": lc.shift(-5) - lc, "d1_20": lc.shift(-20) - lc}
    dec = F.rate_decisions(upper)
    dec = dec[dec["announced"] >= EVENTS_FROM]
    rows = [{"announced": str(d.date()), "change_bp": int(bp), **{k: float(h.get(d, np.nan)) for k, h in hz.items()}}
            for d, bp in zip(dec["announced"], dec["change_bp"])]
    out = {"all_days": {k: {"mean": float(h.mean()), "n": int(h.notna().sum())} for k, h in hz.items()}, "events": rows}
    for kind, sel in (("cuts", lambda r: r["change_bp"] < 0), ("hikes", lambda r: r["change_bp"] > 0)):
        g = pd.DataFrame([r for r in rows if sel(r)])
        out[kind] = {"count": len(g), **{k: {"mean": float(g[k].mean()), "median": float(g[k].median()),
                                             "n": int(g[k].notna().sum())} for k in hz}}
    return out


def evaluate(data: dict) -> dict:
    ctx, y2, upper = data["ctx"], data["DGS2"], data["DFEDTARU"]
    days = ctx["btc"].index
    obs = y2.index[y2.index >= days[0] - pd.Timedelta(days=MAX_GAP_DAYS)]
    gap = int(obs.to_series().diff().max().days)
    if gap > MAX_GAP_DAYS:
        raise SystemExit(f"DGS2 has a {gap}-day gap in the scored window")
    w1, z = weight(y2, upper, days)
    w = {c: w1 for c in COINS}
    coins = {}
    for c in COINS:
        close = (ctx["btc"] if c == "BTC" else ctx["eth"])["c"].reindex(days).ffill()
        lc, h = np.log(close), w1 / 0.5
        coins[c] = {"rank_corr_next": R69.rank_corr(z, close), "corr_z_past21": float(z.corr(lc - lc.shift(21))),
                    "corr_z_trend": float(z.corr(ctx["dual_1x"][c].reindex(days))),
                    "share_long": float((h > 0).mean()), "share_short": float((h < 0).mean()),
                    "share_flat": float((h == 0).mean())}
    return {"prereg": "PREREG85", "n_trials": 953, "dgs2_max_gap_days": gap,
            **R69.judge_sleeve(ctx, w, 85, share_min=0.95, n_dsr=N_DSR), "coins": coins,
            "fed_events_btc": events(upper, data["btc_daily"])}


def load() -> dict:
    btc = pd.read_csv(BTC_DAILY, index_col=0)
    btc.index = pd.to_datetime(btc.index, utc=True)
    return {"ctx": AD._load_real_market_context(), "btc_daily": lock(btc)["c"],
            **{sid: read(sid) for sid in F.SERIES}}


def main() -> None:
    if "--fetch" in sys.argv:
        fetch()
        return
    path = os.path.join(HERE, "results", "round85.json")
    if os.path.exists(path):
        raise SystemExit("round85.json exists: PREREG85 runs once")
    data = load()
    assert all(data[k].index.max() < lab.DISCOVERY_END for k in (*F.SERIES, "btc_daily"))
    integrity(data["ctx"])
    out = evaluate(data)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
