# PREREG86: OpenEvolve rewrites the main book's trend rule, BTC and ETH (pre-registered)

Written and pushed 2026-12-11 before any code for it exists or runs. The owner asked to run OpenEvolve on the main engine
as well as on the discovery generator. Unlike `oe_mutate/` (scored on free gates only), this run must score programs on
returns, so every program it scores is a trial and the result is judged once on days the run never saw.

## What is evolved
The trend legs of Q42 (`Q42_dualspeed_60_40_carry`: 30% Safe-QD + 30% R3_FastExit_QD + 40% C1 carry, with the 6%->20%
drawdown taper). It is the house benchmark, the base book the discovery engine's overlays ride on, and the book the Go
engine's `internal/trend/blend.go` ledgers mirror. Its trend positions are, per coin,
`dual_1x = 0.5 * (strategies35.coherence_positions(df, lev=1.0) + strategies40.r3_fastexit_qd_positions(df, lev=1.0))`.

OpenEvolve edits one Python function, between EVOLVE-BLOCK markers:
`positions(px: dict[str, pd.DataFrame]) -> dict[str, pd.Series]`, given daily OHLCV for "BTC" and "ETH" and returning a
held position per coin in [0, 1] (spot, long only, at most 1x: the same limits as `dual_1x`). The position on day t may
use rows up to close t; the simulator holds it over t+1, as for `dual_1x`. Everything else is fixed:
`run_round66.q42_daily(ctx, lab.US_SPOT, dual=positions(...))` with Q42's `SHARES` (trend 60%, carry 40%, taper),
the C1 carry leg, DTB3 cash and US spot costs. The seed program is today's `dual_1x` rule (it calls strategies35 and
strategies40, imported outside the block: pure functions of the rows given), so the seed scores exactly Q42. "Q42" in
the fitness and the rules means the seed's book on the same rows, so warm-up is the same for both. The seed must pass
every check below, or the run stops before any program is scored.

## Data and splits
- **Evolution window E: 2019-01-01 to 2022-12-31** (BTC and ETH Coinbase daily, the files the discovery engine uses).
  The evaluator cuts the data at 2022-12-31 before calling the program and asserts it; the program never receives a
  later row. E holds one bull market (2020-21) and one bear market (2022).
- **Test window T: 2023-01-01 to 2025-06-30.** Scored once, after evolution ends, by a separate script
  (`run_round86.py`). The program gets rows from 2019-01-01 to 2025-06-30 (E rows serve as warm-up) and only T days
  are scored. Clean for this run only: Q42 itself was chosen by earlier tests that saw these days.
- **Untraded coins U:** LTC/LINK and BCH/ETC (`data/*_1D.csv`, Coinbase, to 2025-06-30), the whole file, in the BTC and
  ETH slots. Never shown to the run.
- **Holdout (2025-07-01 onward): stays sealed.** Not read by the run, the test or the report.

## Fitness (on E only)
Five purged and embargoed folds of E (`feature_store.purged_embargoed_splits`, 40-bar purge and embargo, as the house
judge). Score = the median over folds of (annualised Sharpe of the program's Q42 book - Q42's own Sharpe in that fold).
A program scores 0 if any check below fails, or if its yearly turnover on E is more than twice Q42's (blocks fee-blind
churn). Returns are seen only through this number; the generator sees no daily returns and no test-window figure.

## Checks against cheating (any failure scores 0)
1. No access outside the given data: the forbidden-name check of `oe_mutate/evaluator.py` (no files, network, eval,
   imports beyond numpy and pandas, no lab, evaluator or cache names), applied to the code with strings and comments
   removed.
2. No calendar fitting: the names and attributes `index`, `loc`, `iloc`, `at`, `iat`, `Timestamp`, `datetime`,
   `to_datetime`, `date`, `year`, `month`, `day`, `strftime` are forbidden, and any number above 400 is forbidden
   (no window longer than 400 days, no hard-coded price levels).
3. Causality: at 20 cut days drawn from E (seed 86), the program run on rows up to the cut must give the same positions
   up to the cut as the program run on all of E (tolerance 1e-9).
4. Range: every position in [0, 1]; NaN becomes 0 (flat); a program that raises or runs over 60 s scores 0.

## Run
OpenEvolve 0.4.1, the `oe_mutate/` settings: local Bonsai-27B (llama-server on the desktop GPU, no OpenRouter, $0),
40 iterations, 2 islands, diff edits, seed 86. Run once. The single best program by E score at the end goes to the
test; no other program is scored on T or U, and none is picked by looking at them. If no program beats the seed on E
(best score <= 0), the test is not run and the result is FAIL.

**Trials charged: K = every program scored on returns** (seed included, at most 41), counted by the evaluator's log.
Registered trials 953 -> 953 + K, written by the run script. DSR count for rule 6: N = 1107 + K + the discovery
trials charged on the Pi up to the test day (`n_trials - registered_trials` in its state file), i.e. the PREREG85
formula with this run added; stricter as the discovery loop charges more.

## Pass rules (on T at US spot costs, all must hold)
Q42 is the comparison throughout; "the variant" is Q42 with the evolved positions.
1. Sharpe: the variant >= Q42 + 0.10.
2. Growth: the variant's geometric monthly return >= Q42's.
3. Drawdown: the variant's max drawdown no deeper than Q42's.
4. Blocks: the variant beats Q42's Sharpe in at least 4 of 5 purged blocks of T.
5. Bootstrap: `strategies64.bootstrap_share(variant, Q42, seed=86)` >= 0.95.
6. DSR: `lab.deflated_sharpe(variant, N)` >= 0.80 with N as above.
7. Not luck in timing: the variant's Sharpe gain over Q42 beats at least 95% of 39 circular shifts of the evolved
   positions (p <= 0.05).
8. Costs: at 50 and at 90 bps a round trip the variant's Sharpe >= Q42's.
9. Delay: the variant with positions one day late keeps Sharpe >= its own - 0.15.
10. Untraded coins: on both U pairs, trend legs only (no carry: C1 is BTC/ETH basis), the evolved rule beats the
    `dual_1x` rule on the same coins: median fold Sharpe gain > 0 and at least 3 of 5 folds positive (Gate 5's rule).

## Reported, not judged
E and T figures for the variant and Q42 (Sharpe, growth, drawdown, turnover, share of days invested), the score of
every scored program, the evolved code, its correlation with `dual_1x` on E and T, and how often each check stopped a
program.

## Known weak points
- The model (Bonsai-27B) was trained on text that covers 2023-25, a strong bull market. It can steer rules toward
  "stay invested" without seeing T. Rules 7 and 10 and the forward paper test are the guards; this leak cannot be removed.
- T was seen by the tests that chose Q42, so a pass shows the evolved rule is not worse at fitting those days than Q42.
  Only forward paper results are clean.
- E has about two market cycles. A rule fitted to them can fail on a third.

## Predictions
FAIL, about 1 in 6 chance of a pass. Q42 already passed ten-rule tests; 41 programs fitted to two cycles tend to learn
those cycles; T is mostly a bull market that rewards staying invested, which the 0.10 Sharpe margin and the drawdown
rule make hard to win cheaply.

## Decision
- **Pass:** the evolved rule gets one shadow paper ledger beside Q42's (record only). The Go engine and the live paper
  engine stay unchanged. A port to the engine needs at least 90 days on which either ledger holds a position, the
  evolved ledger ahead of Q42's over them, and the owner's explicit OK.
- **Fail:** closed. No rerun with another seed, window, fitness, iteration count, model, prompt or coin. The harness
  (`oe_engine/`) stays in the repo for the record.
- Either way: `run_round86.py` writes `results/round86.json`; this file gets the result once.

## Result (2026-12-11, run once): FAIL, 1 of 10 rules
Harness `oe_engine/` and `run_round86.py` committed (d6a38c2) before the run; `results/round86.json` is the record.
OpenEvolve ran 40 iterations on local Bonsai-27B: **K = 38 programs scored** (some iterations gave no usable edit),
3 stopped by check 4 (they raised), none by checks 1-3. Registered trials 953 -> **991**. DSR N = 1107 + 38 + 240
(Pi discovery trials on the test day) = 1385. Best on E: program 37, fold-median Sharpe gain +0.60. It is the seed
rule times a drawdown gate (flat once a 50/50 BTC/ETH index from the first row is 20% below its peak) times a
3-day cross-coin confirmation.

| On T (2023-01..2025-06) | Variant | Q42 (seed) |
|---|---|---|
| Sharpe | 0.57 | 1.38 |
| Geo monthly | 0.28% | 1.73% |
| Max drawdown | -7.7% | -14.5% |
| Days invested | 13% | 59% |

Rules: 1 Sharpe no, 2 growth no, 3 drawdown **yes**, 4 blocks no (2 of 5), 5 bootstrap no (0.10), 6 DSR no (0.008),
7 shifts no (beat 6 of 39), 8 costs no (50 bps rt: 0.30 vs 1.22; 90: 0.09 vs 1.07), 9 delay no (0.35 vs 0.57 - 0.15),
10 untraded no (LTC/LINK: the program raised, it assumes both coins have equal row counts; BCH/ETC passed, but see
below). On E as a whole the variant was also behind Q42 (Sharpe 1.71 vs 1.80; growth 2.0 vs 3.6 %/month).

**What went wrong, for the record (no rerun: closed).** The fitness, a median of per-fold Sharpe gains, rewards
sitting flat: a flat trend leg leaves only the carry leg and T-bill cash, a near-riskless stream whose fold Sharpe is
huge (T blocks +85 and +37; BCH/ETC folds up to +1989). Evolution found "stay out after the 2021 top"; ETH never
regained it in T, so the rule sat out the 2023-25 rally. Lesson for any later test: score fold gains on excess
return per unit of a common risk (or the Sharpe of the return difference), never a difference of per-fold Sharpes
when one book can go flat. The prediction (FAIL) held. Q42 and the engine are unchanged.
