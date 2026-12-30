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
import math
import os
import re
import sys
import tarfile
import tempfile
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
    out = tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024)
    n = 0
    if windows is not None:
        starts, ends = merge_windows(windows)
    torn, seen = False, 0
    with gzip.open(path, "rb") as f, gzip.GzipFile(fileobj=out, mode="wb", mtime=0) as z:
        try:
            for line in f:
                if not line.startswith(b'{"t":'):
                    continue
                seen += 1
                try:
                    t = row_t(line)
                except ValueError:
                    continue  # one bad row, not a damaged file: skip it and keep reading
                i = bisect.bisect_right(starts, t) - 1 if windows is not None else 0
                if windows is None or (i >= 0 and t <= ends[i]):
                    z.write(line if line.endswith(b"\n") else line + b"\n")
                    n += 1
        except EOFError:
            torn = True  # torn last write (the live file, or a crash): only the final flush is missing
        except (zlib.error, OSError, ValueError) as e:  # damage mid-file: the rest of the day is unreadable
            print(f"{path}: DAMAGED ({e}); {n} rows kept", file=sys.stderr)
    if torn and seen == 0 and os.path.getsize(path) > 0:  # rows outside the asked windows still count as readable
        # a finished day whose only member is torn would otherwise look like an empty slice and be marked done
        print(f"{path}: DAMAGED (torn file, 0 rows kept)", file=sys.stderr)
    out.seek(0)
    return out, n


def purge(done):
    today = datetime.datetime.now(datetime.timezone.utc).date()
    settled = (today - datetime.timedelta(days=2)).isoformat()  # never the live day or yesterday's late rows
    floor = (today - datetime.timedelta(days=MAX_DAYS)).isoformat()
    done = {d for d in done if DAY.match(d)}
    n, newest = 0, 0.0
    for kind in ("ticks", "book", "prices", "news"):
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


def _valid_windows(wins):
    """Request windows must be {feed: None | [[a, b], ...]} with numeric bounds; anything else is refused
    before the tar is opened, so a malformed request cannot leave a half-written stream."""
    if not isinstance(wins, dict):
        return False
    for w in wins.values():
        if w is None:
            continue
        if not isinstance(w, list):
            return False
        for pair in w:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                return False
            if any(isinstance(x, bool) or not isinstance(x, (int, float)) or (isinstance(x, float) and not math.isfinite(x)) for x in pair):
                return False
    return True


def main():
    orig = os.environ.get("SSH_ORIGINAL_COMMAND")
    words = orig.split() if orig else " ".join(sys.argv[1:]).split()
    if words[:1] == ["purge"]:
        return purge(words[1:])
    if words not in ([], ["slice"]):
        sys.exit("bad command")  # forced-command key: slice (or nothing) and purge only
    try:
        raw = sys.stdin.buffer.read(1_000_001)  # a real request is a few KB; a huge one must not exhaust 1 GB of RAM
        if len(raw) > 1_000_000:
            sys.exit("bad request")
        req = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        sys.exit("bad request")
    if not isinstance(req, dict):
        sys.exit("bad request")
    day, wins = req.get("day"), req.get("windows")
    if not isinstance(day, str) or not DAY.match(day) or not _valid_windows(wins):
        sys.exit("bad request")
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    if day > today or (day == today and req.get("live") is not True):  # a Pi clock ahead must not take a part day as done
        sys.exit(f"{day} is not finished on the cloud copy yet (cloud date {today})")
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
                    data.close()
                    continue
                info = tarfile.TarInfo(f"{key}/{day}.jsonl.gz")
                info.size = data.seek(0, os.SEEK_END)
                data.seek(0)
                info.mtime = int(time.time())
                tar.addfile(info, data)
                data.close()
                print(f"{key}: {n} rows", file=sys.stderr)


if __name__ == "__main__":
    main()
