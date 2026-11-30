# PREREG63: does Kronos-small forecast next-day volatility better than simple rules? (pre-registered)

Written and pushed 2026-11-29 before any test code exists or runs. Asked for by the owner ("would adding kronos
or similar models..."; first "skip it", then "test it"). Volatility only: no direction forecast is read or judged.

## Model (fixed)
NeoQuasar/Kronos-small (24.7M parameters) and Kronos-Tokenizer-base, weights already in the local Hugging Face
cache (snapshots 901c26c1, 0e011738; weights uploaded 2025-06-30). Official inference code
shiyu-coder/Kronos@fde8f60a, MIT, unmodified, kept outside the repo. Zero-shot, no fine-tuning, eval mode.
Input: the last 488 one-hour candles (OHLC, volume, amount as the official predictor builds it). Output: 24
hourly candles. T = 1.0, top_k = 0, top_p = 0.9 (official defaults), 30 separately kept sample paths per
forecast, seed 63. Raw forecast F_K = sqrt(mean over paths of the sum of 24 squared hourly log close returns,
the first from the last actual close).

## Data
Coinbase BTC-USD and ETH-USD 1-minute candles. Forecast at each 00:00 UTC, using only completed bars. Target
RV = sqrt(sum of squared 5-minute log returns) over the next UTC day. A day is used only if it has >= 95% of
its 5-minute bars, and the 488 input hours have no gap above 3 hours (hours without trades are forward-filled).
- Calibration: 2024-07-01 .. 2025-06-30 (may overlap Kronos's training data; used for fitting only).
- Test: 2025-07-01 .. last complete day in the file. After the weights were uploaded. The price history has been
  seen by other tests here, but never by this model or for this question.

## Forecasters, all refitted each day on an expanding window (from 2024-07-01, only past targets)
OLS of log RV on a constant plus the listed regressors; variance forecast = exp(2 fit + 2 s^2), s^2 the residual
variance:
- RV20: log of the 20-day standard deviation of daily log returns (what Q51 uses for sizing).
- HAR: log RV of the last day, mean of last 7 daily RVs, mean of last 30 daily RVs.
- K: log F_K.
- HARK: HAR plus log F_K.

Loss: QLIKE = y - log y - 1 with y = RV^2 / forecast variance. Differences are averaged over the two coins per
day; Diebold-Mariano t with Newey-West, 5 lags.

## Pass rules
- **K (Kronos alone):** pooled QLIKE at least 2% below both RV20 and HAR, with DM t <= -2 against each, and
  lower than both on each coin separately.
- **HARK (does it add information):** pooled QLIKE at least 2% below HAR and RV20, DM t <= -2 against each, and lower
  than both on each coin.
Trials charged: 2. Counter 844 -> 846. A forecasting test: no returns, no `register()`.

## Reported, not judged
Raw bias (mean F_K / RV), Spearman correlation of each forecast with RV, the same losses for the last 6 months, and
run time.

## Predictions
K beats RV20 (HAR will too) but not HAR: FAIL. HARK about equal to HAR, gain under 2%: FAIL. About 1 in 5 for HARK.

## Decision
A pass only earns a separate pre-registered test of Q51 sizing with the new forecast, and reports the size of
the gain. Fail: no other Kronos size, horizon, context, temperature, sample count or fine-tune, and no other
foundation model for volatility. Result from `run_round63.py` to `results/round63.json`, appended here.
