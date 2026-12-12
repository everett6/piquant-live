"""PREREG87 evaluator: scores a positions(px, f) program on pre-holdout rows (cache.pkl) and logs every program it
scores to scored.jsonl; each line is one charged trial. Only combined_score (and a check's error text) goes back."""
import datetime as dt
import json
import os
import pickle
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import lab  # noqa: E402
import run_round87 as R87  # noqa: E402

_E = None


def evaluate(program_path: str) -> dict:
    global _E
    if _E is None:
        with open(R87.CACHE, "rb") as fh:
            _E = pickle.load(fh)
        assert _E["f"].index.max() < lab.DISCOVERY_END and all(df.index.max() < lab.DISCOVERY_END
                                                               for df in _E["px"].values())
    try:
        res = R87.fitness(program_path, _E)
    except Exception as exc:  # noqa: BLE001 - never raise: OpenEvolve would retry and score it twice
        res = {"combined_score": 0.0, "error": f"evaluator: {type(exc).__name__}: {exc}"[:200]}
    with open(R87.LOG, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), **res,
                             "src": open(program_path, encoding="utf-8").read()}) + "\n")
    return res
