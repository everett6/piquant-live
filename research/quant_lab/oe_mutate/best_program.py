"""OpenEvolve target: the mutation operator of auto_discover.py. Only the EVOLVE-BLOCK may change.

It turns one elite formula into a nearby new formula. The evaluator scores children on the free gates only
(valid, related to the parent, not flat, not a copy of a tested or paper-queued idea, not a trend copy): no
returns, no data files, no trials.
"""
import ast

import numpy as np

from auto_discover import FEATURE_FAMILY, SafeAlphaEvaluator, UnsafeExpressionError

# EVOLVE-BLOCK-START
def mutate(expr: str, rng: np.random.Generator) -> str | None:
    """Swap 3 features, offset window, flip sign, swap fn."""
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
                if n.func.id == "ema":
                    n.func = ast.Name("roll_mean")
                elif n.func.id == "roll_mean":
                    n.func = ast.Name("ema")
                break
    child = ast.unparse(tree)
    try:
        SafeAlphaEvaluator.validate(child)
    except UnsafeExpressionError:
        return None
    return child if child != expr else None
# EVOLVE-BLOCK-END
