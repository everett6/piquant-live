"""OpenEvolve evaluator for the Go byte kernels every Binance.US frame goes through (initial_program.go says which).

The candidate's EVOLVE-BLOCK replaces those functions in a temp copy of internal/marketdata
(fast_json.go, l2_book.go and their tests, plus kernel_test.go). It scores 0 unless every test passes: the repo's
strconv equivalence test (300k strings and invalid ones), bit-identical answers to today's parser on quoted, padded,
signed and malformed numbers, the same (stream, data) and skip positions on every prefix and random edits of real
frames (kernel_test.go), and no allocations. Then today's and the candidate's test binaries run
alternately on cores the model server does not use; score = today's ns / candidate's ns on a real 20-level frame
(min of 5 runs each). The block can only use fast_json.go's imports (bytes, strconv, strings, sync).
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
PKG = os.path.join(REPO, "internal", "marketdata")
GO = os.path.expanduser("~/.local/go/bin/go")
BENCH_CPUS = "20-23"  # llama-server runs under taskset -c 0-15
RUNS = 5
BENCH = "^BenchmarkRealDepth20$"
PI_BENCH = "^(BenchmarkRealDepth20|BenchmarkFastParseTrade)$"  # pi_check.sh: install checks 2 and 3
# Compile-time is the sandbox: these are the only ways a block could reach past its fixed imports or run on its own.
BANNED = re.compile(r"\bimport\b|//\s*go:|\bunsafe\b|\bfunc\s+init\b|\bpackage\b|\bgo\s+(func\b|\w+\s*\()|\bC\.")
START = "// parseFastFloat converts ASCII numeric bytes into a float64 with 0 allocations.\nfunc parseFastFloat"
END = "// FastExtractSymbol extracts"
ENV = {**os.environ, "GOTOOLCHAIN": "local", "CGO_ENABLED": "0", "GOFLAGS": "-mod=mod"}


def _build(dst: str, block: str | None) -> None:
    os.makedirs(dst)
    with open(os.path.join(dst, "go.mod"), "w", encoding="utf-8") as fh:
        fh.write("module oekernel\n\ngo 1.22\n")
    for f in ("l2_book.go", "l2_book_test.go", "fast_json_test.go", "fast_float_test.go"):
        shutil.copy(os.path.join(PKG, f), dst)
    shutil.copy(os.path.join(HERE, "kernel_test.go"), dst)
    src = open(os.path.join(PKG, "fast_json.go"), encoding="utf-8").read()
    if block is not None:
        src = src[:src.index(START)] + block.strip("\n") + "\n\n" + src[src.index(END):]
    with open(os.path.join(dst, "fast_json.go"), "w", encoding="utf-8") as fh:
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
    with tempfile.TemporaryDirectory(prefix="oekernel-") as tmp:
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
