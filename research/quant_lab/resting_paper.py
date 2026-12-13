"""Forward paper ledger for PREREG71: would a resting order have filled Q42's daily trades? Paper only, places no orders.

Each nightly run takes the trades decided from START on whose hour is over, fetches that hour of public Coinbase candles and
appends one line per trade to results/resting_paper.jsonl. Targets are Q42's (no drawdown taper).
"""
from __future__ import annotations

import json
import os
import time
import urllib.request

import pandas as pd

import auto_discover as AD
import lab
import strategies35 as S35
import strategies40 as S40
import strategies71 as S71

HERE = os.path.dirname(os.path.abspath(__file__))
START = pd.Timestamp("2026-12-01", tz="UTC")  # first decision day; nothing before it is recorded
OUT = os.path.join(HERE, "results", "resting_paper.jsonl")
CSV_DIR = os.path.expanduser("~/piquant-collect/daily_csv")
URL = "https://api.exchange.coinbase.com/products/{}-USD/candles?granularity=60&start={}&end={}"
COINS = ("BTC", "ETH")
MIN_BARS = 30
FEES = {"A 40/80": (40.0, 80.0), "B 40/60": (40.0, 60.0)}


def fetch_hour(coin: str, day: pd.Timestamp) -> pd.DataFrame:
    """1-minute bars 00:00-01:02 UTC of `day` (rows: time, low, high, open, close, volume)."""
    url = URL.format(coin, day.strftime("%Y-%m-%dT00:00:00Z"), day.strftime("%Y-%m-%dT01:02:00Z"))
    for k in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "candle-fetch/1.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                rows = json.load(r)
            break
        except OSError:
            if k == 3:
                raise
            time.sleep(2 + 2 * k)
    df = pd.DataFrame(rows, columns=["t", "l", "h", "o", "c", "v"]).drop_duplicates("t").sort_values("t")
    df.index = pd.to_datetime(df.pop("t"), unit="s", utc=True)
    return df[(df.index >= day) & (df.index <= day + pd.Timedelta(minutes=62))]


def targets(daily: dict) -> pd.DataFrame:
    """Q42's dual-speed target per coin, on BTC's days."""
    d = {"BTC": daily["BTC"], "ETH": daily["ETH"].reindex(daily["BTC"].index).ffill()}
    return pd.DataFrame({c: 0.5 * (pd.Series(S35.coherence_positions(x, lev=1.0), index=x.index)
                                   + pd.Series(S40.r3_fastexit_qd_positions(x, lev=1.0), index=x.index)) for c, x in d.items()})


def kind(prev: float, now: float) -> str:
    return "exit" if now == 0 else "entry" if prev == 0 else "resize"


def new_rows(daily: dict, done: set, now: pd.Timestamp, fetch=fetch_hour) -> list[dict]:
    t = targets(daily)
    # A trade decided on day d rests until 01:01 on d+1; 65 minutes leaves time for the last candle.
    days = pd.date_range(START, (now - pd.Timedelta(days=1, minutes=65)).floor("D"), freq="D")
    # Both coins: targets() forward-fills ETH, so a gap there would look like a real trade.
    missing = [d for d in days if any(d not in daily[c].index for c in COINS)]
    if missing:
        raise SystemExit(f"daily bar missing for {missing[0].date()}: refresh the daily CSVs first")
    diff, rows = t.diff(), []
    for d in days:
        for c in COINS:
            x = float(diff.at[d, c])
            if not abs(x) > 1e-12 or (str(d.date()), c) in done:
                continue
            bars = fetch(c, d + pd.Timedelta(days=1))
            if len(bars) < MIN_BARS:
                print(f"skip {d.date()} {c}: only {len(bars)} bars, will retry")
                continue
            f = S71.fills(bars, pd.Series([x], index=[d])).iloc[0]
            rows.append({"day": str(d.date()), "coin": c, "kind": kind(float(t[c].shift(1).at[d]), float(t.at[d, c])), "trade": x,
                         "side": int(f["side"]), "p0": float(f["P0"]), "filled": bool(f["filled"]),
                         "minutes": None if pd.isna(f["minutes"]) else float(f["minutes"]), "gross_bps": float(f["gross_bps"]),
                         "bars": len(bars)})
    return rows


def summary(rows: list[dict]) -> dict:
    if not rows:
        return {"trades": 0}
    t = pd.DataFrame(rows)
    w = t["trade"].abs()

    def wm(x):
        return float((x * w).sum() / w.sum())
    out = {"trades": len(t), "filled_share": wm(t["filled"].astype(float)), "gross_cost_bps": wm(t["gross_bps"])}
    for name, (maker, taker) in FEES.items():
        out[f"saving_bps {name}"] = wm(1.0 + taker - t["gross_bps"] - t["filled"].map({True: maker, False: taker}))
    return out


def load_rows(path: str) -> list[dict]:
    # A damaged ledger stops the run: treating it as empty would overwrite the record.
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def save_rows(path: str, rows: list[dict]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"  # two hand runs must not interleave in one temp file
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.writelines(json.dumps(r) + "\n" for r in rows)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def main() -> None:
    rows = load_rows(OUT)
    daily = {c: AD._load_daily_candles(f"{c}-USD", lab, daily_csv_dir=CSV_DIR, until=None) for c in COINS}
    new = new_rows(daily, {(r["day"], r["coin"]) for r in rows}, pd.Timestamp.now(tz="UTC"))
    if new:
        save_rows(OUT, rows + new)
    print(json.dumps({"new": len(new), **summary(rows + new)}))


if __name__ == "__main__":
    main()
