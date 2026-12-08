# PREREG84: big traders against the crowd, Binance perpetual positioning, BTC and ETH (pre-registered)

Written and pushed 2026-12-07 before any data for it is downloaded and before any code for it exists or runs. Only the
archive's file names were listed (to count missing days: none). Sleeve, book and the ten pass rules are those of
`PREREG69.md` (`run_round69.judge_sleeve`) with PREREG79's two changes (rules 7 and 10 at 95%), seed 84, rule 8 with
N = 1106 (PREREG82's 1104, plus PREREG83 and this trial), and one change of window (below).

## Hypothesis
When large traders lean further long than the crowd, the coin keeps rising over the next days; when they lean further
short than the crowd, it does worse. In US agricultural futures, the net position of large speculators forecasts price
continuations, while small traders' positions hardly forecast anything (Wang, Journal of Futures Markets 2001, from the
CFTC Commitments of Traders reports). Binance publishes the same split for its perpetual futures every 5 minutes: the
position-weighted long/short ratio of its top 20% of accounts by margin, and the long/short ratio of all accounts.

## How it differs from closed tests
No test here has used positioning data. PREREG31 used funding (the price of leverage, one number for everyone); this
uses who holds the positions, as the gap between two groups, so a market-wide crowding level cancels. PREREG80 used
attention, PREREG69 a price gap. The past return is not an input; the correlation with Q42's trend position is reported.

## Data
Binance USDT-M daily metrics files (`data.binance.vision/data/futures/um/daily/metrics/<SYM>/`, free, no key), fields
`sum_toptrader_long_short_ratio` (top traders, positions) and `count_long_short_ratio` (all accounts). BTCUSDT from
2020-09-01, ETHUSDT from 2021-12-01 (the first files), both requested only up to 2025-06-30 and saved under
`~/piquant-data/positioning/`. BTC and ETH Coinbase daily closes, C1, DTB3 and Q42 as in PREREG69. Cut at
`lab.DISCOVERY_END`, asserted.

A day's value uses its rows with both fields finite and above 0. A day with fewer than 144 such rows (half a day) counts as
missing and carries the last value. More than 20 missing days for a coin in the scored window stops the run.

## Rule (one candidate)
Per coin:
- `D(d)` = mean over day d's rows of `ln(sum_toptrader_long_short_ratio) - ln(count_long_short_ratio)`.
- `a(t)` = mean of `D` over days t-7..t-1 (the file of day t is not used at close t, so publication lag cannot leak).
- `z(t) = (a(t) - mean) / std` over the previous 365 values of `a`, t not included, at least 180 values (population std);
  before that, or if the std is 0, z = 0.
- Weight `0.5 * held(z)` (`strategies69.held`: target `clip(z, -2, 2) / 2`, moved only when it drifts more than 0.25),
  long or short, decided at close t, held over t+1.

## Window (the one change to the judge)
The metrics start in late 2020, so the judge's 2020-01-01 start would score about 14 months of an empty sleeve and fail
rule 6 by construction. Scored window: from the first day BTC's z can be non-zero (its 180th value of `a`, about
2021-03) to 2025-06-30. Q42 is still computed on the full history and then cut to the window. ETH's weight is 0 until its
own z starts (about 2022-06). `judge_sleeve` gets an optional `start`; without it every past round is unchanged.

Integrity: `run_round66.integrity` or the run stops. **Trials charged: 1 (951 -> 952).**

## Reported, not judged
The judge's list. Per coin: missing days; rank correlation of z with the next 1, 5 and 20-day return; the same for each
leg alone (the top-trader term and the all-accounts term, each z-scored the same way; a description, nothing is chosen
from it); correlation of z with the past 7-day return and with Q42's trend position; share of days long, short and flat.

## Predictions
FAIL, about 1 in 10. Binance's "top traders" are big accounts, not proven informed ones; PREREG31 found crowding (high
funding) followed by higher returns, not lower; about 4.3 years and two coins; and the book bar is high (DSR at N = 1106).

## Decision
A pass earns one shadow paper ledger: the daily files appear on the archive within a day, which the one-day lag allows,
and the Binance API itself is geo-blocked here. Fail: closed, with no other ratio pair (accounts against positions),
window, lag, sign, band, coin or venue. Open-interest growth (Hong and Yogo, JFE 2012) is a different idea, not a variant,
and would need its own pre-registration. `run_round84.py` writes `results/round84.json`.

## Result (2026-12-07, one run, stopped by its own data rule before scoring)
**NOT SCORED. Closed.** The run stopped at the missing-day check: BTC 321 and ETH 320 days in the scored window have
fewer than 144 usable rows. All daily files exist, but Binance's archive leaves **both** top-trader fields (positions
and accounts) empty from 2021-12-31 to 2022-12-14, apart from 2022-05-28..06-24; BTC also has one thin day (2021-06-22).
Only row counts and field presence were looked at; no signal was compared with any return, and no `round84.json` exists.
The 6 synthetic tests in `test_strategies84.py` passed first.

Not amended. Starting after the hole (z from about 2023-06) would leave about two years, too short for this judge (rule 8
at N = 1106), and that window would be chosen after seeing the data. The account-based pair has the same hole, so a
field swap does not help either. The trial stays charged (952). Big-trader positioning from this archive is closed.
