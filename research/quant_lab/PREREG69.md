# PREREG69: BTC/ETH spread from the relative Coinbase premium (pre-registered; also holds the rules for PREREG70)

Written and pushed 2026-11-30 before any code for it exists or runs. Own derivation; no paper tests it. Diagnosis:
`docs/FAILURE_DIAGNOSIS_2026-11.md`.

## Hypothesis
The gap between Coinbase (USD) and Binance (USDT) prices mixes US demand with the USDT/USD rate. The **difference** of the BTC gap
and the ETH gap cancels USDT. If US buying pressure lasts for days, the coin with the larger Coinbase premium should do better than the other.

## How it differs from closed tests
PREREG18/22 used seconds. PREREG20 traded the BTC-ETH price ratio. No test here has used a price gap between venues at the daily scale. The position is
dollar-neutral, so it is not the Q42 bet at a new size.

## Data
Coinbase daily closes (from 1-minute candles) and the Binance **spot** daily closes already on disk (`run_round65.load_klines`). C1, DTB3 and
Q42 as before. Cut at `lab.DISCOVERY_END`, asserted. Scored 2020-01-01..2025-06-30. More than 5 missing klines stops the run; a missing day carries the last gap.

## Rule (one candidate)
`g_c = log(Coinbase close / Binance spot close)`; `rel = g_BTC - g_ETH`; `a` = EWMA(rel, span 5 days, `adjust=False`);
`z = (a - mean) / std` over the previous 180 days, t not included, at least 90 values (before that 0);
`target = clip(z, -2, 2) / 2`. The held value moves to the target only when they differ by more than 0.25.
Weights of the sleeve: BTC `+held/2`, ETH `-held/2`, decided at close t, held over t+1.

## Sleeve and book (same for PREREG70)
- Sleeve return = sum of weight times coin return, minus turnover times `taker + slip`, minus gross weight times 24 h of funding
  (`US_FUTURES`: 6 + 1 bps, 0.1 bp/h, charged on both sides of the book), plus DTB3 on the collateral. "Excess" = without DTB3. Weights drift is ignored.
- Book = 0.80 Q42 (US spot 2 + 1 bps) + 0.20 sleeve. **LINE** = 0.80 Q42 + 0.20 DTB3.

Integrity: `run_round66.integrity` or the run stops. **Trials charged: 1 (851 -> 852).**

## Pass rules (all must hold; same for PREREG70 with its own seed)
1. Sleeve excess Sharpe at least 0.50. 2. Book Sharpe at least LINE + 0.05 and at least Q42 + 0.05.
3. Book max drawdown at most 0.5 points deeper than LINE's. 4. `US_FUTURES_STRESS`: sleeve excess mean above 0 and book Sharpe at least LINE's.
5. At 2x turnover cost (14 bps): sleeve excess mean above 0. 6. Sleeve excess mean above 0 in at least 4 of 5 blocks
(`purged_embargoed_splits(n, 5, 10, 10)`, each without its first 10 days).
7. Paired block bootstrap (20 days, 4000 draws, seed 69): book Sharpe above LINE's in at least 98.3% (0.05 split over PREREG68-70).
8. `lab.deflated_sharpe(book, 1006) >= 0.80`. 9. One more day of delay: sleeve excess mean above 0.
10. Placebo: weights shifted circularly by a random 60..n-60 days, 500 draws, seed 69: sleeve excess Sharpe above at least 98.3% of them.

## Reported, not judged
Correlation of sleeve and Q42; turnover; gross; each year; 2022; worst day; standard deviation of rel and of the common gap in bps; rank correlation of z and the next
1, 5 and 20-day relative return (a description; nothing is chosen from it).

## Predictions
FAIL, 1 in 15. The gap is a few basis points, close to one-minute timing noise.

## Decision
A pass earns one shadow ledger. Fail: no other span, window, sign, band, coin pair or venue gap at the daily scale. `run_round69.py` to `results/round69.json`.

## Result (2026-11-30, one run, `results/round69.json`)
**FAIL on all 10 rules.** Integrity passed, no klines missing. Sleeve excess Sharpe -1.35 (-14.3% a year), **-0.71 before costs**; book 1.478 v LINE 1.646;
placebo: the real sleeve beat 6.4% of the shifted ones; bootstrap 0.0%; turnover 57.8 a year; gross 0.31; correlation with Q42 -0.05 (as wanted).

**What went wrong.** The input is noise. The day-to-day autocorrelation of `rel` is 0.02, so there is no lasting premium for a 5-day average to hold. Its
standard deviation is 4.2 bps, against 10.0 bps for the gap common to both coins. The next-day correlation with the return is -0.04, which is what late prints or one-minute timing differences would give (likely, not tested).
Turning the sign around would have earned about 7.5% a year gross and paid about 6.8% in cost: nothing is left, so do not flip it. Closed at the daily scale.
