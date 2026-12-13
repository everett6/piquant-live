import gzip
import importlib.util
import json
import os

spec = importlib.util.spec_from_file_location("mdt", os.path.join(os.path.dirname(__file__), "merge_desktop_ticks.py"))
mdt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mdt)


def write(path, recs):
    with gzip.open(path, "wt") as f:
        f.writelines(json.dumps(r) + "\n" for r in recs)


def merged(tmp_path, desk, pi):
    d, p = tmp_path / "d.gz", tmp_path / "p.gz"
    write(d, desk)
    write(p, pi)
    data, nb, ni, na = mdt.merge_day(str(d), str(p))
    out = tmp_path / "o.gz"
    out.write_bytes(data)
    return [json.loads(x) for x in mdt.rows(str(out))], (nb, ni, na)


def test_trades_fill_a_hole_inside_the_pi_day(tmp_path):
    desk = [{"t": t, "id": t} for t in range(1, 11)]
    pi = [{"t": t, "id": t} for t in (2, 3, 4, 8, 9)]  # missing 5-7 in the middle, 1 and 10 at the edges
    rows, counts = merged(tmp_path, desk, pi)
    assert [r["id"] for r in rows] == list(range(1, 11))
    assert counts == (1, 3, 1)


def test_books_fill_only_real_holes(tmp_path):
    desk = [{"t": t * 1000, "src": "d"} for t in range(0, 20)]
    pi = [{"t": t * 1000, "src": "p"} for t in list(range(2, 6)) + list(range(12, 16))]  # 6..11 s missing
    rows, counts = merged(tmp_path, desk, pi)
    ts = [r["t"] for r in rows]
    assert ts == sorted(ts) and len(ts) == len(set(ts)) == 20
    assert all(r["src"] == "p" for r in rows if 2000 <= r["t"] <= 5000 or 12000 <= r["t"] <= 15000)
    assert counts == (2, 6, 4)


def test_nothing_new_keeps_the_pi_file_byte_for_byte(tmp_path):
    recs = [{"t": t, "id": t} for t in range(5)]
    d, p = tmp_path / "d.gz", tmp_path / "p.gz"
    write(d, recs)
    write(p, recs)
    data, *_ = mdt.merge_day(str(d), str(p))
    assert data is None  # main() leaves the Pi file untouched


def test_main_skips_today_temp_files_and_bad_files(tmp_path, monkeypatch, capsys):
    import datetime
    import pytest
    imp, col = tmp_path / "imp", tmp_path / "col"
    for d in (imp / "ticks" / "F", imp / "book", col / "ticks" / "F"):
        d.mkdir(parents=True)
    today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    write(imp / "ticks" / "F" / f"{today}.jsonl.gz", [{"t": 1, "id": 1}])
    write(imp / "ticks" / "F" / ".2020-01-01.jsonl.gz.Ab12", [{"t": 1, "id": 1}])
    write(imp / "ticks" / "F" / "2020-01-02.jsonl.gz", [{"t": 1, "id": 1}])
    (col / "ticks" / "F" / "2020-01-02.jsonl.gz").write_bytes(b"\x1f\x8b\x08\x00garbage-not-deflate")
    write(imp / "ticks" / "F" / "2020-01-03.jsonl.gz", [{"t": 1, "id": 1}, {"t": 2, "id": 2}])
    write(col / "ticks" / "F" / "2020-01-03.jsonl.gz", [{"t": 1, "id": 1}])
    monkeypatch.setattr("sys.argv", ["x", str(imp), str(col)])
    mdt.main()  # damaged Pi copy heals from the import (no SystemExit); today/temp files skipped
    assert sorted(os.listdir(col / "ticks" / "F")) == ["2020-01-02.jsonl.gz", "2020-01-03.jsonl.gz"]
    assert [json.loads(x)["id"] for x in mdt.rows(str(col / "ticks" / "F" / "2020-01-02.jsonl.gz"))] == [1]
    assert [json.loads(x)["id"] for x in mdt.rows(str(col / "ticks" / "F" / "2020-01-03.jsonl.gz"))] == [1, 2]
    assert "DAMAGED" in capsys.readouterr().err


def test_damaged_pi_file_is_replaced_by_the_good_import(tmp_path, capsys):
    d, p = tmp_path / "d.gz", tmp_path / "p.gz"
    write(d, [{"t": t, "id": t} for t in range(1, 6)])
    p.write_bytes(b"\x1f\x8b\x08\x00garbage-not-deflate")  # mid-file damage on the Pi copy
    data, nb, ni, na = mdt.merge_day(str(d), str(p))
    out = tmp_path / "o.gz"
    out.write_bytes(data)
    assert [json.loads(x)["id"] for x in mdt.rows(str(out))] == [1, 2, 3, 4, 5]
    assert (nb, ni, na) == (5, 0, 0)
    assert "DAMAGED" in capsys.readouterr().err


def test_damaged_import_still_fails(tmp_path):
    import pytest
    import zlib
    d, p = tmp_path / "d.gz", tmp_path / "p.gz"
    write(p, [{"t": 1, "id": 1}])
    d.write_bytes(b"\x1f\x8b\x08\x00garbage-not-deflate")  # damage in the import must not heal silently
    with pytest.raises((OSError, ValueError, zlib.error)):
        mdt.merge_day(str(d), str(p))


def test_damaged_pi_file_keeps_its_readable_rows(tmp_path, capsys):
    # the cloud holds only its window (ids 7-8); the Pi's readable part (ids 1-3) must survive the heal
    d, p = tmp_path / "d.gz", tmp_path / "p.gz"
    write(d, [{"t": t, "id": t} for t in (7, 8)])
    good = gzip.compress(b"".join(json.dumps({"t": t, "id": t}).encode() + b"\n" for t in (1, 2, 3)))
    bad = bytearray(gzip.compress(b'{"t": 4, "id": 4}\n' * 50))
    bad[12:28] = bytes(16)  # damage inside the second member
    p.write_bytes(good + bytes(bad))
    data, nb, ni, na = mdt.merge_day(str(d), str(p))
    out = tmp_path / "o.gz"
    out.write_bytes(data)
    assert [json.loads(x)["id"] for x in mdt.rows(str(out))] == [1, 2, 3, 7, 8]
    assert "DAMAGED" in capsys.readouterr().err
    write(d, [{"t": 2, "id": 2}])
    data, *_ = mdt.merge_day(str(d), str(p))  # nothing new to add: still rewritten clean, not left damaged
    out.write_bytes(data)
    assert [json.loads(x)["id"] for x in mdt.rows(str(out))] == [1, 2, 3]


def test_main_heals_a_damaged_pi_file_even_with_nothing_new(tmp_path, monkeypatch):
    imp, col = tmp_path / "imp", tmp_path / "col"
    for x in (imp / "ticks" / "F", imp / "book", col / "ticks" / "F"):
        x.mkdir(parents=True)
    write(imp / "ticks" / "F" / "2020-01-02.jsonl.gz", [{"t": 2, "id": 2}])
    good = gzip.compress(b"".join(json.dumps({"t": t, "id": t}).encode() + b"\n" for t in (1, 2, 3)))
    bad = bytearray(gzip.compress(b'{"t": 4, "id": 4}\n' * 50))
    bad[12:28] = bytes(16)
    dst = col / "ticks" / "F" / "2020-01-02.jsonl.gz"
    dst.write_bytes(good + bytes(bad))
    monkeypatch.setattr("sys.argv", ["x", str(imp), str(col)])
    mdt.main()
    with gzip.open(dst, "rt") as f:  # whole file readable again, not left damaged on disk
        assert [json.loads(x)["id"] for x in f] == [1, 2, 3]


def test_empty_pi_file_and_empty_import_are_left_alone(tmp_path):
    d, p = tmp_path / "d.gz", tmp_path / "p.gz"
    write(d, [])
    write(p, [])
    data, *_ = mdt.merge_day(str(d), str(p))
    assert data is None  # a rewrite would bump the mtime and re-send the file to every backup
