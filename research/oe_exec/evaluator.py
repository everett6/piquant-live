"""OpenEvolve evaluator for the execution path's per-event decision math (initial_program.go says which).

The candidate's EVOLVE-BLOCK replaces Combine and UpdateAndCombine in a temp copy of
internal/models/common/meta_hedge.go, next to exec_test.go. It scores 0 unless every test passes: the same float64
bits as today's code for the result, the returned weights and every state field over 200k random steps (fresh,
zero-value, odd-setting and garbage ensembles; NaN, Inf, signed zero, clipped losses), and no allocations. Then
today's and the candidate's test binaries run alternately on cores the model server does not use;
score = today's ns / candidate's ns per call (min of 5 runs each). The block may use only the math package.
"""
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "..", "internal", "models", "common", "meta_hedge.go")
GO = os.path.expanduser("~/.local/go/bin/go")
BENCH_CPUS = "20-23"  # llama-server runs under taskset -c 0-15
RUNS = 5
BENCH = PI_BENCH = "^BenchmarkUpdateAndCombine$"
# Compile-time is the sandbox: these are the only ways a block could reach past its fixed imports or run on its own.
BANNED = re.compile(r"\bimport\b|//\s*go:|\bunsafe\b|\bfunc\s+init\b|\bpackage\b|\bgo\s+(func\b|\w+\s*\()|\bC\.")
START = "// Combine computes the weighted meta-forecast"
ENV = {**os.environ, "GOTOOLCHAIN": "local", "CGO_ENABLED": "0", "GOFLAGS": "-mod=mod"}


def _build(dst: str, block: str | None) -> None:
    os.makedirs(dst)
    with open(os.path.join(dst, "go.mod"), "w", encoding="utf-8") as fh:
        fh.write("module oeexec\n\ngo 1.22\n")
    with open(os.path.join(HERE, "exec_test.go"), encoding="utf-8") as fh, \
            open(os.path.join(dst, "exec_test.go"), "w", encoding="utf-8") as out:
        out.write(fh.read())
    src = open(SRC, encoding="utf-8").read()
    if block is not None:
        src = src[:src.index(START)] + block.strip("\n") + "\n"
    with open(os.path.join(dst, "meta_hedge.go"), "w", encoding="utf-8") as fh:
        fh.write(src)


def _ns(binary: str) -> float:
    out = subprocess.run(["taskset", "-c", BENCH_CPUS, binary, "-test.run", "^$", "-test.bench", BENCH,
                          "-test.benchtime", "300ms", "-test.cpu", "1"], capture_output=True, text=True,
                         timeout=120, env=ENV).stdout
    m = re.search(r"\s([\d.]+) ns/op", out)
    if not m:
        raise RuntimeError(out[-300:])
    return float(m.group(1))


def evaluate(program_path: str) -> dict:
    text = open(program_path, encoding="utf-8").read()
    m = re.search(r"// EVOLVE-BLOCK-START\n(.*)// EVOLVE-BLOCK-END", text, re.S)
    if not m:
        return {"combined_score": 0.0, "error": "no EVOLVE-BLOCK"}
    block = m.group(1)
    if bad := BANNED.search(block):
        return {"combined_score": 0.0, "error": f"forbidden: {bad.group(0)}"}
    with tempfile.TemporaryDirectory(prefix="oeexec-") as tmp:
        base, cand = os.path.join(tmp, "base"), os.path.join(tmp, "cand")
        _build(base, None)
        _build(cand, block)
        t = subprocess.run([GO, "test", "-count=1", "-timeout", "180s", "."], cwd=cand, capture_output=True,
                           text=True, timeout=300, env=ENV)
        if t.returncode != 0:
            return {"combined_score": 0.0, "error": (t.stdout + t.stderr)[-600:]}
        for d in (base, cand):
            c = subprocess.run([GO, "test", "-c", "-o", os.path.join(d, "k.test"), "."], cwd=d, capture_output=True,
                               text=True, timeout=300, env=ENV)
            if c.returncode != 0:
                return {"combined_score": 0.0, "error": c.stderr[-400:]}
        b_ns, c_ns = [], []
        for _ in range(RUNS):  # alternate, so a busy moment on the machine hits both
            b_ns.append(_ns(os.path.join(base, "k.test")))
            c_ns.append(_ns(os.path.join(cand, "k.test")))
    return {"combined_score": round(min(b_ns) / min(c_ns), 4), "today_ns": min(b_ns), "candidate_ns": min(c_ns)}


if __name__ == "__main__":
    for path in sys.argv[1:]:
        print(path, evaluate(path), flush=True)
