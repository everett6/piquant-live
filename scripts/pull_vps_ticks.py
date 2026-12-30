#!/usr/bin/env python3
"""Runs on the Pi before the nightly backfill and after the 02:10 PT cloud stop (--stage-today). Fills the Pi's
recording holes from the cloud recorder.

For each finished UTC day the cloud copy still keeps and the Pi has not pulled yet, it finds the Pi's holes from its own
1-second book files (silence over HOLE_MS, plus the day's edges), asks the cloud copy for only those windows
(scripts/vps_slice.py there), and merges them in with merge_desktop_ticks.py: trades by ID, books only into holes.
Only the hole windows cross the network, which keeps transfer under the free 1 GB a month.
With --stage-today (piquant-vps-pull.service at 02:15 PT), also stages 100% of today's live UTC day in vps_staging/
until UTC midnight so it never races with the Pi's live piquant-collect writer, then merges it once today rolls over.
Then it asks the cloud copy to delete the days merged here (and only those; the cloud caps itself at 25 days). No ~/.config/piquant/vps.env (VPS=user@host):
nothing to do. scripts/deploy_vps.sh writes that file and the Pi's key (forced to vps_slice.py on the cloud server).
Writes ~/piquant-collect/vps_pull.json with what was pulled; exits non-zero on any failure.
"""
import datetime
import fcntl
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
from zoneinfo import ZoneInfo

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
DAY = re.compile(r"^\d{4}-\d\d-\d\d$")
FEED = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]*$")  # e.g. LTC-USD, kraken-LTC-USD, binanceus-LTCUSDT
PER_DAY_TIMEOUT_S = 240  # a full 188 MB day needs ~6.3 Mbit/s; one day's ssh fetch; the unit's outer timeout (600 s) is the total budget
TOTAL_BUDGET_S = 540  # checked between days, so a slow day cannot eat the whole night


def cloud_recording():
    """True inside the cloud recorder's 22:50-02:10 Pacific window, when its file for today is still growing."""
    now = datetime.datetime.now(ZoneInfo("America/Los_Angeles"))
    return not (2, 10) <= (now.hour, now.minute) < (22, 50)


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


def _fsync_dir(path):
    """Best-effort directory fsync so renames survive an abrupt power cut."""
    try:
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _fetch_day_tar(ssh, req, dest_dir, day):
    """Request one UTC day tar from the cloud VM and validate framing and member paths."""
    r = subprocess.run(ssh + ["slice"], input=json.dumps(req).encode(),
                       capture_output=True, timeout=PER_DAY_TIMEOUT_S)
    if r.returncode != 0:
        raise RuntimeError(f"slice failed: {r.stderr.decode()[-300:]}")
    if r.stdout[-1024:] != bytes(1024):  # tarfile reads a stream cut between members as complete
        raise RuntimeError("cloud copy cut short (no end-of-archive blocks)")
    expected_name = f"{day}.jsonl.gz"
    with tarfile.open(fileobj=io.BytesIO(r.stdout), mode="r:") as tar:
        for m in tar.getmembers():
            parts = m.name.split("/")
            if not (m.isfile() and len(parts) == 3 and parts[0] in ("ticks", "book")
                    and FEED.match(parts[1]) and parts[2] == expected_name
                    and merge_desktop_ticks.DAY_FILE.match(parts[2])):
                raise RuntimeError(f"unexpected file from the cloud copy: {m.name}")
        tar.extractall(dest_dir, filter="data")
    return r


def _verify_and_fsync_stage(stage_dir):
    """Confirm every extracted gzip file decompresses cleanly and fsync files + dirs."""
    count = 0
    for kind in ("ticks", "book"):
        kdir = os.path.join(stage_dir, kind)
        for dirpath, _, files in os.walk(kdir):
            for fname in sorted(files):
                if not fname.endswith(".jsonl.gz"):
                    continue
                fpath = os.path.join(dirpath, fname)
                try:
                    with gzip.open(fpath, "rb") as gf:
                        while gf.read(65536):
                            pass
                except EOFError as e:
                    raise RuntimeError(f"truncated gzip member in staged {fname}: {e}") from e
                with open(fpath, "r+b") as raw:
                    os.fsync(raw.fileno())
                _fsync_dir(dirpath)
                count += 1
    _fsync_dir(stage_dir)
    return count


def main(argv=None):
    args = list(argv) if argv is not None else []
    stage_today = "--stage-today" in args
    host = vps_host()
    if not host:
        print("no cloud recorder configured (~/.config/piquant/vps.env): nothing to pull")
        return 0
    os.makedirs(COL, exist_ok=True)
    lock_f = open(os.path.join(COL, ".vps_pull.lock"), "w")
    fcntl.flock(lock_f, fcntl.LOCK_EX)
    try:
        return _run_pull(host, stage_today)
    finally:
        try:
            fcntl.flock(lock_f, fcntl.LOCK_UN)
        finally:
            lock_f.close()


def _run_pull(host, stage_today):
    # A VM that accepts and then hangs is dropped after 45 s of silence instead of eating the whole night's timeout.
    ssh = ["ssh", "-i", KEY, "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=20",
           "-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=15",
           "-o", "ServerAliveCountMax=3", host]
    # The service's outer timeout sends SIGTERM: set a flag and let the loop stop between days (raising
    # SystemExit inside subprocess.run's wait would leave a merge half-done); the unit kills after 30 s more.
    stop = {"requested": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.update(requested=True))
    started = time.time()
    try:
        state = json.load(open(STATE))
        if not isinstance(state, dict) or not isinstance(state.get("done"), list):
            raise ValueError("state is not a dict with a done list")
    except (OSError, ValueError) as e:  # a torn state file must not kill the pull (and with it the purge)
        print(f"vps_pull.json unreadable ({e}); starting fresh (merged days are re-pulled, merges are idempotent)")
        state = {"done": []}
    if not isinstance(state.get("staged"), list):
        state["staged"] = []
    else:
        state["staged"] = sorted({d for d in state["staged"] if isinstance(d, str) and DAY.match(d)})[-30:]

    today = datetime.datetime.now(datetime.timezone.utc).date()
    today_str = today.isoformat()
    staging_root = os.path.join(COL, "vps_staging")
    failed = 0
    state_dirty = False

    # Step A: merge finished staged days (d < today_str) now that the Pi's live writer moved to a new UTC file.
    staged_set = set(state["staged"])
    if os.path.isdir(staging_root):
        for d in sorted(os.listdir(staging_root)):
            if not DAY.match(d) or d >= today_str:
                continue
            d_path = os.path.join(staging_root, d)
            if not os.path.isdir(d_path):
                continue
            if d in state["done"]:
                shutil.rmtree(d_path, ignore_errors=True)
                if d in staged_set:
                    staged_set.discard(d)
                    state_dirty = True
                continue
            try:
                os.makedirs(os.path.join(d_path, "ticks"), exist_ok=True)
                os.makedirs(os.path.join(d_path, "book"), exist_ok=True)
                sys.argv = ["merge", d_path, COL]
                merge_desktop_ticks.main()
                state["done"] = sorted(set(state["done"]) | {d})[-30:]
                staged_set.discard(d)
                state["staged"] = sorted(staged_set)[-30:]
                state_dirty = True
                shutil.rmtree(d_path, ignore_errors=True)
                save(state)
                print(f"{d}: merged from vps_staging")
            except (OSError, RuntimeError, SystemExit) as e:
                print(f"{d}: staged merge FAILED, {e}")
                state["error"] = f"{d}: staged merge {e}"
                failed += 1
    floor_str = (today - datetime.timedelta(days=PULL_DAYS)).isoformat()
    cleaned_staged = sorted(
        d for d in staged_set
        if d not in state["done"] and d >= floor_str and os.path.isdir(os.path.join(staging_root, d))
    )[-30:]
    if cleaned_staged != state["staged"]:
        state["staged"] = cleaned_staged
        state_dirty = True

    done_set = set(state["done"])
    past_todo = [(today - datetime.timedelta(days=back)).isoformat()
                 for back in range(PULL_DAYS, 0, -1)
                 if (today - datetime.timedelta(days=back)).isoformat() not in done_set]
    # a copy taken mid-window would count as today's and the rest of the night would never be fetched
    need_today = stage_today and not cloud_recording() and today_str not in state["staged"] and today_str not in done_set

    # Step B: on --stage-today retry runs, skip SSH entirely when past days are done and today is already staged.
    if stage_today and not past_todo and not need_today and not failed:
        print("past days done, today staged or still being recorded: nothing to pull")
        if "error" in state:
            state.pop("error", None)
            state_dirty = True
        if state_dirty:
            save(state)
        return 0

    # Step C: backfill any unmerged past UTC days (hole-sliced from VPS).
    for day in past_todo:  # catch up after Pi outages, before the cloud's cap removes a day
        if stop["requested"] or time.time() - started > TOTAL_BUDGET_S:
            print("pull budget spent (timeout or 540 s); remaining days wait for tomorrow night")
            break
        imp = tempfile.mkdtemp(prefix="vps-pull-", dir=os.path.expanduser("~"))
        try:
            os.makedirs(os.path.join(imp, "ticks"))
            os.makedirs(os.path.join(imp, "book"))
            req, damaged = request(day)
            r = _fetch_day_tar(ssh, req, imp, day)
            print(f"{day}: {len(r.stdout) / 1e6:.1f} MB from the cloud copy")
            for p in damaged:  # kept aside (not *.jsonl.gz, so nothing reads it); the merge copies the cloud's day in
                if os.path.exists(os.path.join(imp, os.path.relpath(p, COL))):
                    os.replace(p, f"{p}.damaged-{int(time.time())}")
                    print(f"{os.path.relpath(p, COL)}: damaged Pi copy moved aside, replaced by the cloud's")
            sys.argv = ["merge", imp, COL]
            merge_desktop_ticks.main()  # exits non-zero if any file could not be merged
            if b"DAMAGED" in r.stderr:  # merged what was readable; not done, so the cloud keeps it for a hand check
                raise RuntimeError("cloud copy damaged mid-file: " + r.stderr.decode(errors="replace")[-300:])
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

    # Step D: after the 02:10 PT stop (--stage-today), transfer 100% of today's live UTC day to vps_staging/.
    if need_today and not (stop["requested"] or time.time() - started > TOTAL_BUDGET_S):
        os.makedirs(staging_root, exist_ok=True)
        tmp_stage = tempfile.mkdtemp(prefix=f".{today_str}.tmp-", dir=staging_root)
        try:
            os.makedirs(os.path.join(tmp_stage, "ticks"))
            os.makedirs(os.path.join(tmp_stage, "book"))
            r = _fetch_day_tar(ssh, {"day": today_str, "windows": {}, "live": True}, tmp_stage, today_str)
            if b"DAMAGED" in r.stderr:
                raise RuntimeError("cloud copy damaged mid-file: " + r.stderr.decode(errors="replace")[-300:])
            extracted = _verify_and_fsync_stage(tmp_stage)
            if extracted == 0:
                raise RuntimeError(f"{today_str}: cloud copy returned 0 files (recorder may not have run)")
            dest_stage = os.path.join(staging_root, today_str)
            shutil.rmtree(dest_stage, ignore_errors=True)
            os.replace(tmp_stage, dest_stage)
            _fsync_dir(staging_root)
            print(f"{today_str}: staged {extracted} file(s) ({len(r.stdout) / 1e6:.1f} MB) from the cloud copy")
            state["staged"] = sorted(set(state["staged"]) | {today_str})[-30:]
            state["last"] = {"day": today_str, "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                             "bytes": len(r.stdout), "staged": True}
            save(state)
        except (OSError, RuntimeError, subprocess.SubprocessError, tarfile.TarError, zlib.error, ValueError) as e:
            print(f"{today_str}: stage FAILED, {e}")
            state["error"] = f"{today_str}: {e}"
            failed += 1
        finally:
            shutil.rmtree(tmp_stage, ignore_errors=True)
    elif need_today:
        print("pull budget spent (timeout or 540 s); today's stage waits for retry")

    if not failed:
        state.pop("error", None)
    # Step E: purge only Pi-merged done days (today's staged copy stays on VPS until merged after UTC midnight).
    try:  # merged days only, even after a failed day: one bad day must not stop the cloud disk from being freed
        r = None
        r = subprocess.run(ssh + ["purge " + " ".join(state["done"])], capture_output=True, timeout=120)
        state["vm"] = {**json.loads(r.stdout.decode().strip().splitlines()[-1]),
                       "at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    except (subprocess.SubprocessError, ValueError, IndexError, TypeError) as e:  # TypeError: reply not an object
        print(f"purge on the cloud copy failed: {e!r} {r.stderr.decode(errors='replace')[-300:] if r else ''}")
        state.pop("vm", None)  # no fresh reading, so the status page shows the cloud recorder as not checked
    save(state)
    return 1 if failed else 0


def save(state):
    with open(STATE + ".tmp", "w") as f:
        json.dump(state, f, indent=1)
    os.replace(STATE + ".tmp", STATE)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
