# PREREG75: the halfway rule, checked on simulated Bitcoin prices and on SOL (pre-registered)

Written and pushed 2026-12-02 before `run_round75.py` exists or any detector has run on the data below. On 2026-12-02 the
owner asked to improve the bull/bear detector to 80%, check it for overfitting, and test it on simulated Bitcoin prices.
PREREG73 stays **FAIL** (85% bar; D2, the online 20% rule, 71.0% on BTC). PREREG74's display (D2 with its record) stays
unless this test passes.

## Why this is not a search
No detector is searched for or tuned. One new rule, D3, is derived here from the label's definition, before any run:
- In a BULL phase with high H so far, the hindsight label of today is BEAR only if H turns out to be the peak, that is if
  the close falls to 0.8 H before it goes above H. For a random walk without drift (log prices), from today's close p
  that chance is ln(H/p) / ln(1.25). It is above one half once p < H * sqrt(0.8), 10.6% below H.
- In a BEAR phase with low L so far, today is BULL once p > L * sqrt(1.2), 9.5% above L (same argument).
- **D3** = D2's phase, except on days where the close is past that halfway point, when it shows the other state. H and L
  are the highest and lowest close since D2's last confirmed turn. The two thresholds follow from the label's 20%; no
  number is fitted to data, and no drift is estimated (that would be a fitted number).

Antigravity's 92-95% (PREREG73) came from simulated prices made by the detector's own model. Here the simulated prices are
built from BTC's own daily returns and share no model with the detector.

## Data (all cut at `lab.DISCOVERY_END`, asserted; nothing on or after 2025-07-01 is read)
- **BTC** 2015-12-31..2025-06-30 and **ETH** 2016-05-18..2025-06-30, loaded as in PREREG73. Both were seen in PREREG73/74.
  D3 was not picked on them, but they are not fresh.
- **SOL** (the fresh real check): Coinbase SOL-USD daily, 2021-06-17..2025-06-30, 1,475 days, no missing days. Fetched
  2026-12-02 with `refresh_daily_csv._fetch_coinbase_public_daily`, request ending 2025-06-30, into
  `~/piquant-collect/daily_csv/SOL-USD_1D.csv`. Never used in a bull/bear test.
- **Simulated Bitcoin prices:** 500 paths, each as long as the BTC history. Each is a stationary block bootstrap
  (Politis-Romano: mean block 20 days, circular) of BTC daily log returns 2016-01-01..2025-06-30. This keeps BTC's fat
  tails, volatility clusters and drift, and makes new bull and bear sequences. Seed 75. A second set, reported only: the
  same 500 paths with the mean daily return removed (no drift, the case D3 is derived for).

## Labels, scored days, measures
As in PREREG73: hindsight labels from the +/-20% rule; scored days from max(first label turn + 1, day 199, D2's first
confirmed turn) to the last label turn; agreement = share of scored days where the detector equals the label; lag at
each turn. On simulated paths, the labels are made from each path the same way.

## Pass rules (D3; all must hold)
1. BTC agreement at least 80%.
2. SOL agreement at least 80%.
3. Simulated paths (with drift): median agreement at least 80%, and D3 above D2 on at least 95% of paths.

For display only, as for D2 in PREREG73: D3 started from only the last 400 closes must equal D3 on the full history on at
least 99% of BTC scored days.

## Overfitting checks (reported, not judged)
- D3 minus D2 on real BTC, and where that gain falls among the 500 simulated gains (percentile). Above the 95th
  percentile would mean BTC's own history flatters D3.
- 5th, 50th and 95th percentile of agreement on simulated paths, for D2 and D3, with and without drift.
- Rule 3 uses BTC's own returns in a new order: it checks the order of events, not a different market. Rule 2 is the
  different-market check.
- Also: ETH; lags, missed turns, false flips (changes undone within 30 days); agreement in BULL and BEAR periods.

**Trials charged: 1 (857 -> 858).** D2 is the baseline already charged in PREREG73.

## Predictions (before running)
D3 on BTC 76 to 84%; SOL about the same or a little lower (bigger swings); simulated median near BTC. About 40% to pass.
Main risk: BTC rallies often dip 10-15% and recover. D3 turns BEAR on those dips, and the extra false flips may cancel
the shorter lag.

## Decision
- **PASS:** `piquant regime` and `/api/market/regime` show D3 instead of D2, with D3's numbers. `run_round75.py` then also
  writes D3's 1/7/30/90-day record (PREREG74 method) to `internal/trend/regime_record.json`, and the Go label follows D3,
  checked against the Python rule on random-walk cases as in PREREG74.
- **FAIL:** nothing changes on screen (D2 stays, the owner's PREREG74 choice). D3 is not retried with other thresholds,
  drift estimates, block lengths or coins. FAIL is final.

`run_round75.py` writes `results/round75.json`.
