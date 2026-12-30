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


def _stub_bin(tmp_path, **scripts):
    b = tmp_path / "stub"
    b.mkdir()
    for name, body in scripts.items():
        (b / name).write_text("#!/bin/bash\n" + body + "\n")
        (b / name).chmod(0o755)
    return b


def _tar(path, files):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with tarfile.open(path, "w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return str(path)


def test_restore_puts_both_layouts_in_place_and_never_overwrites_with_a_bad_one(tmp_path):
    home = tmp_path / "home"
    state = home / "piquant-data/paper/dryrun_state.json"
    env = dict(os.environ, HOME=str(home), PATH=f"{_stub_bin(tmp_path, systemctl='exit 3')}:/usr/bin:/bin")

    def restore(arc):
        return subprocess.run(["bash", RESTORE, arc], env=env, capture_output=True, text=True).returncode

    assert restore(_tar(tmp_path / "go.tar.gz", {"paper/dryrun_state.json": b"[1]"})) == 0
    assert state.read_text() == "[1]"
    daily = {"piquant-data/paper/dryrun_state.json": b"[2]", "piquant-collect/news/a": b"n", "etc/systemd/system/x": b"u"}
    assert restore(_tar(tmp_path / "daily.tar.gz", daily)) == 0
    assert state.read_text() == "[2]" and (home / "piquant-collect/news/a").read_text() == "n"
    assert restore(_tar(tmp_path / "bad.tar.gz", {"paper/dryrun_state.json": b"{no"})) != 0
    assert restore(_tar(tmp_path / "none.tar.gz", {"etc/systemd/system/x": b"u"})) != 0
    assert state.read_text() == "[2]"
    assert sorted(p.name for p in home.iterdir()) == ["piquant-collect", "piquant-data"]  # no temp folder, no etc


def test_backup_of_a_wiped_pi_fails_and_keeps_the_good_archives(tmp_path):
    ssh = """while [ $# -gt 0 ]; do case "$1" in -o) shift 2;; -*) shift;; *) break;; esac; done
shift; case "$*" in *HOME_COUNT*) tar -czf - -C /etc hostname;; "bash -s"*) echo /etc/systemd/system/piquant.service;; esac"""
    dest = tmp_path / "dest"
    dest.mkdir()
    good = dest / "piquant-pi-backup-20260101T000000Z.tar.gz"
    good.write_bytes(b"good")
    env = dict(os.environ, HOME=str(tmp_path), PI="fake@pi", PATH=f"{_stub_bin(tmp_path, ssh=ssh)}:/usr/bin:/bin")
    r = subprocess.run(["bash", os.path.join(HERE, "backup_pi.sh"), "--dest", str(dest), "--keep", "1"],
                       env=env, capture_output=True, text=True)
    assert r.returncode != 0 and "no piquant-data" in r.stderr, r.stdout + r.stderr
    assert [p.name for p in dest.iterdir()] == [good.name]


def test_drive_sync_leaves_out_archives_with_keys_in_any_subfolder(tmp_path):
    home = tmp_path / "home"
    (home / "piquant-collect").mkdir(parents=True)
    _tar(home / "piquant-backups/pi/old.tar.gz", {".config/piquant/alert.env": b"k"})
    _tar(home / "piquant-backups/pi/ok.tar.gz", {"paper/x": b"k"})
    log = tmp_path / "log"
    stubs = _stub_bin(tmp_path, ssh="exit 0", rsync="exit 0",
                      rclone=f'[ "$1" = listremotes ] && echo gdrive:; echo "$*" >> {log}')
    env = dict(os.environ, HOME=str(home), PI="fake@pi", PATH=f"{stubs}:/usr/bin:/bin")
    r = subprocess.run(["bash", SYNC, "--archive-dir", str(tmp_path / "arc")], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    line = next(x for x in log.read_text().splitlines() if "PiQuant/Backups" in x)
    assert "--exclude /pi/old.tar.gz*" in line and "ok.tar.gz" not in line
