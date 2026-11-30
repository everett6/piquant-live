# PREREG64: HAR volatility forecast for Q51's coin weights (pre-registered)

Written and pushed 2026-11-30 before any code for it exists or runs, and before SOL 5-minute data is downloaded.
The owner said "Yes, test HAR". Follows the unjudged observation in PREREG63 (HAR's next-day volatility error was
24% below the 20-day measure's). Same model, not tuned. Not a Kronos variant and not volatility targeting (closed):
total exposure is untouched, only the split between BTC, ETH and SOL changes.

## Data
Everything as PREREG51 / PREREG62 (signals, C1 carry, DTB3, taper, 60/40 split, window 2020-01-01..2026-10-31, A =
2025-07-01 onward). Realized volatility: BTC and ETH from the local Coinbase 1-minute candles; SOL from Coinbase
public 5-minute SOL-USD candles (free, no key), 2021-06-17..2026-11-28, saved outside the repo.
The window has been seen many times and PREREG63 covered BTC/ETH volatility from 2025-07. It is not a holdout.

## Rule (one candidate)
- REF: Q51 as published, weights proportional to 1 / 20-day daily-return standard deviation.
- HAR: weights proportional to 1 / sqrt(HAR variance forecast for the next day), made at the same close.
  HAR exactly as in PREREG63: log RV on a constant, log of the last day's RV, and logs of the 7- and 30-day mean
  RV; OLS refitted every day on all earlier days of that coin; forecast exp(2 fit + 2 s^2); RV from 5-minute
  returns (days under 95% of 288 bars are invalid: not fitted on, previous RV carried into the features). At least
  60 fitted days.
- A coin is eligible on the same days as in REF. On any day when an eligible coin has no HAR forecast, all
  coins use the REF weights that day. No cap, no smoothing, no blend.

Integrity: REF must reproduce +2.641%/mo and -19.27% to 0.01, or the run stops. Trials charged: 1 (846 -> 847).

## Pass rules (all must hold, spot costs 2 + 1 bps unless said)
1. Sharpe >= REF + 0.05.
2. Geo monthly >= REF - 0.02 points.
3. Max drawdown no more than 0.5 points deeper than REF.
4. A-period geo monthly >= REF's.
5. Sharpe above REF's at 50 bps one-way cost as well.
6. Deflated Sharpe >= 0.80 at 847.
7. Paired circular block bootstrap of daily returns (20-day blocks, 4000 draws, seed 64): the Sharpe difference is
   above 0 in at least 90% of draws.

## Reported, not judged
Geo, DD, Sharpe, A and yearly turnover for both at 3, 30, 50 and 90 bps; mean absolute weight difference; share of
days on the fallback; calendar-year returns; 2020-01..2021-06 (two coins) versus later (three coins).

## Predictions
FAIL. The coins are highly correlated, so the split matters little (I expect a Sharpe change within +/-0.04); the
next-day forecast moves faster than the 20-day measure, so turnover rises and costs eat any gain at 50 bps. About
1 in 8 to pass.

## Decision
A pass earns a separate pre-registered forward paper ledger next to Q51, never a replacement by itself. Fail: no
other HAR horizon, smoothing, blend with RV20, coin set or realized-volatility estimator for Q51's weights.
Result from `run_round64.py` to `results/round64.json`, appended here.
