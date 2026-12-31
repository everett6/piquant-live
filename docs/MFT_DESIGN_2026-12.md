# MFT design (1-48 h): what to test next, December 2026

Read-only study. No strategy code, no data past 2025-06-30 and no tick file was read for it. Numbers marked **M** are
measured in this repo. **E** is my estimate, not a result.

## 1. Short answer
- Numbers PREREG51-53 were used. The new tests are **PREREG65, 66 and 67**. **65, 66 and 67 ran on 2026-11-30 and failed**, as did 68, 69 and 70 (`docs/FAILURE_DIAGNOSIS_2026-11.md`).
- Best two ideas: (2) redesigned as a BTC/ETH split inside C1 carry (65), and (3) a soft trend probability (66). The ridge combiner is 67.
- (1) and (4) are not registered: (1) needs altcoin shorts, (4) needs sub-hour trading or locked ticks. Both are closed.
- I expect all three to fail (odds 1 in 6, 1 in 12, 1 in 12). High Sharpe is not on offer: the owner's target needs about 4, Q42 has 1.5.
- **A 30-day shadow test cannot prove any of them** (section 6).
- C1's reported drawdown leaves out the spot-perp gap. PREREG65 measured it on daily closes: -0.60% becomes -1.03%
  (stress -1.02 to -1.21) and Q42 barely changes. My worry was larger than the effect. Moves inside a day were not measured.

## 2. What exists (parity check)
| Part | State | Keep, add or prune |
|---|---|---|
| `ridge.go`, `solveFixed` | batch ridge, 16 features, no allocation in the solver | Keep; 67 reuses `solveFixed` |
| `rls.go` `AdaptiveRLS` | unused since `internal/experiment` was deleted (2026-12-29); its starting penalty fades as `lam^t`, so it stops shrinking | Deleted 2026-12-30: nothing used it |
| `meta_hedge.go` AdaHedge | live in `internal/paper` | Keep |
| `adaptive_ensemble.go`, `regime_ensemble.go` | not used by the live engine (dashboard/experiment only) | Do not extend (hard regimes closed) |
| `basis_arb.go`, `derivatives.go` | dashboard and experiment only | Wait for PREREG65. Deleted 2026-12-30: nothing used it |
| `funding_carry.go` | used by paper, replay and dashboard | Keep |
| `cross_venue_leadlag.go` | dashboard only | Wait for PREREG18. Deleted 2026-12-30: nothing used it |
| `quant/alpha/stat_arb.go` (ADF, one pair) | pair tools, no PCA | No PCA to add. Deleted 2026-12-30: nothing used it |
| `quant/alpha/decay_loop.go`, `cusum_decay.go` | observe only | Keep observe only |
| `trend/guard.go` | margin cap, 30% emergency stop | No throttle (section 5) |
| Python: Kalman, AdaHedge, OU residual, CSCV, DSR, purged splits | exist | Reuse |
| Missing | 6-hour ridge state, negative registry, PCA, **hourly candles past BTC/ETH (1 min) and SOL (5 min), perp prices, open interest** | 65-67 need only free Binance daily klines |

Nothing is deleted in this change: pruning was not asked for, and dashboards still call the unused models.

Bookkeeping: the README counts 847 registered trials, but rounds 52-57 printed 850-900 in their own files. The nightly
search had 987 on the Pi. The new tests use `max(1000, nightly count) + 3`.

## 3. Comparison
Baselines on 2020-01..2025-06 (**M**): Q42 spot +2.74%/mo, DD -19.4%, Sharpe 1.615, Calmar 1.698; futures +2.51, -19.8%, 1.502,
1.519; futures stress +0.94. Full-window S36 (**M**, this one includes later data): +2.64, -27.8%, 1.285, 1.14.
One-way cost ladder: 3 bps (backtest spot), 7 (futures), **50 / 90 (Coinbase entry maker / taker, reported in PREREG62)**. Real costs
for a small account are nearer 50-90 than 3.

| | 1 PCA residuals | 2 C1 split (65) | 3 Trend probability (66) | 4 Leader diffusion | 5 Ridge (67) |
|---|---|---|---|---|---|
| Closest result (**M**) | PREREG29 -1.62%/mo; 20 Sharpe 0.42; 37 maker fills lose 1.2-1.4 bps | C1 +5.06%/yr at stress; 33 switching on and off fails | 57 Kalman brake fail; 48 hard regimes fail; 35 QD pass | 22: +2.5 bps gross, -78 net | 47 AUC 0.523; 49 fail |
| Gross edge per trade | not measured; needs 4 x 50 = 200 bps per pair at maker, 600 with the 3x rule | **E** 10-30 bps per move | no own trades: resizes Q42 | 2.5-5 bps within 30 s (**M**) | resizes Q42 |
| Hurdle | 200-600 bps | about 13 bps per full move in the C1 model, 5x that in rule 4 | about 100-180 bps per added round trip at real fees | 80+ bps | same as 3 |
| 50 ms round trip | not the problem | immune | immune | not immune | immune |
| Sharpe gain over Q42 | unknown | **E** 0.00-0.05 | **E** -0.05 to +0.10 | below 0 | **E** -0.05 to +0.05 |
| Calmar, max DD | unknown | no change | **E** DD 0-2 points better | none | **E** DD 0-2 points better |
| Correlation with Q42 | **E** 0-0.2 | **E** 0.0-0.1 for the spread, 1.0 for the book | **E** 0.95-0.99 | - | **E** 0.97-0.99 |
| Pi 5 | 25 x 25 eigen: under 1 ms, under 1 MB (**E**) | under 1 us, under 10 KB (**E**) | under 10 us per clock, under 10 KB (**E**) | needs live ticks | 13 x 13 solve: under 20 us, under 10 KB (**E**) |
| 0 B/op | possible | fixed arrays | fixed arrays | - | fixed arrays |
| Verdict | **Rejected**: alt shorts closed, data missing | **PREREG65** | **PREREG66** | **Rejected**: see 22; legal part is signal 12 of 67 | **PREREG67** |

Open-interest velocity is left out: no data here, and a leverage gate on funding or market-wide state is closed (31, 35).

## 4. Math
The full, fixed rules are in `research/quant_lab/PREREG65.md`, `66.md` and `67.md` and are not repeated. In short:
- 65: `w_BTC = 0.5 + 0.25 tanh((g_B - g_E)/sigma)`, `g = EWMA7 + 0.5 (EWMA3 - EWMA10)` of daily funding; moves over 0.10 only.
- 66: `p = logistic(logit(0.975 p + 0.025(1-p)) + 0.125 (k + e + u))`, size multiplier `0.40 + 0.60 p`.
- 67: `S = lam S + z z'`, `c = lam c + z y`, `w = (S + 700 I)^-1 c`, size multiplier `clip(1 + 4 w'z, 0.40, 1)`.

### Code to write after the push
Python, one file per test, pure functions, tested on synthetic data first:
```python
# strategies65.py
def carry_weight(f_btc, f_eth) -> pd.Series            # w_BTC after the band, decided at close t
def carry_returns(d, f, basis, w, costs) -> pd.Series  # w held from t+1; w=0.5, basis=0 must equal S19.portfolio
# strategies66.py
def trend_prob(close6: pd.Series) -> pd.DataFrame      # columns k, e, u, p; row t uses closes <= t
def tranche_mult(p: pd.Series, hour: int) -> pd.Series # 24 h hold, 0.10 band
# strategies67.py
def signals(close6, other6, funding) -> np.ndarray     # (T, 12)
def online_ridge(z, y, lam=0.5**(1/120), pen=700.0)    # forecast at t uses labels finished by t-5
```
Required tests: change every input after t, output up to t stays the same; `z = 0` gives exactly BASE4; a planted
signal is found; `max(index) < DISCOVERY_END` raises; w and m stay in their bounds; NaN input gives neutral size.

Go **only if a test passes** (building it earlier is unused code):
```go
// internal/trend/mft.go; state is stored in the ledger JSON, stepped once per 6 h close by AdvanceGrid
type TrendProb struct { X, V, P11, P12, P22, S2, Prob float64; Ret, Close [160]float64; Head, N int }
func (t *TrendProb) Step(logClose float64) float64

type OnlineRidge struct { S [12][12]float64; C, W [12]float64; Z [5][12]float64; Head, N int }
func (r *OnlineRidge) Step(z *[12]float64, y float64, yOK bool) float64 // pushes z, learns the row from 5 bars ago, solves
```
All fixed arrays. Each gets `testing.AllocsPerRun == 0`, a Python parity file (agreement below 1e-8), and runs in the normal
`go test -race` on x86_64. NaN or Inf in means the last good size is not used: multiplier 1.0 (plain Q42). A row in the 1460-bar
statistics stays in the ledger history, not in these structs.

## 5. Negative memory (Python) and decay throttle (Go)
**Negative memory: worth building, about 40 lines, no trial.** `research/quant_lab/negative_registry.json` holds one row per closed
family: `{"id": "funding_gate", "preregs": [31, 35], "needs_all": ["funding"], "role": "overlay", "why": "..."}`.
`auto_discover` calls `closed_family(expr, role)` right after its AST gate, before any price is loaded. It returns the matched
id when every name in `needs_all` occurs in the parsed expression and the role matches; the candidate is rejected as
`NEGATIVE_REGISTRY: <id>` and no trial is charged. Broken JSON stops the run, it does not mean "nothing is closed". A test checks one example per row plus two legal expressions.
It blocks families that can be named by their inputs. It cannot catch a renamed copy; the causality check, return-correlation
check and trial count still must.

**Decay throttle in `guard.go`: do not build.** It is a variant of PREREG49 (fail) and 60/61 (fail). Simulation
(Student-t, synthetic, seed 65), chance that "40-trade t-stat below -1.5" fires on a sleeve that never changed:

| True Sharpe per trade | within 200 trades | within 500 trades |
|---|---|---|
| 0.20 (strong) | 4% | 11% |
| 0.10 (good) | 23% | 54% |
| 0.05 (weak) | 44% | 80% |
| 0.00 (no edge) | 66% | 95% |

So it often cuts a good sleeve and hardly separates it from a dead one. Keep it as a dashboard warning (`decay_loop.go` already does that); sizing keeps the taper and the 30% emergency stop.

## 6. Shadow arena and release rules
A pass opens one paper ledger next to Q42. It starts the day it is deployed; earlier days never count.

1. **Day 30 gate, plumbing only:** at least 28 days and 110 of 120 clocks recorded; Go and Python sizes agree within 1e-8; modelled
   minus shadow return within 150 bps; no NaN fallback on more than 1% of clocks; no kill. Miss one: stop and fix, 30 days restart.
2. **Monthly review (day 1):** one change at most. Re-check rule 1, report return, DD and Sharpe with error bars. No parameter edits: a changed rule is a new PREREG.
3. **Promotion to live paper size:** at least 12 months forward, paired block bootstrap of candidate minus Q42 above 0 in at least
   90%, max DD no deeper than Q42's, and the owner's yes. Never real money by itself.
4. **Kill:** shadow DD over 25%, or worse than Q42 by 5 points over any 90 days, or rule 1 missed twice.

Why 30 days proves nothing: the error on a 30-day annual Sharpe is +/-3.5. For a book 97% correlated with Q42 the error on the Sharpe
*difference* is still 0.85 after 30 days and 0.24 after a year. To see a true gain of 0.10 (95%, one-sided) takes about **16 years** at
correlation 0.97 and 5 years at 0.99. So the shadow arena finds bugs and harm. It does not find alpha.

The full pass bar is strict on purpose: at N = 1000 over 2008 days a DSR of 0.80 needs a Sharpe near **1.75**, and 0.95 needs 2.09.
Q42 itself (1.615 spot) would not pass either. 0.80 is the bar PREREG51, 62 and 64 used; 0.95 cannot be reached by a Q42 overlay.

## 7. The 140-item list (201-340)
One letter per item. **H** already here. **F** inside 65-67 or section 5-6. **C** closed or a variant of a failed test.
**D** data missing. **L** locked ticks or PREREG17/18 first. **W** only useful after a strategy passes. **S** belongs to piquant-stocks.
**T** small useful tool.

| Items | Call | Why |
|---|---|---|
| 201-205, 207, 212, 218-221, 223-224, 227-229, 231-234, 236, 238-239 | C (207 long-only rotation: 29, 38, 43) / W | parts of the rejected residual book |
| 206, 215, 216, 230, 327 | D | no hourly altcoin, delisted-coin, USDC-book or market-cap history |
| 208 | F for BTC to ETH (67, signal 12), else D | |
| 209, 217, 259, 276 | C | market-wide gates on leverage closed (35) |
| 210, 211, 225 | W | need a pair book |
| 213, 226 | C | bracket/stop exits (3, 14, 45) |
| 214 | H | `CheckFeeHurdle`; the 3x rule is in section 3 |
| 222 | C | time of day (10) |
| 235, 291, 293, 294, 297, 298, 300, 303, 310 | L | after 2026-12-09; 17/18 already fix their own verdict rules |
| 237, 246 | C | short altcoin perps or borrowed spot |
| 240, 316 | H / F | discovery locked at 2025-07-01 since 9d91402; section 6 |
| 241, 252, 254, 258, 263 (one value), 264, 269 | F | 65, 66, 67 |
| 243, 245, 251 | C | 31, 33; and no open-interest or liquidation data |
| 242, 244, 247, 248, 249, 256, 260 | D | no perp price history yet; 65 downloads only daily klines |
| 250, 306, 307 | S | ETFs moved to piquant-stocks |
| 253, 308, 309, 328 | W / T | 2x cap in `guard.go` and C1 liquidation check exist; a slow-API test is small and useful |
| 255, 283 | C | re-weighting sleeves after the fact (42-44); carry tilt on drawdown is the taper again |
| 257 | W | a weekend funding study is free, but nothing acts on it |
| 261, 262, 271 | F | 66, 67, section 5 |
| 265, 274 | C | Hurst and conformal gates (57) |
| 266, 287, 288 | C | volatility sizing (23, 39, 44, 64) |
| 267, 268 | C | more sizing rules on one trend (14, 34, 35) |
| 270 | W | 1-minute emergency check exists; more taper checks add trades |
| 272, 277 | C | section 5 |
| 273, 289, 314 | F | day-30 gate; error bars; section 6 computes the time needed |
| 275, 279, 280, 281, 282, 284, 290 | W / F (282 is in 67) | |
| 278, 285, 318, 319, 324-326 | F | 0.10 band, cost ladder, test blocks, best-day drop, delay rule; 318 not used (nothing is tuned) |
| 286 | C | meta-label (47, 56) |
| 292, 301, 302 | C / L | passive quoting on flow (8, 37) |
| 295, 296 | C | 41: plain 00:00 close beat slower execution |
| 299, 304, 305, 335 | W / L | fee tiers, fill model, capacity need real fills |
| 311-313 | H | CSCV/PBO and DSR exist; true CPCV adds nothing where nothing is fitted |
| 315, 317, 322, 323, 332-334, 336, 340 | W | reporting; 323 is reported in 66 |
| 320, 321 | C | puts (26, 27, 28, 46); PREREG51 is taken |
| 329, 330, 337, 339 | H | tax, parity tests, causality check, git history of results |
| 331, 338 | W | template is 40 lines of copy; promotion rule is section 6 |

Adding 140 ideas as tests would raise the needed Sharpe for every later test and still find noise. Nothing from the list is registered on its own.

## 8. Order
1. PREREG65: done, FAIL. 2. PREREG66: done, FAIL. 3. PREREG67: done, FAIL.
4. Negative registry. 5. PREREG17/18 on or after 2026-12-09 comes before any of this on the Pi.
