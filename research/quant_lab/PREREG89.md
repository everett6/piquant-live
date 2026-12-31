# PREREG89: the nightly idea search goes wide, 12 coins instead of 2 (pre-registered)

Written and pushed 2026-12-30 before any code for it exists or runs. The owner asked for the nightly search to resume,
scaled up, on clean data.

## Why wide and not only more tries
From 2026-12-08 to 2026-12-29 the search charged about 447 trials on one BTC/ETH book and accepted 0. More tries on
the same book mostly raise the deflated-Sharpe bar. A small edge that is real should show on many coins; averaging
its gain over coin pairs cancels part of the noise, so the same edge scores higher without a looser rule.

## Coins (fixed now, from facts known at the start of the window)
Coinbase USD products with a daily candle on all 31 days of December 2019, delisted ones included, stablecoins out:
BTC ETH XRP LTC XTZ BCH LINK XLM EOS ZRX ALGO ETC DASH REP. XRP is out (Coinbase halted it 2021-01 to 2023-07: no
prices for 904 days). REP is out (13 coins cannot pair; it had the lowest volume). EOS was later delisted and stays.
Six pairs: the three already in the code, then the rest by December 2019 volume:
BTC/ETH, LTC/LINK, BCH/ETC, XTZ/XLM, EOS/ZRX, ALGO/DASH. The first coin takes a formula's `btc_*` price inputs, the
second its `eth_*` ones; market-wide inputs (funding, volatility index, macro, stablecoins) are the same for all.
Window 2020-01-01 to 2025-06-30, as before. The 2025-07+ holdout stays sealed; the committed candle files end 2025-06-30.

## Score
Each idea resizes the usual trend position of each pair. Its gain is measured as today: against the same book held at the
idea's average size in that fold. The six daily gains are averaged with equal weights. Costs on every coin: 2 bps fee
+ 5 bps slippage; stress is three times that.

## An idea enters the paper queue only if all hold
1. The free gates (valid, causal, not flat, not a copy). Copies are checked against **every** idea ever charged on this
   window, on the old BTC/ETH search too, so no failed idea is tried again on the new coins.
2. Purged 5-fold CV of the averaged gain: median fold Sharpe >= 0.50, at least 3 of 5 folds positive, and it beats
   39 time-shifted copies of itself (p <= 0.05). Same numbers as today.
3. Deflated Sharpe of the averaged daily gain >= 0.80, with the full running trial count.
4. The averaged gain stays above zero at stress costs.
5. At least 4 of the 6 pairs gain on their own.
6. Daily turnover within today's cap.
The old whole-book hurdles (monthly return, Calmar, drawdown) do not apply: they judge a finished book, not a gain.

## Budget
At most 48 charged trials a night (was 16), 150 minutes, stop at 5 distinct queued ideas. One trial counter for everything.
The search moves to the wide panel; the old BTC/ETH-only search stops. Evolution starts from ideas scored on the wide panel.

## After the queue
Forward paper only (`shadow_paper_eval.py`), same health rules, on new days, averaged over the pairs still trading. A pair
whose coin has no recent price is left out (from its last price day on; the days it did trade stay in the record). Nothing reaches the engine without the owner's explicit OK.

## Known weak points
- Coins move together, so six pairs are worth fewer than six independent tests.
- Alt slippage of 5 bps is an assumption; thin coins can cost more. The stress check covers up to 21 bps.
- BTC/ETH, LTC/LINK and BCH/ETC were seen by earlier searches; the other three pairs were not seen by this one.
- About 1,440 trials a month raise the bar slowly but for good.

## Prediction
Most nights will accept nothing. An idea needs an averaged-gain Sharpe of roughly 1.7 to pass rule 3.
