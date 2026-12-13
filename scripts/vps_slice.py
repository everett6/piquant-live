#!/usr/bin/env python3
"""Runs on the cloud recorder. Reads a request on stdin and writes a tar of the rows the Pi is missing to stdout.

Request: {"day": "YYYY-MM-DD", "windows": {"ticks/FEED": [[t0_ms, t1_ms], ...], "book/FEED": [...]}}
Feeds the request does not name are sent whole (the Pi has no file for them). Empty slices are left out, so a day
the Pi recorded fully costs almost no transfer. Stdlib only; rows are filtered on their leading {"t":<ms>, field.
`vps_slice.py "purge D1 D2 ..."` (or that ssh command) deletes the listed days the Pi has merged, plus anything
older than MAX_DAYS so the disk cannot fill; it never judges by file age, so a wrong clock cannot delete a live file. It is the forced command
of the Pi's key on the cloud server, so that key can do these two things and nothing else.
"""
import bisect
import datetime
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
MAX_DAYS = 25  # hard cap; the Pi pulls up to 20 days back (pull_vps_ticks.PULL_DAYS), so an outage up to 20 nights loses nothing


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


def purge(done):
    today = datetime.datetime.now(datetime.timezone.utc).date()
    settled = (today - datetime.timedelta(days=2)).isoformat()  # never the live day or yesterday's late rows
    floor = (today - datetime.timedelta(days=MAX_DAYS)).isoformat()
    done = {d for d in done if DAY.match(d)}
    n, newest = 0, 0.0
    for kind in ("ticks", "book", "prices"):
        for dirpath, _, files in os.walk(os.path.join(ROOT, kind)):
            for f in files:
                p, d = os.path.join(dirpath, f), f[:10]
                if not (f.endswith(".jsonl.gz") and DAY.match(d)):
                    continue
                if (d in done and d <= settled) or d < floor:
                    os.remove(p)
                    n += 1
                elif kind == "ticks":
                    newest = max(newest, os.path.getmtime(p))
    print(f"purged {n} day files", file=sys.stderr)
    # the Pi records this: a cloud recorder that stopped writing shows as STALE in pipeline_status.sh
    print(json.dumps({"purged": n, "newest_age_s": round(time.time() - newest) if newest else None}))


def main():
    words = (os.environ.get("SSH_ORIGINAL_COMMAND") or " ".join(sys.argv[1:])).split()
    if words[:1] == ["purge"]:
        return purge(words[1:])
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
