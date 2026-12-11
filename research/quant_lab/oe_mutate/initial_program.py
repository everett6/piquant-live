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
    """Swap one input for one from another non-trend family. None when there is nothing to swap or the
    result breaks the expression rules."""
    tree = ast.parse(expr, mode="eval")
    names = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id in FEATURE_FAMILY]
    if not names:
        return None
    node = names[int(rng.integers(len(names)))]
    pool = [f for f, fam in FEATURE_FAMILY.items() if fam not in ("trend", FEATURE_FAMILY[node.id])]
    node.id = pool[int(rng.integers(len(pool)))]
    child = ast.unparse(tree)
    try:
        SafeAlphaEvaluator.validate(child)
    except UnsafeExpressionError:
        return None
    return child if child != expr else None
# EVOLVE-BLOCK-END
