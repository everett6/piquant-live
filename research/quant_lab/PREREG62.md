# PREREG62: bull-market detector that raises leverage on Q51 (pre-registered)

Written and pushed 2026-11-29 before any code for it exists or runs. The owner asked for this daily test
("test if it detects a bull market it auto leverages"), which lifts the pause on new daily tests for it.

## Question
Does raising leverage only when a slow detector says "bull market" beat (a) no extra leverage and (b) plain
constant leverage with the same average exposure? Only (b) shows that the detection itself is worth anything.
Not a variant of PREREG38 (Kuramoto breadth), 39/44 (volatility), 31/32 (funding, stablecoins): those
detectors are not used. SMA200 has been used before in other roles (PREREG16, 46, 47, 58), never to lever Q51.

## Data
Same files, signals, weights, carry sleeve, taper (6% / 20% / floor 0.40) and 60/40 split as PREREG51.
Window 2020-01-01 .. 2026-10-31 (already seen many times: this is not a holdout). "A" = 2025-07-01 onward.

## Detector (fixed)
Bull at close t if BTC close > SMA200 and SMA200[t] > SMA200[t-20]. Acts on the next day's return.

## Arms (trend sleeve position = Q51 weight x dual-speed position x taper x L)
- REF: L = 1 always.
- BULL15: L = 1.5 in bull, else 1. BULL20: L = 2.0 in bull, else 1. (the two judged candidates)
- CONST15 / CONST20: L = k always, k = mean(L x sum of weights x positions) / mean(sum of weights x positions)
  over the window, before taper, from the matching candidate. k uses no returns.

All five arms trade the whole trend sleeve on US futures (6 + 1 bps per unit turnover, 0.1 bp/h funding;
stress 1.0 bp/h) so that they differ only in L. Idle cash earns DTB3 only on trend_share x max(0, 1 - position).
The published spot Q51 is recomputed as an integrity check (+2.641%/mo, -19.27%; stop if it does not match
to 0.01). No liquidation model: intraday gaps at 2x are optimistic here.

Trials charged: 4 (two candidates, two controls). Counter 840 -> 844.

## Pass rules (each candidate, all must hold, base costs)
1. Geo monthly >= REF + 0.30 points.
2. Max drawdown no worse than -25%.
3. Beats its matched constant arm on both Sharpe and geo monthly.
4. Sharpe >= REF Sharpe - 0.02.
5. A-period geo monthly > 0 and >= REF's.
6. Stress geo monthly > 0, and deflated Sharpe >= 0.80 at 844.

## Reported, not judged
- Detector: share of days in bull; number of episodes; each episode's start, end, BTC return and max BTC
  drawdown; share of bull-month days flagged and share of flagged days inside bull months (months by the
  existing +/-5% rule); mean next-20-day BTC return flagged vs not; days from the lowest BTC close in
  2022-06..2022-12 to the first bull flag, and from the highest close in 2021-10..2021-12 and in 2025-07..
  2025-12 to the first non-bull flag.
- Spot Q51 at other one-way costs per unit of turnover: 3 (published), 30, 50 and 90 bps. 50 / 90 bps are
  Coinbase's reported US entry maker / taker fees (web search 2026-11-29). Yearly turnover. Not a trial, nothing
  is selected from it; it answers the owner's "realistically".

## Predictions
Both FAIL. The detector should be right on average but late (weeks to months at both ends); leverage should
add return and drawdown in about equal parts, and the gap to the constant arm should be small. BULL20 should
break -25%. 2025-26 should be no better than REF.

## Decision
A pass earns a new, separately pre-registered forward paper ledger only, never live leverage. Fail: no reruns,
no other lengths, levels, coins or detectors of this family. Result written by `run_round62.py` to
`results/round62.json` and appended here.
