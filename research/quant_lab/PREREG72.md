# PREREG72: Q51 at US retail costs, plus SGOV, managed futures (KMLM/DBMF), PDBC and USDU (pre-registered)

Written and pushed 2026-12-01 before `run_round72.py` exists. No code has read prices or returns for SGOV, KMLM, DBMF, PDBC or
USDU (none is in `~/piquant-data/etf`). The owner asked for this test ("testing Q51 + SGOV + KMLM/DBMF + PDBC/USDU with
realistic costs before any code touches holdout data").

## Question
Q51 was judged at 2 bps fee + 1 bp slip, with 40% of the account in a carry book that is short Binance USDT perpetuals
(`strategies19` rule C1). A US retail account pays about 60 bps per crypto trade and cannot use Binance.com. Two things are
asked, in one trial:
1. At these costs, and with the carry book replaced by T-bills (SGOV), is Q51 still a sleeve worth holding?
2. Does putting part of the account into managed futures (KMLM, DBMF), commodities (PDBC) and the dollar (USDU), instead of
   T-bills, improve risk-adjusted return next to Q51?

## How it differs from closed tests
PREREG48 and PREREG59 closed "the crypto trend rule run on ETFs". No trend rule is run on any ETF here: the ETFs are held at
fixed weights. KMLM and DBMF follow trends inside the funds, which this test does not model or change. Q51's signals,
windows, taper and 60/40 split are unchanged. Only costs and the carry book change, to what the owner can actually trade.

## Sleeves (daily returns)
- **Q51-US:** `run_round51.simulate_multi_asset_volparity_spot` with the published inputs (BTC, ETH, SOL positions, 20-day
  inverse-vol weights, taper 0.06/0.20/floor 0.40, `trend_share` 0.60, `carry_share` 0.40), run from 2020-01-01 as published.
  Changes: `taker_bps` 60, `slip_bps` 1; `carry_ret` = SGOV's daily total return (0 on days NYSE is closed; DTB3/365 before
  SGOV's first close, which only affects the taper's warm-up); `rate_pct` = 0 (idle USD on Coinbase earns nothing; USDC rewards
  are not counted).
- **MF:** half KMLM, half DBMF, rebalanced with the portfolio. DBMF alone before KMLM's first close.
- **PDBC**, **USDU**, **SGOV:** dividend-adjusted closes from `etf_discover.load_etf_closes(tickers=..., end="2025-07-01")`.
  Expense ratios are already inside these prices and are not charged again.

## Portfolios (weights fixed now, without data; no other weights will be tried)
- **P (candidate):** Q51-US 50%, MF 20%, PDBC 10%, USDU 10%, SGOV 10%.
- **B (benchmark):** Q51-US 50%, SGOV 50%. Same crypto exposure, so P minus B measures what the diversifiers add over T-bills.

Both run on NYSE trading days. Q51-US returns of the crypto days after the last NYSE day, up to and including this one, are
compounded into this day (a crypto day's bar closes at 00:00 UTC, after that day's NYSE close). Weights drift between
rebalances. Rebalance: target set at each month's last NYSE close, traded at the next NYSE close. Start: 2020-06-01 at target.

## Costs (one way, per unit of the account traded)
| | base | stress | source |
|---|---|---|---|
| Crypto inside Q51-US | 60 bps fee + 1 bp slip | 80 + 1 | Coinbase "at most 0.6%" (PREREG71 level B); Kraken Pro lowest tier (level A) |
| Q51-US rebalances | 61 bps on the whole change in its weight | 81 bps | conservative: as if all of Q51-US were crypto |
| SGOV | 1 bp | 3 | my estimates of half the bid-ask spread, set before any data; not looked up |
| DBMF | 5 | 15 | same |
| PDBC | 5 | 15 | same |
| KMLM | 15 | 45 | same; the thinnest of the five |
| USDU | 10 | 30 | same |

Commission $0. SEC sell fees (about 0.03 bps) are ignored. Money moving between broker and exchange is assumed instant and free.
Taxes are not modelled.

## Windows
- **Stage 1 (in-sample):** 2020-06-01 .. 2025-06-30. Every input is cut at `lab.DISCOVERY_END` (2025-07-01), and the script
  asserts that no row on or after it reaches any calculation.
- **Stage 2 (holdout):** 2025-07-01 .. the last close before the run. Read only if Stage 1 passes **and** the owner says so in
  chat (the owner's lock on Period A). Q51's crypto returns in this window were already seen in PREREG51, 62 and 64, so the
  holdout is clean for the five ETFs and for P against B, not for Q51 alone.

## Integrity (the run stops if one fails)
Each ETF's first close is within 10 trading days of its launch (SGOV 2020-05-26, DBMF 2019-05-08, KMLM 2020-12-02, PDBC
2014-11-07, USDU 2013-12-18). No gap of more than 5 NYSE days after that. No daily move above 25%. Q51-US at the published
costs, with C1 carry and DTB3, gives exactly the daily returns `run_round51` gives over Stage 1.

**Trials charged: 1 (854 -> 855).** Stage 2, if run, adds 1.

## Stage 1 pass rules (base costs unless said; all must hold)
1. Q51-US alone: CAGR above SGOV's CAGR, and Sharpe at least 0.50.
2. P's Sharpe at least B's + 0.10.
3. P's max drawdown shallower than B's.
4. P's CAGR at least B's - 1.0 point a year.
5. Deflated Sharpe of P at least 0.80 at n_trials = 855.
6. Stress costs: P's CAGR above 0 and P's Sharpe at least B's.
7. P's Sharpe at least B's in at least 3 of 5 blocks (`feature_store.purged_embargoed_splits(n, 5, 10, 10)`).

## Stage 2 pass rules (all must hold)
1. P's Sharpe at least B's. 2. P's CAGR above 0. 3. P's max drawdown no more than 2 points deeper than B's.

## Reported, not judged
Each sleeve's CAGR, Sharpe, max drawdown and correlation with Q51-US. Q51 at the published costs against Q51-US, and the cost
drag in points a year (fee, lost C1 carry, unpaid idle cash). Q51-US at the PREREG71 resting fill (40 bps maker + 3.5 bps).
Turnover and cost by sleeve. Calendar-year returns of P and B, and the 2022 drawdowns.

## Limits, stated first
Stage 1 is about 5 years, so a Sharpe has a standard error near 0.5; it can catch a clear failure, not prove a small gain.
KMLM has only 4.6 years in it. The weights and rules were set by someone who knows roughly how these funds did in 2022, so
the in-sample is not blind in that sense. That is why Stage 2 exists. The ETF spread costs are estimates. Daily closes say
nothing about fills of a few hundred dollars on thin ETFs (KMLM, USDU).

## Predictions (before running)
- Rule 1: Q51-US passes. Positions flip rarely (SMA50 signals), but the weights and taper move a little every day and each move
  pays 61 bps; I expect the fee to cost 2 to 5 points a year, and the lost C1 carry about 2 to 4 more. About 3 in 5.
- P against B: managed futures did well in 2022, but Q51 was mostly out of crypto then, so the hedge pays least when it is most
  needed. In 2023-24 the diversifiers likely trailed T-bills. I expect a Sharpe gain under 0.10 (rule 2) and DSR under 0.80
  (rule 5). Overall PASS about 1 in 6.

## Decision
PASS both stages: a paper ledger of P only, with no change to the live engine. FAIL at any stage: closed. No other weights,
funds (other managed-futures, commodity, dollar or bond ETFs), rebalance rules, cost levels or windows under any number.
`run_round72.py` writes `results/round72.json`.
