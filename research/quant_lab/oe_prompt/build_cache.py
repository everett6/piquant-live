"""Build cache.pkl for evaluator.py: pre-holdout features, signals of tested and paper-queued ideas, the book's
trend position, the tested keys, and the round contexts (focus inputs, evolve block, feedback) the prompt is built
from: 0-5 to evolve on, 100-111 held out. Usage: python build_cache.py <discover_log.jsonl> <shadow.json>"""
import json
import os
import pickle
import re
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


keys = AD._tested_keys(log)
tested = [e for (e, v, r), ch in keys.items() if ch and (v, r) == ("spot", "overlay")]
paper = [AD._sanitize_expr(x["expr"]) for x in json.load(open(shadow)) if x.get("status") == "SHADOW_PAPER_ONLY"]
feedback, latency = AD._load_recent_feedback(log, limit=5), AD.build_latency_profile(None, "spot")
contexts = {}
for k in list(range(6)) + list(range(100, 112)):
    evolve = AD.evolve_block(log, k, now=0, island=k % AD.ISLANDS)
    parent = re.search(r"- parent: (.*) \(CV median", evolve)
    contexts[k] = {"focus": AD.pick_focus(k, now=k * 3600), "evolve": evolve, "parent": parent and parent.group(1),
                   "feedback": feedback, "latency": latency}
with open(os.path.join(HERE, "cache.pkl"), "wb") as fh:
    pickle.dump({"features": f, "known": sigs(tested + paper), "paper": sigs(paper), "trend": trend,
                 "tested": {e for (e, v, r) in keys if (v, r) == ("spot", "overlay")}, "contexts": contexts}, fh)
print(f"cache: {len(tested)} tested, {len(paper)} paper-queued, {len(contexts)} contexts")
