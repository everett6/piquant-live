# PREREG73: how well does a causal bull/bear detector match hindsight bull/bear periods? (pre-registered)

Written and pushed 2026-12-01 before `run_round73.py` exists or reads any data. The owner asked to take over Antigravity's
unfinished bull/bear detector ("Yes, take over"). This measures detection only. No positions, leverage or returns of a
strategy are judged, so it is not a variant of PREREG62 (SMA200 bull flag to raise Q51's leverage, FAIL).

## Why there is no 97% target
Antigravity's plan aimed at 92-95%+ accuracy on synthetic prices made by the same kind of model as its detector. That number
says nothing about real markets and is not measured here. A detector can only say where the market is now; it is late at
turns by construction. The honest numbers are agreement with periods dated afterwards, and the delay at each turn.

## Hindsight labels (truth)
The +/-20% rule (Lunde and Timmermann, 20%/20%) on daily closes. A peak is confirmed when the close falls 20% below the highest
close since the last trough; a trough is confirmed when the close rises 20% above the lowest close since the last peak. The
first turn is whichever comes first from the start. Days after a peak up to and including the next trough are BEAR; days
after a trough up to and including the next peak are BULL. Days before the first turn and after the last one are not scored.

## Detectors (fixed, not tuned; each uses closes up to and including day t only)
- **D1, SMA cross:** BULL if SMA50 > SMA200, else BEAR. Defined from the 200th close.
- **D2, online 20% rule:** the same rule as the labels, but the state changes on the day a turn is confirmed, not on the day
  of the peak or trough. Undefined until its first confirmed turn.

## Data and window
BTC daily closes `~/piquant-collect/daily_csv/BTC-USD_1D.csv`, 2015-12-31 .. 2025-06-30, cut at `lab.DISCOVERY_END` on load
and asserted; nothing on or after 2025-07-01 is read. Scored days: from the first day the labels and both detectors are defined
to the last label turn. ETH (`ETH-USD_1D.csv`, from 2016-05-18) the same way, reported only.

**Trials charged: 2 (855 -> 857).**

## Measures
- Agreement: share of scored days where the detector equals the label.
- Lag at a turn: days from the label's peak or trough to the first day on or after it that the detector shows the new state.
  If it never does before the next turn, the turn is "missed" and its lag is the length of that period.

## Pass rules (BTC, each detector separately; both must hold)
1. Agreement at least 85%.
2. Median lag at most 30 days.

## Reported, not judged
Number of turns; mean, median and worst lag; missed turns; agreement in BULL and BEAR periods; false flips (detector state
changes that are undone within 30 days); mean and median next-20-day BTC return, and share positive, when each detector says
BULL and when it says BEAR (forward calibration, not a trading test); the 3-state version of D1 (BULL if also close > SMA50,
BEAR if also close < SMA50, else SIDEWAYS) with its coverage. All of it for ETH. D2 started from only the last 400 closes
(the trend state keeps 400): share of days it equals D2 run on the full history.

## Predictions (before running)
- D2: agreement near 80%. A 20% move takes weeks in a calm market, so the median lag is likely 15 to 40 days. 50/50 to pass.
- D1: agreement near 75 to 80% and median lag 40 to 80 days (SMA200 is slow). Likely FAIL on lag. About 1 in 4.

## Decision (what the dashboard and `piquant regime` show)
- One detector passes: show its state, with its measured agreement and median lag beside it.
- Both pass: show the one with the higher agreement.
- None passes: show no BULL/BEAR label, only the facts (close vs SMA50 and SMA200, drop from the high, rise from the low).
- D2 is shown only if the 400-close start matches the full history on at least 99% of days; otherwise it is treated as failed
  for display.
FAIL: no other thresholds, averages or windows under any number. `run_round73.py` writes `results/round73.json`.

## Result (2026-12-01): FAIL for both detectors (rule 1). Display: facts only.
Run once. BTC: 3188 scored days, 56 scored turns (60 label turns in 9.5 years, so a 20% swing about every 2 months).

| BTC | D1 SMA50/200 cross | D2 online 20% rule | Needed |
|---|---|---|---|
| Agreement | **58.5%** | **71.0%** | 85% |
| In bull / in bear periods | 67.6% / 43.4% | 78.4% / 58.7% | |
| Lag median (mean, worst) | 6 d (21, 129) | 13 d (17.5, 81) | 30 d |
| Missed turns | 22/56 | 0/56 | |
| False flips (undone within 30 d) | 0/15 | 25/56 | |
| Next 20 d BTC, mean: BULL / BEAR | +6.4% / +1.9% | +6.1% / +2.3% | |
| Share of next 20 d up: BULL / BEAR | 58% / 55% | 58% / 55% | |

- Lag passes for both; agreement fails for both. D1's low median lag is partly an artefact of the measure: it misses 22 short
  phases and so often already shows the "new" state at the turn (lag 0).
- D1 3-state: gives a label on 62% of days and agrees on 73% of those.
- D2 started from the last 400 closes matches the full history on 100% of days (moot, D2 failed).
- ETH (reported only): D1 53.5%, median lag 6 d, missed 30/71; D2 72.2%, median lag 9 d, false flips 37/71. When D2 says BEAR
  the next 20 days averaged -0.7% (median -2.6%, 43% up), against +11.9% after BULL.
- Predictions were too high (D2 about 80%, D1 75-80%). Crypto swings 20% so often that a detector must either wait (and
  miss short phases, D1) or follow every swing late (and flip back half the time, D2).
- **Data deviation:** ETH lacks 2016-05-21 and -22 (two days in its first week). The first run stopped at the gap assert
  before printing anything; the two days were then filled with the previous close. BTC has no gaps and is unchanged.
- **Decision applied:** `piquant regime` and `/api/market/regime` show no BULL/BEAR label, only close vs SMA50/SMA200 and the
  distance from the highest and lowest close of the kept history (400 days). Antigravity's placeholder detector (made-up
  probabilities, ignored `--json`, invalid JSON) is removed. Trials 857.
