"""Unit tests for autonomous causal alpha-discovery daemon (`auto_discover.py`)."""
from __future__ import annotations

import http.client
import json
import re
import time
import os

import numpy as np
import pandas as pd
import pytest

import auto_discover as AD
import feature_store as FS


def test_safe_alpha_evaluator_accepts_valid_expressions():
    btc, eth = AD._make_synthetic_ohlcv(n=120, seed=7)
    feats = FS.build_unified_features(btc, eth)
    exprs = [
        "ema(btc_sma50_dist, 10) * 3.0 - max(vol_ratio_5_20 - 1.2, 0.0)",
        "where(btc_vol20_ann < 0.80, tanh(btc_ret21 * 3.0), -0.5)",
        "clip(roll_mean(btc_signed_flow5, 10) + abs(pair_spread_z20), -2.0, 2.0)",
        "sigmoid(btc_minus_eth_5d) * sign(eth_sma50_dist)",
    ]
    for expr in exprs:
        sig_ov = AD.SafeAlphaEvaluator.evaluate(expr, feats, role="overlay")
        assert len(sig_ov) == len(feats)
        assert np.all(np.isfinite(sig_ov.to_numpy()))
        assert sig_ov.min() >= 0.40 - 1e-9
        assert sig_ov.max() <= 1.25 + 1e-9

        sig_st = AD.SafeAlphaEvaluator.evaluate(expr, feats, role="standalone")
        assert sig_st.min() >= 0.0 - 1e-9
        assert sig_st.max() <= 1.0 + 1e-9


@pytest.mark.parametrize(
    "bad_expr",
    [
        "__import__('os').system('echo pwned')",
        "eval('btc_ret1')",
        "btc_ret1.shift(-1)",
        "open('/etc/passwd')",
        "unknown_feature + 1.0",
        "1.0 + 2.0",  # no feature referenced
        "ema(btc_ret1, btc_ret5)",  # non-constant window
        "abs(btc_ret1, 2)",  # wrong arity
        "(lambda x: x)(btc_ret1)",
        "[x for x in btc_ret1]",
        "btc_ret1 < eth_ret5 < btc_ret21",  # chained compare
        "btc_ret21 + abs",  # a function name as a value passed validation, then crashed the nightly run
    ],
)
def test_safe_alpha_evaluator_rejects_unsafe_asts(bad_expr: str):
    with pytest.raises(AD.UnsafeExpressionError):
        AD.SafeAlphaEvaluator.validate(bad_expr)


def test_causality_sandbox_passes_valid_and_rejects_constant():
    ok, msg = AD.check_causality_sandbox("ema(btc_sma50_dist, 10) * 3.0", role="overlay")
    assert ok, msg

    # Constant output via clip(x, 0, 0) must be rejected as degenerate
    ok_const, msg_const = AD.check_causality_sandbox("clip(btc_ret1, 0.0, 0.0)", role="overlay")
    assert not ok_const
    assert "degenerate" in msg_const


def test_parse_llm_expressions_json_and_lines():
    raw_json = 'Here are candidates:\n["ema(btc_ret21, 5)", "tanh(btc_sma50_dist * 3.0)"]'
    parsed = AD.parse_llm_expressions(raw_json)
    assert parsed == ["ema(btc_ret21, 5)", "tanh(btc_sma50_dist * 3.0)"]

    raw_lines = "1. `ema(btc_ret5, 10)`\n2. `tanh(eth_sma50_dist)`\n"
    parsed2 = AD.parse_llm_expressions(raw_lines)
    assert parsed2 == ["ema(btc_ret5, 10)", "tanh(eth_sma50_dist)"]

    # Must ignore llama-cli banner and trailing `[ Prompt: ... | Generation: ... ]` bracket stats
    raw_llama_cli = (
        "Loading model...\n"
        "build : b1-e4b620a\n"
        '[\n'
        ' "ema(btc_ret1, 10) * 0.5 - tanh(abs(vol_ratio_5_20 - 1.0))",\n'
        ' "where(btc_vol20_ann < 0.8, ema(btc_sma50_dist, 7), -0.5)"\n'
        ']\n'
        "\n[ Prompt: 15.6 t/s | Generation: 3.2 t/s ]\nExiting...\n"
    )
    parsed3 = AD.parse_llm_expressions(raw_llama_cli)
    assert parsed3 == [
        "ema(btc_ret1, 10) * 0.5 - tanh(abs(vol_ratio_5_20 - 1.0))",
        "where(btc_vol20_ann < 0.8, ema(btc_sma50_dist, 7), -0.5)",
    ]


def test_generate_llamacpp_candidates_cli_and_server(tmp_path, monkeypatch):
    fake_bin = tmp_path / "llama-cli"
    fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_bin.chmod(0o755)
    fake_model = tmp_path / "LFM3-1.7B-QAD-Q4_0.gguf"
    fake_model.write_bytes(b"GGUF")

    captured_cmd: list[str] = []

    class _FakeProc:
        returncode = 0
        stdout = (
            '[\n'
            '  "ema(btc_sma50_dist, 10) * 2.0",\n'
            '  "tanh(btc_ret21 * 3.0) - max(vol_ratio_5_20 - 1.2, 0.0)"\n'
            ']\n'
            "[ Prompt: 20.0 t/s | Generation: 4.5 t/s ]\n"
        )
        stderr = ""

    def _fake_run(cmd, **kwargs):
        captured_cmd.extend(cmd)
        return _FakeProc()

    monkeypatch.setattr(AD.subprocess, "run", _fake_run)

    exprs, note, src = AD.generate_llamacpp_candidates(
        n_candidates=2,
        llama_bin=str(fake_bin),
        llama_model=str(fake_model),
        llama_threads=3,
    )
    assert note is None
    assert src == "llamacpp:LFM3-1.7B-QAD-Q4_0.gguf"
    assert len(exprs) == 2
    assert "--reasoning" in captured_cmd and "off" in captured_cmd
    assert "--no-repack" in captured_cmd
    assert "-t" in captured_cmd and "3" in captured_cmd

    # Also verify OpenAI-compatible llama-server path
    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps({
                "choices": [{"message": {"content": '["ema(btc_ret5, 8) * 2.0"]'}}]
            }).encode("utf-8")

    monkeypatch.setattr(AD.urllib.request, "urlopen", lambda req, timeout=None: _FakeResp())
    exprs_srv, note_srv, src_srv = AD.generate_llamacpp_candidates(
        n_candidates=1,
        llama_url="http://127.0.0.1:8080",
    )
    assert note_srv is None
    assert src_srv == "llamacpp:server"
    assert exprs_srv == ["ema(btc_ret5, 8) * 2.0"]


def test_llamacpp_and_ollama_fallback_dry_run_synth_end_to_end(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(AD, "DEFAULT_OPENROUTER_ENV_PATH", str(tmp_path / "missing_or.env"))
    state_p = str(tmp_path / "state.json")
    shadow_p = str(tmp_path / "shadow.json")
    log_p = str(tmp_path / "log.jsonl")

    # Missing llama-cli binary + unreachable Ollama URL must gracefully fall back to symbolic
    summary = AD.run_discovery(
        n_candidates=4,
        mode="auto",
        llama_bin=str(tmp_path / "missing-llama-cli"),
        llama_model=str(tmp_path / "missing.gguf"),
        ollama_url="http://127.0.0.1:19999",
        model="lfm2.5",
        role="overlay",
        seed=42,
        dry_run_synth=True,
        state_path=state_p,
        shadow_path=shadow_p,
        log_path=log_p,
    )
    assert summary["evaluated"] == 4
    assert summary["llamacpp_note"] is not None
    assert summary["ollama_note"] is not None
    assert summary["n_trials_total"] == AD.INITIAL_TRIALS + 4
    assert os.path.exists(state_p)
    assert os.path.exists(shadow_p)
    assert os.path.exists(log_p)

    with open(shadow_p, "r", encoding="utf-8") as fh:
        shadow_data = json.load(fh)
    assert isinstance(shadow_data, list)
    for item in shadow_data:
        assert item["status"] == "SHADOW_PAPER_ONLY"
        assert item["accepted"] is True

    with open(log_p, "r", encoding="utf-8") as fh:
        log_lines = [json.loads(line) for line in fh if line.strip()]
    assert len(log_lines) == 4


def test_resolve_default_llama_model_prefers_finetuned(tmp_path):
    ft = tmp_path / "piquant-alpha-lfm3-v2-Q4_K_M.gguf"
    base = tmp_path / "LFM3-1.7B-QAD-Q4_0.gguf"
    cands = (str(ft), str(base))

    # Neither exists -> falls back to last candidate (base)
    assert AD._resolve_default_llama_model(cands) == str(base)

    # Only base exists -> selects base
    base.write_bytes(b"GGUF")
    assert AD._resolve_default_llama_model(cands) == str(base)

    # Fine-tuned exists -> prefers fine-tuned over base
    ft.write_bytes(b"GGUF")
    assert AD._resolve_default_llama_model(cands) == str(ft)


def test_sanitize_expr_and_parse_strips_feedback_arrows():
    assert (
        AD._sanitize_expr("ema(btc_sma50_dist, 10) * 3.0 -> FULL_GATE: Geo/mo 1.2% < 2.15%")
        == "ema(btc_sma50_dist, 10) * 3.0"
    )
    assert (
        AD._sanitize_expr("`tanh(btc_vrp * 2.0)` -> AST_GATE: syntax error")
        == "tanh(btc_vrp * 2.0)"
    )
    assert (
        AD._sanitize_expr("clip(dvol_z20, -1.0, 1.0)->PURGED_CV_GATE: median_sharpe=0.1")
        == "clip(dvol_z20, -1.0, 1.0)"
    )

    leaked_json = json.dumps([
        "ema(btc_ret21, 5) -> FULL_GATE: DSR 0.1 < 0.8",
        "ema(btc_ret21, 5)",
        "tanh(btc_vrp * 2.0) -> PURGED_CV_GATE: median_sharpe=0.2",
        "`clip(btc_fund_z20, -1.0, 1.0)` -> AST_GATE: syntax error",
    ])
    parsed = AD.parse_llm_expressions(leaked_json)
    assert parsed == [
        "ema(btc_ret21, 5)",
        "tanh(btc_vrp * 2.0)",
        "clip(btc_fund_z20, -1.0, 1.0)",
    ]


def test_load_recent_feedback_excludes_ast_gate_and_arrows(tmp_path):
    log_p = tmp_path / "log.jsonl"
    records = [
        {"expr": "bad -> syntax", "accepted": False, "reject_reason": "AST_GATE: syntax error: invalid syntax"},
        {"expr": "ema(btc_ret5, 10)", "accepted": False, "reject_reason": "PURGED_CV_GATE: median_sharpe=0.10, pos_folds=1/5", "holdout_locked": True},
        {"expr": "unknown_feat + 1", "accepted": False, "reject_reason": "AST_GATE: unknown identifier: unknown_feat"},
        {"expr": "tanh(btc_vrp * 2.0)", "accepted": False, "reject_reason": "FULL_GATE: DSR 0.4 < 0.8; Geo/mo 1.1% < 2.15%", "holdout_locked": True},
        {"expr": "ema(eth_ret5, 10)", "accepted": False, "reject_reason": "FULL_GATE: A_geo_monthly_pct -1 <= 0"},
        {"expr": "ema(btc_sma50_dist, 10)", "accepted": True, "reject_reason": ""},
    ]
    log_p.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

    fb = AD._load_recent_feedback(str(log_p), limit=5)
    assert len(fb) == 2
    assert all("->" not in item for item in fb)
    assert all("AST_GATE" not in item for item in fb)
    assert fb[0] == 'expr="ema(btc_ret5, 10)" (reason: PURGED_CV_GATE: median_sharpe=0.10, pos_folds=1/5)'
    assert fb[1] == 'expr="tanh(btc_vrp * 2.0)" (reason: FULL_GATE: DSR 0.4 < 0.8; Geo/mo 1.1% < 2.15%)'

    prompt = AD._build_alpha_prompt(4, recent_feedback=fb)
    assert "btc_vrp" in prompt and "stable_flow_21d" in prompt and "qqq_ret21" in prompt
    assert "->" not in prompt


def test_venue_spot_gate_and_shadow_dedup(tmp_path, monkeypatch):
    base_metrics = {
        "deflated_sharpe": 0.90,
        "max_dd_pct": -22.0,
        "mean_dd_pct": 9.5,
        "geo_monthly_pct": 2.60,
        "sharpe": 1.55,
        "calmar": 1.55,
    }
    stress_metrics = {"geo_monthly_pct": 0.60}
    spot_pass = {
        "deflated_sharpe": 0.85,
        "max_dd_pct": -18.5,
        "mean_dd_pct": 8.4,
        "geo_monthly_pct": 2.60,
        "sharpe": 1.65,
        "calmar": 1.72,
    }
    spot_fail = dict(spot_pass, sharpe=1.60, calmar=1.69)

    # Futures passes on base_metrics, spot checks spot_metrics against SPOT_BENCHMARK_*
    ok_fut, _ = AD._check_full_gates(base_metrics, stress_metrics)
    assert ok_fut
    ok_spot_fail, reason_fail = AD._check_full_gates(base_metrics, stress_metrics, spot=spot_fail, venue="spot")
    assert not ok_spot_fail
    assert "1.616" in reason_fail and "1.698" in reason_fail
    ok_spot_pass, _ = AD._check_full_gates(base_metrics, stress_metrics, spot=spot_pass, venue="spot")
    assert ok_spot_pass

    # End-to-end shadow dedup keyed by (expr, venue, role)
    monkeypatch.setattr(AD, "generate_symbolic_candidates", lambda n_candidates, seed=42: ["ema(btc_sma50_dist, 10) * 3.0"])
    monkeypatch.setattr(AD, "mutate_elites", lambda *a, **k: [])  # this test is about dedup, not mutations
    monkeypatch.setattr(
        AD,
        "evaluate_purged_cv",
        lambda *args, **kwargs: {"fold_sharpes": [1.5] * 5, "median_fold_sharpe": 1.5, "positive_folds": 5, "passed": True},
    )
    monkeypatch.setattr(
        AD,
        "_evaluate_synthetic_full",
        lambda *args, **kwargs: (base_metrics, stress_metrics, spot_pass),
    )

    state_p = str(tmp_path / "state.json")
    shadow_p = str(tmp_path / "shadow.json")
    log_p = str(tmp_path / "log.jsonl")

    # Run twice for spot -> only 1 entry in shadow queue, with venue="spot"; the repeat is a repeat reject (no trial)
    for accepted in (1, 0):
        s1 = AD.run_discovery(
            n_candidates=1, mode="symbolic", role="overlay", venue="spot",
            dry_run_synth=True, state_path=state_p, shadow_path=shadow_p, log_path=log_p,
        )
        assert s1["accepted"] == accepted
        assert s1["shadow_queue_len"] == 1
        assert s1["n_trials_total"] == AD.INITIAL_TRIALS + 1
    assert s1["results"][0]["reject_reason"].startswith("REPEAT_GATE")

    # Same expr on futures -> distinct (expr, venue, role) key -> appended (len=2)
    s2 = AD.run_discovery(
        n_candidates=1, mode="symbolic", role="overlay", venue="futures",
        dry_run_synth=True, state_path=state_p, shadow_path=shadow_p, log_path=log_p,
    )
    assert s2["accepted"] == 1
    assert s2["shadow_queue_len"] == 2

    with open(shadow_p, "r", encoding="utf-8") as fh:
        q = json.load(fh)
    assert [(item["expr"], item["venue"], item["role"]) for item in q] == [
        ("ema(btc_sma50_dist, 10) * 3.0", "spot", "overlay"),
        ("ema(btc_sma50_dist, 10) * 3.0", "futures", "overlay"),
    ]
    with open(log_p, "r", encoding="utf-8") as fh:
        logged = [json.loads(line) for line in fh if line.strip()]
    assert [r["venue"] for r in logged] == ["spot", "spot", "futures"]


def test_closest_twin_measures_signal_likeness():
    x = np.sin(np.arange(200) / 7.0)
    queued = {"a": x * 2 + 1, "b": np.cos(np.arange(200) / 3.0), "flat": np.ones(200)}
    assert AD.closest_twin(x, queued)[0] == "a" and AD.closest_twin(x, queued)[1] == pytest.approx(1.0)
    assert AD.closest_twin(-x, {"a": x})[1] == pytest.approx(1.0)  # a mirror image is the same idea
    assert AD.closest_twin(np.ones(200) * 3, queued) == ("flat", 1.0)
    assert AD.closest_twin(x, {}) == ("", 0.0)


def test_novelty_gate_drops_a_tweaked_copy_in_the_same_batch_without_a_trial(tmp_path, monkeypatch):
    exprs = ["ema(btc_sma50_dist, 10) * 3.0", "ema(btc_sma50_dist, 10) * 3.1"]
    monkeypatch.setattr(AD, "generate_symbolic_candidates", lambda n_candidates, seed=42: exprs)
    monkeypatch.setattr(AD, "evaluate_purged_cv", lambda *a, **k: {
        "fold_sharpes": [1.5] * 5, "median_fold_sharpe": 1.5, "positive_folds": 5, "passed": True})
    good = {"deflated_sharpe": 0.9, "max_dd_pct": -18.0, "mean_dd_pct": 8.0, "geo_monthly_pct": 2.6, "sharpe": 1.7,
            "calmar": 1.8}
    monkeypatch.setattr(AD, "_evaluate_synthetic_full", lambda *a, **k: (good, {"geo_monthly_pct": 0.6}, good))
    s = AD.run_discovery(n_candidates=2, mode="symbolic", venue="spot", dry_run_synth=True,
                         state_path=str(tmp_path / "s.json"), shadow_path=str(tmp_path / "q.json"),
                         log_path=str(tmp_path / "l.jsonl"))
    assert s["accepted"] == 1 and s["shadow_queue_len"] == 1 and s["n_trials_total"] == AD.INITIAL_TRIALS + 1
    assert s["results"][1]["reject_reason"].startswith("NOVELTY_GATE")
    prompt = AD._build_alpha_prompt(4, recent_feedback=[f'expr="{exprs[0]}" (already queued: x)'])
    assert "already queued" in prompt and "close variants" in prompt


def test_latency_profile_prompt_and_turnover_gate():
    home_lp = AD.build_latency_profile(169.3, venue="spot")
    assert home_lp["regime"] == "high_rtt_daily_swing"
    assert home_lp["max_daily_turnover"] == 0.35
    assert "Q42_dualspeed_60_40_carry_spot" in home_lp["compete_against"]
    assert "NEVER sub-second HFT" in home_lp["compete_against"]

    colo_lp = AD.build_latency_profile(3.5, venue="spot")
    assert colo_lp["regime"] == "low_rtt_intraday_or_daily"
    assert colo_lp["max_daily_turnover"] == 0.65

    prompt = AD._build_alpha_prompt(4, latency_profile=home_lp)
    assert "169.3ms" in prompt
    assert "daily turnover <= 0.35" in prompt

    spot_pass = {
        "deflated_sharpe": 0.85,
        "max_dd_pct": -18.5,
        "mean_dd_pct": 8.4,
        "geo_monthly_pct": 2.60,
        "sharpe": 1.65,
        "calmar": 1.72,
    }
    stress = {"geo_monthly_pct": 0.60}

    ok_low_turn, _ = AD._check_full_gates(
        spot_pass, stress, spot=spot_pass, venue="spot",
        cv_summary={"mean_daily_turnover": 0.12}, latency_profile=home_lp,
    )
    assert ok_low_turn

    ok_high_turn, reason = AD._check_full_gates(
        spot_pass, stress, spot=spot_pass, venue="spot",
        cv_summary={"mean_daily_turnover": 0.50}, latency_profile=home_lp,
    )
    assert not ok_high_turn
    assert "turnover" in reason and "0.35" in reason


def test_retired_features_are_closed_to_new_ideas_and_read_as_zero_in_old_ones():
    # micro_* is fitted on 2020-2024 next-day outcomes; none of the five exists in the Pi's nightly CSV.
    assert len(AD.ALLOWED_FEATURES) == 30 and set(AD.RETIRED_FEATURES) == set(FS.EXTRA_MULTIMODAL_COLS)
    p = AD._build_alpha_prompt(4)
    for col in AD.RETIRED_FEATURES:
        assert col not in p
        with pytest.raises(AD.UnsafeExpressionError):
            AD.SafeAlphaEvaluator.validate(f"ema({col}, 5) * 1.5")
    f = pd.DataFrame({"btc_ret1": [0.1, -0.2], "micro_tox_score": [5.0, -5.0]})
    old = AD.SafeAlphaEvaluator.evaluate("btc_ret1 + micro_tox_score", f)
    assert np.allclose(old, AD.SafeAlphaEvaluator.evaluate("btc_ret1 + 0.0 * btc_ret1", f))


@pytest.mark.parametrize("damaged", ["", '[{"expr": "ret_1h"', "{}"])
def test_damaged_shadow_queue_stops_run_and_is_kept(tmp_path, damaged):
    shadow_p = tmp_path / "shadow.json"
    shadow_p.write_text(damaged)
    with pytest.raises(ValueError):  # JSONDecodeError is a ValueError
        AD.run_discovery(
            n_candidates=1, mode="symbolic", dry_run_synth=True, probe_latency=False,
            state_path=str(tmp_path / "state.json"), shadow_path=str(shadow_p), log_path=str(tmp_path / "log.jsonl"),
        )
    assert shadow_p.read_text() == damaged


def test_real_context_never_sees_the_holdout(tmp_path):
    import lab

    idx = pd.date_range("2019-06-01", "2026-11-20", freq="1D", tz="UTC")
    for i, c in enumerate(("BTC", "ETH")):
        px = 100.0 * np.exp(np.cumsum(np.random.default_rng(i).normal(0.0005, 0.02, len(idx))))
        pd.DataFrame({"o": px, "h": px * 1.01, "l": px * 0.99, "c": px, "v": 1.0}, index=idx).to_csv(
            tmp_path / f"{c}-USD_1D.csv")
    try:
        ctx = AD._load_real_market_context(daily_csv_dir=str(tmp_path))
    except FileNotFoundError as exc:
        pytest.skip(f"no funding data here: {exc}")
    for name in ("btc", "eth", "features", "c1_base", "c1_stress"):
        assert ctx[name].index.max() < lab.DISCOVERY_END, name
    assert ctx["dual_1x"]["BTC"].index.max() < lab.DISCOVERY_END


def test_old_state_gets_the_uncounted_registered_trials_once(tmp_path):
    p = tmp_path / "state.json"
    p.write_text(json.dumps({"n_trials": 950, "runs": 28, "accepted": 7, "rejected": 133}))
    st = AD._load_state(str(p))
    assert st["n_trials"] == 950 + AD.INITIAL_TRIALS - 810
    p.write_text(json.dumps(st))
    assert AD._load_state(str(p))["n_trials"] == 950 + AD.INITIAL_TRIALS - 810


def test_openrouter_without_candidates_fails_the_step(tmp_path, monkeypatch):
    monkeypatch.setattr(AD, "run_discovery", lambda **k: {
        "mode": "openrouter", "venue": "spot", "dry_run_synth": False, "evaluated": 0, "accepted": 0, "rejected": 0,
        "n_trials_total": 1, "shadow_queue_len": 0, "llamacpp_note": None, "openrouter_note": "HTTP 429",
        "ollama_note": None, "results": []})
    monkeypatch.setattr("sys.argv", ["auto_discover.py", "--mode", "openrouter"])
    with pytest.raises(SystemExit, match="no candidates"):
        AD.main()


def test_rate_limited_openrouter_is_not_retried(monkeypatch):
    def refuse(req, timeout=None):
        raise AD.urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)

    calls = []
    monkeypatch.setattr(AD.urllib.request, "urlopen", lambda req, timeout=None: calls.append(1) or refuse(req))
    exprs, note = AD.generate_openrouter_candidates(3, api_key="test-key")
    assert exprs == [] and "rate limited (429)" in note and len(calls) == 1  # no wasted retry


def test_each_hour_asks_for_ideas_from_a_different_group_of_inputs():
    a, b = AD.pick_focus(42, now=0), AD.pick_focus(42, now=3600)
    assert a == AD.pick_focus(42, now=3599) and a != b
    assert len(set(a)) == 6 and set(a) <= set(AD.ALLOWED_FEATURES)
    prompt = AD._build_alpha_prompt(4, focus=a)
    assert f"mainly from these inputs: {', '.join(a)}." in prompt
    assert "mainly from these inputs" not in AD._build_alpha_prompt(4)


def _cv_market(n=600):
    btc, eth = AD._make_synthetic_ohlcv(n=n, seed=5)
    nxt = np.sign(btc["c"].pct_change().shift(-1).fillna(0.0))  # foresight: tests the CV maths, not causality
    return btc, eth, pd.Series(1.0, index=btc.index), nxt


def test_cv_scores_an_overlay_on_its_gain_so_a_do_nothing_overlay_fails():
    btc, eth, base, _ = _cv_market()
    res = AD.evaluate_purged_cv(btc, eth, pd.Series(1.0, index=btc.index), base, base, role="overlay")
    assert not res["passed"] and res["positive_folds"] == 0 and res["median_fold_sharpe"] == 0.0


def test_cv_fails_a_constant_lever_up_overlay():
    btc, eth, base, _ = _cv_market()
    res = AD.evaluate_purged_cv(btc, eth, pd.Series(1.25, index=btc.index), base, base, role="overlay")
    assert not res["passed"] and res["positive_folds"] == 0  # leverage is not timing


def test_cv_passes_an_overlay_that_helps_in_every_period():
    btc, eth, base, nxt = _cv_market()
    res = AD.evaluate_purged_cv(btc, eth, 1.0 + 0.5 * nxt, base, base, role="overlay")
    assert res["passed"] and res["positive_folds"] == 5 and res["shift_p"] == 0.025  # beats all 39 shifted copies


def test_cv_fails_a_lucky_slow_wave_that_does_not_beat_its_own_shifted_copies():
    btc, eth, base, _ = _cv_market()
    wave = pd.Series(1.0 + 0.3 * np.sign(np.sin(np.arange(len(btc)) / 15.0)), index=btc.index)  # no information
    res = AD.evaluate_purged_cv(btc, eth, wave, base, base, role="overlay")
    assert res["median_fold_sharpe"] >= 0.5 and res["positive_folds"] >= 3  # clears the fold rule by luck
    assert res["shift_p"] > 0.05 and not res["passed"]


def test_cv_fails_an_overlay_whose_gain_sits_in_one_period():
    btc, eth, base, nxt = _cv_market()
    one = pd.Series(1.0, index=btc.index)
    one.iloc[250:350] += 0.5 * nxt.iloc[250:350]  # inside the third of five folds only
    res = AD.evaluate_purged_cv(btc, eth, one, base, base, role="overlay")
    assert not res["passed"] and res["positive_folds"] == 1


def test_trend_twin_gate_drops_a_copy_of_the_books_trend_without_a_trial(tmp_path, monkeypatch):
    monkeypatch.setattr(AD, "_book_trend", lambda btc, eth: btc["c"] / btc["c"].rolling(50, min_periods=1).mean() - 1)
    monkeypatch.setattr(AD, "generate_symbolic_candidates",
                        lambda n_candidates, seed=42: ["btc_sma50_dist", "1.0 + 0.3 * tanh(btc_ret1 * 20.0)"])
    monkeypatch.setattr(AD, "evaluate_purged_cv", lambda *a, **k: {
        "fold_sharpes": [0.0] * 5, "median_fold_sharpe": 0.0, "positive_folds": 0, "passed": False})
    s = AD.run_discovery(n_candidates=2, mode="symbolic", venue="spot", dry_run_synth=True,
                         state_path=str(tmp_path / "s.json"), shadow_path=str(tmp_path / "q.json"),
                         log_path=str(tmp_path / "l.jsonl"))
    reasons = [r["reject_reason"] for r in s["results"]]
    assert reasons[0].startswith("TREND_TWIN_GATE") and reasons[1].startswith("PURGED_CV_GATE")
    assert s["n_trials_total"] == AD.INITIAL_TRIALS + 1  # only the second idea was charged


def test_flat_gate_drops_a_size_that_never_moves_without_a_trial(tmp_path, monkeypatch):
    monkeypatch.setattr(AD, "_book_trend", lambda btc, eth: btc["c"] / btc["c"].rolling(50, min_periods=1).mean() - 1)
    monkeypatch.setattr(AD, "generate_symbolic_candidates",
                        lambda n_candidates, seed=42: ["0.875 + 0.2 * btc_ret1", "1.0 + 0.3 * tanh(btc_ret1 * 20.0)"])  # small input, tiny swing
    monkeypatch.setattr(AD, "evaluate_purged_cv", lambda *a, **k: {
        "fold_sharpes": [0.0] * 5, "median_fold_sharpe": 0.0, "positive_folds": 0, "passed": False})
    s = AD.run_discovery(n_candidates=2, mode="symbolic", venue="spot", dry_run_synth=True,
                         state_path=str(tmp_path / "s.json"), shadow_path=str(tmp_path / "q.json"),
                         log_path=str(tmp_path / "l.jsonl"))
    reasons = [r["reject_reason"] for r in s["results"]]
    assert reasons[0].startswith("FLAT_GATE") and reasons[1].startswith("PURGED_CV_GATE")
    assert s["n_trials_total"] == AD.INITIAL_TRIALS + 1  # only the second idea was charged


def test_prompt_steers_away_from_trend():
    p = AD._build_alpha_prompt(4)
    assert "rejected untested" in p and "btc_sma50_dist, 10" not in p


def test_prompt_states_the_size_mapping_the_evaluator_uses():
    # Logged ideas averaged 0.825x: the model wrote 0 for "no change", which the evaluator maps to 0.825x.
    p = AD._build_alpha_prompt(4)
    f = pd.DataFrame({"btc_ret1": np.zeros(3)})
    for x, size in (("0.875", "1.00x"), ("0", "0.825x"), ("3", "1.21x"), ("-3", "0.44x")):
        assert f"x={x} " in p and size in p
        got = AD.SafeAlphaEvaluator.evaluate(f"{x} + 0.0 * btc_ret1", f).iloc[0]
        assert abs(got - float(size[:-1])) < 0.006, (x, got)


def test_tested_keys_count_only_ideas_logged_on_the_locked_window(tmp_path):
    log = tmp_path / "l.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in [
        {"expr": "abs(btc_ret1)", "venue": "spot", "role": "overlay", "holdout_locked": True},
        {"expr": "abs(eth_ret5)", "venue": "spot", "role": "overlay"},  # before the lock: other data, may be retested
        {"expr": "abs(btc_ret5)", "venue": "spot", "role": "overlay", "holdout_locked": True,
         "reject_reason": "FULL_GATE: DSR 0.7 < 0.8"},
    ]) + "\nnot json\n")
    assert AD._tested_keys(str(log)) == {("abs(btc_ret1)", "spot", "overlay"): False,
                                         ("abs(btc_ret5)", "spot", "overlay"): True}


def test_novelty_gate_drops_a_copy_of_an_idea_that_failed_on_an_earlier_night(tmp_path, monkeypatch):
    log = tmp_path / "l.jsonl"
    log.write_text(json.dumps({"expr": "ema(btc_sma50_dist, 10) * 3.0", "venue": "spot", "role": "overlay",
                               "holdout_locked": True, "reject_reason": "FULL_GATE: DSR 0.7 < 0.8"}) + "\n")
    monkeypatch.setattr(AD, "generate_symbolic_candidates", lambda n_candidates, seed=42: ["ema(btc_sma50_dist, 10) * 3.1"])
    s = AD.run_discovery(n_candidates=1, mode="symbolic", venue="spot", dry_run_synth=True,
                         state_path=str(tmp_path / "s.json"), shadow_path=str(tmp_path / "q.json"), log_path=str(log))
    assert s["results"][0]["reject_reason"].startswith("NOVELTY_GATE")
    assert s["n_trials_total"] == AD.INITIAL_TRIALS  # the copy was dropped before any trial


GOOD_FULL = {"deflated_sharpe": 0.9, "max_dd_pct": -18.0, "mean_dd_pct": 8.0, "geo_monthly_pct": 2.6, "sharpe": 1.7,
             "calmar": 1.8}


def test_a_run_that_dies_midway_keeps_its_charged_trials_and_queued_ideas(tmp_path, monkeypatch):
    exprs = ["ema(btc_sma50_dist, 10) * 3.0", "abs(eth_ret5) * 7.0"]
    monkeypatch.setattr(AD, "generate_symbolic_candidates", lambda n_candidates, seed=42: exprs)
    monkeypatch.setattr(AD, "evaluate_purged_cv", lambda *a, **k: {
        "fold_sharpes": [1.5] * 5, "median_fold_sharpe": 1.5, "positive_folds": 5, "passed": True})
    calls = []

    def full(*a, **k):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("killed mid-run")
        return GOOD_FULL, {"geo_monthly_pct": 0.6}, GOOD_FULL

    monkeypatch.setattr(AD, "_evaluate_synthetic_full", full)
    paths = {k: str(tmp_path / f) for k, f in (("state_path", "s.json"), ("shadow_path", "q.json"),
                                                ("log_path", "l.jsonl"))}
    with pytest.raises(RuntimeError):
        AD.run_discovery(n_candidates=2, mode="symbolic", venue="spot", dry_run_synth=True, **paths)
    assert AD._load_state(paths["state_path"])["n_trials"] == AD.INITIAL_TRIALS + 2  # both charged before the crash
    with open(paths["shadow_path"], encoding="utf-8") as fh:
        assert [e["expr"] for e in json.load(fh)] == [exprs[0]]


class _Resp:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.body


@pytest.mark.parametrize("reply", [http.client.IncompleteRead(b"x"), b"[1, 2]", b"\xff\xfe",
                                   ValueError("Invalid header value b'Bearer sk-or-test\\nX'")])
def test_a_dropped_or_odd_openrouter_reply_is_a_note_not_a_crash_and_never_shows_the_key(monkeypatch, reply):
    def urlopen(req, timeout=None):
        if isinstance(reply, Exception):
            raise reply
        return _Resp(reply)

    monkeypatch.setattr(AD.urllib.request, "urlopen", urlopen)
    exprs, note = AD.generate_openrouter_candidates(3, api_key="sk-or-test")
    assert exprs == [] and "unavailable" in note and "sk-or-test" not in note


def test_full_gate_fails_closed_on_a_nan_metric():
    stress = {"geo_monthly_pct": 0.6}
    assert AD._check_full_gates(GOOD_FULL, stress, venue="futures")[0]
    for k in list(GOOD_FULL) + ["stress"]:
        base, st = (GOOD_FULL, {"geo_monthly_pct": float("nan")}) if k == "stress" else (
            dict(GOOD_FULL, **{k: float("nan")}), stress)
        ok, why = AD._check_full_gates(base, st, venue="futures")
        assert not ok and "non-finite" in why, k


def test_only_ideas_admitted_on_the_locked_window_are_quoted_to_the_model(tmp_path, monkeypatch):
    q = tmp_path / "q.json"
    q.write_text(json.dumps([{"expr": "dvol_z20 * 0.5", "venue": "spot", "role": "overlay"},  # before the lock
                             {"expr": "btc_vrp * 0.5", "venue": "spot", "role": "overlay", "holdout_locked": True}]))
    seen = {}

    def gen(**k):
        seen["fb"] = k["recent_feedback"]
        return [], {"llamacpp": None, "openrouter": None, "ollama": None}

    monkeypatch.setattr(AD, "generate_candidates", gen)
    AD.run_discovery(venue="spot", dry_run_synth=True, state_path=str(tmp_path / "s.json"), shadow_path=str(q),
                     log_path=str(tmp_path / "l.jsonl"))
    quoted = " ".join(seen["fb"])
    assert "btc_vrp * 0.5" in quoted and "dvol_z20" not in quoted


def test_sanitize_gives_up_on_a_huge_line_instead_of_stalling():
    t = time.time()
    assert AD._sanitize_expr("a" + " " * 200_000 + "b") == ""
    assert time.time() - t < 0.5


def test_openrouter_sends_muse_ember_at_high_effort_with_a_zero_price_cap_and_refuses_paid_models(monkeypatch):
    sent = []

    def urlopen(req, timeout=None):
        sent.append(json.loads(req.data))
        return _Resp(json.dumps({"choices": [{"message": {"content": '["tanh(dvol_z20)"]'}}]}).encode())

    monkeypatch.setattr(AD.urllib.request, "urlopen", urlopen)
    assert AD.generate_openrouter_candidates(1, api_key="sk-or-test") == (["tanh(dvol_z20)"], None)
    body = sent[0]
    assert body["model"] == "nvidia/nemotron-3-ultra-550b-a55b:free" and body["reasoning"] == {"effort": "high"}
    assert body["provider"]["max_price"] == {"prompt": 0, "completion": 0}
    exprs, note = AD.generate_openrouter_candidates(1, api_key="sk-or-test", model="meta/muse-ember")
    assert exprs == [] and "non-free" in note and len(sent) == 1


def test_elite_grid_keeps_the_best_scored_idea_per_cell_and_ignores_old_or_unscored_rows(tmp_path):
    def row(expr, score=None, ts="2026-12-31T00:41:00+00:00", locked=True):
        cv = None if score is None else {"median_fold_sharpe": score}
        return json.dumps({"expr": expr, "cv_summary": cv, "timestamp_utc": ts, "holdout_locked": locked})

    a, b, c = "0.875 + tanh(btc_fund_z20)", "0.875 + 0.5 * tanh(btc_fund_z20)", "0.875 - clip(dvol_z20, 0.0, 2.0)"
    log = tmp_path / "log.jsonl"
    log.write_text("\n".join([
        row(a, 0.5), row(b, 0.9), row(c, 0.2),
        row("0.875 + tanh(stable_flow_21d)", 3.0, ts="2026-12-29T00:41:00+00:00"),  # scored on BTC/ETH alone, before PREREG89
        row("0.875 + tanh(fund_spread_be)"),  # rejected before CV: no score
        row("0.875 + tanh(alt_breadth_20d)", 2.0, locked=False),  # scored on the old unlocked window
        "not json",
    ]) + "\n")
    elites, scored = AD.load_elites(str(log))
    assert elites == {("positioning", 0): (0.9, b), ("vol", 0): (0.2, c)} and len(scored) == 3
    text = AD.evolve_block(str(log), seed=1, now=0)
    assert "- parent: " in text and b in text and c in text
    assert AD.evolve_block(str(tmp_path / "missing.jsonl"), seed=1) == ""
    assert "Evolve: X" in AD._build_alpha_prompt(6, evolve="\nEvolve: X")
    assert AD.elite_cell("where(btc_vrp > 0, tanh(btc_ret5), 0.5)") == ("vol", 0)  # a tie goes to the non-trend family


def test_mutation_keeps_a_parent_input_swaps_only_to_non_trend_families_and_stays_valid():
    parent = "0.875 + 0.9 * tanh(ema(btc_vrp, 10)) - 0.5 * clip(btc_fund_z20, 0.0, 2.0) + 0.1 * btc_ret5"
    names = lambda e: [n for n in re.findall(r"[a-z_][a-z0-9_]*", e) if n in AD.FEATURE_FAMILY]  # noqa: E731
    kids = {AD.mutate(parent, np.random.default_rng(seed)) for seed in range(40)} - {None}
    assert len(kids) >= 30  # distinct children, not copies of one edit
    for child in kids:
        AD.SafeAlphaEvaluator.validate(child)
        diff = [(a, b) for a, b in zip(names(parent), names(child)) if a != b]
        assert 0 <= len(diff) <= 2 and len(names(child)) == 3, child  # at least one parent input stays
        assert all(AD.FEATURE_FAMILY[b] not in ("trend", AD.FEATURE_FAMILY[a]) for a, b in diff)
    assert AD.mutate("0.875 + 0.0", np.random.default_rng(0)) is None


def test_mutants_join_the_pool_and_trials_stop_at_the_run_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(AD, "_book_trend", lambda btc, eth: btc["c"] / btc["c"].rolling(50, min_periods=1).mean() - 1)
    monkeypatch.setattr(AD, "generate_symbolic_candidates", lambda n_candidates, seed=42: ["0.875 + 0.2 * btc_ret1"])
    monkeypatch.setattr(AD, "evaluate_purged_cv", lambda *a, **k: {
        "fold_sharpes": [0.0] * 5, "median_fold_sharpe": 0.0, "positive_folds": 0, "passed": False})
    log = tmp_path / "l.jsonl"
    log.write_text("".join(json.dumps({
        "expr": e, "cv_summary": {"median_fold_sharpe": sc}, "timestamp_utc": "2026-12-31T00:41:00+00:00",
        "holdout_locked": True, "venue": "spot", "role": "overlay", "reject_reason": "PURGED_CV_GATE: x",
    }) + "\n" for e, sc in (("0.875 + tanh(btc_vol_z20 * 2.0)", 0.4), ("0.875 - tanh(btc_signed_flow5)", 0.2))))
    s = AD.run_discovery(n_candidates=2, mode="symbolic", venue="spot", dry_run_synth=True,
                         state_path=str(tmp_path / "s.json"), shadow_path=str(tmp_path / "q.json"), log_path=str(log))
    sources = [r["source"] for r in s["results"]]
    charged = sum(r["reject_reason"].startswith(("PURGED_CV_GATE", "FULL_GATE")) or r["accepted"] for r in s["results"])
    assert "mutation" in sources and charged <= 2
    assert s["n_trials_total"] == AD.INITIAL_TRIALS + charged

    # three ideas that pass the free gates, budget two: the third is not charged and not logged
    monkeypatch.setattr(AD, "mutate_elites", lambda *a, **k: ["0.875 - 0.8 * clip(btc_vol_z20, 0.0, 2.0)"])
    monkeypatch.setattr(AD, "generate_symbolic_candidates", lambda n_candidates, seed=42: [
        "1.0 + 0.3 * tanh(btc_ret1 * 20.0)", "0.875 + 0.6 * tanh(btc_signed_flow5 * 3.0)"])
    s = AD.run_discovery(n_candidates=2, mode="symbolic", venue="spot", dry_run_synth=True,
                         state_path=str(tmp_path / "s2.json"), shadow_path=str(tmp_path / "q2.json"),
                         log_path=str(tmp_path / "l2.jsonl"))
    assert s["n_trials_total"] == AD.INITIAL_TRIALS + 2 and len(s["results"]) == 2


def test_openrouter_falls_back_to_the_next_free_model_and_names_the_miss(monkeypatch):
    calls = []

    def fake(n_candidates, model, **kw):
        calls.append(model)
        return ([], "openrouter rate limited (429): x") if model == AD.DEFAULT_OPENROUTER_MODEL else (
            ["0.875 + 0.2 * tanh(btc_vrp)"], None)

    monkeypatch.setattr(AD, "generate_openrouter_candidates", fake)
    pairs, notes = AD.generate_candidates(n_candidates=1, mode="openrouter")
    assert calls == [AD.DEFAULT_OPENROUTER_MODEL, AD.OPENROUTER_FALLBACKS[0]]
    assert pairs == [("0.875 + 0.2 * tanh(btc_vrp)", f"openrouter:{AD.OPENROUTER_FALLBACKS[0]}")]
    assert AD.DEFAULT_OPENROUTER_MODEL in notes["openrouter"]
    assert all(m.endswith(":free") or m == "openrouter/free" for m in AD.OPENROUTER_FALLBACKS)


def test_untraded_coin_data_ends_before_the_holdout_and_the_gate_fails_closed():
    for c in (c for pr in AD.UNTRADED for c in pr):
        df = pd.read_csv(os.path.join(AD.UNTRADED_DIR, f"{c}-USD_1D.csv"), index_col=0, parse_dates=True)
        assert df.index.max() < AD.lab.DISCOVERY_END and len(df) > 1500
    costs = type("C", (), {"taker_bps": 2.0, "slip_bps": 1.0, "funding_bps_h": 0.0})
    assert AD.untraded_check({"untraded": None}, "0.875", "overlay", costs) == {
        "passed": False, "note": "untraded-coin data missing"}


def test_untraded_rejects_count_as_trials_and_never_reach_the_prompt(tmp_path):
    log = tmp_path / "l.jsonl"
    log.write_text(json.dumps({"expr": "0.875 + tanh(btc_vrp)", "holdout_locked": True, "venue": "spot",
                               "role": "overlay", "accepted": False,
                               "reject_reason": "UNTRADED_GATE: LTC/LINK median_sharpe=-0.4, pos_folds=1/5"}) + "\n")
    assert AD._tested_keys(str(log))[("0.875 + tanh(btc_vrp)", "spot", "overlay")] is True
    assert AD._load_recent_feedback(str(log)) == []


def test_prune_moves_only_ideas_whose_check_ran_and_failed(tmp_path, monkeypatch):
    q = tmp_path / "shadow_candidates.json"
    q.write_text(json.dumps([{"expr": e, "venue": "spot", "status": "SHADOW_PAPER_ONLY"} for e in ("good", "bad", "odd")]))
    verdicts = {"good": {"passed": True, "median_fold_sharpe": 0.3},
                "bad": {"passed": False, "median_fold_sharpe": -0.4, "positive_folds": 1},
                "odd": {"passed": False, "note": "cannot evaluate on untraded coins"}}
    monkeypatch.setattr(AD, "untraded_check", lambda ctx, expr, role, costs: verdicts[expr])
    lab = type("L", (), {"US_SPOT": None, "US_FUTURES": None})
    with pytest.raises(RuntimeError):
        AD.prune_shadow_queue(str(q), {"untraded": None, "lab": lab})
    assert AD.prune_shadow_queue(str(q), {"untraded": {}, "lab": lab}) == (2, 1)
    assert [e["expr"] for e in json.loads(q.read_text())] == ["good", "odd"]
    gone = json.loads((tmp_path / "shadow_removed.json").read_text())
    assert [(e["expr"], e["status"]) for e in gone] == [("bad", "REMOVED_UNTRADED_GATE")]


def test_sanitize_drops_only_surplus_closing_brackets():
    assert AD._sanitize_expr("where((a > 1) & (b < 2), tanh(c), -1.46))") == "where((a > 1) & (b < 2), tanh(c), -1.46)"
    assert AD._sanitize_expr("tanh(ema(x, 3))") == "tanh(ema(x, 3))"
    assert AD._sanitize_expr("tanh((x)") == "tanh((x)"  # short of a bracket: left for the AST gate to reject


def test_a_variant_of_a_paper_queued_idea_is_rejected_free(tmp_path, monkeypatch):
    queued, variant = "0.875 + 0.5 * tanh(btc_vol_z20)", "0.875 + 0.5 * tanh(btc_vol_z20) + 0.3 * tanh(btc_ret5 * 20.0)"
    monkeypatch.setattr(AD, "_book_trend", lambda btc, eth: btc["c"] * 0.0)
    monkeypatch.setattr(AD, "mutate_elites", lambda *a, **k: [])
    monkeypatch.setattr(AD, "generate_symbolic_candidates", lambda n_candidates, seed=42: [variant])
    q = tmp_path / "q.json"
    q.write_text(json.dumps([{"expr": queued, "venue": "spot", "role": "overlay", "status": "SHADOW_PAPER_ONLY"}]))
    s = AD.run_discovery(n_candidates=1, mode="symbolic", venue="spot", dry_run_synth=True,
                         state_path=str(tmp_path / "s.json"), shadow_path=str(q), log_path=str(tmp_path / "l.jsonl"))
    assert s["results"][0]["reject_reason"].startswith("QUEUE_TWIN_GATE")
    assert s["n_trials_total"] == AD.INITIAL_TRIALS  # free: no trial charged


def test_openrouter_budget_caps_requests_per_utc_day_and_a_quota_429_spends_it(tmp_path, monkeypatch):
    b = str(tmp_path / "budget.json")
    monkeypatch.setattr(AD, "OR_MIN_GAP_S", 0.0)
    monkeypatch.setattr(AD, "OR_DAILY_CAP", 3)
    assert [AD._or_spend(b) for _ in range(4)] == [True, True, True, False]
    assert AD._or_used(b) == 3
    calls = []
    monkeypatch.setattr(AD.urllib.request, "urlopen", lambda req, timeout=None: calls.append(1))
    exprs, note = AD.generate_openrouter_candidates(3, api_key="k", budget_path=b)
    assert exprs == [] and "budget" in note and not calls  # nothing sent once the day's budget is spent

    import io
    b2 = str(tmp_path / "b2.json")

    def quota(req, timeout=None):
        raise AD.urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {},
                                        io.BytesIO(b'{"error":"Rate limit exceeded: free-models-per-day"}'))

    monkeypatch.setattr(AD.urllib.request, "urlopen", quota)
    assert "daily quota" in AD.generate_openrouter_candidates(3, api_key="k", budget_path=b2)[1]
    assert AD._or_used(b2) == AD.OR_DAILY_CAP


def test_loop_stops_at_the_target_count_and_on_idle_rounds(tmp_path, monkeypatch):
    rounds = []

    def fake_run(**kw):
        rounds.append((kw["mode"], kw["island"]))
        st = AD._load_state(kw["state_path"])
        st["n_trials"] += 0 if len(rounds) > 2 else 3  # rounds 3+ find nothing new
        AD._save_json(kw["state_path"], st)
        src = "mutation" if len(rounds) == 2 else f"{kw['mode']}:m"  # OpenRouter gives no idea in round 2
        return {"n_trials_total": st["n_trials"], "evaluated": 3, "accepted": 0, "llamacpp_note": None,
                "openrouter_note": None, "results": [{"source": src}]}

    monkeypatch.setattr(AD, "run_discovery", fake_run)
    monkeypatch.setattr(AD, "distinct_paper_ideas", lambda *a: 1)
    sp = str(tmp_path / "s.json")
    res = AD.run_loop(target=5, state_path=sp, shadow_path=str(tmp_path / "q.json"), dry_run_synth=True)
    assert res["stop"].startswith("two rounds in a row") and res["trials_used"] == 6
    assert [m for m, _ in rounds] == ["openrouter", "openrouter", "llamacpp", "openrouter"]
    assert [i for _, i in rounds] == [0, 1, 2, 0]  # islands in turn
    monkeypatch.setattr(AD, "distinct_paper_ideas", lambda *a: 5)
    assert AD.run_loop(target=5, state_path=sp, shadow_path=str(tmp_path / "q.json"),
                       dry_run_synth=True)["stop"].startswith("target reached")


def test_distinct_count_merges_twins_and_skips_killed_ideas(tmp_path):
    f = pd.DataFrame({"btc_vol_z20": np.sin(np.arange(300) / 7.0), "btc_ret5": np.cos(np.arange(300) / 3.0)})
    q = tmp_path / "shadow_candidates.json"
    q.write_text(json.dumps([{"expr": e, "venue": "spot", "role": "overlay", "status": "SHADOW_PAPER_ONLY"} for e in (
        "0.875 + 0.5 * tanh(btc_vol_z20)", "0.875 + 0.6 * tanh(btc_vol_z20)", "0.875 + 0.5 * tanh(btc_ret5)")]))
    assert AD.distinct_paper_ideas(str(q), f) == 2
    (tmp_path / "shadow_paper_state.json").write_text(json.dumps(
        {"candidates": [{"expr": "0.875 + 0.5 * tanh(btc_ret5)", "health": "KILLED"}]}))
    assert AD.distinct_paper_ideas(str(q), f) == 1


def test_islands_keep_their_own_elites_and_old_rows_hash_to_one():
    rec = {"expr": "0.875 + tanh(btc_vrp)"}
    assert AD._island(rec, rec["expr"]) == AD._island(dict(rec), rec["expr"]) in range(AD.ISLANDS)
    assert AD._island({"island": 2}, "x") == 2


def test_second_run_on_the_same_state_file_refuses_to_start(tmp_path, monkeypatch):
    state = tmp_path / "state.json"
    monkeypatch.setattr(AD, "run_discovery", lambda **k: pytest.fail("ran while another run held the lock"))
    monkeypatch.setattr("sys.argv", ["auto_discover.py", "--mode", "symbolic", "--state-path", str(state)])
    with open(str(state) + ".lock", "w") as held:
        AD.fcntl.flock(held, AD.fcntl.LOCK_EX | AD.fcntl.LOCK_NB)
        with pytest.raises(SystemExit, match="another auto_discover run"):
            AD.main()


def test_run_killed_after_charge_does_not_charge_again(tmp_path, monkeypatch):
    """A run killed between the trial charge and its log line must not charge the same idea next night."""
    expr = "ema(btc_sma50_dist, 10) * 3.0"
    monkeypatch.setattr(AD, "generate_symbolic_candidates", lambda n_candidates, seed=42: [expr])
    monkeypatch.setattr(AD, "mutate_elites", lambda *a, **k: [])
    monkeypatch.setattr(AD, "evaluate_purged_cv", lambda *a, **k: {
        "fold_sharpes": [1.5] * 5, "median_fold_sharpe": 1.5, "positive_folds": 5, "passed": True})

    class Killed(BaseException):  # stands in for an OOM kill inside the full gate
        pass

    def killed(*a, **k):
        raise Killed
    monkeypatch.setattr(AD, "_evaluate_synthetic_full", killed)
    paths = dict(state_path=str(tmp_path / "s.json"), shadow_path=str(tmp_path / "q.json"),
                 log_path=str(tmp_path / "l.jsonl"))
    kw = dict(n_candidates=1, mode="symbolic", role="overlay", venue="spot", dry_run_synth=True, **paths)
    with pytest.raises(Killed):
        AD.run_discovery(**kw)
    s = AD.run_discovery(**kw)
    assert s["n_trials_total"] == AD.INITIAL_TRIALS + 1
    assert s["results"][0]["reject_reason"].startswith("REPEAT_GATE")


def test_lost_state_with_a_trial_log_stops_instead_of_resetting_the_count(tmp_path):
    (tmp_path / "auto_discover_log.jsonl").write_text('{"expr": "x"}\n')
    with pytest.raises(SystemExit):
        AD._load_state(str(tmp_path / "auto_discover_state.json"))
    (tmp_path / "auto_discover_state.json").write_text("{}")
    with pytest.raises(SystemExit):
        AD._load_state(str(tmp_path / "auto_discover_state.json"))


def test_damaged_openrouter_budget_counts_the_day_as_spent(tmp_path):
    b = tmp_path / "budget.json"
    b.write_text('{"day": "20')
    assert AD._or_spend(str(b)) is False and AD._or_spend(str(b)) is False


def test_or_budget_non_dict_and_bad_used_fail_closed(tmp_path, monkeypatch):
    """R10-5 MUST-1: _or_used must not crash (or return 0) on a damaged budget file."""
    monkeypatch.setattr(AD, "OR_MIN_GAP_S", 0.0)
    today = AD.dt.datetime.now(AD.dt.timezone.utc).strftime("%Y-%m-%d")
    for payload in ("123", '"x"', "[1,2]", "true",
                    json.dumps({"day": today, "used": "abc"}),
                    json.dumps({"day": today, "used": True}),
                    json.dumps({"day": today, "used": 1.5}),
                    json.dumps({"day": today, "used": None})):
        b = tmp_path / "budget.json"
        b.write_text(payload)
        assert AD._or_used(str(b)) == AD.OR_DAILY_CAP, payload  # fail closed: day counted spent
        assert AD._or_spend(str(b)) is False, payload
    # a well-formed budget still reads and spends normally
    b = tmp_path / "budget.json"
    b.write_text(json.dumps({"day": today, "used": 2, "last": 0.0}))
    assert AD._or_used(str(b)) == 2
    assert AD._or_spend(str(b)) is True and AD._or_used(str(b)) == 3
    # missing file: nothing spent yet (first run), spend creates it
    missing = str(tmp_path / "nope.json")
    assert AD._or_used(missing) == 0 and AD._or_spend(missing) is True


def test_truncated_state_hits_the_log_guard_not_a_traceback(tmp_path):
    """R10-5 MUST-2: truncated JSON state must reach the SystemExit guard."""
    (tmp_path / "auto_discover_log.jsonl").write_text('{"expr": "x"}\n')
    (tmp_path / "auto_discover_state.json").write_text('{"n_trials":')
    with pytest.raises(SystemExit, match="restore the"):
        AD._load_state(str(tmp_path / "auto_discover_state.json"))
    # truncated state with no trial log reseeds cleanly instead of crashing
    (tmp_path / "auto_discover_log.jsonl").write_text("")
    st = AD._load_state(str(tmp_path / "auto_discover_state.json"))
    assert st["n_trials"] == AD.INITIAL_TRIALS


def test_funding_skew_z20_allowed_positioned_and_causal():
    assert "funding_skew_z20" in AD.ALLOWED_FEATURES
    assert AD.FEATURE_FAMILY["funding_skew_z20"] == "positioning"
    idx = pd.date_range("2024-01-01", periods=60, freq="1D", tz="UTC")
    rng = np.random.default_rng(7)
    base = pd.Series(rng.normal(0.0, 2.0, size=60), index=idx)
    shocked = base.copy()
    shocked.iloc[30:] = shocked.iloc[30:] + 50.0

    z1 = AD.compute_funding_skew_z20(base)
    z2 = AD.compute_funding_skew_z20(shocked)
    assert np.all(np.isfinite(z1.to_numpy()))
    assert np.allclose(z1.iloc[:30].to_numpy(), z2.iloc[:30].to_numpy(), atol=1e-12, rtol=1e-12)
    assert z1.iloc[:4].eq(0.0).all()

    s1 = AD.SafeAlphaEvaluator.evaluate("funding_skew_z20", pd.DataFrame({"fund_spread_be": base}))
    s2 = AD.SafeAlphaEvaluator.evaluate("funding_skew_z20", pd.DataFrame({"fund_spread_be": shocked}))
    assert np.allclose(s1.iloc[:30].to_numpy(), s2.iloc[:30].to_numpy(), atol=1e-12, rtol=1e-12)
    ok, msg = AD.check_causality_sandbox("funding_skew_z20")
    assert ok, msg


def test_failed_ideas_do_not_block_a_related_one_but_a_queued_idea_does():
    rng = np.random.default_rng(11)
    n = 300
    idx = pd.date_range("2024-01-01", periods=n, freq="1D", tz="UTC")
    features = pd.DataFrame({"btc_ret1": rng.normal(0.0, 1.0, size=n)}, index=idx)
    sig = AD.SafeAlphaEvaluator.evaluate("btc_ret1", features).to_numpy()
    # Two ideas tested before, each correlated 0.70-0.90 with the new one
    q1 = 0.85 * sig + 0.52 * rng.normal(0.0, sig.std(), size=n)
    q2 = -0.82 * sig + 0.57 * rng.normal(0.0, sig.std(), size=n)
    trend = np.sin(np.linspace(0, 40, n))
    assert AD.free_gate("btc_ret1", features, {"q1": q1, "q2": q2}, {}, trend)[0] == ""
    assert AD.free_gate("btc_ret1", features, {"q1": q1, "q2": q2}, {"q1": q1}, trend)[0].startswith("QUEUE_TWIN_GATE")


def test_torn_files_after_a_power_cut_do_not_stop_the_night_or_eat_a_record(tmp_path):
    shadow = tmp_path / "shadow_candidates.json"
    shadow.write_text(json.dumps([{"expr": "x", "status": "SHADOW_PAPER_ONLY"}]))
    (tmp_path / "shadow_paper_state.json").write_text("")
    assert AD.distinct_paper_ideas(str(shadow), None, venue="futures") == 1
    log = tmp_path / "log.jsonl"
    log.write_text('{"expr": "a"}\n{"expr": "to')
    AD._append_jsonl(str(log), {"expr": "b"})
    AD._append_jsonl(str(log), {"expr": "c"})
    assert log.read_text().splitlines()[2:] == ['{"expr": "b"}', '{"expr": "c"}']


def _wide_market(informed=6):
    """Six pairs whose overlay input knows the next day's direction in the first `informed` pairs, noise in the rest."""
    pairs = {}
    for i, pr in enumerate(AD.WIDE_PAIRS):
        btc, eth, base, nxt = _cv_market()
        noise = np.random.default_rng(i + 1).choice([-1.0, 1.0], len(btc))
        x = nxt.to_numpy(dtype=float) if i < informed else noise
        f = pd.DataFrame({"btc_vrp": x}, index=btc.index)
        pairs["/".join(pr)] = {"btc": btc, "eth": eth, "features": f, "base": [base, base]}
    return pairs


def test_wide_passes_an_edge_on_every_pair_and_fails_noise_leverage_and_a_one_pair_edge():
    ok = AD.evaluate_wide(_wide_market(), "0.875 + btc_vrp", 1600, 0.65)
    assert ok["cv"]["passed"] and ok["cv"]["shift_p"] == 0.025 and ok["metrics"]["positive_pairs"] == 6
    assert ok["metrics"]["deflated_sharpe"] >= 0.8 and ok["metrics"]["stress_gain_ann_pct"] > 0
    noise = AD.evaluate_wide(_wide_market(0), "0.875 + btc_vrp", 1600, 0.65)
    assert not noise["cv"]["passed"] or noise["reasons"]
    lever = AD.evaluate_wide(_wide_market(), "3.0 + 0.0 * btc_vrp", 1600, 0.65)
    assert not lever["cv"]["passed"] and abs(lever["metrics"]["sharpe"]) < 1e-6
    one = AD.evaluate_wide(_wide_market(1), "0.875 + btc_vrp", 1600, 0.65)
    assert any("pairs gain" in r for r in one["reasons"]), one
    assert any("turnover" in r for r in AD.evaluate_wide(_wide_market(), "0.875 + btc_vrp", 1600, 0.0)["reasons"])


def test_wide_on_one_pair_matches_the_old_gate():
    pairs = {"BTC/ETH": _wide_market()["BTC/ETH"]}
    p = pairs["BTC/ETH"]
    sig = AD.SafeAlphaEvaluator.evaluate("0.875 + btc_vrp", p["features"], role="overlay")
    old = AD.evaluate_purged_cv(p["btc"], p["eth"], sig, *p["base"], role="overlay", taker_bps=2.0, slip_bps=5.0)
    new = AD.evaluate_wide(pairs, "0.875 + btc_vrp", 1600, 0.65)["cv"]
    assert {k: new[k] for k in old} == old


def test_wide_coin_files_end_before_the_holdout_and_cover_the_window():
    for c in AD.WIDE_ALTS:
        df = pd.read_csv(os.path.join(AD.UNTRADED_DIR, f"{c}-USD_1D.csv"), index_col=0, parse_dates=True)
        assert df.index.max() < AD.lab.DISCOVERY_END and df.index.min() < pd.Timestamp("2019-12-01", tz="UTC")
        assert len(df) == (df.index[-1] - df.index[0]).days + 1 and (df > 0).all().all(), c


def test_wide_never_charges_an_idea_the_old_search_already_tried(tmp_path, monkeypatch):
    monkeypatch.setattr(AD, "_book_trend", lambda btc, eth: btc["c"] / btc["c"].rolling(50, min_periods=1).mean() - 1)
    old, new = "0.875 + tanh(btc_vol_z20 * 2.0)", "0.875 - tanh(btc_signed_flow5)"
    monkeypatch.setattr(AD, "mutate_elites", lambda *a, **k: [])
    monkeypatch.setattr(AD, "generate_symbolic_candidates", lambda n_candidates, seed=42: [
        old, "0.875 + 1.01 * tanh(btc_vol_z20 * 2.0)", new])
    log = tmp_path / "l.jsonl"
    log.write_text(json.dumps({"expr": old, "holdout_locked": True, "venue": "spot", "role": "overlay",
                               "timestamp_utc": "2026-12-20T00:41:00+00:00", "reject_reason": "PURGED_CV_GATE: x"}) + "\n")
    s = AD.run_discovery(n_candidates=3, mode="symbolic", venue="wide", dry_run_synth=True,
                         state_path=str(tmp_path / "s.json"), shadow_path=str(tmp_path / "q.json"), log_path=str(log))
    why = {r["expr"]: r["reject_reason"].split(":")[0] for r in s["results"]}
    assert why[old] == "REPEAT_GATE" and why["0.875 + 1.01 * tanh(btc_vol_z20 * 2.0)"] == "NOVELTY_GATE"
    assert s["n_trials_total"] == AD.INITIAL_TRIALS + 1
