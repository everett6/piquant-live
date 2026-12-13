#!/usr/bin/env python3
"""Runs on the Pi before the nightly backfill. Fills the Pi's recording holes from the cloud recorder.

For each finished UTC day the cloud copy still keeps and the Pi has not pulled yet, it finds the Pi's holes from its own
1-second book files (silence over HOLE_MS, plus the day's edges), asks the cloud copy for only those windows
(scripts/vps_slice.py there), and merges them in with merge_desktop_ticks.py: trades by ID, books only into holes.
Only the hole windows cross the network, which keeps transfer under the free 1 GB a month.
Then it asks the cloud copy to delete the days merged here (and only those; the cloud caps itself at 25 days). No ~/.config/piquant/vps.env (VPS=user@host):
nothing to do. scripts/deploy_vps.sh writes that file and the Pi's key (forced to vps_slice.py on the cloud server).
Writes ~/piquant-collect/vps_pull.json with what was pulled; exits non-zero on any failure.
"""
import datetime
import gzip
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import merge_desktop_ticks  # noqa: E402

COL = os.path.expanduser("~/piquant-collect")
ENV = os.path.expanduser("~/.config/piquant/vps.env")
STATE = os.path.join(COL, "vps_pull.json")
HOLE_MS = 2500  # the recorder writes one book row a second
PAD_MS = 5000  # trades right around a disconnect; duplicates are dropped by trade ID
PULL_DAYS = 20  # below vps_slice.MAX_DAYS on the cloud server, so a Pi outage up to 20 nights loses nothing
KEY = os.path.expanduser("~/.ssh/id_ed25519_vps")
DAY_MS = 86_400_000
FEED = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]*$")  # e.g. LTC-USD, kraken-LTC-USD, binanceus-LTCUSDT


def vps_host():
    try:
        for line in open(ENV):
            k, _, v = line.strip().partition("=")
            if k == "VPS" and v.strip():
                return v.strip().strip('"')
    except FileNotFoundError:
        pass
    return None


def book_times(path):
    out = []
    with gzip.open(path, "rb") as f:
        try:
            for line in f:
                if line.startswith(b'{"t":'):
                    out.append(int(line[5:].split(b",", 1)[0].rstrip(b"}\r\n ")))
        except EOFError:
            pass
    return sorted(out)


def holes(ts, day0):
    """Windows [a, b] (ms) of the day where the Pi has no book row for more than HOLE_MS, padded by PAD_MS."""
    day1 = day0 + DAY_MS - 1
    if not ts:
        return None  # no Pi file: take the whole day
    edges = [day0 - 1] + ts + [day1 + 1]
    out = []
    for a, b in zip(edges, edges[1:]):
        if b - a > HOLE_MS:
            out.append([max(day0, a - PAD_MS), min(day1, b + PAD_MS)])
    return out


def request(day):
    day0 = int(datetime.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=datetime.timezone.utc).timestamp() * 1000)
    wins, damaged = {}, []
    bdir = os.path.join(COL, "book")
    for feed in sorted(os.listdir(bdir)) if os.path.isdir(bdir) else []:
        p = os.path.join(bdir, feed, day + ".jsonl.gz")
        if not os.path.isfile(p):
            continue
        try:
            w = holes(book_times(p), day0)
        except (OSError, zlib.error, ValueError) as e:  # a damaged Pi file: take the cloud's whole day instead
            print(f"book/{feed}/{day}: unreadable on the Pi ({e}), asking for the cloud's whole day")
            w = None
            damaged.append(p)
        wins[f"book/{feed}"] = w
        if os.path.isfile(os.path.join(COL, "ticks", feed, day + ".jsonl.gz")):
            wins[f"ticks/{feed}"] = w  # trades go quiet on their own, so their holes are the book's
    return {"day": day, "windows": wins}, damaged


def main():
    host = vps_host()
    if not host:
        print("no cloud recorder configured (~/.config/piquant/vps.env): nothing to pull")
        return 0
    # A VM that accepts and then hangs is dropped after 45 s of silence instead of eating the whole night's timeout.
    ssh = ["ssh", "-i", KEY, "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", "-o", "StrictHostKeyChecking=accept-new",
           "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3", host]
    # The service's outer timeout sends SIGTERM: exit through the handlers so the temp dir and the error are kept tidy.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("killed by timeout"))
    state = json.load(open(STATE)) if os.path.exists(STATE) else {"done": []}
    today = datetime.datetime.now(datetime.timezone.utc).date()
    failed = 0
    for back in range(PULL_DAYS, 0, -1):  # catch up after Pi outages, before the cloud's cap removes a day
        day = (today - datetime.timedelta(days=back)).isoformat()
        if day in state["done"]:
            continue
        imp = tempfile.mkdtemp(prefix="vps-pull-", dir=os.path.expanduser("~"))
        try:
            os.makedirs(os.path.join(imp, "ticks"))
            os.makedirs(os.path.join(imp, "book"))
            req, damaged = request(day)
            r = subprocess.run(ssh + ["slice"], input=json.dumps(req).encode(),
                               capture_output=True, timeout=600)
            if r.returncode != 0:
                raise RuntimeError(f"slice failed: {r.stderr.decode()[-300:]}")
            if r.stdout[-1024:] != bytes(1024):  # tarfile reads a stream cut between members as complete
                raise RuntimeError("cloud copy cut short (no end-of-archive blocks)")
            with tarfile.open(fileobj=io.BytesIO(r.stdout), mode="r:") as tar:
                for m in tar.getmembers():
                    parts = m.name.split("/")
                    if not (m.isfile() and len(parts) == 3 and parts[0] in ("ticks", "book")
                            and FEED.match(parts[1]) and merge_desktop_ticks.DAY_FILE.match(parts[2])):
                        raise RuntimeError(f"unexpected file from the cloud copy: {m.name}")
                tar.extractall(imp, filter="data")
            print(f"{day}: {len(r.stdout) / 1e6:.1f} MB from the cloud copy")
            for p in damaged:  # kept aside (not *.jsonl.gz, so nothing reads it); the merge copies the cloud's day in
                if os.path.exists(os.path.join(imp, os.path.relpath(p, COL))):
                    os.replace(p, f"{p}.damaged-{int(time.time())}")
                    print(f"{os.path.relpath(p, COL)}: damaged Pi copy moved aside, replaced by the cloud's")
            sys.argv = ["merge", imp, COL]
            merge_desktop_ticks.main()  # exits non-zero if any file could not be merged
            state["done"] = sorted(set(state["done"]) | {day})[-30:]
            state["last"] = {"day": day, "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                             "bytes": len(r.stdout)}
            save(state)  # now, so a timeout later in the run does not make the next night pull this day again
        except (OSError, RuntimeError, subprocess.SubprocessError, tarfile.TarError, SystemExit) as e:
            print(f"{day}: FAILED, {e}")
            state["error"] = f"{day}: {e}"
            failed += 1
        finally:
            shutil.rmtree(imp, ignore_errors=True)
    if not failed:
        state.pop("error", None)
    try:  # merged days only, even after a failed day: one bad day must not stop the cloud disk from being freed
        r = subprocess.run(ssh + ["purge " + " ".join(state["done"])], capture_output=True, timeout=120)
        state["vm"] = {**json.loads(r.stdout.decode().strip().splitlines()[-1]),
                       "at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    except (subprocess.SubprocessError, ValueError, IndexError) as e:
        print(f"purge on the cloud copy failed: {e}")
    save(state)
    return 1 if failed else 0


def save(state):
    with open(STATE + ".tmp", "w") as f:
        json.dump(state, f, indent=1)
    os.replace(STATE + ".tmp", STATE)


if __name__ == "__main__":
    sys.exit(main())
