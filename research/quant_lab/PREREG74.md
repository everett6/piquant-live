# PREREG74: track record of the 20% rule label at fixed horizons (pre-registered, reported only)

Written and pushed 2026-12-01 before `run_round74.py` exists. PREREG73 stays **FAIL**: the online 20% rule (D2) matched
hindsight bull/bear periods on 71.0% of BTC days, under the 85% bar. On 2026-12-01 the owner asked to show a bull/bear
label at 70% or better, with each probability stating its time frame. D2 already measures 71.0% (ETH 72.2%), so no new or
tuned detector is searched for; that would be a variant of a failed test. This is an owner display decision, not a pass.
`piquant regime` and `/api/market/regime` will show D2's state with its PREREG73 numbers and the frequencies below.

## What is measured (no pass rule)
- D2 exactly as in PREREG73 (`run_round73.twenty_pct`), on BTC and ETH daily closes up to 2025-06-30, same loader and cut.
  Days from D2's first confirmed turn to the last day with a close h days later.
- For each state (BULL, BEAR) and each horizon h in **1, 7, 30, 90 days**, all four always shown:
  - **up:** share of days the close h days later is higher than today's close;
  - **same:** share of days D2 still shows the same state h days later;
  - **days:** number of days counted.
- Warm-up: the trend state now keeps 306 to 319 closes (cap 400). Share of days where D2 run on only the last 300 closes
  equals D2 on the full history. If it is below 99%, the label is shown only once a coin has 400 closes.

Overlapping windows: the 90-day numbers come from heavily overlapping periods, so the day counts overstate the number of
independent observations. The display says "in the past", not "chance".

**Trials charged: 0** (nothing is selected or judged; all horizons are fixed here and all are shown).
`run_round74.py` writes `results/round74.json` and the same numbers to `internal/trend/regime_record.json` for the display.

## Result (2026-12-01, run once; reported only)
Warm-up: D2 from the last 300 closes equals the full-history D2 on 100% of days for BTC and ETH, so the label shows from
300 closes (SOL has no measured record and waits for 400).

| After a past... | 1 day | 7 days | 30 days | 90 days |
|---|---|---|---|---|
| BTC BULL day: price higher / still BULL | 53% / 99% | 56% / 91% | 59% / 75% | 68% / 66% |
| BTC BEAR day: price higher / still BEAR | 52% / 98% | 54% / 83% | 57% / 52% | 52% / 36% |
| ETH BULL day: price higher / still BULL | 51% / 98% | 55% / 88% | 58% / 69% | 61% / 63% |
| ETH BEAR day: price higher / still BEAR | 50% / 97% | 49% / 79% | 44% / 48% | 50% / 38% |

Days counted: BTC about 2,200 BULL and 1,200 BEAR, ETH about 2,050 and 1,230 per horizon. The label says little about the
next price move: after BTC BEAR days the price was still higher 30 days later 57% of the time. It mainly says where the
market has been. The Go port (`trend.TwentyPct`) matched `run_round73.twenty_pct` on 6,000 random-walk cases (state and
confirmation day); `regime_record.json` is written by the script.
