# PREREG66: continuous trend probability per coin on four 6-hour clocks (pre-registered)

Written and pushed 2026-11-30 before any code for it exists or runs.

## Hypothesis
Q42 loses most just after it enters choppy moves. A smooth probability that the coin is in an up-trend, built from three
measures of trend quality, can shrink those positions with less harm than a hard regime switch.

## How it differs from closed tests, and how close it is
PREREG48 switched hard between three GMM states; here the size is continuous in 0.40..1.00. PREREG57 used a Kalman
brake as one of five parts; PREREG35 closed **market-wide** gates on leverage, so cross-pair correlation is left out
on purpose and every input is the coin's own. This is the sixth sizing rule on the same base trend. I count it as a
close relative and expect little. If it fails, the family is closed.

## Data
BTC and ETH Coinbase 1-minute candles to 6-hour closes (`strategies30.bars_6h`), C1 carry, DTB3, as PREREG40/42. **All series
are cut at `lab.DISCOVERY_END` (2025-07-01) first and the script asserts it.** Scored 2020-01-01..2025-06-30; earlier
candles are warm-up only. No ticks. Not a holdout.

## Rule (one candidate)
For each coin on 6-hour closes, `x = log close`, `d = x_t - x_{t-1}`; `s2` = EWMA of `d^2`, half-life 60 bars, through
t-1 (pandas `ewm`, `adjust=False`, shifted 1).
- **Kalman:** state (level, velocity), `F = [[1,1],[0,1]]`, `Q = s2 diag(0.1, 0.001)`, `R = 0.5 s2`, start
  (x_0, 0) with covariance `s2 I`. `k = clip(velocity / sqrt(P_22), -3, 3)` after the update at t.
- **Efficiency:** `ER = |x_t - x_{t-40}| / sum |d|` over the last 40 bars. `e = clip((ER - median) / IQR, -3, 3) sign(x_t - x_{t-40})`,
  median and interquartile range over the previous 1460 bars, t not included.
- **Variance ratio:** over the last 120 bars, `VR = var(x_t - x_{t-4}) / (4 var(d))`; `u = clip(2 log VR, -3, 3) sign(x_t - x_{t-40})`.
- **Filter:** `q = 0.975 p + 0.025 (1 - p)`; `odds = q/(1-q) exp(0.25 (0.5 k + 0.5 e + 0.5 u))`; `p = odds/(1+odds)`, clipped to
  0.01..0.99, start 0.5. The 0.25 allows for overlapping evidence.
- **Multiplier** `m = 0.40 + 0.60 p`.
- **BASE4:** Q42's dual-speed target (half QD, half R3, 1x), each clock 00/06/12/18 UTC holding a quarter for 24 hours
  (`strategies40.clock_qd_held` and the same wrapper around `r3_fastexit_qd_positions`), 60% trend, 40% C1,
  Q42's taper 6% to 20%, floor 0.40, idle cash in DTB3.
- **Candidate:** each clock multiplies its quarter by m at its own close and holds it for 24 hours. m is
  re-used unless it has moved by more than 0.10 since that clock's last change.
- **LINE:** BASE4 times one constant, the candidate's mean position divided by BASE4's mean position (before taper,
  per coin). This is the fair comparison: a smaller book always has a smaller drawdown.

Integrity: the daily Q42 on this window must reproduce futures +2.51%/mo, -19.8%, 1.502 and spot +2.74, -19.4%, 1.615
(rounding), or the run stops. **Trials charged: 1 (848 -> 849).** N as PREREG65.

## Validation splits
No parameter is fitted. Five test blocks from `purged_embargoed_splits(n_bars, 5, purge_bars=40, embargo_bars=40)`,
each scored without its first 40 bars.

## Pass rules (US spot 2 + 1 bps unless said; all must hold)
1. Sharpe at least LINE + 0.10 and at least daily Q42 + 0.05. 2. Geo monthly at least LINE, and at least Q42 - 0.15 points.
3. Max drawdown at least 1.0 point shallower than LINE and no deeper than Q42.
4. Futures stress (`US_FUTURES_STRESS`, C1 stress): geo at least LINE's and above 0.
5. Sharpe still at least LINE's at 50 and at 90 bps one way (Coinbase entry maker and taker as reported in PREREG62).
6. Sharpe above LINE's in at least 4 of 5 test blocks.
7. Paired block bootstrap (20 days, 4000 draws, seed 66): Sharpe above LINE's in at least 95%.
8. `lab.deflated_sharpe >= 0.80` at N. (Over 2008 days that needs a Sharpe of about 1.75. Q42 has 1.615.)
9. With every decision delayed by one more clock (6 h), Sharpe falls by no more than 0.15.

## Reported, not judged
p distribution; share of bars with m < 0.6; turnover; the rule without each of k, e, u (no selection); 2022; worst day,
month; longest time under water; drop of the three best days; S36 on the window.

## Predictions
FAIL, 1 in 12. Rules 3 and 5 may pass, rules 1, 7 and 8 most likely fail.

## Decision
As PREREG65. Fail: no other lengths, weights, floors, filters or clocks of this family. `run_round66.py` to
`results/round66.json`.

## Result (run once, 2026-11-30): FAIL (8 of 9 rules failed)
US spot 2 + 1 bps, 2020-01-01..2025-06-30, 8,032 bars, N = 1003. Code pushed first as e456a5d. The daily Q42
integrity check passed on both venues.

| Spot | Geo %/mo | Max DD % | Sharpe | 2022 % |
|---|---|---|---|---|
| Candidate | +2.421 | -15.17 | 1.628 | -8.4 |
| LINE | +2.417 | -15.94 | **1.660** | -8.3 |
| BASE4 | +2.704 | -18.04 | 1.599 | -9.2 |
| Daily Q42 | +2.740 | -19.37 | 1.615 | -10.1 |
| S36 | +3.329 | -27.27 | 1.493 | -14.7 |

| Rule | Measured | |
|---|---|---|
| 1 Sharpe | -0.03 vs LINE (+0.10 needed), +0.01 vs Q42 (+0.05 needed) | fail |
| 2 Geo | +0.004 vs LINE (ok), -0.32 vs Q42 (-0.15 allowed) | fail |
| 3 Max DD | 0.77 shallower than LINE (1.0 needed), 4.2 shallower than Q42 | fail |
| 4 Futures stress | +0.844 vs LINE's +0.868 | fail |
| 5 Costs | 1.391 vs 1.455 at 50 bps, 1.176 vs 1.260 at 90 bps | fail |
| 6 Blocks | Sharpe above LINE in 3 of 5 (-0.12, +0.04, +0.00, +0.05, -0.07) | fail |
| 7 Bootstrap | above LINE in 24.5% | fail |
| 8 DSR | 0.714 | fail |
| 9 Delay 6 h | Sharpe falls 0.02 | pass |

Most of what the candidate wins over Q42 comes from a smaller trend position (84% of BASE4 for BTC, 83% for ETH); a
constant does the same with less trading (about 14.8 vs 12.4 units of turnover a year) and a higher Sharpe.

**Reported, not judged.** p is spread out (BTC 5%..95%: 0.06..0.96), m below 0.6 in 30% (BTC) and 32% (ETH) of bars.
Worst day -6.4% (2021-01-21), worst month -5.1%, 730 days under water. Without the three best days: Sharpe 1.489.
Dropped inputs: without k 1.732, without e 1.623, without u 1.614. **The no-k version is not a candidate:** it was seen
after the fact, it is +0.07 over LINE (rule 1 needs +0.10), and the registration allows no selection among them.
LINE and BASE4 differ in trend size only, so LINE's higher Sharpe is a share choice, not a finding.

Predictions: FAIL (right); 1, 7, 8 fail (right); 3 and 5 may pass (both failed). Closed as registered: no other lengths,
weights, floors, filters or clocks of this family. No ledger.
