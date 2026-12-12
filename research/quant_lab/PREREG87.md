# PREREG87: OpenEvolve rewrites the trend rule again, with its own features, judged on forward paper only (pre-registered)

Written and pushed 2026-12-11 before any code for it exists or runs. **Owner override:** PREREG86 failed and closed
("no variants of failed tests"); on 2026-12-11 the owner chose to override that rule for one rerun judged only on
future paper days ("Override, paper only"). Because 2023-25 was used to judge PREREG86, no backtest window is clean for
this idea any more: this test is decided only by days that do not exist yet. The 2025-07+ holdout stays sealed.

## What is evolved
`positions(px, f) -> dict[str, array]` between EVOLVE-BLOCK markers. `px` holds daily OHLCV for "BTC" and "ETH"
(ETH aligned to BTC's rows); `f` is a DataFrame of the discovery engine's 29 causal daily features
(`auto_discover.FEATURE_FAMILY`: funding, volatility, flow, macro, breadth and trend features from
`feature_store.build_unified_features`, built on the full history, the multimodal file included), aligned to the same
rows. It returns one position per row per coin in [0, 1] (spot, long only, at most 1x), decided at the row's close and
held over the next day. New in PREREG87: the rule may combine the features with prices however it likes ("its own
features"). Seed: today's `dual_1x` rule (ignores `f`), so the seed scores exactly 0.

## Fitness (fixes PREREG86's flaw)
On every pre-holdout row: px and f from 2019-01-01 to 2025-06-30, book days 2020-01-01 to 2025-06-30 (the evaluator
asserts the cut). The book is **the trend sleeve alone**: both coins' trend slots (half each), idle cash at DTB3,
US spot costs, no carry and no drawdown taper (`run_round86.trend_book`). Five purged folds of the book days
(`feature_store.purged_embargoed_splits`, 40-bar purge and embargo, the first 40 bars of each test block dropped).
Fold score = the annualised Sharpe of the daily return **difference** (variant minus seed); 0 when they are equal.
A flat rule no longer scores well for being calm: it scores well only if being out beat being in.
Fitness = the median fold score. Score 0 if yearly turnover exceeds twice the seed's, or if any check fails.
Only the number (or a check's error text) goes back to the generator.

## Checks (any failure scores 0)
PREREG86's checks 1-4 as built in `oe_engine/sandbox.py` (no files, network, eval or imports; no calendar names or
numbers above 400; causality at 20 cut days drawn from the book days with seed 87, cutting px and f; positions in
[0, 1], NaN = flat, 60 s per call).

## Run
OpenEvolve 0.4.1, local Bonsai-27B, 40 iterations, 2 islands, diff edits, seed 87, the `oe_engine/` settings with
the new task text. Run once. The best program by fitness is the candidate; if its fitness is <= 0 the result is FAIL
and nothing goes to paper. **Trials charged: K = every program scored** (seed included); registered 991 -> 991 + K.

## Judged on forward paper only
A nightly step of the existing `piquant-discover` service (no new timer) records both sleeves, the candidate's and the
seed's, on each newly completed UTC daily close, from public daily candles and the features rebuilt that night.
Each day is written once to `results/paper87.json` and never recomputed. Day 1 is the first close after the step is
deployed. An **active day** is one on which either sleeve held a position.

**Pass, at the 90th active day (both must hold):**
1. The candidate's total return over the active days >= the seed's.
2. The candidate's max drawdown over the recorded days is no deeper than the seed's.

If 365 calendar days pass with fewer than 90 active days: no verdict, closed. Recording continues after the verdict
(reported only).

## Decision
- **Pass:** the owner may choose to port the rule to the engine; nothing changes without the owner's explicit OK.
- **Fail or no verdict:** OpenEvolve on the engine's trend rule is closed for good. No further override is proposed.

## Known weak points
- 90 active days are far too few to prove an edge; a pass shows only that the rule did not do worse on new days.
- The paper record is computed from daily closes at the cost model, not from engine fills.
- The trend sleeve is judged without carry and taper; a port would interact with the taper.
- Features whose forward feed fails turn NaN; the rule then trades on what remains. Feed gaps are logged.

## Prediction
Fitness > 0 (very likely: 40 tries on known data). Forward: about a coin flip, slightly worse, since the seed already
passed many tests and the candidate is fitted to the same years.

## Evolution result (2026-12-11, run once): to forward paper; verdict pending
Harness committed (77967a1) before the run; `results/round87.json` is the record. OpenEvolve ran 40 iterations on local
Bonsai-27B: **K = 36 programs scored**, 6 stopped by checks (5 raised, 1 unreadable), 15 beat the seed. Registered
trials 991 -> **1027**. Best: program 24, fitness **+1.21** (median fold Sharpe of the daily difference). It is the seed
minus a small cut when a coin's 21-day return is negative and its 20-day volatility is above 70% a year, plus a smaller
add in calm uptrends (`oe_engine87/best_program.py`). It goes to the nightly paper record (`paper87.py`).

**Reported, not judged:** the change is tiny. On the evolution rows its positions differ from the seed's by 0.05% on
average (at most 1.8%); its sleeve made +0.09% a year more (56.07% vs 55.98%), Sharpe 1.485 vs 1.484. The fitness
rewards a consistent difference, however small, so evolution found a near-copy of the seed. The forward comparison will
therefore be decided by hundredths of a percent; a pass would show no economic difference, and porting it would change
nothing that matters. The rules stand as written.

## Note (2026-12-11, audit; no rule changed)
The feed-gap log in "Known weak points" could never fire: the feature builder fills gaps forward (then with 0), so a
dead feed shows as a frozen value, not NaN. It was removed from `paper87.py`. It does not matter for this candidate:
`best_program.py` reads only `BTC/ETH_ret21` and `BTC/ETH_vol20_ann`, which are built from the daily candles.
