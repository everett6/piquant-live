# PREREG65: continuous BTC/ETH split inside C1, steered by funding level and velocity, with basis losses counted (pre-registered)

Written and pushed 2026-11-30 before any code for it exists, and before any perp-price file is downloaded.

## Hypothesis
Funding is sticky for days. Holding more of the always-on carry in the coin whose funding is higher and rising earns
more than equal halves, after switching costs. Total carry capital never changes, so this is not C2 (PREREG19, level
switch), PREREG31 (funding gate on trend leverage) or PREREG33 (carry on idle capital). Nothing is switched off.

## Why basis is counted here
`strategies19.coin_returns` marks spot and perp at the same price. Its only losses are fees and negative funding, so
C1's -1% drawdown leaves out the gap between the two legs. Both arms here include that gap. This is an audit of
C1 as much as a test of the tilt, and it is reported whatever the verdict.

## Data
Coinbase 1-minute candles to daily (as PREREG19) and Binance funding, plus Binance public daily klines for BTCUSDT and
ETHUSDT, spot and perp (free, no key). **Every series is cut at `lab.DISCOVERY_END` (2025-07-01) before anything is computed;
the script asserts that the largest index is below it.** Window 2020-01-01..2025-06-30. The window has been seen many
times. It is not a holdout. No tick or book file is opened.

## Rule (one candidate; nothing is searched)
For coin i at daily close t, `f_i` = that day's summed funding rate:
- `a_i = EWMA(f_i, span 7)`, `v_i = EWMA(f_i, span 3) - EWMA(f_i, span 10)`, `g_i = a_i + 0.5 v_i` (recursive EWMA,
  `adjust=False`).
- `s = g_BTC - g_ETH`; `sigma` = standard deviation of `s` over the previous 365 days, t not included, at least 90
  values (before that w = 0.5).
- target `w_BTC = 0.5 + 0.25 tanh(s / sigma)`, `w_ETH = 1 - w_BTC`, so both stay in 0.25..0.75.
- The held w moves to the target only when `|target - w| > 0.10`. A weight decided at close t is held over t+1.
- A move of size d costs `2 d N_PER_E (spot + perp)` (one pair is closed, the other opened).
- Basis: `b = perp close / spot close - 1` (same venue). Each coin's daily return gains `-N_PER_E (b_t - b_{t-1})`.
- REF: C1 with w = 0.5 and the same basis term. Costs `S19.BASE` and `S19.STRESS`. Between
  moves the weight is held constant with the same free daily rebalancing in both arms. A missing kline carries the last
  b forward; more than 5 missing days per coin stops the run.

Integrity: REF without the basis term must reproduce `S19.portfolio` on this window to 1e-12, or the run stops.
**Trials charged: 1 (847 -> 848).** DSR count `N = max(1000, n_trials in the nightly discovery state) + 3` (847
registered, plus the nightly candidates, plus all three of PREREG65-67 whether or not they run).

## Validation splits
Nothing is fitted. The window is cut by `feature_store.purged_embargoed_splits(n, 5, purge_bars=10, embargo_bars=10)`;
only the five test blocks are scored, each without its first 10 days.

## Pass rules (all must hold)
1. Annual return (BASE) at least REF + 0.50 points. 2. Stress annual return at least REF + 0.30 points.
3. Max drawdown no more than 0.2 points deeper than REF (BASE and STRESS).
4. With switching costs alone multiplied by 5 (about 50 bps a side), return still at least REF's.
5. Candidate minus REF is positive in at least 4 of 5 test blocks.
6. Paired circular block bootstrap (20 days, 4000 draws, seed 65): mean difference above 0 in at least 95%.
7. `lab.deflated_sharpe(candidate - REF, N) >= 0.80`.

## Reported, not judged
REF's max drawdown with and without basis; worst day of the basis term; days with b < -0.25% and < -0.75%; moves per
year; mean w; Q42 60/40 with each carry arm (return, DD, Sharpe, Calmar); each calendar year.

## Predictions
FAIL, 1 in 6 to pass. BTC and ETH funding move together, so I expect under 0.5 points a year. I expect the audit to
matter more: C1's drawdown should be clearly worse than -1% once basis is counted.

## Decision
A pass earns one shadow ledger (see `docs/MFT_DESIGN_2026-12.md` section 6), never live size. Fail: no other spans,
bounds, bands, coins or funding predictors for the C1 split. Written by `run_round65.py` to `results/round65.json`.

## Result (run once 2026-11-30, `results/round65.json`): **FAIL** (all seven rules)

Window 2020-01-01..2025-06-30, N = 1003, no missing kline day, REF without basis equal to `S19.portfolio`.
N used 987 for the nightly count (950 stored on the Pi plus the pending 37); any count up to 1000 gives the same N.

| Carry arm | Annual (base) | Max DD | Annual (stress) | Max DD |
|---|---|---|---|---|
| C1 as published, no basis | +9.69% | -0.60% | +6.13% | -1.02% |
| REF, basis counted | +9.68% | -1.03% | +6.12% | -1.21% |
| TILT | +8.80% | -1.06% | +3.94% | -2.00% |
| TILT, move costs x5 | +3.76% | -7.25% | -5.47% | -32.94% |

TILT minus REF: -0.89 points a year (+0.50 needed), positive in 1 of 5 blocks, positive in 0% of bootstrap draws, DSR 0.
It moved 56 times a year, about 1.2 points a year of cost (from the x5 arm); before cost the tilt earned roughly +0.3
points. BTC and ETH daily funding correlate 0.87. Inside Q42 (spot): Sharpe 1.619 with REF, 1.603 with TILT.

**Basis audit (daily closes, Binance):** the gap cost nothing in total (-0.02% over 5.5 years); worst day -0.56%
(2020-03-13), widest gap -0.74% BTC and -1.03% ETH, one day below -0.75% (ETH only). Q42 spot +2.740%/mo, -19.37%, 1.615
without basis and +2.742, -19.35%, 1.619 with it. **Not measured:** gaps inside the day (the crash hours of
2020-03-12/13), margin calls in those hours, the owner's own exchange, and the perp leg's true fee.

Predictions: FAIL (right); under 0.5 points (right); C1's drawdown clearly worse than -1% (wrong: -1.03% base, -1.21%
stress). Closed as registered: no other spans, bounds, bands, coins or funding predictors for the C1 split. No ledger.
