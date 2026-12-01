# PREREG68: no-trade band on Q42's positions, derived from trading cost (pre-registered)

Written and pushed 2026-11-30 before any code for it exists or runs. Diagnosis: `docs/FAILURE_DIAGNOSIS_2026-11.md`.

## Hypothesis
Q42 trades its exact target every day. At the owner's real fees (50-90 bps one way) many of those trades cost more than they
earn. Trading only when the position is further than `b` from the target, and then only to the edge of the band, keeps most of the
exposure for fewer trades.

## How it differs from closed tests
PREREG50 slowed the decision clock (late exits failed). Here every close is still checked and an exit to 0 is never delayed. The 0.10 band in 66/67
was on a size multiplier. Nothing is fitted and no forecast is made.

## Data
BTC and ETH daily (Q42's context, `auto_discover._load_real_market_context`), C1, DTB3, cut at `lab.DISCOVERY_END` and asserted.
Scored 2020-01-01..2025-06-30. No ticks, no download.

## Rule (one candidate)
Per coin, `T` = Q42's dual-speed target (`ctx["dual_1x"]`). `eps` = one-way cost as a fraction (taker + slip).
- `eta2_t` = mean of `(T_s - T_{s-1})^2` over the last 365 days up to and including t, at least 90 values (before that b = 0).
- `sig2_t` = EWMA (half-life 30 days, `adjust=False`) of squared daily log returns through t.
- `b_t = min(0.50, (1.5 eps eta2_t / (2 sig2_t))^(1/3))`. 2 is the risk aversion, fixed.
- Held `h` (start 0): `T_t = 0` -> 0. Else if `h < T_t - b_t`: `h = T_t - b_t`. If `h > T_t + b_t`: `h = T_t + b_t`. Else unchanged. Clip 0..1.
- `h` replaces T in `strategies36.simulate_qd_carry_portfolio` with Q42's shares and taper (6% to 20%, floor 0.40).
- **LINE:** T times one constant per coin, mean(h) / mean(T), at the same cost level.

Integrity: Q42 must reproduce its known numbers (`run_round66.integrity`) or the run stops. **Trials charged: 1 (850 -> 851).**

## Pass rules (US spot, at 50 and at 90 bps one way unless said; all must hold)
1. Sharpe at least Q42 + 0.05 and at least LINE + 0.05, at both. 2. Geo monthly at least Q42's, at both.
3. Max drawdown no deeper than Q42's, at both. 4. Futures stress (`US_FUTURES_STRESS`, C1 stress): geo at least Q42's.
5. At 3 bps: Sharpe at least Q42 - 0.02. 6. At 90: Sharpe above LINE's in at least 4 of 5 blocks
(`purged_embargoed_splits(n, 5, 10, 10)`, each without its first 10 days).
7. At 90: paired block bootstrap (20 days, 4000 draws, seed 68) Sharpe above Q42's and above LINE's, each in at least 98.3%
(0.05 split over PREREG68-70). 8. Turnover at 90 at most 0.80 of LINE's.
9. One more day of delay: Sharpe at 90 falls by no more than 0.15.

DSR at N = 1006 is reported, not judged. The difference of two books this alike cannot reach it, so judging it would decide the test
before it runs. Rule 7 uses 98.3% instead of the usual 95% for that reason.

## Reported, not judged
Mean b per cost and coin; days held away from T; turnover; each year; 3 bps and futures rows; DSR.

## Predictions
FAIL, 1 in 5. Turnover should fall clearly (rule 8). Rules 1 and 7 are the likely failures, because a late entry also costs return.

## Decision
A pass earns one shadow ledger at real fees. Fail: no other band formula, width, risk aversion or half-life. `run_round68.py` to `results/round68.json`.
