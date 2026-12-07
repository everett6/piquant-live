# PREREG83: a daily news risk gate from the LFM3 model (pre-registered)

Written and pushed 2026-12-06 before any code for it exists or runs, and before any headline in the sample is scored.
Owner asked for it the same day after the Nov-Dec 2026 sell-off ("run it now i have time"), overriding the pause until
PREREG17/18 for this test only. Queued in `research/NEXT_TESTS.md` (df7ed54). Discovery window only: holdout A
(2025-07 on) stays sealed, and the Nov-Dec 2026 sell-off plays no part. Testing runs on this PC's GPU (CUDA); the owner
deploys on a Raspberry Pi 5, so a pass is ported to CPU only after it passes here (see Decision).

Before this was written: the model was loaded once on CPU and asked about 2 train-split headlines (before 2024-07,
outside the sample) to check that it loads under transformers 5.18 and returns JSON. Nothing else was scored.

## Hypothesis
If the news on a day is unusually bearish and forceful, the next day is more likely to be a big BTC drop, so holding
cash on the day after such news days lowers drawdown without giving up return.

## How it differs from closed tests
PREREG4 L1 (scrapped) judged single headlines against BTC returns 1, 4 and 24 hours later (|rho| <= 0.03). Here whole
days are scored, the target is the tail (the worst 5% of next days), and the gate is judged on drawdown and Sharpe in
two books. The model and its outputs are the same, so the prior is low. Non-price gates on the daily core failed before
(PREREG31 funding, 32 stablecoin supply, 80 Wikipedia attention).

## Sample (fixed)
- `~/piquant-collect/train/labels.parquet`, split `val`, sources `cryptonewsimpact` and `coindesk`, headline time
  `ts` in [2024-07-01, 2025-07-01) UTC, de-duplicated on `title_key`.
- Excluded: every headline the teacher labelled (ids in `~/piquant-collect/teacher/*.jsonl.gz`, as in PREREG4 L1), and
  PREREG4 L1's 4,000 (rebuilt with `eval_l1.sample_rows`, seed 11).
- No headline-level return column is read. About 64,800 headlines; 2024 has about 350 a day, 2025 about 25 a day.
- Every headline is scored; there is no per-day cap.

## Model (fixed)
`~/models/piquant-news-lfm3-v1/merged`, bf16, on CUDA, with `train_lfm3.predict` (the PREREG4 code path: training
chat template, greedy decoding, at most 96 new tokens), batch 64. Python: the `Gemma 4 12B Distill` venv (transformers
5.18, the version the model was saved with). A headline is valid when its JSON parses with numeric `direction` and
`magnitude`; they are clipped to [-1, 1] and [0, 1].

## Rule (one candidate, nothing searched)
- Day t is the UTC date of `ts`; all its headlines are out before the daily bar's close (00:00 UTC next day).
- Day score `B_t` = mean over day t's valid headlines of `max(0, -direction) * magnitude`. Fewer than 5 valid
  headlines: `B_t` is undefined.
- Gate `g_t = 1` when `B_t` is defined and strictly above the 90th percentile of `B` over the previous 60 defined days,
  with at least 30 such days; otherwise `g_t = 0`.
- `g_t = 1` sets the position decided at close t to 0 (cash, earning 0%). It is held through day t+1.

## Books (daily Coinbase BTC/ETH from `AD._load_daily_candles`, cut at `lab.DISCOVERY_END` and asserted)
- BH: BTC long 1.0 every day. BH_G: BH with the gate.
- Q42: `run_round66.q42_daily` with `AD._load_real_market_context()` (`integrity` must pass first). Q42_G: both coins'
  trend inputs times `1 - g_t`; the carry sleeve is unchanged.
- Costs: US spot at 50 and 90 bps one way (`run_round68.LEVELS`). BH pays the same rate on each change of position.
- Judged on days 2024-07-01 to 2025-06-30 (the return of each day in that range).

## Pass rules (all must hold)
1. **Warning:** take the days with `B_t` defined, and call the next day an event when its BTC return is in the worst 5%
   of those next-day returns. The AUC of `B_t` for events must be at least the larger of the AUCs of `|r_t|` and of
   20-day volatility, plus 0.05. It must also beat at least 95% of 1,000 AUCs with `B` shuffled across days (seed 83).
2. **BH:** at 50 and at 90, BH_G Sharpe at least BH's, and BH_G max drawdown at least 3 points shallower.
3. **Q42:** at 50 and at 90, Q42_G Sharpe at least Q42's, and max drawdown no deeper.
4. **Placebo:** at 90, BH_G and Q42_G each have a Sharpe above at least 95% of 200 books whose gate series is shifted
   in a circle by 200 evenly spaced lags from 20 to n - 20 judged days. Same gated days, wrong dates.

Sharpe is the daily mean over the daily standard deviation times sqrt(365), as in PREREG82.

**Trials charged: 1 (950 -> 951).** One year of data is too short for a meaningful DSR, so none is reported.

## Reported, not judged
Valid-JSON share; headlines and valid headlines per day (quantiles); days with `B` defined; share of gated days;
quantiles of `B`; every cost row for all four books; turnover; returns by month; each gated day with the next day's
BTC return; the gate one day later; the three AUCs and the shuffled AUC quantiles.

## Predictions
FAIL, about 1 in 10. PREREG4 L1 found no headline-level link, sentiment ranked weakest of 141 BTC predictors (Sanhueza
2026), and only about 18 event days exist, so only a large effect can pass rule 1.

## Decision
- **Pass:** port to the Pi 5 CPU. Run the 4-bit GGUF (`piquant-news-lfm3-v1-Q4_K_M.gguf`) with llama.cpp there, check
  that its day scores rank-correlate at least 0.9 with these GPU scores on the same days, and time one day of headlines.
  Then one paper entry beside Q42 (paper only).
- **Fail:** no other threshold, percentile, window, score formula, valid-headline minimum, lag, model size or other LLM
  on this headline set. Headline-sentiment gates are closed.
- `research/news_distill/score_prereg83.py` writes `~/piquant-collect/train/prereg83_scores.parquet` once;
  `run_round83.py` writes `results/round83.json` once.

## Result (2026-12-06, one run, `results/round83.json`)
**FAIL on 3 of 4 rules** (2, 3, 4; passed 1). Integrity passed. The 5 synthetic tests in `test_strategies83.py` and the
2 in `news_distill/test_score_prereg83.py` passed first. Scoring ran once on the RTX 5070 (bf16, batch 64): 61,343
headlines in 25.5 minutes, valid JSON 99.98%.

**The sample was smaller than written above.** Val headlines from these two sources stop at 2025-01-31, so `B` is
defined on only 216 days (2024-07-01 to 2025-01-31), not about 365; from February 2025 the gate stays off. That gave 11
event days, not about 18. The rules were not changed for it.

| one-way cost | BH Sharpe / DD / total | BH_G | Q42 | Q42_G |
|---|---|---|---|---|
| 50 bps | 1.328 / -28.2 / +71.0% | 1.182 / -32.2 / +57.7% | 0.744 / -9.2 / +9.9% | 0.153 / -8.1 / +1.1% |
| 90 bps | 1.328 / -28.2 / +71.0% | 1.013 / -34.9 / +45.4% | 0.428 / -9.0 / +4.8% | -0.183 / -8.0 / -2.2% |

- Rule 1 passed: AUC of `B` 0.696 vs `|r_t|` 0.604 and 20-day volatility 0.437 (needed 0.654); above 99.3% of shuffled
  AUCs (95th percentile 0.639). With 11 events this is weak evidence.
- The gate fired on 15 days (4.1%): 2024-08-03/04/05, 09-04/06/07, 10-02, 11-15, 11-26, 12-03, 12-19/20, 12-31,
  2025-01-08/09. Next-day BTC: 6 down (-7.1% and -4.2% after Aug 3-4) and 9 up (+4.4%, +3.7%, +2.9% among them).
- Placebo at 90: BH_G beat 69% of shifted gates, Q42_G 6.5%. Gate one day later at 90: BH_G Sharpe 1.037, Q42_G 0.433.
- Turnover a year: BH_G 20.0, Q42 30.7, Q42_G 44.1.

**What went wrong.** Bearish news days did come before more of the worst next days than chance, but the gate also sat
out big up days, and every switch paid the cost twice. BH_G's drawdown got 4 to 7 points deeper, not 3 shallower, and
Q42_G lost most of Q42's return. Closed as written: no other threshold, percentile, window, score formula,
valid-headline minimum, lag, model size or other LLM on this headline set. No Pi port.
