# PREREG80: investor attention from Wikipedia page views, BTC and ETH (pre-registered)

Written and pushed 2026-12-03 before any data for it is downloaded and before any code for it exists or runs. Sleeve,
book and the ten pass rules are those of `PREREG69.md` (`run_round69.judge_sleeve`), seed 80, with PREREG79's two changes
(rules 7 and 10 at 95%; rule 8 with N = 1102, PREREG79's 1101 plus this trial).

## Hypothesis
When attention to a coin rises above its recent level, the coin earns more over the next week. Liu and Tsyvinski (Review of
Financial Studies 2021; NBER w24877) find that a one standard deviation rise in Google searches for "Bitcoin" (this week
against the previous four) predicts a 2.5% higher return the next week, 2011-2018. Google Trends has no stable free
download, so English Wikipedia page views of the coin's article stand in for searches (used as an attention measure since
Kristoufek 2013).

## How it differs from closed tests
No test here has used attention. PREREG4 read the text of news headlines (sentiment, scrapped); attention counts readers,
not what they read. The past return is not an input, but attention rises after big moves, so the correlation with Q42's
trend position is reported.

## Data
Daily page views, agent `user`, all access, of the English Wikipedia articles "Bitcoin" and "Ethereum", from the Wikimedia
REST API (free, no key; starts 2015-07-01), requested only up to 2025-06-30 and saved under `~/piquant-data/attention/`.
BTC and ETH Coinbase daily closes, C1, DTB3 and Q42 as in PREREG69. Cut at `lab.DISCOVERY_END`, asserted. Scored on the
judge's window, 2020-01-01..2025-06-30. More than 5 missing days for a coin in the scored window stops the run; a missing
day counts as missing in the sums below (the sum uses the days present, scaled to 7).

## Rule (one candidate)
Per coin, with `V(d)` the views of UTC day d. Views are published after the day ends, so the signal at close t uses days up
to t-1 only:
- `W(t)` = views of days t-7..t-1 (one week); `B(t)` = mean of the four weeks before it, days t-35..t-8, as weekly sums.
- `A(t) = log W(t) - log B(t)`.
- `z(t) = (A(t) - mean) / std` over the previous 365 days, t not included, at least 180 values (population std); before
  that, or if the std is 0, z = 0.
- `target = clip(z, -2, 2) / 2`; the held value moves to the target only when they differ by more than 0.25
  (`strategies69.held`). Weight of each coin: `0.5 held` (long or short), decided at close t, held over t+1.

Integrity: `run_round66.integrity` or the run stops. **Trials charged: 1 (947 -> 948).**

## Reported, not judged
The judge's list. Per coin: rank correlation of z with the next 1, 5 and 20-day return; correlation of z with the past
7-day return and with Q42's trend position; share of days long, short and flat; missing days.

## Predictions
FAIL, about 1 in 15. Attention mostly follows price, the published sample is from crypto's early retail years, and a
long/short sleeve on two coins must clear a book bar built for strong signals.

## Decision
A pass earns one shadow paper ledger. Fail: no other article, language, window, lag, sign, band, Google Trends version or
"negative attention" variant. `run_round80.py` writes `results/round80.json`.
