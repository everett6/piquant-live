# Scheduled research

## PREREG65-67: FAIL (2026-11-30)
- 65 BTC/ETH split inside C1 with basis losses counted, 66 soft trend probability on four clocks, 67 online ridge
  combiner. Discovery window only (to 2025-06-30). Design, comparison and list triage: `docs/MFT_DESIGN_2026-12.md`.
- All three run once. Trials 850. Why: `docs/FAILURE_DIAGNOSIS_2026-11.md`.
- PREREG68 (cost band), 69 (relative Coinbase premium), 70 (jump asymmetry): FAIL (2026-11-30). Trials 853. Causes are in each file.
- PREREG71 (resting orders for Q42's daily trades): **PASS** (2026-11-30), a fee saving (about 17 to 36 bps a trade), not an alpha. Trials 854. Paper ledger of resting fills built (`quant_lab/resting_paper.py`, a step of the nightly discover job, first decision day 2026-12-01, record only; on the Pi since 2026-12-01 04:33 UTC, first line possible 2026-12-03 00:35 UTC). Then PREREG17/18 on or after 2026-12-09.
- PREREG72 (Q51 at US retail costs with SGOV instead of Binance carry, plus KMLM/DBMF, PDBC, USDU at fixed weights): **FAIL** (2026-12-01, rules 2, 5, 7), closed, holdout not read. Trials 855. Q51 at US retail costs (61 bps, SGOV for the Binance carry, idle cash 0%) is 28.4% CAGR / Sharpe 1.32, not 43.1% / 1.77; the diversifiers add +0.07 Sharpe, mostly from PDBC in 2021-22.
- PREREG75 (halfway rule D3 vs hindsight 20% bull/bear, simulated BTC + fresh SOL): **FAIL** (2026-12-02, 80% bar). Trials 858. D3 BTC 76.2% (D2 71.0%), SOL 76.1% (D2 59.6%), 500 simulated paths median 77.0%; beat D2 on 97% of paths, no sign of overfitting (real gain at the 38th sim percentile). 80% looks out of reach for any causal rule on this label. Display unchanged (D2).
- PREREG73 (causal bull/bear detector vs hindsight 20% bull/bear periods, display only): **FAIL** (2026-12-01, rule 1 for both). Trials 857. BTC agreement: SMA50/200 cross 58.5%, online 20% rule 71.0% (85% needed); lags passed (6 and 13 days). `piquant regime` and `/api/market/regime` show plain facts only.
- PREREG74 (owner choice: show the 20% rule label at 71% with its past record at 1/7/30/90 days): reported only, 0 trials. After BTC BEAR days the price was higher 30 days later 57% of the time (BULL 59%): the label describes, it barely predicts.

## PREREG84 (2026-12-07): big traders vs the crowd on Binance positioning: NOT SCORED, closed
- Owner asked for a new alpha. Stopped by its own missing-day rule: Binance's free metrics archive has no top-trader
  data (positions or accounts) from 2021-12-31 to 2022-12-14. Trial charged (952). Details in `quant_lab/PREREG84.md`.
- Screened out the same day, no trial: open-interest growth (Hong-Yogo JFE 2012 uses a 12-month average; Binance OI
  starts 2020-09, about 3 years of signal, too few cycles), and quarter-hour opening order flow (arXiv 2607.09426: about
  0.5 bps gross a trade; the 4-12 h effect is a few bps at usual imbalance, against 14 bps round trip).
- Data kept: `~/piquant-data/positioning/` (BTCUSDT 2020-09.., ETHUSDT 2021-12.., to 2025-06-30, 39 MB).

## PREREG85 (2026-12-09): the Fed's expected path from the 2-year yield: FAIL 0/10, closed
- Owner asked how a Fed cut affects BTC. Long/short BTC+ETH on the month's fall in the 2-year Treasury yield: sleeve
  Sharpe -0.07, DSR 0.61 at N = 1330, beat 72% of time-shifted copies. Trial charged (953). Details in `quant_lab/PREREG85.md`.
- Reported only: after the 8 Fed cuts of 2019-2024, BTC rose 4.0% on average over the next 5 days (median 2.6%; all
  days 0.8%) but fell 1.4% over the next 20 (all days +3.2%). Eight events, range -8.6% to +15.8%: noise-level.
- Headline Fed parsing cannot be tested yet: the news (2026-11-11..) and GDELT (2026-08-19..) archives sit inside the
  sealed holdout. Kept: `fed_data.py`, two engine inputs (`ust2y_chg_21d`, `fed_rate_chg_91d`) refreshed nightly.
- Data kept: `~/piquant-data/macro/DGS2.csv`, `DFEDTARU.csv` (FRED, 2015-01..2025-06-30).

## 2026-12-09: order-flow test on recorded tick data
- **Data:** tick and book recording started 2026-11-11 (commit ec03842). Files are in
  `~/piquant-collect/ticks/<product>/` and `~/piquant-collect/book/<product>/`. Status is in
  `ticks_status.json`.
- **What to test:** the filters that 1m OHLC can't test (PREREG9 deferred them):
  - order-book imbalance (top-10);
  - VPIN / trade-flow toxicity;
  - Coinbase-vs-Binance lead-lag;
  - signed trade-flow momentum at 30 s–15 min horizons.
- **Before any code runs:** pre-register them, splitting the recorded weeks into a discovery half and a holdout
  half, with taker costs of 14 bps round trip and a maker model based on queue position from the book.
- **Pre-registered already:** PREREG17 (maker entries with the owner's pre-fill defense, confluence and
  breakeven ladder; 3 trials, 726 → 729). Run it once on or after 2026-12-09.
- **Also pre-registered:** PREREG18 (lead-lag Coinbase→Kraken and Kraken→Coinbase, and 60 s trade-flow
  momentum; 3 trials, 729 → 732). Same window, run with PREREG17. Its evaluator is written (`run_round18.py`;
  synthetic tests only before the run).
- **Check first:** `trade_id_gaps` and reconnects in ticks_status.json. Exclude gap periods.
- **Run on the Pi.** Its 11-17 to 11-19 outage was filled from the desktop copy on 2026-12-01 (PREREG17 pre-run data note).
- **Before the run, check the Pi runs the committed code:** `sha256sum research/quant_lab/run_round1[78].py` on both
  machines. `scripts/deploy_pi.sh` syncs them (since 2026-12-03). On 2026-12-03 the Pi still had old copies without
  day-by-day loading (f27311a: the old loader holds ~20 GB in memory, the Pi has 8 GB) and without the clock-wrong
  drop (52da776).
- **Run it under `ulimit -v 4000000`** (4 GB), so a memory blow-up stops the test with a MemoryError instead of
  starving the paper engine (tested on the Pi 2026-12-03). systemd `MemoryMax` does nothing there: the Pi kernel boots
  with `cgroup_disable=memory`.

## QD on a volatility clock: run early as PREREG82 (owner asked 2026-12-04): FAIL 6/9, closed
- Q42 with it at 90 bps: Sharpe 1.238 vs 1.249, DD -20.0% vs -21.6%; bootstrap 43%, placebo 71%. Trials 950.
  Details in `quant_lab/PREREG82.md`. The plan below is kept as it was written.
- **Idea:** run QD's rule in volatility time instead of calendar days. The clock runs faster on volatile days
  (for example, Parkinson variance from the 1-minute Coinbase candles), so lookbacks shrink in crashes and stretch in
  quiet chop. QD passed (Q42), so this is a new candidate, not a variant of a failed test.
- **Before any code runs:** pre-register it with the clock and its 1-2 knobs fixed, discovery window only (to
  2025-06-30), judged against Q42 as it stands. Optional basis term: decide in the pre-registration, not after.
- **Not this:** the other ideas pasted 2026-12-04 (signature regime detectors, conformal allocator, timed puts,
  synthetic crash paths, Hamiltonian sizing). They repeat failed tests (PREREG26/27, 62, 65, rounds 48/49) or need
  options code and data we don't have.

## Daily news risk gate with the LFM3 model: run early as PREREG83 (owner asked 2026-12-06): FAIL 3/4, closed
- Warning AUC 0.696 passed (11 events only), but the gate cost return: BH Sharpe 1.013 vs 1.328 at 90 bps, DD -34.9%
  vs -28.2%; Q42 Sharpe -0.18 vs 0.43; placebo 69% / 6.5%. Only 216 headline days. Trials 951. Details in
  `quant_lab/PREREG83.md`. Headline-sentiment gates are closed. The plan below is kept as it was written.
- **Why:** the owner asked after the Nov-Dec 2026 sell-off (BTC -42% from 11-11 to the 12-05 close; every trend
  ledger was in cash) whether a Liquid AI news detector would help. That sell-off is in sealed holdout A and was
  already seen, so it cannot judge anything.
- **Idea:** score each UTC day's headlines with the LFM3 model already on disk (`~/models/piquant-news-lfm3-v1`). If
  the day looks risk-off, go to cash the next day. A newer Liquid AI model would be a download, so it needs the
  owner's OK first.
- **How it differs from PREREG4 L1 (scrapped, |rho| <= 0.03):** L1 judged single headlines against 1-24 h returns.
  This test judges whole days against big next-day drops, and judges the gate on drawdown. The model and signal are
  the same, so the prior is low.
- **Data:** `~/piquant-collect/train/labels.parquet`, val split 2024-07-01 to 2025-06-30, coindesk and
  cryptonewsimpact. About 68.8k headlines the Jan teacher never labeled; drop PREREG4's 4,000 (seed 11), which were
  scored before. That is about 360 days, so the worst 5% is only about 18 days: only a large effect can pass. Older,
  unlabeled train-split rows overlap LFM3's training period; use them or not, but decide in the pre-registration.
- **Before any code runs:** pre-register the day score (for example, the share of bearish, high-magnitude headlines
  published before the close), its one threshold, and the books (buy-and-hold BTC and Q42, each with and without the
  gate). Questions: does the score flag the worst 5% of next days better than the day's own return and volatility?
  Does the gate cut max drawdown without losing Sharpe, beating day-shuffled placebos? Discovery window only.
- **Prediction:** FAIL, about 1 in 10 (PREREG4 L1; sentiment ranked weakest of 141 BTC predictors, Sanhueza 2026).
  No trial charged until it is pre-registered.

## PREREG22 done (2026-11-13): PREREG18's rules on Tardis free days 2023–2026 all FAIL
- L1 −78 bps net (gross +2.5), L2 −14.4, F1 −14.1 on the holdout. Coinbase leads Kraken and Binance.US by 4–5 bps
  within 30 s; nothing leads Coinbase. Full result in quant_lab/PREREG22.md. Trials: 740.

## Live state as of 2026-11-11
- **Pi:** runs c23fe4a with `--mft-entries=false` (drop-in /etc/systemd/system/piquant.service.d/mft-off.conf).
  The in-process 2x/1x trend core ledger runs at ~/piquant-data/trend.
- **Rollback:** /usr/local/bin/piquant.prev-b5fe076.
- **MFT on since 2026-11-30** (owner lifted the quarantine, paper only; Pi runs d6bc268): drop-in `mft-on.conf` adds
  `--mft-entries --allow-quarantined`. Not a registered test. Off again: remove it, `daemon-reload`, restart.

## Recorder moved to the Pi (2026-11-13 00:04 UTC)
- **Where:** the Pi records ticks and top-10 books (`piquant-collect.service`, system unit, copy in
  `deploy/piquant-collect-pi.service`) into `~/piquant-collect` on the Pi. The Pi is on wired Ethernet (eth0).
- **Desktop:** still runs its collector for news, candles, the carry ledger and the nightly Pi backup, with
  `--ticks=false` (drop-in `~/.config/systemd/user/piquant-collect.service.d/ticks-off.conf`; delete it and
  restart to record ticks there again).
- **History moved:** 2026-11-11 and -12 copied unchanged (36 files, md5 identical). 2026-11-13 merged in time order
  by `scripts/merge_desktop_ticks.py` (trades deduplicated by ID). The desktop copy stays in
  `~/piquant-collect-desktop-import` on the Pi and in the desktop's `~/piquant-collect`.
- **Research runs on the Pi:** repo copy in `~/PiQuant/piquant-live` (rsync from the desktop, no .git), Python env
  `~/piquant-research-env` (numpy, pandas, pytest). PREREG17/18 read `~/piquant-collect` there unchanged. Run heavy
  jobs with `nice -n 19 ionice -c3` so the paper bot keeps priority.
- **Alerts:** the Pi recorder sends the "venue down" emails now, but only once `~/.config/piquant/alert.env` exists
  on the Pi as well.
- **Second copy:** the desktop collector rsyncs the Pi's `ticks/`, `book/`, `archive/` and clock checks into
  `~/piquant-backups/pi-collect` once a day after 03:00 (no delete; alert "Pi tick-data mirror failed" on errors).
  Before this, the Pi's SD card was the only copy of the Dec 9 test data.
- **Daily checks:** `scripts/pipeline_status.sh` (one screen: Pi services, recorder age, venues, today's book gaps,
  clock, alert.env, desktop mirror). Before any Pi run: `scripts/deploy_pi.sh` (pushed code only; syncs the
  research scripts, the PREREG17/18 runners included, and writes `.synced_commit`; `sync_pi.sh` was removed because
  it could delete Pi results). Both find the Pi themselves or take `PI=everett@<ip>`.
- **Monthly archive:** `scripts/collect_archive.sh pack YYYY-MM` packs a finished month into
  `archive/YYYY-MM.tar.zst` (zstd -19 --long; ~25% smaller than the daily gzip files, checked before the
  originals are deleted). `restore` unpacks it for a test and `drop` removes the unpacked copy again.
  `~/piquant-collect/KEEP_MONTHS` (2026-11, 2026-12) blocks packing months that PREREG17/18 still read.

## Paper $50 profile (added 2026-11-11, user request; not a pre-registered strategy)
- **Ledger variant:** `PAPER50_btc_eth_0p2x`. It uses the P1 rule on spot at 20% of NAV in total ($5 per
  sleeve).
- **Costs:** 1.2% retail taker fee + 5 bps slippage.
- **Limits:** a 2% daily loss stop (flat for one close) and a 5% drawdown kill switch. Restart with
  `piquant trend --dir ~/piquant-data/trend --reset PAPER50_btc_eth_0p2x`.
- **Historical diagnostic (38 start dates, 2016–2025):** the kill switch fired from every start, after a median
  of 111 days, with $47–78 left. The 1.2% fee on small orders costs more than the trend earns at 0.2x.

## Recording check, 2026-11-12 (gaps only; no signals computed)
- **Script:** `research/quant_lab/dq_ticks.py YYYY-MM-DD`. Rerun it on every day before the Dec 9 run.
- **All nine feeds recorded on 11-12** (Coinbase, Kraken and Binance.US; BTC, ETH and SOL). Book snapshots
  arrive every 1.00 s (median), with no crossed or empty books and no duplicate or out-of-order trades.
- **One outage:** 07:00:33–10:04:04 UTC (3 h 3 min).
  - The home internet went down while the WiFi stayed associated (NetworkManager CONNECTED_SITE; DNS failed).
  - The collector retried every 64 s and resumed on its own, so there is no code fault.
  - The recorder is the desktop (piquant-collect.service), not the Pi. On 11-12 it was on WiFi (wlp7s0) with
    the Ethernet port (enp6s0) unplugged, and it had no `~/.config/piquant/alert.env`, so its "tick venue down
    5+ min" alert went to the log only. Owner to-do: plug in Ethernet and create alert.env on the desktop.
  - `scripts/wifi-watchdog.sh` counted a router ping as "online", so it would have missed this outage too. It now
    pings 1.1.1.1/8.8.8.8 only. No watchdog can fix an ISP outage; only a hotspot failover would.
  - The PREREG17/18 rules already exclude these minutes: the book gaps are over 5 s, and the 16 failed clock
    checks fall in the same window.
- **No clock checks before 02:51 UTC** (collector restarts for deploys), so 00:00–02:51 on 11-12 is excluded by
  the clock rule. Clock offsets otherwise peak at 30 ms against the 250 ms limit.
- **Trade IDs:** Kraken's run in sequence, so the trade_id gap exclusion works for Kraken as well as Coinbase.
  Outside the outage there are 5–9 short gaps per product per day (1–93 IDs each); each excludes a minute or two.
- **About 6 of the first day's 24 hours are excluded** (roughly 1% of the 27-day window). This does not threaten
  the 200-trade minimums unless outages recur.

## Partial volatility exit (halve 2x→1x on a PREREG23 gate): not run (2026-11-13)
- The owner picked "partial exit, not all" after PREREG23 failed. It was not pre-registered or run, for two reasons:
  1. **It is a variant of a failed test** (same 10/100 > 1.5 gate, different size), which the rules forbid.
  2. **The result is already known from arithmetic.** Daily returns are linear in the position
     (`lab.position_returns`), and halving on the gate is exactly the average of the P1 and V1 positions. So its daily
     return equals the average of theirs, plus at most a little saved cost. Bear months would be about
     (−8.0 + −10.1) / 2 ≈ −9.0%/month: worse than P1, far from the −5.0 needed. It cannot pass.
- No trial charged (742). Any partial de-risk built on the same volatility-expansion gate is closed with it.

## Recording gap, 2026-11-13 06:59 UTC to 2026-11-14 00:55 UTC (about 18 hours, all venues)
- **What happened:** a new binary (6d93f8e, adds the R1 1x paper ledger) was installed on the Pi at 06:59:40 UTC and
  `piquant` was restarted. Seconds later the Pi hard-reset (cause not established; the hardware watchdog has a
  1-minute timeout). The freshly written `/usr/local/bin/piquant` and its backup copy had not reached the SD card and
  came back as 0-byte files. Both `piquant` and `piquant-collect` then failed to start (`Exec format error`) in a
  restart loop until the binary was reinstalled at 00:55:51 UTC.
- **Lost:** every tick and order-book record in that window. The desktop collector runs with `--ticks=false`, so
  there is no second copy. PREREG17/18 will have this gap in their data.
- **Not lost:** the trend ledger state (8 ledgers, including the new `R1_btc_eth_1x`) and earlier tick files.
- **Deploy rule from now on:** use `scripts/deploy_pi.sh` (added 2026-11-13). It copies, runs `sync`, compares the
  sha256 on the Pi's disk with the build, keeps the old binary, installs by rename, then watches both services and
  the recorder for 90 seconds and rolls back if either is unhealthy. A status check that is interrupted is repeated
  before anything else.
- **Second copy (2026-11-14 02:15 UTC on):** the desktop records ticks and books again (`ticks-off.conf` renamed to
  `ticks-off.conf.disabled-2026-11-13` in the user unit's drop-in folder). The Pi's copy stays the main one;
  `scripts/merge_desktop_ticks.py` fills Pi gaps from the desktop's files. The desktop was itself switched off from
  2026-11-13 07:00 to 22:57 UTC, so it would not have covered most of this gap.

## PREREG86 (2026-12-11): OpenEvolve rewrites Q42's trend rule: FAIL (1 of 10 rules)
- Owner asked to run OpenEvolve on the main engine too. One Python position rule for BTC/ETH (spot, long only, <= 1x)
  replaces Q42's `dual_1x` trend legs; carry, taper and costs fixed. Evolved on 2019-2022 only (local Bonsai-27B,
  40 iterations, $0), judged once on 2023-01..2025-06 plus LTC/LINK and BCH/ETC with ten rules. Holdout stays sealed.
- Every program scored on returns is a trial (at most 41). Pass earns a shadow paper ledger only; an engine change
  needs 90 held days ahead of Q42 and the owner's OK. Details in `quant_lab/PREREG86.md`.
- Result: 38 programs scored (trials 953 -> 991). Best on 2019-22 (+0.60 fold gain) sat flat 87% of 2023-25 days:
  Sharpe 0.57 vs Q42 1.38, growth 0.28 vs 1.73 %/month; only the drawdown rule passed. Crashed on LTC/LINK. Closed.


## PREREG87 (2026-12-11): OpenEvolve trend rule with its own features, forward paper only: ON PAPER (verdict at 90 active days)
- Owner override of "no variants of failed tests" for one rerun of PREREG86, judged only on future days. Evolved on
  all pre-holdout rows with the 29 discovery features as inputs; fitness fixed (Sharpe of the daily difference, so
  sitting flat is not rewarded). Trend sleeve alone. Every scored program is a trial.
- Verdict at 90 active paper days: total return >= the seed's and drawdown no deeper. Pass lets the owner choose a
  port; fail closes OpenEvolve on the engine for good. Details in `quant_lab/PREREG87.md`.
- Evolution: 36 programs (trials 991 -> 1027). Best is the seed with a tiny volatility/trend tweak: positions differ by
  0.05% on average, +0.09%/yr on known data. Recording nightly on the Pi from 2026-12-12 (`results/paper87.json`).
