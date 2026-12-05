# PREREG82: QD on a volatility clock inside Q42 (pre-registered)

Written and pushed 2026-12-04 before any code for it exists or runs. Owner asked for it the same day ("run right now");
it was queued in `research/NEXT_TESTS.md` for after PREREG17/18, whose tick data stays locked until 2026-12-09.
Daily judge in the style of PREREG68. Discovery window only; holdout A (2025-07 on) stays sealed.

## Hypothesis
QD counts a trend's age and its SMA50 in calendar days. A calm Sunday and a crash day count the same. On a volatility
clock, each day counts by how volatile it was, so the SMA shortens and the age ramps faster when volatility is high,
and both stretch in quiet chop. Clock time of this kind is an old idea (Clark 1973, Ane and Geman 2000). If QD's timing
is the weak part, Q42 with QD on this clock should have a better Sharpe at the same average size.

## How it differs from closed tests
PREREG40 and PREREG66 changed the hour of the day the trend was sampled (6-hour "clocks"), still in wall-clock time.
PREREG23 scaled size by volatility. Here the size rule is unchanged; only how time is counted changes. QD passed
(PREREG35/36, in Q42 via PREREG42), so this is not a variant of a failed test.

## Data
Coinbase BTC-USD and ETH-USD daily candles from `AD._load_daily_candles`, cut at `lab.DISCOVERY_END` and asserted, the
same frames Q42 uses. Q42's book, carry, costs and window come from `AD._load_real_market_context()` unchanged (scored
2020-01-01 to 2025-06-30). `run_round66.integrity` must pass first.

## Rule (one candidate, nothing searched)
Per coin, on the full daily history:
- Day speed `s_t = sigma_t / mean(sigma over days t-365..t-1)`, at least 180 of them, else `s_t = 1`.
  `sigma_t = |ln(h_t / l_t)| / sqrt(4 ln 2)` (Parkinson, day t's own high and low, known at its close).
- Clock `T_t = s_0 + ... + s_t`.
- SMA: the mean close of the days `u <= t` with `T_t - T_u < 50`; defined once `T_t >= 50`.
- On while the close is above that SMA. Age = clock units since the last day that was not on (calendar QD counts days).
- `QDv = 1 - exp(-age / 5)`. The candidate trend input is `0.5 * (QDv + R3)`, R3 unchanged
  (`strategies40.r3_fastexit_qd_positions`); Q42 is `0.5 * (QD + R3)`.
- No basis term (the idea's optional `alpha`): left out here, fixed before any data is read.
- Self-check: with every `s_t = 1` the code must give `strategies35.coherence_positions` exactly.

## Books (positions run through `run_round66.q42_daily`, Q42's shares, taper and C1 carry)
Q42; CAND; LINE = Q42's trend input times a constant per coin, so its mean equals CAND's; DELAY = CAND one day later.

## Pass rules (US spot at 50 and at 90 bps one way unless said; all must hold)
1. Sharpe at least Q42 + 0.05 and at least LINE + 0.05, at both.
2. Geo monthly at least Q42's, at both.
3. Max drawdown no deeper than Q42's, at both.
4. Futures stress (`US_FUTURES_STRESS`, C1 stress): geo at least Q42's.
5. At 3 bps (`US_SPOT`): Sharpe at least Q42's.
6. At 90: Sharpe above LINE's in at least 4 of 5 blocks (`purged_embargoed_splits(n, 5, 10, 10)`, each without its
   first 10 days).
7. At 90: paired block bootstrap (`strategies64.bootstrap_share`, seed 82) Sharpe above Q42's and above LINE's, each in
   at least 95%.
8. Placebo: at 90, CAND's Sharpe above that of at least 95% of 200 books whose day speeds are shifted in a circle by
   200 evenly spaced lags from 60 to n - 60 days (n = days of full history). Same speeds, wrong days.
9. One more day of delay: Sharpe at 90 falls by no more than 0.15.

DSR at N = 1104 (1008 + 950 - 854) is reported, not judged: two books this alike cannot reach it (PREREG68's reason).

**Trials charged: 1 (949 -> 950).**

## Reported, not judged
Every cost row (3, 50, 90 bps, futures, stress) for all four books; by year; turnover; DSR; day-speed quantiles; SMA
window length in days (quantiles); share of days CAND's position differs from Q42's; placebo Sharpe quantiles.

## Predictions
FAIL, about 1 in 8. QD is half of the trend input, which is 60% of Q42, so the change is diluted. A shorter SMA in
volatile weeks exits crashes sooner but also whipsaws more in volatile chop, and PREREG68 showed that books this close to
Q42 rarely clear the LINE and bootstrap rules.

## Decision
A pass earns one paper entry beside Q42 (paper only). Fail: no other speed estimator, reference window, SMA length, tau,
basis term, cap, or R3-on-the-clock version. `run_round82.py` writes `results/round82.json`.

## Result (2026-12-04, one run, `results/round82.json`)
**FAIL on 6 of 9 rules** (1, 2, 5, 6, 7, 8; passed 3, 4, 9). Integrity passed, and the clock code at speed 1 matched
calendar QD exactly on the real data. The 5 synthetic tests in `test_strategies82.py` passed first.

| one-way cost | Q42 Sharpe / geo / DD | candidate | LINE |
|---|---|---|---|
| 3 bps | 1.615 / 2.74 / -19.4 | 1.586 / 2.67 / -17.5 | 1.613 / 2.75 / -19.5 |
| 50 bps | 1.409 / 2.30 / -20.7 | 1.393 / 2.26 / -18.9 | 1.406 / 2.31 / -20.8 |
| 90 bps | 1.249 / 1.97 / -21.6 | 1.238 / 1.94 / -20.0 | 1.246 / 1.97 / -21.7 |
| futures stress | 0.691 / 0.94 / -22.6 | 0.697 / 0.95 / -23.1 | 0.689 / 0.94 / -22.7 |

At 90: blocks 3 of 5 above LINE; bootstrap 43% vs Q42, 45% vs LINE; placebo 71% (shifted clocks: median Sharpe 1.19,
5-95% 1.08-1.31); DSR 0.35. Turnover 29.1 vs 30.2 a year. By year at 90: 2020 +100.9% vs +89.4%, 2021 +65.4% vs
+72.4%, 2022 -11.1% vs -11.6%, 2023-24 a little worse.

**What went wrong.** The clock changed QD's position on about 60% of days, but the gains and losses cancel. It cut the
worst drawdown by about 1.6 to 1.9 points (it left crashes sooner) and gave up a little return and Sharpe in the
volatile chop of 2021 and 2023-24. The SMA window ran 30 to 75-82 days (median 52-56). Real volatility timing beat 71% of
shifted clocks, which is noise, not evidence. Closed: no other speed estimator, reference window, SMA length, tau, basis
term, cap, or R3-on-the-clock version.
