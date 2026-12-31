"""Autonomous Causal Alpha-Discovery & Quarantined Shadow-Queue Daemon.

Supports native C++ `llama.cpp` inference (e.g. Liquid AI `LFM3-1.7B-QAD-Q4_0.gguf`
or fine-tuned `piquant-news-lfm3-v1-Q4_K_M.gguf` via `llama-server` OpenAI API or
direct `llama-cli`), local Ollama, and automatic fallback to a deterministic
symbolic expression generator when local LLMs are unavailable.

Every candidate expression passes 5 strict gates before entering the paper-only
shadow queue (`results/shadow_candidates.json`):
  1. AST safety & complexity gate (zero arbitrary code/IO/imports/attributes).
  2. Synthetic future-shock causality gate (zero lookahead leakage).
  3. Purged & Embargoed 5-fold CV gate (Marcos Lopez de Prado).
  4. Full net-of-fees + stress + spot backtest & Deflated Sharpe Ratio (DSR)
     gate with persistent multiple-testing trial counter (`n_trials`).
  5. Quarantined shadow-only output (`SHADOW_PAPER_ONLY`; never live execution).
"""
from __future__ import annotations

import argparse
import ast
import datetime as dt
import fcntl
import functools
import http.client
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import zlib
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Any, Callable

import numpy as np
import pandas as pd

import feature_store as FS
import lab

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_RESULTS_DIR = os.path.join(HERE, "results")
DEFAULT_STATE_PATH = os.path.join(DEFAULT_RESULTS_DIR, "auto_discover_state.json")
DEFAULT_SHADOW_PATH = os.path.join(DEFAULT_RESULTS_DIR, "shadow_candidates.json")
DEFAULT_LOG_PATH = os.path.join(DEFAULT_RESULTS_DIR, "auto_discover_log.jsonl")

DEFAULT_LLAMA_BIN = os.path.expanduser("~/llama.cpp/build/bin/llama-cli")
DEFAULT_LLAMA_MODEL_CANDIDATES: tuple[str, ...] = (
    os.path.expanduser("~/models/piquant-alpha-lfm3-v2-Q4_K_M.gguf"),
    os.path.expanduser("~/models/piquant-alpha-lfm3-v2/piquant-alpha-lfm3-v2-Q4_K_M.gguf"),
    os.path.expanduser("~/models/piquant-alpha-lfm3-v1-Q4_K_M.gguf"),
    os.path.expanduser("~/models/piquant-alpha-lfm3-v1/piquant-alpha-lfm3-v1-Q4_K_M.gguf"),
    os.path.expanduser("~/models/LFM3-1.7B-QAD-Q4_0.gguf"),
)


def _resolve_default_llama_model(candidates: tuple[str, ...] = DEFAULT_LLAMA_MODEL_CANDIDATES) -> str:
    """Prefer fine-tuned piquant-alpha-lfm3-v1-Q4_K_M.gguf if present, else fall back to base LFM3."""
    for path in candidates:
        expanded = os.path.expanduser(path)
        if os.path.isfile(expanded):
            return expanded
    return os.path.expanduser(candidates[-1])


DEFAULT_LLAMA_MODEL = _resolve_default_llama_model()
DEFAULT_LLAMA_THREADS = 3
DEFAULT_LLAMA_URL = ""

INITIAL_TRIALS = 1028  # registered trials (README rule 4); raise it with the README and _load_state adds the difference
MAX_EXPR_LEN = 300
# A dropped connection (IncompleteRead), a non-UTF-8 or non-JSON body, or JSON of the wrong shape: that source
# fails and the run goes on to the next one.
REPLY_ERRORS = (urllib.error.URLError, TimeoutError, OSError, ValueError, AttributeError, TypeError,
                http.client.HTTPException)
MAX_AST_NODES = 80

ALLOWED_FEATURES: tuple[str, ...] = (
    "btc_ret1",
    "btc_ret5",
    "btc_ret21",
    "eth_ret5",
    "eth_ret21",
    "btc_sma50_dist",
    "eth_sma50_dist",
    "btc_vol20_ann",
    "eth_vol20_ann",
    "vol_ratio_5_20",
    "btc_vol_z20",
    "btc_signed_flow5",
    "pair_spread_z20",
    "btc_minus_eth_1d",
    "btc_minus_eth_5d",
    "btc_rv_1m_ann",
    "btc_jump_ratio",
    "btc_vpin_1m",
    "eth_vpin_1m",
    "btc_vrp",
    "dvol_z20",
    "btc_fund_z20",
    "fund_spread_be",
    "funding_skew_z20",
    "stable_flow_21d",
    "alt_breadth_20d",
    "qqq_ret21",
    "uup_ret21",
    "ust2y_chg_21d",
    "fed_rate_chg_91d",
)
ALLOWED_FEATURE_SET = frozenset(ALLOWED_FEATURES)
# Never live on the Pi (its nightly CSV refresh keeps only the 12 base columns), and the micro_* encoder is fitted on
# 2020-2024 next-day outcomes, inside the discovery window. New ideas may not use them; old ones evaluate them as 0.
RETIRED_FEATURES: tuple[str, ...] = FS.EXTRA_MULTIMODAL_COLS

# (n_candidates, recent_feedback, latency_profile) -> prompt text; lets other asset classes reuse the LLM cascade
PromptFn = Callable[[int, "list[str] | None", "dict[str, Any] | None"], str]

# Pure causal elementwise / rolling helpers (name -> expected arg count)
FUNC_ARITY: dict[str, int] = {
    "abs": 1,
    "tanh": 1,
    "sign": 1,
    "sigmoid": 1,
    "clip": 3,
    "where": 3,
    "min": 2,
    "max": 2,
    "ema": 2,
    "roll_mean": 2,
}
ALLOWED_FUNC_SET = frozenset(FUNC_ARITY.keys())

# Benchmark hurdles: must beat Q42_dualspeed_60_40_carry without inflating DD. Return, Sharpe and Calmar are Q42's own
# 2020-01..2025-06 numbers: the old 2020-01..2026-10 ones are lower, and Q42 itself would pass them on this window.
BENCHMARK_GEO_MO_PCT = 2.53
BENCHMARK_SHARPE = 1.502
BENCHMARK_CALMAR = 1.519
BENCHMARK_MAX_DD_PCT = -23.0
BENCHMARK_MEAN_DD_PCT = 10.0
BENCHMARK_DSR = 0.80

# Spot venue benchmark hurdles (Q42_dualspeed_60_40_carry_spot)
SPOT_BENCHMARK_GEO_MO_PCT = 2.54
SPOT_BENCHMARK_SHARPE = 1.616
SPOT_BENCHMARK_CALMAR = 1.698
SPOT_BENCHMARK_MAX_DD_PCT = -20.0
SPOT_BENCHMARK_MEAN_DD_PCT = 9.0
SPOT_BENCHMARK_DSR = 0.80


class UnsafeExpressionError(ValueError):
    """Raised when a candidate expression violates the AST safety allowlist."""


def _sigmoid(x: np.ndarray) -> np.ndarray:
    arr = np.asarray(x, dtype=float)
    return 1.0 / (1.0 + np.exp(-np.clip(arr, -30.0, 30.0)))


def _causal_ema(x: np.ndarray, span: Any) -> np.ndarray:
    s = int(np.clip(round(float(np.asarray(span).ravel()[0])), 2, 120))
    return pd.Series(np.asarray(x, dtype=float)).ewm(span=s, adjust=False).mean().to_numpy(dtype=float)


def _causal_roll_mean(x: np.ndarray, win: Any) -> np.ndarray:
    w = int(np.clip(round(float(np.asarray(win).ravel()[0])), 2, 120))
    return pd.Series(np.asarray(x, dtype=float)).rolling(w, min_periods=1).mean().to_numpy(dtype=float)


class SafeAlphaEvaluator:
    """Strict AST-validated evaluator for causal alpha expressions."""

    ALLOWED_NODES = (
        ast.Expression,
        ast.BinOp,
        ast.UnaryOp,
        ast.Compare,
        ast.Call,
        ast.Name,
        ast.Constant,
        ast.Load,
        ast.Add,
        ast.Sub,
        ast.Mult,
        ast.Div,
        ast.BitAnd,
        ast.BitOr,
        ast.UAdd,
        ast.USub,
        ast.Invert,
        ast.Lt,
        ast.LtE,
        ast.Gt,
        ast.GtE,
    )

    @classmethod
    def validate(cls, expr: str, allowed: frozenset[str] | None = None) -> ast.Expression:
        feature_set = ALLOWED_FEATURE_SET if allowed is None else allowed
        if not isinstance(expr, str):
            raise UnsafeExpressionError("expression must be a string")
        cleaned = expr.strip()
        if not cleaned:
            raise UnsafeExpressionError("expression is empty")
        if len(cleaned) > MAX_EXPR_LEN:
            raise UnsafeExpressionError(f"expression exceeds {MAX_EXPR_LEN} chars")

        try:
            tree = ast.parse(cleaned, mode="eval")
        except SyntaxError as exc:
            raise UnsafeExpressionError(f"syntax error: {exc.msg}") from exc

        nodes = list(ast.walk(tree))
        if len(nodes) > MAX_AST_NODES:
            raise UnsafeExpressionError(f"expression exceeds {MAX_AST_NODES} AST nodes")

        used_features = 0
        call_names = {id(n.func) for n in nodes if isinstance(n, ast.Call)}
        for node in nodes:
            if not isinstance(node, cls.ALLOWED_NODES):
                raise UnsafeExpressionError(f"disallowed AST node: {type(node).__name__}")
            if isinstance(node, ast.Constant):
                if not isinstance(node.value, (int, float)) or isinstance(node.value, bool):
                    raise UnsafeExpressionError("only numeric constants are allowed")
                if not np.isfinite(float(node.value)):
                    raise UnsafeExpressionError("non-finite constant")
            elif isinstance(node, ast.Name):
                if node.id in feature_set:
                    used_features += 1
                elif node.id not in ALLOWED_FUNC_SET or id(node) not in call_names:  # 'x + abs' crashed the run
                    raise UnsafeExpressionError(f"unknown identifier: {node.id}")
            elif isinstance(node, ast.Call):
                if not isinstance(node.func, ast.Name) or node.func.id not in ALLOWED_FUNC_SET:
                    raise UnsafeExpressionError("only allowlisted function calls are permitted")
                if node.keywords:
                    raise UnsafeExpressionError("keyword arguments are not allowed")
                expected = FUNC_ARITY[node.func.id]
                if len(node.args) != expected:
                    raise UnsafeExpressionError(
                        f"function {node.func.id} expects {expected} args, got {len(node.args)}"
                    )
                if node.func.id in ("ema", "roll_mean"):
                    win_arg = node.args[1]
                    if not isinstance(win_arg, ast.Constant) or not isinstance(win_arg.value, (int, float)):
                        raise UnsafeExpressionError(f"{node.func.id} window must be a numeric constant")
            elif isinstance(node, ast.Compare):
                if len(node.ops) != 1 or len(node.comparators) != 1:
                    raise UnsafeExpressionError("chained comparisons are not allowed")

        if used_features == 0:
            raise UnsafeExpressionError("expression must reference at least one allowed feature")
        return tree

    @classmethod
    def _eval_node(cls, node: ast.AST, env: dict[str, np.ndarray], n: int) -> np.ndarray:
        if isinstance(node, ast.Expression):
            return cls._eval_node(node.body, env, n)
        if isinstance(node, ast.Constant):
            return np.full(n, float(node.value), dtype=float)
        if isinstance(node, ast.Name):
            return env[node.id]
        if isinstance(node, ast.UnaryOp):
            val = cls._eval_node(node.operand, env, n)
            if isinstance(node.op, ast.UAdd):
                return +val
            if isinstance(node.op, ast.USub):
                return -val
            if isinstance(node.op, ast.Invert):
                return (~(val > 0.5)).astype(float)
            raise UnsafeExpressionError(f"unsupported unary op: {type(node.op).__name__}")
        if isinstance(node, ast.BinOp):
            left = cls._eval_node(node.left, env, n)
            right = cls._eval_node(node.right, env, n)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return np.where(np.abs(right) > 1e-12, left / np.where(np.abs(right) > 1e-12, right, 1.0), 0.0)
            if isinstance(node.op, ast.BitAnd):
                return ((left > 0.5) & (right > 0.5)).astype(float)
            if isinstance(node.op, ast.BitOr):
                return ((left > 0.5) | (right > 0.5)).astype(float)
            raise UnsafeExpressionError(f"unsupported binary op: {type(node.op).__name__}")
        if isinstance(node, ast.Compare):
            left = cls._eval_node(node.left, env, n)
            right = cls._eval_node(node.comparators[0], env, n)
            op = node.ops[0]
            if isinstance(op, ast.Lt):
                return (left < right).astype(float)
            if isinstance(op, ast.LtE):
                return (left <= right).astype(float)
            if isinstance(op, ast.Gt):
                return (left > right).astype(float)
            if isinstance(op, ast.GtE):
                return (left >= right).astype(float)
            raise UnsafeExpressionError(f"unsupported compare op: {type(op).__name__}")
        if isinstance(node, ast.Call):
            fname = node.func.id  # type: ignore[union-attr]
            if fname == "ema":
                x = cls._eval_node(node.args[0], env, n)
                span = float(node.args[1].value)  # type: ignore[union-attr]
                return _causal_ema(x, span)
            if fname == "roll_mean":
                x = cls._eval_node(node.args[0], env, n)
                win = float(node.args[1].value)  # type: ignore[union-attr]
                return _causal_roll_mean(x, win)
            args = [cls._eval_node(a, env, n) for a in node.args]
            if fname == "abs":
                return np.abs(args[0])
            if fname == "tanh":
                return np.tanh(np.clip(args[0], -30.0, 30.0))
            if fname == "sign":
                return np.sign(args[0])
            if fname == "sigmoid":
                return _sigmoid(args[0])
            if fname == "clip":
                return np.clip(args[0], args[1], args[2])
            if fname == "where":
                return np.where(args[0] > 0.5, args[1], args[2])
            if fname == "min":
                return np.minimum(args[0], args[1])
            if fname == "max":
                return np.maximum(args[0], args[1])
            raise UnsafeExpressionError(f"unsupported function: {fname}")
        raise UnsafeExpressionError(f"unsupported node: {type(node).__name__}")

    @classmethod
    def evaluate(
        cls,
        expr: str,
        features: pd.DataFrame,
        role: str = "overlay",
        allowed: tuple[str, ...] | None = None,
    ) -> pd.Series:
        names = ALLOWED_FEATURES + RETIRED_FEATURES if allowed is None else allowed
        tree = cls.validate(expr, frozenset(names))
        n = len(features)
        env: dict[str, np.ndarray] = {}
        for col in names:
            if col in features.columns and col not in RETIRED_FEATURES:
                arr = features[col].to_numpy(dtype=float)
                env[col] = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
            elif col == "funding_skew_z20" and "fund_spread_be" in features.columns:
                arr = compute_funding_skew_z20(features["fund_spread_be"]).to_numpy(dtype=float)
                env[col] = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
            else:
                env[col] = np.zeros(n, dtype=float)

        raw = cls._eval_node(tree, env, n)
        raw = np.nan_to_num(raw, nan=0.0, posinf=0.0, neginf=0.0)

        if role == "overlay":
            # Smooth bounded multiplier in [0.40, 1.25] applied to base trend sleeve
            out = 0.40 + 0.85 * _sigmoid(raw)
        elif role == "standalone":
            # Long-only target exposure in [0.0, 1.0]
            out = np.clip(_sigmoid(raw), 0.0, 1.0)
        else:
            raise ValueError(f"unknown role: {role}")

        return pd.Series(out, index=features.index, dtype=float)


def compute_funding_skew_z20(
    fund_spread_be: pd.Series, window: int = 20, min_periods: int = 5, eps: float = 1e-12
) -> pd.Series:
    """Causal 20-day rolling z-score of fund_spread_be (zero lookahead)."""
    s = pd.Series(fund_spread_be, dtype=float)
    roll = s.rolling(window=window, min_periods=min_periods)
    mean = roll.mean()
    std = roll.std().clip(lower=eps)
    return ((s - mean) / std).replace([np.inf, -np.inf], np.nan).fillna(0.0)


def _make_synthetic_ohlcv(n: int = 320, seed: int = 12345) -> tuple[pd.DataFrame, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2022-01-01", periods=n, freq="1D", tz="UTC")

    def _gen(start_price: float, drift: float, vol: float) -> pd.DataFrame:
        rets = rng.normal(drift, vol, size=n)
        close = start_price * np.exp(np.cumsum(rets))
        open_ = close * np.exp(rng.normal(0.0, vol * 0.3, size=n))
        high = np.maximum(open_, close) * (1.0 + np.abs(rng.normal(0.0, vol * 0.5, size=n)))
        low = np.minimum(open_, close) * (1.0 - np.abs(rng.normal(0.0, vol * 0.5, size=n)))
        vol_col = rng.lognormal(mean=10.0, sigma=0.4, size=n)
        return pd.DataFrame({"o": open_, "h": high, "l": low, "c": close, "v": vol_col}, index=idx)

    return _gen(30000.0, 0.0007, 0.025), _gen(2000.0, 0.0005, 0.032)


def check_causality_sandbox(expr: str, role: str = "overlay", shock_bar: int = 160) -> tuple[bool, str]:
    """Gate 2: Future-shock test on synthetic candles. Perturbing t >= shock_bar
    must produce zero change in signal values for t < shock_bar."""
    btc1, eth1 = _make_synthetic_ohlcv(n=320, seed=12345)
    btc2, eth2 = btc1.copy(), eth1.copy()
    btc2.iloc[shock_bar:] = btc2.iloc[shock_bar:] * 3.5
    eth2.iloc[shock_bar:] = eth2.iloc[shock_bar:] * 0.25

    # Generate synthetic multimodal features alongside synthetic BTC/ETH and shock t >= shock_bar
    import multimodal_features as MF
    mm_cols = list(MF.MULTIMODAL_COLS) + list(FS.EXTRA_MULTIMODAL_COLS) + list(FS.FED_COLS)
    mm1 = pd.DataFrame(0.0, index=btc1.index, columns=mm_cols)
    # Add some random variation so multimodal features are non-constant and testable
    rng_mm = np.random.default_rng(42)
    for col in mm_cols:
        mm1[col] = rng_mm.normal(0.0, 1.0, size=len(btc1))
    mm2 = mm1.copy()
    mm2.iloc[shock_bar:] = mm2.iloc[shock_bar:] * 4.0

    f1 = FS.build_unified_features(btc1, eth1, multimodal=mm1)
    f2 = FS.build_unified_features(btc2, eth2, multimodal=mm2)
    s1 = SafeAlphaEvaluator.evaluate(expr, f1, role=role)
    s2 = SafeAlphaEvaluator.evaluate(expr, f2, role=role)

    if not np.all(np.isfinite(s1.to_numpy())):
        return False, "non-finite signal values on synthetic candles"
    if not np.allclose(s1.iloc[:shock_bar].to_numpy(), s2.iloc[:shock_bar].to_numpy(), atol=1e-12, rtol=1e-12):
        return False, "LOOKAHEAD DETECTED: future shock changed historical signal"
    if float(s1.iloc[60:].std()) < 1e-5:
        return False, "degenerate constant signal (std < 1e-5)"
    return True, "ok"


def _book_net(s: np.ndarray, pb: Any, pe: Any, rb: np.ndarray, re: np.ndarray, cost_rate: float,
              fund_rate: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    """Daily net return and turnover of a two-coin book (half each) resized by s."""
    # Strict 1-bar execution lag: weight decided at close t earns return at t+1
    held_wb, held_we = np.roll(0.5 * pb * s, 1), np.roll(0.5 * pe * s, 1)
    held_wb[0] = held_we[0] = 0.0
    prev_wb, prev_we = np.roll(held_wb, 1), np.roll(held_we, 1)
    prev_wb[0] = prev_we[0] = 0.0
    turn = np.abs(held_wb - prev_wb) + np.abs(held_we - prev_we)
    gross = np.abs(held_wb) + np.abs(held_we)
    return held_wb * rb + held_we * re - turn * cost_rate - gross * fund_rate, turn


def evaluate_purged_cv(
    btc: pd.DataFrame,
    eth: pd.DataFrame,
    signal: pd.Series,
    base_pos_b: pd.Series | None,
    base_pos_e: pd.Series | None,
    role: str = "overlay",
    taker_bps: float = 5.0,
    slip_bps: float = 10.0,
    funding_bps_h: float = 0.0,
    n_splits: int = 5,
    purge_bars: int = 5,
    embargo_bars: int = 2,
) -> dict[str, Any]:
    """Gate 3: Out-of-sample Purged & Embargoed K-Fold CV net of fees/slippage.

    An overlay on base positions is scored, fold by fold, on its gain over the base held at the overlay's average
    multiplier in that fold, so only timing earns. Against a plain 1.0x base a constant 1.25x lever-up passed 5/5
    folds, and since Sharpe ignores scale even a 0.7% leverage gap brought back the base's whole Sharpe.
    A passing overlay must also beat time-shifted copies of itself (same shape, timing broken): on the locked
    window 15.9% of shifted copies of queued ideas cleared the median/fold rule alone.
    """
    idx = btc.index
    rb = btc["c"].pct_change().fillna(0.0).to_numpy(dtype=float)
    re = eth["c"].reindex(idx).ffill().pct_change().fillna(0.0).to_numpy(dtype=float)
    sig = signal.reindex(idx).fillna(1.0 if role == "overlay" else 0.0).to_numpy(dtype=float)
    on_base = role == "overlay" and base_pos_b is not None and base_pos_e is not None
    pb = base_pos_b.reindex(idx).fillna(0.0).to_numpy(dtype=float) if on_base else 1.0
    pe = base_pos_e.reindex(idx).fillna(0.0).to_numpy(dtype=float) if on_base else 1.0
    cost_rate = (taker_bps + slip_bps) * 1e-4
    fund_rate = funding_bps_h * 24.0 * 1e-4

    def _net(s: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        return _book_net(s, pb, pe, rb, re, cost_rate, fund_rate)

    turn = _net(sig)[1]
    if on_base:
        base1, w = _net(np.ones_like(sig))[0], np.abs(pb) + np.abs(pe)  # the base at c x is c * base1 (c >= 0)
    splits = list(FS.purged_embargoed_splits(len(idx), n_splits=n_splits, purge_bars=purge_bars,
                                             embargo_bars=embargo_bars))

    def _fold_sharpes(s: np.ndarray) -> list[float]:
        net, out = _net(s)[0], []
        for _train_idx, test_idx in splits:
            r = net[test_idx]
            if on_base:
                wt = w[test_idx]
                r = r - (np.average(s[test_idx], weights=wt) if wt.sum() > 0 else 1.0) * base1[test_idx]
            std = float(np.std(r, ddof=1)) if len(r) > 1 else 0.0
            out.append(round(float((np.mean(r) / std) * np.sqrt(365.0)) if std > 1e-12 else 0.0, 4))
        return out

    fold_sharpes = _fold_sharpes(sig)
    median_sh = float(np.median(fold_sharpes)) if fold_sharpes else 0.0
    pos_folds = int(sum(1 for s in fold_sharpes if s > 0.0))
    mean_turnover = float(np.mean(turn)) if len(turn) > 0 else 0.0
    passed = (median_sh >= 0.50) and (pos_folds >= 3)
    out: dict[str, Any] = {
        "fold_sharpes": fold_sharpes,
        "median_fold_sharpe": round(median_sh, 4),
        "positive_folds": pos_folds,
        "mean_daily_turnover": round(mean_turnover, 5),
    }
    if passed and on_base and len(sig) > 2 * SHIFT_MIN_BARS:
        shifts = np.linspace(SHIFT_MIN_BARS, len(sig) - SHIFT_MIN_BARS, CV_SHIFTS).astype(int)
        beaten_by = sum(float(np.median(_fold_sharpes(np.roll(sig, int(k))))) >= median_sh for k in shifts)
        out["shift_p"] = round((1 + beaten_by) / (1 + CV_SHIFTS), 4)
        passed = out["shift_p"] <= 0.05
    out["passed"] = passed
    return out


UNTRADED = (("LTC", "LINK"), ("BCH", "ETC"))  # coin pairs the owner does not trade (BTC slot, ETH slot)
UNTRADED_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def untraded_check(ctx: dict[str, Any], expr: str, role: str, costs: Any) -> dict[str, Any]:
    """Gate 5: recompute the formula on each untraded pair (pre-holdout only) and score it with the same purged
    CV. It passes when the edge keeps its sign on every pair: median fold Sharpe > 0 and at least 3 of 5 folds
    positive. A formula that only fits BTC/ETH noise should fail. The result is never shown to the generator."""
    ux = ctx.get("untraded")
    if ux is None:
        return {"passed": False, "note": "untraded-coin data missing"}
    out: dict[str, Any] = {"passed": True, "pairs": {}}
    for name, pr in ux.items():
        try:
            sig = SafeAlphaEvaluator.evaluate(expr, pr["features"], role=role)
        except Exception as exc:  # noqa: BLE001 - a formula that cannot run there fails the check
            return {"passed": False, "note": f"cannot evaluate on {name}: {exc}"[:160]}
        res = evaluate_purged_cv(pr["btc"], pr["eth"], sig, *pr["base"], role=role, taker_bps=costs.taker_bps,
                                 slip_bps=costs.slip_bps, funding_bps_h=costs.funding_bps_h)
        ok = res["median_fold_sharpe"] > 0.0 and res["positive_folds"] >= 3
        out["pairs"][name] = {"median_fold_sharpe": res["median_fold_sharpe"],
                              "positive_folds": res["positive_folds"], "passed": ok}
        out["passed"] = out["passed"] and ok
    return out


# PREREG89: the wide panel. First coin in a formula's btc_* slot, second in its eth_* slot.
WIDE_PAIRS = (("BTC", "ETH"), ("LTC", "LINK"), ("BCH", "ETC"), ("XTZ", "XLM"), ("EOS", "ZRX"), ("ALGO", "DASH"))
WIDE_ALTS = tuple(c for pr in WIDE_PAIRS[1:] for c in pr)
WIDE_COSTS = lab.Costs("us-spot-wide", taker_bps=2.0, slip_bps=5.0, funding_bps_h=0.0, can_short=False)
WIDE_STRESS = 3.0
WIDE_MIN_PAIRS = 4


def evaluate_wide(pairs: dict[str, dict[str, Any]], expr: str, n_trials: int, max_turnover: float) -> dict[str, Any]:
    """PREREG89 rules 2-6: the overlay's gain (as in evaluate_purged_cv) averaged over the coin pairs."""
    books = []
    for name, p in pairs.items():
        idx = p["btc"].index
        books.append((name, SafeAlphaEvaluator.evaluate(expr, p["features"], role="overlay").fillna(1.0).to_numpy(dtype=float),
                      p["base"][0].to_numpy(dtype=float), p["base"][1].to_numpy(dtype=float),
                      p["btc"]["c"].pct_change().fillna(0.0).to_numpy(dtype=float),
                      p["eth"]["c"].pct_change().fillna(0.0).to_numpy(dtype=float)))
    folds = [test for _train, test in FS.purged_embargoed_splits(len(idx), n_splits=5, purge_bars=5, embargo_bars=2)]
    rate = (WIDE_COSTS.taker_bps + WIDE_COSTS.slip_bps) * 1e-4

    def _gains(shift: int = 0, mult: float = 1.0) -> np.ndarray:  # pairs x days
        out = []
        for _name, sig, pb, pe, rb, re_ in books:
            s = np.roll(sig, shift)
            g, base1 = (_book_net(x, pb, pe, rb, re_, rate * mult)[0] for x in (s, np.ones_like(s)))
            w = np.abs(pb) + np.abs(pe)
            for t in folds:
                g[t] -= (np.average(s[t], weights=w[t]) if w[t].sum() > 0 else 1.0) * base1[t]
            out.append(g)
        return np.array(out)

    def _sharpe(r: np.ndarray) -> float:
        std = float(np.std(r, ddof=1))
        return float(np.mean(r) / std * np.sqrt(365.0)) if std > 1e-12 else 0.0

    gains = _gains()
    pooled = gains.mean(axis=0)
    fold_sharpes = [round(_sharpe(pooled[t]), 4) for t in folds]
    median_sh, pos = float(np.median(fold_sharpes)), sum(x > 0.0 for x in fold_sharpes)
    turn = float(np.mean([_book_net(sig, pb, pe, rb, re_, rate)[1] for _n, sig, pb, pe, rb, re_ in books]))
    cv: dict[str, Any] = {"fold_sharpes": fold_sharpes, "median_fold_sharpe": round(median_sh, 4), "positive_folds": pos,
                          "mean_daily_turnover": round(turn, 5),
                          "pair_sharpes": {b[0]: round(_sharpe(g), 4) for b, g in zip(books, gains)}}
    cv["passed"] = median_sh >= 0.50 and pos >= 3
    if cv["passed"]:
        shifts = np.linspace(SHIFT_MIN_BARS, len(idx) - SHIFT_MIN_BARS, CV_SHIFTS).astype(int)
        beaten_by = 0
        for k in shifts:
            shifted = _gains(int(k)).mean(axis=0)
            beaten_by += float(np.median([round(_sharpe(shifted[t]), 4) for t in folds])) >= median_sh
        cv["shift_p"] = round((1 + beaten_by) / (1 + CV_SHIFTS), 4)
        cv["passed"] = cv["shift_p"] <= 0.05
    good = sum(x > 0.0 for x in cv["pair_sharpes"].values())
    m = {"sharpe": round(_sharpe(pooled), 4), "positive_pairs": good,
         "deflated_sharpe": round(float(lab.deflated_sharpe(pd.Series(pooled), n_trials)), 4),
         "stress_gain_ann_pct": round(float(_gains(mult=WIDE_STRESS).mean() * 36500.0), 4)}
    # written as `not (good)`, so a NaN fails
    reasons = [text for ok, text in (
        (m["deflated_sharpe"] >= SPOT_BENCHMARK_DSR, f"DSR {m['deflated_sharpe']} < {SPOT_BENCHMARK_DSR}"),
        (m["stress_gain_ann_pct"] > 0.0, f"stress gain {m['stress_gain_ann_pct']}%/yr <= 0"),
        (good >= WIDE_MIN_PAIRS, f"only {good} of {len(books)} pairs gain"),
        (turn <= max_turnover, f"turnover {turn:.4f} > {max_turnover:.2f}")) if not ok]
    return {"cv": cv, "metrics": m, "reasons": reasons}


def prune_shadow_queue(shadow_path: str, ctx: dict[str, Any]) -> tuple[int, int]:
    """Drop queued ideas that fail Gate 5 (added after they were queued). They move, with the check, to
    shadow_removed.json next to the queue, so their paper record can be rebuilt. Returns (kept, removed)."""
    if ctx.get("untraded") is None:
        raise RuntimeError("untraded-coin data missing: refusing to prune the queue")
    with open(shadow_path, "r", encoding="utf-8") as fh:
        queue = json.load(fh)
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    keep, gone = [], []
    for e in queue:
        costs = ctx["lab"].US_SPOT if e.get("venue") == "spot" else ctx["lab"].US_FUTURES
        r = untraded_check(ctx, str(e.get("expr", "")), str(e.get("role", "overlay")), costs)
        if r["passed"] or "note" in r:  # only a check that ran can remove an idea
            keep.append(e)
        else:
            gone.append({**e, "status": "REMOVED_UNTRADED_GATE", "untraded_cv": r, "removed_utc": now})
    if gone:
        removed_path = os.path.join(os.path.dirname(os.path.abspath(shadow_path)), "shadow_removed.json")
        old = json.load(open(removed_path, encoding="utf-8")) if os.path.exists(removed_path) else []
        _save_json(removed_path, old + gone)  # first: a crash before the next write loses nothing
        _save_json(shadow_path, keep)
    return len(keep), len(gone)


LOOP_TARGET = 5  # distinct paper-queued ideas the nightly loop works toward
LOOP_MAX_TRIALS = 48  # per night (PREREG89): each CV test is a charged trial and raises the DSR bar for good
LOOP_MAX_MINUTES = 150  # inside the unit's 3 h start timeout, leaving time for shadow eval


def distinct_paper_ideas(shadow_path: str, features: pd.DataFrame | None, venue: str = "spot",
                         role: str = "overlay") -> int:
    """Paper-queued ideas, twins (|corr| >= QUEUE_TWIN_MAX_CORR) counted once. Ideas the paper test KILLED do
    not count. Without features (synthetic runs) every entry counts."""
    try:
        with open(shadow_path, "r", encoding="utf-8") as fh:
            queue = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return 0
    killed: set[str] = set()
    paper_state = os.path.join(os.path.dirname(os.path.abspath(shadow_path)), "shadow_paper_state.json")
    if os.path.exists(paper_state):
        try:
            with open(paper_state, "r", encoding="utf-8") as fh:
                killed = {c.get("expr") for c in json.load(fh).get("candidates", []) if c.get("health") == "KILLED"}
        except (OSError, json.JSONDecodeError) as exc:  # rewritten later this night; it must not stop discovery
            print(f"WARNING: {paper_state} unreadable ({exc}); counting no idea as killed")
    exprs = [str(e["expr"]) for e in queue if isinstance(e, dict) and e.get("status") == "SHADOW_PAPER_ONLY"
             and e.get("venue", "futures") == venue and e.get("role", "overlay") == role and e["expr"] not in killed]
    if features is None:
        return len(exprs)
    groups: dict[str, np.ndarray] = {}
    for e in exprs:
        try:
            sig = SafeAlphaEvaluator.evaluate(e, features, role=role).to_numpy()
        except UnsafeExpressionError:
            continue
        if closest_twin(sig, groups)[1] < QUEUE_TWIN_MAX_CORR:
            groups[e] = sig
    return len(groups)


def _or_read(path: str) -> dict[str, Any] | None:
    """Read today's OpenRouter budget dict, or None when it cannot be trusted.

    None covers a missing/unreadable file, non-JSON, a non-dict payload, and a
    `used` that is not a plain int (bool counts as damaged, not as 0/1). Callers
    fail closed on None: a damaged budget counts the day spent, so the owner's
    free-request cap is never overrun by a torn write."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            b = json.load(fh)
    except FileNotFoundError:
        return {}  # no budget file yet: nothing spent (first run of the day ever)
    except (OSError, ValueError):
        return None
    if not isinstance(b, dict):
        return None
    used = b.get("used", 0)
    if isinstance(used, bool) or not isinstance(used, int):
        return None
    return b


def _or_used(path: str) -> int:
    b = _or_read(path)
    if b is None:  # damaged budget: count today as spent (see _or_read)
        return OR_DAILY_CAP
    return b.get("used", 0) if b.get("day") == dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d") else 0


def run_loop(target: int = LOOP_TARGET, n_candidates: int = 6, seed: int = 42, venue: str = "spot",
             state_path: str = DEFAULT_STATE_PATH, shadow_path: str = DEFAULT_SHADOW_PATH,
             dry_run_synth: bool = False, **kw: Any) -> dict[str, Any]:
    """OpenEvolve-style nightly loop: generate, test and validate, round after round, until the paper queue
    holds `target` distinct ideas or a nightly cap is hit. Rounds walk the islands and ask OpenRouter; the local model
    fills in when today's budget is spent, or for one round after OpenRouter gave no idea. On the Pi it took nearly all
    of the night's CPU time, and 19% of its ideas reached scoring against 73% of OpenRouter's (2026-12-30).
    Each CV test is a charged trial, as in a single run."""
    t0, start = time.time(), _load_state(state_path)["n_trials"]
    features = None if dry_run_synth else _load_real_market_context(kw.get("daily_csv_dir"))["features"]
    budget = os.path.join(os.path.dirname(os.path.abspath(state_path)), "openrouter_budget.json")
    rounds: list[dict[str, Any]] = []
    stop, idle, or_missed = "round cap", 0, False
    for rnd in range(4 * LOOP_MAX_TRIALS // max(1, n_candidates)):
        have = distinct_paper_ideas(shadow_path, features, venue, kw.get("role", "overlay"))
        used = _load_state(state_path)["n_trials"] - start
        if have >= target:
            stop = f"target reached: {have} distinct ideas in the paper queue"
            break
        if used >= LOOP_MAX_TRIALS:
            stop = f"nightly trial cap ({LOOP_MAX_TRIALS})"
            break
        if time.time() - t0 > 60 * LOOP_MAX_MINUTES:
            stop = f"time cap ({LOOP_MAX_MINUTES} min)"
            break
        if idle >= 2:
            stop = "two rounds in a row found nothing new to test"
            break
        mode = "llamacpp" if or_missed or _or_used(budget) >= OR_DAILY_CAP else "openrouter"
        s = run_discovery(n_candidates=min(n_candidates, LOOP_MAX_TRIALS - used), mode=mode, seed=seed + rnd,
                          venue=venue, state_path=state_path, shadow_path=shadow_path, dry_run_synth=dry_run_synth,
                          island=rnd % ISLANDS, **kw)
        charged = s["n_trials_total"] - start - used
        idle = idle + 1 if charged == 0 else 0
        or_missed = mode == "openrouter" and not any(r["source"].startswith("openrouter") for r in s["results"])
        rounds.append({"round": rnd, "mode": mode, "island": rnd % ISLANDS, "evaluated": s["evaluated"],
                       "charged": charged, "accepted": s["accepted"], "llamacpp_note": s["llamacpp_note"],
                       "openrouter_note": s["openrouter_note"]})
        print(f"loop round {rnd} | {mode} island={rnd % ISLANDS} evaluated={s['evaluated']} charged={charged} "
              f"accepted={s['accepted']} trials={s['n_trials_total']}"
              f" {s['llamacpp_note'] or ''} {s['openrouter_note'] or ''}".rstrip(), flush=True)
    return {"stop": stop, "rounds": rounds, "trials_used": _load_state(state_path)["n_trials"] - start,
            "distinct_paper_ideas": distinct_paper_ideas(shadow_path, features, venue, kw.get("role", "overlay")),
            "openrouter_requests_today": _or_used(budget), "minutes": round((time.time() - t0) / 60, 1)}


def probe_venue_latency_ms(url: str = "https://api.exchange.coinbase.com/time", timeout_s: float = 3.0) -> float | None:
    """Measure median HTTP RTT (ms) to Coinbase Exchange so discovery knows its latency regime."""
    samples: list[float] = []
    for _ in range(2):
        req = urllib.request.Request(url, headers={"User-Agent": "PiQuant-AutoDiscover/1.0"}, method="GET")
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                resp.read(64)
            samples.append((time.perf_counter() - t0) * 1000.0)
        except (urllib.error.URLError, TimeoutError, OSError):
            continue
    if not samples:
        return None
    return round(float(np.median(samples)), 2)


def build_latency_profile(latency_ms: float | None, venue: str = "spot") -> dict[str, Any]:
    """Translate measured venue RTT into competitive horizon & turnover constraints."""
    bench_name = "Q42_dualspeed_60_40_carry_spot" if venue == "spot" else "Q42_dualspeed_60_40_carry"
    if venue == "wide":
        bench_name = ("the same trend book on 6 coin pairs (btc_* price inputs mean a pair's first coin, eth_* its second; "
                      "an idea must help on most pairs)")
    if latency_ms is None or latency_ms > 25.0:
        return {
            "measured_rtt_ms": latency_ms,
            "regime": "high_rtt_daily_swing",
            "compete_against": f"{bench_name} (daily/6h patient post-only Spot+Carry; NEVER sub-second HFT)",
            "max_daily_turnover": 0.35,
            "min_hold_days": 3.0,
        }
    return {
        "measured_rtt_ms": latency_ms,
        "regime": "low_rtt_intraday_or_daily",
        "compete_against": f"{bench_name} + 6h/hourly post-only maker",
        "max_daily_turnover": 0.65,
        "min_hold_days": 1.5,
    }


def _sanitize_expr(expr: str) -> str:
    """Strip trailing feedback annotations (' -> ...', '(reason: ...)') and surrounding quotes/backticks."""
    if not isinstance(expr, str) or len(expr) > 2000:  # the regexes below are quadratic on long whitespace runs
        return ""
    s = expr.strip().strip("`\"'")
    if s.startswith("expr="):
        s = s[len("expr="):].strip().strip("`\"'")
    s = re.sub(r"\s*->.*$", "", s)
    s = re.sub(r"\s*\(reason:.*$", "", s)
    s = s.strip().strip("`\"'").strip()
    while s.endswith(")") and s.count(")") > s.count("("):  # the local model often closes once too many
        s = s[:-1].rstrip()
    return s


def parse_llm_expressions(text: str) -> list[str]:
    """Extract candidate expression strings from LLM JSON or line-based output.

    Uses `json.JSONDecoder.raw_decode` scanning for `[` so trailing CLI banners
    or stats like `[ Prompt: 15.6 t/s | Generation: 3.2 t/s ]` never break JSON
    array extraction.
    """
    if not text:
        return []
    candidates: list[str] = []
    cleaned = text.strip()

    decoder = json.JSONDecoder()
    pos = 0
    while True:
        idx = cleaned.find("[", pos)
        if idx == -1:
            break
        try:
            parsed, end = decoder.raw_decode(cleaned, idx)
            if isinstance(parsed, list):
                extracted: list[str] = []
                for item in parsed:
                    if isinstance(item, str) and item.strip():
                        extracted.append(item.strip())
                    elif isinstance(item, dict) and isinstance(item.get("expr"), str):
                        extracted.append(item["expr"].strip())
                if extracted:
                    candidates.extend(extracted)
                    break
            pos = max(idx + 1, end)
        except json.JSONDecodeError:
            # Recover complete quoted elements if a JSON array was truncated at max_tokens
            if cleaned[idx : idx + 2] in ('["', '[\n', '[ '):
                recovered = [m.strip() for m in re.findall(r'"([^"\\]{6,280})"', cleaned[idx:]) if m.strip()]
                if recovered:
                    candidates.extend(recovered)
                    break
            pos = idx + 1

    if not candidates:
        skip_prefixes = (
            "#",
            "```",
            "Loading model",
            "build ",
            "model ",
            "ftype ",
            "modalities ",
            "using custom",
            "available commands",
            "/exit",
            "/regen",
            "/clear",
            "/read",
            "/glob",
            "Exiting",
            "[ Prompt:",
            "[Start thinking]",
            "> ",
            "▄",
            "█",
            "▀",
        )
        for line in cleaned.splitlines():
            s = line.strip()
            if not s or any(s.startswith(pfx) for pfx in skip_prefixes):
                continue
            s = re.sub(r"^[\-\*\d\.\)\s]+", "", s).strip()
            s = s.strip("`\"',")
            if s:
                candidates.append(s)

    seen: set[str] = set()
    out: list[str] = []
    for raw_expr in candidates:
        expr = _sanitize_expr(raw_expr)
        if expr and expr not in seen:
            seen.add(expr)
            out.append(expr)
    return out


def pick_focus(seed: int, k: int = 6, now: float | None = None) -> list[str]:
    """A different random group of inputs each hour, so a fixed seed still varies run to run."""
    rng = np.random.default_rng([seed, int(time.time() if now is None else now) // 3600])
    return [str(f) for f in rng.choice(ALLOWED_FEATURES, size=k, replace=False)]


# OpenEvolve-style search (github.com/codelion/openevolve, Apache-2.0, openevolve/database.py): a MAP-Elites grid
# keeps the best-scoring idea per cell (input family x size); each round draws a parent 70% from the best cells,
# 20% from any cell and 10% from any scored idea (its default exploitation/exploration ratios) and shows it with
# other elites, so the model mutates scored ideas instead of starting blind. Score: median purged-CV fold Sharpe
# on the locked discovery window (never the holdout). Skipped from OpenEvolve: islands, migration and diff edits
# (one-line formulas, six per run).
FAMILY_ORDER = ("positioning", "macro", "micro", "vol", "trend")  # ties go to the earlier, less trend-like family
FEATURE_FAMILY = {f: fam for fam, feats in (
    ("positioning", ("btc_fund_z20", "fund_spread_be", "funding_skew_z20", "stable_flow_21d", "alt_breadth_20d")),
    ("macro", ("qqq_ret21", "uup_ret21", "ust2y_chg_21d", "fed_rate_chg_91d")),
    ("micro", ("btc_signed_flow5", "btc_vpin_1m", "eth_vpin_1m", "pair_spread_z20", "btc_minus_eth_1d",
               "btc_minus_eth_5d")),
    ("vol", ("btc_vol20_ann", "eth_vol20_ann", "vol_ratio_5_20", "btc_vol_z20", "btc_rv_1m_ann", "btc_jump_ratio",
             "btc_vrp", "dvol_z20")),
    ("trend", ("btc_ret1", "btc_ret5", "btc_ret21", "eth_ret5", "eth_ret21", "btc_sma50_dist", "eth_sma50_dist")),
) for f in feats}
EVOLVE_EXPLOIT, EVOLVE_EXPLORE = 0.7, 0.2
EVOLVE_SINCE = "2026-12-30T19:30"  # UTC, PREREG89: older scores are for BTC/ETH alone and cannot be compared


def elite_cell(expr: str) -> tuple[str, int]:
    """MAP-Elites coordinates: the input family the expression uses most, and a size bin (0-2)."""
    counts = Counter(FEATURE_FAMILY[n] for n in re.findall(r"[a-z_][a-z0-9_]*", expr) if n in FEATURE_FAMILY)
    fam = max(FAMILY_ORDER, key=lambda f: (counts[f], -FAMILY_ORDER.index(f))) if counts else "none"
    return fam, min(len(expr) // 60, 2)


ISLANDS = 3  # as OpenEvolve: separate populations keep one family from taking over (the queue had 9 copies)


def _island(rec: dict[str, Any], expr: str) -> int:
    """A row's island: the one its round worked on, or (older rows) a stable hash of the formula."""
    isl = rec.get("island")
    return isl if isinstance(isl, int) else zlib.crc32(expr.encode()) % ISLANDS


def load_elites(log_path: str, island: int | None = None
                ) -> tuple[dict[tuple[str, int], tuple[float, str]], list[tuple[float, str]]]:
    """Best (score, expr) per MAP-Elites cell, and every scored idea, from the locked-window log (one island's
    rows when island is given)."""
    elites: dict[tuple[str, int], tuple[float, str]] = {}
    scored: list[tuple[float, str]] = []
    if not os.path.exists(log_path):
        return elites, scored
    with open(log_path, "r", encoding="utf-8") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            s = (rec.get("cv_summary") or {}).get("median_fold_sharpe")
            expr = _sanitize_expr(str(rec.get("expr", "")))
            if (not rec.get("holdout_locked") or str(rec.get("timestamp_utc", "")) < EVOLVE_SINCE
                    or not isinstance(s, (int, float)) or not np.isfinite(s) or not expr
                    or (island is not None and _island(rec, expr) != island)):
                continue
            scored.append((float(s), expr))
            cell = elite_cell(expr)
            if cell not in elites or s > elites[cell][0]:
                elites[cell] = (float(s), expr)
    return elites, scored


def _pick_parent(ranked: list[tuple[float, str]], scored: list[tuple[float, str]],
                 rng: np.random.Generator) -> tuple[float, str]:
    """OpenEvolve's split: 70% one of the 3 best cells, 20% any cell, 10% any scored idea."""
    r = rng.random()
    if r < EVOLVE_EXPLOIT:
        return ranked[int(rng.integers(min(3, len(ranked))))]
    if r < EVOLVE_EXPLOIT + EVOLVE_EXPLORE:
        return ranked[int(rng.integers(len(ranked)))]
    return scored[int(rng.integers(len(scored)))]


def _island_elites(log_path: str, island: int | None
                   ) -> tuple[dict[tuple[str, int], tuple[float, str]], list[tuple[float, str]]]:
    elites, scored = load_elites(log_path, island)
    return (elites, scored) if len(elites) >= 2 or island is None else load_elites(log_path)  # young island


def evolve_block(log_path: str, seed: int, now: float | None = None, n_inspire: int = 3,
                 island: int | None = None) -> str:
    """Prompt text with one parent to mutate and a few elites (top scores plus one from another family). With an
    island, the parent comes from it and the best of the next island joins the inspirations (ring migration)."""
    elites, scored = _island_elites(log_path, island)
    if not elites:
        return ""
    rng = np.random.default_rng([seed, int(time.time() if now is None else now) // 3600, 7])
    ranked = sorted(elites.values(), reverse=True)
    parent = _pick_parent(ranked, scored, rng)
    others = [e for e in ranked if e[1] != parent[1]]
    family = elite_cell(parent[1])[0]
    inspire = others[:n_inspire - 1] + [e for e in others[n_inspire - 1:] if elite_cell(e[1])[0] != family][:1]
    if island is not None:
        migrant = sorted(load_elites(log_path, (island + 1) % ISLANDS)[0].values(), reverse=True)[:1]
        inspire += [m for m in migrant if m not in inspire and m[1] != parent[1]]
    lines = "".join(f"\n- {e} (CV median Sharpe {s:+.2f})" for s, e in inspire)
    return (
        f"\nEvolve: make about half of your expressions mutations of this parent (swap one input, or change a "
        f"window, threshold or weight), each changed enough to be a new signal (correlation with it below 0.9). "
        f"A pass needs most cross-validation folds positive and must beat time-shifted copies of itself.\n"
        f"- parent: {parent[1]} (CV median Sharpe {parent[0]:+.2f})\nOther scored ideas to borrow from:{lines}"
    )


def mutate(expr: str, rng: np.random.Generator) -> str | None:
    """Code edit of an elite, written by OpenEvolve (research/quant_lab/oe_mutate, local Bonsai-27B, 40 rounds,
    2026-12-11): swap up to 3 inputs for ones from other non-trend families (at least one parent input stays),
    then maybe nudge one window by up to 5 days, flip one +/-, or swap ema/roll_mean. Its fitness used only the
    free gates (valid, not flat, not a copy or twin), never returns. On 20 seeds it never saw, 70% of children
    passed those gates and 94% were distinct, against 56% and 56% for the old one-input swap."""
    tree = ast.parse(expr, mode="eval")
    names = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id in FEATURE_FAMILY]
    if not names:
        return None
    for node in rng.choice(names, min(3, len(names) - 1), replace=False):
        fam = FEATURE_FAMILY[node.id]
        pool = [f for f, f2 in FEATURE_FAMILY.items() if f2 not in ("trend", fam) and f != node.id]
        if pool:
            node.id = pool[rng.integers(len(pool))]
    if rng.random() < .7:
        for n in ast.walk(tree):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                    and n.func.id in ("ema", "roll_mean") and len(n.args) >= 2
                    and isinstance(n.args[1], ast.Constant)):
                n.args[1] = ast.Constant(int(max(2, min(63, int(n.args[1].value) + rng.integers(-5, 6)))))
                break
    if rng.random() < .5:
        for n in ast.walk(tree):
            if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub)):
                n.op = ast.Sub() if isinstance(n.op, ast.Add) else ast.Add()
                break
    if rng.random() < .1:
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
                if n.func.id in ("ema", "roll_mean"):
                    n.func = ast.Name("roll_mean" if n.func.id == "ema" else "ema")
                break
    child = ast.unparse(tree)
    try:
        SafeAlphaEvaluator.validate(child)
    except UnsafeExpressionError:
        return None
    return child if child != expr else None


def mutate_elites(log_path: str, seed: int, n: int, now: float | None = None, island: int | None = None) -> list[str]:
    """Up to n distinct code mutations of elites, parents drawn as in evolve_block."""
    elites, scored = _island_elites(log_path, island)
    if not elites:
        return []
    rng = np.random.default_rng([seed, int(time.time() if now is None else now) // 3600, 11])
    ranked = sorted(elites.values(), reverse=True)
    out: dict[str, None] = {}
    for _ in range(8 * n):  # some parents have nothing to swap or repeat a child; give up after a few rounds
        if len(out) >= n:
            break
        m = mutate(_pick_parent(ranked, scored, rng)[1], rng)
        if m:
            out[m] = None
    return list(out)


def _novelty_rank(expr: str, features: pd.DataFrame, role: str, known: dict[str, np.ndarray]) -> float:
    """|corr| with the closest known signal (lower = more novel); -1 if it cannot be evaluated, so the gates
    reject it first, free."""
    try:
        return closest_twin(SafeAlphaEvaluator.evaluate(expr, features, role=role).to_numpy(), known)[1]
    except Exception:  # noqa: BLE001 - only orders the pool; the gates below report the error
        return -1.0


def _build_alpha_prompt(
    n_candidates: int,
    recent_feedback: list[str] | None = None,
    latency_profile: dict[str, Any] | None = None,
    focus: list[str] | None = None,
    evolve: str = "",
) -> str:
    fb_block = ""
    if recent_feedback:
        fb_block = "\nDo not resubmit these or close variants (recent rejects, and ideas already queued):\n- " + (
            "\n- ".join(recent_feedback[-10:])
        )

    lat_block = ""
    if latency_profile:
        rtt = latency_profile.get("measured_rtt_ms")
        rtt_txt = f"{rtt:.1f}ms" if isinstance(rtt, (int, float)) else "home-broadband (>25ms)"
        lat_block = (
            f"\nExecution latency context: measured venue RTT={rtt_txt}; compete strictly against "
            f"{latency_profile.get('compete_against')} with daily turnover <= {latency_profile.get('max_daily_turnover')} "
            f"(avg hold >= {latency_profile.get('min_hold_days')} days)."
        )

    return (
        f"Generate exactly {n_candidates} distinct quantitative crypto daily alpha overlay expressions "
        f"as a JSON array of strings.\n"
        f"Allowed feature names ONLY: {', '.join(ALLOWED_FEATURES)}.\n"
        f"Allowed functions ONLY: abs(x), tanh(x), sign(x), sigmoid(x), clip(x,lo,hi), "
        f"where(cond,a,b), min(a,b), max(a,b), ema(x,span), roll_mean(x,win).\n"
        f"Allowed operators: + - * / < <= > >= & | ~.\n"
        f"Example valid expressions (format only):\n"
        f"- 0.875 - 1.5 * clip(dvol_z20, 0.0, 2.0)\n"
        f"- 0.875 + 1.0 * tanh(ema(stable_flow_21d, 5)) - 2.0 * max(btc_vpin_1m - 0.5, 0.0)\n"
        f"The expression's value x sets the book's size to 0.40 + 0.85*sigmoid(x): x=0.875 keeps it at 1.00x, "
        f"x=0 cuts it to 0.825x, x=3 gives 1.21x, x=-3 gives 0.44x. Center it near 0.875 and move away only "
        f"when the inputs say so: an expression that sits near 0 just shrinks the book and fails the return "
        f"hurdle, and a constant shift earns nothing because only timing is scored.\n"
        f"Goal: low-turnover, fee-efficient daily overlay that sizes the book's position. The book already "
        f"trades BTC/ETH trend (moving averages, past returns), and a signal that mostly tracks trend is rejected "
        f"untested, so use information trend does not carry: flows, positioning, volatility structure, "
        f"cross-asset moves, microstructure. Keep expressions concise (<160 chars).\n"
        f"At least half of the returned expressions should incorporate orthogonal multi-modal features "
        f"(btc_vrp, dvol_z20, btc_fund_z20, fund_spread_be, stable_flow_21d, alt_breadth_20d, "
        f"btc_rv_1m_ann, btc_jump_ratio, btc_vpin_1m, qqq_ret21, uup_ret21) alongside trend/spread features. "
        f"Fed inputs: ust2y_chg_21d (the 2-year Treasury yield's change over ~a month, in points: negative when "
        f"markets price more Fed cuts) and fed_rate_chg_91d (the Fed target's change over 91 days: negative after cuts)."
        f"{lat_block}{fb_block}{evolve}\n"
        + (f"This round, build each expression mainly from these inputs: {', '.join(focus)}.\n" if focus else "")
        + f"Return ONLY a JSON array of {n_candidates} expression strings, nothing else."
    )


def generate_llamacpp_candidates(
    n_candidates: int,
    llama_bin: str = DEFAULT_LLAMA_BIN,
    llama_model: str = DEFAULT_LLAMA_MODEL,
    llama_threads: int = DEFAULT_LLAMA_THREADS,
    llama_url: str = DEFAULT_LLAMA_URL,
    recent_feedback: list[str] | None = None,
    latency_profile: dict[str, Any] | None = None,
    prompt_fn: PromptFn | None = None,
    timeout_s: float = 420.0,  # 141 s measured on the Pi with the evolve prompt; 180 s timed out on 2026-12-10
    max_tokens: int = 512,
    temperature: float = 0.2,
) -> tuple[list[str], str | None, str]:
    """Generate causal alpha expressions via native C++ `llama.cpp`.

    Tries OpenAI-compatible `llama-server` (`/v1/chat/completions`) when
    `llama_url` is provided, otherwise invokes `llama-cli` directly with
    Pi 5-safe thread/memory flags (`-t 3`, `--no-repack`, `--reasoning off`).

    Returns `(expressions, error_note, source_tag)`.
    """
    prompt = (prompt_fn or _build_alpha_prompt)(n_candidates, recent_feedback, latency_profile)
    sys_prompt = (
        "You are a quantitative crypto researcher. Output ONLY a valid JSON array "
        "of expression strings using ONLY the allowed features and functions."
    )

    server_err: str | None = None
    if llama_url:
        payload = json.dumps({
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }).encode("utf-8")
        url = llama_url.rstrip("/") + "/v1/chat/completions"
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            choices = body.get("choices") or []
            raw_text = ""
            if choices and isinstance(choices[0], dict):
                msg = choices[0].get("message") or {}
                raw_text = str(msg.get("content") or "")
            exprs = parse_llm_expressions(raw_text)
            if exprs:
                return exprs[:n_candidates], None, "llamacpp:server"
            server_err = "llama-server returned no parseable expressions"
        except REPLY_ERRORS as exc:
            server_err = f"llama-server unavailable ({exc})"

    # Direct native C++ `llama-cli` invocation
    bin_path = os.path.expanduser(llama_bin) if llama_bin else ""
    if bin_path and not os.path.isfile(bin_path):
        found = shutil.which(bin_path)
        bin_path = found or ""
    model_path = os.path.expanduser(llama_model) if llama_model else ""

    if not bin_path or not os.access(bin_path, os.X_OK):
        note = f"llama-cli unavailable ({llama_bin})"
        if server_err:
            note = f"{server_err}; {note}"
        return [], note, "llamacpp"
    if not model_path or not os.path.isfile(model_path):
        note = f"llama GGUF model not found ({llama_model})"
        if server_err:
            note = f"{server_err}; {note}"
        return [], note, "llamacpp"

    threads = max(1, int(llama_threads))
    n_predict = max(64, int(max_tokens), int(n_candidates) * 72)
    cmd = [
        bin_path,
        "-m", model_path,
        "-t", str(threads),
        "-c", "4096",  # the prompt alone reached 1701 tokens on 2026-12-08; 1.7B model, Pi has 7 GB free
        "-n", str(n_predict),
        "--temp", str(temperature),
        "--top-k", "50",
        "--repeat-penalty", "1.1",
        "--reasoning", "off",
        "--no-repack",
        "-st",
        "--no-display-prompt",
        "--simple-io",
        "-sys", sys_prompt,
        "-p", prompt,
    ]
    model_tag = f"llamacpp:{os.path.basename(model_path)}"
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout_s, check=False)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return [], f"llama-cli execution failed ({exc})", model_tag

    if proc.returncode != 0:
        err_tail = (proc.stderr or proc.stdout or "").strip().splitlines()
        tail_msg = err_tail[-1] if err_tail else f"exit={proc.returncode}"
        return [], f"llama-cli exited {proc.returncode}: {tail_msg}", model_tag

    if "exceeds the available context size" in proc.stdout + proc.stderr:
        return [], "llama-cli prompt too long for its context", model_tag
    exprs = parse_llm_expressions(proc.stdout)
    if not exprs:
        return [], "llama-cli returned no parseable expressions", model_tag
    return exprs[:n_candidates], None, model_tag


def generate_ollama_candidates(
    n_candidates: int,
    ollama_url: str = "http://127.0.0.1:11434",
    model: str = "lfm2.5",
    recent_feedback: list[str] | None = None,
    latency_profile: dict[str, Any] | None = None,
    prompt_fn: PromptFn | None = None,
    timeout_s: float = 25.0,
) -> tuple[list[str], str | None]:
    """Query local Ollama `/api/generate` for novel causal alpha expressions."""
    prompt = (prompt_fn or _build_alpha_prompt)(n_candidates, recent_feedback, latency_profile)

    payload = json.dumps({
        "model": model,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0.4},
    }).encode("utf-8")

    url = ollama_url.rstrip("/") + "/api/generate"
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        raw_text = body.get("response", "")
        exprs = parse_llm_expressions(raw_text)
        return exprs[:n_candidates], None
    except REPLY_ERRORS as exc:
        return [], f"ollama unavailable ({exc})"


DEFAULT_OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_OPENROUTER_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"  # Muse Ember free period ended; fallback is openrouter/free
DEFAULT_OPENROUTER_REASONING = "high"
# When Nemotron 3 Ultra is temporarily down or quota-limited, fall back to any available free model.
OR_DAILY_CAP = 900  # the owner has 1000 free-model requests a UTC day (2026-12-12); 100 kept for hand runs
OR_MIN_GAP_S = 4.0  # free tier: 20 requests a minute


def _or_spend(path: str | None, all_left: bool = False) -> bool:
    """Take one request from today's OpenRouter budget (or, after a 429, all of it). False when none is left.
    Spaces requests OR_MIN_GAP_S apart. No path, no budget (tests, hand runs)."""
    if not path:
        return True
    day = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    try:
        b = _or_read(path)
    except Exception:  # _or_read already handles OSError/ValueError; never let spend crash the loop
        b = None
    if b is None:  # damaged: count today as spent, so the owner's 1000 free requests are never overrun
        _save_json(path, {"day": day, "used": OR_DAILY_CAP, "last": time.time()})
        return False
    used = b.get("used", 0) if b.get("day") == day else 0
    if used >= OR_DAILY_CAP:
        return False
    time.sleep(max(0.0, OR_MIN_GAP_S - (time.time() - float(b.get("last", 0.0)))))
    _save_json(path, {"day": day, "used": OR_DAILY_CAP if all_left else used + 1, "last": time.time()})
    return True


OPENROUTER_FALLBACKS = ("openrouter/free",)
DEFAULT_OPENROUTER_ENV_PATH = os.path.expanduser("~/.config/piquant/openrouter.env")


def _load_openrouter_key(api_key: str | None = None, env_path: str | None = None) -> str:
    """Resolve OpenRouter API key from explicit arg, env var, or chmod-600 openrouter.env."""
    if api_key and api_key.strip():
        return api_key.strip()
    env_val = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if env_val:
        return env_val
    path = os.path.expanduser(env_path or DEFAULT_OPENROUTER_ENV_PATH)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                for raw_line in fh:
                    line = raw_line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    if k.strip() == "OPENROUTER_API_KEY":
                        return v.strip().strip('"').strip("'")
        except OSError:
            return ""
    return ""


def generate_openrouter_candidates(
    n_candidates: int,
    api_key: str | None = None,
    model: str = DEFAULT_OPENROUTER_MODEL,
    openrouter_url: str = DEFAULT_OPENROUTER_URL,
    recent_feedback: list[str] | None = None,
    latency_profile: dict[str, Any] | None = None,
    prompt_fn: PromptFn | None = None,
    timeout_s: float = 240.0,  # high reasoning effort can think for a few minutes
    reasoning: str = DEFAULT_OPENROUTER_REASONING,
    budget_path: str | None = None,
) -> tuple[list[str], str | None]:
    """Query OpenRouter chat-completions (supports `:free` models) for MFT/LFT alpha expressions."""
    if not (model.endswith(":free") or model == "openrouter/free"):  # paper project: never a paid model
        return [], f"refused non-free OpenRouter model {model}"
    key = _load_openrouter_key(api_key=api_key)
    if not key:
        return [], "OPENROUTER_API_KEY not set"

    prompt = (prompt_fn or _build_alpha_prompt)(n_candidates, recent_feedback, latency_profile)
    payload = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a quantitative researcher outputting only causal alpha formulas."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.4,
        "reasoning": {"effort": reasoning},
        "provider": {"max_price": {"prompt": 0, "completion": 0}},  # a $0 cap, as in scripts/alpha_loop.py
    }).encode("utf-8")

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {key}",
        "HTTP-Referer": "https://github.com/everett6/piquant-live",
        "X-Title": "PiQuant Alpha Discovery",
    }
    req = urllib.request.Request(openrouter_url, data=payload, headers=headers, method="POST")
    note = ""
    for _ in range(2):  # free endpoints drop calls under load, so one retry often helps
        if not _or_spend(budget_path):
            return [], f"daily OpenRouter budget ({OR_DAILY_CAP} requests) spent"
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            choices = body.get("choices") or []
            choice = choices[0] if choices and isinstance(choices[0], dict) else {}
            raw_text = str((choice.get("message") or {}).get("content") or "")
        except urllib.error.HTTPError as exc:
            if exc.code == 429:  # a retry only burns another request
                try:
                    body_txt = exc.read().decode("utf-8", "replace")[:300]
                except Exception:  # noqa: BLE001
                    body_txt = ""
                if "per-day" in body_txt or "per day" in body_txt:  # the account's daily free quota, all models
                    _or_spend(budget_path, all_left=True)
                    return [], f"openrouter daily quota used up (429): {exc.reason}"
                return [], f"openrouter rate limited (429): {exc.reason}"  # this model's provider is busy
            note = f"openrouter unavailable ({exc})".replace(key, "***")
            continue
        except REPLY_ERRORS as exc:  # a key with a stray newline lands in http.client's error text
            note = f"openrouter unavailable ({exc})".replace(key, "***")
            continue
        exprs = parse_llm_expressions(raw_text)
        if exprs:
            return exprs[:n_candidates], None
        note = (f"openrouter reply had no formulas (model={body.get('model')}, "
                f"finish={choice.get('finish_reason')}, chars={len(raw_text)}, error={body.get('error')})")
    return [], note


def generate_symbolic_candidates(n_candidates: int, seed: int = 42) -> list[str]:
    """Deterministic symbolic alpha generator over ALLOWED_FEATURES & ALLOWED_FUNCS."""
    rng = np.random.default_rng(seed)

    curated_templates = [
        "ema(btc_sma50_dist, 10) * 3.0 - max(vol_ratio_5_20 - 1.2, 0.0) * 1.5",
        "tanh(ema(btc_ret21, 5) * 4.0) - clip(btc_vol20_ann - 0.75, 0.0, 1.0) * 2.0",
        "where(vol_ratio_5_20 < 1.35, ema(btc_sma50_dist + eth_sma50_dist, 7) * 2.5, -1.0)",
        "ema(btc_signed_flow5, 10) * 2.0 + tanh(btc_sma50_dist * 4.0) - 0.8 * max(eth_vol20_ann - 0.85, 0.0)",
        "clip(ema(btc_ret21 + eth_ret21, 10) * 2.5, -2.0, 2.0) - 0.6 * abs(pair_spread_z20)",
        "roll_mean(btc_sma50_dist, 14) * 3.5 - 1.2 * max(vol_ratio_5_20 - 1.15, 0.0)",
        "tanh((btc_sma50_dist + 0.5 * eth_sma50_dist) * 3.0) + 0.4 * ema(btc_vol_z20, 10)",
        "where(btc_vol20_ann < 0.80, 0.8 + tanh(btc_ret21 * 3.0), -0.6 * vol_ratio_5_20)",
        "ema(btc_ret5, 10) * 4.0 + ema(btc_sma50_dist, 20) * 2.0 - max(btc_vol20_ann - 0.70, 0.0) * 1.5",
        "tanh(ema(btc_minus_eth_5d, 10) * 3.0) + 1.5 * tanh(btc_sma50_dist * 3.0)",
        "clip(roll_mean(btc_signed_flow5, 15) * 3.0 + ema(btc_ret21, 12) * 3.0, -2.0, 2.0)",
        "where(btc_sma50_dist > 0.0, 1.0 - max(vol_ratio_5_20 - 1.25, 0.0), -0.5 - abs(btc_ret5) * 3.0)",
    ]

    out: list[str] = []
    seen: set[str] = set()
    perm = rng.permutation(len(curated_templates))
    for i in perm:
        expr = curated_templates[int(i)]
        if expr not in seen:
            seen.add(expr)
            out.append(expr)
        if len(out) >= n_candidates:
            return out

    # Synthesize additional random low-turnover combinations if n_candidates > len(curated_templates)
    trend_feats = ("btc_sma50_dist", "eth_sma50_dist", "btc_ret21", "eth_ret21", "btc_signed_flow5")
    risk_feats = ("vol_ratio_5_20", "btc_vol20_ann", "eth_vol20_ann", "pair_spread_z20")
    attempts = 0
    while len(out) < n_candidates and attempts < n_candidates * 10:
        attempts += 1
        tf = str(rng.choice(trend_feats))
        rf = str(rng.choice(risk_feats))
        span = int(rng.choice([5, 10, 15, 21, 30]))
        w1 = round(float(rng.uniform(1.0, 4.0)), 2)
        w2 = round(float(rng.uniform(0.5, 2.0)), 2)
        thr = round(float(rng.uniform(0.6, 1.4)), 2)
        expr = f"tanh(ema({tf}, {span}) * {w1}) - {w2} * max(abs({rf}) - {thr}, 0.0)"
        if expr not in seen:
            seen.add(expr)
            out.append(expr)
    return out


def _load_state(state_path: str) -> dict[str, Any]:
    if os.path.exists(state_path):
        try:
            with open(state_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            data = None  # truncated/torn state: fall through to the log guard below, not a traceback
        if isinstance(data, dict) and isinstance(data.get("n_trials"), int):
            data["n_trials"] += max(0, INITIAL_TRIALS - data.get("registered_trials", 810))  # 810: the old seed
            data["registered_trials"] = INITIAL_TRIALS
            return data
    log = os.path.join(os.path.dirname(os.path.abspath(state_path)), os.path.basename(DEFAULT_LOG_PATH))
    if os.path.exists(log) and os.path.getsize(log) > 0:  # restarting at INITIAL_TRIALS would lower the pass bar
        raise SystemExit(f"{state_path} is missing or holds no trial count, but {log} has trials: restore the "
                         "state file from a backup before running")
    return {"n_trials": INITIAL_TRIALS, "registered_trials": INITIAL_TRIALS, "runs": 0, "accepted": 0, "rejected": 0}


def _save_json(path: str, payload: Any) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
        fh.flush()
        os.fsync(fh.fileno())  # else a power cut after the rename can leave an empty file
    os.replace(tmp, path)


def _append_jsonl(path: str, record: dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "a+b") as fh:
        if fh.tell():
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":  # torn last line (power cut): do not glue this record onto it
                fh.write(b"\n")
        fh.write((json.dumps(record) + "\n").encode())


# Signals this correlated with a queued idea are the same idea with tweaked numbers (17 queued on the Pi on 2026-12-08
# were 7 distinct ideas at this cut).
NOVELTY_MAX_CORR = 0.90
FLAT_MIN_STD = 0.01  # size std on the window; 7 of 83 ideas charged on the Pi moved less (all failed), a trial each
CV_SHIFTS = 39  # shifted copies per passing overlay: p = (1 + copies at least as good) / 40, pass at p <= 0.05
SHIFT_MIN_BARS = 60
QUEUE_TWIN_MAX_CORR = 0.70  # vs ideas in the paper queue: its 9 ideas on 2026-12-10 were one (pairwise 0.80-0.99)
TREND_MAX_CORR = 0.70  # |corr| with the book's trend position; on the Pi's log 23% of tested ideas were above it


def _book_trend(btc: pd.DataFrame, eth: pd.DataFrame) -> pd.Series:
    """Q42's trend position (mean of the BTC and ETH dual-speed 1x positions) on synthetic candles."""
    import strategies35 as S35
    import strategies40 as S40

    return pd.Series(sum(0.25 * (np.asarray(S35.coherence_positions(d, lev=1.0)) +
                                 np.asarray(S40.r3_fastexit_qd_positions(d, lev=1.0))) for d in (btc, eth)), index=btc.index)


def closest_twin(sig: np.ndarray, queued: dict[str, np.ndarray]) -> tuple[str, float]:
    """The queued expression whose signal is most correlated with sig, and that |correlation|. Two flat signals
    count as identical; a flat signal against a moving one as unrelated."""
    best, rho = "", 0.0
    a = np.asarray(sig, dtype=float)
    for expr, b in queued.items():
        flat_a, flat_b = a.std() < 1e-12, b.std() < 1e-12
        r = float(flat_a and flat_b) if flat_a or flat_b else abs(float(np.corrcoef(a, b)[0, 1]))
        if r > rho:
            best, rho = expr, r
    return best, rho


def free_gate(expr: str, features: pd.DataFrame, queued_sigs: dict[str, np.ndarray],
              paper_sigs: dict[str, np.ndarray], trend_arr: np.ndarray,
              role: str = "overlay") -> tuple[str, pd.Series | None]:
    """The gates that cost no trial, in the nightly loop's order: (reject reason or '', the signal if computed).
    One copy, so the OpenEvolve harnesses score ideas by the loop's own rules."""
    try:  # Gate 1: AST safety
        SafeAlphaEvaluator.validate(expr)
    except UnsafeExpressionError as exc:
        return f"AST_GATE: {exc}", None
    ok_causal, causal_msg = check_causality_sandbox(expr, role=role)  # Gate 2: synthetic future-shock test
    if not ok_causal:
        return f"CAUSALITY_GATE: {causal_msg}", None
    # Gate 2b: novelty, on the signal alone, before any return is seen
    sig = SafeAlphaEvaluator.evaluate(expr, features, role=role)
    spread = float(sig.std())
    if not spread >= FLAT_MIN_STD:  # a flat line has nothing to time, and its NaN correlations pass the gates below
        return f"FLAT_GATE: size std {spread:.4f} < {FLAT_MIN_STD}, nothing to time (check input scales)", sig
    twin, rho = closest_twin(sig.to_numpy(), queued_sigs)
    if rho >= NOVELTY_MAX_CORR:
        return f"NOVELTY_GATE: signal corr {rho:.3f} with tested {twin[:80]}", sig
    twin_q, rho_q = closest_twin(sig.to_numpy(), paper_sigs)  # a variant of a paper-tested idea adds nothing
    if rho_q >= QUEUE_TWIN_MAX_CORR:
        return f"QUEUE_TWIN_GATE: signal corr {rho_q:.3f} with paper-queued {twin_q[:80]}", sig
    # Gate 2c: the book already trades trend; an idea that mostly copies it would spend a trial on nothing new
    _, rho_t = closest_twin(sig.fillna(1.0 if role == "overlay" else 0.0).to_numpy(), {"trend": trend_arr})
    if rho_t >= TREND_MAX_CORR:
        return f"TREND_TWIN_GATE: signal corr {rho_t:.3f} with the book's trend position", sig
    return "", sig


def _tested_keys(log_path: str) -> dict[tuple[str, str, str], bool]:
    """(expr, venue, role) of every idea already logged on the locked window -> whether it was charged a trial.

    A repeat gives the same answer: gates only get stricter and DSR only rises with the trial count, so a past
    reject cannot pass on a retest.
    """
    keys: dict[tuple[str, str, str], bool] = {}
    if not os.path.exists(log_path):
        return keys
    with open(log_path, "r", encoding="utf-8") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if rec.get("holdout_locked") and rec.get("expr"):
                key = (_sanitize_expr(str(rec["expr"])) or str(rec["expr"]), str(rec.get("venue", "futures")),
                       str(rec.get("role", "overlay")))
                charged = bool(rec.get("accepted")) or str(rec.get("reject_reason", "")).startswith(
                    ("PURGED_CV_GATE", "FULL_GATE", "UNTRADED_GATE"))
                keys[key] = keys.get(key, False) or charged
    return keys


def _load_recent_feedback(log_path: str, limit: int = 5) -> list[str]:
    if limit <= 0 or not os.path.exists(log_path):
        return []
    lines: list[str] = []
    with open(log_path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                if rec.get("accepted") or not rec.get("holdout_locked"):  # older reasons quote holdout results
                    continue
                reason = str(rec.get("reject_reason") or "failed").strip()
                if reason.startswith(("AST_GATE", "UNTRADED_GATE")):  # the untraded test stays unseen, or it is fit
                    continue
                expr_clean = _sanitize_expr(str(rec.get("expr", "")))
                if not expr_clean:
                    continue
                short_reason = reason.replace("->", ":").strip()
                if len(short_reason) > 160:
                    short_reason = short_reason[:157].rstrip() + "..."
                lines.append(f'expr="{expr_clean}" (reason: {short_reason})')
            except json.JSONDecodeError:
                continue
    return lines[-limit:]


@dataclass
class CandidateResult:
    expr: str
    source: str
    role: str
    n_trials_at_eval: int
    accepted: bool
    reject_reason: str
    venue: str = "futures"
    cv_summary: dict[str, Any] | None = None
    base_metrics: dict[str, Any] | None = None
    stress_metrics: dict[str, Any] | None = None
    spot_metrics: dict[str, Any] | None = None
    timestamp_utc: str = ""
    holdout_locked: bool = True
    untraded_cv: dict[str, Any] | None = None


def _evaluate_synthetic_full(
    btc: pd.DataFrame,
    eth: pd.DataFrame,
    signal: pd.Series,
    role: str,
    n_trials: int,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Lightweight synthetic full-gate evaluator for `--dry-run-synth` and unit tests."""
    import lab

    idx = btc.index
    rb = btc["c"].pct_change().fillna(0.0).to_numpy(dtype=float)
    re = eth["c"].reindex(idx).ffill().pct_change().fillna(0.0).to_numpy(dtype=float)
    sig = signal.reindex(idx).fillna(0.0).to_numpy(dtype=float)
    w = np.clip(0.5 * sig, 0.0, 1.0)
    held = np.roll(w, 1)
    held[0] = 0.0
    prev = np.roll(held, 1)
    prev[0] = 0.0
    turn = 2.0 * np.abs(held - prev)

    def _sim(taker_bps: float, slip_bps: float) -> dict[str, Any]:
        cost = (taker_bps + slip_bps) * 1e-4
        r = pd.Series(held * (rb + re) - turn * cost, index=idx)
        eq = (1.0 + r).cumprod()
        dd = eq / eq.cummax() - 1.0
        n_mo = max(1.0, len(r) / 30.4375)
        geo_mo = float(((eq.iloc[-1] ** (1.0 / n_mo)) - 1.0) * 100.0)
        std = float(r.std(ddof=1))
        sharpe = float((r.mean() / std) * np.sqrt(365.0)) if std > 1e-12 else 0.0
        max_dd = float(dd.min() * 100.0)
        mean_dd = float((-dd).mean() * 100.0)
        ann = ((1.0 + geo_mo / 100.0) ** 12 - 1.0) * 100.0
        calmar = float(ann / abs(max_dd)) if abs(max_dd) > 1e-9 else 0.0
        dsr = float(lab.deflated_sharpe(r, n_trials))
        return {
            "geo_monthly_pct": round(geo_mo, 4),
            "annualized_pct": round(ann, 2),
            "sharpe": round(sharpe, 4),
            "calmar": round(calmar, 4),
            "max_dd_pct": round(max_dd, 4),
            "mean_dd_pct": round(mean_dd, 4),
            "deflated_sharpe": round(dsr, 4),
        }

    return _sim(5.0, 10.0), _sim(10.0, 20.0), _sim(2.0, 5.0)


def _check_full_gates(
    base: dict[str, Any],
    stress: dict[str, Any],
    spot: dict[str, Any] | None = None,
    venue: str = "futures",
    cv_summary: dict[str, Any] | None = None,
    latency_profile: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    if venue == "futures":
        target = base
        min_dsr = BENCHMARK_DSR
        min_max_dd = BENCHMARK_MAX_DD_PCT
        max_mean_dd = BENCHMARK_MEAN_DD_PCT
        min_geo_mo = BENCHMARK_GEO_MO_PCT
        min_sharpe = BENCHMARK_SHARPE
        min_calmar = BENCHMARK_CALMAR
    elif venue == "spot":
        target = spot if spot is not None else base
        min_dsr = SPOT_BENCHMARK_DSR
        min_max_dd = SPOT_BENCHMARK_MAX_DD_PCT
        max_mean_dd = SPOT_BENCHMARK_MEAN_DD_PCT
        min_geo_mo = SPOT_BENCHMARK_GEO_MO_PCT
        min_sharpe = SPOT_BENCHMARK_SHARPE
        min_calmar = SPOT_BENCHMARK_CALMAR
    else:
        raise ValueError(f"unknown venue: {venue}")

    reasons: list[str] = []
    bad = [k for k in ("deflated_sharpe", "max_dd_pct", "mean_dd_pct", "geo_monthly_pct", "sharpe", "calmar")
           if not np.isfinite(float(target.get(k, np.nan)))] + (
        [] if np.isfinite(float(stress.get("geo_monthly_pct", np.nan))) else ["stress geo_monthly_pct"])
    if bad:  # every hurdle below is a '<' test, and NaN < x is False: a NaN metric would pass them all
        reasons.append(f"non-finite {', '.join(bad)}")
    if float(target.get("deflated_sharpe", 0.0)) < min_dsr:
        reasons.append(f"DSR {target.get('deflated_sharpe')} < {min_dsr}")
    if float(target.get("max_dd_pct", -100.0)) < min_max_dd:
        reasons.append(f"MaxDD {target.get('max_dd_pct')}% < {min_max_dd}%")
    if float(target.get("mean_dd_pct", 100.0)) > max_mean_dd:
        reasons.append(f"MeanDD {target.get('mean_dd_pct')}% > {max_mean_dd}%")
    if float(target.get("geo_monthly_pct", -100.0)) < min_geo_mo:
        reasons.append(f"Geo/mo {target.get('geo_monthly_pct')}% < {min_geo_mo}%")
    if float(target.get("sharpe", 0.0)) <= min_sharpe:
        reasons.append(f"Sharpe {target.get('sharpe')} <= {min_sharpe}")
    if float(target.get("calmar", 0.0)) <= min_calmar:
        reasons.append(f"Calmar {target.get('calmar')} <= {min_calmar}")
    if float(stress.get("geo_monthly_pct", -100.0)) <= 0.0:
        reasons.append(f"stress geo/mo {stress.get('geo_monthly_pct')} <= 0")
    if cv_summary and latency_profile:
        turn = float(cv_summary.get("mean_daily_turnover", 0.0))
        max_turn = float(latency_profile.get("max_daily_turnover", 0.35))
        if turn > max_turn:
            reasons.append(f"turnover {turn:.4f} > latency cap {max_turn:.2f}")
    if reasons:
        return False, "; ".join(reasons)
    return True, "PASS"


def _load_daily_candles(product: str, lab_mod: Any, daily_csv_dir: str | None = None,
                        until: pd.Timestamp | None = lab.DISCOVERY_END) -> pd.DataFrame:
    """Load 1D OHLCV candles from a lightweight daily CSV cache (Pi 5 friendly,
    no pyarrow required) if available, otherwise fall back to `lab.load_candles`.
    Cut before `until`: holdout A stays out unless until=None (forward paper scripts only)."""
    candidates: list[str] = []
    if daily_csv_dir:
        candidates.append(os.path.join(os.path.expanduser(daily_csv_dir), f"{product}_1D.csv"))
    candidates.append(os.path.expanduser(f"~/piquant-collect/daily_csv/{product}_1D.csv"))
    for path in candidates:
        if os.path.exists(path):
            df = pd.read_csv(path, index_col=0, parse_dates=True)
            if df.index.tz is None:
                df.index = df.index.tz_localize("UTC")
            else:
                df.index = df.index.tz_convert("UTC")
            df = df[["o", "h", "l", "c", "v"]].astype("float64").dropna()
            return df if until is None else df[df.index < until]
    return lab_mod.resample(lab_mod.load_candles(product=product, since=None, until=until), "1D")


def pair_book(a: pd.DataFrame, b: pd.DataFrame, mm_df: pd.DataFrame, idx: pd.DatetimeIndex) -> dict[str, Any]:
    """Candles, formula inputs and base trend positions on idx with coin a in BTC's place and coin b in ETH's."""
    import strategies35 as S35
    import strategies40 as S40

    pf = FS.build_unified_features(a, b.reindex(a.index).ffill(), multimodal=mm_df)
    pf["funding_skew_z20"] = compute_funding_skew_z20(pf["fund_spread_be"])
    return {
        "btc": a.reindex(idx).ffill(),
        "eth": b.reindex(idx).ffill(),
        "features": pf.reindex(idx),
        "base": [(0.5 * (pd.Series(S35.coherence_positions(df, lev=1.0), index=df.index)
                         + pd.Series(S40.r3_fastexit_qd_positions(df, lev=1.0), index=df.index))
                  ).reindex(idx).fillna(0.0) for df in (a, b)],
    }


def _load_real_market_context(daily_csv_dir: str | None = None) -> dict[str, Any]:
    """Load real 2020-2026 BTC/ETH candles, funding, DTB3, and Q42 base sleeves."""
    import lab
    import strategies5 as S5
    import strategies19 as S19
    import strategies35 as S35
    import strategies36 as S36
    import strategies40 as S40
    import strategies42 as S42
    from run_round7 import cut
    from run_round19 import END, START, load_funding
    from run_round33 import DTB3, W0, W1
    from run_round36 import extended_metrics

    # Holdout lock: Period A (2025-07 on) is cut off here, before any feature, gate or LLM feedback can see it.
    full = {c: df[df.index < lab.DISCOVERY_END] for c, df in (
        (c, _load_daily_candles(f"{c}-USD", lab, daily_csv_dir=daily_csv_dir)) for c in ("BTC", "ETH"))}
    d = {c: full[c][(full[c].index >= START) & (full[c].index < END)] for c in ("BTC", "ETH")}
    btc_sub, eth_sub = d["BTC"], d["ETH"]
    eth_aligned = eth_sub.reindex(btc_sub.index).ffill()

    # Compute base Q42 dual-speed (50% QD + 50% R3) on full history before slicing
    qd_full = {c: pd.Series(S35.coherence_positions(full[c], lev=1.0), index=full[c].index) for c in ("BTC", "ETH")}
    r3_full = {c: pd.Series(S40.r3_fastexit_qd_positions(full[c], lev=1.0), index=full[c].index) for c in ("BTC", "ETH")}
    dual_1x = {
        c: (0.5 * (qd_full[c] + r3_full[c])).reindex(btc_sub.index).fillna(0.0)
        for c in ("BTC", "ETH")
    }

    # Auto-load multimodal daily CSV and pass into build_unified_features
    import multimodal_features as MF
    multimodal_path = os.path.join(os.path.expanduser(daily_csv_dir or '~/piquant-collect/daily_csv'), 'multimodal_1D.csv')
    mm_df = MF.load_multimodal_csv(multimodal_path)

    # Build unified causal features on full history then slice to avoid edge warm-up distortion
    full_eth_aligned = full["ETH"].reindex(full["BTC"].index).ffill()
    features_full = FS.build_unified_features(full["BTC"], full_eth_aligned, multimodal=mm_df)
    features_full["funding_skew_z20"] = compute_funding_skew_z20(features_full["fund_spread_be"])
    features_sub = features_full.reindex(btc_sub.index)

    f = {c: load_funding(f"{c}USDT") for c in ("BTC", "ETH")}
    raw = pd.read_csv(DTB3, parse_dates=["date"])
    rate = pd.Series(raw["rate"].to_numpy(dtype=float), index=raw["date"].dt.tz_localize("UTC")).dropna()
    reg = S5.regime_months(S5.complete_months(cut(btc_sub["c"].pct_change().fillna(0), W0, W1)))

    c1_base = S19.portfolio([S19.coin_returns(d[c], f[c], "C1", S19.BASE) for c in ("BTC", "ETH")]).reindex(
        btc_sub.index
    ).fillna(0.0)
    c1_stress = S19.portfolio([S19.coin_returns(d[c], f[c], "C1", S19.STRESS) for c in ("BTC", "ETH")]).reindex(
        btc_sub.index
    ).fillna(0.0)

    # Untraded-coin test: the same formula with each pair's first coin in BTC's place and its second in ETH's.
    # The committed files end 2025-06-30, so they cannot hold holdout days.
    def _pair(*pr: str) -> dict[str, Any]:
        return pair_book(*(_load_daily_candles(f"{c}-USD", lab, daily_csv_dir=UNTRADED_DIR) for c in pr), mm_df, btc_sub.index)

    untraded = None
    if all(os.path.exists(os.path.join(UNTRADED_DIR, f"{c}-USD_1D.csv")) for pr in UNTRADED for c in pr):
        untraded = {"/".join(pr): _pair(*pr) for pr in UNTRADED}
    wide = None
    if untraded and all(os.path.exists(os.path.join(UNTRADED_DIR, f"{c}-USD_1D.csv")) for c in WIDE_ALTS):
        wide = {"BTC/ETH": {"btc": btc_sub, "eth": eth_aligned, "features": features_sub,
                            "base": [dual_1x["BTC"], dual_1x["ETH"]]}}
        wide.update({k: untraded.get(k) or _pair(*k.split("/")) for k in ("/".join(pr) for pr in WIDE_PAIRS[1:])})

    return {
        "untraded": untraded,
        "wide": wide,
        "btc": btc_sub,
        "eth": eth_aligned,
        "features": features_sub,
        "dual_1x": dual_1x,
        "c1_base": c1_base,
        "c1_stress": c1_stress,
        "rate": rate,
        "reg": reg,
        "lab": lab,
        "S36": S36,
        "S42": S42,
        "extended_metrics": extended_metrics,
    }


def _evaluate_real_full(
    ctx: dict[str, Any],
    signal: pd.Series,
    role: str,
    n_trials: int,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    lab = ctx["lab"]
    S36 = ctx["S36"]
    S42 = ctx["S42"]
    extended_metrics = ctx["extended_metrics"]
    btc_sub = ctx["btc"]
    eth_sub = ctx["eth"]
    reg = ctx["reg"]
    rate = ctx["rate"]

    if role == "overlay":
        pos_b = ctx["dual_1x"]["BTC"] * signal.reindex(btc_sub.index).fillna(1.0)
        pos_e = ctx["dual_1x"]["ETH"] * signal.reindex(btc_sub.index).fillna(1.0)
        trend_share, carry_share = 0.60, 0.40
    else:
        pos_b = signal.reindex(btc_sub.index).fillna(0.0)
        pos_e = signal.reindex(btc_sub.index).fillna(0.0)
        trend_share, carry_share = 0.60, 0.40

    def _run(c1_ret: pd.Series, cost_cfg: Any) -> dict[str, Any]:
        rv, mv, _ = S36.simulate_qd_carry_portfolio(
            btc_sub, eth_sub, pos_b, pos_e, c1_ret, rate,
            trend_share=trend_share, carry_share=carry_share,
            taker_bps=cost_cfg.taker_bps, slip_bps=cost_cfg.slip_bps,
            funding_bps_h=cost_cfg.funding_bps_h,
            use_taper=True, dd_start=0.06, dd_full=0.20, dd_floor=0.40,
        )
        m = extended_metrics(rv, reg)
        m.pop("A_geo_monthly_pct", None)  # NaN: no holdout data here
        m["annualized_pct"] = round(((1.0 + m["geo_monthly_pct"] / 100.0) ** 12 - 1.0) * 100.0, 2)
        m["deflated_sharpe"] = round(float(lab.deflated_sharpe(rv, n_trials)), 4)
        m["mean_taper_mult"] = round(float(mv.mean()), 4)
        m.update(S42.drawdown_diagnostics(rv))
        return m

    base_m = _run(ctx["c1_base"], lab.US_FUTURES)
    stress_m = _run(ctx["c1_stress"], lab.US_FUTURES_STRESS)
    spot_m = _run(ctx["c1_base"], lab.US_SPOT)
    return base_m, stress_m, spot_m


def generate_candidates(
    n_candidates: int,
    mode: str = "auto",
    dry_run_synth: bool = False,
    llama_bin: str = DEFAULT_LLAMA_BIN,
    llama_model: str = DEFAULT_LLAMA_MODEL,
    llama_threads: int = DEFAULT_LLAMA_THREADS,
    llama_url: str = DEFAULT_LLAMA_URL,
    ollama_url: str = "http://127.0.0.1:11434",
    openrouter_model: str = DEFAULT_OPENROUTER_MODEL,
    openrouter_url: str = DEFAULT_OPENROUTER_URL,
    model: str = "lfm2.5",
    seed: int = 42,
    recent_feedback: list[str] | None = None,
    latency_profile: dict[str, Any] | None = None,
    prompt_fn: PromptFn | None = None,
    symbolic_fn: Callable[[int, int], list[str]] | None = None,
    or_budget_path: str | None = None,
) -> tuple[list[tuple[str, str]], dict[str, str | None]]:
    """Candidate cascade: llama.cpp -> OpenRouter -> Ollama -> deterministic symbolic.

    Returns `([(expr, source), ...], {"llamacpp": note, "openrouter": note, "ollama": note})`.
    """
    symbolic = symbolic_fn or (lambda n, sd: generate_symbolic_candidates(n_candidates=n, seed=sd))
    expr_pairs: list[tuple[str, str]] = []
    llamacpp_note: str | None = None
    openrouter_note: str | None = None
    ollama_note: str | None = None

    if mode in ("auto", "llamacpp"):
        llama_exprs, llamacpp_note, llama_src = generate_llamacpp_candidates(
            n_candidates=n_candidates,
            llama_bin=llama_bin,
            llama_model=llama_model,
            llama_threads=llama_threads,
            llama_url=llama_url,
            recent_feedback=recent_feedback,
            prompt_fn=prompt_fn,
            latency_profile=latency_profile,
        )
        seen_llama: set[str] = set()
        for e in llama_exprs:
            if e not in seen_llama:
                expr_pairs.append((e, llama_src))
                seen_llama.add(e)

    if mode == "openrouter" or (mode == "auto" and not dry_run_synth and len(expr_pairs) < n_candidates and _load_openrouter_key()):
        needed = n_candidates - len(expr_pairs)
        misses: list[str] = []
        for or_model in dict.fromkeys((openrouter_model, *OPENROUTER_FALLBACKS)):
            or_exprs, openrouter_note = generate_openrouter_candidates(
                n_candidates=needed,
                model=or_model,
                openrouter_url=openrouter_url,
                recent_feedback=recent_feedback,
                prompt_fn=prompt_fn,
                latency_profile=latency_profile,
                budget_path=or_budget_path,
            )
            if or_exprs or "budget" in str(openrouter_note) or "daily quota" in str(openrouter_note):
                break  # nothing left today: another model would hit the same account limit
            misses.append(f"{or_model}: {openrouter_note}")
        openrouter_note = "; ".join(misses) or (None if or_exprs else openrouter_note)  # names the models that failed, so a switch shows in the run log
        seen = {e for e, _ in expr_pairs}
        for e in or_exprs:
            if e not in seen:
                expr_pairs.append((e, f"openrouter:{or_model}"))
                seen.add(e)

    if mode == "ollama" or (mode == "auto" and len(expr_pairs) < n_candidates):
        needed = n_candidates - len(expr_pairs)
        ollama_exprs, ollama_note = generate_ollama_candidates(
            n_candidates=needed,
            ollama_url=ollama_url,
            model=model,
            recent_feedback=recent_feedback,
            prompt_fn=prompt_fn,
            latency_profile=latency_profile,
        )
        seen = {e for e, _ in expr_pairs}
        for e in ollama_exprs:
            if e not in seen:
                expr_pairs.append((e, f"ollama:{model}"))
                seen.add(e)

    if mode == "symbolic" or (mode == "auto" and len(expr_pairs) < n_candidates):
        needed = n_candidates - len(expr_pairs)
        seen = {e for e, _ in expr_pairs}
        for e in symbolic(needed + len(seen), seed):
            if e not in seen:
                expr_pairs.append((e, "symbolic"))
                seen.add(e)
            if len(expr_pairs) >= n_candidates:
                break
    return expr_pairs, {"llamacpp": llamacpp_note, "openrouter": openrouter_note, "ollama": ollama_note}


def run_discovery(
    n_candidates: int = 8,
    mode: str = "auto",
    llama_bin: str = DEFAULT_LLAMA_BIN,
    llama_model: str = DEFAULT_LLAMA_MODEL,
    llama_threads: int = DEFAULT_LLAMA_THREADS,
    llama_url: str = DEFAULT_LLAMA_URL,
    ollama_url: str = "http://127.0.0.1:11434",
    openrouter_model: str = DEFAULT_OPENROUTER_MODEL,
    openrouter_url: str = DEFAULT_OPENROUTER_URL,
    model: str = "lfm2.5",
    role: str = "overlay",
    seed: int = 42,
    dry_run_synth: bool = False,
    daily_csv_dir: str | None = None,
    state_path: str = DEFAULT_STATE_PATH,
    shadow_path: str = DEFAULT_SHADOW_PATH,
    log_path: str = DEFAULT_LOG_PATH,
    venue: str = "futures",
    latency_ms: float | None = None,
    probe_latency: bool = True,
    island: int | None = None,
) -> dict[str, Any]:
    """Execute one bounded autonomous alpha-discovery round (on one island when given)."""
    if venue not in ("futures", "spot", "wide"):
        raise ValueError(f"unknown venue: {venue}")
    if venue == "wide" and role != "overlay":
        raise ValueError("the wide panel scores overlays only")
    state = _load_state(state_path)
    recent_fb = _load_recent_feedback(log_path, limit=5)

    # Load existing shadow queue and deduplicate by (expr, venue, role)
    shadow_queue: list[dict[str, Any]] = []
    if os.path.exists(shadow_path):
        # A damaged queue must stop the run: treating it as empty would overwrite every accepted idea.
        with open(shadow_path, "r", encoding="utf-8") as fh:
            shadow_queue = json.load(fh)
        if not isinstance(shadow_queue, list):
            raise ValueError(f"{shadow_path} is not a JSON list; restore it from a backup")
    book = [
        (_sanitize_expr(str(item.get("expr", ""))), bool(item.get("holdout_locked"))) for item in shadow_queue
        if isinstance(item, dict) and item.get("expr")
        and venue in ("wide", str(item.get("venue", "futures"))) and str(item.get("role", "overlay")) == role
    ]
    same_book = [e for e, _ in book]
    # Quote only ideas admitted on the locked window: the others passed gates that could see holdout A.
    recent_fb += [f'expr="{e}" (already queued: propose a different idea, not a variant)'
                  for e in [e for e, locked in book if locked][-5:]]

    measured_ms = latency_ms
    if measured_ms is None and probe_latency and not dry_run_synth:
        measured_ms = probe_venue_latency_ms()
    latency_profile = build_latency_profile(measured_ms, venue=venue)

    # 1. Generate candidate expressions: C++ llama.cpp -> OpenRouter -> Ollama -> deterministic symbolic
    expr_pairs, notes = generate_candidates(
        n_candidates=n_candidates, mode=mode, dry_run_synth=dry_run_synth,
        llama_bin=llama_bin, llama_model=llama_model, llama_threads=llama_threads, llama_url=llama_url,
        ollama_url=ollama_url, openrouter_model=openrouter_model, openrouter_url=openrouter_url, model=model,
        seed=seed, recent_feedback=recent_fb, latency_profile=latency_profile,
        prompt_fn=functools.partial(_build_alpha_prompt, focus=pick_focus(seed), evolve=evolve_block(log_path, seed, island=island)),
        or_budget_path=os.path.join(os.path.dirname(os.path.abspath(state_path)), "openrouter_budget.json"),
    )
    llamacpp_note, openrouter_note, ollama_note = notes["llamacpp"], notes["openrouter"], notes["ollama"]

    # 2. Load market context (synthetic or real 2020-2026 candles)
    if dry_run_synth:
        btc_syn, eth_syn = _make_synthetic_ohlcv(n=400, seed=seed + 99)
        features_syn = FS.build_unified_features(btc_syn, eth_syn)
        ctx = None
    else:
        ctx = _load_real_market_context(daily_csv_dir=daily_csv_dir)
        btc_syn = eth_syn = features_syn = None

    if ctx is not None and venue == "wide" and ctx["wide"] is None:
        raise SystemExit(f"wide panel candles missing in {UNTRADED_DIR}")
    features = features_syn if dry_run_synth else ctx["features"]
    trend_s = _book_trend(btc_syn, eth_syn) if dry_run_synth else 0.5 * (ctx["dual_1x"]["BTC"] + ctx["dual_1x"]["ETH"])
    trend_arr = trend_s.reindex(features.index).fillna(0.0).to_numpy()
    tested = _tested_keys(log_path)
    for k in state.get("charged_keys", []):  # charged by a run that died before its log line: never charge again
        tested[(k[0], k[1], k[2])] = True
    if venue == "wide":  # PREREG89: an idea charged on the old BTC/ETH search is not tried again on more coins
        tested.update({(e, venue, r): True for (e, _v, r), charged in list(tested.items()) if charged})
    # Novelty pool: queued ideas plus every idea already charged a trial here. On the Pi's log 112 of 209
    # charged ideas were >= 0.90 copies of an earlier one (85 of them not trend copies).
    known = same_book + [e for (e, v, r), charged in tested.items() if charged and (v, r) == (venue, role)]
    queued_sigs: dict[str, np.ndarray] = {}
    for e in dict.fromkeys(known):
        try:
            queued_sigs[e] = SafeAlphaEvaluator.evaluate(e, features, role=role).to_numpy()
        except UnsafeExpressionError:
            continue  # written under an older feature list; it cannot be compared

    paper_sigs = {e: queued_sigs[e] for e in same_book if e in queued_sigs}

    existing_shadow_keys: set[tuple[str, str, str]] = {
        (
            _sanitize_expr(str(item.get("expr", ""))),
            str(item.get("venue", "futures")),
            str(item.get("role", "overlay")),
        )
        for item in shadow_queue
        if isinstance(item, dict) and item.get("expr")
    }

    # AlphaEvolve-style cascade: code mutations of the elites join the model's ideas, the most novel signals go
    # first (judged on signals alone, so the order costs no trial), and CV stops after n_candidates charges.
    seen = {_sanitize_expr(e) or e for e, _ in expr_pairs}
    expr_pairs = expr_pairs + [(m, "mutation") for m in mutate_elites(log_path, seed, n_candidates, island=island)
                               if m not in seen and (m, venue, role) not in tested]
    expr_pairs.sort(key=lambda p: _novelty_rank(_sanitize_expr(p[0]) or p[0], features, role, queued_sigs))
    charged = 0

    results: list[CandidateResult] = []
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()

    for raw_expr, src in expr_pairs:
        expr = _sanitize_expr(raw_expr) or raw_expr
        # Gate 0: an idea already tested on this window would pay a second trial for the same answer
        if (expr, venue, role) in tested:
            res = CandidateResult(
                expr=expr, source=src, role=role, n_trials_at_eval=state["n_trials"], accepted=False,
                reject_reason="REPEAT_GATE: tested before on this window", venue=venue, timestamp_utc=now_iso,
            )
            results.append(res)
            _append_jsonl(log_path, {**asdict(res), "island": island})
            state["rejected"] += 1
            continue
        tested[(expr, venue, role)] = False
        reason, sig = free_gate(expr, features, queued_sigs, paper_sigs, trend_arr, role=role)
        if reason:
            res = CandidateResult(
                expr=expr, source=src, role=role, n_trials_at_eval=state["n_trials"], accepted=False,
                reject_reason=reason, venue=venue, timestamp_utc=now_iso,
            )
            results.append(res)
            _append_jsonl(log_path, {**asdict(res), "island": island})
            state["rejected"] += 1
            continue

        # Gate 3: Purged & Embargoed CV
        if charged >= n_candidates:
            continue  # this run's trial budget is spent: a less novel idea is not logged, so it can come back
        charged += 1
        wide_res = None
        if venue == "wide":
            pairs = {"BTC/ETH": pair_book(btc_syn, eth_syn, None, btc_syn.index)} if dry_run_synth else ctx["wide"]
            wide_res = evaluate_wide(pairs, expr, state["n_trials"] + 1, latency_profile["max_daily_turnover"])
            cv_res = wide_res["cv"]
        elif dry_run_synth:
            assert btc_syn is not None and eth_syn is not None
            if venue == "spot":
                cv_res = evaluate_purged_cv(
                    btc_syn, eth_syn, sig, None, None, role=role,
                    taker_bps=2.0, slip_bps=1.0, funding_bps_h=0.0,
                )
            else:
                cv_res = evaluate_purged_cv(btc_syn, eth_syn, sig, None, None, role=role)
        else:
            assert ctx is not None
            cv_costs = ctx["lab"].US_SPOT if venue == "spot" else ctx["lab"].US_FUTURES
            cv_res = evaluate_purged_cv(
                ctx["btc"], ctx["eth"], sig,
                ctx["dual_1x"]["BTC"], ctx["dual_1x"]["ETH"],
                role=role,
                taker_bps=cv_costs.taker_bps,
                slip_bps=cv_costs.slip_bps,
                funding_bps_h=cv_costs.funding_bps_h,
            )

        # Charge multiple-testing trial counter for every real/CV evaluation
        state["n_trials"] += 1
        # Saved with the counter in one write: a run killed before its log line must not charge this idea again.
        state["charged_keys"] = (state.get("charged_keys", []) + [[expr, venue, role]])[-200:]
        _save_json(state_path, state)  # the log keeps this charge even if the run dies later; so must the counter
        cur_trials = state["n_trials"]
        queued_sigs[expr] = sig.to_numpy()  # charged now: a copy later in this batch is not new

        if not cv_res["passed"]:
            res = CandidateResult(
                expr=expr, source=src, role=role, n_trials_at_eval=cur_trials,
                accepted=False,
                reject_reason=(
                    f"PURGED_CV_GATE: median_sharpe={cv_res['median_fold_sharpe']}, "
                    f"pos_folds={cv_res['positive_folds']}/5"
                    + (f", shift_p={cv_res['shift_p']} > 0.05" if "shift_p" in cv_res else "")
                ),
                venue=venue,
                cv_summary=cv_res,
                timestamp_utc=now_iso,
            )
            results.append(res)
            _append_jsonl(log_path, {**asdict(res), "island": island})
            state["rejected"] += 1
            continue

        # Gate 4: Full net-of-fees + stress + spot + DSR gate
        if wide_res is not None:
            base_m, stress_m, spot_m = wide_res["metrics"], None, None
        elif dry_run_synth:
            assert btc_syn is not None and eth_syn is not None
            base_m, stress_m, spot_m = _evaluate_synthetic_full(btc_syn, eth_syn, sig, role, cur_trials)
        else:
            assert ctx is not None
            base_m, stress_m, spot_m = _evaluate_real_full(ctx, sig, role, cur_trials)

        if wide_res is not None:
            ok_full, full_reason = not wide_res["reasons"], "; ".join(wide_res["reasons"])
        else:
            ok_full, full_reason = _check_full_gates(
                base_m, stress_m, spot=spot_m, venue=venue, cv_summary=cv_res, latency_profile=latency_profile
            )
        reason = "" if ok_full else f"FULL_GATE: {full_reason}"
        ux_res = None
        if ok_full and not dry_run_synth and wide_res is None:  # Gate 5: coins the owner does not trade
            assert ctx is not None
            ux_res = untraded_check(ctx, expr, role, cv_costs)
            if not ux_res["passed"]:
                ok_full = False
                reason = "UNTRADED_GATE: " + (ux_res["note"] if "note" in ux_res else ", ".join(
                    f"{k} median_sharpe={v['median_fold_sharpe']} pos_folds={v['positive_folds']}/5"
                    for k, v in ux_res["pairs"].items()))
        res = CandidateResult(
            expr=expr, source=src, role=role, n_trials_at_eval=cur_trials,
            accepted=ok_full,
            reject_reason=reason,
            untraded_cv=ux_res,
            venue=venue,
            cv_summary=cv_res,
            base_metrics=base_m,
            stress_metrics=stress_m,
            spot_metrics=spot_m,
            timestamp_utc=now_iso,
        )
        results.append(res)
        if ok_full:  # queue before log: a crash between them must not lose a passing idea (REPEAT_GATE skips logged ones)
            state["accepted"] += 1
            shadow_key = (expr, venue, role)
            if shadow_key not in existing_shadow_keys:
                existing_shadow_keys.add(shadow_key)
                entry = asdict(res)
                entry["status"] = "SHADOW_PAPER_ONLY"
                shadow_queue.append(entry)
                paper_sigs[expr] = sig.to_numpy()
                _save_json(shadow_path, shadow_queue)
        else:
            state["rejected"] += 1
        _append_jsonl(log_path, {**asdict(res), "island": island})

    state["runs"] += 1
    state["last_run_utc"] = now_iso
    state["latency_profile"] = latency_profile
    _save_json(state_path, state)
    _save_json(shadow_path, shadow_queue)

    return {
        "mode": mode,
        "venue": venue,
        "latency_profile": latency_profile,
        "llamacpp_note": llamacpp_note,
        "openrouter_note": openrouter_note,
        "ollama_note": ollama_note,
        "dry_run_synth": dry_run_synth,
        "evaluated": len(results),
        "accepted": sum(1 for r in results if r.accepted),
        "rejected": sum(1 for r in results if not r.accepted),
        "n_trials_total": state["n_trials"],
        "shadow_queue_len": len(shadow_queue),
        "results": [asdict(r) for r in results],
    }


def main() -> None:
    p = argparse.ArgumentParser(description="Autonomous causal alpha-discovery daemon (shadow-paper only).")
    p.add_argument("--n-candidates", type=int, default=8)
    p.add_argument("--mode", choices=("auto", "llamacpp", "openrouter", "ollama", "symbolic"), default="auto")
    p.add_argument("--openrouter-model", default=DEFAULT_OPENROUTER_MODEL, help="OpenRouter model slug (supports :free models)")
    p.add_argument("--llama-bin", default=DEFAULT_LLAMA_BIN, help="Path to native llama-cli binary")
    p.add_argument("--llama-model", default=DEFAULT_LLAMA_MODEL, help="Path to GGUF model (e.g. LFM3-1.7B-QAD-Q4_0.gguf)")
    p.add_argument("--llama-threads", type=int, default=DEFAULT_LLAMA_THREADS, help="CPU threads for llama.cpp (default 3)")
    p.add_argument("--llama-url", default=DEFAULT_LLAMA_URL, help="Optional OpenAI-compatible llama-server base URL")
    p.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    p.add_argument("--model", default="lfm2.5")
    p.add_argument("--role", choices=("overlay", "standalone"), default="overlay")
    p.add_argument("--venue", choices=("futures", "spot", "wide"), default="futures")
    p.add_argument("--latency-ms", type=float, default=None, help="Override venue RTT in ms (auto-probed if unset)")
    p.add_argument("--no-latency-probe", action="store_true", help="Skip live HTTP latency probe")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--dry-run-synth", action="store_true")
    p.add_argument("--daily-csv-dir", default=None)
    p.add_argument("--state-path", default=DEFAULT_STATE_PATH)
    p.add_argument("--shadow-path", default=DEFAULT_SHADOW_PATH)
    p.add_argument("--log-path", default=DEFAULT_LOG_PATH)
    p.add_argument("--asset-class", choices=("crypto", "etf"), default="crypto",
                   help="etf: score candidates on a US ETF (see etf_discover.py) instead of BTC/ETH")
    p.add_argument("--etf-target", default="QQQ", help="ETF the signal trades when --asset-class etf")
    p.add_argument("--etf-refresh", action="store_true", help="Re-download the ETF price cache")
    p.add_argument("--loop", action="store_true",
                   help="Run rounds until the paper queue holds --target distinct ideas or a nightly cap is hit")
    p.add_argument("--target", type=int, default=LOOP_TARGET, help="distinct paper-queued ideas the loop stops at")
    p.add_argument("--prune-shadow", action="store_true",
                   help="Drop queued ideas that fail the untraded-coin gate (moved to shadow_removed.json), then exit")
    args = p.parse_args()
    # Two runs on one state file would each save their own trial count; the later save drops the other's charges.
    with open(args.state_path + ".lock", "w", encoding="utf-8") as lock:  # closing it frees the lock, also on exit
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit(f"another auto_discover run is using {args.state_path}; not starting") from None
        _run(args)


def _run(args: argparse.Namespace) -> None:
    if args.prune_shadow:
        kept, removed = prune_shadow_queue(args.shadow_path, _load_real_market_context())
        print(f"shadow queue pruned: kept={kept} removed={removed}")
        return

    if args.asset_class == "etf":
        import etf_discover as ED

        closes = None
        if args.etf_refresh and not args.dry_run_synth:
            closes = ED.load_etf_closes(refresh=True)
        es = ED.run_etf_discovery(
            n_candidates=args.n_candidates, mode=args.mode, target=args.etf_target, role=args.role,
            seed=args.seed, dry_run_synth=args.dry_run_synth, closes=closes,
            state_path=args.state_path, shadow_path=args.shadow_path, log_path=args.log_path,
            llama_bin=args.llama_bin, llama_model=args.llama_model, llama_threads=args.llama_threads,
            llama_url=args.llama_url, ollama_url=args.ollama_url, openrouter_model=args.openrouter_model,
            model=args.model,
        )
        b = es["benchmark"]
        print(
            f"etf_discover done | {es['venue']} window={es['window'][0]}..{es['window'][1]} synth={es['dry_run_synth']} "
            f"buy-hold sharpe={b['sharpe']} calmar={b['calmar']} maxDD={b['max_dd_pct']}% | "
            f"evaluated={es['evaluated']} accepted={es['accepted']} n_trials={es['n_trials_total']}"
        )
        for r in es["results"]:
            bm = r.get("base_metrics") or {}
            status = "SHADOW_PASS" if r["accepted"] else f"REJECT ({r['reject_reason']})"
            extra = f" | sharpe={bm.get('sharpe')} calmar={bm.get('calmar')} maxDD={bm.get('max_dd_pct')}%" if bm else ""
            print(f"  [{r['source']}] {status}{extra}\n    expr: {r['expr']}")
        return

    if args.loop:
        res = run_loop(
            target=args.target, n_candidates=args.n_candidates, seed=args.seed, venue=args.venue,
            state_path=args.state_path, shadow_path=args.shadow_path, dry_run_synth=args.dry_run_synth,
            log_path=args.log_path, llama_bin=args.llama_bin, llama_model=args.llama_model,
            llama_threads=args.llama_threads, llama_url=args.llama_url, openrouter_model=args.openrouter_model,
            role=args.role, daily_csv_dir=args.daily_csv_dir, latency_ms=args.latency_ms,
            probe_latency=not args.no_latency_probe,
        )
        print(f"loop done | {res['stop']} | trials_used={res['trials_used']} "
              f"distinct_paper_ideas={res['distinct_paper_ideas']} openrouter_requests_today="
              f"{res['openrouter_requests_today']} minutes={res['minutes']}")
        return

    summary = run_discovery(
        n_candidates=args.n_candidates,
        mode=args.mode,
        llama_bin=args.llama_bin,
        llama_model=args.llama_model,
        llama_threads=args.llama_threads,
        llama_url=args.llama_url,
        ollama_url=args.ollama_url,
        openrouter_model=args.openrouter_model,
        model=args.model,
        role=args.role,
        seed=args.seed,
        dry_run_synth=args.dry_run_synth,
        daily_csv_dir=args.daily_csv_dir,
        state_path=args.state_path,
        shadow_path=args.shadow_path,
        log_path=args.log_path,
        venue=args.venue,
        latency_ms=args.latency_ms,
        probe_latency=not args.no_latency_probe,
    )
    lp = summary.get("latency_profile") or {}
    print(
        f"auto_discover done | mode={summary['mode']} venue={summary['venue']} synth={summary['dry_run_synth']} "
        f"rtt={lp.get('measured_rtt_ms')}ms regime={lp.get('regime')} "
        f"evaluated={summary['evaluated']} accepted={summary['accepted']} rejected={summary['rejected']} "
        f"n_trials={summary['n_trials_total']} shadow_queue={summary['shadow_queue_len']}"
    )
    if summary["llamacpp_note"]:
        print(f"  llamacpp note: {summary['llamacpp_note']}")
    if summary.get("openrouter_note"):
        print(f"  openrouter note: {summary['openrouter_note']}")
    if summary["ollama_note"]:
        print(f"  ollama note: {summary['ollama_note']} (fell back to symbolic generator)")
    if args.mode == "openrouter" and not summary["evaluated"]:
        raise SystemExit("openrouter gave no candidates")  # the unit must show the failure
    for r in summary["results"]:
        status = "SHADOW_PASS" if r["accepted"] else f"REJECT ({r['reject_reason']})"
        base = r.get("base_metrics") or {}
        extra = ""
        if base:
            extra = (
                f" | geo={float(base.get('geo_monthly_pct', 0.0)):.3f}%/mo "
                f"sharpe={float(base.get('sharpe', 0.0)):.3f} "
                f"maxDD={float(base.get('max_dd_pct', 0.0)):.2f}% "
                f"DSR={float(base.get('deflated_sharpe', 0.0)):.4f}"
            )
        print(f"  [{r['source']}] {status}{extra}\n    expr: {r['expr']}")


if __name__ == "__main__":
    main()
