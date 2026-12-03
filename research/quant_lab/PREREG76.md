# PREREG76: every strategy and feature at a $100-$1,000 account's real fees (pre-registered)

Written and pushed 2026-12-02 before `run_round76.py` or `trendreplay` exist or run. Owner request (2026-12-02): "do rigorous
test for long term trading and short terming with all the features ... choose the best performing one with a good low drawdown
including fees and ping, assume we start with 100 for the next quarter, if it doesnt dip in a bear market then we go to 500 and then
1k by the end of the next yr".

## Why this is a new test
Every earlier test charged 2-3 bps a side (spot) or 6 bps (futures): fees for large accounts. An account of $100-$1,000 trades in the
lowest fee tier, about 30 times dearer. No strategy is changed here; only the cost and the size of the account change, and all
candidates are judged together with one selection rule fixed below.

## Costs (one way, on the traded share of the account)
| level | fee | slip + delay | total | source |
|---|---|---|---|---|
| BASE | 80 (taker) | 5 | 85 bps | Kraken Pro tier 1 ($0+ volume): 0.40% maker / 0.80% taker, https://www.kraken.com/pro/fees, read 2026-12-02 (same as PREREG71) |
| MAKER | 40 (maker) | 0 | 40 bps | same page; resting orders filled (PREREG71 PASS: resting orders filled for daily trades) |
| HIGH | 90 (taker) | 10 | 100 bps | Coinbase Advanced US entry tier 0.50% / 0.90% after 2026-09-16, from two news sites; Coinbase's own page not read |

Ping: the Pi measures about 240 ms to Coinbase. Daily decisions are made at the UTC close and filled at the next bar; the 5 bps slip
covers a fill up to a minute late. Spot only, long or flat, no leverage, no funding, idle cash earns 0. A variant with leverage above 1x
is run and shown but cannot be chosen: a US spot account of $100 cannot hold 2x, and one nano Bitcoin futures contract (0.01 BTC,
about $900) is bigger than the account.

## Candidates (87, fixed here; trials charged 87, 858 -> 945)
- **G1, the live trend ledgers (20):** every entry of `internal/trend.Variants` except E4 (it needs 6-hour bars, and it is 2x), run
  by the live Go code itself (`research/quant_lab/trendreplay`, which only replays daily closes through `trend.State`). Only `FeeBps`,
  `SlipBps` and `FundingBpsH` are overwritten with the cost level; nothing else changes. BH is BTC buy-and-hold.
- **G2, holds of a quarter or a year (3):** H2 BTC/ETH 50/50 rebalanced on the first day of each quarter; H3 the same each year;
  H4 BTC/ETH/SOL one third each, rebalanced each quarter. The first buy and every rebalance pay the cost.
- **G3, every feature (64):** the 32 columns of `feature_store.build_unified_features` (all features the nightly discovery may use),
  each as two rules: "up", long BTC and ETH at half each when the feature is above the median of its last 365 values (today
  included, at least 180 present), flat otherwise; "down", long when below. Missing value: flat. Decided at close t, held over day
  t+1 (`lab.position_returns`, BTC and ETH sleeves at half weight each). Nothing is tuned.
- Not included: the nightly discovery's shadow list (picked by a search on this same data, so its scores here would be inflated;
  it is already paper-tested on the Pi), and intraday strategies (see below).

## Data
Coinbase daily candles (`~/piquant-collect/daily_csv`), cut before `lab.DISCOVERY_END` (2025-07-01) on load and asserted, in Python
and in Go. SOL starts 2021-06-17.
- **Selection window:** 2021-09-01 .. 2025-06-30, the span every candidate can trade (SOL needs 50 days first). It holds the 2022
  bear market. Every ledger starts flat at equity 1 on 2021-09-01, with earlier closes as history only.
- **Early window:** 2018-01-01 .. 2021-08-31 (the 2018 bear market), for candidates without SOL, run as a separate fresh start.

## Selection (BASE cost, selection window)
Eligible: leverage at most 1x and maximum drawdown no deeper than -25% (the owner's limit). Winner: the highest Calmar (yearly
growth / |maximum drawdown|). No eligible candidate: FAIL.

## Pass rules for the winner (all must hold)
1. Deflated Sharpe at least 0.80 at BASE, with n_trials = 1,095 (1,008 counted by the nightly discovery as of 2026-12-02, which
   includes the 858 registered, plus these 87).
2. Yearly growth at least 10% at BASE and at least 5% at HIGH.
3. 2022 (bear market): calendar-year return at least -10% and drawdown inside 2022 no deeper than -15%, at BASE.
4. Early window at BASE (candidates without SOL): drawdown no deeper than -30% and 2018 return at least -15%. A winner with SOL cannot
   be tested here; this is then recorded as not testable, not as a pass.
5. PBO (`lab.pbo_cscv`, 10 blocks, all eligible candidates at BASE over the selection window) at most 0.30.
6. Return above 0 in at least 3 of the 4 blocks 2021-09..2022-08, 2022-09..2023-08, 2023-09..2024-08, 2024-09..2025-06, at BASE.

Stage 2 (holdout, 2025-07-01 .. the last close): the winner only, only if Stage 1 passes **and** the owner says so after reading
Stage 1. It passes if the return is above 0 and the drawdown no deeper than -25% at BASE. It adds no trial.

## The owner's plan, simulated (reported, not judged, no trial)
For the winner, BH and H2, at BASE: deposit $100 at the start of quarter 1. At the end of each quarter, if the account never fell
more than 10% below its value at the start of that quarter (deposits included), top it up to the next level ($500 total deposited,
then $1,000); if it did fall more, add nothing that quarter and check again next quarter. Four quarters in all. Each deposit pays 85
bps on the whole deposit. Run from every quarter start in the window the candidate covers (overlapping years), and on 2,000
bootstrapped years (20-day blocks of its selection-window days, seed 76). Shown: share of years that reach $1,000 deposited, money
deposited, ending value, gain or loss in dollars, the worst year, and the years starting in 2018 and 2022. Also shown: the share of
the winner's trades that would be smaller than $5 on a $100 account (exchanges refuse very small orders).

## Intraday trading (reported, no trial)
A round trip costs 170 bps at BASE (80 at MAKER). Every intraday test here lost money at costs of 6-14 bps a round trip (for example
PREREG9: -11.5 bps a trade with maker entries, -11.1 with taker). A loss that already exists at a tenth of the cost cannot turn into a
profit at the full cost, so no intraday rule is rerun and none is charged. The table in the result lists the earlier intraday results
with their costs.

## Predictions (before running)
Frequent traders lose most: the feature rules flip often and should mostly lose money at 85 bps. Holds trade least but fall 60-75% in
2022, so they are not eligible. The winner is likely a slow trend ledger (Q42, Q51, Q56 or Q57 style, with the drawdown taper).
Rule 1 is the hardest with 1,095 trials and under four years. Overall PASS about 1 in 5.

## Decision
PASS (and Stage 2 passed, if the owner runs it): a paper ledger of the winner at BASE cost and a $100 account on the Pi, before any
real money; the owner's go-live bar (a month of paper profit) still applies, and putting in real money stays the owner's decision.
FAIL: no strategy here is shown to work at a $100-$1,000 account's fees. Closed: no other cost level, window, threshold, feature rule
or candidate list. `run_round76.py` writes `results/round76.json`.
