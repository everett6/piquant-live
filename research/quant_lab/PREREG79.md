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

## Result (2026-12-03, one run, `results/round79.json`)
**FAIL on 8 of 10 rules** (only 5, double cost, and 9, one day late, hold). Integrity passed. The 5 synthetic tests in
`test_strategies79.py` passed first.
- Sleeve excess Sharpe +0.49 (rule 1 needs 0.50), +11.7% a year; +0.60 before costs; +0.06 at stress costs.
- Placebo: the real window beat only 73% of the randomly shifted ones (their mean 0.29, best 1.53); 95% was needed.
- Book Sharpe 1.606 against LINE 1.646 and Q42 1.615; max drawdown -18.2% against -15.5%; bootstrap 33%; DSR 0.69.
- Block means (bps a day): +10.6, +19.1, -4.6, -0.9, -8.3, so 2 of 5 above 0. By year: 2021 +155.5%, 2024 -34.8%,
  2022 -7.5%, the other years -1.3 to +3.4%. Correlation with Q42 0.28; turnover 24 a year.

**What went wrong.** BTC has no turn-of-the-month effect in 2020-2025: window days averaged +9.7 bps against +20.6 bps on
other days (t -0.54). ETH: +50.9 against +20.6 (t +1.05). Over all history before 2025-07 (it starts 2016-01-01 for BTC and
2016-05-19 for ETH, not 2015 as written above) both look better on window days (BTC +43.7 against +19.4 bps, t +1.47; ETH
+55.9 against +24.4, t +1.30). By subtraction, BTC in 2016-2019 alone was about +90 against +18 bps: the effect sat in the
older years and has faded. One year (2021) makes most of the sleeve's gain.
The one-day-late check earned more (Sharpe +0.65) than the rule; that is seen after the result and must not be run.
Audit note: about 1 in 10 of the placebo's shifts land within a day of a whole number of months, so for a calendar rule
rule 10 was stricter than 95%. The real window beat only 73%, and seven other rules failed, so it did not decide the result.
Audit note (agy, 2026-12-03): the "scored" description cut the closes at 2020-01-01 before taking returns, so it starts
2020-01-02 and misses one window day (263, not 264). Description only; the judged sleeve is not affected, and it is not re-run.
Closed: no other window length or start day, no weekday, holiday or pay-day variant, no other coins.
