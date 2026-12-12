"""PREREG86 checks 1, 2 and 4: what an evolved positions() may contain, and running it in a child process with a
60 s limit. Kept free of the lab imports so the child starts fast."""
from __future__ import annotations

import ast
import importlib.util
import multiprocessing as mp
import re

import numpy as np

# Check 1: no files, network, eval, imports or lab/evaluator/cache names (oe_mutate's list without pandas, which the
# rule may use, plus numpy/pandas file readers and writers and dunder names, which reach the same places).
BANNED = re.compile(
    r"\b(open|exec|eval|compile|__import__|import|globals|locals|vars|getattr|setattr|delattr|breakpoint|input|"
    r"subprocess|os|sys|socket|urllib|requests|pickle|read_\w+|load\w*|fromfile|fromregex|genfromtxt|memmap|"
    r"DataSource|tofile|save\w*|dump\w*|to_(?:csv|pickle|parquet|json|excel|hdf|sql|feather|xml|stata|orc|html|"
    r"latex|markdown|string|clipboard)|"
    r"HDFStore|ExcelFile|io|lib|evaluate\w*|_evaluate\w*|_load\w*|lab|cache|run_round\w*|auto_discover|AD|"
    r"sandbox|strategies\w*|__\w+__)\b")
# Check 2: no calendar. The registered names, then other ways to the dates (stricter, same intent).
CALENDAR = {"index", "loc", "iloc", "at", "iat", "Timestamp", "datetime", "to_datetime", "date", "year", "month",
            "day", "strftime",
            "reset_index", "axes", "dt", "to_period", "to_pydatetime", "dayofweek", "weekday", "dayofyear", "quarter",
            "week", "isocalendar", "normalize", "tz", "tz_convert", "tz_localize", "freq", "timestamp", "Timedelta",
            "DatetimeIndex", "date_range", "period_range"}
MAX_NUM = 400
CALL_LIMIT_S = 60


class CheckError(Exception):
    """A program broke a PREREG86 check: it scores 0."""


def block(src: str) -> str:
    m = re.search(r"# EVOLVE-BLOCK-START(.*)# EVOLVE-BLOCK-END", src, re.S)
    if not m:
        raise CheckError("no EVOLVE-BLOCK")
    return m.group(1)


def code_error(src: str) -> str | None:
    """Checks 1 and 2 on the EVOLVE-BLOCK: None when clean, else why not."""
    try:
        code = block(src)
        tree = ast.parse(code)
    except (CheckError, SyntaxError) as exc:
        return f"cannot read the block: {exc}"[:200]
    bare = re.sub(r'""".*?"""|\'\'\'.*?\'\'\'|"[^"\n]*"|\'[^\'\n]*\'|#[^\n]*', "", code, flags=re.S)
    if bad := BANNED.search(bare):
        return f"check 1: forbidden name {bad.group(0)}"
    for n in ast.walk(tree):
        name = n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute) else None
        if name and BANNED.fullmatch(name):  # names inside f-string braces, which the text check strips
            return f"check 1: forbidden name {name}"
        if name in CALENDAR:
            return f"check 2: calendar name {name}"
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool) \
                and abs(n.value) > MAX_NUM:
            return f"check 2: number {n.value} above {MAX_NUM}"
    return None


_MOD = {}


def _call(path: str, px: dict, *extra) -> dict:
    if path not in _MOD:
        spec = importlib.util.spec_from_file_location("cand86", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _MOD[path] = mod
    out = _MOD[path].positions(px, *extra)
    return {c: np.array(out[c], dtype=float) for c in px}  # a copy: pandas views are read-only


class Runner:
    """Runs one program file in a spawned child; every call has CALL_LIMIT_S. Use as a context manager."""

    def __init__(self, path: str):
        self.path = path

    def __enter__(self):
        self.pool = mp.get_context("spawn").Pool(1)
        return self

    def __exit__(self, *exc):
        self.pool.terminate()
        self.pool.join()

    def run(self, px: dict, *extra) -> dict[str, np.ndarray]:
        """Check 4: positions per row, NaN -> 0, each in [0, 1]. `extra` goes to positions() after px."""
        try:
            out = self.pool.apply_async(_call, (self.path, px, *extra)).get(CALL_LIMIT_S)
        except mp.TimeoutError:
            raise CheckError(f"check 4: ran over {CALL_LIMIT_S} s") from None
        except Exception as exc:  # noqa: BLE001 - anything the program raises scores 0
            raise CheckError(f"check 4: raised {type(exc).__name__}: {exc}"[:200]) from None
        for c, p in out.items():
            if p.shape != (len(px[c]),):
                raise CheckError(f"check 4: {c} has shape {p.shape}, rows {len(px[c])}")
            p[np.isnan(p)] = 0.0
            if not np.all((p >= 0.0) & (p <= 1.0)):
                raise CheckError(f"check 4: {c} position outside [0, 1]")
        return out
