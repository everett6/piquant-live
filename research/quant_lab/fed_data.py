"""Fed data from FRED (free, no key): the 2-year Treasury yield (DGS2) and the fed funds target upper limit (DFEDTARU).

Parses FRED's CSV, lists the Fed's rate decisions, and builds two causal daily inputs for the discovery engine
(PREREG85): `ust2y_chg_21d = Y(t-1) - Y(t-22)` and `fed_rate_chg_91d = U(t) - U(t-91)`.
"""
from __future__ import annotations

import io
import os
import urllib.request

import pandas as pd

from feature_store import FED_COLS

FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd={start}"
SERIES = ("DGS2", "DFEDTARU")
DEFAULT_PATH = os.path.expanduser("~/piquant-collect/daily_csv/fed_1D.csv")
DTB3_PATH = os.path.expanduser("~/piquant-data/macro/DTB3.csv")  # idle-cash rate, read by the Go trend ledgers


def parse_fred_csv(text: str) -> pd.Series:
    """FRED's two-column CSV (date, value; '.' on market holidays) as a float series on UTC midnights, holidays dropped."""
    df = pd.read_csv(io.StringIO(text), na_values=["."])
    if df.shape[1] != 2 or df.empty:
        raise ValueError(f"not a FRED series CSV: columns {list(df.columns)}")
    vals = pd.to_numeric(df.iloc[:, 1], errors="coerce").to_numpy()
    return pd.Series(vals, index=pd.to_datetime(df.iloc[:, 0], utc=True), name=str(df.columns[1])).dropna()


def fetch_fred(sid: str, start: str = "2015-01-01", end: str | None = None, timeout_s: float = 60.0) -> pd.Series:
    url = FRED_URL.format(sid=sid, start=start) + (f"&coed={end}" if end else "")
    with urllib.request.urlopen(url, timeout=timeout_s) as resp:
        return parse_fred_csv(resp.read().decode("utf-8"))


def on_days(s: pd.Series, days: pd.DatetimeIndex) -> pd.Series:
    """Value on each day: the last observation on or before it (never back-filled)."""
    return s.reindex(s.index.union(days)).ffill().reindex(days)


def fed_features(y2: pd.Series, upper: pd.Series, days: pd.DatetimeIndex) -> pd.DataFrame:
    """The two engine inputs on `days`, built on a gap-free daily calendar so shifts count days, not rows.

    Y(t-1): FRED posts a day's yield on the next business day. U(t): the target takes effect the day after the decision.
    """
    full = pd.date_range(min(y2.index[0], upper.index[0], days.min()), days.max(), freq="D")
    y, u = on_days(y2, full), on_days(upper, full)
    out = pd.DataFrame({FED_COLS[0]: y.shift(1) - y.shift(22), FED_COLS[1]: u - u.shift(91)}, index=full)
    return out.reindex(days)


def rate_decisions(upper: pd.Series) -> pd.DataFrame:
    """Every change of the target: the announcement day (the day before it takes effect) and its size in basis points."""
    d = upper.diff()
    d = d[d.notna() & (d != 0)]
    return pd.DataFrame({"announced": d.index - pd.Timedelta(days=1), "change_bp": (d * 100).round().astype(int).to_numpy()})


def load(path: str = DEFAULT_PATH) -> tuple[pd.Series, pd.Series] | None:
    """(DGS2, DFEDTARU) from the nightly file, or None when it is missing."""
    if not os.path.isfile(path):
        return None
    df = pd.read_csv(path, index_col=0)
    df.index = pd.to_datetime(df.index, utc=True)
    return df["DGS2"].dropna(), df["DFEDTARU"].dropna()


def refresh(path: str = DEFAULT_PATH) -> str:
    """Nightly: fetch both series in full and replace the file. Never raises: a failed fetch keeps yesterday's file."""
    try:
        frame = pd.concat({sid: fetch_fred(sid) for sid in SERIES}, axis=1, sort=True)
    except Exception as exc:  # the nightly service stops at a failed step; stale Fed data must not stop it
        return f"kept old file ({type(exc).__name__}: {exc})"
    tmp = path + ".tmp"
    frame.to_csv(tmp, index_label="date")
    os.replace(tmp, path)
    return f"ok ({len(frame)} rows, last {frame.index.max().date()})"


def refresh_dtb3(path: str = DTB3_PATH) -> str:
    """Nightly: append the new days of the 3-month T-bill rate (date,rate). Old rows stay as they are. Never raises."""
    try:
        if os.path.isfile(path):
            try:
                old = pd.read_csv(path)
            except pd.errors.EmptyDataError:
                old = pd.DataFrame(columns=["date", "rate"])
        else:
            old = pd.DataFrame(columns=["date", "rate"])
        last = str(old["date"].iloc[-1]) if len(old) and "date" in old.columns else None
        new = fetch_fred("DTB3", start=last) if last else fetch_fred("DTB3", start="2014-01-01")
        if last:
            new = new[new.index > pd.Timestamp(last, tz="UTC")]
        rows = pd.DataFrame({"date": new.index.strftime("%Y-%m-%d"), "rate": new.to_numpy()})
        frame = pd.concat([old, rows]) if len(old) else rows
        if frame.empty:
            raise ValueError("no DTB3 rows returned")
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        tmp = path + ".tmp"
        frame.to_csv(tmp, index=False)
        os.replace(tmp, path)
    except Exception as exc:  # same rule as refresh(): a failed fetch keeps yesterday's file
        return f"kept old file ({type(exc).__name__}: {exc})"
    return f"ok (+{len(rows)}, last {frame['date'].iloc[-1]})"
