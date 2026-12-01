# PREREG70: jump asymmetry that the price move does not explain, BTC and ETH (pre-registered)

Written and pushed 2026-11-30 before any code for it exists or runs. Sleeve, book and the ten pass rules are in `PREREG69.md`, seed 70.
Diagnosis: `docs/FAILURE_DIAGNOSIS_2026-11.md`.

## Hypothesis
Coins with much variance from upward jumps earn less in the next week (Lee and Wang; small coins most). Upward jumps look like lottery
demand. The raw measure moves with the past return, which the trend book already uses, so the part not explained by the return is used.

## How it differs from closed tests
Vol-managed sizing (11, 39, 44, 64) uses total variance to resize a long book. This uses the sign of 5-minute moves, is long or short, and has the past return removed.

## Data
BTC and ETH Coinbase 1-minute candles since 2016 (warm-up before 2020), C1, DTB3, Q42. Cut at `lab.DISCOVERY_END`, asserted. Scored 2020-01-01..2025-06-30.

## Rule (one candidate)
Per coin and UTC day: 5-minute closes (last 1-minute close in each 5 minutes, empty bars skipped), log returns `r` inside the day (the first uses the previous
bar, also across midnight); `P` = sum of `r^2` where r > 0, `N` = sum where r < 0. Over 7 days ending t: `RSJ = (P7 - N7) / (P7 + N7)`,
`x` = 7-day log return of the daily close divided by `sqrt(P7 + N7)`.
Ordinary least squares of RSJ on x with a constant over the previous 365 days, t not included, at least 180: `e = RSJ - a - b x`; `z = e / s`,
`s` = standard deviation of that window's residuals (population). Missing = 0.
`target = -clip(z, -2, 2) / 2`. The held value moves to the target only when they differ by more than 0.25.
Weight of each coin in the sleeve: `0.5 held`, decided at close t, held over t+1.

Integrity: as PREREG69. **Trials charged: 1 (852 -> 853).**

## Reported, not judged
PREREG69's list, with rank correlation of z and each coin's next 1, 5 and 20-day return; correlation of z with x (should be near 0) and with the trend position.

## Predictions
FAIL, 1 in 15. The published effect is strongest in small coins, and these two are the largest.

## Decision
A pass earns one shadow ledger. Fail: no other sampling, window, sign, band or jump measure as a direction signal. `run_round70.py` to `results/round70.json`.

## Result (2026-11-30, one run, `results/round70.json`)
**FAIL on all 10 rules.** Integrity passed. Sleeve excess Sharpe -0.63 (-18.0% a year), -0.43 before costs (-12.4%); book 1.360 v LINE 1.646;
placebo 18.2%; correlation with Q42 0.01 (as wanted). Correlation of z with x is -0.00 and -0.02, so the past return was removed as intended.

**What went wrong.** The sign is not there in these two coins. Rank correlation of z with the next 5 days is +0.05 (BTC) and +0.03 (ETH): weakly **up**, not down. The published effect is
strongest in small coins, and these are the largest. Of the gross loss only about 2 points a year are an average short position against the rise; the rest (-12.9 BTC, -7.7 ETH) is timing. The sleeve lost in 2020, 2021, 2022 and 2023.
A flipped sleeve would earn a gross Sharpe of about 0.4, below rule 1, and would be chosen after seeing the result. Closed.
