"""Unit tests for shadow paper OOS evaluator (`shadow_paper_eval.py`)."""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd
import pytest

import multimodal_features as MF
import shadow_paper_eval as SPE


def _write_daily_dir(
    daily_dir,
    dates: pd.DatetimeIndex,
    btc_closes: np.ndarray,
    eth_closes: np.ndarray,
) -> str:
    d = daily_dir / "daily_csv"
    d.mkdir(parents=True, exist_ok=True)
    for name, closes in (("BTC-USD_1D.csv", btc_closes), ("ETH-USD_1D.csv", eth_closes)):
        df = pd.DataFrame(
            {
                "o": closes * 0.995,
                "h": closes * 1.01,
                "l": closes * 0.99,
                "c": closes,
                "v": np.full(len(closes), 1000.0),
            },
            index=dates,
        )
        df.index.name = "t"
        df.to_csv(str(d / name))

    mm = pd.DataFrame(0.0, index=dates, columns=list(MF.MULTIMODAL_COLS))
    mm.to_csv(str(d / "multimodal_1D.csv"))
    return str(d)


def test_empty_shadow_queue_writes_valid_atomic_state(tmp_path):
    shadow_p = str(tmp_path / "shadow_candidates.json")
    out_p = str(tmp_path / "shadow_paper_state.json")
    # Missing shadow file -> count=0
    state = SPE.evaluate_shadow_candidates(shadow_path=shadow_p, out_path=out_p, dry_run_synth=True)
    assert state["count"] == 0
    assert state["candidates"] == []
    assert os.path.exists(out_p)
    assert not os.path.exists(out_p + ".tmp")

    # Empty JSON list -> count=0
    with open(shadow_p, "w", encoding="utf-8") as fh:
        json.dump([], fh)
    state2 = SPE.evaluate_shadow_candidates(shadow_path=shadow_p, out_path=out_p, dry_run_synth=True)
    assert state2["count"] == 0
    assert state2["candidates"] == []


def test_zero_hindsight_date_cutoff_excludes_admission_day_and_prior(tmp_path):
    # 120 days of steady uptrend up to 2026-11-10 (admission day), then flat or crash after
    dates = pd.date_range("2026-07-15", "2026-11-15", freq="1D", tz="UTC")
    n = len(dates)
    entry_idx = int(dates.get_loc(pd.Timestamp("2026-11-10T00:00:00Z")))

    btc_c = 50000.0 * np.exp(0.004 * np.arange(n))
    eth_c = 2000.0 * np.exp(0.004 * np.arange(n))
    # Huge spike ON admission day 2026-11-10 -> must NOT be counted in OOS return!
    # Keep post-admission closes constant from 2026-11-10 onward -> ~0% gross return after admission
    btc_c[entry_idx:] = btc_c[entry_idx - 1] * 1.50
    eth_c[entry_idx:] = eth_c[entry_idx - 1] * 1.50

    daily_dir = _write_daily_dir(tmp_path, dates, btc_c, eth_c)
    shadow_p = str(tmp_path / "shadow_candidates.json")
    out_p = str(tmp_path / "shadow_paper_state.json")

    with open(shadow_p, "w", encoding="utf-8") as fh:
        json.dump(
            [
                {
                    "expr": "ema(btc_sma50_dist, 5) * 2.0",
                    "role": "overlay",
                    "venue": "spot",
                    "source": "symbolic",
                    "status": "SHADOW_PAPER_ONLY",
                    "timestamp_utc": "2026-11-10T09:15:00+00:00",
                },
                {
                    "expr": "ema(btc_sma50_dist, 5) * 2.0",
                    "role": "overlay",
                    "venue": "futures",
                    "source": "symbolic",
                    "status": "REJECTED",
                    "timestamp_utc": "2026-08-01T00:00:00+00:00",
                },
            ],
            fh,
        )

    state = SPE.evaluate_shadow_candidates(
        shadow_path=shadow_p,
        out_path=out_p,
        daily_csv_dir=daily_dir,
        dry_run_synth=False,
    )
    assert state["count"] == 1
    cand = state["candidates"][0]
    # Only 2026-11-11..2026-11-15 = 5 days strictly after 2026-11-10
    assert cand["live_days"] == 5
    assert cand["first_oos_day_utc"] == "2026-11-11"
    assert cand["last_oos_day_utc"] == "2026-11-15"
    # The +50% spike on 2026-11-10 must NOT inflate OOS return
    assert abs(cand["live_return_pct"]) < 1.0
    assert cand["health"] == "WARMUP"

    # Admission day AT or AFTER last available bar -> 0 OOS days
    with open(shadow_p, "w", encoding="utf-8") as fh:
        json.dump(
            [
                {
                    "expr": "ema(btc_sma50_dist, 5) * 2.0",
                    "role": "overlay",
                    "venue": "futures",
                    "status": "SHADOW_PAPER_ONLY",
                    "timestamp_utc": "2026-11-15T01:00:00+00:00",
                }
            ],
            fh,
        )
    state0 = SPE.evaluate_shadow_candidates(
        shadow_path=shadow_p,
        out_path=out_p,
        daily_csv_dir=daily_dir,
        dry_run_synth=False,
    )
    assert state0["candidates"][0]["live_days"] == 0
    assert state0["candidates"][0]["live_return_pct"] == 0.0
    assert state0["candidates"][0]["health"] == "WARMUP"


def test_health_states_warmup_healthy_decaying_killed(tmp_path):
    assert SPE.classify_health(live_days=13, live_max_dd_pct=-5.0, live_sharpe=2.0) == "WARMUP"
    assert SPE.classify_health(live_days=14, live_max_dd_pct=-5.0, live_sharpe=1.5) == "HEALTHY"
    assert SPE.classify_health(live_days=20, live_max_dd_pct=-15.1, live_sharpe=0.5) == "KILLED"
    assert SPE.classify_health(live_days=30, live_max_dd_pct=-5.0, live_sharpe=-0.51) == "KILLED"
    assert SPE.classify_health(live_days=30, live_max_dd_pct=-5.0, live_sharpe=0.29) == "DECAYING"
    assert SPE.classify_health(live_days=30, live_max_dd_pct=-5.0, live_sharpe=0.30) == "HEALTHY"

    # End-to-end KILLED via live_max_dd_pct < -15.0 on real-style daily CSV
    dates = pd.date_range("2026-06-01", "2026-11-20", freq="1D", tz="UTC")
    n = len(dates)
    entry_idx = int(dates.get_loc(pd.Timestamp("2026-10-25T00:00:00Z")))

    # Strong uptrend prior to admission so standalone sigmoid(>0) is ~1.0 long,
    # followed by a >30% crash after admission -> >15% DD -> KILLED!
    btc_c = 50000.0 * np.exp(0.005 * np.arange(n))
    eth_c = 2000.0 * np.exp(0.005 * np.arange(n))
    for k in range(entry_idx + 2, n):
        btc_c[k] = btc_c[entry_idx + 1] * (0.96 ** (k - entry_idx - 1))
        eth_c[k] = eth_c[entry_idx + 1] * (0.96 ** (k - entry_idx - 1))

    daily_dir = _write_daily_dir(tmp_path, dates, btc_c, eth_c)
    shadow_p = str(tmp_path / "shadow_candidates.json")
    out_p = str(tmp_path / "shadow_paper_state.json")

    with open(shadow_p, "w", encoding="utf-8") as fh:
        json.dump(
            [
                {
                    "expr": "btc_sma50_dist * 10.0 + 3.0",
                    "role": "standalone",
                    "venue": "spot",
                    "source": "symbolic",
                    "status": "SHADOW_PAPER_ONLY",
                    "timestamp_utc": "2026-10-25T12:00:00Z",
                },
                {
                    "expr": "btc_sma50_dist * 10.0 + 3.0",
                    "role": "standalone",
                    "venue": "futures",
                    "source": "symbolic",
                    "status": "SHADOW_PAPER_ONLY",
                    "timestamp_utc": "2026-11-15T12:00:00Z",
                },
            ],
            fh,
        )

    state = SPE.evaluate_shadow_candidates(
        shadow_path=shadow_p,
        out_path=out_p,
        daily_csv_dir=daily_dir,
        dry_run_synth=False,
    )
    assert state["count"] == 2
    c_killed, c_warmup = state["candidates"]
    assert c_killed["live_days"] == 26
    assert c_killed["live_max_dd_pct"] < -15.0
    assert c_killed["health"] == "KILLED"

    # Prices that recover afterwards do not bring a killed idea back
    calm = _write_daily_dir(tmp_path, dates, 50000.0 * np.exp(0.005 * np.arange(n)), 2000.0 * np.exp(0.005 * np.arange(n)))
    again = SPE.evaluate_shadow_candidates(shadow_path=shadow_p, out_path=out_p, daily_csv_dir=calm)
    assert again["candidates"][0]["live_max_dd_pct"] > -15.0
    assert again["candidates"][0]["health"] == "KILLED" and again["health_counts"]["KILLED"] == 1
    assert c_warmup["live_days"] == 5
    assert c_warmup["health"] == "WARMUP"


def test_dry_run_synth_evaluates_forward_oos(tmp_path):
    shadow_p = str(tmp_path / "shadow_candidates.json")
    out_p = str(tmp_path / "shadow_paper_state.json")
    with open(shadow_p, "w", encoding="utf-8") as fh:
        json.dump(
            [
                {
                    "expr": "ema(btc_sma50_dist, 10) * 3.0",
                    "role": "overlay",
                    "venue": "spot",
                    "source": "symbolic",
                    "status": "SHADOW_PAPER_ONLY",
                    "timestamp_utc": "2026-11-18T00:00:00+00:00",
                }
            ],
            fh,
        )

    state = SPE.evaluate_shadow_candidates(
        shadow_path=shadow_p,
        out_path=out_p,
        dry_run_synth=True,
    )
    assert state["dry_run_synth"] is True
    assert state["count"] == 1
    c = state["candidates"][0]
    assert c["live_days"] + c["flat_days"] == 45  # every forward day is either held or flat
    assert c["health"] in ("HEALTHY", "DECAYING", "KILLED")
    assert c["venue"] == "spot"
    assert os.path.exists(out_p)


def test_dry_run_synth_writes_cusum_from_pre_admission_reference(tmp_path):
    shadow_p = str(tmp_path / "shadow_candidates.json")
    out_p = str(tmp_path / "shadow_paper_state.json")
    with open(shadow_p, "w", encoding="utf-8") as fh:
        json.dump([{"expr": "ema(btc_sma50_dist, 10) * 3.0", "role": "overlay", "venue": "spot",
                    "source": "symbolic", "status": "SHADOW_PAPER_ONLY",
                    "timestamp_utc": "2025-07-15T00:00:00+00:00"}], fh)
    c = SPE.evaluate_shadow_candidates(shadow_path=shadow_p, out_path=out_p, dry_run_synth=True)["candidates"][0]
    cu = c["cusum"]
    assert cu is not None and cu["h"] > 0 and cu["ref_days"] >= 180 and cu["s"] >= 0
    assert -35.0 <= c["dd_limit_pct"] <= -10.0
    with open(out_p, encoding="utf-8") as fh:
        assert json.load(fh)["candidates"][0]["cusum"] == cu


def test_overlay_scored_on_gain_over_base_and_flat_days_do_not_count(tmp_path):
    # Rise, then a steady fall after admission: the trend base goes flat for most forward days.
    dates = pd.date_range("2026-03-01", "2026-11-30", freq="1D", tz="UTC")
    n = len(dates)
    e = int(dates.get_loc(pd.Timestamp("2026-10-01", tz="UTC")))
    c = 50000.0 * np.exp(0.004 * np.arange(n))
    c[e:] = c[e] * np.exp(-0.01 * np.arange(n - e))
    daily_dir = _write_daily_dir(tmp_path, dates, c, c / 25.0)
    shadow_p = str(tmp_path / "shadow_candidates.json")
    with open(shadow_p, "w", encoding="utf-8") as fh:
        # Overlay multiplier is 0.40 + 0.85 * sigmoid(x); x = ln(2.4) gives exactly 1.0 (changes nothing).
        # 5.0 gives a constant 1.244x: leverage, not timing, so it must earn nothing either.
        json.dump([{"expr": f"{x!r} + 0.0 * btc_ret21", "role": "overlay", "venue": "spot",
                    "status": "SHADOW_PAPER_ONLY", "timestamp_utc": "2026-10-01T12:00:00Z"}
                   for x in (float(np.log(2.4)), 5.0)], fh)
    cands = SPE.evaluate_shadow_candidates(shadow_path=shadow_p, out_path=str(tmp_path / "out.json"),
                                           daily_csv_dir=daily_dir)["candidates"]
    assert all("error" not in c and abs(c["live_return_pct"]) < 1e-6 for c in cands)  # not the base's return
    cand = cands[0]
    assert cand["live_days"] + cand["flat_days"] == 60
    assert cand["flat_days"] > 0 and cand["live_days"] < 14  # 60 calendar days, but too few held days
    assert cand["health"] == "WARMUP"


def test_reference_block_never_uses_holdout_a_days(tmp_path):
    # Admitted 2026-11-18: all 400 synthetic days fall after DISCOVERY_END, so there is no reference to build.
    shadow_p, out_p = str(tmp_path / "q.json"), str(tmp_path / "o.json")
    with open(shadow_p, "w", encoding="utf-8") as fh:
        json.dump([{"expr": "ema(btc_sma50_dist, 10) * 3.0", "role": "overlay", "venue": "spot",
                    "source": "symbolic", "status": "SHADOW_PAPER_ONLY",
                    "timestamp_utc": "2026-11-18T00:00:00+00:00"}], fh)
    c = SPE.evaluate_shadow_candidates(shadow_path=shadow_p, out_path=out_p, dry_run_synth=True)["candidates"][0]
    assert not c.get("error") and c["cusum"] is None and c["dd_limit_pct"] is None


def test_wide_idea_is_averaged_over_pairs_that_still_trade(tmp_path):
    dates = pd.date_range("2026-03-01", "2026-11-30", freq="1D", tz="UTC")
    c = 100.0 * np.exp(0.004 * np.arange(len(dates)) + 0.03 * np.sin(np.arange(len(dates)) / 3.0))
    daily_dir = _write_daily_dir(tmp_path, dates, c, c / 25.0)
    btc = pd.read_csv(f"{daily_dir}/BTC-USD_1D.csv", index_col=0)
    for coin in ("LTC", "LINK", "BCH"):
        btc.to_csv(f"{daily_dir}/{coin}-USD_1D.csv")
    etc = btc.copy()
    etc[["o", "h", "l", "c"]] = etc[["o", "h", "l", "c"]].to_numpy()[::-1] * 3.0  # its own price path
    etc.iloc[:-30].to_csv(f"{daily_dir}/ETC-USD_1D.csv")  # stopped trading 30 days before the end
    shadow_p = str(tmp_path / "shadow_candidates.json")
    with open(shadow_p, "w", encoding="utf-8") as fh:
        json.dump([{"expr": "0.875 + tanh(btc_ret5 * 20.0)", "role": "overlay", "venue": v, "status": "SHADOW_PAPER_ONLY",
                    "timestamp_utc": "2026-10-01T12:00:00Z"} for v in ("wide", "spot")], fh)

    def run():
        return SPE.evaluate_shadow_candidates(shadow_path=shadow_p, out_path=str(tmp_path / "out.json"),
                                              daily_csv_dir=daily_dir)["candidates"]

    wide, spot = run()
    assert "error" not in wide and "error" not in spot
    assert wide["pairs"] == 2 and spot["pairs"] == 1 and wide["live_days"] == 60 and wide["live_return_pct"] != 0.0
    os.remove(f"{daily_dir}/ETC-USD_1D.csv")
    assert run()[0]["live_return_pct"] != wide["live_return_pct"]  # the days BCH/ETC did trade stay in the record
