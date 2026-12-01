# PREREG67: online ridge combiner of 12 weak signals, shrunk to Q42 (pre-registered)

Written and pushed 2026-11-30 before any code for it exists or runs.

## Hypothesis
No single weak signal clears its costs, but a heavily shrunk sum may be good enough to shrink Q42's positions when the
next day looks poor. With no evidence the weights go to 0 and the book **is** Q42, C1 and DTB3 untouched.

## How it differs from closed tests
PREREG47 (trees), PREREG49 (multiplicative weights over sleeves, and a Sharpe throttle) and PREREG57 (AdaHedge) are not
repeated: a linear forecast of the coin's return with a fixed penalty, one size, no search. **No decay throttle is
part of this test**; trailing-Sharpe/t-stat throttles are closed (PREREG49, 60, 61).

## Data
As PREREG66, plus Binance funding. Cut at `lab.DISCOVERY_END` first, asserted. Scored 2020-01-01..2025-06-30.

## Rule (one candidate)
Every 6-hour close, per coin, `sd` = EWMA standard deviation of 6-hour log returns (half-life 60 bars). Signals:
1. return over 4 bars / (sd sqrt 4). 2. over 12 bars / (sd sqrt 12). 3. over 80 bars / (sd sqrt 80).
4. signed efficiency ratio, 40 bars. 5. signed efficiency ratio, 160 bars. 6. `u` of PREREG66. 7. `k` of PREREG66.
8. log(close / SMA200 bars) / (sd sqrt 200). 9. log(5-day / 30-day realized volatility).
10. 7-day mean funding. 11. 1-day minus 7-day mean funding. 12. the other coin's signal 1 (leader to follower, same venue, 6 h
clock; no tick data).
Each is z-scored on the previous 1460 bars (at least 365 values, t not included), clipped to +/-3. A missing signal is 0.
- **Label** `y_t = clip((x_{t+4} - x_t) / (sd_t sqrt 4), -3, 3)`, usable only from t + 5 (4-bar purge, 1-bar embargo).
- **Online ridge**, one model per coin: `S = lam S + z z'`, `c = lam c + z y`, `w = (S + 700 I)^-1 c`, no intercept,
  `lam = 0.5^(1/120)` = 0.99424 (30-day half-life). The sum of weights is about 174, so a lone unit signal is shrunk by 80%.
  The penalty is added fresh at each solve. (Classic forgetting RLS lets its starting penalty fade as `lam^t`;
  `AdaptiveRLS` in Go does, so it is not used.)
- Updates start 2017-01-01; nothing is traded before 2020-01-01.
- **Multiplier** `m = clip(1 + 4 w'z, 0.40, 1.00)`. Size never exceeds Q42's and never falls below 0.40 of it.
- BASE4, clocks, 24-hour holds, 0.10 band, taper, LINE: exactly as PREREG66.

Integrity as PREREG66, and `lam`, 700, 4 and the 12 signals are fixed here.
**Trials charged: 1 (849 -> 850).** N as PREREG65.

## Validation splits
Strictly forward: each update uses only finished labels. That is stricter than K-fold, which trains on the future.
Five test blocks as PREREG66 are used only to check consistency.

## Pass rules
PREREG66's nine rules, seed 67, plus:
10. The mean of `w'z y` (out of sample, both coins, every bar) is positive in at least 4 of 5 blocks.
11. Destroying the signals (each year's z rows shuffled within the year, seeds 0..49, full re-run) gives a lower Sharpe gain over LINE than
the real run in at least 48 of 50.

## Reported, not judged
Weights over time, effective size of `w'z`, share of bars with m < 1, rank correlation of forecast and label, each signal's
out-of-sample sign.

## Predictions
FAIL, 1 in 12. Direction at 24 hours has been AUC 0.49-0.52 here (PREREG47). Expect m near 1 on most bars.

## Decision
As PREREG65. Fail: no other penalties, half-lives, signals, gains or combiners (linear, tree or online). `run_round67.py` to
`results/round67.json`.

## Result (run once, 2026-11-30): FAIL (10 of 11 rules failed)
US spot 2 + 1 bps, 2020-01-01..2025-06-30, 8,032 bars, N = 1003. Code pushed first as 8d1fbdf. The daily Q42
integrity check passed on both venues.

| Spot | Geo %/mo | Max DD % | Sharpe | 2022 % |
|---|---|---|---|---|
| Candidate | +2.416 | -17.94 | 1.504 | -9.6 |
| LINE (94% of BASE4) | +2.611 | -17.36 | **1.619** | -8.9 |
| BASE4 | +2.704 | -18.04 | 1.599 | -9.2 |
| Daily Q42 | +2.740 | -19.37 | 1.615 | -10.1 |

| Rule | Measured | |
|---|---|---|
| 1 Sharpe | -0.12 vs LINE, -0.11 vs Q42 | fail |
| 2 Geo | -0.20 vs LINE, -0.32 vs Q42 | fail |
| 3 Max DD | 0.58 deeper than LINE, 1.4 shallower than Q42 | fail |
| 4 Futures stress | +0.811 vs LINE's +0.899 | fail |
| 5 Costs | 1.241 vs 1.405 at 50 bps, 1.049 vs 1.200 at 90 bps | fail |
| 6 Blocks | Sharpe below LINE in 5 of 5 | fail |
| 7 Bootstrap | above LINE in 0% | fail |
| 8 DSR | 0.607 | fail |
| 9 Delay 6 h | Sharpe falls 0.003 | pass |
| 10 `w'z y` | positive in 2 of 5 blocks | fail |
| 11 Shuffle | lower gain than the real run in 0 of 50 | fail |

Real gain over LINE -0.116; shuffled signals average -0.009, best +0.046. So the fitted model was worse than noise.
Rank correlation of forecast and label: -0.03 (BTC), -0.05 (ETH). **Not a case for trading the opposite sign:** it was
seen after the fact and correlations this small cannot pay the costs. A cause was not tested.

**Reported.** Forecast size (mean |w'z|) 0.06, m below 1 on 43% / 46% of bars and below 0.9 on 26% / 27%. Average yearly
weights are all within +/-0.022 and change sign between years. Out of sample the mean of `z y` is positive
for s2 to s5 and s7 to s10 on both coins (+0.006 to +0.051). Most of these measure trend, which the book already follows (not tested). Turnover 17.4 against LINE's 14.0 a year.

Code choices the rule left open, fixed before the run: `sd` is zero-mean and includes bar t; the funding loader starts 2020-01-01, so
signals 10 and 11 are 0 until about April 2020; funding settled exactly at a close is not used; "updates start
2017-01-01" is the date of the update, not of the row it uses.

Predictions: FAIL (right); m near 1 on most bars (right for the typical bar, but a quarter were cut below 0.9). Closed as registered: no
other penalties, half-lives, signals, gains or combiners (linear, tree or online). No ledger.
