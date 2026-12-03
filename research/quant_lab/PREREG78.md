# PREREG78: the owner's plan with "add money only if up" (pre-registered, reported only)

Written and pushed 2026-12-02 before the code change exists or runs. Owner request (2026-12-02), after PREREG77 showed that the plan's
dip check let all $1,000 into Q51's slow 2022 loss: "use the stricter rule, only add money if up".

## What changes
PREREG77 unchanged except the top-up rule (`run_round76.plan_year`, new flag `need_profit`, default off so PREREG76/77 are unchanged):
- **Old (PREREG76/77):** top up after a quarter that never fell more than 10% below its start value.
- **New:** top up only when, at the end of the quarter, the account is worth more than all the money put in so far (deposits before
  their fee). Nothing else is checked. Same levels ($100, then $500, then $1,000), four quarters, deposits pay the level's cost.

Same candidates (Q51 and BH), same live Go replay, window 2021-09-01 .. 2025-06-30, costs BNUS (4 bps) and BNUS_STRESS (10 bps),
rolling quarter starts plus 2,000 bootstrapped years (20-day blocks, seed 77, so the same simulated years as PREREG77). Data cut before
2025-07-01. Reported side by side with PREREG77's numbers. **Trials charged: 0** (945 stays): nothing is selected or judged; the rule is
the owner's choice, not a search.

## Predictions (before running)
Q51: fewer years reach $1,000 (about 60-70%); the 2022-01 year keeps most money out and loses about $15-$30 instead of $116; the
median gain falls a little (less money in during good years too); the worst bootstrapped year improves from -$388 to about -$200.
BH: reaches $1,000 less often than its 25%; losses in its bad years shrink.

## Decision
Reported only; nothing changes on the Pi. `run_round78.py` writes `results/round78.json`.

## Result (2026-12-02, run once, `results/round78.json`; reported, 0 trials)
Synthetic tests passed first (`test_round77.py::test_need_profit_tops_up_only_when_up` and the PREREG76/77 tests). Same simulated
years as PREREG77. BNUS cost (BNUS_STRESS moves every number by at most $4).

| Q51 | rule | reach $1,000 | median put in | median gain | 5th pct gain | worst year | losing years | year from 2022-01 |
|---|---|---|---|---|---|---|---|---|
| rolling (12) | old: no 10% dip | 100% | $1,000 | +$29 | -$102 | -$116 | 33% | $1,000 in, -$116 |
| rolling (12) | new: only if up | 25% | $500 | -$5 | -$80 | -$90 (2021-10) | 58% | $500 in, -$71 |
| bootstrap (2,000) | old | 96% | $1,000 | +$68 | -$155 | -$388 | 32% | |
| bootstrap (2,000) | new | 53% | $1,000 | +$15 | -$90 | -$235 | 42% | |

| BH | rule | reach $1,000 | median gain | 5th pct gain | worst year | losing years |
|---|---|---|---|---|---|---|
| rolling | old / new | 25% / 58% | +$193 / +$159 | -$198 / -$165 | -$288 / -$288 | 25% / 42% |
| bootstrap | old / new | 39% / 53% | +$36 / +$12 | -$225 / -$258 | -$576 / -$839 | 41% / 46% |

Against the predictions: the worst bootstrapped Q51 year improved about as predicted (-$388 to -$235), but fewer years reached $1,000
than predicted (25% rolling, 53% bootstrapped, not 60-70%), the 2022-01 year still lost $71 (Q1 2022 ended up, so $400 went in before
the loss), the median gain fell much more than "a little" (+$68 to +$15 bootstrapped; +$29 to -$5 rolling), and BH reached $1,000 more
often, not less (its quarters often end up after a dip of more than 10%).

**Reading:** for Q51 the stricter rule makes bad years smaller (5th percentile -$155 to -$90) and good years smaller too, and more years
end below the money put in (32% to 42%): adding money after an up quarter does not predict the next quarter. Neither rule turns the
plan into a reliable gain; the result still rests on Q51's edge. Nothing changes on the Pi.
