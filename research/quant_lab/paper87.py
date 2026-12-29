"""PREREG87: the inputs and the trend sleeve (shared by the evolution and the forward paper record), and the nightly
paper step. `python paper87.py` appends each newly completed UTC daily close to results/paper87.json, once; days are
never recomputed. It records nothing before its first run and does nothing until oe_engine87/best_program.py exists."""
from __future__ import annotations

import hashlib
import json
import os
import sys

import numpy as np
import pandas as pd

import auto_discover as AD
import feature_store as FS
import lab
import multimodal_features as MF
import strategies36 as S36
from run_round33 import DTB3
from shadow_paper_eval import _normalize_daily_df

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "oe_engine"))
import sandbox as SB  # noqa: E402

ENGINE = os.path.join(HERE, "oe_engine87")
SEED_PROGRAM, BEST_PROGRAM = (os.path.join(ENGINE, f) for f in ("initial_program.py", "best_program.py"))
LEDGER = os.path.join(HERE, "results", "paper87.json")
PX_START = pd.Timestamp("2019-01-01", tz="UTC")
BOOK_START = pd.Timestamp("2020-01-01", tz="UTC")
ACTIVE_DAYS, MAX_WAIT_DAYS = 90, 365


def inputs(until: pd.Timestamp, csv_dir: str = "~/piquant-collect/daily_csv") -> tuple[dict, pd.DataFrame]:
    """px (ETH on BTC's rows) and the 29 discovery features, rows from 2019-01-01 to before `until`."""
    btc = _normalize_daily_df(AD._load_daily_candles("BTC-USD", lab, until=until))
    eth = _normalize_daily_df(AD._load_daily_candles("ETH-USD", lab, until=until))
    btc = btc[btc.index <= eth.index[-1]]  # a day ETH has not arrived for waits a night; ffill would freeze ETH on it
    eth = eth.reindex(btc.index).ffill()
    mm = MF.load_multimodal_csv(os.path.join(os.path.expanduser(csv_dir), "multimodal_1D.csv"))
    f = FS.build_unified_features(btc, eth, multimodal=_normalize_daily_df(mm) if not mm.empty else mm)
    if "funding_skew_z20" not in f.columns and "fund_spread_be" in f.columns:
        f = f.copy()
        f["funding_skew_z20"] = AD.compute_funding_skew_z20(f["fund_spread_be"])
    keep = btc.index >= PX_START
    return {"BTC": btc[keep], "ETH": eth[keep]}, f.reindex(btc.index)[list(AD.FEATURE_FAMILY)][keep]


def rate() -> pd.Series:
    raw = pd.read_csv(DTB3, parse_dates=["date"])
    return pd.Series(raw["rate"].to_numpy(dtype=float), index=raw["date"].dt.tz_localize("UTC")).dropna()


def sleeve(px: dict, pos: dict, cash: pd.Series, cost=lab.US_SPOT) -> pd.Series:
    """The trend sleeve alone, days from 2020-01-01: half each coin's slot, idle cash at DTB3, no carry, no taper."""
    days = px["BTC"].index[px["BTC"].index >= BOOK_START]
    pb, pe = (pd.Series(pos[c], index=px[c].index) for c in ("BTC", "ETH"))
    r, _, _ = S36.simulate_qd_carry_portfolio(px["BTC"].loc[days], px["ETH"].loc[days], pb, pe,
                                              pd.Series(0.0, index=days), cash, trend_share=1.0, carry_share=0.0,
                                              taker_bps=cost.taker_bps, slip_bps=cost.slip_bps,
                                              funding_bps_h=cost.funding_bps_h, use_taper=False)
    return r


def max_dd(r: pd.Series) -> float:
    eq = (1 + r).cumprod()
    return float((eq / eq.cummax() - 1).min())


def record(led: dict, px: dict, f: pd.DataFrame, cash: pd.Series, today: pd.Timestamp) -> dict:
    """Add the days from led["start"] that are complete before `today` and not yet recorded; give the verdict once."""
    start = pd.Timestamp(led["start"], tz="UTC")
    ret, held = {}, {}
    for k, path in (("candidate", BEST_PROGRAM), ("seed", SEED_PROGRAM)):
        with SB.Runner(path) as run:
            pos = run.run(px, f)
        ret[k] = sleeve(px, pos, cash)
        held[k] = sum(pd.Series(p, index=px[c].index).shift(1).fillna(0.0) for c, p in pos.items())
    for d in ret["seed"].index[(ret["seed"].index >= start) & (ret["seed"].index < today)]:
        led["days"].setdefault(str(d.date()), {"candidate": float(ret["candidate"][d]), "seed": float(ret["seed"][d]),
                                               "active": bool(held["candidate"][d] > 0 or held["seed"][d] > 0)})
    led.pop("feed_nan_last_row", None)  # dropped 2026-12-11: gaps are filled forward, so it never fired
    days = pd.DataFrame(led["days"]).T.sort_index()
    led["active_days"] = int(days["active"].sum()) if len(days) else 0
    if "verdict" not in led and len(days):
        if led["active_days"] >= ACTIVE_DAYS:
            upto = days.iloc[:int(np.flatnonzero(days["active"].to_numpy())[ACTIVE_DAYS - 1]) + 1]
            act = upto[upto["active"].astype(bool)]
            tot = {k: float((1 + act[k].astype(float)).prod() - 1) for k in ("candidate", "seed")}
            dd = {k: max_dd(upto[k].astype(float)) for k in ("candidate", "seed")}
            ok = tot["candidate"] >= tot["seed"] and dd["candidate"] >= dd["seed"]
            led["verdict"] = {"on": upto.index[-1], "result": "PASS" if ok else "FAIL", "total_return": tot,
                              "max_dd": dd}
        elif (today - start).days > MAX_WAIT_DAYS:
            led["verdict"] = {"on": str(today.date()), "result": "NO VERDICT (fewer than 90 active days in 365)"}
    return led


def main() -> None:
    if not os.path.exists(BEST_PROGRAM):
        print("paper87: no candidate (PREREG87 did not reach paper)")
        return
    today = pd.Timestamp.now(tz="UTC").floor("D")  # rows before today are complete closes
    if os.path.exists(LEDGER):
        led = json.load(open(LEDGER, encoding="utf-8"))
    else:
        led = {"prereg": "PREREG87", "start": str(today.date()), "days": {}}
    # The verdict must be about the registered programs: a changed file would mix two programs in one ledger.
    sha = {os.path.basename(q): hashlib.sha256(open(q, "rb").read()).hexdigest() for q in (BEST_PROGRAM, SEED_PROGRAM)}
    if led.setdefault("program_sha256", sha) != sha:
        sys.exit(f"paper87: program files changed since the ledger began ({led['program_sha256']} != {sha}); not recording")
    px, f = inputs(today)
    led = record(led, px, f, rate(), today)
    AD._save_json(LEDGER, led)  # temp file, then rename: a power cut cannot leave half a ledger
    print(f"paper87: {len(led['days'])} days, {led['active_days']} active,"
          f" verdict {led.get('verdict', {}).get('result', 'pending')}")


if __name__ == "__main__":
    main()
