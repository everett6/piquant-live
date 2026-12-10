# PREREG85: the Fed's expected path, read from the 2-year Treasury yield, BTC and ETH (pre-registered)

Written and pushed 2026-12-09 before any data for it is downloaded and before any code for it exists or runs. Sleeve, book
and the ten pass rules are those of `PREREG69.md` (`run_round69.judge_sleeve`) with PREREG79's two changes (rules 7 and
10 at 95%), seed 85, the judge's own window (2020-01-01 to 2025-06-30), and rule 8 with N = 1330: the house formula
1008 + 953 - 854 = 1107, plus the 223 trials the discovery engine has charged on these same days since 2026-11-19 (it
tests overlays on the same window, so they count; stricter than before).

## Why
The owner asked how a Fed rate cut affects BTC. A cut that markets expect is priced before the meeting; what moves
prices is a change in the expected path of policy. The 2-year Treasury yield is the standard free market read of that
path: Hanson and Stein (Journal of Financial Economics 2015) use its change on FOMC days as the measure of monetary news.

## Hypothesis
When the 2-year yield has fallen over the past month (markets pricing more or earlier cuts), BTC and ETH do better over
the next days; when it has risen (fewer cuts, or hikes, priced), they do worse. Lower expected rates lower the discount
rate and the cost of holding an asset that pays no interest.

## How it differs from closed tests
No test here has used interest rates or the Fed as a signal. PREREG24 traded trend on a long-Treasury ETF (TLT) as a
market of its own; this uses the 2-year yield only as information about BTC and ETH. FOMC-day trading was left out in
`docs/FAILURE_DIAGNOSIS_2026-11.md` (about 44 events, too few); this signal moves every day. Past returns of BTC or ETH
are not an input; the correlation with Q42's trend position is reported.

## Data
FRED (free, no key), `https://fred.stlouisfed.org/graph/fredgraph.csv?id=<ID>&cosd=2015-01-01&coed=2025-06-30` for
`DGS2` (2-year Treasury constant maturity, percent, business days) and `DFEDTARU` (federal funds target range, upper
limit, percent, daily from 2008-12-16). Requested only up to 2025-06-30 and saved under `~/piquant-data/macro/`. A "."
row (market holiday) is missing. BTC and ETH Coinbase daily closes, C1, DTB3 and Q42 as in PREREG69. Cut at
`lab.DISCOVERY_END`, asserted. A gap of more than 7 calendar days between DGS2 values in the scored window stops the run.

## Rule (one candidate)
The same weight for both coins:
- `Y(d)`: DGS2 on calendar day d, carrying the last business-day value forward (never back-filled).
- `a(t) = Y(t-22) - Y(t-1)`: how far the 2-year yield fell over about a month, in percentage points, ending the day
  before t (FRED posts a day's value on the next business day, so day t's value is not used at close t).
- `z(t) = strategies80.zscore(a)`: vs the previous 365 values, t not included, at least 180; 0 before that or if the std is 0.
- Weight `0.5 * held(z)` (`strategies69.held`: target `clip(z, -2, 2) / 2`, moved only when it drifts more than 0.25),
  long or short, decided at close t, held over t+1.

Integrity: `run_round66.integrity` or the run stops. **Trials charged: 1 (952 -> 953).**

## Reported, not judged (the owner's question)
- Every Fed rate change from 2016-01-01 to 2025-06-30, read from DFEDTARU: the announcement day is the day before the
  new target takes effect. For cuts and for hikes: count, and the mean and median BTC log return on the announcement UTC
  day (it contains the 2 pm ET decision), over days +1..+5 and over days +1..+20, next to the same means over all days;
  each event listed with its size and returns. About 8 cuts and 19 hikes: far too few to judge, so this is a description.
- The judge's list. Per coin: rank correlation of z with the next 1, 5 and 20-day return; correlation of z with the past
  21-day return and with Q42's trend position; share of days long, short and flat.

## Predictions
FAIL, about 1 in 8. Three rate cycles in five and a half years are few independent episodes; the yield and BTC react to
the same risk news, so the signal may mostly lag what BTC already did; and the book bar is high (DSR at N = 1330).

## Decision
A pass earns one shadow paper ledger (FRED posts daily; the one-day lag allows it). Fail: closed, with no other
maturity (3-month, 10-year), window, lag, sign, band or coin. Either way two inputs join the discovery engine:
`ust2y_chg_21d = Y(t-1) - Y(t-22)` (signed as the yield moves) and `fed_rate_chg_91d = U(t) - U(t-91)`, with U the
DFEDTARU target in effect on day t (it takes effect the day after the decision). The engine's ideas are charged as its
own trials and must pass its own gates; this test's result decides nothing for them. `run_round85.py` writes
`results/round85.json`.
