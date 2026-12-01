# Why PREREG65-67 and their relatives failed, and what follows (2026-11-30)

Numbers are from the recorded results files. "Likely" marks an explanation that was not tested.

| Cause | Evidence | What the next test must do |
|---|---|---|
| Same bet, new size | 66 and 67 only resize Q42. Candidate 66 had Sharpe 1.628, a constant 83% had 1.660 | Bring its own return stream, or cut a certain cost |
| Same input | 10 of 67's 12 signals are functions of the coin's own price | Use an input that is not the daily price |
| Cost was ignored | BASE4 Sharpe is 1.60 at 3 bps, 1.37 at 50 and 1.17 at 90 (rounds 66/67). No overlay added as much as 0.2 | Attack cost directly |
| Forecasting the sign | 67 rank correlation -0.03 / -0.05; 47 AUC 0.523 | Do not fit a forecast of direction |
| Too many moves | 65 paid about 1.2 points a year for a gross gain of about 0.3 | Bands; state turnover |
| The bar | DSR 0.80 at N near 1000 needs Sharpe 1.75. Q42 has 1.615. A sleeve with correlation 0 needs about 0.68 of its own Sharpe at the best weight | Judge sleeves by what they add to the book |

The window has been seen many times. A pass here earns a shadow ledger and nothing else.

## Sources read
- Lee and Wang, "Variance Decomposition and Cryptocurrency Return Prediction" (JFQA; January 2024 draft, abstract and introduction
  read): positive-jump variance predicts lower returns next week across 100 coins, and more so in small, illiquid coins.
- Zhang and Zhao, "Good Volatility, Bad Volatility..." (SSRN 3910202): search excerpt only; signed jumps predict the cross-section.
- de Lataillade, Deremble, Potters, Bouchaud, arXiv 1203.5957, and de Lataillade and Chaouki, arXiv 2003.04646: with
  linear costs, do not trade inside a band; outside it, trade to the nearest edge. The cube-root constant used in 68 is the known small-cost
  form for a position target; it was not checked line by line in these two papers.
- Garleanu and Pedersen (2013), abstract: trade partly toward an aim.
- Coinbase-Binance gap: only news and vendor pages were found, **no paper that tests whether it predicts returns**. PREREG69 is our own idea.
- Left out: CPI/FOMC days (about 44 events, too few), option skew (no data here), alt carry (needs a new download), on-chain and
  ETF flows (no data here), session effects (PREREG10 closed; published gains 0.1-7 bps a day after 2 bps of cost).

## After PREREG68-70 (2026-11-30): all three failed
| Test | Cause | Lesson |
|---|---|---|
| 68 cost band | Trading to the edge leaves the book smaller than its target for the whole trend, and exits cannot wait | The certain gain is a lower **fee**, not fewer trades |
| 69 Coinbase premium | The gap is white noise (autocorrelation 0.02) | Check that an input lasts longer than the holding period before building on it |
| 70 jump asymmetry | The published sign is not in BTC/ETH | A small-coin effect needs small coins |

**Two things worth doing next, neither a new forecast:**
1. **Fee per trade.** Q42 turns over 30.2 position units a year. In the recorded runs 3 bps gives 2.74% a month, 50 gives 2.30, 90 gives 1.97, so 10 bps less is worth about 0.09% a month (about 1% a year), certain and without a test.
   How a rebalance could be filled with resting orders (what share fills in 24 hours, and what it costs when it does not) is not tested for a daily rebalance;
   minute-scale resting orders failed on adverse selection of about 1 bp (PREREG21), which is small next to 50-90.
2. **Carry is 40% of Q42.** One paper has the carry trade negative in 2025, one page (not verified) has median funding down from 13.4% (2024) to 0.6% (2026). The discovery window ends 2025-06 and the holdout must not be read, so this can only be watched on the forward paper ledger.
