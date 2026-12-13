#!/usr/bin/env python3
"""Fill the Pi's ~/piquant-collect from a second recording (the desktop, or any other host running the recorder).

Run on the Pi with the Pi's recorder stopped (or on past days only). IMPORT is a copy of the other host's ticks/,
book/ and clock_offsets.jsonl. Days only the other host has are copied in. A day both have is merged per feed:
the Pi's rows stay as they are, in their order, and the other host's rows are interleaved by time where the Pi has
none. Trades: every trade ID the Pi lacks, anywhere in the day. Book snapshots (one per second): rows before the
Pi's first, after its last, and inside any Pi hole longer than BOOK_GAP_MS. Nothing is counted twice. Clock checks
are unioned (the reader uses them as a set). Stdlib only. Run it once per source to merge several hosts.

Usage: merge_desktop_ticks.py IMPORT_DIR [COLLECT_DIR]
"""
import bisect
import datetime
import gzip
import heapq
import io
import json
import os
import re
import shutil
import sys
import zlib


def rows(path):
    out = []
    with gzip.open(path, "rt") as f:
        try:
            for line in f:
                if line.strip():
                    out.append(line if line.endswith("\n") else line + "\n")
        except EOFError:  # truncated final member: keep what was read, as the Go reader does
            pass
    return out


def rows_and_damage(path):
    """Rows of a destination (Pi) file and whether it is damaged mid-file (OSError/zlib/BadGzipFile).

    A torn final member (EOFError) is not damage. On mid-file damage the rows read before it are
    kept: the import fills in around them and the file is rewritten whole, so it heals without
    losing the Pi's readable part (the cloud copy may hold only a few hours of the day)."""
    out = []
    try:
        with gzip.open(path, "rt") as f:
            for line in f:
                if line.strip():
                    out.append(line if line.endswith("\n") else line + "\n")
    except EOFError:
        pass
    except (OSError, zlib.error, ValueError) as e:
        print(f"{path}: DAMAGED destination copy ({e}); keeping its {len(out)} readable rows and rewriting it",
              file=sys.stderr)
        return out, True
    return out, False


def member(lines):
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb") as z:
        z.write("".join(lines).encode())
    return buf.getvalue()


BOOK_GAP_MS = 2500  # the recorder writes one book snapshot a second; a longer silence is a hole


def merge_day(desk, pi):
    """Return (bytes, n_before, n_inside, n_after): the merged file and the other host's rows added.

    bytes is None when the Pi file is fine as it is (nothing to add, not damaged)."""
    pr, damaged = rows_and_damage(pi)  # a damaged Pi copy heals around its readable rows; a damaged import fails below
    dr = rows(desk)
    if not pr:
        return (open(desk, "rb").read() if dr or damaged else None), len(dr), 0, 0
    pt = [json.loads(x)["t"] for x in pr]
    t0, t1 = min(pt), max(pt)
    dj = [(json.loads(x)["t"], x) for x in dr]
    if "id" in json.loads(pr[0]):  # trades: equal timestamps are common, so dedupe by trade ID
        ids = {json.loads(x).get("id") for x in pr}
        add = [(t, x) for t, x in dj if json.loads(x).get("id") not in ids]
    else:  # book snapshots: only where the Pi has none, so no second is counted twice
        st = sorted(pt)

        def in_hole(t):
            i = bisect.bisect_left(st, t)
            return t < t0 or t > t1 or (0 < i < len(st) and st[i] - st[i - 1] > BOOK_GAP_MS and st[i] != t)

        add = [(t, x) for t, x in dj if in_hole(t)]
    if not add:
        return (member(pr) if damaged else None), 0, 0, 0  # None: the Pi file is fine as it is
    add.sort(key=lambda r: r[0])
    nb = sum(t < t0 for t, _ in add)
    na = sum(t > t1 for t, _ in add)
    # the Pi's rows keep their own order (exchange times jitter slightly); added rows slot in by time
    merged = heapq.merge(zip(pt, pr), add, key=lambda r: r[0])
    return member([x for _, x in merged]), nb, len(add) - nb - na, na


DAY_FILE = re.compile(r"^\d{4}-\d\d-\d\d\.jsonl\.gz$")  # skips rsync temp files and anything else


def main():
    imp = sys.argv[1]
    col = sys.argv[2] if len(sys.argv) > 2 else os.path.expanduser("~/piquant-collect")
    today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    failed = 0
    for kind in ("ticks", "book"):
        for feed in sorted(os.listdir(os.path.join(imp, kind))):
            os.makedirs(os.path.join(col, kind, feed), exist_ok=True)
            for name in sorted(os.listdir(os.path.join(imp, kind, feed))):
                if not DAY_FILE.match(name) or name[:10] >= today:  # today's file is still being appended to
                    continue
                src, dst = os.path.join(imp, kind, feed, name), os.path.join(col, kind, feed, name)
                if not os.path.exists(dst):
                    # Temp name + rename: a kill mid-copy leaves no partial day file. copyfile, not copy2: a fresh
                    # mtime, so the estimated books (book_hybrid/) see the new input and are rebuilt.
                    shutil.copyfile(src, dst + ".merge")
                    os.replace(dst + ".merge", dst)
                    print(f"{kind}/{feed}/{name}: only in the import, copied")
                    continue
                try:
                    data, nb, ni, na = merge_day(src, dst)
                except (OSError, zlib.error, ValueError) as e:  # one bad file must not stop the rest
                    print(f"{kind}/{feed}/{name}: SKIPPED, {e}")
                    failed += 1
                    continue
                if data is None:
                    continue  # nothing new: leave the file and its mtime alone
                tmp = dst + ".merge"
                with open(tmp, "wb") as f:
                    f.write(data)
                ts = [json.loads(x)["t"] for x in rows(tmp)]
                back = sum(a > b for a, b in zip(ts, ts[1:]))  # small natural jitter in exchange times is fine
                os.replace(tmp, dst)
                print(f"{kind}/{feed}/{name}: merged, {nb} rows added before the Pi's, {ni} inside its holes, {na} after, {len(ts)} total, {back} steps back in time")
    ck_imp, ck = os.path.join(imp, "clock_offsets.jsonl"), os.path.join(col, "clock_offsets.jsonl")
    if os.path.exists(ck_imp):
        lines = set(open(ck_imp).read().splitlines()) | (set(open(ck).read().splitlines()) if os.path.exists(ck)
                                                          else set())
        lines = sorted((x for x in lines if x.strip()), key=lambda x: json.loads(x)["at"])
        with open(ck + ".merge", "w") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(ck + ".merge", ck)
        print(f"clock_offsets.jsonl: {len(lines)} checks after merge")
    if failed:
        sys.exit(f"{failed} file(s) could not be merged")


if __name__ == "__main__":
    main()
