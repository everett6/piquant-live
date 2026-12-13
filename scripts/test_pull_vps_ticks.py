import datetime
import gzip
import io
import json
import os
import subprocess
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import merge_desktop_ticks  # noqa: E402
import pull_vps_ticks as pv  # noqa: E402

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
    for p in f.values():
        write(p, [{"t": 1}])
        os.utime(p, (0, 0))  # file age (a wrong clock) must not matter
    r = subprocess.run([sys.executable, os.path.join(HERE, "vps_slice.py")], check=True, capture_output=True,
                       env={**os.environ, "PIQUANT_COLLECT": str(tmp_path),
                            "SSH_ORIGINAL_COMMAND": f"purge {day(0)} {day(1)} {day(3)} ../x"})
    # merged day 3 and the 26-day-old file go; today, yesterday and the never-pulled day 8 stay
    assert [n for n, p in f.items() if p.exists()] == [0, 1, 8]
    assert json.loads(r.stdout)["purged"] == 2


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
    got = [json.loads(x)["t"] for x in gzip.decompress(data).splitlines()]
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
