# PREREG77: Q51 at Binance.US fees through the owner's $100 -> $500 -> $1,000 plan (pre-registered, reported only)

Written and pushed 2026-12-02 before `run_round77.py` exists or runs. Owner request (2026-12-02): after PREREG76 failed at Kraken and
Coinbase fees, "what about binance us", then "Yes, simulate" (the plan, with Q51, at Binance.US fees).

## Why, and why no trial
PREREG76 charged 85 bps a side (Kraken Pro tier 1 taker). Binance.US charges a small account 0% maker and 0.019% taker on BTC, ETH and
SOL (https://www.binance.us/en/fee/schedule, read 2026-12-02: "0% maker and 0.02% taker on all other pairs"; Tier 0 is BNB/USD only).
That is about the cost PREREG51 used when Q51 passed (2 bps fee + 1 bp slip). Nothing is selected, tuned or judged here: one strategy,
named before the run (Q51, the only long-horizon pass at low fees), plus BTC buy-and-hold for reference. **Trials charged: 0** (945
stays). This is not a rerun of PREREG76's selection, whose verdict (FAIL at Kraken/Coinbase fees) stands.

## Costs (one way, on the traded share of the account)
| level | fee | slip | total | basis |
|---|---|---|---|---|
| BNUS | 2 | 2 | 4 bps | taker 1.9 bps (fee page); slip from the live book 2026-12-02 22:00 PST: a $1,000 market order cost 1.85-2.0 bps vs mid, $100 0.9-1.5 |
| BNUS_STRESS | 2 | 8 | 10 bps | wider spreads in busy markets (one live snapshot cannot show those) |

Each plan deposit pays the level's total on the whole deposit.

## What is run
- Q51 (`Q51_btc_eth_sol_volparity_spot`) and BH, by the live Go code (`research/quant_lab/trendreplay`), exactly as in PREREG76:
  fresh start 2021-09-01, window 2021-09-01 .. 2025-06-30 (Q51 needs SOL), data cut before 2025-07-01 and refused by trendreplay.
- The owner's plan, PREREG76's rule unchanged (`run_round76.plan_year`): $100 at the start of quarter 1; after a quarter that never fell
  more than 10% below its start value, top up to $500, then $1,000; four quarters. Rolling quarter starts in the window, and 2,000
  bootstrapped years (20-day blocks, seed 77).
- Reported per level: yearly growth, worst drop, Sharpe, 2022 return, the four one-year blocks of PREREG76, and the plan's share of
  years reaching $1,000, median and 5th-percentile gain, worst year, share of losing years, and the year starting 2022-01-01.

The only code change outside the new script: `run_round76.plan_summary` gains a `fee` argument (default 0.0085, so PREREG76 is
unchanged) that it passes to `plan_year`.

## Predictions (before running)
Q51 at BNUS: growth 15-25% a year, worst drop 20-25%, 2022 between -10% and 0%. The plan reaches $1,000 in most years, with a median
gain of $50-$100 and a worst year near -$150. BH grows more in bull years but falls about 75%, and its plan years lose up to about $300.

## Decision
Reported only; nothing changes on the Pi. The Pi's Q51 paper ledger already runs at 2 + 1 bps (close to BNUS). The owner's go-live bar
(a month of paper profit) still applies, and real money stays the owner's decision. `run_round77.py` writes `results/round77.json`.
