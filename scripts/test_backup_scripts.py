"""Both-ways tests for Bucket A shell fixes: fsync-before-delete in collect_archive.sh,
--backup/excludes in sync_gdrive_logs.sh, and restore_pi.sh dry-run validation."""
import gzip
import io
import json
import os
import shutil
import subprocess
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
ARCHIVE = os.path.join(HERE, "collect_archive.sh")
SYNC = os.path.join(HERE, "sync_gdrive_logs.sh")
RESTORE = os.path.join(HERE, "restore_pi.sh")


def _make_archive(tmp_path, state=b'{"equity": 1}', name="a.tar.gz"):
    p = tmp_path / name
    with tarfile.open(p, "w:gz") as tar:
        data = state
        info = tarfile.TarInfo("paper/dryrun_state.json")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    return str(p)


def test_collect_archive_syncs_before_deleting_originals():
    src = open(ARCHIVE).read()
    pack = src.split("pack)")[1].split("restore)")[0]
    mv = pack.index('mv "$arc.part" "$arc"')
    rm = pack.index('rm -f "${files[@]}"')
    assert 'sync "$arc"' in pack[mv:rm]
    assert 'sync "$(dirname "$arc")"' in pack[mv:rm]


def test_sync_gdrive_refreshes_rewritten_days_and_excludes_junk():
    src = open(SYNC).read()
    assert "--ignore-existing" not in src and '"--backup-dir=$REPLACED/$(date -u +%Y-%m-%dT%H%M%S)"' in src
    assert 'REPLACED="$ARCHIVE_DIR-replaced"' in src  # outside the archive, so never uploaded to Drive
    for pat in (".git/", "*.part", "*.merge"):
        assert pat in src, pat


def test_restore_dry_run_validates_state(tmp_path):
    arc = _make_archive(tmp_path)
    r = subprocess.run(["bash", RESTORE, "--dry-run", arc], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "validated" in r.stdout


def test_restore_dry_run_rejects_corrupt_state(tmp_path):
    arc = _make_archive(tmp_path, state=b"{not json", name="bad.tar.gz")
    r = subprocess.run(["bash", RESTORE, "--dry-run", arc], capture_output=True, text=True)
    assert r.returncode != 0


def test_restore_dry_run_rejects_missing_archive(tmp_path):
    r = subprocess.run(["bash", RESTORE, "--dry-run", str(tmp_path / "nope.tar.gz")],
                       capture_output=True, text=True)
    assert r.returncode != 0


def test_collect_archive_pack_roundtrip(tmp_path):
    """Real pack/restore round-trip on a tiny fake collect dir (zstd may be absent -> skip)."""
    if not shutil.which("zstd"):
        return
    ticks = tmp_path / "ticks" / "BTC-USD"
    ticks.mkdir(parents=True)
    day = ticks / "2020-01-02.jsonl.gz"
    day.write_bytes(gzip.compress(b'{"t":1}\n{"t":2}\n'))
    r = subprocess.run(["bash", ARCHIVE, "pack", "2020-01", str(tmp_path)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "archive" / "2020-01.tar.zst").exists()
    assert not day.exists()
    r = subprocess.run(["bash", ARCHIVE, "restore", "2020-01", str(tmp_path)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert gzip.decompress(day.read_bytes()) == b'{"t":1}\n{"t":2}\n'


def test_sync_refreshes_rewritten_day_and_keeps_every_replaced_copy(tmp_path):
    # real script + real rsync; a stand-in ssh runs the "Pi" side locally in a fake HOME (no Drive remote there)
    home, bin_ = tmp_path / "home", tmp_path / "bin"
    day = home / "piquant-collect" / "ticks" / "F" / "2020-01-01.jsonl.gz"
    day.parent.mkdir(parents=True)
    for d in ("prices", "book", "news"):  # every folder the real Pi has
        (home / "piquant-collect" / d).mkdir()
    log = home / "PiQuant/piquant-live/research/quant_lab/results/auto_discover_log.jsonl"
    log.parent.mkdir(parents=True)
    log.write_text("{}\n")
    bin_.mkdir()
    (bin_ / "ssh").write_text('#!/bin/bash\nwhile [ $# -gt 0 ]; do case "$1" in -o|-i|-p|-l) shift 2;; -*) shift;; *) break;; esac; done\n'
                              'shift; cd "$HOME" && exec bash -c "$*"\n')
    (bin_ / "ssh").chmod(0o755)
    env = dict(os.environ, HOME=str(home), PI="fake@pi", PATH=f"{bin_}:/usr/bin:/bin")
    arc = tmp_path / "arc"
    old = tmp_path / "arc-replaced" / "2000-01-01T000000"  # a run folder past the 30 days
    old.mkdir(parents=True)
    os.utime(old, (0, 0))

    def run():
        r = subprocess.run(["bash", SYNC, "--archive-dir", str(arc) + "/"], env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr

    day.write_bytes(b"good copy" * 100)
    run()
    day.write_bytes(b"cut")  # the Pi rewrites the day (here: damaged)
    os.utime(day, (2e9, 2e9))
    run()
    assert (arc / "ticks" / "F" / day.name).read_bytes() == b"cut"
    kept = [p for p in (tmp_path / "arc-replaced").rglob(day.name)]
    assert [p.read_bytes() for p in kept] == [b"good copy" * 100]  # good copy kept, outside the archive
    assert not old.exists()  # pruned
    assert not (arc / "-replaced").exists() and not list(arc.rglob("*~"))
