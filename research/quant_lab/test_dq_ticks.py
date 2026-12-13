"""Both-ways tests for dq_ticks.py empty/damaged-day guards (synthetic files only).

dq_ticks.py is a script (module-level day = sys.argv[1], C = ~/piquant-collect);
run it as a subprocess with HOME pointed at a tmp collect dir."""
import gzip
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DQ = os.path.join(HERE, "dq_ticks.py")


def _write(path, recs):
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt") as f:
        f.writelines(json.dumps(r) + "\n" for r in recs)


def _run(tmp_path, day="2026-01-02"):
    env = dict(os.environ, HOME=str(tmp_path))
    return subprocess.run([sys.executable, DQ, day], capture_output=True, text=True, env=env, timeout=60)


def test_empty_and_missing_days_report_instead_of_crashing(tmp_path):
    col = tmp_path / "piquant-collect"
    # zero-byte ticks file for AAA (empty day), good ticks for BBB, no book dir content for AAA
    _write(col / "ticks" / "BBB" / "2026-01-02.jsonl.gz",
           [{"t": 1000, "id": 1}, {"t": 2000, "id": 2}])
    (col / "ticks" / "AAA").mkdir(parents=True)
    (col / "ticks" / "AAA" / "2026-01-02.jsonl.gz").write_bytes(b"")
    (col / "book" / "AAA").mkdir(parents=True)
    (col / "book" / "AAA" / "2026-01-02.jsonl.gz").write_bytes(b"")
    _write(col / "book" / "BBB" / "2026-01-02.jsonl.gz",
           [{"t": 1000, "b": [[1, 1]], "a": [[2, 1]]}, {"t": 2000, "b": [[1, 1]], "a": [[2, 1]]}])
    r = _run(tmp_path)
    assert r.returncode == 0, r.stderr
    assert "TICKS AAA" in r.stdout and "n=0 DAMAGED/EMPTY" in r.stdout
    assert "BOOK  AAA" in r.stdout
    assert "TICKS BBB" in r.stdout and "n=       2" in r.stdout  # good feed still reported (width-padded)


def test_missing_day_file_reports_empty(tmp_path):
    col = tmp_path / "piquant-collect"
    (col / "ticks" / "AAA").mkdir(parents=True)
    (col / "book" / "AAA").mkdir(parents=True)
    r = _run(tmp_path)
    assert r.returncode == 0, r.stderr
    assert r.stdout.count("n=0 DAMAGED/EMPTY") == 2
