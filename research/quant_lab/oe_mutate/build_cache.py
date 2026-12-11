"""Build cache.pkl for evaluator.py: pre-holdout features, signals of tested and paper-queued ideas, the
book's trend position and the elite parents. Usage: python build_cache.py <discover_log.jsonl> <shadow.json>"""
import json
import os
import pickle
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import auto_discover as AD  # noqa: E402

log, shadow = sys.argv[1], sys.argv[2]
ctx = AD._load_real_market_context()  # cut before the holdout inside
f = ctx["features"]
trend = (0.5 * (ctx["dual_1x"]["BTC"] + ctx["dual_1x"]["ETH"])).reindex(f.index).fillna(0.0).to_numpy()


def sigs(exprs):
    out = {}
    for e in dict.fromkeys(exprs):
        try:
            out[e] = AD.SafeAlphaEvaluator.evaluate(e, f, role="overlay").to_numpy()
        except Exception:  # noqa: BLE001 - older feature names
            pass
    return out


tested = [e for (e, v, r), ch in AD._tested_keys(log).items() if ch and (v, r) == ("spot", "overlay")]
paper = [AD._sanitize_expr(x["expr"]) for x in json.load(open(shadow)) if x.get("status") == "SHADOW_PAPER_ONLY"]
elites, _ = AD.load_elites(log)
parents = [e for _, e in sorted(elites.values(), reverse=True)]
with open(os.path.join(HERE, "cache.pkl"), "wb") as fh:
    pickle.dump({"features": f, "known": sigs(tested + paper), "paper": sigs(paper), "trend": trend,
                 "parents": parents}, fh)
print(f"cache: {len(tested)} tested, {len(paper)} paper-queued, {len(parents)} parents")
