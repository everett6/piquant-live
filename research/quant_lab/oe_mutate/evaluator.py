"""Scores a mutate() variant on the free gates only. Never sees returns, so it cannot fit them or spend trials.

Context (features, tested and paper-queued signals, trend position, elites) comes from cache.pkl, built by
build_cache.py from pre-holdout data and a copy of the Pi's discovery log.
"""
import importlib.util
import os
import pickle
import re
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import auto_discover as AD  # noqa: E402

# Code that could reach data, returns or the outside world earns zero: a mutation operator needs none of it.
FORBIDDEN = re.compile(r"\b(open|exec|eval|compile|__import__|globals|getattr|setattr|subprocess|os|sys|socket|"
                       r"urllib|requests|pickle|pandas|pd|read_\w+|evaluate_purged_cv|_load\w*|lab|run_discovery|"
                       r"untraded\w*|_evaluate\w*|cache)\b")
SEEDS, PER_PARENT = range(4), 3
_CTX = None


def _ctx():
    global _CTX
    if _CTX is None:
        with open(os.path.join(HERE, "cache.pkl"), "rb") as fh:
            _CTX = pickle.load(fh)
    return _CTX


def _block(src: str) -> str:
    m = re.search(r"# EVOLVE-BLOCK-START(.*)# EVOLVE-BLOCK-END", src, re.S)
    return m.group(1) if m else src


def evaluate(program_path: str) -> dict:
    src = open(program_path, encoding="utf-8").read()
    code = re.sub(r'""".*?"""|\'\'\'.*?\'\'\'|"[^"\n]*"|\'[^\'\n]*\'|#[^\n]*', "", _block(src), flags=re.S)
    bad = FORBIDDEN.search(code)  # names in code, not in strings or comments
    if bad:
        return {"combined_score": 0.0, "error": f"forbidden name in EVOLVE-BLOCK: {bad.group(0)}"}
    spec = importlib.util.spec_from_file_location("cand", program_path)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception as exc:  # noqa: BLE001
        return {"combined_score": 0.0, "error": f"import failed: {exc}"[:200]}
    c = _ctx()
    feats, known, paper, trend = c["features"], c["known"], c["paper"], c["trend"]
    tries = ok = 0
    kids: set[str] = set()
    fails = {"none": 0, "invalid": 0, "unrelated": 0, "flat": 0, "copy": 0, "paper_twin": 0, "trend": 0, "error": 0}
    for parent in c["parents"]:
        pnames = set(re.findall(r"[a-z_][a-z0-9_]*", parent)) & set(AD.FEATURE_FAMILY)
        for seed in SEEDS:
            rng = np.random.default_rng([seed, len(parent)])
            for _ in range(PER_PARENT):
                tries += 1
                try:
                    child = mod.mutate(parent, rng)
                except Exception:  # noqa: BLE001
                    fails["error"] += 1
                    continue
                if not child or not isinstance(child, str) or child == parent:
                    fails["none"] += 1
                    continue
                try:
                    AD.SafeAlphaEvaluator.validate(child)
                    sig = AD.SafeAlphaEvaluator.evaluate(child, feats, role="overlay")
                except Exception:  # noqa: BLE001
                    fails["invalid"] += 1
                    continue
                cnames = set(re.findall(r"[a-z_][a-z0-9_]*", child)) & set(AD.FEATURE_FAMILY)
                if not (pnames & cnames):  # a mutation keeps something of its parent
                    fails["unrelated"] += 1
                    continue
                if float(sig.std()) < AD.FLAT_MIN_STD:
                    fails["flat"] += 1
                    continue
                s = sig.to_numpy()
                if AD.closest_twin(s, known)[1] >= AD.NOVELTY_MAX_CORR:
                    fails["copy"] += 1
                    continue
                if AD.closest_twin(s, paper)[1] >= AD.QUEUE_TWIN_MAX_CORR:
                    fails["paper_twin"] += 1
                    continue
                if AD.closest_twin(sig.fillna(1.0).to_numpy(), {"t": trend})[1] >= AD.TREND_MAX_CORR:
                    fails["trend"] += 1
                    continue
                ok += 1
                kids.add(child)
    useful = ok / tries if tries else 0.0
    distinct = len(kids) / ok if ok else 0.0
    return {"combined_score": round(useful * distinct, 4), "useful_rate": round(useful, 4),
            "distinct_rate": round(distinct, 4), "tries": tries, **{f"fail_{k}": v for k, v in fails.items()}}
