# PREREG79: turn-of-the-month long sleeve, BTC and ETH (pre-registered)

Written and pushed 2026-12-03 before any code for it exists or runs. Sleeve, book and the ten pass rules are those of
`PREREG69.md` (`run_round69.judge_sleeve`), seed 79, with the two changes listed below.

## Hypothesis
Returns are higher from the last day of a month through the third day of the next. In US stocks this turn-of-the-month
effect held 1926-2005 and in 30 of 35 countries (McConnell and Xu 2008; Lakonishok and Smidt 1988); the usual reason is
money that arrives on a monthly schedule (pay, pension and fund flows). For crypto, Vasileiou (2023, Int. J. Banking,
Accounting and Finance 13(3)) finds the best four-day windows for Bitcoin and Ethereum span the turn of the month; a 2024
multi-coin study finds no such effect for Bitcoin. Crypto buying also follows monthly schedules (pay, recurring buys, and
since 2024 spot ETF inflows).

## How it differs from closed tests
No closed test uses the calendar month. PREREG10 tested hours of the day, PREREG47 used the weekday as one ML input, and
PREREG50 changed how often the trend is decided. This sleeve is long on four fixed days a month and reads no price, so it
is not the Q42 trend bet at a new size.

## Data
BTC and ETH Coinbase daily closes from 1-minute candles, C1, DTB3 and Q42, all as in PREREG69. Cut at
`lab.DISCOVERY_END`, asserted. Scored on the judge's window, 2020-01-01..2025-06-30.

## Rule (one candidate)
Window days: the last calendar day of each month and days 1, 2 and 3 of the next (UTC; the return of day d is close d over
close d-1). Weight of each coin: 0.5 when day t+1 is a window day, otherwise 0, decided at close t and held over t+1 (the
judge's convention). No other input, no sizing, no band.

## Changes from PREREG69's judge
- Rules 7 and 10 need 95% (0.05, one test) instead of 98.3% (0.05 split over three tests).
- Rule 8 uses N = 1101: the Pi's discovery count on 2026-12-03 (1008, which includes 854 registered trials) plus the 93
  registered trials it has not added yet (947 - 854).

Integrity: `run_round66.integrity` or the run stops. **Trials charged: 1 (946 -> 947).**

## Reported, not judged
The judge's list (each year, 2022, worst day, correlation with Q42, turnover, gross). Per coin: mean daily return on window
days and on other days, with the Welch t-statistic, over the scored window and over all Coinbase history before 2025-07-01
(BTC from 2015, ETH from 2016). A description only; nothing is chosen from it.

## Predictions
FAIL, about 1 in 20. Rule 8 needs a book Sharpe near 1.75 against LINE's 1.65. A sleeve that is in the market about 13% of
days adds that much only if its own Sharpe is about 1.5 or more, and the published crypto evidence is mixed.

## Decision
A pass earns one shadow paper ledger. Fail: no other window length or start day, no weekday, holiday or pay-day variant, no
other coins. `run_round79.py` writes `results/round79.json`.
