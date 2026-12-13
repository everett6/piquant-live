#!/usr/bin/env python3
"""Runs on the cloud recorder. Reads a request on stdin and writes a tar of the rows the Pi is missing to stdout.

Request: {"day": "YYYY-MM-DD", "windows": {"ticks/FEED": [[t0_ms, t1_ms], ...], "book/FEED": [...]}}
Feeds the request does not name are sent whole (the Pi has no file for them). Empty slices are left out, so a day
the Pi recorded fully costs almost no transfer. Stdlib only; rows are filtered on their leading {"t":<ms>, field.
`vps_slice.py purge` (or ssh command "purge") deletes day files older than KEEP_DAYS instead. It is the forced command
of the Pi's key on the cloud server, so that key can do these two things and nothing else.
"""
import bisect
import gzip
import io
import json
import os
import re
import sys
import tarfile
import time
import zlib

ROOT = os.path.expanduser(os.environ.get("PIQUANT_COLLECT", "~/piquant-collect"))
DAY = re.compile(r"^\d{4}-\d\d-\d\d$")
KEEP_DAYS = 5  # the Pi pulls up to 5 days back (pull_vps_ticks.py); a day-D file goes at about D+6


def row_t(line):
    return int(line[5:].split(b",", 1)[0].rstrip(b"}\r\n "))  # every recorder row starts {"t":<ms>


def merge_windows(windows):
    """Sorted, non-overlapping (starts, ends), so each row needs one bisect instead of a scan of every window."""
    merged = []
    for a, b in sorted((int(a), int(b)) for a, b in windows):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [a for a, _ in merged], [b for _, b in merged]


def slice_file(path, windows):
    out = io.BytesIO()
    n = 0
    if windows is not None:
        starts, ends = merge_windows(windows)
    with gzip.open(path, "rb") as f, gzip.GzipFile(fileobj=out, mode="wb", mtime=0) as z:
        try:
            for line in f:
                if not line.startswith(b'{"t":'):
                    continue
                try:
                    t = row_t(line)
                except ValueError:
                    continue  # one bad row, not a damaged file: skip it and keep reading
                i = bisect.bisect_right(starts, t) - 1 if windows is not None else 0
                if windows is None or (i >= 0 and t <= ends[i]):
                    z.write(line if line.endswith(b"\n") else line + b"\n")
                    n += 1
        except (EOFError, zlib.error, OSError, ValueError) as e:  # torn or damaged member: keep what was read
            print(f"{path}: stopped reading at a damaged part ({e}); {n} rows kept", file=sys.stderr)
    return out.getvalue(), n


def purge():
    cut = time.time() - KEEP_DAYS * 86400
    n = 0
    for kind in ("ticks", "book", "prices"):
        for dirpath, _, files in os.walk(os.path.join(ROOT, kind)):
            for f in files:
                p = os.path.join(dirpath, f)
                if f.endswith(".jsonl.gz") and os.path.getmtime(p) < cut:
                    os.remove(p)
                    n += 1
    print(f"purged {n} day files older than {KEEP_DAYS} days", file=sys.stderr)


def main():
    if "purge" in sys.argv[1:] or os.environ.get("SSH_ORIGINAL_COMMAND", "").split()[-1:] == ["purge"]:
        return purge()
    req = json.load(sys.stdin)
    day, wins = req["day"], req["windows"]
    if not DAY.match(day):
        sys.exit("bad day")
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as tar:
        for kind in ("ticks", "book"):
            base = os.path.join(ROOT, kind)
            for feed in sorted(os.listdir(base)) if os.path.isdir(base) else []:
                path = os.path.join(base, feed, day + ".jsonl.gz")
                if not os.path.isfile(path):
                    continue
                key = f"{kind}/{feed}"
                data, n = slice_file(path, wins.get(key))
                if n == 0:
                    continue
                info = tarfile.TarInfo(f"{key}/{day}.jsonl.gz")
                info.size = len(data)
                info.mtime = int(time.time())
                tar.addfile(info, io.BytesIO(data))
                print(f"{key}: {n} rows", file=sys.stderr)


if __name__ == "__main__":
    main()
