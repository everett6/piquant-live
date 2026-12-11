"""PREREG86 evaluator: scores a positions() program on E (rows up to 2022-12-31, from cache.pkl) and logs every
program it scores to scored.jsonl; each line is one charged trial. Only combined_score (and a check's error text)
goes back to OpenEvolve."""
import datetime as dt
import json
import os
import pickle
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import run_round86 as R86  # noqa: E402

_E = None


def evaluate(program_path: str) -> dict:
    global _E
    if _E is None:
        with open(R86.CACHE, "rb") as fh:
            _E = pickle.load(fh)
        assert _E["btc"].index.max() <= R86.E_END and all(df.index.max() <= R86.E_END for df in _E["px"].values())
    try:
        res = R86.fitness(program_path, _E)
    except Exception as exc:  # noqa: BLE001 - never raise: OpenEvolve would retry and score it twice
        res = {"combined_score": 0.0, "error": f"evaluator: {type(exc).__name__}: {exc}"[:200]}
    with open(R86.LOG, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), **res,
                             "src": open(program_path, encoding="utf-8").read()}) + "\n")
    return res
