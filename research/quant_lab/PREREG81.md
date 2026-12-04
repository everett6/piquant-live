# PREREG81: Bitcoin intraday time-series momentum, first half-hour to last half-hour (pre-registered)

Written and pushed 2026-12-03 before any code for it exists or runs. Trade judge in the style of PREREG8/10, without
holdout A (2025-07 on stays sealed).

## Hypothesis
The return of the first half-hour of the UTC day predicts the return of its last half-hour. Shen, Urquhart and Wang
("Bitcoin intraday time-series momentum", Financial Review 57(2), 2022) report this in and out of sample on several
exchanges, strongest in downturns; it follows Gao, Han, Li and Zhou (2018) for the S&P 500 ETF. The usual reason is
late trading that completes the day's early move. The paper's full text could not be read (the hosts block automated
reads), so the rule below is the standard first-to-last half-hour version, not a copy of the paper's tables.

## How it differs from closed tests
PREREG10 traded a whole session's average drift (T1) and a US-hours range breakout (T2). This uses the sign of one
half-hour to trade a different, later half-hour. PREREG8/9 traded 1-minute shock patterns. No daily input is used.

## Data
Coinbase BTC-USD 1-minute candles, cut at `lab.DISCOVERY_END`, asserted. Four test periods (no parameter is fitted, so all
four are tests): D 2016-01-01..2017-12-31, C 2018-01-01..2020-12-31, B 2021-01-01..2022-12-16, E 2022-12-17..2025-06-30.

## Rule (one candidate)
For each UTC day: the first window is 00:00-00:29 and the last window 23:30-23:59 (1-minute bars by start time). Skip the
day if either window has fewer than 24 bars. `r1` = close of the first window's last bar over open of its first bar,
minus 1. If `r1 > 0`, buy at the open of the last window's first bar and sell at the close of its last bar; if `r1 < 0`,
short the same way; if `r1 = 0`, no trade. 1x, one trade a day.
Costs as PREREG10 (`strategies10._cost`): 1 bp slippage and 6 bps fee each side (14 bps round trip), funding 0.1 bp/h.

## Pass rules (all must hold)
1. Net mean per trade above 0 in each of D, C, B and E, each with at least 100 trades.
2. Pooled net t-statistic above 2.
3. Pooled 1x geometric monthly return above 0.

**Trials charged: 1 (948 -> 949).**

## Reported, not judged
Per period: trades, gross and net bps, win rate. Pooled: OLS slope and t of the last-window return on `r1`; gross and net
when the previous daily close is below and above its SMA50 (the paper's downturn claim); share of long trades.

## Predictions
FAIL, about 1 in 25. PREREG10's breakout, the closest test here, earned +9.7 bps gross against 14 bps of cost over hours;
a 30-minute hold should earn less.

## Decision
A pass earns one paper entry in the engine. Fail: no other window, hour, coin, venue, threshold, regime filter, or maker
version. `run_round81.py` writes `results/round81.json`.
