"""Scores a prompt for the Pi's local model on the free gates only: of the ideas it asks for, the share that are
new, valid, causal, not flat, and not twins of tested, paper-queued or trend signals (the nightly gates, in their
order). Never sees returns, so it cannot fit them or spend trials. Needs cache.pkl (build_cache.py) and LFM3 v2 on
llama-server :8092 started with --reasoning off, as the Pi's llama-cli runs it.
Compare the seed and the best on the held-out rounds: python evaluator.py initial_program.py best_program.py"""
import importlib.util
import json
import os
import pickle
import re
import sys
import urllib.request
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "oe_engine"))
import auto_discover as AD  # noqa: E402
import sandbox as SB  # noqa: E402

URL, N = "http://127.0.0.1:8092", 6  # the nightly loop asks for 6 a round
TRAIN, TEST = range(6), range(100, 112)
MAX_PROMPT_TOKENS = 3400  # the Pi's llama-cli runs -c 4096 and may write 512
_CTX = None
_FRAME = re.compile(r"(.*# EVOLVE-BLOCK-START).*(# EVOLVE-BLOCK-END.*)", re.S)
SEED_FRAME = _FRAME.match(open(os.path.join(HERE, "initial_program.py"), encoding="utf-8").read()).groups()


def _ctx():
    global _CTX
    if _CTX is None:
        with open(os.path.join(HERE, "cache.pkl"), "rb") as fh:
            _CTX = pickle.load(fh)
    return _CTX


def _tokens(text: str) -> int:
    req = urllib.request.Request(URL + "/tokenize", data=json.dumps({"content": text}).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return len(json.load(resp)["tokens"])


def evaluate(program_path: str, rounds=TRAIN) -> dict:
    block = re.search(r"# EVOLVE-BLOCK-START(.*)# EVOLVE-BLOCK-END", open(program_path, encoding="utf-8").read(), re.S)
    if not block:
        return {"combined_score": 0.0, "error": "no EVOLVE-BLOCK"}
    src = SEED_FRAME[0] + block.group(1) + SEED_FRAME[1]  # only the block is kept: nothing else of a rewrite runs
    if err := SB.code_error(src):
        return {"combined_score": 0.0, "error": err}
    program_path = os.path.join(HERE, "cand.py")  # rewritten each evaluation (gitignored)
    with open(program_path, "w", encoding="utf-8") as fh:
        fh.write(src)
    spec = importlib.util.spec_from_file_location("cand", program_path)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception as exc:  # noqa: BLE001
        return {"combined_score": 0.0, "error": f"import failed: {exc}"[:200]}
    c = _ctx()
    known, tested, ok, fails = dict(c["known"]), set(c["tested"]), 0, Counter()
    for k in rounds:
        x = c["contexts"][k]
        try:
            prompt = mod.build_prompt(N, x["feedback"], x["latency"], focus=x["focus"], evolve=x["evolve"])
        except Exception as exc:  # noqa: BLE001
            return {"combined_score": 0.0, "error": f"build_prompt failed: {exc}"[:200]}
        if not isinstance(prompt, str) or not all(f in prompt for f in x["focus"]) or (
                x["parent"] and x["parent"] not in prompt):
            return {"combined_score": 0.0, "error": "the prompt dropped the round's focus inputs or parent"}
        if (t := _tokens(prompt)) > MAX_PROMPT_TOKENS:
            return {"combined_score": 0.0, "error": f"prompt {t} tokens > {MAX_PROMPT_TOKENS}"}
        exprs, _, _ = AD.generate_llamacpp_candidates(N, llama_url=URL, llama_bin="", prompt_fn=lambda *a: prompt)
        fails["no_reply"] += N - len(exprs)
        for raw in exprs:
            e = AD._sanitize_expr(raw) or raw
            if e in tested:
                fails["repeat"] += 1
                continue
            tested.add(e)
            try:
                AD.SafeAlphaEvaluator.validate(e)
                causal = AD.check_causality_sandbox(e, role="overlay")[0]
                sig = AD.SafeAlphaEvaluator.evaluate(e, c["features"], role="overlay")
            except Exception:  # noqa: BLE001
                fails["invalid"] += 1
                continue
            s = sig.to_numpy()
            gate = ("causal" if not causal else "flat" if not float(sig.std()) >= AD.FLAT_MIN_STD
                    else "copy" if AD.closest_twin(s, known)[1] >= AD.NOVELTY_MAX_CORR
                    else "paper_twin" if AD.closest_twin(s, c["paper"])[1] >= AD.QUEUE_TWIN_MAX_CORR
                    else "trend" if AD.closest_twin(sig.fillna(1.0).to_numpy(), {"t": c["trend"]})[1]
                    >= AD.TREND_MAX_CORR else "")
            if gate:
                fails[gate] += 1
                continue
            ok += 1
            known[e] = s  # a later copy in the same run is not new, as within one night
    asked = N * len(rounds)
    return {"combined_score": round(ok / asked, 4), "passed": ok, "asked": asked,
            **{f"fail_{k}": v for k, v in fails.items()}}


if __name__ == "__main__":
    for path in sys.argv[1:]:
        print(path, evaluate(path, TEST), flush=True)
