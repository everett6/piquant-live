"""Run PREREG72 Stage 1 once: Q51 at US retail costs (SGOV instead of Binance carry), plus KMLM/DBMF, PDBC, USDU.

Every input is cut at lab.DISCOVERY_END before any calculation. Writes results/round72.json.
"""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

import lab
import strategies5 as S5
import strategies19 as S19
import strategies35 as S35
import strategies40 as S40
from etf_discover import load_etf_closes
from feature_store import purged_embargoed_splits
from run_round7 import cut
from run_round19 import START, load_funding
from run_round33 import DTB3, geo
from run_round51 import _load_daily_csv, simulate_multi_asset_volparity_spot as q51

HERE = os.path.dirname(os.path.abspath(__file__))
END = lab.DISCOVERY_END
S1 = pd.Timestamp("2020-06-01", tz="UTC")
N_TRIALS = 855
ETFS = ("SGOV", "DBMF", "KMLM", "PDBC", "USDU")
LAUNCH = {"SGOV": "2020-05-26", "DBMF": "2019-05-08", "KMLM": "2020-12-02", "PDBC": "2014-11-07", "USDU": "2013-12-18"}
ETF_BPS = {"SGOV": 1.0, "DBMF": 5.0, "PDBC": 5.0, "KMLM": 15.0, "USDU": 10.0}  # base; stress x3
CRYPTO_BPS = {"base": (60.0, 1.0), "stress": (80.0, 1.0)}
Q51_Y2022_PUBLISHED = -0.8647151286607954  # results/round51.json, Q51 y2022_geo_monthly_pct (before the holdout)


def load_crypto():
    paths = {"BTC": "~/piquant-collect/daily_csv/BTC-USD_1D.csv", "ETH": "~/piquant-collect/daily_csv/ETH-USD_1D.csv",
             "SOL": "~/piquant-data/alts/SOL.csv"}
    full = {c: (lambda x: x[x.index < END])(_load_daily_csv(p)) for c, p in paths.items()}
    assert all(x.index.max() < END for x in full.values())
    d = {c: x[x.index >= START] for c, x in full.items()}
    pos = {}
    for c in d:
        qd = pd.Series(S35.coherence_positions(full[c], lev=1.0), index=full[c].index)
        r3 = pd.Series(S40.r3_fastexit_qd_positions(full[c], lev=1.0), index=full[c].index)
        pos[c] = (0.5 * (qd + r3)).reindex(d[c].index)
    return d, pos


def load_etfs() -> pd.DataFrame:
    px = load_etf_closes(tickers=ETFS, end=str(END.date()))
    assert px.index.max() < END
    for t in ETFS:
        first = px[t].first_valid_index()
        lag = int(((px.index >= pd.Timestamp(LAUNCH[t], tz="UTC")) & (px.index < first)).sum())
        assert lag <= 10, f"{t}: first close {first.date()} is {lag} trading days after launch"
        s = px[t][px.index >= first]
        runs = s.isna().astype(int).groupby(s.notna().cumsum()).sum()
        assert runs.max() <= 5, f"{t}: gap of {runs.max()} trading days"
        r = s.ffill().pct_change().abs()
        assert not (r > 0.25).any(), f"{t}: daily move above 25% on {r.idxmax().date()}"
    return px


def run_q51(d, pos, carry, rate, taker, slip):
    r, _, _ = q51(d, pos, carry, rate, trend_share=0.60, carry_share=0.40, taker_bps=taker, slip_bps=slip,
                  funding_bps_h=0.0, dd_start=0.06, dd_full=0.20, dd_floor=0.40, vol_window=20)
    return r


def to_nyse(r_crypto: pd.Series, days: pd.DatetimeIndex) -> pd.Series:
    """Compound crypto-day returns after the last NYSE day up to and including this one."""
    eq = (1.0 + r_crypto).cumprod().reindex(days, method="ffill")  # a missing crypto bar: the last close before it
    assert not eq.isna().any()
    return eq.pct_change().fillna(0.0)


def portfolio(rets: pd.DataFrame, targets, bps: dict[str, float]):
    """Fixed weights that drift; target set at each month's last day, traded at the next day's close."""
    days = rets.index
    month_end = pd.Series(days.to_period("M"), index=days)
    month_end = (month_end != month_end.shift(-1)).to_numpy()
    w = targets(days[0])
    out, cost_by = np.zeros(len(days)), {k: 0.0 for k in rets.columns}
    turn_by = dict(cost_by)
    pending = None
    for t, day in enumerate(days):
        r = rets.iloc[t]
        rp = sum(w[k] * r[k] for k in w)
        w = {k: w[k] * (1.0 + r[k]) / (1.0 + rp) for k in w}
        if pending is not None:
            tr = {k: abs(pending.get(k, 0.0) - w.get(k, 0.0)) for k in rets.columns}
            c = sum(tr[k] * bps[k] * 1e-4 for k in tr)
            for k in tr:
                turn_by[k] += tr[k]
                cost_by[k] += tr[k] * bps[k] * 1e-4
            rp -= c
            w, pending = dict(pending), None
        out[t] = rp
        if month_end[t]:
            pending = targets(day)
    years = len(days) / 252.0
    return pd.Series(out, index=days), {k: round(v / years, 4) for k, v in turn_by.items()}, \
        {k: round(v / years * 100, 3) for k, v in cost_by.items()}


def metrics(r: pd.Series) -> dict:
    eq = (1.0 + r).cumprod()
    years = len(r) / 252.0
    return {"cagr_pct": round((eq.iloc[-1] ** (1 / years) - 1) * 100, 3),
            "sharpe": round(float(r.mean() / r.std() * np.sqrt(252)), 3),
            "max_dd_pct": round(float((eq / eq.cummax() - 1).min() * 100), 2)}


def main() -> None:
    d, pos = load_crypto()
    px = load_etfs()
    raw = pd.read_csv(DTB3, parse_dates=["date"])
    rate = pd.Series(raw["rate"].to_numpy(float), index=raw["date"].dt.tz_localize("UTC")).dropna()
    rate = rate[rate.index < END]
    cidx = d["BTC"].index

    # Integrity: published Q51 (C1 carry, DTB3, 2+1 bps) reproduces its published 2022 figure on cut data.
    f = {c: (lambda s: s[s.index < END])(load_funding(f"{c}USDT")) for c in ("BTC", "ETH")}
    c1 = S19.portfolio([S19.coin_returns(d[c], f[c], "C1", S19.BASE) for c in ("BTC", "ETH")]).reindex(cidx).fillna(0.0)
    r_pub = run_q51(d, pos, c1, rate, 2.0, 1.0)
    y2022 = geo(S5.complete_months(cut(r_pub, "2022-01-01", "2023-01-01")))
    assert abs(y2022 - Q51_Y2022_PUBLISHED) < 1e-9, f"published Q51 not reproduced: 2022 {y2022} vs {Q51_Y2022_PUBLISHED}"

    # SGOV on the crypto calendar: its NYSE-day return on that date, 0 when NYSE is closed, DTB3/365 before launch.
    sgov_r = px["SGOV"].dropna().pct_change().fillna(0.0)
    sgov_c = pd.Series(0.0, index=cidx)
    sgov_c.loc[sgov_c.index.intersection(sgov_r.index)] = sgov_r.reindex(sgov_c.index.intersection(sgov_r.index))
    pre = cidx < px["SGOV"].first_valid_index()
    sgov_c[pre] = (rate.reindex(cidx, method="ffill").fillna(0.0) / 100.0 / 365.0)[pre]
    zero = pd.Series(0.0, index=cidx)

    days = px.index[(px.index >= S1) & (px.index < END)]
    etf_r = px.ffill().pct_change().reindex(days).fillna(0.0)
    etf_r.iloc[0] = 0.0  # bought at the first day's close, so its return is not held

    def sleeves(taker, slip):
        out = etf_r.copy()
        out["Q51"] = to_nyse(run_q51(d, pos, sgov_c, zero, taker, slip), days)
        return out

    kmlm_first = px["KMLM"].first_valid_index()

    def tgt_p(day):
        mf = {"KMLM": 0.10, "DBMF": 0.10} if day >= kmlm_first else {"KMLM": 0.0, "DBMF": 0.20}
        return {"Q51": 0.50, **mf, "PDBC": 0.10, "USDU": 0.10, "SGOV": 0.10}

    def tgt_b(_day):
        return {"Q51": 0.50, "KMLM": 0.0, "DBMF": 0.0, "PDBC": 0.0, "USDU": 0.0, "SGOV": 0.50}

    res = {}
    for level, mult in (("base", 1.0), ("stress", 3.0)):
        taker, slip = CRYPTO_BPS[level]
        sl = sleeves(taker, slip)
        bps = {k: v * mult for k, v in ETF_BPS.items()} | {"Q51": taker + slip}
        rp, turn_p, cost_p = portfolio(sl, tgt_p, bps)
        rb, turn_b, cost_b = portfolio(sl, tgt_b, bps)
        res[level] = {"sleeves": sl, "P": rp, "B": rb, "turn_P": turn_p, "cost_P": cost_p, "turn_B": turn_b, "cost_B": cost_b}

    base, stress = res["base"], res["stress"]
    sl, rp, rb = base["sleeves"], base["P"], base["B"]
    mp, mb, mq, ms = metrics(rp), metrics(rb), metrics(sl["Q51"]), metrics(sl["SGOV"])
    msp, msb = metrics(stress["P"]), metrics(stress["B"])
    dsr = round(lab.deflated_sharpe(rp, N_TRIALS), 4)
    blocks = []
    for _, test in purged_embargoed_splits(len(days), 5, 10, 10):
        blocks.append([metrics(rp.iloc[test])["sharpe"], metrics(rb.iloc[test])["sharpe"]])

    checks = {  # bool(): numpy bools are not JSON
        "1_q51us_cagr_gt_sgov_and_sharpe_ge_0p50": mq["cagr_pct"] > ms["cagr_pct"] and mq["sharpe"] >= 0.50,
        "2_P_sharpe_ge_B_plus_0p10": mp["sharpe"] >= mb["sharpe"] + 0.10,
        "3_P_dd_shallower_than_B": mp["max_dd_pct"] > mb["max_dd_pct"],
        "4_P_cagr_ge_B_minus_1": mp["cagr_pct"] >= mb["cagr_pct"] - 1.0,
        "5_P_dsr_ge_0p80": dsr >= 0.80,
        "6_stress_P_cagr_pos_and_sharpe_ge_B": msp["cagr_pct"] > 0 and msp["sharpe"] >= msb["sharpe"],
        "7_P_sharpe_ge_B_in_3_of_5_blocks": sum(p >= b for p, b in blocks) >= 3,
    }
    checks = {k: bool(v) for k, v in checks.items()}

    # Reported, not judged.
    def q51_cagr(carry, rt, taker, slip):
        return metrics(to_nyse(run_q51(d, pos, carry, rt, taker, slip), days))

    drag = {"published_3bps_c1_dtb3": q51_cagr(c1, rate, 2.0, 1.0),
            "fee61_c1_dtb3": q51_cagr(c1, rate, 60.0, 1.0),
            "fee61_sgov_dtb3": q51_cagr(sgov_c, rate, 60.0, 1.0),
            "q51us_fee61_sgov_idle0": mq,
            "q51us_resting_43p5": q51_cagr(sgov_c, zero, 43.5, 0.0)}
    live = {k: sl.index > (kmlm_first if k == "KMLM" else S1) for k in sl.columns}
    sleeve_stats = {k: metrics(sl[k][live[k]]) | {"corr_with_q51": round(float(sl[k][live[k]].corr(sl["Q51"][live[k]])), 3)}
                    for k in sl.columns}
    years = {str(y): {"P": round(((1 + rp[rp.index.year == y]).prod() - 1) * 100, 2),
                      "B": round(((1 + rb[rb.index.year == y]).prod() - 1) * 100, 2)} for y in sorted(set(days.year))}
    dd2022 = {k: metrics(s[s.index.year == 2022])["max_dd_pct"] for k, s in (("P", rp), ("B", rb))}

    out = {
        "prereg": "PREREG72", "stage": 1, "n_trials": N_TRIALS,
        "window": [str(days[0].date()), str(days[-1].date())], "n_days": len(days),
        "integrity": {"q51_published_2022_geo_monthly": y2022, "kmlm_first": str(kmlm_first.date()),
                      "etf_first": {t: str(px[t].first_valid_index().date()) for t in ETFS}},
        "base": {"P": mp, "B": mb, "Q51_US": mq, "SGOV": ms, "P_dsr_855": dsr},
        "stress": {"P": msp, "B": msb},
        "blocks_sharpe_P_B": blocks,
        "checks": checks, "overall_pass": all(checks.values()),
        "reported": {"q51_cost_drag": drag, "sleeves": sleeve_stats, "calendar_years_pct": years,
                     "max_dd_2022_pct": dd2022, "turnover_per_year_P": base["turn_P"],
                     "cost_pct_per_year_P": base["cost_P"], "cost_pct_per_year_B": base["cost_B"]},
    }
    path = os.path.join(HERE, "results", "round72.json")
    with open(path, "w") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps({k: out[k] for k in ("base", "stress", "checks", "overall_pass")}, indent=2))


if __name__ == "__main__":
    main()
