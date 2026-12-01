# PREREG71: resting orders for Q42's daily trades (pre-registered)

Written and pushed 2026-11-30 before any code for it exists or runs. This measures a cost. It forecasts nothing.

## Hypothesis
Q42 is charged a taker fee on every trade. A resting order pays the lower maker fee. If the price has no drift over the next hour, waiting
at a fixed price costs nothing on average before fees (a stopped martingale: the trades that fill a little better pay for the ones that run
away). Then the saving is about the fee gap times the filled share. What can break it is drift: Q42 buys strength and sells weakness, so
the price may keep moving away from the order.

## How it differs from closed tests
PREREG8, 17, 21 and 37 used resting orders to enter short trades for profit. There adverse selection of 1-2 bps decides. Here the trade is
wanted anyway, the holding period is days, and the alternative costs 60-80 bps. PREREG68 changed the positions; here Q42's positions are kept.

## Data
Q42's context, BTC and ETH Coinbase 1-minute candles, cut at `lab.DISCOVERY_END` and asserted. Trades 2020-01-01..2025-06-30. No ticks, no download.

## Fees (bps, one way)
| level | maker | taker | source |
|---|---|---|---|
| A | 40 | 80 | Kraken Pro, lowest tier, read 2026-11-30 |
| B | 40 | 60 | Coinbase's "at most 0.4 / 0.6%", from a search excerpt; its page refused to load, so not verified |

Slippage of a taker order is 1 bp more. The owner's own fee tier is not known here.

## Rule (one candidate)
Trades: the daily changes of the act positions `T * taper` of Q42 run at level's taker cost (same trades for both books).
- `P0` = close of the first 1-minute bar at or after 00:00 UTC of day t+1 (so one minute after the decision).
- **TAKER:** fills at P0, worse by 1 bp, taker fee.
- **PASSIVE:** limit `L` = P0, better by 1 bp, live for the 60 minutes after that bar. Filled, at L and the maker fee, when a bar trades through L by at least
  1 bp (low for a buy, high for a sell). Not filled: taker at the close of the last bar in the 60 minutes, worse by 1 bp, taker fee. No bars: that same taker fill
  at P0. 60 minutes is fixed: the miss share falls about as 1/sqrt(time), and the exposure to drift grows with time.
- Cost of a trade in bps = side times (fill price / P0 - 1) plus the fee. Weight = |trade|.
- Book PASSIVE = book TAKER + 0.6 x 0.5 x sum over coins of |trade| x (cost TAKER - cost PASSIVE), booked on day t+1. Book TAKER is Q42 at the taker fee and 1 bp
  slip. Taper stays as in TAKER.

Integrity: `run_round66.integrity` or the run stops. **Trials charged: 1 (853 -> 854).**

## Pass rules (both levels unless said; all must hold)
1. Weighted mean cost: PASSIVE lower than TAKER by at least half of the fee gap (20 bps at A, 10 at B).
2. Filled share by weight at least 80%.
3. Weighted mean saving above 0 in each of 5 blocks (`purged_embargoed_splits(n, 5, 10, 10)`, first 10 days of each left out).
4. Block bootstrap of the book's daily difference (20 days, 4000 draws, seed 71): mean above 0 in at least 97.5%.
5. Exits only (trades to 0): weighted mean saving above 0. 6. Worst day of the book's difference no worse than -0.50% of the account.
7. Book Sharpe at least TAKER + 0.06 at A and + 0.03 at B; max drawdown no more than 0.5 points deeper.
8. Strict fills (through L by 5 bps): saving still above 0 at B. 9. Order sent 10 minutes late (TAKER too): saving above 0 at B.

## Reported, not judged
Filled share, gross cost (fees off) and saving by buy/sell, entry/resize/exit, coin and year; minutes to fill; the mean and worst 20 unfilled trades; the 99th percentile
of the extra cost; the book's geo, Sharpe and drawdown; the saving per year in points. The same with the maker fee equal to the taker fee, which isolates the drift cost.

## Limits, stated first
One-minute bars do not show the queue, and a bar's low can be one small trade. Orders are assumed small and fully filled. A pass proves no live fill rate.

## Predictions
PASS, 4 in 5. I expect a filled share near 95% and a gross cost near 0, so most of this result is the fee arithmetic. The likely failure is rule 5 or 6, after a crash.

## Decision
A pass means a paper ledger of resting fills on the Pi's live feed, before any change to the engine. Fail: no other offset, time limit, level of urgency
or fee pair. `run_round71.py` to `results/round71.json`.

## Result (2026-11-30, one run, `results/round71.json`)
**PASS on all rules at both fee levels** (16 of 16 checks). Integrity passed; all 2,358 expected trades were simulated.

| level (maker/taker) | saving per trade | of the gap | filled | book TAKER -> PASSIVE: Sharpe, geo %/mo, DD | gain a year | worst day |
|---|---|---|---|---|---|---|
| A 40/80 | 35.7 bps | 89% | 95.8% | 1.286 -> 1.423, 2.04 -> 2.28, -21.4 -> -19.7 | +2.80 points | -0.28% |
| B 40/60 | 16.7 bps | 83% | 95.8% | 1.365 -> 1.430, 2.21 -> 2.32, -20.9 -> -20.1 | +1.35 points | -0.28% |

Strict fills (5 bps through): saving 31.6 / 13.3. Ten minutes late: 36.1 / 16.9. Blocks at B: 15.3, 13.9, 20.7, 20.8, 18.4. Median fill in 1 minute.

**Diagnosis.** 1. The fee gap is most of the result, as predicted. The part that is not fees is a loss: passive costs 3.5 bps gross against 1.0 for a taker, so drift took about 2.5 bps
(I predicted 0). Q42 buys strength and sells weakness. 2. The price of waiting is in the 4% of size that misses: 106 bps on average, 401 at worst; the worst 1% of trades cost 116 bps more than a
taker order. 3. Entries lost nothing (gross saving +0.1), exits 3.3 and resizes 2.5 bps. 4. The miss share and the cost were highest in 2020 (7.3 bps), the fastest market.
The yearly rows divide weight by the whole window, so read their savings, not their weights.

**What it does not show.** One-minute lows may be one small trade, and the queue is not modelled, so real fills will be worse than 95.8%. Fees are the published lowest Kraken tier and
an unverified Coinbase figure, not the owner's. It is a cost saving of about 1 to 3 points a year at those fees, not an alpha, and the window has been seen 854 times.
Next, by the decision above: a paper ledger of resting fills on live data, no engine change.
