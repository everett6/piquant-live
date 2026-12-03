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
