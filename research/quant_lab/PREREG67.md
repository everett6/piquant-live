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
