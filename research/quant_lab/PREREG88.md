# PREREG88: a bull/bear score (trend, momentum, news) that levers up, pulls back, and decides 4 times a day (pre-registered)

Written and pushed 2026-12-12 before any code for it exists or runs. Judged on forward paper days only.

## Why this exists (owner override)
The owner's goal of 2026-12-12, verbatim: "when the bull bear predictor believes in sharp rise based on the news and
other factors it should be able to leverage, and if it predicts decline it should be able to pull back. and it hould
have the abilioty to trade mutiple times during the day not just one set".

This is a member of closed families: PREREG62 (a bull detector that raises leverage, FAIL, "no other ... detectors of
this family") and PREREG83 (a news risk gate, FAIL); PREREG4 found headline mood unrelated to BTC returns 1-24 hours
later. The owner's goal asks for it directly, so it is run once, as a separate paper ledger only. The owner's
2026-12-10 rule (news changes engine trading only on massive sell-offs) is unchanged: the paper engine and its news
guard are not touched. No backtest is run, so no data is read; the 2025-07+ holdout stays sealed.

## Rule (fixed)
Ledger `PX88_btc_eth_bullbear_4clock`, stepped with E4 on every completed 6-hour Coinbase bar (closes at 00, 06, 12
and 18 UTC), half BTC and half ETH. At each close t, for each coin:
- **T (trend)** = 2f - 1, where f is the share of the four clocks whose latest daily close is above the mean of its
  last 50 daily closes (exactly E4's clock test).
- **M (momentum)** = clip(r / 0.10, -1, 1), r = close(t) / close(t - 7 days) - 1 on the 6-hour bars; 0 if that bar
  is missing.
- **N (news)**, the same for both coins: tanh(sum of SentimentScore / 3) over headlines in the engine's news cache
  (`~/piquant-data/macro/news_cache.json`, scored by `internal/macro` Analyze) with a time in (t - 6 h, t]. No
  headlines: N = 0. Any of them flagged MassiveSellOff: N = -1.
- **Score** S = (T + M + N) / 3.
- **Position:** S >= 0.5 ("sharp rise") -> 2x; 0 < S < 0.5 -> 1x; S <= 0 ("decline") -> 0. A MassiveSellOff headline
  in the window -> 0 whatever S is.
- **Costs**, as E4: 6 + 1 bps per unit of turnover (US futures), 0.1 bp per hour per unit of position.
- N is written on each step so the news input can be checked afterwards.

## Judged on forward paper only
Comparison: `E4_btc_eth_4clock_2x` (same clocks, costs and coins; 2x when above SMA50, else 0), recorded in the same
file over the same bars. The first step is the first bar after deploy; E4 is compared from that bar on. An **active
day** is a UTC day on which either ledger held a position at any step.

**Pass, at the 90th active day (both must hold):**
1. PX88's compounded return from its first step is >= E4's over the same bars.
2. PX88's max drawdown over those bars is no deeper than E4's.

If 365 calendar days pass with fewer than 90 active days: no verdict, closed. Reported, not judged: steps at 0x/1x/2x,
position changes per day, mean and range of N, and returns on steps where N != 0.

**Trials charged: 1.** Registered 1027 -> 1028.

## Decision
- **Pass:** the owner may choose to use the score elsewhere; nothing else changes without the owner's explicit OK.
- **Fail or no verdict:** news- or predictor-driven leverage is closed for good; no variant is proposed.

## Known weak points
- 90 active days are far too few to prove an edge; a pass only shows it did not do worse on new days.
- The keyword sentiment is crude, most 6-hour windows score near 0, so M and T drive most decisions.
- Paper returns use bar closes at the cost model, not fills; 2x on US futures assumes nano BTC/ETH contracts.
- News timestamps are the feeds' publish times; a late-ingested headline can count for a bar already decided only if
  the ledger was catching up after downtime.

## Prediction
FAIL, about 2 in 3: levering on momentum raised risk more than return in PREREG62, and news showed no signal in
PREREG4 and 83. More turnover than E4 (it changes size on momentum and news, not only on the SMA50 cross).

## Note (2026-12-29, bug fix in the shared news guard; no rule here changed)
The MassiveSellOff flag this ledger reads was wrong: it fired on recaps and follow-ups. On the 4,645 archived headlines
it fired 36 times, never on a new event. In this ledger it set N = -1 on 4 of the first 68 steps (2026-12-15 06:00 and
12:00, 2026-12-17 12:00, 2026-12-25 18:00 UTC). The first three were already at 0 before and after; the fourth went from
0.5x to 0. The guard was fixed on headline text only; no return was looked at to choose the wording. Recorded steps
are not recomputed. From the deploy on, N uses the fixed flag, so the verdict must mention both periods.
