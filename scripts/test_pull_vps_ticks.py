import datetime
import gzip
import io
import json
import os
import subprocess
import sys
import tarfile

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import merge_desktop_ticks  # noqa: E402
import pull_vps_ticks as pv  # noqa: E402

@pytest.fixture(autouse=True)
def _outside_the_cloud_window(monkeypatch):
    monkeypatch.setattr(pv, "cloud_recording", lambda: False)  # else the stage tests depend on the time of day


REAL_CLOUD_RECORDING = pv.cloud_recording
DAY = "2026-12-01"
D0 = int(datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000)


def write(path, recs):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with gzip.open(path, "wt") as f:
        f.writelines(json.dumps(r, separators=(",", ":")) + "\n" for r in recs)


def read(path):
    return [json.loads(x) for x in gzip.open(path, "rt")]


def test_holes_cover_edges_and_middle():
    ts = [D0 + s * 1000 for s in list(range(100, 200)) + list(range(300, 86000))]
    h = pv.holes(ts, D0)
    assert h[0] == [D0, D0 + 100_000 + pv.PAD_MS]  # the day's start
    assert h[1] == [D0 + 199_000 - pv.PAD_MS, D0 + 300_000 + pv.PAD_MS]  # the middle hole
    assert h[2][1] == D0 + pv.DAY_MS - 1 and len(h) == 3  # the day's end; 1 s steps are not holes
    assert pv.holes([], D0) is None  # no Pi rows: take the whole day


def test_cloud_fills_only_the_pi_hole(tmp_path, monkeypatch):
    vps, pi = tmp_path / "vps", tmp_path / "pi"
    secs = range(0, 600)
    write(vps / "book/LTC-USD" / f"{DAY}.jsonl.gz", [{"t": D0 + s * 1000, "src": "v"} for s in secs])
    write(vps / "ticks/LTC-USD" / f"{DAY}.jsonl.gz", [{"t": D0 + s * 1000 + 7, "id": s} for s in secs])
    write(vps / "book/SOL-USD" / f"{DAY}.jsonl.gz", [{"t": D0 + 5, "src": "v"}])  # the Pi has no SOL file
    pi_s = [s for s in secs if not 200 <= s < 400]  # the Pi was offline 200-399 s
    write(pi / "book/LTC-USD" / f"{DAY}.jsonl.gz", [{"t": D0 + s * 1000, "src": "p"} for s in pi_s])
    write(pi / "ticks/LTC-USD" / f"{DAY}.jsonl.gz", [{"t": D0 + s * 1000 + 7, "id": s} for s in pi_s])
    monkeypatch.setattr(pv, "COL", str(pi))
    req, _ = pv.request(DAY)
    assert "book/SOL-USD" not in req["windows"]  # sent whole
    r = subprocess.run([sys.executable, os.path.join(HERE, "vps_slice.py")], input=json.dumps(req).encode(),
                       capture_output=True, check=True, env={**os.environ, "PIQUANT_COLLECT": str(vps)})
    imp = tmp_path / "imp"
    (imp / "ticks").mkdir(parents=True)
    (imp / "book").mkdir()
    with tarfile.open(fileobj=io.BytesIO(r.stdout), mode="r:") as tar:
        assert len(read_names := tar.getnames()) == 3, read_names
        tar.extractall(imp, filter="data")
    sent = read(imp / "book/LTC-USD" / f"{DAY}.jsonl.gz")
    assert len(sent) < 600 - 300  # only the windows crossed the network, not the whole day
    monkeypatch.setattr(sys, "argv", ["merge", str(imp), str(pi)])
    merge_desktop_ticks.main()
    book = read(pi / "book/LTC-USD" / f"{DAY}.jsonl.gz")
    assert [b["t"] for b in book] == [D0 + s * 1000 for s in secs]  # hole filled, nothing doubled
    assert all(b["src"] == "p" for b in book if not 200 <= (b["t"] - D0) // 1000 < 400)  # the Pi's rows kept
    assert [x["id"] for x in read(pi / "ticks/LTC-USD" / f"{DAY}.jsonl.gz")] == list(secs)
    assert read(pi / "book/SOL-USD" / f"{DAY}.jsonl.gz") == [{"t": D0 + 5, "src": "v"}]


def test_damaged_pi_file_is_replaced_by_the_cloud_day(tmp_path, monkeypatch):
    vps, pi = tmp_path / "vps", tmp_path / "pi"
    day = (datetime.datetime.now(datetime.timezone.utc).date() - datetime.timedelta(days=1)).isoformat()
    d0 = int(datetime.datetime.fromisoformat(day).replace(tzinfo=datetime.timezone.utc).timestamp() * 1000)
    good = [{"t": d0 + s * 1000} for s in range(50)]
    write(vps / "book/LTC-USD" / f"{day}.jsonl.gz", good)
    bad = pi / "book/LTC-USD" / f"{day}.jsonl.gz"
    bad.parent.mkdir(parents=True)
    z = bytearray(gzip.compress(os.urandom(20000)))  # random bytes: stored deflate blocks, damage is caught by CRC
    z[100:110] = b"\xff" * 10
    bad.write_bytes(bytes(z))
    (tmp_path / "vps.env").write_text("VPS=me@cloud\n")
    monkeypatch.setattr(pv, "COL", str(pi))
    monkeypatch.setattr(pv, "ENV", str(tmp_path / "vps.env"))
    monkeypatch.setattr(pv, "STATE", str(pi / "vps_pull.json"))
    real_run = subprocess.run
    monkeypatch.setattr(pv.subprocess, "run", lambda cmd, **kw: real_run(
        [sys.executable, os.path.join(HERE, "vps_slice.py"), cmd[-1]], **kw,
        env={**os.environ, "PIQUANT_COLLECT": str(vps)}))
    assert pv.main() == 0
    assert read(bad) == good  # the cloud's day, with a fresh mtime so the estimated books are rebuilt
    assert bad.stat().st_mtime > 1e9
    assert len([f for f in os.listdir(bad.parent) if ".damaged-" in f]) == 1  # the Pi's copy is kept aside


def test_purge_deletes_only_merged_days_and_the_hard_cap(tmp_path):
    today = datetime.datetime.now(datetime.timezone.utc).date()
    day = lambda n: (today - datetime.timedelta(days=n)).isoformat()  # noqa: E731
    f = {n: tmp_path / f"ticks/LTC-USD/{day(n)}.jsonl.gz" for n in (0, 1, 3, 8, 26)}
    f[27] = tmp_path / f"news/{day(27)}.jsonl.gz"  # nothing pulls news, so only the cap removes it
    for p in f.values():
        write(p, [{"t": 1}])
        os.utime(p, (0, 0))  # file age (a wrong clock) must not matter
    r = subprocess.run([sys.executable, os.path.join(HERE, "vps_slice.py")], check=True, capture_output=True,
                       env={**os.environ, "PIQUANT_COLLECT": str(tmp_path),
                            "SSH_ORIGINAL_COMMAND": f"purge {day(0)} {day(1)} {day(3)} ../x"})
    # merged day 3 and the 26-day-old file go; today, yesterday and the never-pulled day 8 stay
    assert [n for n, p in f.items() if p.exists()] == [0, 1, 8]
    assert json.loads(r.stdout)["purged"] == 3


def test_nightly_run_end_to_end(tmp_path, monkeypatch):
    vps, pi = tmp_path / "vps", tmp_path / "pi"
    day = (datetime.datetime.now(datetime.timezone.utc).date() - datetime.timedelta(days=1)).isoformat()
    d0 = int(datetime.datetime.fromisoformat(day).replace(tzinfo=datetime.timezone.utc).timestamp() * 1000)
    write(vps / "book/BTC-USD" / f"{day}.jsonl.gz", [{"t": d0 + s * 1000} for s in range(100)])
    write(pi / "book/BTC-USD" / f"{day}.jsonl.gz", [{"t": d0 + s * 1000} for s in range(50)])
    env = tmp_path / "vps.env"
    env.write_text("VPS=me@cloud\n")
    monkeypatch.setattr(pv, "COL", str(pi))
    monkeypatch.setattr(pv, "ENV", str(env))
    monkeypatch.setattr(pv, "STATE", str(pi / "vps_pull.json"))
    real_run, calls = subprocess.run, []

    def fake_ssh(cmd, **kw):  # run the server side locally instead of over ssh
        calls.append(cmd[-1].split()[0])
        return real_run([sys.executable, os.path.join(HERE, "vps_slice.py"), cmd[-1]], **kw,
                        env={**os.environ, "PIQUANT_COLLECT": str(vps)})
    monkeypatch.setattr(pv.subprocess, "run", fake_ssh)
    assert pv.main() == 0
    assert [r["t"] for r in read(pi / "book/BTC-USD" / f"{day}.jsonl.gz")] == [d0 + s * 1000 for s in range(100)]
    st = json.load(open(pi / "vps_pull.json"))
    assert day in st["done"] and "error" not in st and calls[-1] == "purge"
    n = len(calls)
    assert pv.main() == 0 and calls[n:] == ["purge"]  # done days are not pulled again


def test_damaged_cloud_file_keeps_its_good_rows_and_the_other_feeds(tmp_path):
    good = gzip.compress(b"".join(b'{"t":%d,"id":%d}\n' % (D0 + i, i) for i in range(10)))
    torn = bytearray(gzip.compress(os.urandom(5000)))
    torn[60:70] = b"\xff" * 10  # a member damaged in the middle, as a crash mid-flush can leave
    bad = tmp_path / "vps/ticks/BTC-USD" / f"{DAY}.jsonl.gz"
    bad.parent.mkdir(parents=True)
    bad.write_bytes(good + bytes(torn) + good)
    write(tmp_path / "vps/ticks/ETH-USD" / f"{DAY}.jsonl.gz", [{"t": D0, "id": 1}])
    r = subprocess.run([sys.executable, os.path.join(HERE, "vps_slice.py"), "slice"], capture_output=True,
                       input=json.dumps({"day": DAY, "windows": {}}).encode(),
                       env={**os.environ, "PIQUANT_COLLECT": str(tmp_path / "vps")})
    assert r.returncode == 0, r.stderr
    with tarfile.open(fileobj=io.BytesIO(r.stdout)) as tar:
        assert sorted(tar.getnames()) == [f"ticks/BTC-USD/{DAY}.jsonl.gz", f"ticks/ETH-USD/{DAY}.jsonl.gz"]
        rows = gzip.decompress(tar.extractfile(f"ticks/BTC-USD/{DAY}.jsonl.gz").read()).splitlines()
    assert len(rows) == 10  # the rows before the damage
    assert b"DAMAGED" in r.stderr


def test_damaged_cloud_day_is_merged_but_not_marked_done(tmp_path, monkeypatch):
    vps, pi = tmp_path / "vps", tmp_path / "pi"
    day = (datetime.datetime.now(datetime.timezone.utc).date() - datetime.timedelta(days=3)).isoformat()
    d0 = int(datetime.datetime.fromisoformat(day).replace(tzinfo=datetime.timezone.utc).timestamp() * 1000)
    good = gzip.compress(b"".join(b'{"t":%d,"id":%d}\n' % (d0 + i, i) for i in range(10)))
    torn = bytearray(gzip.compress(os.urandom(5000)))
    torn[60:70] = b"\xff" * 10
    (vps / "ticks/BTC-USD").mkdir(parents=True)
    (vps / "ticks/BTC-USD" / f"{day}.jsonl.gz").write_bytes(good + bytes(torn) + good)
    env = tmp_path / "vps.env"
    env.write_text("VPS=me@cloud\n")
    monkeypatch.setattr(pv, "COL", str(pi))
    monkeypatch.setattr(pv, "ENV", str(env))
    monkeypatch.setattr(pv, "STATE", str(pi / "vps_pull.json"))
    monkeypatch.setattr(pv, "PULL_DAYS", 3)
    real_run, sent = subprocess.run, []

    def fake_ssh(cmd, **kw):
        sent.append(cmd[-1])
        return real_run([sys.executable, os.path.join(HERE, "vps_slice.py"), cmd[-1]], **kw,
                        env={**os.environ, "PIQUANT_COLLECT": str(vps)})
    monkeypatch.setattr(pv.subprocess, "run", fake_ssh)
    pi.mkdir()
    assert pv.main() == 1
    st = json.load(open(pi / "vps_pull.json"))
    assert day not in st["done"] and "damaged" in st["error"]
    assert len(read(pi / "ticks/BTC-USD" / f"{day}.jsonl.gz")) == 10  # the readable rows were still merged
    assert (vps / "ticks/BTC-USD" / f"{day}.jsonl.gz").exists()  # and the cloud keeps the file


def test_odd_feed_names_from_the_cloud_are_refused():
    for bad in (".", "..", "a/b", "-x", ""):
        assert not pv.FEED.match(bad), bad
    for ok in ("LTC-USD", "kraken-LTC-USD", "binanceus-LTCUSDT"):
        assert pv.FEED.match(ok)


def test_slice_handles_overlapping_windows_and_a_bad_row(tmp_path):
    import vps_slice
    p = tmp_path / "d.jsonl.gz"
    rows = [b'{"t":%d,"p":1}\n' % t for t in (5, 10, 15, 20, 25, 30, 40)]
    rows.insert(3, b'{"t":oops,"p":1}\n')
    with gzip.open(p, "wb") as f:
        f.writelines(rows)
    data, n = vps_slice.slice_file(str(p), [[28, 31], [10, 16], [12, 20], [0, 4]])
    data.seek(0)
    got = [json.loads(x)["t"] for x in gzip.decompress(data.read()).splitlines()]
    assert got == [10, 15, 20, 30] and n == 4


def test_stream_cut_between_members_is_not_marked_done(tmp_path, monkeypatch):
    vps, pi = tmp_path / "vps", tmp_path / "pi"
    day = (datetime.datetime.now(datetime.timezone.utc).date() - datetime.timedelta(days=1)).isoformat()
    d0 = int(datetime.datetime.fromisoformat(day).replace(tzinfo=datetime.timezone.utc).timestamp() * 1000)
    write(vps / "book/BTC-USD" / f"{day}.jsonl.gz", [{"t": d0 + s * 1000} for s in range(100)])
    write(pi / "book/BTC-USD" / f"{day}.jsonl.gz", [{"t": d0 + s * 1000} for s in range(50)])
    env = tmp_path / "vps.env"
    env.write_text("VPS=me@cloud\n")
    monkeypatch.setattr(pv, "COL", str(pi))
    monkeypatch.setattr(pv, "ENV", str(env))
    monkeypatch.setattr(pv, "STATE", str(pi / "vps_pull.json"))
    real_run = subprocess.run

    def cut_ssh(cmd, **kw):  # the stream stops right after a whole member, exit code 0
        r = real_run([sys.executable, os.path.join(HERE, "vps_slice.py"), cmd[-1]], **kw,
                     env={**os.environ, "PIQUANT_COLLECT": str(vps)})
        members = tarfile.open(fileobj=io.BytesIO(r.stdout)).getmembers() if cmd[-1] == "slice" else []
        if members:  # earlier days have nothing to send
            r.stdout = r.stdout[:members[0].offset_data + -(-members[0].size // 512) * 512]
        return r
    monkeypatch.setattr(pv.subprocess, "run", cut_ssh)
    pv.main()
    st = json.load(open(pi / "vps_pull.json"))
    assert day not in st["done"] and "cut short" in st["error"]


def test_a_failed_day_does_not_stop_the_purge_of_merged_days(tmp_path, monkeypatch):
    env = tmp_path / "vps.env"
    env.write_text("VPS=me@cloud\n")
    monkeypatch.setattr(pv, "COL", str(tmp_path))
    monkeypatch.setattr(pv, "ENV", str(env))
    monkeypatch.setattr(pv, "STATE", str(tmp_path / "vps_pull.json"))
    sent = []

    def fake_ssh(cmd, **kw):
        sent.append(cmd[-1])
        if cmd[-1] == "slice":
            return subprocess.CompletedProcess(cmd, 1, b"", b"boom")
        return subprocess.CompletedProcess(cmd, 0, b'{"purged": 3, "newest_age_s": 20}\n', b"")
    monkeypatch.setattr(pv.subprocess, "run", fake_ssh)
    (tmp_path / "vps_pull.json").write_text('{"done": ["2026-01-01"]}')
    assert pv.main() == 1
    st = json.load(open(tmp_path / "vps_pull.json"))
    assert sent[-1] == "purge 2026-01-01" and st["vm"]["purged"] == 3 and "error" in st


def _slice_run(tmp_path, payload, argv=("slice",), orig=None):
    env = {**os.environ, "PIQUANT_COLLECT": str(tmp_path / "vps")}
    if orig is not None:
        env["SSH_ORIGINAL_COMMAND"] = orig
    return subprocess.run([sys.executable, os.path.join(HERE, "vps_slice.py"), *argv],
                          capture_output=True, input=payload, env=env)


def test_slice_dispatch_is_strict(tmp_path):
    write(tmp_path / "vps/ticks/BTC-USD" / f"{DAY}.jsonl.gz", [{"t": D0, "id": 1}])
    good = json.dumps({"day": DAY, "windows": {}}).encode()
    assert _slice_run(tmp_path, good).returncode == 0  # argv "slice"
    assert _slice_run(tmp_path, good, argv=(), orig="slice").returncode == 0  # forced command
    assert _slice_run(tmp_path, good, argv=()).returncode == 0  # no command at all: direct slice
    for bad in ("slice; id", "slice extra", "id", "$(whoami)", "PURGE"):
        r = _slice_run(tmp_path, good, argv=(), orig=bad)
        assert r.returncode != 0 and not r.stdout, bad


def test_slice_rejects_malformed_requests_before_any_tar(tmp_path):
    write(tmp_path / "vps/ticks/BTC-USD" / f"{DAY}.jsonl.gz", [{"t": D0, "id": 1}])
    bad_payloads = [
        b"not json", b"", b"[1, 2]", b"{}",
        json.dumps({"day": DAY}).encode(),  # no windows
        json.dumps({"day": "../etc", "windows": {}}).encode(),
        json.dumps({"day": [DAY], "windows": {}}).encode(),
        json.dumps({"day": DAY, "windows": []}).encode(),
        json.dumps({"day": DAY, "windows": {"ticks/BTC-USD": 5}}).encode(),
        json.dumps({"day": DAY, "windows": {"ticks/BTC-USD": [[1]]}}).encode(),
        json.dumps({"day": DAY, "windows": {"ticks/BTC-USD": [["a", "b"]]}}).encode(),
        json.dumps({"day": DAY, "windows": {"ticks/BTC-USD": [[True, 2]]}}).encode(),
    ]
    for payload in bad_payloads:
        r = _slice_run(tmp_path, payload)
        assert r.returncode != 0 and not r.stdout, payload
    # the shapes the puller actually sends still work: None (whole day) and numeric pairs
    ok = json.dumps({"day": DAY, "windows": {"ticks/BTC-USD": None}}).encode()
    assert _slice_run(tmp_path, ok).returncode == 0
    ok = json.dumps({"day": DAY, "windows": {"ticks/BTC-USD": [[0, 9e15]]}}).encode()
    assert _slice_run(tmp_path, ok).returncode == 0


def test_torn_single_member_file_warns_damaged(tmp_path, capsys):
    import vps_slice
    p = tmp_path / "d.jsonl.gz"
    p.write_bytes(gzip.compress(b'{"t":1}\n{"t":2}\n')[:-15])  # the only member is torn
    data, n = vps_slice.slice_file(str(p), None)
    assert n == 0 and "DAMAGED" in capsys.readouterr().err
    data.close()
    # a torn tail after complete members keeps its rows and stays silent (the live-file case)
    p.write_bytes(gzip.compress(b'{"t":1}\n') + gzip.compress(b'{"t":2}\n')[:-15])
    data, n = vps_slice.slice_file(str(p), None)
    assert n == 1 and "DAMAGED" not in capsys.readouterr().err
    data.close()
    # readable rows that fall outside the asked window (a Pi hole later in the day) are not damage either
    data, n = vps_slice.slice_file(str(p), [[5000, 6000]])
    assert n == 0 and "DAMAGED" not in capsys.readouterr().err
    data.close()
    # a torn file holding only non-row lines has no readable row: still DAMAGED
    p.write_bytes(gzip.compress(b"junk\n") + gzip.compress(b'{"t":2}\n')[:-15])
    data, n = vps_slice.slice_file(str(p), None)
    assert n == 0 and "DAMAGED" in capsys.readouterr().err
    data.close()


def test_corrupt_pull_state_starts_fresh_and_still_purges(tmp_path, monkeypatch):
    env = tmp_path / "vps.env"
    env.write_text("VPS=me@cloud\n")
    monkeypatch.setattr(pv, "COL", str(tmp_path))
    monkeypatch.setattr(pv, "ENV", str(env))
    monkeypatch.setattr(pv, "STATE", str(tmp_path / "vps_pull.json"))
    monkeypatch.setattr(pv, "PULL_DAYS", 1)
    (tmp_path / "vps_pull.json").write_text('{"done": ["2026-01-01"')  # truncated mid-write
    sent = []

    def fake_ssh(cmd, **kw):
        sent.append(cmd[-1])
        if cmd[-1] == "slice":
            return subprocess.CompletedProcess(cmd, 0, bytes(10240), b"")
        return subprocess.CompletedProcess(cmd, 0, b'{"purged": 1, "newest_age_s": 5}\n', b"")
    monkeypatch.setattr(pv.subprocess, "run", fake_ssh)
    assert pv.main() == 0  # fresh state: the day is pulled (empty tar), then recorded done
    st = json.load(open(tmp_path / "vps_pull.json"))
    assert st["done"] and sent[-1].startswith("purge ")


def test_sigterm_sets_stop_flag_instead_of_exiting_mid_merge(tmp_path, monkeypatch):
    env = tmp_path / "vps.env"
    env.write_text("VPS=me@cloud\n")
    monkeypatch.setattr(pv, "COL", str(tmp_path))
    monkeypatch.setattr(pv, "ENV", str(env))
    monkeypatch.setattr(pv, "STATE", str(tmp_path / "vps_pull.json"))
    monkeypatch.setattr(pv, "PULL_DAYS", 3)
    handlers = {}
    monkeypatch.setattr(pv.signal, "signal", lambda sig, fn: handlers.update({sig: fn}))
    sent = []

    def fake_ssh(cmd, **kw):
        sent.append(cmd[-1])
        if cmd[-1] == "slice":
            handlers[pv.signal.SIGTERM]()  # the unit's timeout fires during the first fetch
            return subprocess.CompletedProcess(cmd, 0, bytes(10240), b"")
        return subprocess.CompletedProcess(cmd, 0, b'{"purged": 0, "newest_age_s": 5}\n', b"")
    monkeypatch.setattr(pv.subprocess, "run", fake_ssh)
    assert pv.main() == 0  # no SystemExit raised inside the fetch; the loop stops between days
    assert sum(s == "slice" for s in sent) == 1  # later days were not started
    assert sent[-1].startswith("purge ")  # and the purge of merged days still ran


def test_stage_today_pulls_full_window_and_does_not_touch_live_files(tmp_path, monkeypatch):
    vps, pi = tmp_path / "vps", tmp_path / "pi"
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    d0 = int(datetime.datetime.fromisoformat(today).replace(tzinfo=datetime.timezone.utc).timestamp() * 1000)
    write(vps / "ticks/BTC-USD" / f"{today}.jsonl.gz", [{"t": d0 + 1000, "id": 1}, {"t": d0 + 2000, "id": 2}])
    write(vps / "book/BTC-USD" / f"{today}.jsonl.gz", [{"t": d0 + 1000}, {"t": d0 + 2000}])
    live_ticks = pi / "ticks/BTC-USD" / f"{today}.jsonl.gz"
    write(live_ticks, [{"t": d0 + 500, "id": 99}])  # live recorder's open file must remain untouched
    env = tmp_path / "vps.env"
    env.write_text("VPS=me@cloud\n")
    monkeypatch.setattr(pv, "COL", str(pi))
    monkeypatch.setattr(pv, "ENV", str(env))
    monkeypatch.setattr(pv, "STATE", str(pi / "vps_pull.json"))
    monkeypatch.setattr(pv, "PULL_DAYS", 1)
    yday = (datetime.datetime.now(datetime.timezone.utc).date() - datetime.timedelta(days=1)).isoformat()
    (pi / "vps_pull.json").write_text(json.dumps({"done": [yday]}))
    real_run, reqs, cmds = subprocess.run, [], []

    def fake_ssh(cmd, **kw):
        cmds.append(cmd[-1])
        if cmd[-1] == "slice":
            reqs.append(json.loads(kw["input"].decode()))
        return real_run([sys.executable, os.path.join(HERE, "vps_slice.py"), cmd[-1]], **kw,
                        env={**os.environ, "PIQUANT_COLLECT": str(vps)})

    monkeypatch.setattr(pv.subprocess, "run", fake_ssh)
    assert pv.main(["--stage-today"]) == 0
    assert reqs == [{"day": today, "windows": {}, "live": True}]
    assert read(live_ticks) == [{"t": d0 + 500, "id": 99}]
    assert [r["id"] for r in read(pi / "vps_staging" / today / "ticks/BTC-USD" / f"{today}.jsonl.gz")] == [1, 2]
    st = json.load(open(pi / "vps_pull.json"))
    assert today in st["staged"] and today not in st["done"] and cmds[-1] == f"purge {yday}"


def test_stage_today_retry_is_noop_with_zero_ssh_when_already_staged(tmp_path, monkeypatch):
    pi = tmp_path / "pi"
    today_d = datetime.datetime.now(datetime.timezone.utc).date()
    today = today_d.isoformat()
    past_done = [(today_d - datetime.timedelta(days=b)).isoformat() for b in range(1, pv.PULL_DAYS + 1)]
    write(pi / "vps_staging" / today / "ticks/BTC-USD" / f"{today}.jsonl.gz", [{"t": 1, "id": 1}])
    env = tmp_path / "vps.env"
    env.write_text("VPS=me@cloud\n")
    monkeypatch.setattr(pv, "COL", str(pi))
    monkeypatch.setattr(pv, "ENV", str(env))
    monkeypatch.setattr(pv, "STATE", str(pi / "vps_pull.json"))
    (pi / "vps_pull.json").write_text(json.dumps({"done": past_done, "staged": [today]}))
    calls = []
    monkeypatch.setattr(pv.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    assert pv.main(["--stage-today"]) == 0
    assert calls == []  # retries (02:45/03:15/05:00/08:00) do zero SSH work once staged


def test_stage_today_fails_when_cloud_returns_empty_tar(tmp_path, monkeypatch):
    pi = tmp_path / "pi"
    today_d = datetime.datetime.now(datetime.timezone.utc).date()
    today = today_d.isoformat()
    past_done = [(today_d - datetime.timedelta(days=b)).isoformat() for b in range(1, pv.PULL_DAYS + 1)]
    env = tmp_path / "vps.env"
    env.write_text("VPS=me@cloud\n")
    pi.mkdir()
    monkeypatch.setattr(pv, "COL", str(pi))
    monkeypatch.setattr(pv, "ENV", str(env))
    monkeypatch.setattr(pv, "STATE", str(pi / "vps_pull.json"))
    (pi / "vps_pull.json").write_text(json.dumps({"done": past_done}))

    def fake_ssh(cmd, **kw):
        if cmd[-1] == "slice":
            return subprocess.CompletedProcess(cmd, 0, bytes(10240), b"")
        return subprocess.CompletedProcess(cmd, 0, b'{"purged": 0, "newest_age_s": 5}\n', b"")

    monkeypatch.setattr(pv.subprocess, "run", fake_ssh)
    assert pv.main(["--stage-today"]) == 1
    st = json.load(open(pi / "vps_pull.json"))
    assert today not in st["staged"] and "0 files" in st["error"]


def test_staged_day_merges_after_utc_rollover_and_cleans_up(tmp_path, monkeypatch):
    vps, pi = tmp_path / "vps", tmp_path / "pi"
    today_d = datetime.datetime.now(datetime.timezone.utc).date()
    yday = (today_d - datetime.timedelta(days=1)).isoformat()
    two_days = (today_d - datetime.timedelta(days=2)).isoformat()
    d0 = int(datetime.datetime.fromisoformat(yday).replace(tzinfo=datetime.timezone.utc).timestamp() * 1000)
    write(pi / "vps_staging" / yday / "ticks/BTC-USD" / f"{yday}.jsonl.gz",
          [{"t": d0 + 1000, "id": 1}, {"t": d0 + 2000, "id": 2}])
    write(pi / "vps_staging" / yday / "book/BTC-USD" / f"{yday}.jsonl.gz", [{"t": d0 + 4000}])
    write(pi / "ticks/BTC-USD" / f"{yday}.jsonl.gz", [{"t": d0 + 1000, "id": 1}])
    write(pi / "book/BTC-USD" / f"{yday}.jsonl.gz", [{"t": d0 + 100}])  # gap > HOLE_MS (2500ms) before d0+4000
    env = tmp_path / "vps.env"
    env.write_text("VPS=me@cloud\n")
    monkeypatch.setattr(pv, "COL", str(pi))
    monkeypatch.setattr(pv, "ENV", str(env))
    monkeypatch.setattr(pv, "STATE", str(pi / "vps_pull.json"))
    monkeypatch.setattr(pv, "PULL_DAYS", 2)
    (pi / "vps_pull.json").write_text(json.dumps({"done": [two_days], "staged": [yday]}))
    sent = []

    def fake_ssh(cmd, **kw):
        sent.append(cmd[-1])
        return subprocess.CompletedProcess(cmd, 0, b'{"purged": 1, "newest_age_s": 5}\n', b"")

    monkeypatch.setattr(pv.subprocess, "run", fake_ssh)
    assert pv.main([]) == 0
    assert [r["id"] for r in read(pi / "ticks/BTC-USD" / f"{yday}.jsonl.gz")] == [1, 2]
    assert [r["t"] for r in read(pi / "book/BTC-USD" / f"{yday}.jsonl.gz")] == [d0 + 100, d0 + 4000]
    assert not (pi / "vps_staging" / yday).exists()
    st = json.load(open(pi / "vps_pull.json"))
    assert yday in st["done"] and yday not in st["staged"]
    assert all(not c.startswith("slice") for c in sent) and sent[-1].startswith("purge ")


def test_vps_schedule_units_and_deploy_script_enforce_window():
    root = os.path.dirname(HERE)
    deploy_dir = os.path.join(root, "deploy")
    assert "OnCalendar=*-*-* 22:50:00 America/Los_Angeles" in open(os.path.join(deploy_dir, "piquant-collect-vps.timer")).read()
    stop_t = open(os.path.join(deploy_dir, "piquant-collect-vps-stop.timer")).read()
    assert "OnCalendar=*-*-* 02:10:00 America/Los_Angeles" in stop_t
    assert "OnCalendar=*-*-* 03:10:00 America/Los_Angeles" in stop_t  # spring-forward DST backstop
    pull_t = open(os.path.join(deploy_dir, "piquant-vps-pull.timer")).read()
    assert "OnCalendar=*-*-* 02:15:00 America/Los_Angeles" in pull_t
    pull_s = open(os.path.join(deploy_dir, "piquant-vps-pull.service")).read()
    assert "pull_vps_ticks.py --stage-today" in pull_s
    boot_s = open(os.path.join(deploy_dir, "piquant-collect-vps-boot.service")).read()
    assert "date +%%H%%M" in boot_s and "2250" in boot_s and "210" in boot_s
    vps_svc = open(os.path.join(deploy_dir, "piquant-collect-vps.service")).read()
    assert "WantedBy=multi-user.target" not in vps_svc
    dep = open(os.path.join(root, "scripts", "deploy_vps.sh")).read()
    assert "systemctl stop piquant-collect" in dep and "piquant-vps-pull.timer" in dep


def test_slice_refuses_the_cloud_live_day_unless_asked_as_live(tmp_path):
    # a Pi clock a day ahead asks for the cloud's live day as a finished day: refusing keeps it off the done list
    today = datetime.datetime.now(datetime.timezone.utc).date()
    for d in (today, today + datetime.timedelta(days=1)):
        write(tmp_path / "vps/ticks/BTC-USD" / f"{d}.jsonl.gz", [{"t": D0, "id": 1}])
        r = _slice_run(tmp_path, json.dumps({"day": str(d), "windows": {}}).encode())
        assert r.returncode != 0 and not r.stdout and b"not finished" in r.stderr, d
    live = _slice_run(tmp_path, json.dumps({"day": str(today), "windows": {}, "live": True}).encode())
    assert live.returncode == 0 and live.stdout


def test_no_stage_while_the_cloud_is_still_recording(tmp_path, monkeypatch):
    pi, env = tmp_path / "pi", tmp_path / "vps.env"
    env.write_text("VPS=me@cloud\n")
    monkeypatch.setattr(pv, "COL", str(pi))
    monkeypatch.setattr(pv, "ENV", str(env))
    monkeypatch.setattr(pv, "STATE", str(pi / "vps_pull.json"))
    monkeypatch.setattr(pv, "PULL_DAYS", 0)
    monkeypatch.setattr(pv, "cloud_recording", lambda: True)
    monkeypatch.setattr(pv.subprocess, "run", lambda *a, **k: pytest.fail("fetched a file that is still growing"))
    assert pv.main(["--stage-today"]) == 0
    assert not (pi / "vps_staging").exists()


def test_cloud_window_edges(monkeypatch):
    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 29, *hm, tzinfo=tz)
    monkeypatch.setattr(pv.datetime, "datetime", Clock)
    for hm, want in (((22, 49), False), ((22, 50), True), ((0, 0), True), ((2, 9), True), ((2, 10), False)):
        assert REAL_CLOUD_RECORDING() is want, hm
